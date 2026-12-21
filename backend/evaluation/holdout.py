"""Scores a frozen, independently written question set through the real chat pipeline (mocked models).

    PYTHONPATH=. .venv/bin/python -m evaluation.holdout freeze --set c    # record hashes BEFORE the first run
    PYTHONPATH=. .venv/bin/python -m evaluation.holdout run --set a --out ../.cache/eval/holdout-a.json

Question sets are private (knowledge/evaluation/holdout_*.json). Only aggregates, case ids and failure
reasons are printed, never questions or passages. ``run`` refuses a set or scorer that changed after the
freeze. A case passes only if the evidence itself is right; an HTTP 200 proves nothing. Because the models
are mocked, this measures retrieval, source priority and fixed answers, not real answer wording.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from collections import defaultdict
from copy import copy
from datetime import UTC, date, datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PRIVATE = PROJECT / "knowledge" / "evaluation"
# Sets a and b were frozen together with the first version of this file (same scoring code, see the report).
FREEZES = {"a": PRIVATE / "HOLDOUT_FREEZE.json", "b": PRIVATE / "HOLDOUT_FREEZE.json", "c": PRIVATE / "HOLDOUT_FREEZE_C.json"}
FIXTURES = PROJECT / ".cache" / "holdout" / "tier2_fixtures.json"
CORPUS = PROJECT / "knowledge" / "deploy"
ENDED = re.compile(r"has ended|trial ended|समाप्त", re.I)
VERDICTS = {"listed": "listed", "list": "listed", "not_listed": "not_listed", "mismatch": "not_listed", "airline": "not_listed",
            "origin": "not_listed", "transit": "out_of_scope", "arrival": "out_of_scope", "details": "needs_details"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hash() -> str:
    """Hash of the application code whose behaviour the holdout measures."""
    h = hashlib.sha256()
    for path in sorted((PROJECT / "backend").glob("app/**/*.py")):
        h.update(str(path.relative_to(PROJECT)).encode() + path.read_bytes())
    return h.hexdigest()


def official(item: dict, n: int) -> dict:
    trial = "trial" in item["text"].lower()
    return {
        "chunk_id": f"official-{7000 + n}-holdout", "record_id": f"official-record-{7000 + n}",
        "source_file": "official:holdout", "doc_title": "Verified official notice", "section": "Official notice",
        "record_type": "section", "question": None, "text": item["text"], "embed_text": f"Verified official notice {item['text']}",
        "approval_status": "approved", "category": "international_trial" if trial else "general", "as_of": item["published"],
        "verification_status": "verified", "content_hash": str(n), "time_sensitive": trial, "conflict_ids": [],
        "urls": [], "order": 1_000_000 + n, "effective_from": item.get("effective_from"), "expires_on": item.get("ends"),
        "language": "en", "source_kind": "government", "source_tier": 2, "source_id": item["id"],
        "document_type": "government", "authority": "official_government", "publication_date": item["published"],
    }


class Harness:
    """One app per scenario, recording what the pipeline really used for each request."""

    def __init__(self, scenario: str, tmp: Path) -> None:
        import httpx
        from fastapi.testclient import TestClient

        from app.clients.anthropic import AnthropicChatClient
        from app.clients.novita import NovitaChatClient
        from app.clients.sarvam import SarvamChatClient
        from app.config import Settings
        from app.db.migrate import upgrade
        from app.main import create_app
        from app.rag.embeddings import LexicalEmbedder
        from app.rag.retriever import Retriever
        from app.rag.store import KnowledgeIndex
        from app.security.rate_limit import RateLimiter
        from app.services import chat_service
        from app.services.knowledge import SOURCES, Knowledge
        from ingestion.corpus import load_corpus

        fixtures = json.loads(FIXTURES.read_text(encoding="utf-8"))
        extra = [] if scenario == "default" else [official(x, i) for i, x in enumerate(fixtures[scenario])]
        index = KnowledgeIndex(tmp / scenario)
        index.build(load_corpus(CORPUS, production=True)[0] + extra, LexicalEmbedder())  # approved content only
        retriever = Retriever(index, index.load_embedder())
        settings = Settings(_env_file=None, ai_calls_per_hour=0, SARVAM_API_KEY="sk_test_holdout", index_dir=tmp / scenario,
                            database_url=f"sqlite:///{tmp / (scenario + '-synthetic.db')}", rate_limit_requests=10**6,
                            knowledge_enrichment_enabled=True, conversational_answers_enabled=True, log_level="ERROR")
        upgrade(settings.database_url)
        self.calls = 0
        self.evidence: list[list] = []
        self.cited: list = []
        self.verdicts: list = []
        self.stage1: list = []

        def answer(prompt: str) -> str:
            self.calls += 1
            m = re.search(r"\[S1\][^\n]*\n<<<\n(.+?)\n>>>", prompt, re.S)
            if not m:
                return "INSUFFICIENT_EVIDENCE"
            body = re.sub(r"^\s*\d+[.)]\s+", "", re.sub(r"^Q:.*?\nA:\s*", "", m.group(1), flags=re.S))
            return re.split(r"(?<=[.!?।])\s", body.strip())[0] + " [S1]"

        def sarvam(request):
            text = answer(json.loads(request.content)["messages"][-1]["content"])
            return httpx.Response(200, json={"id": "x", "object": "chat.completion", "model": "sarvam-105b", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}], "usage": {}})

        def anthropic(request):
            text = answer(json.loads(request.content)["messages"][-1]["content"])
            return httpx.Response(200, json={"model": "claude-haiku-5-5", "stop_reason": "end_turn", "usage": {},
                                             "content": [{"type": "text", "text": text}]})

        def novita(request):
            text = answer(json.loads(request.content)["messages"][-1]["content"])
            return httpx.Response(200, json={"model": "qwen/qwen3.8-flash", "usage": {}, "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})

        app = create_app(settings, retriever=retriever, llm=SarvamChatClient(
            "sk_test_holdout", transport=httpx.MockTransport(sarvam), backoff_base_s=0.0, max_retries=0))
        app.state.providers["anthropic"] = AnthropicChatClient("x", transport=httpx.MockTransport(anthropic))
        app.state.providers["novita"] = NovitaChatClient("x", transport=httpx.MockTransport(novita))
        app.state.anthropic_rate_limiter = app.state.novita_rate_limiter = RateLimiter(10**6, 60)
        knowledge = Knowledge(app.state.db)
        for sid in ("pib-2331200", "pib-2331200-domestic", "digilocker-overview"):
            html = "<p>Posted On: 01 NOV 2026</p><p>Posted On: 04 DEC 2025</p>" + "".join(
                f"<p>{' '.join(b)}</p>" for b in SOURCES[sid].checks)
            knowledge.review(knowledge.verify(sid, snapshot=html), "published", "holdout-fixture")

        # Observe (never change) what the pipeline selects, cites and decides.
        fmt, src = chat_service.format_evidence, chat_service._source
        if not hasattr(fmt, "observer"):
            def observed_format(chunks, guidance):
                observed_format.observer.evidence.append(list(chunks))
                return fmt(chunks, guidance)

            def observed_source(i, c):
                observed_format.observer.cited.append(c)
                return src(i, c)

            chat_service.format_evidence, chat_service._source = observed_format, observed_source
        self.patched = chat_service.format_evidence
        plan, match = retriever.plan, retriever.primary.routes.match

        def observed_plan(*args, **kwargs):
            result = plan(*args, **kwargs)
            self.stage1.append([copy(f) for f in result.facets])
            return result

        def observed_match(query):
            result = match(query)
            self.verdicts.append(result)
            return result

        retriever.plan, retriever.primary.routes.match = observed_plan, observed_match
        self.client = TestClient(app)

    def ask(self, case: dict, provider: str) -> dict:
        self.patched.observer = self
        body = {"conversation_id": f"holdout-{case['id']}-{provider}", "provider": provider,
                "locale": "hi" if case["lang"] == "hi" else "en"}
        for earlier in case["previous"]:
            self.client.post("/api/v1/chat", json=body | {"message": earlier})
        self.calls = 0
        for seen in (self.evidence, self.cited, self.verdicts, self.stage1):
            seen.clear()
        res = self.client.post("/api/v1/chat", json=body | {"message": case["question"]})
        data = res.json() if res.status_code == 200 else {"status": f"http_{res.status_code}", "answer": ""}
        # Evidence sent in the FIRST model call; for a fixed answer, the passages it cites.
        passages = self.evidence[0] if self.calls and self.evidence else list(self.cited)
        return {"status": data["status"], "answer": data["answer"], "calls": self.calls, "passages": passages,
                "verdicts": [v.kind for v in self.verdicts[-1]] if self.verdicts else [],
                "stage1": [f.status for f in self.stage1[0]] if self.stage1 else []}


def score(case: dict, r: dict) -> list[str]:
    e, why = case["expect"], []
    text = "\n".join(p.text for p in r["passages"])
    tiers = [p.tier for p in r["passages"]]
    if e["outcome"] == "evidence":
        missing = sum(not any(t in text for t in group) for group in e["evidence"])
        if missing:
            why.append(f"missing_fact:{missing}/{len(e['evidence'])}")
        if r["status"].startswith("http_") or not tiers:
            why.append(f"no_evidence:{r['status']}")
    elif e["outcome"] == "flight":
        got = {VERDICTS[k] for k in r["verdicts"]}
        if r["calls"] or got != {e["flight"]["eligible"]}:
            why.append(f"flight:{'model_call' if r['calls'] else ','.join(sorted(got)) or r['status']}")
        if lost := [n for n in e["flight"]["numbers"] if str(n) not in r["answer"]]:
            why.append(f"flight_numbers_missing:{len(lost)}")
    elif e["outcome"] == "ended":
        if not ENDED.search(r["answer"]):
            why.append(f"not_reported_as_ended:{r['status']}")
    elif e["outcome"] == "live":
        if r["status"] != "live_status":
            why.append(f"not_live:{r['status']}")
    elif 1 in tiers and "covered" in r["stage1"]:
        why.append("related_faq_passage_treated_as_complete")
    if e["outcome"] in ("evidence", "ended") and tiers:
        if e["lead_tier"] and tiers[0] != e["lead_tier"]:
            why.append(f"lead_tier:{tiers[0]}!={e['lead_tier']}")
        if set(e["tiers"]) - set(tiers):
            why.append(f"missing_tier:{sorted(set(e['tiers']) - set(tiers))}")
    if set(e["not_tiers"]) & set(tiers):
        why.append(f"forbidden_tier:{sorted(set(e['not_tiers']) & set(tiers))}")
    if any(t in text or t in r["answer"] for t in e["forbidden"]):
        why.append("forbidden_text")
    return why


def run(path: Path) -> dict:
    from app.rag import clock

    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="holdout-") as tmp:
        harness: dict[str, Harness] = {}
        for case in cases:
            h = harness.setdefault(case["scenario"], None) or Harness(case["scenario"], Path(tmp))
            harness[case["scenario"]] = h
            clock.india_today = lambda today=case["today"]: date.fromisoformat(today)
            results = {p: h.ask(case, p) for p in ("sarvam", "anthropic", "novita")}
            first = results["sarvam"]
            same = len({tuple(p.chunk_id for p in r["passages"]) for r in results.values()}) == 1
            rows.append({"id": case["id"], "category": case["category"], "lang": case["lang"], "typo": case["typo"],
                         "outcome": case["expect"]["outcome"], "why": score(case, first), "same_for_all_providers": same,
                         "status": first["status"], "calls": first["calls"], "tiers": [p.tier for p in first["passages"]],
                         "stage1": first["stage1"], "verdicts": first["verdicts"]})
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        for key in ("TOTAL", f"category:{r['category']}", f"language:{r['lang']}", *(["misspelled"] if r["typo"] else [])):
            groups[key].append(not r["why"])
    return {"summary": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(groups.items())},
            "same_evidence_for_all_providers": f"{sum(r['same_for_all_providers'] for r in rows)}/{len(rows)}",
            "model_free": sum(not r["calls"] for r in rows),
            "uncovered_declined_without_model": f"{sum(not r['calls'] for r in rows if r['outcome'] == 'not_covered')}/"
                                                f"{sum(r['outcome'] == 'not_covered' for r in rows)}",
            "failures": [{k: r[k] for k in ("id", "category", "lang", "typo", "why", "status", "tiers", "stage1", "verdicts")}
                         for r in rows if r["why"]], "rows": rows}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("freeze", "run"))
    p.add_argument("--set", choices=("a", "b", "c"))
    p.add_argument("--file", type=Path, help="Score an unfrozen file (scorer self-checks only; never a holdout result)")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    sets = {s: PRIVATE / f"holdout_{s}.json" for s in FREEZES}
    if args.action == "freeze":
        target = FREEZES[args.set or "c"]
        if target.exists():
            raise SystemExit("Already frozen; the recorded hashes are never replaced.")
        target.write_text(json.dumps({
            "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "sets": {s: sha(sets[s]) for s, f in FREEZES.items() if f == target},
            "scorer": sha(Path(__file__)), "tier2_fixtures": sha(FIXTURES), "corpus": sha(CORPUS / "chunks.jsonl"),
            "application_code": code_hash()}, indent=1) + "\n")
        target.chmod(0o600)
        print(target.read_text())
        return
    if args.file:
        report = {"kind": "scorer self-check, NOT a holdout result"} | run(args.file)
    else:
        frozen = json.loads(FREEZES[args.set].read_text())
        now = {"set": sha(sets[args.set]), "scorer": sha(Path(__file__)), "tier2_fixtures": sha(FIXTURES),
               "corpus": sha(CORPUS / "chunks.jsonl")}
        if now != {"set": frozen["sets"][args.set]} | {k: frozen[k] for k in ("scorer", "tier2_fixtures", "corpus")}:
            raise SystemExit("The set, scorer, fixtures or corpus changed after the freeze; refusing to run.")
        report = {"set": args.set, "frozen_at": frozen["frozen_at"], "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                  "application_code_unchanged_since_freeze": code_hash() == frozen["application_code"]} | run(sets[args.set])
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
        args.out.chmod(0o600)
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
