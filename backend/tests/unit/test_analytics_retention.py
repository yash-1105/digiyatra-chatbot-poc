"""Analytics retention (synthetic rows in an isolated database)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.db.models import (
    AdminSession,
    AdminUser,
    AIUsage,
    Conversation,
    FAQUsage,
    InteractionEvent,
    KnowledgeGap,
    QuestionTopic,
    ResolutionFeedback,
)
from app.services import analytics_retention as R

NOW = datetime(2026, 12, 22, 12, 0, 0)


@pytest.mark.parametrize(("now", "months", "expected"), [
    (datetime(2026, 12, 22), 13, datetime(2025, 11, 22)),
    (datetime(2026, 3, 31), 1, datetime(2026, 2, 28)),
    (datetime(2028, 3, 31), 1, datetime(2028, 2, 29)),
    (datetime(2026, 1, 15), 12, datetime(2025, 1, 15)),
    (datetime(2026, 1, 15), 25, datetime(2023, 12, 15)),
])
def test_cutoff_is_calendar_months(now, months, expected):
    assert R.cutoff(months, now) == expected


def test_cutoff_rejects_zero():
    with pytest.raises(ValueError):
        R.cutoff(0, NOW)


def _seed(db) -> None:
    from tests.conftest import owner_database

    old, recent = NOW - timedelta(days=500), NOW - timedelta(days=30)
    with owner_database(db).session() as s:  # synthetic rows, written as the schema owner when roles are split
        if not s.get(QuestionTopic, "registration"):
            s.add(QuestionTopic(slug="registration", label="Registration", sort_order=1))
        admin = AdminUser(email="retention@example.test", password_hash="x", is_active=True, created_at=old, password_changed_at=old)
        s.add(admin)
        s.flush()
        for i, when in enumerate((old, recent)):
            c = Conversation(conversation_hash=f"{i:064d}", started_at=when, last_activity_at=when, question_count=1)
            s.add(c)
            s.flush()
            s.add(InteractionEvent(message_id=f"m-{i}", conversation_id=c.id, asked_at=when, topic="registration",
                                   answer_status="answered", source_count=1))
            s.flush()
            s.add(ResolutionFeedback(conversation_id=c.id, message_id=f"m-{i}", resolved=True, created_at=when))
            s.add(AIUsage(occurred_at=when, provider="sarvam", model="sarvam-105b", status="ok", input_tokens=1, output_tokens=1,
                          cache_read_tokens=0, cache_write_tokens=0, tokens_estimated=False, estimated_usd=0.0, latency_ms=1))
            s.add(FAQUsage(occurred_at=when, provider="sarvam", locale="en", outcome="served", latency_ms=1))
            s.add(KnowledgeGap(topic=f"gap-{i}", observations=1, last_seen=when))
            s.add(AdminSession(token_hash=f"{i:064x}", csrf_hash="c" * 64, admin_id=admin.id, created_at=when,
                               last_seen_at=when, expires_at=when + timedelta(hours=8)))


def _count(db, model) -> int:
    with db.session() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_dry_run_counts_and_deletes_nothing(app_factory):
    client = app_factory()
    db = client.app.state.db
    _seed(db)
    report = R.purge(db, 13, now=NOW, dry_run=True)
    assert report["rows"] == {"resolution_feedback": 1, "interaction_events": 1, "conversations": 1, "ai_usage": 1,
                              "faq_usage": 1, "knowledge_gap": 1, "admin_sessions": 1}
    assert _count(db, Conversation) == 2 and _count(db, InteractionEvent) == 2


def test_purge_removes_only_rows_older_than_the_period(app_factory):
    client = app_factory()
    db = client.app.state.db
    _seed(db)
    report = R.purge(db, 13, now=NOW)
    assert all(v == 1 for v in report["rows"].values())
    for model in (Conversation, InteractionEvent, ResolutionFeedback, AIUsage, FAQUsage, KnowledgeGap, AdminSession):
        assert _count(db, model) == 1, model.__name__
    assert _count(db, AdminUser) >= 1  # accounts are never touched
    assert R.purge(db, 13, now=NOW)["rows"]["conversations"] == 0


def test_retention_is_disabled_until_approved(tmp_path, monkeypatch, capsys):
    from app.cli import cmd_analytics_retention
    from tests.conftest import make_settings

    settings = make_settings(tmp_path)
    assert settings.analytics_retention_enabled is False and settings.analytics_retention_months == 13
    assert cmd_analytics_retention(settings, dry_run=False) == 3
    assert "not enabled" in capsys.readouterr().out
