"""Offline retrieval coverage and evidence-size benchmark for the three-tier retrieval (Task 4).

    PYTHONPATH=. .venv/bin/python -m evaluation.priority_retrieval [--baseline PATH_TO_OLD_BACKEND] [--out FILE]

No model, key or network is used. Questions come from the git-ignored private set
(knowledge/evaluation/primary_faq_cases.json) and only aggregates and record numbers are printed.

``--baseline`` is a checkout of the previous backend (e.g. ``git archive a81332e backend``). It is run
in a separate process on the same questions, with the same context budgets, on the same legacy corpus.
The old code could not read the primary document at all, so its smaller or larger contexts answered a
different corpus: compare the sizes, never the answer quality. Token counts are the application's own
conservative estimate (UTF-8 bytes / 3), not provider-reported usage.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - fixed interpreter and script, no shell
import sys
import tempfile
import time
from pathlib import Path
from statistics import mean, median

PROJECT = Path(__file__).resolve().parents[2]
CASES = PROJECT / "knowledge" / "evaluation" / "primary_faq_cases.json"
CORPUS = PROJECT / "knowledge" / "deploy"
BUDGET, TOP_K, SEARCH_K = 1800, 3, 5  # Settings defaults: context_token_budget, context_top_k, retrieval_top_k

_OLD = r"""
import json, sys, tempfile, time
from pathlib import Path
from app.rag.embeddings import LexicalEmbedder
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from app.services.context import select_context
from app.services.prompts import format_evidence
from app.services.usage import estimate_tokens
job = json.load(sys.stdin)
rows = [json.loads(x) for x in Path(job["corpus"], "chunks.jsonl").read_text().splitlines()]
rows = [r for r in rows if r.get("source_tier") != 1]
with tempfile.TemporaryDirectory() as tmp:
    ix = KnowledgeIndex(Path(tmp)); ix.build(rows, LexicalEmbedder()); r = Retriever(ix, ix.load_embedder())
    out = []
    for q in job["questions"]:
        t = time.perf_counter()
        hits = select_context(r.search(q, job["k"]), job["budget"], job["top"])
        out.append([estimate_tokens(format_evidence(hits, {})) if hits else 0, len(hits), (time.perf_counter() - t) * 1000])
print("RESULT" + json.dumps(out))
"""


def build(tmp: Path):
    from app.rag.embeddings import LexicalEmbedder
    from app.rag.retriever import Retriever
    from app.rag.store import KnowledgeIndex
    from ingestion.corpus import load_corpus

    index = KnowledgeIndex(tmp)
    index.build(load_corpus(CORPUS)[0], LexicalEmbedder())
    return Retriever(index, index.load_embedder())


def measure(retriever, question: str):
    from app.services.context import select_context
    from app.services.prompts import format_evidence
    from app.services.usage import estimate_tokens

    started = time.perf_counter()
    plan = retriever.plan(question)
    candidates = retriever.complete(plan, {}, SEARCH_K) if plan.used else retriever.lower(question, SEARCH_K)
    hits = select_context(candidates, BUDGET, max(TOP_K, len(plan.facets)))
    tokens = estimate_tokens(format_evidence(hits, {})) if hits else 0
    return hits, [tokens, len(hits), (time.perf_counter() - started) * 1000]


def stats(rows: list[list[float]]) -> dict:
    tokens, chunks, ms = zip(*rows, strict=True)
    ordered = sorted(ms)
    return {"questions": len(rows), "tokens_mean": round(mean(tokens), 1), "tokens_median": median(tokens),
            "tokens_max": max(tokens), "chunks_mean": round(mean(chunks), 2),
            "retrieval_ms_p50": round(median(ms), 1), "retrieval_ms_p95": round(ordered[(95 * len(ms) - 1) // 100], 1)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", type=Path, help="Directory of the previous backend (contains app/)")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    report: dict = {"mode": "offline retrieval only; token figures are estimates, no model was called"}
    with tempfile.TemporaryDirectory(prefix="priority-eval-") as tmp:
        r = build(Path(tmp))
        lanes: dict[str, list[bool]] = {}
        misses, trial_questions = [], []
        for case in cases["faqs"]:
            variants = {"original": r.primary.by_record[case["record"]]["question"],
                        **{k: case[k] for k in ("paraphrase", "hi", "hinglish")}}
            for lane, q in variants.items():
                hits, _ = measure(r, q)
                found = case["record"] in {h.extra.get("record_id") for h in hits} and hits[0].tier == 1
                lanes.setdefault(lane, []).append(found)
                trial_questions.append(q)
                if not found:
                    misses.append([case["record"], lane])
        report["faq_coverage"] = {k: f"{sum(v)}/{len(v)}" for k, v in lanes.items()}
        report["misses"] = misses
        groups = {"trial": trial_questions + [c["question"] for c in cases["critical"]],
                  "other": cases["negative"]}
        for group, questions in groups.items():
            for q in questions[:3]:
                measure(r, q)  # warm-up
            after = [measure(r, q) for q in questions]
            entry = {"after": stats([m for _, m in after])}
            mixes = [",".join(str(t) for t in sorted({h.tier for h in hits})) or "none" for hits, _ in after]
            entry["evidence_tiers"] = {m: mixes.count(m) for m in sorted(set(mixes))}
            if args.baseline:
                env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(args.baseline.resolve())}
                job = {"corpus": str(CORPUS), "questions": questions, "k": SEARCH_K, "budget": BUDGET, "top": TOP_K}
                done = subprocess.run([sys.executable, "-c", _OLD], input=json.dumps(job), text=True, env=env,  # noqa: S603
                                      capture_output=True, check=True, cwd=args.baseline)
                line = next(x for x in done.stdout.splitlines() if x.startswith("RESULT"))
                entry["before"] = stats(json.loads(line[6:]))
            report[group] = entry
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
        args.out.chmod(0o600)
    print(text)


if __name__ == "__main__":
    main()
