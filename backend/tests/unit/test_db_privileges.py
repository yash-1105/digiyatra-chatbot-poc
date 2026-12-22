"""Least-privilege PostgreSQL roles (VAPT-04). Runs only against the project-local test server (DY_TEST_PG_URL)."""

from __future__ import annotations

import os
import shutil
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.db import privileges
from tests import conftest

pytestmark = pytest.mark.skipif(not conftest.PG_ADMIN_URL or not (os.environ.get("DY_TEST_PSQL") or shutil.which("psql")),
                                reason="needs the project-local PostgreSQL (DY_TEST_PG_URL) and psql (DY_TEST_PSQL)")


def test_grant_statements_use_only_safe_identifiers():
    sql = privileges.statements(["admin_users", "conversations", "official_record", "alembic_version"], "public", "dy_runtime", "dy_sync")
    assert 'GRANT UPDATE (last_login_at) ON "public"."admin_users" TO "dy_runtime"' in sql
    assert not any("admin_users" in s and "dy_sync" in s for s in sql)
    assert not any("TRUNCATE" in s or "ALL PRIVILEGES" in s or "CREATE" in s for s in sql)
    with pytest.raises(ValueError):
        privileges.statements(["t"], "public", 'x"; DROP TABLE y; --', None)


@pytest.fixture(scope="module")
def urls():
    db = f"dy_t_{uuid.uuid4().hex[:12]}"
    runtime = conftest._least_privilege_database(db, "runtime")
    sync = runtime.replace(conftest._LP_ROLES["runtime"], conftest._LP_ROLES["sync"], 1)
    owner = runtime.replace(conftest._LP_ROLES["runtime"], conftest._LP_ROLES["migrator"], 1)
    return {"runtime": runtime, "sync": sync, "owner": owner}


def _run(url: str, sql: str, **params):
    eng = create_engine(url)
    try:
        with eng.begin() as conn:
            result = conn.execute(text(sql), params)
            return result.fetchall() if result.returns_rows else None
    finally:
        eng.dispose()


def _denied(url: str, sql: str) -> bool:
    try:
        _run(url, sql)
    except DBAPIError as exc:
        return getattr(exc.orig, "sqlstate", "") in {"42501", "42P01", "0A000", "25006"} or "permission denied" in str(exc.orig)
    return False


RUNTIME_DENIED = [
    "CREATE TABLE public.attacker (x int)",
    "DROP TABLE public.conversations",
    "ALTER TABLE public.conversations ADD COLUMN leak text",
    "TRUNCATE public.interaction_events",
    "CREATE ROLE attacker LOGIN SUPERUSER",
    "CREATE EXTENSION IF NOT EXISTS dblink",
    "COPY (SELECT 1) TO PROGRAM 'id'",
    "SELECT pg_read_file('postgresql.conf')",
    "SELECT rolpassword FROM pg_authid",
    "INSERT INTO public.admin_users (email, password_hash, is_active, created_at, password_changed_at) "
    "VALUES ('attacker@example.test', 'x', true, now(), now())",
    "UPDATE public.admin_users SET password_hash = 'x'",
    "DELETE FROM public.admin_users",
    "UPDATE public.alembic_version SET version_num = 'x'",
    "CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
]


@pytest.mark.parametrize("sql", RUNTIME_DENIED)
def test_runtime_role_cannot_escalate(urls, sql):
    assert _denied(urls["runtime"], sql), sql


@pytest.mark.parametrize("sql", RUNTIME_DENIED[:9] + [
    "SELECT * FROM public.admin_users",
    "SELECT * FROM public.admin_sessions",
    "DELETE FROM public.conversations",
    "INSERT INTO public.ai_usage (occurred_at) VALUES (now())",
])
def test_sync_role_has_no_access_to_accounts_or_analytics_writes(urls, sql):
    assert _denied(urls["sync"], sql), sql


def test_runtime_role_cannot_share_its_rights(urls):
    try:  # a non-owner GRANT only warns ("no privileges were granted"); what matters is the result
        _run(urls["runtime"], "GRANT SELECT ON public.admin_users TO PUBLIC")
    except DBAPIError:
        pass
    rows = _run(urls["owner"], "SELECT has_table_privilege(:r, 'public.admin_users', 'SELECT')", r=conftest._LP_ROLES["sync"])
    assert rows[0][0] is False


def test_roles_are_not_privileged(urls):
    rows = _run(urls["owner"], "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication FROM pg_roles "
                                "WHERE rolname LIKE 'dy_t_%'")
    assert {r[0] for r in rows} == set(conftest._LP_ROLES.values())
    assert not any(any(r[1:]) for r in rows)


def test_runtime_role_can_do_its_work(urls):
    _run(urls["runtime"], "INSERT INTO public.question_topics (slug, label, sort_order) VALUES ('vapt-x', 'VAPT', 99) "
                          "ON CONFLICT DO NOTHING")
    assert _run(urls["runtime"], "SELECT count(*) FROM public.question_topics")[0][0] >= 1
    _run(urls["runtime"], "UPDATE public.admin_users SET last_login_at = now() WHERE false")
    assert _run(urls["sync"], "SELECT count(*) FROM public.official_record")[0][0] == 0
    assert _run(urls["sync"], "SELECT count(*) FROM public.ai_usage")[0][0] == 0


def test_another_database_is_not_reachable(urls):
    head, query = urls["runtime"].split("?", 1)
    postgres_db = head.rsplit("/", 1)[0] + "/postgres?" + query
    with pytest.raises(DBAPIError):
        _run(postgres_db, "SELECT 1")
