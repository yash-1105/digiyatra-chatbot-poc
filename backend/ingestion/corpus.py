"""Deployment knowledge corpus (knowledge/deploy/).

The ONLY knowledge artefact that is shipped to production:
    chunks.jsonl   approved, sanitised retrieval chunks (byte-for-byte deterministic for the same input)
    corpus.json    provenance: counts, per-document hashes, approval status, conflict guidance, corpus hash
    phrases.json   optional search phrases (how passengers may ask for a passage). They only help to FIND an
                   approved passage: never evidence, never shown, never sent to a provider. Each list is tied
                   to the passage's content hash, so a changed or withheld passage has no phrases.

A primary document awaiting approval is included for LOCAL testing only (approval_status "local_test").
Production refuses such a corpus, and ``production_corpus`` writes the approved-only one that is packaged.

Never ship knowledge/raw (originals incl. drafts and document metadata) or knowledge/curated
(review artefacts that also contain sanitised records of UNAPPROVED files).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from ingestion.manifest import load_manifest
from ingestion.models import APPROVED, INDEXABLE, LOCAL_TEST
from ingestion.pipeline import IngestionResult

CHUNKS = "chunks.jsonl"
CORPUS = "corpus.json"
PHRASES = "phrases.json"


def corpus_hash(chunks_path: Path) -> str:
    return hashlib.sha256(chunks_path.read_bytes()).hexdigest()


def _phrases_digest(entries: dict) -> str:
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def phrase_key(chunk: dict) -> str:
    """Primary records keep a stable record id; original passages are identified by their chunk id."""
    return chunk["record_id"] if chunk.get("source_tier") == 1 else chunk["chunk_id"]


def write_phrases(entries: dict[str, dict], out_dir: Path) -> str:
    """Save search phrases: ``{key: {"hash": content_hash, "phrases": [...]}}``. Returns the checksum."""
    digest = _phrases_digest(entries)
    (out_dir / PHRASES).write_text(json.dumps(
        {"format_version": 1, "phrases_sha256": digest, "entries": entries}, ensure_ascii=False, sort_keys=True, indent=0) + "\n",
        encoding="utf-8")
    return digest


def load_phrases(corpus_dir: Path) -> tuple[dict[str, dict], str | None]:
    path = corpus_dir / PHRASES
    if not path.exists():
        return {}, None
    data = json.loads(path.read_text(encoding="utf-8"))
    if _phrases_digest(data["entries"]) != data["phrases_sha256"]:
        raise ValueError("Search phrases are corrupted or were edited by hand (hash mismatch).")
    return data["entries"], data["phrases_sha256"]


def attach_phrases(chunks: list[dict], entries: dict[str, dict]) -> None:
    for c in chunks:
        found = entries.get(phrase_key(c))
        if found and found["hash"] == c["content_hash"]:
            c["search_phrases"] = found["phrases"]


def export_corpus(result: IngestionResult, manifest_path: Path, out_dir: Path) -> dict:
    chunks = sorted((c.to_dict() for c in result.chunks), key=lambda c: (c["order"], c["chunk_id"]))
    if any(c["approval_status"] not in INDEXABLE for c in chunks):
        raise ValueError("Deployment corpus may only contain approved (or local-test) chunks.")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / CHUNKS
    path.write_text("".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in chunks), encoding="utf-8")
    manifest = load_manifest(manifest_path)
    per_doc = Counter(c["source_file"] for c in chunks)
    pending = sorted(f.file for f in result.files if f.status == LOCAL_TEST)
    rules = manifest.files
    info = {
        "format_version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "corpus_sha256": corpus_hash(path),
        "chunk_count": len(chunks),
        "document_count": len(per_doc),
        "approval": {
            "authority": manifest.approval_authority,
            "content_owner_signoff": "PENDING",
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "local_test_documents": pending,  # must be empty in production
        },
        "chunks_by_tier": dict(sorted(Counter(str(c.get("source_tier", 3)) for c in chunks).items())),
        "documents": [
            {"source_file": f.file, "source_sha256": f.sha256, "chunks": per_doc[f.file], "category": f.category}
            | _tier_info(rules[f.file])
            for f in result.files
            if f.status in INDEXABLE
        ],
        "excluded_documents": sorted(f.file for f in result.files if f.status not in INDEXABLE),
        "conflicts": [{"id": c.id, "topic": c.topic, "guidance": c.guidance} for c in manifest.conflicts],
    }
    (out_dir / CORPUS).write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return info


def _tier_info(rule) -> dict:
    p = rule.primary
    if p is None:
        return {"source_tier": 3}
    return {"source_tier": 1, "source_id": p.source_id, "source_version": p.source_version,
            "document_type": p.document_type, "authority": p.authority, "publication_date": p.publication_date,
            "effective_from": p.effective_from, "effective_until": p.expires_on, "supersedes": p.supersedes,
            "provenance": p.provenance, "approval_status": rule.status, "approval": p.approval}


def production_corpus(corpus_dir: Path, out_dir: Path) -> dict:
    """Write the approved-only corpus. Chunk lines are copied byte for byte; nothing is promoted."""
    _, meta = load_corpus(corpus_dir)
    lines = (corpus_dir / CHUNKS).read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if json.loads(line)["approval_status"] == APPROVED]
    withheld = set(meta["approval"].get("local_test_documents", []))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / CHUNKS
    path.write_text("".join(kept), encoding="utf-8")
    rows = [json.loads(line) for line in kept]
    info = {k: v for k, v in meta.items() if k != "phrases_sha256"} | {
        "corpus_sha256": corpus_hash(path), "chunk_count": len(rows),
        "document_count": len({r["source_file"] for r in rows}),
        "approval": meta["approval"] | {"local_test_documents": []},
        "chunks_by_tier": dict(sorted(Counter(str(r.get("source_tier", 3)) for r in rows).items())),
        "documents": [d for d in meta["documents"] if d["source_file"] not in withheld],
        "excluded_documents": sorted({*meta["excluded_documents"], *withheld}),
    }
    (out_dir / CORPUS).write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    entries, _ = load_phrases(corpus_dir)
    approved = {phrase_key(r): r["content_hash"] for r in rows}
    entries = {k: v for k, v in entries.items() if approved.get(k) == v["hash"]}
    (out_dir / PHRASES).unlink(missing_ok=True)
    if entries:
        write_phrases(entries, out_dir)
    load_corpus(out_dir, production=True)
    return info | {"withheld": sorted(withheld)}


def load_corpus(corpus_dir: Path, *, production: bool = False) -> tuple[list[dict], dict]:
    path, meta_path = corpus_dir / CHUNKS, corpus_dir / CORPUS
    if not path.exists() or not meta_path.exists():
        raise FileNotFoundError(f"Deployment corpus not found in {corpus_dir}. Run `python -m app.cli ingest`.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if corpus_hash(path) != meta["corpus_sha256"]:
        raise ValueError("Deployment corpus is corrupted or was edited by hand (hash mismatch). Re-run ingest.")
    chunks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if any(c.get("approval_status") not in INDEXABLE for c in chunks):
        raise ValueError("Deployment corpus contains non-approved chunks; refusing to use it.")
    if production and any(c["approval_status"] != APPROVED for c in chunks):
        raise ValueError("Deployment corpus contains local-test content that is not approved for production.")
    entries, digest = load_phrases(corpus_dir)
    attach_phrases(chunks, entries)
    return chunks, meta | {"phrases_sha256": digest}
