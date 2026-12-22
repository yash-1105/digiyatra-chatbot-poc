"""Self-hosted deployment: schedule, approved-only knowledge transfer and the safety properties of the Compose stack."""

from __future__ import annotations

import base64
import gzip
import importlib.util
import json
import re
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from app import scheduler
from app.config import PROJECT_DIR
from app.db.migrate import upgrade
from app.db.models import KnowledgeRevision, OfficialRecord, OfficialSource
from app.db.session import Database, utcnow
from app.services.knowledge import SOURCES as SUPPLEMENTS
from app.services.knowledge import Knowledge
from app.sync import job
from app.sync.aviation import STAT, financial_year, observation
from app.sync.production_transfer import import_production, load, verify_production
from app.sync.publish import active_publication
from app.sync.sources import SOURCES

SELFHOST = PROJECT_DIR / "deploy" / "selfhost"


# ------------------------------------------------------------------ schedule
@pytest.mark.parametrize(("now", "expected"), [
    ("2026-12-22T17:00:00+00:00", "2026-12-26T21:30:00+00:00"),   # Tuesday -> Sunday 27 Dec 03:00 IST
    ("2026-12-26T21:29:59+00:00", "2026-12-26T21:30:00+00:00"),
    ("2026-12-26T21:30:00+00:00", "2027-01-02T21:30:00+00:00"),   # exactly at the slot: the following week
    ("2026-12-27T12:00:00+00:00", "2027-01-02T21:30:00+00:00"),
])
def test_sync_runs_on_sunday_at_three_in_india(now, expected):
    due = scheduler.next_run(datetime.fromisoformat(now))
    assert due == datetime.fromisoformat(expected) and (due.weekday(), due.hour, due.minute) == (6, 3, 0)


def test_only_a_missed_scheduled_run_is_caught_up():
    now = datetime(2026, 12, 28, tzinfo=UTC)
    assert not scheduler.missed(None, now)                                   # new database: wait for Sunday
    assert not scheduler.missed(datetime(2026, 12, 26, 21, 30, 5, tzinfo=UTC), now)
    assert scheduler.missed(datetime(2026, 12, 19, 21, 30, 5, tzinfo=UTC), now)


def test_a_hung_sync_run_is_stopped():
    import sys
    import time

    started = time.monotonic()
    assert scheduler.run_once(0.5, [sys.executable, "-c", "import time; time.sleep(30)"]) == 124
    assert time.monotonic() - started < 10
    assert scheduler.run_once(30, [sys.executable, "-c", "raise SystemExit(2)"]) == 2


# ------------------------------------------------------------------ production knowledge transfer
def seed_production(url: str, documents: int = 7, statistics: int = 134) -> None:
    """A synthetic stand-in for production: a reviewed publication plus rows that must never be exported."""
    db = Database(url)
    now = utcnow()
    rows = [OfficialRecord(source_id="pib-2331200", record_key=f"doc-{i}", version=1, content_hash=f"{i:064d}", status="verified",
                           record_type="section", title=f"Synthetic official section {i}", body=f"Synthetic reviewed text number {i}.",
                           url=SOURCES["pib-2331200"].url, organization="Press Information Bureau", language="en",
                           authority="official_press", topic="international_trial", risk="high", published_on="2026-11-01",
                           effective_from="2026-11-01", expires_on="2026-12-31", extracted_at=now, reviewer="Synthetic Reviewer",
                           reviewed_at=now) for i in range(documents)]
    spec = SOURCES["moca-performance"]
    for i in range(statistics):
        c = observation(spec, "passengers_carried", f"{100 + i}.5", "million", financial_year(1890 + i), scope="domestic",
                        series="Synthetic", definition="Synthetic", table="Synthetic", period_type="fy")
        rows.append(OfficialRecord(source_id=spec.source_id, record_key=f"stat-{i}", version=1, content_hash=f"{10_000 + i:064d}",
                                   status="verified", record_type=STAT, title=c.title, body=c.body, url=spec.url,
                                   organization=spec.organization, language="en", authority="official_government",
                                   topic="aviation_stats", risk="high", extracted_at=now, reviewer="Synthetic Reviewer",
                                   reviewed_at=now, source_kind=STAT, media={"observation": c.extra["observation"]}))
    pending = OfficialRecord(source_id="pib-2331200", record_key="not-approved", version=1, content_hash="f" * 64, status="pending_review",
                             record_type="section", title="PENDING-MARKER", body="PENDING-MARKER", url=SOURCES["pib-2331200"].url,
                             organization="x", language="en", authority="official_press", topic="international_trial", risk="high",
                             extracted_at=now)
    try:
        job.sync_registry(db, make_settings_for(url))
        with db.session() as s:
            s.add_all([*rows, pending])
        from app.sync.publish import publish

        publish(db, None, lambda _records: None)
        knowledge = Knowledge(db)
        for sid in ("pib-2331200", "pib-2331200-domestic"):
            html = "<p>Posted On: 01 NOV 2026</p>" + "".join(f"<p>{' '.join(b)}</p>" for b in SUPPLEMENTS[sid].checks)
            knowledge.review(knowledge.verify(sid, snapshot=html), "published", "Synthetic Reviewer")
    finally:
        db.engine.dispose()


def make_settings_for(url: str):
    from app.config import Settings

    return Settings(_env_file=None, database_url=url)


def export(url: str, **settings) -> dict:
    from app.config import Settings

    spec = importlib.util.spec_from_file_location("export_production_knowledge", SELFHOST / "export_production_knowledge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    db = Database(url)
    try:
        return module.collect(db, Settings(_env_file=None, database_url=url, **settings))
    finally:
        db.engine.dispose()


def write_block(path, bundle: dict, newline: str = "\r\n"):
    """As captured from a remote terminal: other output around it and carriage returns."""
    blob = base64.b64encode(gzip.compress(json.dumps(bundle).encode())).decode()
    lines = ["Connecting…", "-----BEGIN DY KNOWLEDGE-----", *re.findall(".{1,100}", blob), "-----END DY KNOWLEDGE-----", ""]
    path.write_text(newline.join(lines))
    return path


@pytest.fixture
def production(tmp_path):
    url = f"sqlite:///{tmp_path / 'production.db'}"
    upgrade(url)
    seed_production(url)
    return url


@pytest.fixture
def target(tmp_path):
    url = f"sqlite:///{tmp_path / 'selfhost.db'}"
    upgrade(url)
    db = Database(url)
    yield db
    db.engine.dispose()


def test_export_import_publish_verify(tmp_path, production, target):
    bundle = export(production, SARVAM_API_KEY="sk_must_not_appear", anthropic_workspace_id="wrkspc_must_not_appear",
                    knowledge_enrichment_enabled=True)
    text = json.dumps(bundle)
    assert "must_not_appear" not in text and "PENDING-MARKER" not in text and "sqlite" not in text
    assert bundle["settings_changed_from_default"] == {"knowledge_enrichment_enabled": True}
    assert bundle["counts"]["published_by_type"] == {"section": 7, STAT: 134}
    assert bundle["counts"]["records_by_status"] == {"verified": 141, "pending_review": 1}
    path = write_block(tmp_path / "export.txt", bundle)

    dry = import_production(target, path, dry_run=True)
    assert dry["records_added"] == 141 and dry["records_by_status"] == {"verified": 141}
    with target.session() as s:
        assert s.scalar(select(OfficialRecord.id).limit(1)) is None and s.scalar(select(KnowledgeRevision.id).limit(1)) is None

    assert import_production(target, path)["supplements_added"] == 2
    assert active_publication(target) is None and not verify_production(target, path)["ok"]   # importing never publishes
    from app.sync.publish import publish

    publish(target, None, lambda _records: None)
    result = verify_production(target, path)
    assert result["ok"] and result["actual_by_type"] == {"section": 7, STAT: 134} and result["supplements_present"] == 2
    with target.session() as s:
        assert not s.get(OfficialSource, "yt-channel-digiyatrafoundation").enabled
        trial = s.scalar(select(OfficialRecord).where(OfficialRecord.source_id == "pib-2331200").limit(1))
        assert (trial.effective_from, trial.expires_on, trial.reviewer) == ("2026-11-01", "2026-12-31", "Synthetic Reviewer")
    with pytest.raises(ValueError, match="new database only"):
        import_production(target, path)


def test_export_can_be_piped_into_the_container(tmp_path, production, monkeypatch):
    import io
    from pathlib import Path

    bundle = export(production)
    monkeypatch.setattr("sys.stdin", io.StringIO(write_block(tmp_path / "export.txt", bundle).read_text()))
    assert load(Path("-"))["sha256"] == bundle["sha256"]


def test_verification_notices_a_changed_expiry(tmp_path, production, target):
    path = write_block(tmp_path / "export.txt", export(production))
    import_production(target, path)
    from app.sync.publish import publish

    publish(target, None, lambda _records: None)
    with target.session() as s:
        s.execute(update(OfficialRecord).where(OfficialRecord.record_key == "doc-0").values(expires_on="2027-06-30"))
    result = verify_production(target, path)
    assert not result["ok"] and (result["missing"], result["unexpected"]) == (1, 1)


def test_damaged_tampered_or_unapproved_exports_are_refused(tmp_path, production, target):
    bundle = export(production)
    damaged = write_block(tmp_path / "damaged.txt", bundle)
    text = damaged.read_text()
    damaged.write_text(text[:2000] + text[2400:])
    tampered = {**bundle, "source_enabled": {}}
    import hashlib

    pending = json.loads(json.dumps(bundle))
    pending["official"]["records"][0]["status"] = "pending_review"
    body = {k: v for k, v in pending.items() if k not in ("sha256", "created_at")}
    pending["sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    for path in (damaged, write_block(tmp_path / "tampered.txt", tampered), write_block(tmp_path / "pending.txt", pending)):
        with pytest.raises(ValueError):
            load(path)
        with pytest.raises(ValueError):
            import_production(target, path)


# ------------------------------------------------------------------ deployment files
def test_compose_exposes_only_the_frontend_on_loopback():
    compose = (SELFHOST / "compose.yaml").read_text()
    assert compose.count("ports:") == 1 and '- "127.0.0.1:${DY_FRONTEND_PORT:-18740}:3000"' in compose
    assert "0.0.0.0" not in compose and "docker.sock" not in compose and "privileged" not in compose
    assert "data: {internal: true}" in compose and 'KNOWLEDGE_AUTO_PUBLISH_ENABLED: "false"' in compose
    assert 'YOUTUBE_COLLECTION_ENABLED: "false"' in compose and "log_min_error_statement=panic" in compose
    assert "YOUTUBE_API_KEY" not in compose and not re.search(r"(API_KEY|PASSWORD|SECRET)\s*[:=]\s*\S", compose)
    # Migration credentials reach the one-shot service only; the sync service gets no provider keys.
    assert compose.count("secrets/migrate.env") == compose.count("secrets/sync.env") == compose.count("secrets/backend.env") == 1


def test_nginx_overwrites_every_client_identity_header():
    conf = (SELFHOST / "nginx" / "digiyatra.conf").read_text()
    for line in ("X-Real-IP $remote_addr", "X-Forwarded-For $remote_addr", 'X-Forwarded-Host ""', 'X-Dy-Client-Ip ""',
                 'X-Dy-Client-Signature ""', 'Forwarded ""', 'Authorization ""'):
        assert f"proxy_set_header {line};" in conf
    directives = re.sub(r"#.*", "", conf)
    assert "proxy_add_x_forwarded_for" not in directives and "default_server" not in directives and "auth_basic_user_file" in directives
    # One IPv4 HTTPS listener: an IPv6 one would capture the other sites' IPv6 visitors on a shared server.
    assert re.findall(r"listen ([^;]+);", directives) == ["80", "443 ssl"]


def test_nginx_logs_hold_no_full_address_user_name_or_query():
    conf = (SELFHOST / "nginx" / "digiyatra.conf").read_text()
    log_format = re.search(r"log_format digiyatra '([^']+)'", conf).group(1)
    assert not re.search(r"\$(remote_addr|remote_user|request|request_uri|args|http_\w+|request_body)\b", log_format)
    assert "digiyatra-error.log crit;" in conf


def test_the_stack_cannot_exhaust_a_shared_server():
    text = (SELFHOST / "compose.yaml").read_text()
    services = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n|  #.*\n)+)", text.split("services:")[1].split("\nnetworks:")[0], re.M))
    assert set(services) == {"db", "migrate", "backend", "frontend", "knowledge-sync"}
    for name, body in services.items():
        assert "<<: *defaults" in body and "mem_limit:" in body and "cpus:" in body and "pids_limit:" in body, name
    running = [body for name, body in services.items() if name != "migrate"]
    assert sum(float(re.search(r"cpus: ([\d.]+)", b).group(1)) for b in running) <= 2.5
    assert "cpu_shares: 256" in text and "oom_score_adj: 500" in text
    build = (SELFHOST / "bin" / "build.sh").read_text()
    assert "cpu-quota=150000" in build and "memory=3g" in build and "prune" not in build and "--use" not in build
    images = re.findall(r"(?:image: postgres|PYTHON_IMAGE: .python|IMAGE=moby/buildkit)\S+", text + build)
    assert len(images) == 3 and all("@sha256:" in i for i in images)


def test_every_service_that_builds_an_index_can_write_next_to_it():
    """The file systems are read-only: publishing failed in the first real deployment because /data wasn't writable."""
    text = (SELFHOST / "compose.yaml").read_text()
    sync = text.split("  knowledge-sync:")[1].split("\nnetworks:")[0]
    assert "read_only: true" in sync and "INDEX_DIR: /tmp/lancedb" in sync and '"/tmp:mode=1777' in sync
    backend = text.split("\n  backend:")[1].split("\n  frontend:")[0]
    assert "- index:/data" in backend and "INDEX_DIR" not in backend


def test_publication_with_a_read_only_data_folder(tmp_path, production):
    from tests.conftest import make_settings

    target = Database(f"sqlite:///{tmp_path / 'new.db'}")
    upgrade(str(target.engine.url))
    try:
        import_production(target, write_block(tmp_path / "export.txt", export(production)))
        data = tmp_path / "data"
        data.mkdir(mode=0o555)
        settings = make_settings(tmp_path, database_url=str(target.engine.url))
        assert job.SyncJob(settings.model_copy(update={"index_dir": data / "lancedb"}), target).run(publish_only=True) == 1
        writable = tmp_path / "tmp"
        writable.mkdir()
        assert job.SyncJob(settings.model_copy(update={"index_dir": writable / "lancedb"}), target).run(publish_only=True) == 0
        assert not list(writable.iterdir())
    finally:
        target.engine.dispose()


def test_publication_script_touches_only_its_own_site():
    script = (SELFHOST / "bin" / "publish-site.sh").read_text()
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"restart nginx|systemctl (restart|stop)|docker (restart|stop|rm|system|volume|network)|prune|certbot", code)
    assert re.findall(r"^(?:AVAILABLE|ENABLED)=(.+)$", code, re.M) == [
        "$NGINX/sites-available/digiyatra", "$NGINX/sites-enabled/digiyatra"]
    writes = re.findall(r"(?:install -m \d+|rm -f|ln -s|cp) (.+?)(?:;|$)", code, re.M)
    assert writes and all(re.search(r'"\$(AVAILABLE|ENABLED|RECORD|WORK/before)"$', w.strip()) for w in writes)
    assert "nginx -t && systemctl reload nginx" in code


def test_youtube_is_never_contacted_when_collection_is_switched_off(tmp_path):
    from app.sync import job
    from tests.conftest import make_settings

    class NoNetwork:
        stats = type("Stats", (), {"requests": 0, "bytes": 0, "not_modified": 0})()

        def __getattr__(self, name):
            raise AssertionError(f"network used: {name}")

    settings = make_settings(tmp_path, youtube_collection_enabled=False)
    upgrade(settings.database_url)
    db = Database(settings.database_url)
    try:   # the source itself is enabled: the deployment switch alone must be enough
        run = job.SyncJob(settings, db, fetcher=NoNetwork())
        assert run.run(force=["yt-channel-digiyatrafoundation"]) == 0 and run.stats.failures == {}
        with db.session() as s:
            assert s.get(OfficialSource, "yt-channel-digiyatrafoundation").enabled
    finally:
        db.engine.dispose()


def test_running_api_can_start_without_migration_rights():
    start = (PROJECT_DIR / "backend" / "scripts" / "start.sh").read_text()
    assert '"${RUN_MIGRATIONS:-1}" = "1"' in start   # hosted deployments keep migrating at start
