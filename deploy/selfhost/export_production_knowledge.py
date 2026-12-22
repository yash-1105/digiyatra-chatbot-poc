"""READ-ONLY export of the reviewed knowledge that production is serving. Run it INSIDE the production backend.

It uses only modules that the deployed release already has, opens one read-only transaction, and prints one block of
base64 text between two marker lines (see docs/HOSTINGER_DEPLOYMENT_GUIDE.md for the exact command). Included:

* the records of the ACTIVE publication (official documents and structured aviation statistics) and their sources;
* the published reviewed supplements (knowledge_revision);
* publication metadata, row counts, source on/off switches and the names and values of non-secret settings.

Never read: administrators, sessions, conversations, interaction events, feedback, usage. Never printed: API keys,
URLs with credentials, workspace IDs. Pending, rejected and historical records are counted, not exported.
"""

import base64
import gzip
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime

APP_DIR = "/app/backend"  # the image's folder: a remote shell may start somewhere else
if os.path.isdir(APP_DIR):
    os.chdir(APP_DIR)
    sys.path.insert(0, APP_DIR)

from pydantic import SecretStr  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db.models import KnowledgePublication, KnowledgeRevision, OfficialRecord, OfficialSource  # noqa: E402
from app.db.session import Database  # noqa: E402
from app.sync import transfer as T  # noqa: E402
from app.sync.publish import digest_of  # noqa: E402

FORMAT = "dy-production-knowledge/1"
SAFE_TYPES = (bool, int, float, str)
HIDE = ("key", "secret", "url", "workspace", "origins", "proxies", "dir", "manifest", "role", "user_agent")


def digest(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def changed_settings(settings):
    out = {}
    for name, field in type(settings).model_fields.items():
        value = getattr(settings, name)
        if any(h in name for h in HIDE) or isinstance(value, SecretStr) or not isinstance(value, SAFE_TYPES):
            continue
        if value != field.default:
            out[name] = value
    return out


def stamp(value):
    return value.isoformat(timespec="seconds") if value else None


def collect(db, settings):
    with db.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        pub = s.scalar(select(KnowledgePublication).where(KnowledgePublication.status == "active"))
        rows = list(s.scalars(select(OfficialRecord).where(OfficialRecord.id.in_(pub.record_ids if pub else [-1]))
                              .order_by(OfficialRecord.source_id, OfficialRecord.record_key, OfficialRecord.version)))
        if pub and digest_of(rows) != pub.digest:
            raise SystemExit("STOP: the active publication no longer matches its records")
        rows = [r for r in rows if not (r.platform == "youtube" and r.record_type == "video")]  # retention policy
        used = {r.source_id for r in rows}
        sources = list(s.scalars(select(OfficialSource).order_by(OfficialSource.source_id)))
        official = {
            "format": T.FORMAT,
            "sources": [{f: getattr(x, f) for f in T.SOURCE_FIELDS} for x in sources if x.source_id in used or x.parent_id is None],
            "records": [{**{f: getattr(r, f) for f in T.RECORD_FIELDS}, "extracted_at": stamp(r.extracted_at),
                         "reviewed_at": stamp(r.reviewed_at)} for r in rows],
        }
        fields = ("topic", "source_id", "digest", "status", "risk", "metadata_json", "reviewer")
        supplements = [{**{f: getattr(r, f) for f in fields}, "retrieved_at": stamp(r.retrieved_at), "reviewed_at": stamp(r.reviewed_at)}
                       for r in s.scalars(select(KnowledgeRevision).where(KnowledgeRevision.status == "published")
                                          .order_by(KnowledgeRevision.topic))]
        payload = {
            "format": FORMAT,
            "official": {**official, "sha256": T._digest(official)},
            "supplements": supplements,
            "source_enabled": {x.source_id: bool(x.enabled) for x in sources if x.source_id in used or x.parent_id is None},
            "publication": pub and {"id": pub.id, "digest": pub.digest, "record_count": pub.record_count,
                                    "created_at": stamp(pub.created_at), "run_id": pub.run_id},
            "counts": {
                "published_by_type": dict(Counter(r.record_type for r in rows)),
                "records_by_status": {k: v for k, v in s.execute(select(OfficialRecord.status, func.count()).group_by(OfficialRecord.status))},
                "supplements_by_status": {k: v for k, v in s.execute(select(KnowledgeRevision.status, func.count())
                                                                     .group_by(KnowledgeRevision.status))},
                "schema_revision": s.execute(text("SELECT version_num FROM alembic_version")).scalar(),
            },
            "settings_changed_from_default": changed_settings(settings),
        }
        s.rollback()
    return {**payload, "sha256": digest(payload), "created_at": datetime.now(UTC).isoformat(timespec="seconds")}


def main():
    settings = get_settings()
    db = Database(settings.database_url)
    try:
        bundle = collect(db, settings)
    finally:
        db.engine.dispose()
    blob = base64.b64encode(gzip.compress(json.dumps(bundle, ensure_ascii=False).encode(), mtime=0)).decode()
    print("-----BEGIN DY KNOWLEDGE-----")
    for i in range(0, len(blob), 100):
        print(blob[i:i + 100])
    print("-----END DY KNOWLEDGE-----")
    print(json.dumps({"publication": bundle["publication"], "counts": bundle["counts"], "supplements": len(bundle["supplements"]),
                      "sha256": bundle["sha256"]}), file=sys.stderr)


if __name__ == "__main__":
    main()
