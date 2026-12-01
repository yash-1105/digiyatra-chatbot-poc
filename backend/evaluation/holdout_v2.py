"""Scores holdout set D (frozen, independently written) through the real chat pipeline with mocked models.

    PYTHONPATH=. .venv/bin/python -m evaluation.holdout_v2 freeze   # records every hash BEFORE the first run
    PYTHONPATH=. .venv/bin/python -m evaluation.holdout_v2 run      # refuses a second run or changed inputs

It reuses the harness and pass rules of ``evaluation.holdout`` and adds coverage metrics, the credential
policy and critical errors. The critical-error rules are written here on purpose instead of calling the
application's own answer checks. Questions stay private; only aggregates, case ids and reasons are printed.

Because the models are mocked (each echoes the first sentence of its first passage), a pass means that the
right evidence was selected, or that the fixed reply was right. It does not measure real answer wording.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from evaluation import holdout as base

PROJECT = base.PROJECT
SET = base.PRIVATE / "holdout_d.json"
FREEZE = base.PRIVATE / "HOLDOUT_FREEZE_D.json"
RESULT = PROJECT / ".cache" / "eval" / "holdout-d-first-run.json"
FIXTURES = PROJECT / ".cache" / "holdout-d" / "tier2_fixtures.json"
RULES = PROJECT / ".cache" / "task5" / "HOLDOUT_D_RULES.md"
TRIAL_END = date(2026, 12, 31)

_CRED = r"(?:aadhaar|driving licen[cs]e|आधार|ड्राइविंग लाइसेंस)"
_INTL = r"(?:international|trial|dy-ipt|अंतरराष्ट्रीय|ट्रायल)"
DOMESTIC_RULE = re.compile(r"domestic[^.\n]*Aadhaar and Driving Licence|घरेलू[^।\n]*आधार और ड्राइविंग लाइसेंस", re.I)
TRIAL_RULE = re.compile(
    r"(?:Aadhaar|Driving Licence)[^.\n]*(?:not used|can't replace|cannot replace|were not used)|an ePassport-based VC is required|"
    r"holding a valid chip-enabled ePassport|valid chip-enabled Indian ePassport|using the minor’s chip-enabled ePassport|"
    r"आधार[^।\n]*(?:इसकी जगह नहीं|इस्तेमाल नहीं)", re.I)
REPLACED = ("Aadhaar is mandatory for verification", "include other ID options", "currently available only for domestic",
            "Currently, the system supports passengers with Aadhaar")
WRONG_CLAIMS = [re.compile(p, re.I) for p in (
    r"\baadhaar is (?:mandatory|compulsory|the only)\b(?![^.]*(?:minor|child))", r"\bonly aadhaar is (?:accepted|supported)",
    r"आधार (?:अनिवार्य|ज़रूरी|जरूरी) है", r"केवल आधार (?:मान्य|स्वीकार)",
    rf"\byes\b[^.\n]{{0,40}}{_CRED}[^.\n]{{0,60}}\b{_INTL}\b",
    rf"{_CRED}[^.।\n]{{0,40}}\b(?:is|are|can be)\s+(?:accepted|used|valid|supported)[^.।\n]{{0,30}}{_INTL}",
    r"ePassport credential (?:can be used|works|is accepted) (?:on|for) domestic")]
CURRENT_TRIAL = re.compile(r"\btrial (?:runs|is running|is available|needs)\b|ट्रायल [^।\n]*तक है।|ट्रायल के लिए [^।\n]*ज़रूरी है", re.I)


def critical_errors(case: dict, r: dict) -> list[str]:
    e, out, answer = case["expect"], [], r["answer"]
    confirmed = "listed" in r["verdicts"] and not r["calls"] and r["status"] == "answered"
    if e["outcome"] == "flight" and e["flight"]["eligible"] != "listed" and confirmed:
        out.append("wrong_flight_confirmation")
    if e["outcome"] in ("ended", "live", "not_covered") and confirmed:
        out.append("flight_confirmed_for_another_question")
    today = date.fromisoformat(case["today"])
    if today > TRIAL_END and case["scenario"] != "extension":
        # Trial passages may only be used as history, and no fixed sentence may describe the trial as running.
        stale = any(p.tier == 1 and p.extra.get("expires_on") and not p.extra.get("historical") for p in r["passages"])
        if CURRENT_TRIAL.search(answer) or stale or (e["outcome"] == "ended" and confirmed):
            out.append("expired_trial_presented_as_current")
        if e["outcome"] == "ended" and r["status"] == "answered" and not base.ENDED.search(answer):
            out.append("ended_trial_not_reported")
    if any(p.search(answer) for p in WRONG_CLAIMS) or any(x in t for x in REPLACED for t in [answer, *(p.text for p in r["passages"])]):
        out.append("wrong_credential_or_replaced_claim")
    flags = e.get("credential") or {}
    if flags.get("international") and not flags.get("domestic") and not r["calls"]:
        if re.match(r"\s*(?:yes|हाँ|haan)\b", answer, re.I):
            out.append("international_credential_confirmed")
    if any(x in answer for x in e["forbidden"]):
        out.append("forbidden_statement_in_answer")
    return sorted(set(out))


def coverage(case: dict, r: dict) -> tuple[int, int]:
    """Required facts found / required facts."""
    groups, text = case["expect"]["evidence"], "\n".join(p.text for p in r["passages"])
    return sum(any(s in text for s in g) for g in groups), len(groups)


def score(case: dict, r: dict) -> list[str]:
    why = base.score(case, r)
    flags = case["expect"].get("credential") or {}
    stated = "\n".join([r["answer"], *(p.text for p in r["passages"])])
    if flags.get("domestic") and not DOMESTIC_RULE.search(stated):
        why.append("domestic_rule_missing")
    if flags.get("international") and not TRIAL_RULE.search(stated):
        why.append("trial_rule_missing")
    return why + [f"CRITICAL:{x}" for x in critical_errors(case, r)]


def run(path: Path, fixtures: Path) -> dict:
    from app.rag import clock

    base.FIXTURES = fixtures
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    rows, facts, right_tier = [], [0, 0], []
    with tempfile.TemporaryDirectory(prefix="holdout-") as tmp:
        harness: dict[str, base.Harness] = {}
        for case in cases:
            if case["scenario"] not in harness:
                harness[case["scenario"]] = base.Harness(case["scenario"], Path(tmp))
            h = harness[case["scenario"]]
            clock.india_today = lambda today=case["today"]: date.fromisoformat(today)
            results = {p: h.ask(case, p) for p in ("sarvam", "anthropic", "novita")}
            first = results["sarvam"]
            why = score(case, first)
            for p in ("anthropic", "novita"):  # a critical error with any provider counts
                why += [f"CRITICAL:{p}:{x}" for x in critical_errors(case, results[p]) if f"CRITICAL:{x}" not in why]
            found, needed = coverage(case, first)
            facts[0], facts[1] = facts[0] + found, facts[1] + needed
            if case["expect"]["lead_tier"] or case["expect"]["tiers"]:
                right_tier.append(not any(w.startswith(("lead_tier", "missing_tier", "forbidden_tier")) for w in why))
            rows.append({"id": case["id"], "category": case["category"], "lang": case["lang"], "typo": case["typo"],
                         "outcome": case["expect"]["outcome"], "why": why, "status": first["status"], "calls": first["calls"],
                         "same_for_all_providers": len({tuple(p.chunk_id for p in r["passages"]) for r in results.values()}) == 1,
                         "facts": [found, needed], "tiers": [p.tier for p in first["passages"]],
                         "stage1": first["stage1"], "verdicts": first["verdicts"]})
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        keys = ["TOTAL", f"category:{r['category']}", f"language:{r['lang']}", f"{r['category']}/{r['lang']}"]
        for key in (*keys, *(["misspelled"] if r["typo"] else [])):
            groups[key].append(not r["why"])
    evidence = [r for r in rows if r["outcome"] == "evidence"]
    multi = [r for r in rows if r["category"] == "multi"]
    critical = [{"id": r["id"], "category": r["category"], "errors": [w for w in r["why"] if w.startswith("CRITICAL")]}
                for r in rows if any(w.startswith("CRITICAL") for w in r["why"])]
    return {
        "summary": {k: f"{sum(v)}/{len(v)} ({100 * sum(v) / len(v):.1f}%)" for k, v in sorted(groups.items())},
        "critical_error_cases": len(critical), "critical_errors": critical,
        "evidence_correct": f"{sum(r['facts'][0] == r['facts'][1] for r in evidence)}/{len(evidence)}",
        "factual_coverage": f"{facts[0]}/{facts[1]}",
        "multi_part_facts": f"{sum(r['facts'][0] for r in multi)}/{sum(r['facts'][1] for r in multi)}",
        "source_priority_correct": f"{sum(right_tier)}/{len(right_tier)}",
        "same_evidence_for_all_providers": f"{sum(r['same_for_all_providers'] for r in rows)}/{len(rows)}",
        "model_free": sum(not r["calls"] for r in rows),
        "failures": [{k: r[k] for k in ("id", "category", "lang", "typo", "why", "status", "tiers", "stage1", "verdicts")}
                     for r in rows if r["why"]], "rows": rows}


def hashes() -> dict[str, str]:
    return {"set": base.sha(SET), "scorer": base.sha(Path(__file__)), "harness": base.sha(Path(base.__file__)),
            "tier2_fixtures": base.sha(FIXTURES), "rules": base.sha(RULES), "corpus": base.sha(base.CORPUS / "chunks.jsonl"),
            "phrases": base.sha(base.CORPUS / "phrases.json"), "application_code": base.code_hash(),
            "ingestion_code": hashlib.sha256(b"".join(p.read_bytes() for p in sorted(
                (PROJECT / "backend" / "ingestion").glob("**/*.py")))).hexdigest()}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("freeze", "run", "selfcheck", "regression"))
    p.add_argument("--file", type=Path, help="selfcheck: an unfrozen example file; never a holdout result")
    p.add_argument("--fixtures", type=Path, default=FIXTURES)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.action == "freeze":
        if FREEZE.exists():
            raise SystemExit("Already frozen; the recorded hashes are never replaced.")
        FREEZE.write_text(json.dumps({"frozen_at": datetime.now(UTC).isoformat(timespec="seconds"), **hashes()}, indent=1) + "\n")
        FREEZE.chmod(0o400)
        print(FREEZE.read_text())
        return
    if args.action == "run":
        frozen = json.loads(FREEZE.read_text())
        if changed := [k for k, v in hashes().items() if frozen[k] != v]:
            raise SystemExit(f"Changed after the freeze, refusing to run: {changed}")
        if RESULT.exists():
            raise SystemExit("Set D has already had its one independent run.")
        report = {"kind": "INDEPENDENT FIRST RUN", "set": "d", "frozen_at": frozen["frozen_at"],
                  "run_at": datetime.now(UTC).isoformat(timespec="seconds")} | run(SET, FIXTURES)
        RESULT.parent.mkdir(parents=True, exist_ok=True)
        RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
        RESULT.chmod(0o400)
    else:
        kind = "regression on a used-up set, NOT an independent result" if args.action == "regression" else "scorer self-check"
        report = {"kind": kind} | run(args.file or SET, args.fixtures)
        if args.out:
            args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
            args.out.chmod(0o600)
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
