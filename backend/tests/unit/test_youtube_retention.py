"""YouTube API data retention: refresh, failure, expiry, deletion and recovery (offline, simulated clock)."""

from __future__ import annotations

import json
import os
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import KnowledgePublication, OfficialRecord, OfficialSource
from app.db.session import Database, utcnow
from app.rag.embeddings import LexicalEmbedder
from app.rag.factory import build_retriever
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from app.sync import job as J
from app.sync import media as M
from app.sync import publish as PUB
from app.sync import retention as R
from tests.conftest import FakeSarvam, make_settings, new_database_url
from tests.unit.test_official_sync import records, validator_ok
from tests.unit.test_social_youtube_sync import KEY, VTT, Router, oembed, youtube_api

YT = "yt-channel-digiyatrafoundation"
TITLE = "How to register on Digi Yatra in three steps"
VIDS = {"VVVVVVVVVV1": ("2026-10-01", TITLE), "VVVVVVVVVV2": ("2026-09-01", "Digi Yatra privacy and data safety")}


class Clock:
    def __init__(self, monkeypatch):
        self.base, self.days = utcnow(), 0.0
        for target in ("app.sync.job", "app.sync.media", "app.sync.retention", "app.sync.publish", "app.rag.retriever"):
            monkeypatch.setattr(f"{target}.utcnow", lambda: self.base + timedelta(days=self.days))


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


@pytest.fixture
def env(tmp_path, clock):
    from app.db.migrate import upgrade

    settings = make_settings(tmp_path, sync_host_interval_s=0, sync_max_retries=0, knowledge_auto_publish_enabled=True,
                             YOUTUBE_API_KEY=KEY, index_dir=tmp_path / "data" / "lancedb",
                             official_knowledge_serving_enabled=True, database_url=new_database_url(tmp_path, "retention"))
    upgrade(settings.database_url)
    db = Database(settings.database_url)
    yield settings, db
    db.engine.dispose()


def sync(settings, db, handler, force=(YT,)):
    router = Router(**{"googleapis.com": handler, "/oembed": handler})
    with router.fetcher(settings) as f:
        job = J.SyncJob(settings, db, fetcher=f, index_validator=validator_ok)
        return job.run(trigger="schedule", force=list(force) if force else None), job


def source(db):
    with db.session() as s:
        return s.get(OfficialSource, YT)


def down(_request):
    return httpx.Response(503)


def files_containing(root: Path, needle: str) -> list[str]:
    return [str(p) for p in root.rglob("*") if p.is_file() and needle.encode() in p.read_bytes()]


# --------------------------------------------------------------------------- refresh tracking
def test_successful_refresh_advances_timestamp_without_new_versions(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    first = {r.external_id: r.refreshed_at for r in records(db, record_type="video")}
    clock.days = 14
    sync(settings, db, youtube_api(VIDS))
    rows = records(db, record_type="video")
    assert len(rows) == 2 and {r.version for r in rows} == {1}  # unchanged content, no new version
    assert all(r.refreshed_at - first[r.external_id] == timedelta(days=14) for r in rows)
    assert (source(db).next_due_at - source(db).last_success_at).days == 14  # cadence preserved
    clock.days = 14 + 21
    assert R.purge(db) == 0 and len(PUB.servable_records(db)) == 2


@pytest.mark.parametrize("failure", [
    down, lambda r: httpx.Response(403), lambda r: httpx.Response(200, json={}),
    lambda r: httpx.Response(200, content=b"not json", headers={"content-type": "application/json"}),
    lambda r: httpx.Response(503) if r.url.path.endswith("/videos") else youtube_api(VIDS)(r),
])
def test_failed_attempts_never_reset_timestamps(env, clock, failure):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    refreshed, success = {r.id: r.refreshed_at for r in records(db)}, source(db).last_success_at
    for day in (14, 21):
        clock.days = day
        code, _ = sync(settings, db, failure)
        assert code == 1
        assert {r.id: r.refreshed_at for r in records(db)} == refreshed
        row = source(db)
        assert row.last_success_at == success and row.last_attempt_at == clock.base + timedelta(days=day)
        assert row.next_due_at <= clock.base + timedelta(days=day)  # retried at the next weekly run


def test_oembed_failures_are_not_a_refresh(env, clock):
    settings, db = env
    settings = settings.model_copy(update={"youtube_api_key": None})
    job = J.SyncJob(settings, db, index_validator=validator_ok)
    titles = {"AAAAAAAAAAA": "First video", "BBBBBBBBBBB": "Second video"}
    router = Router(**{"/oembed": oembed(titles=titles)})
    with router.fetcher(settings) as f:
        job.locked(lambda j: M.import_videos(j, f, [f"https://youtu.be/{v}" for v in titles]))
    before, success = {r.external_id: r.refreshed_at for r in records(db)}, source(db).last_success_at
    clock.days = 14
    assert sync(settings, db, down)[0] == 1  # every check failed
    assert source(db).last_success_at == success and {r.external_id: r.refreshed_at for r in records(db)} == before
    clock.days = 15
    sync(settings, db, oembed(titles=titles, flaky={"AAAAAAAAAAA"}))  # one succeeds, one fails
    after = {r.external_id: r.refreshed_at for r in records(db)}
    assert after["AAAAAAAAAAA"] == before["AAAAAAAAAAA"] and after["BBBBBBBBBBB"] > before["BBBBBBBBBBB"]
    assert source(db).last_success_at == success and source(db).next_due_at <= clock.base + timedelta(days=15)


def test_oembed_mode_does_not_carry_forward_unrefreshed_api_fields(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    clock.days = 14
    sync(settings.model_copy(update={"youtube_api_key": None}), db, oembed(titles={v: t for v, (_, t) in VIDS.items()}))
    newest = [r for r in records(db, record_type="video") if r.version == 2]
    assert len(newest) == 2
    assert all(r.published_on is None and not {"duration_s", "playlists", "languages"} & set(r.media) for r in newest)


def test_changed_content_does_not_extend_the_old_version(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    renamed = {**VIDS, "VVVVVVVVVV1": ("2026-10-01", "Renamed video")}
    for day in (14, 28):
        clock.days = day
        sync(settings, db, youtube_api(renamed))
    old, new = sorted(records(db, external_id="VVVVVVVVVV1"), key=lambda r: r.version)
    assert (old.status, new.status) == ("verified", "pending_review")
    assert old.refreshed_at < new.refreshed_at and not R.servable(old, clock.base + timedelta(days=28))
    assert old.id not in PUB.active_publication(db).record_ids
    clock.days = 29.5
    assert R.purge(db) == 1
    assert [r.title for r in records(db, external_id="VVVVVVVVVV1")] == ["Renamed video"]


# --------------------------------------------------------------------------- expiry and deletion
def test_repeated_failures_hide_then_delete_everything_then_recover(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    assert PUB.active_publication(db).record_count == 2
    for day in (14, 21, 28):  # the scheduled attempt and both weekly retries fail
        clock.days = day
        assert sync(settings, db, down)[0] == 1
    assert PUB.active_publication(db).record_count == 0  # hidden since day 22
    assert len(records(db, record_type="video")) == 2
    assert R.report(db)["hidden_not_yet_deleted"] == 2
    clock.days = 29.1
    assert sync(settings, db, down)[0] == 1  # YouTube is still failing: deletion happens anyway
    assert records(db, record_type="video") == []
    row = source(db)
    assert row.content_hash is None and row.cursor is None
    with db.session() as s:
        assert all(p.record_ids == [] and p.digest == PUB.digest_of([]) for p in s.scalars(select(KnowledgePublication)))
    with pytest.raises(ValueError, match="No earlier publication"):
        for _ in range(5):
            PUB.rollback(db)
    assert PUB.active_publication(db).record_count == 0

    clock.days = 35  # YouTube works again with exactly the same content
    assert sync(settings, db, youtube_api(VIDS))[0] == 0
    rows = records(db, record_type="video")
    assert {r.external_id for r in rows} == set(VIDS)
    assert all(r.refreshed_at == clock.base + timedelta(days=35) for r in rows)
    assert PUB.active_publication(db).record_count == 2


@pytest.mark.parametrize("status", ["verified", "pending_review", "conflict", "rejected", "superseded", "withdrawn", "historical"])
def test_every_retained_status_is_deleted(env, clock, status):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    with db.session() as s:
        for r in s.scalars(select(OfficialRecord)):
            r.status, r.refreshed_at = status, None  # no refresh time: the first fetch time applies
    clock.days = 28.9
    assert R.purge(db) == 0
    clock.days = 29
    assert R.purge(db) == 2 and records(db) == []


def test_independent_records_and_transcripts_survive(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS), force=(YT, "official-accounts"))
    job = J.SyncJob(settings, db, index_validator=validator_ok)
    job.locked(lambda j: M.import_transcript(j, "VVVVVVVVVV1", VTT, "human", "en"))
    job.locked(lambda j: M.import_transcript(j, "VVVVVVVVVV2", VTT.replace(b"Open the", b"Launch the").replace(b"Next,", b"Then"),
                                                "human", "en", "Title from the office"))
    for r in records(db, record_type="transcript"):
        J.review_record(db, r.id, "verified", "content reviewer")
    J.SyncJob(settings, db, index_validator=validator_ok).run(trigger="manual", publish_only=True)
    keep = {r.id for r in records(db) if r.record_type != "video"}
    first = PUB.active_publication(db)
    corpus = (settings.knowledge_corpus_dir / "chunks.jsonl").read_bytes()
    clock.days = 400
    assert R.purge(db) == 2
    left = records(db)
    assert {r.id for r in left} == keep and {r.record_type for r in left} == {"transcript", "account_profile"}
    api_text = [t for _, t in VIDS.values()] + [d for d, _ in VIDS.values()]
    dump = json.dumps([[str(v) for v in r.__dict__.values()] for r in left])
    assert not [x for x in api_text if x in dump]  # transcripts hold no API title or date
    assert {r.title for r in left if r.record_type == "transcript"} == {"Official Digi Yatra video transcript",
                                                                       "Title from the office"}
    pub = PUB.active_publication(db)
    assert pub.id == first.id and set(pub.record_ids) == keep and pub.digest != first.digest
    assert {r.id for r in PUB.publication_records(db, pub)} == keep  # still consistent and publishable
    assert (settings.knowledge_corpus_dir / "chunks.jsonl").read_bytes() == corpus


def test_rollback_after_deletion_keeps_other_records(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS), force=(YT, "official-accounts"))
    old = PUB.active_publication(db)
    account = records(db, record_type="account_profile")[0]
    J.review_record(db, account.id, "revoked", "content reviewer")
    J.SyncJob(settings, db, index_validator=validator_ok).run(trigger="manual", publish_only=True)
    clock.days = 30  # nothing has cleaned up yet: rollback must do it before re-activating
    target = PUB.rollback(db)
    served = PUB.publication_records(db, target)
    assert target.id == old.id and account.id in {r.id for r in served}
    assert not [r for r in served if R.is_api_derived(r)] and records(db, record_type="video") == []


def test_purge_never_repairs_an_already_invalid_publication(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS), force=(YT, "official-accounts"))
    with db.session() as s:
        s.scalar(select(OfficialRecord).where(OfficialRecord.record_type == "account_profile")).content_hash = "0" * 64
    clock.days = 30
    assert R.purge(db) == 2
    with pytest.raises(ValueError, match="digest mismatch"):
        PUB.publication_records(db, PUB.active_publication(db))


def test_deletion_during_publication_validation_is_detected(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    with db.session() as s:
        s.scalar(select(KnowledgePublication)).digest = "stale"  # forces a new publication

    def validate(_records):
        clock.days = 30
        R.purge(db)

    with pytest.raises(RuntimeError, match="changed during publication"):
        PUB.publish(db, None, validate)


def test_returned_or_reverted_video_becomes_reviewable(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    sync(settings, db, youtube_api({"VVVVVVVVVV1": VIDS["VVVVVVVVVV1"]}))
    assert records(db, external_id="VVVVVVVVVV2")[0].status == "withdrawn"
    clock.days = 1
    sync(settings, db, youtube_api(VIDS))
    rows = records(db, external_id="VVVVVVVVVV2")
    assert [(r.status, r.refreshed_at) for r in rows] == [("pending_review", clock.base + timedelta(days=1))]


# --------------------------------------------------------------------------- serving, index files, API
def real_index(settings, db, index_dir):
    from ingestion.corpus import load_corpus

    chunks, corpus = load_corpus(settings.knowledge_corpus_dir)
    pub = PUB.active_publication(db)
    return PUB.build_index(settings, index_dir, chunks, corpus, PUB.publication_records(db, pub), pub), len(chunks)


def test_request_time_check_needs_no_database_job_or_rebuild(env, clock):
    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    index, base = real_index(settings, db, settings.index_dir)
    retriever = build_retriever(settings, index)
    hit = retriever.related_videos("Show me a registration video")[0]
    assert hit.doc_title == TITLE
    db.engine.dispose()
    clock.days = 21.9
    assert retriever.related_videos("Show me a registration video")
    clock.days = 22
    assert retriever.related_videos("Show me a registration video") == []
    assert retriever.lookup(hit.chunk_id) is None
    assert not [h for h in retriever.search("register Digi Yatra video") if h.extra.get("source_kind") == "video"]
    assert retriever.search("Is Digi Yatra mandatory?")  # the approved corpus keeps working
    assert base == 176  # 119 original chunks + 57 primary chunks


def test_api_removes_lapsed_data_and_index_files_without_chat_job_or_youtube(env, clock, monkeypatch):
    from app.main import create_app, enforce_retention
    from app.sync.fetcher import SecureFetcher

    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    index, base = real_index(settings, db, settings.index_dir)
    data = settings.index_dir.parent

    def copies():  # LanceDB compresses larger tables, so open every index copy instead of searching bytes
        return {p.name: any(c["doc_title"] == TITLE for c in KnowledgeIndex(p).all_chunks())
                for p in data.iterdir() if (p / "index_meta.json").exists()}

    assert copies() == {settings.index_dir.name: True}
    monkeypatch.setattr(PUB, "PRUNE_GRACE_S", 0)
    monkeypatch.setattr(SecureFetcher, "__init__", lambda *a, **k: pytest.fail("no external request is allowed"))
    app = create_app(settings, llm=FakeSarvam().client())
    with TestClient(app):  # start-up pass: data is fresh, nothing changes
        time.sleep(0.5)
        assert app.state.retriever.chunk_count == base + 2
        clock.days = 22
        enforce_retention(app)  # the hourly pass
        assert app.state.retriever.chunk_count == base and len(records(db, record_type="video")) == 2
        deadline = time.monotonic() + 10
        while settings.index_dir.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert list(copies().values()) == [False]  # the start-up index is gone; the only copy left is clean
        clock.days = 29
        enforce_retention(app)
        assert records(db, record_type="video") == [] and app.state.published_knowledge.last_error is None
    app.state.db.engine.dispose()


def test_api_startup_enforces_deadline_even_when_serving_is_disabled(env, clock):
    from app.main import create_app

    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    real_index(settings, db, settings.index_dir)
    leftover = settings.index_dir.parent / f"{settings.index_dir.name}-pub9-dead-{os.getpid()}"
    leftover.mkdir()
    clock.days = 29
    app = create_app(settings.model_copy(update={"official_knowledge_serving_enabled": False}), llm=FakeSarvam().client())
    with TestClient(app):
        deadline = time.monotonic() + 10
        while records(db, record_type="video") and time.monotonic() < deadline:
            time.sleep(0.1)
        assert records(db, record_type="video") == [] and not leftover.exists()


def test_cleanup_failure_is_contained_and_retried(env, clock, monkeypatch):
    from app.main import create_app, enforce_retention

    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    real_index(settings, db, settings.index_dir)
    app = create_app(settings, llm=FakeSarvam().client())
    clock.days = 29
    real = R.purge
    monkeypatch.setattr(R, "purge", lambda *_: (_ for _ in ()).throw(OSError("database unavailable")))
    enforce_retention(app)
    assert len(records(db, record_type="video")) == 2
    assert app.state.retriever.related_videos("Show me a registration video") == []  # hidden regardless
    monkeypatch.setattr(R, "purge", real)
    enforce_retention(app)
    assert records(db, record_type="video") == []
    app.state.db.engine.dispose()


def test_refresh_moves_the_serving_deadline_of_a_running_api(env, clock):
    from app.main import create_app, enforce_retention

    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    real_index(settings, db, settings.index_dir)
    app = create_app(settings, llm=FakeSarvam().client())
    clock.days = 14
    digest = PUB.active_publication(db).digest
    sync(settings, db, youtube_api(VIDS))
    assert PUB.active_publication(db).digest == digest  # same publication, later deadline
    enforce_retention(app)
    clock.days = 30
    assert app.state.retriever.related_videos("Show me a registration video")  # day 14 + 22 = day 36
    clock.days = 36
    assert app.state.retriever.related_videos("Show me a registration video") == []
    app.state.db.engine.dispose()


def test_rebuilding_an_index_in_place_leaves_no_old_version_on_disk(tmp_path):
    def chunk(i, text):
        return {"chunk_id": f"c{i}", "source_file": "f", "doc_title": text, "section": "s", "record_type": "section",
                "text": text, "embed_text": text, "approval_status": "approved", "order": i}

    index = KnowledgeIndex(tmp_path / "idx")
    index.build([chunk(1, "corpus text"), chunk(2, "DELETEDVIDEOTITLE")], LexicalEmbedder())
    assert files_containing(tmp_path, "DELETEDVIDEOTITLE")
    index.build([chunk(1, "corpus text")], LexicalEmbedder())
    assert files_containing(tmp_path, "DELETEDVIDEOTITLE") == []
    assert Retriever(index, index.load_embedder()).chunk_count == 1


# --------------------------------------------------------------------------- copies outside the database
def test_exports_bundles_and_review_files_hold_no_api_metadata(env, clock, tmp_path):
    from app.sync.review import build_groups, write_report
    from app.sync.transfer import _digest, export_bundle, import_bundle

    settings, db = env
    sync(settings.model_copy(update={"knowledge_auto_publish_enabled": False}), db, youtube_api(VIDS),
         force=(YT, "official-accounts"))
    out = tmp_path / "copies"
    assert export_bundle(db, out / "bundle.json")["records"] == len(records(db, record_type="account_profile"))
    groups = build_groups(db, settings.knowledge_corpus_dir)
    write_report(groups, out / "review")
    assert set(next(g for g in groups if g["source_id"] == YT)["record_ids"]) == {r.id for r in records(db, record_type="video")}
    for needle in (*VIDS, *(t for _, t in VIDS.values()), "Step-by-step guide"):
        assert files_containing(out, needle) == []
    # An older bundle that still contains a video: its record is skipped.
    bundle = json.loads((out / "bundle.json").read_text())
    bundle["records"] = [{**bundle["records"][0], "platform": "youtube", "record_type": "video", "record_key": "old"}]
    bundle["sha256"] = _digest({k: bundle[k] for k in ("format", "sources", "records")})
    (out / "old.json").write_text(json.dumps(bundle))
    summary = import_bundle(db, out / "old.json")
    assert summary["youtube_api_records_skipped"] == 1 and summary["records_added"] == 0


def test_video_source_shows_the_exact_title_and_no_altered_excerpt(env, clock):
    from app.services.chat_service import _source

    settings, db = env
    sync(settings, db, youtube_api(VIDS))
    index, _ = real_index(settings, db, settings.index_dir)
    src = _source(1, build_retriever(settings, index).related_videos("Show me a registration video")[0])
    assert (src.title, src.snippet, src.published_on) == (TITLE, "", "2026-10-01")
    undated = records(db, record_type="video")[0]
    undated.published_on = None
    assert PUB.record_chunk(undated, 0)["as_of"] is None  # our fetch date is never shown as a publication date


def test_operator_can_delete_all_api_data(env, clock, monkeypatch, capsys):
    from app import cli

    settings, db = env
    sync(settings, db, youtube_api(VIDS), force=(YT, "official-accounts"))
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    for args, deleted in ((["youtube-retention"], 0), (["youtube-retention", "--delete-all"], 2)):
        with pytest.raises(SystemExit) as done:
            cli.main(args)
        assert done.value.code in (0, None)
        assert json.loads(capsys.readouterr().out)["deleted"] == deleted
    assert {r.record_type for r in records(db)} == {"account_profile"}


def test_margins_match_the_policy_and_browser_history():
    history = (Path(__file__).parents[3] / "frontend/src/lib/chat/history.ts").read_text()
    assert f"RETENTION_DAYS = {R.BROWSER_HISTORY.days};" in history
    assert timedelta(days=21) < R.SERVE_FOR  # the day-14 refresh and its day-21 retry both come first
    assert R.SERVE_FOR + R.BROWSER_HISTORY <= R.DELETE_AFTER < timedelta(days=30)


def test_video_titles_never_reach_models_or_server_context(tmp_path):
    from evaluation.expanded import _offline_app

    app, _calls, _ = _offline_app(tmp_path)
    service, sent = app.state.chat_service, []
    real = service._call_llm

    async def spy(messages, *args, **kwargs):
        sent.append(json.dumps(messages, ensure_ascii=False))
        return await real(messages, *args, **kwargs)

    service._call_llm = spy
    with TestClient(app) as client:
        ask = {"conversation_id": "video-context-01", "provider": "sarvam", "locale": "en"}
        answer = client.post("/api/v1/chat", json={**ask, "message": "How do I register? Show me a video"}).json()["answer"]
        title = answer.split("“")[1].split("”")[0]
        for conversation in ("video-context-01", "video-context-02"):  # known, then unknown to the server
            client.post("/api/v1/chat", json={**ask, "conversation_id": conversation, "message": "How do I add my child?",
                                              "history": [{"role": "user", "content": "How do I register?"},
                                                          {"role": "assistant", "content": answer}]})
    assert title and len(sent) >= 2 and not [m for m in sent if title in m]
