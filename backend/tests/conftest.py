"""Shared fixtures. Everything here is offline: the Sarvam API is replaced by an
httpx.MockTransport, and the index is built from the REAL knowledge files into a
temporary directory."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from app.clients.sarvam import SarvamChatClient
from app.config import PROJECT_DIR, Settings
from app.rag.embeddings import LexicalEmbedder
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from ingestion.pipeline import run_pipeline

# Optional: run DB tests against PostgreSQL. Set DY_TEST_PG_URL to an admin URL (e.g. the project-isolated
# server: postgresql+psycopg://postgres@/postgres?host=<project>/.cache/pgsock&port=55432). Each test then
# gets its own throwaway database, dropped at the end of the session.
PG_ADMIN_URL = os.environ.get("DY_TEST_PG_URL")
_CREATED_PG_DBS: list[str] = []


def _assert_isolated_pg(url: str) -> None:
    """Destructive test databases are only ever created on a local, isolated server: a Unix
    socket (e.g. the project's .cache/pgsock) or loopback. Never Railway/production PostgreSQL."""
    from sqlalchemy.engine import make_url

    u = make_url(url)
    socket_dir = u.query.get("host")
    local = (socket_dir and str(socket_dir).startswith("/")) or u.host in {"127.0.0.1", "localhost", "::1"}
    if not local or any(x in url.lower() for x in ("railway", "rlwy", "amazonaws", "neon.tech", "supabase")):
        raise pytest.UsageError("DY_TEST_PG_URL must point to a local isolated PostgreSQL server (socket or loopback)")


if PG_ADMIN_URL:
    _assert_isolated_pg(PG_ADMIN_URL)


# Optional (with DY_TEST_PG_URL): DY_TEST_PG_ROLE=runtime|sync runs the tests as the least-privilege API or sync
# role. Each database is created by deploy/postgres/bootstrap.sql (psql), migrated by the owner role and granted
# by app/db/privileges.py, exactly as for self-hosting; the application then connects as the narrow role.
PG_ROLE = os.environ.get("DY_TEST_PG_ROLE")
_LP_ROLES = {"migrator": "dy_t_migrator", "runtime": "dy_t_runtime", "sync": "dy_t_sync"}


def _least_privilege_database(db: str, role: str | None = None) -> str:
    import shutil
    import subprocess

    from sqlalchemy.engine import make_url

    from app.db import privileges
    from app.db.migrate import upgrade
    from app.db.session import make_engine

    admin = make_url(PG_ADMIN_URL)
    psql = os.environ.get("DY_TEST_PSQL") or shutil.which("psql")
    if not psql:
        raise pytest.UsageError("DY_TEST_PG_ROLE needs psql (set DY_TEST_PSQL)")
    bootstrap = Path(__file__).resolve().parents[1] / "deploy" / "postgres" / "bootstrap.sql"
    subprocess.run([psql, "-X", "-q", "-h", admin.query["host"], "-p", str(admin.query.get("port", 5432)), "-U", admin.username,
                    "-d", admin.database, "-v", f"db={db}", "-v", f"migrator={_LP_ROLES['migrator']}",
                    "-v", f"runtime={_LP_ROLES['runtime']}", "-v", f"sync={_LP_ROLES['sync']}", "-v", "harden_cluster=1",
                    "-f", str(bootstrap)],
                   check=True, capture_output=True)
    _CREATED_PG_DBS.append(db)
    owner = admin.set(database=db, username=_LP_ROLES["migrator"]).render_as_string(hide_password=False)
    upgrade(owner)
    engine = make_engine(owner)
    try:
        privileges.apply(engine, _LP_ROLES["runtime"], _LP_ROLES["sync"])
    finally:
        engine.dispose()
    return admin.set(database=db, username=_LP_ROLES[role or PG_ROLE]).render_as_string(hide_password=False)


def owner_database(db):
    """With DY_TEST_PG_ROLE: the same database opened as the schema owner (what the operator CLI uses)."""
    if not PG_ROLE:
        return db
    from app.db.session import Database

    return Database(db.url.replace(f"//{_LP_ROLES[PG_ROLE]}@", f"//{_LP_ROLES['migrator']}@", 1))


def new_database_url(tmp_path: Path, name: str = "test-analytics") -> str:
    if not PG_ADMIN_URL:
        return f"sqlite:///{tmp_path / (name + '.db')}"
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    db = f"dy_t_{uuid.uuid4().hex[:12]}"
    if PG_ROLE:
        return _least_privilege_database(db)
    eng = create_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{db}"')
    eng.dispose()
    _CREATED_PG_DBS.append(db)
    return make_url(PG_ADMIN_URL).set(database=db).render_as_string(hide_password=False)


def pytest_sessionfinish(session, exitstatus):  # runs after every fixture teardown
    if PG_ADMIN_URL and _CREATED_PG_DBS:
        from sqlalchemy import create_engine

        eng = create_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")
        with eng.connect() as conn:
            for db in _CREATED_PG_DBS:
                conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        eng.dispose()


RAW = PROJECT_DIR / "knowledge" / "raw"
MANIFEST = PROJECT_DIR / "knowledge" / "approval_manifest.json"
FAKE_KEY = "sk_test_FAKE_KEY_0123456789abcdef"


HAS_RAW = RAW.is_dir() and any(RAW.iterdir())
DEPLOY = PROJECT_DIR / "knowledge" / "deploy"


@pytest.fixture(scope="session")
def pipeline(tmp_path_factory):
    if not HAS_RAW:
        pytest.skip("knowledge/raw not present (private originals are not in the repository)")
    out = tmp_path_factory.mktemp("curated")
    return run_pipeline(RAW, out, MANIFEST, write=True), out


# The release keeps outdated original claims out of current answers (private review decisions).
REVIEWED = (DEPLOY / "eligibility.json").exists()


@pytest.fixture(scope="session")
def chunks(request) -> list[dict]:
    """Approved chunks: from a fresh ingestion of knowledge/raw when available, else the deploy corpus.
    Either way with the release's private search phrases and review decisions, exactly as production loads them."""
    from ingestion.corpus import apply_eligibility, attach_phrases, load_corpus, load_eligibility, load_phrases

    if HAS_RAW:
        rows = [c.to_dict() for c in request.getfixturevalue("pipeline")[0].chunks]
        attach_phrases(rows, load_phrases(DEPLOY)[0])
        apply_eligibility(rows, load_eligibility(DEPLOY)[0])
        return rows

    return load_corpus(DEPLOY)[0]


@pytest.fixture(scope="session")
def index(tmp_path_factory, chunks) -> KnowledgeIndex:
    idx = KnowledgeIndex(tmp_path_factory.mktemp("lancedb"), "knowledge_chunks")
    idx.build(chunks, LexicalEmbedder())
    return idx


@pytest.fixture(scope="session")
def full_retriever(index) -> Retriever:
    return Retriever(index, index.load_embedder())


@pytest.fixture(scope="session")
def legacy_retriever(tmp_path_factory, chunks) -> Retriever:
    """Only the original approved corpus: what production serves while the primary document awaits approval."""
    idx = KnowledgeIndex(tmp_path_factory.mktemp("lancedb-legacy"), "knowledge_chunks")
    idx.build([c for c in chunks if c.get("source_tier") != 1], LexicalEmbedder())
    return Retriever(idx, idx.load_embedder())


@pytest.fixture
def retriever(request) -> Retriever:
    """The full local corpus; tests marked ``pending_approval`` run on the approved-only corpus."""
    pending = request.node.get_closest_marker("pending_approval")
    return request.getfixturevalue("legacy_retriever" if pending else "full_retriever")


def make_settings(tmp_path: Path, **overrides) -> Settings:
    """Every test app gets its OWN migrated SQLite database (isolated synthetic data)."""
    base = dict(
        SARVAM_API_KEY=FAKE_KEY,
        sarvam_max_retries=2,
        rate_limit_requests=1000,
        index_dir=tmp_path / "unused-index",
        database_url=new_database_url(tmp_path),
    )
    if overrides.get("environment") == "production":
        base["proxy_shared_secret"] = "synthetic-test-proxy-secret"  # production refuses to start without one
    base.update(overrides)
    return Settings(_env_file=None, **base)


class FakeSarvam:
    """Scriptable stand-in for POST /v2/chat/completions. Records every request body."""

    def __init__(self, responder: Callable[[dict], httpx.Response] | None = None) -> None:
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        self.responder = responder or self.cite_first

    @staticmethod
    def evidence_files(body: dict) -> list[str]:
        user = body["messages"][-1]["content"]
        return re.findall(r"^\[S\d+\] source: ([^|]+?) \|", user, re.M)

    @staticmethod
    def ok(content: str) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": "sarvam-105b",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    def cite_first(self, body: dict) -> httpx.Response:
        n = len(self.evidence_files(body))
        cites = "[S1]" + ("[S2]" if n > 1 else "")
        return self.ok(f"Here is what the approved Digi Yatra information says. {cites}")

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(dict(request.headers))
        return self.responder(body)

    def client(self, **kw) -> SarvamChatClient:
        return SarvamChatClient(FAKE_KEY, transport=httpx.MockTransport(self.handler), backoff_base_s=0.0, **kw)


@pytest.fixture
def fake_sarvam() -> FakeSarvam:
    return FakeSarvam()


@pytest.fixture
def app_factory(tmp_path, retriever, request):
    from fastapi.testclient import TestClient

    from app.main import create_app

    def _make(fake: FakeSarvam | None = None, llm=None, **settings_overrides):
        settings = make_settings(tmp_path, **settings_overrides)
        from app.db.migrate import upgrade

        upgrade(settings.database_url)  # idempotent
        llm = llm or (fake or FakeSarvam()).client(max_retries=settings.sarvam_max_retries)
        # Production refuses the local-test document, so production-mode apps use the approved-only corpus.
        production = settings.environment == "production"
        app = create_app(settings, llm=llm,
                         retriever=request.getfixturevalue("legacy_retriever") if production else retriever)
        if PG_ROLE and getattr(app.state, "auth", None) is not None:
            import copy

            operator = copy.copy(app.state.auth)  # accounts are created by the operator CLI as the owner role
            operator.db = owner_database(app.state.db)
            app.state.auth.create_or_reset_admin = operator.create_or_reset_admin
        return TestClient(app)

    return _make
