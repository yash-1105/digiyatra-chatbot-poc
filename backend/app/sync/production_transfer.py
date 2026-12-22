"""Import the reviewed knowledge exported from production by ``deploy/selfhost/export_production_knowledge.py``.

    production-import FILE [--dry-run]   into a NEW database only (no official records or supplements yet)
    production-verify FILE               ("-" reads standard input) after ``sync-publish``: the active publication must equal the export

Approvals are carried over, never created: every record keeps its named reviewer, records without one stay pending
(and then ``production-verify`` fails), and supplements must pass the pinned-source integrity check. The import never
publishes. YouTube collection is switched off whatever the export says.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import re
import sys
import tempfile
import zlib
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

from app.db.models import KnowledgeRevision, OfficialRecord, OfficialSource
from app.db.session import Database
from app.services.knowledge import Knowledge
from app.sync.publish import active_publication, publication_records
from app.sync.transfer import import_bundle

FORMAT = "dy-production-knowledge/1"
ALWAYS_OFF = ("yt-channel-digiyatrafoundation",)  # no YouTube API or oEmbed requests
MAX_BYTES = 20_000_000
_BLOCK = re.compile(r"-----BEGIN DY KNOWLEDGE-----(.*?)-----END DY KNOWLEDGE-----", re.S)


def load(path: Path) -> dict:
    raw = sys.stdin.read() if str(path) == "-" else Path(path).read_text(errors="replace")
    found = _BLOCK.findall(raw)
    if len(raw) > MAX_BYTES or len(found) != 1:
        raise ValueError("Expected exactly one exported knowledge block")
    try:  # a terminal may add carriage returns or line breaks; nothing else is tolerated
        packed = base64.b64decode(re.sub(r"\s+", "", found[0]), validate=True)
        bundle = json.loads(gzip.decompress(packed))
    except (binascii.Error, OSError, EOFError, ValueError, zlib.error) as exc:
        raise ValueError("The exported block is damaged or incomplete") from exc
    payload = {k: v for k, v in bundle.items() if k not in ("sha256", "created_at")}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    if bundle.get("format") != FORMAT or bundle.get("sha256") != hashlib.sha256(canonical).hexdigest():
        raise ValueError("Bundle format or SHA-256 digest is invalid (tampered or truncated)")
    if any(r["status"] != "verified" for r in bundle["official"]["records"]) or any(
            r["status"] != "published" or not r.get("reviewer") for r in bundle["supplements"]):
        raise ValueError("The bundle contains knowledge that was not approved in production")
    return bundle


def _key(r) -> tuple:
    get = r.get if isinstance(r, dict) else lambda f: getattr(r, f)
    return get("source_id"), get("record_key"), get("content_hash"), get("record_type"), get("expires_on"), get("effective_from")


def import_production(db: Database, path: Path, *, dry_run: bool = False) -> dict:
    bundle = load(path)
    with db.session() as s:
        if s.scalar(select(func.count(OfficialRecord.id))) or s.scalar(select(func.count(KnowledgeRevision.id))):
            raise ValueError("This database already holds official knowledge; the production import is for a new database only")
    rows = [KnowledgeRevision(**{**r, "retrieved_at": datetime.fromisoformat(r["retrieved_at"]),
                                 "reviewed_at": datetime.fromisoformat(r["reviewed_at"]) if r["reviewed_at"] else None})
            for r in bundle["supplements"]]
    if bad := [r.source_id for r in rows if not Knowledge.integrity(r)]:
        raise ValueError(f"Supplement failed its pinned-source integrity check: {', '.join(bad)}")
    with tempfile.TemporaryDirectory() as tmp:
        inner = Path(tmp) / "official.json"
        inner.write_text(json.dumps(bundle["official"], ensure_ascii=False))
        summary = import_bundle(db, inner, dry_run=dry_run)
    switched_off = sorted({k for k, on in bundle["source_enabled"].items() if not on} | set(ALWAYS_OFF))
    if not dry_run:
        with db.session() as s:
            s.add_all(rows)
            for row in s.scalars(select(OfficialSource).where(OfficialSource.source_id.in_(switched_off))):
                row.enabled = False
    return {**summary, "supplements_added": len(rows), "sources_switched_off": switched_off,
            "production_publication": bundle["publication"], "production_counts": bundle["counts"],
            "production_settings_changed_from_default": bundle["settings_changed_from_default"]}


def verify_production(db: Database, path: Path) -> dict:
    """Compare the active publication here with the exported one, record by record."""
    bundle = load(path)
    expected = Counter(_key(r) for r in bundle["official"]["records"])
    pub = active_publication(db)
    records = publication_records(db, pub)
    actual = Counter(_key(r) for r in records)
    with db.session() as s:
        supplements = {(r.source_id, r.digest) for r in s.scalars(select(KnowledgeRevision).where(KnowledgeRevision.status == "published"))
                       if Knowledge.integrity(r)}
        youtube = s.scalar(select(func.count()).select_from(OfficialSource)
                           .where(OfficialSource.source_id.in_(ALWAYS_OFF), OfficialSource.enabled.is_(True)))
    wanted = {(r["source_id"], r["digest"]) for r in bundle["supplements"]}
    ok = expected == actual and wanted <= supplements and not youtube
    return {"ok": ok, "publication_id": pub.id if pub else None,
            "expected_by_type": dict(Counter(r["record_type"] for r in bundle["official"]["records"])),
            "actual_by_type": dict(Counter(r.record_type for r in records)),
            "missing": sum((expected - actual).values()), "unexpected": sum((actual - expected).values()),
            "supplements_expected": len(wanted), "supplements_present": len(wanted & supplements),
            "youtube_collection_off": not youtube}
