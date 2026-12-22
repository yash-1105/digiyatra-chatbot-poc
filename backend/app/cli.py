"""Command-line tools.

    python -m app.cli ingest                 parse knowledge/raw -> knowledge/curated (+report)
    python -m app.cli approve-source FILE --sha256 HASH --approver NAME   record approval of a primary document
    python -m app.cli export-production-corpus --out DIR   approved-only corpus (packaging)
    python -m app.cli index                  build LanceDB index from the deployment corpus (knowledge/deploy)
    python -m app.cli ensure-index           build the index only if missing or built from a different corpus
                                             (container start-up: deterministic rebuild, no raw files needed)
    python -m app.cli reindex                ingest + full rebuild (use after editing the manifest)
    python -m app.cli reindex-file FILE      re-ingest and replace one document's chunks
    python -m app.cli delete FILE            remove one document's chunks from the index
    python -m app.cli query "text" [-k 5]    show retrieval results with scores
    python -m app.cli stats                  index statistics
    python -m app.cli probe-embeddings       check whether the key can use Sarvam embeddinggemma-2
    python -m app.cli db-upgrade             apply database migrations (Alembic) to DATABASE_URL
    python -m app.cli sync-run [--source ID ...]   official-source synchronisation (short-lived; exits when done)
    python -m app.cli sync-status | sync-pending | sync-publish
    python -m app.cli sync-enable ID | sync-disable ID | sync-import ID --file CAPTURE
    python -m app.cli sync-review RECORD verified|rejected|revoked --reviewer NAME
    python -m app.cli production-import FILE [--dry-run] | production-verify FILE   self-hosting migration
    python -m app.cli create-admin [--email admin@gmail.com] [--reset-password]
                                             create the administrator; prompts for the password (not echoed)
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from collections.abc import Callable

from app.config import PROJECT_DIR, get_settings
from app.logging_config import configure_logging
from app.rag.factory import (
    build_retriever,
    choose_index_embedder,
    query_embedder,
    sarvam_embedder,
)
from app.rag.store import KnowledgeIndex
from ingestion.pipeline import run_pipeline


def _load_chunks(settings) -> tuple[list[dict], dict]:
    from ingestion.corpus import load_corpus

    try:
        return load_corpus(settings.knowledge_corpus_dir, production=settings.environment == "production")
    except (FileNotFoundError, ValueError) as exc:
        sys.exit(str(exc))


def cmd_ingest(settings) -> None:
    from ingestion.corpus import export_corpus

    r = run_pipeline(settings.knowledge_raw_dir, settings.knowledge_curated_dir, settings.approval_manifest)
    info = export_corpus(r, settings.approval_manifest, settings.knowledge_corpus_dir)
    print(f"Deployment corpus: {info['chunk_count']} chunks / {info['document_count']} documents, by tier "
          f"{info['chunks_by_tier']} -> {settings.knowledge_corpus_dir} (sha256 {info['corpus_sha256'][:12]}…)")
    if pending := info["approval"]["local_test_documents"]:
        print(f"LOCAL TESTING ONLY (approval pending, withheld from production): {', '.join(pending)}")
    by_status: dict[str, int] = {}
    for f in r.files:
        by_status[f.status] = by_status.get(f.status, 0) + 1
    print(f"Files: {len(r.files)}  by status: {by_status}")
    print(f"Records: {len(r.records)}  chunks: {len(r.chunks)}  review items: {len(r.review_queue)}")
    print(f"Report: {settings.knowledge_curated_dir / 'ingestion_report.md'}")


def _publication(settings):
    """Active verified official-source publication (serving enabled + migrated DB), else (None, [])."""
    if not settings.official_knowledge_serving_enabled:
        return None, []
    from app.db.session import Database
    from app.sync.publish import active_publication, publication_records

    db = Database(settings.database_url)
    try:
        if not db.is_migrated():
            return None, []
        pub = active_publication(db)
        return pub, publication_records(db, pub)
    finally:
        db.engine.dispose()


def cmd_index(settings) -> None:
    from app.sync.publish import INDEX_SCHEMA, document_records, record_chunk, serving_version
    from app.sync.retention import is_api_derived

    chunks, corpus = _load_chunks(settings)
    pub, records = _publication(settings)
    embedder, reason = choose_index_embedder(settings)
    print(f"Embedder: {embedder.describe()['name']} ({reason})")
    index = KnowledgeIndex(settings.index_dir, settings.index_table)
    documents = document_records(records)
    all_chunks = chunks + [record_chunk(r, i) for i, r in enumerate(documents)]
    n = index.build(all_chunks, embedder, extra_meta={
        "embedder_reason": reason, "corpus_sha256": corpus["corpus_sha256"],
        "phrases_sha256": corpus.get("phrases_sha256"), "eligibility_sha256": corpus.get("eligibility_sha256"),
        "requested_provider": settings.embedding_provider, "index_schema": INDEX_SCHEMA,
        "publication_id": pub.id if pub else None, "publication_digest": pub.digest if pub else None,
        "official_records": len(documents), "base_chunk_count": len(chunks),
        "serving_version": serving_version(pub, records),
        "api_derived_records": sum(map(is_api_derived, records)),
    })
    meta = index.meta()
    print(f"Indexed {n} chunks ({len(chunks)} approved corpus + {len(documents)} verified official records) "
          f"from {meta['document_count']} documents into {settings.index_dir}")


def cmd_production(settings, args) -> int:
    from pathlib import Path

    from app.db.session import Database
    from app.sync.production_transfer import import_production, verify_production

    db = Database(settings.migration_database_url or settings.database_url)
    try:
        if args.cmd == "production-verify":
            result = verify_production(db, Path(args.bundle))
            print(json.dumps(result, indent=2))
            return 0 if result["ok"] else 1
        print(json.dumps(import_production(db, Path(args.bundle), dry_run=args.dry_run), indent=2, ensure_ascii=False))
        if not args.dry_run:
            print("Imported, not published. Run `sync-publish`, then `production-verify`.")
        return 0
    except (OSError, KeyError, ValueError) as exc:
        print(f"Production import stopped: {exc}")
        return 1
    finally:
        db.engine.dispose()


def cmd_analytics_retention(settings, dry_run: bool) -> int:
    from app.db.session import Database
    from app.services import analytics_retention

    if not dry_run and not settings.analytics_retention_enabled:
        print("Analytics retention is not enabled. After the owner approves the period, set ANALYTICS_RETENTION_ENABLED=true "
              f"(ANALYTICS_RETENTION_MONTHS={settings.analytics_retention_months}); use --dry-run to preview.")
        return 3
    db = Database(settings.database_url)
    try:
        if not db.is_migrated():
            print("Database is not initialised. Run `python -m app.cli db-upgrade` first.")
            return 3
        print(json.dumps(analytics_retention.purge(db, settings.analytics_retention_months, dry_run=dry_run), indent=2))
        return 0
    finally:
        db.engine.dispose()


def create_admin(
    settings, email: str, reset: bool, prompt: Callable[[str], str] = getpass.getpass, out=print
) -> int:
    """Interactive admin setup. The password is read with getpass (never echoed, never logged/stored in clear)."""
    from app.db.session import Database
    from app.services.auth import AuthService, validate_new_password

    db = Database(settings.migration_database_url or settings.database_url)  # accounts: schema owner only
    if not db.is_migrated():
        out("Database is not initialised. Run `python -m app.cli db-upgrade` first.")
        return 2
    out(f"{'Resetting password for' if reset else 'Creating'} administrator: {email}")
    for _ in range(3):
        pw = prompt("New administrator password: ")
        problems = validate_new_password(pw)
        if problems:
            out("Password " + "; ".join(problems) + ". Try again.")
            continue
        if prompt("Confirm password: ") != pw:
            out("Passwords did not match. Try again.")
            continue
        try:
            result = AuthService(db, 60, 60).create_or_reset_admin(email, pw, reset=reset)
        except ValueError as exc:
            out(str(exc))
            return 1
        finally:
            pw = ""  # noqa: F841 - drop the reference promptly
        out(f"Administrator {email} {result}. Only an Argon2id hash was stored.")
        return 0
    out("Too many failed attempts; nothing was changed.")
    return 1


def cmd_ensure_index(settings) -> int:
    """Idempotent start-up step: keep a valid index, rebuild when missing/stale. Never reads raw files."""
    from app.sync.publish import INDEX_SCHEMA, document_records, serving_version

    _, corpus = _load_chunks(settings)
    pub, records = _publication(settings)
    document_count = len(document_records(records))
    index = KnowledgeIndex(settings.index_dir, settings.index_table)
    reason = None
    if not index.exists():
        reason = "index missing"
    else:
        meta = index.meta()
        if meta.get("corpus_sha256") != corpus["corpus_sha256"]:
            reason = "built from a different corpus"
        elif meta.get("phrases_sha256") != corpus.get("phrases_sha256"):
            reason = "search phrases changed"
        elif meta.get("eligibility_sha256") != corpus.get("eligibility_sha256"):
            reason = "eligibility decisions changed"
        elif meta.get("requested_provider") != settings.embedding_provider:
            reason = "embedding provider setting changed"
        elif meta.get("index_schema") != INDEX_SCHEMA:
            reason = "index schema changed"
        elif meta.get("serving_version") != serving_version(pub, records):
            reason = "official knowledge publication or retention deadline changed"
        elif meta.get("chunk_count") != corpus["chunk_count"] + document_count:
            reason = "chunk count mismatch"
    if reason is None:
        print(f"Index OK: {corpus['chunk_count']} corpus chunks + {document_count} official records, "
              f"corpus {corpus['corpus_sha256'][:12]}… (no rebuild)")
        return 0
    print(f"Rebuilding index ({reason})")
    cmd_index(settings)
    return 0


def cmd_sync(settings, args) -> int:
    """Pipeline A commands. Never invoked by the chat API."""
    from pathlib import Path

    from app.db.session import Database
    from app.sync import job as J

    db = Database(settings.database_url)
    try:
        if not db.is_migrated():
            print("Database is not initialised. Run `python -m app.cli db-upgrade` first.")
            return 3
        from app.sync import retention

        # Runs for every sync command, even when network synchronisation is disabled.
        removed = retention.purge(db, everything=args.cmd == "youtube-retention" and args.delete_all)
        if args.cmd == "youtube-retention":
            print(json.dumps({"deleted": removed, **retention.report(db)}, indent=2))
            return 0
        if args.cmd == "sync-run":
            if not settings.official_source_lookup_enabled:
                print("OFFICIAL_SOURCE_LOOKUP_ENABLED=true is required for network synchronisation.")
                return 3
            code = J.SyncJob(settings, db).run(trigger=args.trigger, force=args.source)
            report = J.status_report(db, settings)
            print(json.dumps({"exit_code": code, "last_run": report["recent_runs"][:1],
                              "active_publication": report["active_publication"]}, indent=2, default=str))
            return code
        if args.cmd == "sync-publish":
            code = J.SyncJob(settings, db).run(trigger="manual", publish_only=True)
            print(json.dumps(J.status_report(db, settings)["active_publication"], indent=2))
            return code
        if args.cmd == "sync-rollback":
            from app.sync.publish import rollback

            pub = rollback(db, args.to)
            print(f"Publication {pub.id} is active again ({pub.record_count} records). API instances switch "
                  f"within OFFICIAL_KNOWLEDGE_REFRESH_CHECK_S.")
            return 0
        if args.cmd == "ops-report":
            from app.services.usage import UsageService

            J.sync_registry(db, settings)
            status = J.status_report(db, settings)
            report = {
                "knowledge": {k: status[k] for k in ("knowledge_counts", "verified_total", "verified_but_expired",
                                                     "pending_review_total", "active_publication", "youtube_retention",
                                                     "last_successful_sync", "next_scheduled_refresh",
                                                     "sources_due", "sources_failed", "schedule")},
                "last_runs": status["recent_runs"][:3],
                # Provider usage, tokens, estimated cost, latency, cache outcomes (aggregates only; no chat text).
                "usage": UsageService(db, settings).report(max(1, min(args.days, 90))),
            }
            print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
            return 0
        if args.cmd == "sync-status":
            J.sync_registry(db, settings)
            print(json.dumps(J.status_report(db, settings), indent=2, ensure_ascii=False, default=str))
        elif args.cmd == "sync-pending":
            print(json.dumps(J.pending_records(db), indent=2, ensure_ascii=False))
        elif args.cmd in ("sync-enable", "sync-disable"):
            J.sync_registry(db, settings)
            J.set_enabled(db, args.source_id, args.cmd == "sync-enable")
            print(f"{args.source_id}: {'enabled' if args.cmd == 'sync-enable' else 'disabled'}")
        elif args.cmd == "sync-import":
            blobs = []
            for name in args.file:
                path = Path(name)
                if not path.is_file() or path.stat().st_size > settings.sync_max_pdf_bytes:
                    raise ValueError(f"Capture missing or too large: {path.name}")
                blobs.append(path.read_bytes())
            result = J.SyncJob(settings, db).import_capture(args.source_id, blobs, url=args.url)
            print(json.dumps(result, indent=2))
            print("Capture stored; every resulting record requires review (sync-pending / sync-review-report).")
        elif args.cmd in ("sync-import-transcript", "sync-import-social", "sync-import-videos"):
            from app.sync import media

            path = Path(args.file)
            if not path.is_file() or path.stat().st_size > 5_000_000:
                raise ValueError("Import file missing or larger than 5 MB")
            data = path.read_bytes()
            job = J.SyncJob(settings, db)
            if args.cmd == "sync-import-transcript":
                result = job.locked(lambda j: media.import_transcript(j, args.video_id, data, args.kind, args.language, args.title))
            elif args.cmd == "sync-import-social":
                result = job.locked(lambda j: media.import_social(j, args.platform, data, args.handle))
            else:
                if not settings.official_source_lookup_enabled:
                    raise ValueError("OFFICIAL_SOURCE_LOOKUP_ENABLED=true is required (oEmbed verification)")
                from app.sync.fetcher import SecureFetcher

                with SecureFetcher(settings) as fetcher:
                    result = job.locked(lambda j: media.import_videos(j, fetcher, data.decode("utf-8", "replace").split()))
            print(json.dumps(result, indent=2, ensure_ascii=False))
            print("Imported records require review (sync-review-report), then sync-publish.")
        elif args.cmd == "sync-export":
            from app.sync.transfer import export_bundle

            print(json.dumps(export_bundle(db, Path(args.out)), indent=2))
        elif args.cmd == "sync-import-bundle":
            from app.sync.transfer import import_bundle

            print(json.dumps(import_bundle(db, Path(args.bundle), dry_run=args.dry_run, as_pending=args.as_pending), indent=2))
            if not args.dry_run:
                print("Insert-only import done. Review with sync-review-report, then run sync-publish.")
        elif args.cmd == "sync-review-report":
            from app.sync.review import build_groups, write_report

            groups = build_groups(db, settings.knowledge_corpus_dir)
            md, sheet = write_report(groups, Path(args.out))
            print(f"{sum(len(g['record_ids']) for g in groups)} pending records in {len(groups)} groups")
            print(f"Report (private): {md}\nDecision sheet: {sheet}")
        elif args.cmd == "sync-review-apply":
            import re as _re

            from app.sync.review import apply_sheet

            if not _re.fullmatch(r"[\w .@-]{1,80}", args.reviewer):
                raise ValueError("Invalid reviewer name")
            print(json.dumps(apply_sheet(db, Path(args.sheet), args.reviewer), indent=2))
            print("Run `sync-publish` to publish the verified set.")
        elif args.cmd == "sync-review":
            if args.record.startswith("source:"):
                n = J.review_source(db, args.record[7:], args.decision, args.reviewer)
                print(f"{n} record(s) of {args.record[7:]}: {args.decision}. Run `sync-publish` to publish.")
            else:
                J.review_record(db, int(args.record), args.decision, args.reviewer)
                print(f"Record {args.record}: {args.decision}. Run `sync-publish` to publish the verified set.")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Sync command failed: {exc}")
        return 1
    finally:
        db.engine.dispose()


def main(argv: list[str] | None = None) -> None:
    configure_logging()
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest")
    ap = sub.add_parser("approve-source", help="Record a named person's approval of a primary document")
    ap.add_argument("file")
    ap.add_argument("--sha256", required=True, help="Full SHA-256 of the exact file that was reviewed")
    ap.add_argument("--approver", required=True, help="Real name/role of the person approving production use")
    ap.add_argument("--basis", help="How the approval was given and what it covers (kept in the private manifest)")
    pc = sub.add_parser("export-production-corpus", help="Write the approved-only corpus (used for packaging)")
    pc.add_argument("--out", required=True)
    sub.add_parser("index")
    sub.add_parser("ensure-index")
    sub.add_parser("reindex")
    rf = sub.add_parser("reindex-file")
    rf.add_argument("file")
    d = sub.add_parser("delete")
    d.add_argument("file")
    q = sub.add_parser("query")
    q.add_argument("text")
    q.add_argument("-k", type=int, default=5)
    sub.add_parser("stats")
    sub.add_parser("probe-embeddings")
    sub.add_parser("db-upgrade")
    from app.services.knowledge import SOURCES

    verify = sub.add_parser("knowledge-verify")
    verify.add_argument("source_id", choices=sorted(SOURCES))
    verify.add_argument("--file", help="Operator-authenticated HTTPS capture for manual review")
    review = sub.add_parser("knowledge-review")
    review.add_argument("revision", type=int)
    review.add_argument("decision", choices=("published", "rejected", "revoked"))
    review.add_argument("--reviewer", required=True)
    sub.add_parser("knowledge-inventory")
    show = sub.add_parser("knowledge-inspect")
    show.add_argument("revision", type=int)
    sub.add_parser("faq-version")
    faq_source = sub.add_parser("faq-source")
    faq_source.add_argument("chunk_id")
    faq_publish = sub.add_parser("faq-publish")
    faq_publish.add_argument("bundle")
    faq_revoke = sub.add_parser("faq-revoke")
    faq_revoke.add_argument("question")
    faq_revoke.add_argument("--locale", choices=("en", "hi"), required=True)
    sr = sub.add_parser("sync-run")
    sr.add_argument("--source", action="append", help="Force-refresh these registered source IDs only")
    sr.add_argument("--trigger", default="schedule", choices=("schedule", "manual", "initial"))
    rb = sub.add_parser("sync-rollback")
    rb.add_argument("--to", type=int, help="Publication id (default: the previous one)")
    ops = sub.add_parser("ops-report")
    ops.add_argument("--days", type=int, default=7)
    ar = sub.add_parser("analytics-retention", help="Delete analytics older than ANALYTICS_RETENTION_MONTHS (needs owner approval)")
    ar.add_argument("--dry-run", action="store_true", help="Only count what would be deleted")
    yt = sub.add_parser("youtube-retention", help="Delete overdue YouTube API data and report its deadlines")
    yt.add_argument("--delete-all", action="store_true", help="Delete ALL YouTube API-derived metadata now")
    for name in ("sync-status", "sync-pending", "sync-publish"):
        sub.add_parser(name)
    for name in ("sync-enable", "sync-disable"):
        sub.add_parser(name).add_argument("source_id")
    si = sub.add_parser("sync-import")
    si.add_argument("source_id", nargs="?", help="Registered source ID (or use --url)")
    si.add_argument("--url", help="Allow-listed Digi Yatra Foundation page URL (registered on first import)")
    si.add_argument("--file", action="append", required=True,
                    help="Operator-saved HTML (preferred) or PDF of the page; repeat for one file per FAQ tab")
    it = sub.add_parser("sync-import-transcript")
    it.add_argument("video_id")
    it.add_argument("--file", required=True, help="Organisation-supplied WebVTT/SRT caption file")
    it.add_argument("--kind", required=True, choices=("human", "auto"), help="Creator-provided or automatic captions")
    it.add_argument("--language", choices=("en", "hi"))
    it.add_argument("--title", help="Title supplied by the organisation (never copied from the YouTube API)")
    iso = sub.add_parser("sync-import-social")
    iso.add_argument("--platform", required=True, choices=("x", "linkedin", "instagram", "facebook"))
    iso.add_argument("--file", required=True, help="Organisation-provided JSON/CSV export (url, published, text)")
    iso.add_argument("--handle", help="Account handle when the permalink does not contain it")
    iv = sub.add_parser("sync-import-videos")
    iv.add_argument("--file", required=True, help="Text file with official YouTube video URLs (one per line)")
    ex = sub.add_parser("sync-export")
    ex.add_argument("--out", required=True, help="Private bundle path (e.g. ../.cache/exports/official.json)")
    pi = sub.add_parser("production-import", help="Import reviewed production knowledge into a NEW self-hosted database")
    pi.add_argument("bundle")
    pi.add_argument("--dry-run", action="store_true")
    sub.add_parser("production-verify", help="Compare the active publication with a production export").add_argument("bundle")
    ib = sub.add_parser("sync-import-bundle")
    ib.add_argument("bundle")
    ib.add_argument("--dry-run", action="store_true")
    ib.add_argument("--as-pending", action="store_true", help="Re-queue every imported record for review")
    rr = sub.add_parser("sync-review-report")
    rr.add_argument("--out", default=str(PROJECT_DIR / ".cache" / "review"), help="Private output directory")
    ra = sub.add_parser("sync-review-apply")
    ra.add_argument("sheet")
    ra.add_argument("--reviewer", required=True)
    sv = sub.add_parser("sync-review")
    sv.add_argument("record", help="Record id, or source:<SOURCE_ID> for every pending record of a source")
    sv.add_argument("decision", choices=("verified", "rejected", "revoked"))
    sv.add_argument("--reviewer", required=True)
    ca = sub.add_parser("create-admin")
    ca.add_argument("--email", default="admin@gmail.com")
    ca.add_argument("--reset-password", action="store_true")
    args = p.parse_args(argv)
    settings = get_settings()

    if args.cmd == "ingest":
        cmd_ingest(settings)
    elif args.cmd == "approve-source":
        from app.rag.clock import india_today
        from ingestion.manifest import approve_source

        try:
            approve_source(settings.approval_manifest, settings.knowledge_raw_dir, args.file, args.sha256,
                           args.approver, india_today(), args.basis)
        except (OSError, KeyError, ValueError) as exc:
            sys.exit(f"Not approved: {exc}")
        print(f"{args.file}: approval by {args.approver} recorded. Run `python -m app.cli reindex` next. "
              "Nothing was deployed.")
    elif args.cmd == "export-production-corpus":
        from pathlib import Path

        from ingestion.corpus import production_corpus

        info = production_corpus(settings.knowledge_corpus_dir, Path(args.out))
        print(f"Production corpus: {info['chunk_count']} chunks / {info['document_count']} documents "
              f"(sha256 {info['corpus_sha256'][:12]}…); withheld pending approval: {info['withheld'] or 'none'}")
    elif args.cmd == "index":
        cmd_index(settings)
    elif args.cmd == "ensure-index":
        sys.exit(cmd_ensure_index(settings))
    elif args.cmd == "reindex":
        cmd_ingest(settings)
        cmd_index(settings)
    elif args.cmd in ("reindex-file", "delete"):
        index = KnowledgeIndex(settings.index_dir, settings.index_table)
        emb = query_embedder(index, settings)
        if args.cmd == "delete":
            print(f"Removed {index.delete_source(args.file, emb)} chunks for {args.file}")
        else:
            run_pipeline(settings.knowledge_raw_dir, settings.knowledge_curated_dir, settings.approval_manifest)
            chunks = [c for c in _load_chunks(settings) if c["source_file"] == args.file]
            print(f"Replaced {args.file}: {index.replace_source(args.file, chunks, emb)} chunks "
                  f"({'not approved — removed from index' if not chunks else 'approved'})")
    elif args.cmd == "query":
        r = build_retriever(settings)
        for hit in r.search(args.text, args.k):
            print(f"{hit.score:.3f} (vec {hit.vector_score:.3f} kw {hit.keyword_score:.3f} cov {hit.coverage:.2f}) "
                  f"{hit.source_file} :: {hit.section} :: {(hit.question or hit.text)[:90]!r}")
    elif args.cmd == "stats":
        print(json.dumps(KnowledgeIndex(settings.index_dir, settings.index_table).meta(), indent=2))
    elif args.cmd == "db-upgrade":
        from app.db.migrate import upgrade

        (settings.index_dir.parent).mkdir(parents=True, exist_ok=True)  # backend/data for the SQLite file
        url = settings.migration_database_url or settings.database_url
        upgrade(url)
        print("Database schema is up to date.")
        if settings.migration_database_url and settings.db_runtime_role:
            from app.db import privileges
            from app.db.session import make_engine

            engine = make_engine(url)
            try:
                n = privileges.apply(engine, settings.db_runtime_role, settings.db_sync_role)
            finally:
                engine.dispose()
            print(f"Least-privilege grants applied ({n} statements).")
    elif args.cmd.startswith("knowledge-"):
        from pathlib import Path

        from app.db.session import Database
        from app.services.knowledge import MAX_SOURCE_BYTES, Knowledge

        db = Database(settings.database_url)
        service = Knowledge(db)
        try:
            if args.cmd == "knowledge-verify":
                if args.file:
                    with Path(args.file).open("rb") as source:
                        data = source.read(MAX_SOURCE_BYTES + 1)
                    if len(data) > MAX_SOURCE_BYTES:
                        raise ValueError("Source capture is too large")
                    revision = service.verify(args.source_id, snapshot=data.decode("utf-8"))
                else:
                    if not settings.official_source_lookup_enabled:
                        raise ValueError("OFFICIAL_SOURCE_LOOKUP_ENABLED is required for network fetch")
                    revision = service.verify(args.source_id, auto_publish=settings.knowledge_auto_publish_enabled)
                print(f"Verified source revision {revision}")
            elif args.cmd == "knowledge-review":
                service.review(args.revision, args.decision, args.reviewer)
                print(f"Revision {args.revision}: {args.decision}")
            elif args.cmd == "knowledge-inspect":
                print(json.dumps(service.inspect(args.revision), ensure_ascii=False, indent=2))
            else:
                print(json.dumps(service.inventory(), ensure_ascii=False, indent=2))
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            sys.exit(f"Knowledge command failed: {exc}")
        finally:
            db.engine.dispose()
    elif args.cmd.startswith("faq-"):
        from pathlib import Path

        from pydantic import TypeAdapter

        from app.db.session import Database
        from app.services.faq import FAQEntry, ReviewedFAQs, faq_key

        db = Database(settings.database_url)
        try:
            faq = ReviewedFAQs(db, settings, build_retriever(settings))
            if args.cmd == "faq-version":
                print(faq.version)
            elif args.cmd == "faq-source":
                print(faq.source_ref(args.chunk_id).model_dump_json())
            elif args.cmd == "faq-publish":
                entries = TypeAdapter(list[FAQEntry]).validate_json(Path(args.bundle).read_bytes())
                faq.publish(entries)
                print(f"Processed {len(entries)} reviewed FAQ rows.")
            elif args.cmd == "faq-revoke":
                key = faq_key(args.question)
                if not key:
                    raise ValueError("Ineligible FAQ question")
                faq.revoke(key, args.locale)
        except Exception as exc:  # noqa: BLE001 - validation and DB exceptions can include private data
            sys.exit(f"FAQ maintenance failed ({type(exc).__name__})")
        finally:
            db.engine.dispose()
    elif args.cmd.startswith("sync-") or args.cmd in ("ops-report", "youtube-retention"):
        sys.exit(cmd_sync(settings, args))
    elif args.cmd in ("production-import", "production-verify"):
        sys.exit(cmd_production(settings, args))
    elif args.cmd == "analytics-retention":
        sys.exit(cmd_analytics_retention(settings, args.dry_run))
    elif args.cmd == "create-admin":
        if not sys.stdin.isatty():
            sys.exit("create-admin must be run in an interactive terminal (the password is typed privately).")
        sys.exit(create_admin(settings, args.email, args.reset_password))
    elif args.cmd == "probe-embeddings":
        emb = sarvam_embedder(settings)
        if emb is None:
            print("SARVAM_API_KEY is not set — cannot probe embeddinggemma-2.")
            sys.exit(2)
        ok, detail = emb.probe()
        print(f"embeddinggemma-2 access: {'AVAILABLE' if ok else 'UNAVAILABLE'} — {detail}")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
