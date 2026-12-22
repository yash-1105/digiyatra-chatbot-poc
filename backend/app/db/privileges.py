"""Least-privilege PostgreSQL grants for self-hosting (VAPT-04; see docs/VAPT_REPORT.md).

Three login roles, created once by a DBA with ``deploy/postgres/bootstrap.sql`` (passwords are set interactively,
never stored in the repository):

* migration role (owner of the schema and every table) runs Alembic and then this module: ``python -m app.cli
  db-upgrade`` with ``MIGRATION_DATABASE_URL`` set;
* runtime role (``DATABASE_URL`` of the API): data reads and writes only, no DDL, TRUNCATE, ownership or role
  rights. Administrator rows are read-only except the last-login time: accounts are created and passwords are
  reset only by the operator CLI under the migration role;
* sync role (``DATABASE_URL`` of the official-source sync job): writes the sync tables, reads published
  knowledge and aggregate analytics, and has no access to administrator accounts or sessions.

The grants are idempotent and re-applied after every migration, so a new table is never left with PUBLIC or
missing grants. On SQLite (development and tests) this module does nothing.
"""

from __future__ import annotations

import re

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

ADMIN_TABLES = ("admin_users", "admin_sessions")
SYNC_WRITE = ("official_source", "official_record", "sync_run", "knowledge_publication", "job_lease")
SYNC_READ = ("question_topics", "conversations", "interaction_events", "resolution_feedback", "ai_usage", "faq_usage",
             "approved_faq", "knowledge_revision", "knowledge_gap", "alembic_version")
_ROLE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _ident(name: str) -> str:
    if not _ROLE.fullmatch(name):
        raise ValueError("role names must be plain lower-case identifiers")
    return f'"{name}"'


def statements(tables: list[str], schema: str, runtime: str, sync: str | None) -> list[str]:
    """The GRANT/REVOKE statements for the given tables (exposed for review and tests)."""
    sch, rt = _ident(schema), _ident(runtime)
    out = [
        f"REVOKE ALL ON SCHEMA {sch} FROM PUBLIC",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA {sch} FROM PUBLIC",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {sch} FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA {sch} TO {rt}",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA {sch} FROM {rt}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {sch} TO {rt}",
    ]
    for t in tables:
        tbl = f"{sch}.{_ident(t)}"
        if t == "alembic_version":
            out.append(f"GRANT SELECT ON {tbl} TO {rt}")
        elif t == "admin_users":
            out += [f"GRANT SELECT ON {tbl} TO {rt}", f"GRANT UPDATE (last_login_at) ON {tbl} TO {rt}"]
        else:
            out.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO {rt}")
    if sync:
        sy = _ident(sync)
        out += [f"GRANT USAGE ON SCHEMA {sch} TO {sy}", f"REVOKE ALL ON ALL TABLES IN SCHEMA {sch} FROM {sy}",
                f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {sch} TO {sy}"]
        for t in tables:
            tbl = f"{sch}.{_ident(t)}"
            if t in SYNC_WRITE:
                out.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO {sy}")
            elif t in SYNC_READ:
                out.append(f"GRANT SELECT ON {tbl} TO {sy}")
            # anything else (administrator accounts and sessions, future tables): no access until reviewed
    return out


def apply(engine: Engine, runtime: str, sync: str | None = None, schema: str = "public") -> int:
    """Re-apply the grants as the migration (owner) role. Returns the number of statements; 0 on SQLite."""
    if engine.dialect.name != "postgresql":
        return 0
    tables = sorted(inspect(engine).get_table_names(schema=schema))
    sql = statements(tables, schema, runtime, sync)
    with engine.begin() as conn:
        for stmt in sql:
            conn.exec_driver_sql(stmt)
    return len(sql)
