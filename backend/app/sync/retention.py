"""YouTube API data retention (YouTube API Services Developer Policies III.E.4.d).

Non-authorised API data may be stored for at most 30 calendar days and must then be refreshed or
deleted. ``refreshed_at`` is the last time YouTube returned exactly this record's content; failed
attempts and newer versions never advance it. oEmbed metadata is treated the same way (conservative).

* after SERVE_FOR a record is hidden on every request and left out of index builds. The browser keeps
  chat history for 7 days, so a copy shown on the last day is still gone by DELETE_AFTER;
* after DELETE_AFTER every stored version is deleted, whatever its status (one day of margin).

Not API-derived, never touched: the approved corpus (including its video links), the account registry
and authorised transcript files. Everything here uses the local database only (no network).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, select, text

from app.db.models import KnowledgePublication, OfficialRecord, OfficialSource
from app.db.session import Database, utcnow

log = logging.getLogger(__name__)

BROWSER_HISTORY = timedelta(days=7)  # RETENTION_DAYS in frontend/src/lib/chat/history.ts
DELETE_AFTER = timedelta(days=29)
SERVE_FOR = DELETE_AFTER - BROWSER_HISTORY
SWEEP_INTERVAL_S = 3600

API_DERIVED = and_(OfficialRecord.platform == "youtube", OfficialRecord.record_type == "video")
_REFRESHED = func.coalesce(OfficialRecord.refreshed_at, OfficialRecord.extracted_at)


def is_api_derived(r: OfficialRecord) -> bool:
    return r.platform == "youtube" and r.record_type == "video"


def serve_until(r: OfficialRecord) -> datetime | None:
    """Serving deadline (naive UTC); None for records that are not YouTube API-derived."""
    return (r.refreshed_at or r.extracted_at) + SERVE_FOR if is_api_derived(r) else None


def servable(r: OfficialRecord, now: datetime | None = None) -> bool:
    until = serve_until(r)
    return until is None or (now or utcnow()) < until


def purge(db: Database, *, everything: bool = False) -> int:
    """Delete API-derived records past their deadline (or all of them) and every reference to them, in
    one transaction. Locks: source row (as in a sync), then publications (as in publish/rollback)."""
    from app.sync.publish import digest_of

    due = API_DERIVED if everything else and_(API_DERIVED, _REFRESHED <= utcnow() - DELETE_AFTER)
    with db.session() as s:
        source_ids = set(s.scalars(select(OfficialRecord.source_id).where(due).distinct()))
        if not source_ids:
            return 0
        sources = list(s.scalars(select(OfficialSource).where(OfficialSource.source_id.in_(source_ids))
                                 .order_by(OfficialSource.source_id).with_for_update()))
        if s.get_bind().dialect.name == "postgresql":
            s.execute(text("LOCK TABLE knowledge_publication IN EXCLUSIVE MODE"))
        # Re-read after locking: a concurrent successful refresh may have moved the deadline.
        ids = set(s.scalars(select(OfficialRecord.id).where(due)))
        if not ids:
            return 0
        changed = []
        for pub in s.scalars(select(KnowledgePublication)):
            if ids & set(pub.record_ids):
                rows = list(s.scalars(select(OfficialRecord).where(OfficialRecord.id.in_(pub.record_ids))))
                kept = [r for r in rows if r.id not in ids]
                # A publication that was already inconsistent stays invalid rather than being repaired here.
                changed.append((pub, [i for i in pub.record_ids if i not in ids],
                                digest_of(kept) if digest_of(rows) == pub.digest else pub.digest))
        for pub, record_ids, digest in changed:
            pub.record_ids, pub.record_count, pub.digest = record_ids, len(record_ids), digest
        s.execute(delete(OfficialRecord).where(OfficialRecord.id.in_(ids)).execution_options(synchronize_session=False))
        for src in sources:  # derived from the deleted data; clearing them also forces full rediscovery
            src.content_hash = src.cursor = src.etag = src.last_modified = None
    log.warning("YouTube retention: deleted %d API-derived record(s)", len(ids))
    return len(ids)


def report(db: Database) -> dict:
    now = utcnow()
    with db.session() as s:
        total, oldest = s.execute(select(func.count(OfficialRecord.id), func.min(_REFRESHED)).where(API_DERIVED)).one()
        hidden = s.scalar(select(func.count(OfficialRecord.id)).where(API_DERIVED, _REFRESHED <= now - SERVE_FOR))
        overdue = s.scalar(select(func.count(OfficialRecord.id)).where(API_DERIVED, _REFRESHED <= now - DELETE_AFTER))

    def stamp(value: datetime | None) -> str | None:
        return value.isoformat(timespec="seconds") + "Z" if value else None

    return {"api_derived_records": total, "oldest_refresh": stamp(oldest),
            "first_hidden_at": stamp(oldest and oldest + SERVE_FOR),
            "first_deleted_by": stamp(oldest and oldest + DELETE_AFTER),
            "hidden_not_yet_deleted": hidden - overdue, "overdue_for_deletion": overdue}
