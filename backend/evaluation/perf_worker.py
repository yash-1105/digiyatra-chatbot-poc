"""Worker for ``evaluation.performance``: runs unchanged on the current AND the previous backend.

Run by path with PYTHONPATH set to the backend under test. It uses synthetic databases and mocked providers;
outbound network connections are refused. Modes: retrieval | chat | cold | serve.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

T0 = time.perf_counter()


def block_network() -> None:
    import socket

    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if str(host).startswith("/") or str(host) in ("127.0.0.1", "::1", "localhost"):
            return real(self, address)
        raise OSError("benchmark: outbound network blocked")

    socket.socket.connect = connect


def rows_for(job: dict) -> list[dict]:
    rows = [json.loads(x) for x in Path(job["corpus"]).read_text().splitlines()]
    try:  # search phrases, exactly as load_corpus() attaches them (older code has none)
        from ingestion.corpus import attach_phrases, load_phrases
    except ImportError:
        pass
    else:
        attach_phrases(rows, load_phrases(Path(job["corpus"]).parent)[0])
    try:  # review decisions, exactly as load_corpus() applies them
        from ingestion.corpus import apply_eligibility, load_eligibility
    except ImportError:
        pass
    else:
        apply_eligibility(rows, load_eligibility(Path(job["corpus"]).parent)[0])
    if not job["primary"]:
        rows = [r for r in rows if r.get("source_tier") != 1]
    return rows + job["official"]


def build_retriever(job: dict, where: Path):
    from app.rag.embeddings import LexicalEmbedder
    from app.rag.retriever import Retriever
    from app.rag.store import KnowledgeIndex

    index = KnowledgeIndex(where)
    if not index.exists():
        index.build(rows_for(job), LexicalEmbedder())
    return Retriever(index, index.load_embedder())


def make_app(job: dict, index_dir: Path, retriever=None, calls: list | None = None):
    import httpx

    from app.clients.anthropic import AnthropicChatClient
    from app.clients.novita import NovitaChatClient
    from app.clients.sarvam import SarvamChatClient
    from app.config import Settings
    from app.db.migrate import upgrade
    from app.main import create_app
    from app.security.rate_limit import RateLimiter
    from app.services.knowledge import SOURCES, Knowledge

    settings = Settings(_env_file=None, ai_calls_per_hour=0, SARVAM_API_KEY="sk_test_benchmark", database_url=job["database_url"],
                        index_dir=index_dir, rate_limit_requests=10**6, knowledge_enrichment_enabled=True,
                        conversational_answers_enabled=True, log_level="ERROR")
    upgrade(settings.database_url)
    calls = calls if calls is not None else []

    def answer(system: str, messages: list[dict]) -> str:
        import re

        prompt = messages[-1]["content"]
        calls.append({"system": system, "messages": messages})
        m = re.search(r"\[S1\][^\n]*\n<<<\n(.+?)\n>>>", prompt, re.S)
        if not m:
            return "INSUFFICIENT_EVIDENCE"
        body = re.sub(r"^\s*\d+[.)]\s+", "", re.sub(r"^Q:.*?\nA:\s*", "", m.group(1), flags=re.S))
        return re.split(r"(?<=[.!?।])\s", body.strip())[0] + " [S1]"

    def sarvam(request):
        b = json.loads(request.content)
        text = answer(b["messages"][0]["content"], b["messages"][1:])
        return httpx.Response(200, json={"id": "x", "object": "chat.completion", "model": "sarvam-105b", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    def anthropic(request):
        b = json.loads(request.content)
        return httpx.Response(200, json={"model": "claude-haiku-5-5", "stop_reason": "end_turn", "usage": {},
                                         "content": [{"type": "text", "text": answer(str(b.get("system")), b["messages"])}]})

    def novita(request):
        b = json.loads(request.content)
        return httpx.Response(200, json={"model": "qwen/qwen3.8-flash", "usage": {}, "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": answer(
                b["messages"][0]["content"], b["messages"][1:])}}]})

    app = create_app(settings, retriever=retriever, llm=SarvamChatClient(
        "sk_test_benchmark", transport=httpx.MockTransport(sarvam), backoff_base_s=0.0, max_retries=0))
    app.state.providers["anthropic"] = AnthropicChatClient("x", transport=httpx.MockTransport(anthropic))
    app.state.providers["novita"] = NovitaChatClient("x", transport=httpx.MockTransport(novita))
    app.state.anthropic_rate_limiter = app.state.novita_rate_limiter = RateLimiter(10**6, 60)
    knowledge = Knowledge(app.state.db)
    if not knowledge.inventory():  # the reviewed statements, through the normal verify + review path
        for sid in ("pib-2331200", "pib-2331200-domestic"):
            html = "<p>Posted On: 01 NOV 2026</p>" + "".join(f"<p>{' '.join(b)}</p>" for b in SOURCES[sid].checks)
            knowledge.review(knowledge.verify(sid, snapshot=html), "published", "benchmark")
    return app


def retrieval(job: dict, tmp: Path) -> list[dict]:
    from app.services.context import select_context
    from app.services.prompts import format_evidence

    r = build_retriever(job, tmp / "index")
    staged = hasattr(r, "plan")

    def once(c: dict) -> dict:
        q, prev = c["question"], c["previous"]
        a = time.perf_counter()
        plan_ms = lower_ms = 0.0
        if staged:
            q, prev = r.correct(q), [r.correct(p) for p in prev]  # spelling tolerance is part of every request
            plan = r.plan(q, prev, follow_up=bool(prev))
            b = time.perf_counter()
            plan_ms = (b - a) * 1000
            # Same decision as the chat service: a primary plan is completed part by part; otherwise tiers 2 then 3.
            hits = r.complete(plan, {}, 5) if plan.used else ([] if plan.expired else r.lower(" ".join([*prev, q]), 5))
            lower_ms = (time.perf_counter() - b) * 1000
        else:
            hits = r.search(" ".join([*prev, q]), 5)
            lower_ms = (time.perf_counter() - a) * 1000
        e = time.perf_counter()
        chosen = select_context(hits, 1800, 3)
        text = format_evidence(chosen, {}) if chosen else ""
        z = time.perf_counter()
        return {"category": c["category"], "lang": c["lang"], "total": (z - a) * 1000, "plan": plan_ms, "search": lower_ms,
                "evidence": (z - e) * 1000, "chars": len(text)}

    import random

    cases = list(job["cases"])
    for c in cases:
        once(c)  # warm-up pass, not recorded
    out = []
    for n in range(job["repeats"]):
        random.Random(n).shuffle(cases)
        out += [once(c) for c in cases]
    return out


def chat(job: dict, tmp: Path) -> list[dict]:
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app.services.usage import estimate_tokens

    calls: list[dict] = []
    queries = [0]
    app = make_app(job, tmp / "index", build_retriever(job, tmp / "index"), calls)
    event.listen(app.state.db.engine, "before_cursor_execute", lambda *a: queries.__setitem__(0, queries[0] + 1))
    out = []
    with TestClient(app) as client:
        for n, c in enumerate([*job["cases"][:10], *job["cases"]]):
            cid = f"bench-{n:05d}"
            body = {"conversation_id": cid, "provider": "sarvam", "locale": "hi" if c["lang"] == "hi" else "en"}
            for p in c["previous"]:
                client.post("/api/v1/chat", json=body | {"message": p})
            calls.clear()
            queries[0] = 0
            t = time.perf_counter()
            res = client.post("/api/v1/chat", json=body | {"message": c["question"]})
            ms = (time.perf_counter() - t) * 1000
            if n < 10:
                continue  # warm-up
            tok = {"evidence": 0, "history": 0, "system": 0, "request": 0}
            for call in calls:
                last = call["messages"][-1]["content"]
                tok["evidence"] += estimate_tokens(last[:last.find("</evidence>") + 11]) if "</evidence>" in last else 0
                tok["history"] += sum(estimate_tokens(m["content"]) for m in call["messages"][:-1])
                tok["system"] += estimate_tokens(call["system"])
                tok["request"] += estimate_tokens(call["system"]) + sum(estimate_tokens(m["content"]) for m in call["messages"])
            data = res.json() if res.status_code == 200 else {}
            out.append({"category": c["category"], "lang": c["lang"], "ms": ms, "sql": queries[0], "calls": len(calls),
                        "status": data.get("status", f"http_{res.status_code}"),
                        "tiers": ",".join(str(t) for t in sorted({s.get("source_tier", 0) for s in data.get("sources", [])})),
                        **tok})
    return out


def cold(job: dict, tmp: Path) -> dict:
    """One fresh process: what a restarted container does. Cached OS files are not dropped."""
    import app.main  # noqa: F401

    imported = time.perf_counter()
    build_retriever(job, tmp / "index")  # first build = ensure-index after a redeploy
    built = time.perf_counter()
    r = build_retriever(job, tmp / "index")  # open an existing index and load it into memory
    loaded = time.perf_counter()
    from fastapi.testclient import TestClient

    app_ = make_app(job, tmp / "index", r)
    ready = time.perf_counter()
    times = []
    with TestClient(app_) as client:
        for n, c in enumerate(job["cases"]):
            t = time.perf_counter()
            client.post("/api/v1/chat", json={"message": c["question"], "conversation_id": f"cold-{n:04d}"})
            times.append((time.perf_counter() - t) * 1000)
    return {"import_ms": (imported - T0) * 1000, "index_build_ms": (built - imported) * 1000,
            "index_load_ms": (loaded - built) * 1000, "app_create_ms": (ready - loaded) * 1000,
            "first_request_ms": times[0], "second_request_ms": times[1]}


def serve(job: dict, tmp: Path) -> None:
    import threading

    import uvicorn

    app = make_app(job, tmp / "index", build_retriever(job, tmp / "index"))

    @app.post("/__bench/rebuild")
    def rebuild():
        def work():
            new = build_retriever(job, tmp / f"index-{time.monotonic_ns()}")
            app.state.chat_service.d.retriever = new  # the same single-assignment swap that publication uses
            app.state.retriever = new

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    uvicorn.run(app, host="127.0.0.1", port=job["port"], log_level="error", access_log=False)


if __name__ == "__main__":
    block_network()
    job = json.loads(Path(sys.argv[1]).read_text())
    os.environ.pop("YOUTUBE_API_KEY", None)
    with tempfile.TemporaryDirectory(prefix="bench-") as d:
        result = {"retrieval": retrieval, "chat": chat, "cold": cold, "serve": serve}[job["mode"]](job, Path(d))
    Path(job["out"]).write_text(json.dumps(result))
