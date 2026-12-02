"""Knowledge publication: verified official records -> versioned, validated LanceDB index.

PostgreSQL is the durable source of truth (records + immutable publications). Each API
process builds its own local index for the active publication in a fresh directory and
swaps its retriever only after the build validated, so a request is always served by one
complete index (old or new) and multiple instances never see a partially published index.
The API reads PostgreSQL only; it never contacts an external source.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

from sqlalchemy import select, text, update

from app.db.models import KnowledgePublication, OfficialRecord
from app.db.session import Database, utcnow
from app.rag.embeddings import LexicalEmbedder
from app.rag.multilingual import normalize_question
from app.rag.store import META_FILE, OFFICIAL, KnowledgeIndex
from app.sync import retention
from app.sync.aviation import STAT

log = logging.getLogger(__name__)

OFFICIAL_PREFIX = "official:"
INDEX_SCHEMA = "2026-12-01-eligibility-v6"
SERVABLE = "verified"
PRUNE_GRACE_S = 60
TIME_SENSITIVE_TOPICS = {"international_trial", "airport_coverage", "announcements", "policy"}


def record_chunk(r: OfficialRecord, order: int) -> dict:
    body = r.body
    text = f"Q: {r.question}\nA: {body}" if r.question else body
    # Hindi records also carry the shared English concept normalisation so the ASCII
    # lexical index (and BM25) can match English, Hindi and Hinglish questions alike.
    embed = " ".join(x for x in (r.title, r.category or "", r.question or "", body) if x)
    kind = r.source_kind or ("faq" if r.question else (
        "government" if r.authority in ("official_government", "official_press") else "website"))
    if kind == "video":
        embed += f" official video tutorial youtube watch {r.topic.replace('_', ' ')}"
    elif kind == "account_profile":
        embed += " follow official announcements updates social media channel account"
    elif kind == "social_post":
        embed += f" official announcement social media post {r.topic.replace('_', ' ')}"
    if r.language == "hi" or kind in ("video", "transcript"):
        embed = f"{embed}\n{normalize_question(embed)}"
    return {
        "chunk_id": f"official-{r.id}-{r.content_hash[:12]}",
        "record_id": f"official-record-{r.id}",
        "source_file": f"{OFFICIAL_PREFIX}{r.source_id.split(':')[0]}",
        "doc_title": r.title[:300],
        "section": (r.category or r.title)[:200],
        "record_type": "faq" if r.question else (r.record_type if r.record_type in ("video", "transcript",
                                                                                    "social_post", "account_profile") else "section"),
        "question": r.question,
        "text": text,
        "embed_text": embed,
        "approval_status": "approved",          # verified official evidence (category B), not manifest-approved
        "category": r.topic,
        # Never present our fetch date as a YouTube publication date.
        "as_of": r.published_on or r.updated_on or (None if kind == "video" else r.extracted_at.date().isoformat()),
        "verification_status": "verified",
        "content_hash": r.content_hash,
        "time_sensitive": r.topic in TIME_SENSITIVE_TOPICS or bool(r.expires_on) or kind == "social_post",
        "conflict_ids": [],
        # Social/video/transcript records already carry their verified permalink (incl. &t=SECONDS).
        "urls": [r.url if r.source_kind else
                 r.url + (f"#{r.anchor}" if r.anchor and re.fullmatch(r"[\w-]{1,80}", r.anchor) else "")],
        "order": 1_000_000 + order,
        "effective_from": r.effective_from,
        "expires_on": r.expires_on,
        "language": r.language,
        "source_kind": kind,
        "platform": r.platform,
        "start_s": str(r.start_s) if r.start_s is not None else None,
        "retain_until": until.isoformat(timespec="seconds") if (until := retention.serve_until(r)) else None,
        "source_id": r.source_id, "source_tier": OFFICIAL, "document_type": kind, "authority": r.authority,
        # Only a date stated by the source may outrank the primary document; never our own fetch date.
        "publication_date": r.updated_on or r.published_on, "source_version": str(r.version),
        "applicable_topics": [r.topic],
    }


def digest_of(rows: list[OfficialRecord]) -> str:
    return hashlib.sha256(json.dumps(sorted([r.id, r.content_hash] for r in rows)).encode()).hexdigest()


def servable_records(db: Database) -> list[OfficialRecord]:
    with db.session() as s:
        rows = s.scalars(select(OfficialRecord).where(OfficialRecord.status == SERVABLE)
                         .order_by(OfficialRecord.source_id, OfficialRecord.id))
        return [r for r in rows if retention.servable(r)]


def active_publication(db: Database) -> KnowledgePublication | None:
    with db.session() as s:
        return s.scalar(select(KnowledgePublication).where(KnowledgePublication.status == "active"))


def publication_records(db: Database, pub: KnowledgePublication | None) -> list[OfficialRecord]:
    if pub is None or not pub.record_ids:
        return []
    with db.session() as s:
        rows = list(s.scalars(select(OfficialRecord).where(OfficialRecord.id.in_(pub.record_ids))
                              .order_by(OfficialRecord.source_id, OfficialRecord.id)))
    if digest_of(rows) != pub.digest:
        raise ValueError("Publication digest mismatch (records changed after publication)")
    return [r for r in rows if retention.servable(r)]


def serving_version(pub: KnowledgePublication | None, records: list[OfficialRecord]) -> str | None:
    """Identity of a served index: the publication plus its retention deadlines, so that a refresh, a
    lapse or a deletion rebuilds the index even when the published set itself is unchanged."""
    stamps = [[r.id, until.isoformat()] for r in records if (until := retention.serve_until(r))]
    if pub is None or not stamps:
        return pub.digest if pub else None
    return hashlib.sha256(json.dumps([pub.digest, stamps]).encode()).hexdigest()


def document_records(records: list[OfficialRecord]) -> list[OfficialRecord]:
    """Publication membership includes statistics, which are served from PostgreSQL."""
    return [r for r in records if r.record_type != STAT]


def build_index(settings, index_dir: Path, base_chunks: list[dict], corpus: dict,
                records: list[OfficialRecord], pub: KnowledgePublication | None) -> KnowledgeIndex:
    """Build base corpus + published records into ``index_dir`` and validate the result."""
    documents = document_records(records)
    chunks = list(base_chunks) + [record_chunk(r, i) for i, r in enumerate(documents)]
    index = KnowledgeIndex(index_dir, settings.index_table)
    index.build(chunks, LexicalEmbedder(), extra_meta={
        "embedder_reason": "lexical (official publication build)", "corpus_sha256": corpus["corpus_sha256"],
        "phrases_sha256": corpus.get("phrases_sha256"), "eligibility_sha256": corpus.get("eligibility_sha256"),
        "requested_provider": settings.embedding_provider, "index_schema": INDEX_SCHEMA,
        "publication_id": pub.id if pub else None, "publication_digest": pub.digest if pub else None,
        "official_records": len(documents), "base_chunk_count": len(base_chunks),
        "serving_version": serving_version(pub, records),
        "api_derived_records": sum(map(retention.is_api_derived, records)),
    })
    meta = index.meta()
    if meta["chunk_count"] != len(chunks):
        raise ValueError("Index validation failed (chunk count)")
    return index


def publish(db: Database, run_id: int | None, validate) -> tuple[KnowledgePublication | None, bool]:
    """Create a new active publication if the verified set changed. ``validate(records)`` must
    build a complete index (raises on failure) BEFORE the publication becomes active."""
    records = servable_records(db)
    digest = digest_of(records)
    current = active_publication(db)
    if current and current.digest == digest:
        return current, False
    validate(records)
    with db.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            s.execute(text("LOCK TABLE knowledge_publication IN EXCLUSIVE MODE"))
        present = list(s.scalars(select(OfficialRecord).where(OfficialRecord.id.in_([r.id for r in records]))))
        if digest_of(present) != digest:  # e.g. a retention deletion while the index was being validated
            raise RuntimeError("Records changed during publication; run it again")
        s.execute(update(KnowledgePublication).where(KnowledgePublication.status == "active")
                  .values(status="superseded"))
        s.flush()
        pub = KnowledgePublication(created_at=utcnow(), status="active", digest=digest,
                                   record_ids=[r.id for r in records], record_count=len(records), run_id=run_id)
        s.add(pub)
    return pub, True


def rollback(db: Database, to_id: int | None = None) -> KnowledgePublication:
    """Re-activate an earlier publication (default: the one before the active one). Its records must
    still match its digest. The API picks it up through the normal version check (no redeploy).
    Overdue YouTube API data is deleted first, so a rollback can never bring it back."""
    retention.purge(db)
    with db.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            s.execute(text("LOCK TABLE knowledge_publication IN EXCLUSIVE MODE"))
        active = s.scalar(select(KnowledgePublication).where(KnowledgePublication.status == "active"))
        if to_id is None:
            q = select(KnowledgePublication).where(KnowledgePublication.status == "superseded")
            if active is not None:
                q = q.where(KnowledgePublication.id < active.id)
            target = s.scalar(q.order_by(KnowledgePublication.id.desc()).limit(1))
        else:
            target = s.get(KnowledgePublication, to_id)
        if target is None or target.status == "active":
            raise ValueError("No earlier publication to roll back to")
        rows = list(s.scalars(select(OfficialRecord).where(OfficialRecord.id.in_(target.record_ids or [-1]))))
        if digest_of(rows) != target.digest:
            raise ValueError("Target publication no longer matches its records")
        if active is not None:
            active.status = "superseded"
            s.flush()
        target.status = "active"
        return target


class PublishedKnowledge:
    """API-side, version-aware index refresh. Checks the active publication at most every
    ``official_knowledge_refresh_check_s`` seconds, triggered lazily by chat traffic (no
    background polling loop), and rebuilds in a worker thread."""

    def __init__(self, settings, db: Database, swap, current: dict | None):
        self.s, self.db, self.swap = settings, db, swap
        self.version = (current or {}).get("serving_version") or (current or {}).get("publication_digest")
        self._refresh_lock = threading.Lock()
        self._checked = time.monotonic()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self.last_error: str | None = None

    def maybe_refresh(self) -> None:
        now = time.monotonic()
        if now - self._checked < self.s.official_knowledge_refresh_check_s:
            return
        with self._lock:
            if self._worker and self._worker.is_alive():
                return
            self._checked = now
            self._worker = threading.Thread(target=self.refresh, name="knowledge-refresh", daemon=True)
            self._worker.start()

    def refresh(self) -> bool:
        with self._refresh_lock:  # chat-triggered and hourly refreshes never build at the same time
            return self._refresh()

    def _refresh(self) -> bool:
        from app.rag.factory import build_retriever
        from ingestion.corpus import load_corpus

        try:
            pub = active_publication(self.db)
            records = publication_records(self.db, pub)
            digest = serving_version(pub, records)
            if digest == self.version:
                return False
            chunks, corpus = load_corpus(self.s.knowledge_corpus_dir,
                                         production=self.s.environment == "production")
            parent = self.s.index_dir.parent
            target = parent / f"{self.s.index_dir.name}-pub{pub.id if pub else 0}-{(digest or 'base')[:8]}-{os.getpid()}"
            if target.exists():
                shutil.rmtree(target)
            index = build_index(self.s, target, chunks, corpus, records, pub)
            retriever = build_retriever(self.s, index)
            self.swap(retriever, index.meta())
            self.version = digest
            self.last_error = None
            self._prune(parent, target)
            log.info("Knowledge publication %s active: %d official records", pub.id if pub else None, len(records))
            return True
        except Exception as exc:  # noqa: BLE001 - keep serving the last complete index
            self.last_error = type(exc).__name__
            log.warning("knowledge refresh failed error=%s (serving previous index)", type(exc).__name__)
            return False

    def _prune(self, parent: Path, current: Path) -> None:
        """Remove every older index copy of this process after a short grace period for in-flight
        requests. The start-up index goes too if it holds YouTube API data (``ensure-index`` rebuilds it
        at the next start)."""
        olds = [p for p in parent.glob(f"{self.s.index_dir.name}-pub*-{os.getpid()}") if p != current]
        base_meta = self.s.index_dir / META_FILE
        if base_meta.exists() and json.loads(base_meta.read_text()).get("api_derived_records"):
            olds.append(self.s.index_dir)

        def remove() -> None:
            for p in olds:
                shutil.rmtree(p, ignore_errors=True)

        timer = threading.Timer(PRUNE_GRACE_S, remove)
        timer.daemon = True
        timer.start()


def remove_leftover_indexes(settings) -> None:
    """At API start, before anything is served: drop index copies left behind by an earlier process."""
    parent = settings.index_dir.parent
    for pattern in (f"{settings.index_dir.name}-pub*", "pubcheck-*"):
        for path in parent.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)
