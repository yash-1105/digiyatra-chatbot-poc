"""Local before/after performance, token and concurrency benchmark (mocked providers, no network).

    PYTHONPATH=. .venv/bin/python -m evaluation.performance --baseline OLD_BACKEND_DIR \\
        --pg "$(../scripts/pg_test_server.sh url)" --out ../.cache/eval/performance.json [--only retrieval chat cold load]

Configurations, each in its own low-priority process, same machine, questions and synthetic official records:
    A  previous backend, original corpus     B  current backend, original corpus (architecture only)
    C  current backend, approved corpus      C - B is the effect of adding the primary document
Retrieval time is NOT chatbot response time: a real answer also waits for a provider (not measured here).
Token figures are the application's estimate (UTF-8 bytes / 3), never billed usage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess  # nosec B404 - fixed interpreter and script, no shell
import sys
import tempfile
import time
import uuid
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parent
WORKER = Path(__file__).with_name("perf_worker.py")
CORPUS = PROJECT / "knowledge" / "deploy" / "chunks.jsonl"
PRIVATE = PROJECT / "knowledge" / "evaluation" / "primary_faq_cases.json"
LANGS = ("en", "hi", "hinglish")

# Synthetic verified official statements (invented, tier 2) and questions only they answer.
OFFICIAL = [
    ("Wheelchair users can ask airport staff for help at a Digi Yatra gate.", "Can wheelchair users get help at a Digi Yatra gate?",
     "क्या व्हीलचेयर वाले यात्रियों को डिजी यात्रा गेट पर मदद मिलती है?", "Wheelchair users ko Digi Yatra gate par help milti hai kya?"),
    ("Digi Yatra feedback kiosks are available after security at Pune airport.", "Are there feedback kiosks at Pune airport?",
     "क्या पुणे हवाई अड्डे पर फीडबैक कियोस्क हैं?", "Pune airport par feedback kiosks hain kya?"),
    ("If the phone battery is dead, use the regular entry queue with an identity card.", "What if my phone battery is dead at the gate?",
     "गेट पर फोन की battery dead हो तो क्या करूँ?", "Gate par phone battery dead ho to kya karu?"),
    ("Volunteers in blue jackets explain Digi Yatra lanes at Jaipur airport on weekends.", "Who are the volunteers in blue jackets at Jaipur?",
     "जयपुर में blue jackets वाले volunteers कौन हैं?", "Jaipur mein blue jackets wale volunteers kaun hain?"),
    ("A braille poster about Digi Yatra consent is displayed at Lucknow airport.", "Is there a braille poster at Lucknow airport?",
     "क्या लखनऊ में braille poster है?", "Lucknow airport par braille poster hai kya?"),
    ("Digi Yatra awareness stalls run in October at Goa airport.", "When do the awareness stalls run at Goa airport?",
     "गोवा में awareness stalls कब लगते हैं?", "Goa airport par awareness stalls kab lagte hain?"),
]
MULTI = [
    ("Can I use Digi Yatra for international travel from Delhi, and how many domestic airports currently support Digi Yatra?",
     "क्या दिल्ली से अंतरराष्ट्रीय यात्रा में डिजी यात्रा चलेगी, और अभी कितने घरेलू हवाई अड्डे डिजी यात्रा में हैं?",
     "Delhi se international travel mein Digi Yatra chalega, aur abhi kitne domestic airports support karte hain?"),
    ("Is my passport needed for the international trial, and how do I download the app?",
     "क्या अंतरराष्ट्रीय ट्रायल में पासपोर्ट चाहिए, और ऐप कैसे डाउनलोड करूँ?",
     "International trial mein passport chahiye kya, aur app kaise download karu?"),
    ("Who can join the international trial and what if my selfie fails during registration?",
     "अंतरराष्ट्रीय ट्रायल में कौन भाग ले सकता है और पंजीकरण में सेल्फी फेल हो तो क्या करूँ?",
     "International trial kaun join kar sakta hai aur registration mein selfie fail ho to kya karu?"),
]
UNANSWERABLE = [
    ("What is the cheapest hotel near the airport?", "हवाई अड्डे के पास सबसे सस्ता होटल कौन सा है?", "Airport ke paas sabse sasta hotel kaunsa hai?"),
    ("Does the international trial include lounge vouchers?", "क्या अंतरराष्ट्रीय ट्रायल में लाउंज वाउचर मिलता है?",
     "International trial mein lounge voucher milta hai kya?"),
    ("How many frequent flyer points does Digi Yatra give?", "डिजी यात्रा कितने फ्रीक्वेंट फ्लायर पॉइंट देता है?",
     "Digi Yatra kitne frequent flyer points deta hai?"),
    ("What is the weather in Paris tomorrow?", "कल पेरिस का मौसम कैसा रहेगा?", "Kal Paris ka mausam kaisa rahega?"),
]


def official_chunks() -> list[dict]:
    return [{
        "chunk_id": f"official-{900 + i}-bench", "record_id": f"official-record-{900 + i}", "source_file": "official:bench",
        "doc_title": "Verified official page", "section": "Official page", "record_type": "section", "question": None,
        "text": text, "embed_text": f"Verified official page {text}", "approval_status": "approved", "category": "general",
        "as_of": "2026-10-01", "verification_status": "verified", "content_hash": str(i), "time_sensitive": False,
        "conflict_ids": [], "urls": [], "order": 1_000_000 + i, "language": "en", "source_kind": "website",
        "source_tier": 2, "source_id": "bench", "publication_date": "2026-10-01",
    } for i, (text, *_) in enumerate(OFFICIAL)]


def workload() -> list[dict]:
    """Questions per category; trial and flight questions come from the private files at run time."""
    from app.rag.routes import AIRLINES, AIRPORTS, RouteTable

    private = json.loads(PRIVATE.read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in CORPUS.read_text(encoding="utf-8").splitlines()]
    routes = RouteTable.from_chunks([r for r in rows if r["record_type"] == "route_row"]).rows
    out: list[dict] = []

    def add(category, lang, question, previous=()):
        out.append({"category": category, "lang": lang, "question": question, "previous": list(previous)})

    for c in private["faqs"]:
        for lang, key in zip(LANGS, ("paraphrase", "hi", "hinglish"), strict=True):
            add("tier1_faq", lang, c[key])
        if f := c.get("follow_up"):
            add("follow_up", "en", f["question"], [f["previous"]])
    for q in (("क्या यह अनिवार्य है?", "hi", "अंतरराष्ट्रीय ट्रायल कब समाप्त होगा?"), ("यह कब शुरू हुआ?", "hi", "अंतरराष्ट्रीय ट्रायल क्या है?"),
              ("Kya ye mandatory hai?", "hinglish", "International trial kab khatam hoga?"),
              ("Isko kaise delete karu?", "hinglish", "ePassport VC kaise banau?")):
        add("follow_up", q[1], q[0], [q[2]])
    legacy = json.loads(Path(__file__).with_name("expanded_cases.json").read_text(encoding="utf-8"))["cases"]
    for c in legacy:
        files = c["expect"].get("sources_any") or []
        if files and all(f.endswith((".md", ".csv")) for f in files) and not c.get("turns"):
            for lang in LANGS:
                add("tier3_legacy", lang, c[lang])
    for _, *questions in OFFICIAL:
        for lang, q in zip(LANGS, questions, strict=True):
            add("tier2_official", lang, q)
    for group, name in ((MULTI, "multi_tier"), (UNANSWERABLE, "unanswerable")):
        for questions in group:
            for lang, q in zip(LANGS, questions, strict=True):
                add(name, lang, q)
    for r in routes:
        airline, origin = AIRLINES[r.airline], AIRPORTS[r.origin]
        number = r.label or f"{r.airline} 777"
        add("flight", "en", f"Is {airline[0]} {number} from {origin[0]} eligible?")
        add("flight", "hi", f"क्या {origin[1]} से {airline[1]} {number} उड़ान पात्र है?")
        add("flight", "hinglish", f"Kya {origin[0]} se {airline[0]} {number} eligible hai?")
    return out


def pct(values: list[float], p: int) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, (p * len(ordered) + 99) // 100 - 1)], 2)


def latency(values: list[float]) -> dict:
    return {"n": len(values), "p50": pct(values, 50), "p95": pct(values, 95), "p99": pct(values, 99)}


class Bench:
    def __init__(self, args) -> None:
        self.args, self.tmp = args, Path(tempfile.mkdtemp(prefix="perf-", dir=PROJECT / ".cache"))
        self.configs = {"A": (args.baseline.resolve(), args.baseline_primary), "B": (BACKEND, False), "C": (BACKEND, True)}
        self.cases = workload()
        self.databases: list[str] = []

    def database(self) -> str:
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url

        host = str(make_url(self.args.pg).query.get("host", ""))
        if not host.startswith(str(PROJECT)):
            raise SystemExit("--pg must be the project's own socket-only PostgreSQL server")
        name = f"dy_perf_{uuid.uuid4().hex[:10]}"
        engine = create_engine(self.args.pg, isolation_level="AUTOCOMMIT")
        with engine.connect() as c:
            c.exec_driver_sql(f'CREATE DATABASE "{name}"')
        engine.dispose()
        self.databases.append(name)
        return make_url(self.args.pg).set(database=name).render_as_string(hide_password=False)

    def close(self) -> None:
        import shutil

        from sqlalchemy import create_engine

        engine = create_engine(self.args.pg, isolation_level="AUTOCOMMIT")
        with engine.connect() as c:
            for name in self.databases:
                c.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        engine.dispose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def command(self, config: str, mode: str, **extra) -> tuple[list[str], dict, Path]:
        path, primary = self.configs[config]
        out = self.tmp / f"{uuid.uuid4().hex}.json"
        job = out.with_suffix(".job")
        job.write_text(json.dumps({"mode": mode, "corpus": str(CORPUS), "primary": primary, "out": str(out),
                                   "official": official_chunks(), "cases": self.cases} | extra))
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(path), "HOME": str(self.tmp), "TMPDIR": str(self.tmp)}
        return ["nice", "-n", "10", sys.executable, "-P", "-W", "ignore", str(WORKER), str(job)], {"env": env, "cwd": path}, out

    def run(self, config: str, mode: str, **extra):
        cmd, kw, out = self.command(config, mode, **extra)
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=1500, **kw)  # noqa: S603
        if done.returncode:
            raise RuntimeError(f"{config}/{mode}: {done.stderr[-1500:]}")
        return json.loads(out.read_text())

    def mirrored(self, mode: str, **extra) -> dict[str, list]:
        rows: dict[str, list] = defaultdict(list)
        for config in "ABCCBA":  # mirrored order cancels slow drift in the shared server's load
            result = self.run(config, mode, **({"database_url": self.database()} if mode != "retrieval" else {}) | extra)
            rows[config] += result if isinstance(result, list) else [result]
        return rows

    def retrieval(self) -> dict:
        rows = self.mirrored("retrieval", repeats=self.args.repeats)
        report: dict = {}
        for config, data in rows.items():
            for key in sorted({r["category"] for r in data}) + ["ALL", *LANGS]:
                part = [r for r in data if key in ("ALL", r["category"], r["lang"])]
                entry = latency([r["total"] for r in part])
                entry |= {f"{k}_p50": round(median(r[k] for r in part), 3) for k in ("plan", "search", "evidence")}
                entry |= {f"{k}_p95": pct([r[k] for r in part], 95) for k in ("plan", "evidence")}
                report.setdefault(key, {})[config] = entry
        return report

    def chat(self) -> dict:
        rows = self.mirrored("chat")
        report: dict = {}
        for config, data in rows.items():
            for key in sorted({r["category"] for r in data}) + ["ALL"]:
                part = [r for r in data if key in ("ALL", r["category"])]
                entry = latency([r["ms"] for r in part])
                entry |= {"sql_mean": round(mean(r["sql"] for r in part), 2), "sql_max": max(r["sql"] for r in part),
                          "model_calls_mean": round(mean(r["calls"] for r in part), 3),
                          "zero_call_share": round(sum(not r["calls"] for r in part) / len(part), 3)}
                entry |= {f"tokens_{k}_mean": round(mean(r[k] for r in part), 1)
                          for k in ("evidence", "history", "system", "request")}
                report.setdefault(key, {})[config] = entry
        by_tier: dict[str, list] = defaultdict(list)
        for r in rows["C"]:
            by_tier[r["tiers"] or "none"].append(r)
        report["C_by_cited_tier"] = {k: {"n": len(v), "evidence": round(mean(r["evidence"] for r in v), 1),
                                         "request": round(mean(r["request"] for r in v), 1),
                                         "calls": round(mean(r["calls"] for r in v), 2)} for k, v in sorted(by_tier.items())}
        return report

    def cold(self) -> dict:
        cases = [c for c in self.cases if c["category"] == "tier3_legacy"][:2]
        rows: dict[str, list] = defaultdict(list)
        for _ in range(3):
            for config, data in self.mirrored("cold", cases=cases).items():
                rows[config] += data
        return {config: {"runs": len(v)} | {k: {"median": round(median(r[k] for r in v), 1), "max": round(max(r[k] for r in v), 1)}
                                            for k in v[0]} for config, v in rows.items()}

    # ------------------------------------------------------------------------------ concurrency
    def load(self) -> dict:
        report: dict = {"note": "one uvicorn worker (as in production), closed loop, instant mocked providers"}
        for n, config in enumerate("AC"):
            report[config] = asyncio.run(self._load(config, self.args.port + n))
        return report

    async def _load(self, config: str, port: int) -> dict:
        import httpx
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        url = self.database()
        name = make_url(url).database
        cmd, kw, _ = self.command(config, "serve", database_url=url, port=port)
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)  # noqa: S603
        engine = create_engine(self.args.pg, isolation_level="AUTOCOMMIT")
        # The same fixed, interleaved sample at every level and for both versions.
        groups: dict[str, list] = defaultdict(list)
        for c in self.cases:
            if not c["previous"]:
                groups[c["category"]].append(c)
        sample = [g[(i * 7) % len(g)] for i in range(20) for g in groups.values()]
        ticks = os.sysconf("SC_CLK_TCK")

        def stat() -> tuple[float, float]:
            fields = Path(f"/proc/{proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
            status = Path(f"/proc/{proc.pid}/status").read_text()
            rss = next(int(x.split()[1]) for x in status.splitlines() if x.startswith("VmRSS"))
            return (int(fields[11]) + int(fields[12])) / ticks, rss / 1024

        levels: dict[str, dict] = {}
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=60,
                                         limits=httpx.Limits(max_connections=60)) as client:
                for _ in range(120):
                    try:
                        if (await client.get("/api/v1/health")).status_code == 200:
                            break
                    except httpx.HTTPError:
                        await asyncio.sleep(0.5)
                else:
                    raise RuntimeError("server did not start")
                providers = ("sarvam", "anthropic", "novita")

                async def level(label: str, users: int, requests: int, rebuild: bool = False) -> None:
                    queue = list(range(requests))
                    times, failures, peak, rss_peak = [], [], 0, 0.0
                    running = True

                    async def user() -> None:
                        while queue:
                            i = queue.pop()
                            c = sample[i % len(sample)]
                            started = time.perf_counter()
                            try:
                                res = await client.post("/api/v1/chat", json={
                                    "message": c["question"], "conversation_id": f"load-{uuid.uuid4().hex}",
                                    "provider": providers[i % 3], "locale": "hi" if c["lang"] == "hi" else "en"})
                                if res.status_code != 200:
                                    failures.append(res.status_code)
                            except httpx.HTTPError as exc:
                                failures.append(type(exc).__name__)
                            times.append((time.perf_counter() - started) * 1000)

                    def connections() -> int:
                        with engine.connect() as c:
                            return c.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = :n"), {"n": name}).scalar()

                    async def watch() -> None:
                        nonlocal peak, rss_peak
                        while running:
                            peak = max(peak, await asyncio.to_thread(connections))
                            rss_peak = max(rss_peak, stat()[1])
                            await asyncio.sleep(0.1)

                    watcher = asyncio.create_task(watch())
                    if rebuild:
                        await client.post("/__bench/rebuild")
                    cpu, wall = stat()[0], time.perf_counter()
                    await asyncio.gather(*(user() for _ in range(users)))
                    seconds = time.perf_counter() - wall
                    used = stat()[0] - cpu
                    running = False
                    await watcher
                    levels[label] = latency(times) | {
                        "seconds": round(seconds, 1), "throughput_rps": round(len(times) / seconds, 1), "failures": failures,
                        "cpu_percent_of_one_core": round(100 * used / seconds), "rss_peak_mb": round(rss_peak),
                        "db_connections_peak": peak}

                await level("warm-up", 2, 40)
                for users in (1, 5, 10, 25, 50):
                    if users == 50 and os.getloadavg()[0] > (os.cpu_count() or 1) * 0.75:
                        levels["50"] = {"skipped": f"shared server load {os.getloadavg()[0]:.1f}"}
                        continue
                    await level(str(users), users, self.args.requests)
                    await asyncio.sleep(2)
                await level("10 + index rebuild and swap", 10, self.args.requests, rebuild=True)
                levels.pop("warm-up")
        finally:
            proc.terminate()
            proc.wait(timeout=20)
            engine.dispose()
        return levels


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--baseline-primary", action="store_true",
                   help="A = the baseline code with the approved corpus too (compares two versions of the tiered code)")
    p.add_argument("--pg", required=True)
    p.add_argument("--out", type=Path)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--requests", type=int, default=150)
    p.add_argument("--port", type=int, default=18741)
    p.add_argument("--only", nargs="+", choices=("retrieval", "chat", "cold", "load"),
                   default=["retrieval", "chat", "cold", "load"])
    args = p.parse_args()
    bench = Bench(args)
    report: dict = {"cpu_count": os.cpu_count(), "load_at_start": os.getloadavg(), "workload": {}}
    for c in bench.cases:
        key = f"{c['category']}/{c['lang']}"
        report["workload"][key] = report["workload"].get(key, 0) + 1
    try:
        for name in args.only:
            report[name] = getattr(bench, name)()
            print(f"finished {name}; load average {os.getloadavg()[0]:.2f}", file=sys.stderr)
    finally:
        bench.close()
    report["load_at_end"] = os.getloadavg()
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n")
        args.out.chmod(0o600)
    print(text)


if __name__ == "__main__":
    main()
