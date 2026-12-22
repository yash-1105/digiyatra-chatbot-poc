"""Analytics retention: delete usage analytics older than a configured number of calendar months.

The analytics tables hold no chat text or passenger identifiers (topic slugs, statuses, hashed conversation keys,
counts and timestamps), but keeping them for ever is still unnecessary. Deletion is OFF by default:
``ANALYTICS_RETENTION_ENABLED=true`` may be set only after the owner has approved the period
(``ANALYTICS_RETENTION_MONTHS``, proposed default 13). A dry run reports what would be deleted and is always allowed.

Covered: conversations, interaction_events, resolution_feedback, ai_usage, faq_usage, knowledge_gap rows not seen
since the cutoff, and admin sessions that ended (expired or revoked) before the cutoff. Not covered: administrator
accounts, approved FAQs, knowledge and official-source records (they are content, with their own review rules).
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import delete, func, or_, select

from app.db.models import (
    AdminSession,
    AIUsage,
    Conversation,
    FAQUsage,
    InteractionEvent,
    KnowledgeGap,
    ResolutionFeedback,
)
from app.db.session import Database, utcnow

log = logging.getLogger(__name__)


def cutoff(months: int, now: datetime | None = None) -> datetime:
    """The same day and time ``months`` calendar months earlier (clamped to the month's last day)."""
    if months < 1:
        raise ValueError("retention must be at least one month")
    now = now or utcnow()
    total = now.year * 12 + (now.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    days = [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return now.replace(year=year, month=month, day=min(now.day, days[month - 1]))


def purge(db: Database, months: int, *, now: datetime | None = None, dry_run: bool = False) -> dict:
    """Delete (or with dry_run, count) analytics rows older than the cutoff. Returns counts per table."""
    limit = cutoff(months, now)
    old_events = select(InteractionEvent.message_id).where(InteractionEvent.asked_at < limit)
    old_conversations = select(Conversation.id).where(Conversation.last_activity_at < limit)
    plan = [
        ("resolution_feedback", ResolutionFeedback, or_(ResolutionFeedback.created_at < limit,
                                                       ResolutionFeedback.message_id.in_(old_events),
                                                       ResolutionFeedback.conversation_id.in_(old_conversations))),
        ("interaction_events", InteractionEvent, or_(InteractionEvent.asked_at < limit,
                                                     InteractionEvent.conversation_id.in_(old_conversations))),
        ("conversations", Conversation, Conversation.last_activity_at < limit),
        ("ai_usage", AIUsage, AIUsage.occurred_at < limit),
        ("faq_usage", FAQUsage, FAQUsage.occurred_at < limit),
        ("knowledge_gap", KnowledgeGap, KnowledgeGap.last_seen < limit),
        ("admin_sessions", AdminSession, or_(AdminSession.expires_at < limit, AdminSession.revoked_at < limit)),
    ]
    counts: dict[str, int] = {}
    with db.session() as s:
        for name, model, condition in plan:  # children first: SQLite does not always enforce ON DELETE CASCADE
            if dry_run:
                counts[name] = s.scalar(select(func.count()).select_from(model).where(condition)) or 0
            else:
                counts[name] = s.execute(delete(model).where(condition).execution_options(synchronize_session=False)).rowcount or 0
        if dry_run:
            s.rollback()
    log.info("analytics retention %s months=%d cutoff=%s %s", "dry-run" if dry_run else "purged", months,
             limit.date().isoformat(), " ".join(f"{k}={v}" for k, v in counts.items()))
    return {"cutoff": limit.isoformat(timespec="seconds") + "Z", "months": months, "dry_run": dry_run, "rows": counts}
