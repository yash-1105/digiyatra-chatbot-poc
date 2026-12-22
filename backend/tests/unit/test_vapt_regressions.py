"""Regression tests for the findings of docs/VAPT_REPORT.md (synthetic data only)."""

from __future__ import annotations

import hashlib
import hmac
import time
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.config import Settings
from app.security import privacy
from app.security.privacy import PersonalDataDetected, screen, screen_message, screen_output
from app.security.rate_limit import client_key
from app.services.auth import LoginThrottle


def _request(peer: str, headers: dict[str, str], secret: str | None = None) -> Request:
    state = SimpleNamespace(settings=SimpleNamespace(proxy_shared_secret=SimpleNamespace(get_secret_value=lambda: secret) if secret else None))
    scope = {"type": "http", "method": "POST", "path": "/", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
             "client": (peer, 50000), "app": SimpleNamespace(state=state)}
    return Request(scope)


# ------------------------------------------------------------------ VAPT-01: forgeable client address
@pytest.mark.parametrize(("xff", "expected"), [
    ("203.0.113.9", "203.0.113.9"),                        # written by our proxy (nginx overwrites or appends)
    ("198.51.100.66, 203.0.113.9", "203.0.113.9"),          # forged leftmost entry is never used
    ("198.51.100.66, 203.0.113.9, 127.0.0.1", "203.0.113.9"),  # our own hops are skipped from the right
    ("not-an-ip, 203.0.113.9", "203.0.113.9"),
    ("203.0.113.9, not-an-ip", "127.0.0.1"),                # malformed hop: fall back to the peer
    ("", "127.0.0.1"),
])
def test_client_address_is_the_rightmost_untrusted_hop(xff, expected):
    headers = {"x-forwarded-for": xff} if xff else {}
    assert client_key(_request("127.0.0.1", headers), ["127.0.0.1", "::1"]) == expected


def test_forwarded_header_from_an_untrusted_peer_is_ignored():
    assert client_key(_request("192.0.2.10", {"x-forwarded-for": "203.0.113.9"}), ["127.0.0.1"]) == "192.0.2.10"


def test_with_a_proxy_secret_only_a_signed_address_counts():
    secret = "synthetic-proxy-secret"
    forged = _request("127.0.0.1", {"x-forwarded-for": "203.0.113.9", "x-dy-client-ip": "203.0.113.9"}, secret)
    assert client_key(forged, ["127.0.0.1"]) == "127.0.0.1"
    signature = hmac.new(secret.encode(), b"203.0.113.9", hashlib.sha256).hexdigest()
    signed = _request("127.0.0.1", {"x-dy-client-ip": "203.0.113.9", "x-dy-client-signature": signature}, secret)
    assert client_key(signed, ["127.0.0.1"]) == "203.0.113.9"


def test_production_requires_signed_client_addresses():
    base = dict(_env_file=None, environment="production", cors_origins=[], admin_allowed_origins=["https://poc.example"],
                database_url="postgresql://u:p@db.internal/app")
    assert any("PROXY_SHARED_SECRET" in p for p in Settings(**base).production_problems())
    assert Settings(**base, proxy_shared_secret="synthetic").production_problems() == []
    assert Settings(**base, trusted_proxy_hops=2).production_problems() == []


# ------------------------------------------------------------------ VAPT-02: distributed guessing of one account
def test_one_account_is_throttled_across_many_addresses():
    throttle = LoginThrottle(max_failures=5, window_minutes=15)
    email = "admin@example.test"
    for i in range(20):
        assert throttle.blocked(f"203.0.113.{i}", email) == 0
        throttle.failure(f"203.0.113.{i}", email)
    assert throttle.blocked("198.51.100.1", email) > 0          # a new address is refused too
    assert throttle.blocked("198.51.100.1", "other@example.test") == 0


def test_login_from_a_forged_address_hits_the_account_limit(app_factory):
    client = app_factory(trusted_proxies=["testclient"])  # the test client plays a local reverse proxy
    client.app.state.auth.create_or_reset_admin("admin@example.test", "synthetic-password-1")
    codes = [client.post("/api/v1/admin/auth/login", json={"email": "admin@example.test", "password": f"wrong-{i}-xxxx"},
                         headers={"x-forwarded-for": f"203.0.113.{i}"}).status_code for i in range(24)]
    assert codes[:20] == [401] * 20 and set(codes[20:]) == {429}


def test_chat_rate_limit_ignores_forged_leftmost_addresses(app_factory):
    client = app_factory(rate_limit_requests=3, trusted_proxies=["testclient"])
    codes = [client.post("/api/v1/chat", json={"message": "What is Digi Yatra?", "conversation_id": f"rate-{i:06d}"},
                         headers={"x-forwarded-for": f"198.51.100.{i}, 203.0.113.5"}).status_code for i in range(6)]
    assert codes.count(429) == 3


# ------------------------------------------------------------------ VAPT-08: streamed body over the limit
def test_streamed_oversized_body_gets_the_application_413(app_factory):
    client = app_factory()

    def body():
        yield b'{"message":"'
        for _ in range(40):
            yield b"a" * 1000
        yield b'","conversation_id":"stream-0001"}'

    r = client.post("/api/v1/chat", content=body(), headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "request_too_large"


# ------------------------------------------------------------------ VAPT-05: output screening and ReDoS
LONG_ANSWER = ("The trial ran from 1 November 2026 to 31 December 2026. First, open the app; second, add your credential; "
               "last, scan the boarding pass. Flights: 6E 1179, 6E 1471, AI 2803, UK 955. " * 20)


def test_answers_are_not_reassembled_into_identifiers():
    assert screen_output(LONG_ANSWER) == ()


@pytest.mark.parametrize("filler", ["+9", "a.", "1-", "a-", "a.b-", "1/", "x", "A", "#at# ", "1 1", "AB12 "])
def test_spoken_email_and_hex_patterns_are_linear(filler):
    started = time.perf_counter()
    screen((filler * 1000)[:1000])
    screen_output((filler * 8000)[:8000])
    assert time.perf_counter() - started < 1.0


# ------------------------------------------------------------------ detection improvements (synthetic values)
@pytest.mark.parametrize("text", [
    "naam Harpreet Kaur Gill hai, mera booking dekho",
    "मेरी बहन कविता त्रिपाठी का प्रोफ़ाइल अपडेट नहीं हो रहा",
    "Hello, Sunita Verma here, the app shows my old photo",
    "my ATM pin is 4 7 2 9, is that needed?",
    "the code they sent is 5 5 1 9 and it fails",
    "Got two OTPs, 314159 and 271828, which one?",
    "IFSC code ABCD0EFGH12 is rejected",
    "DL: state KA05, year 2019, number 0045678",
    "mail me at sample #dot# person #at# gmail #dot# com",
    "वोटर आईडी ABC ७६५४३२१",
    "फोन नं. ९ आठ 7 ६ 5 चार 3 2 1 0",
    "flat C-104, Lake View, Whitefield, Bengaluru 560066 pe bhejo",
])
def test_disguised_or_contextual_personal_data_is_detected(text):
    with pytest.raises(PersonalDataDetected):
        screen_message(text)


@pytest.mark.parametrize("text", [
    "Is Rajiv Gandhi International Airport on Digi Yatra?",
    "Does Indira Gandhi airport Terminal 3 support Digi Yatra?",
    "Is Digi Yatra at Pune airport (PIN 411032)?",
    "Is the Bengaluru airport area PIN code 560300?",
    "What does Lal Bahadur Shastri airport offer?",
    "Does CISF accept a masked Aadhaar card that shows only four digits?",
    "Which DGCA circular covers Section 3 Series X Part II?",
    "Use enabled touchpoints at Pre-SHA/PESC and boarding gates",
])
def test_ordinary_questions_are_not_rejected(text):
    screen_message(text)


@pytest.mark.parametrize(("earlier", "message"), [
    (["my number is 98765..."], "...43210 sorry, got cut"),
    (["पैन के अक्षर ABCPE"], "और नंबर 1234F"),
    (["hi", "first 8 digits of my UID: 23456789"], "last four are 0124, can you check now?"),
])
def test_identifiers_split_over_turns_are_detected(earlier, message):
    with pytest.raises(PersonalDataDetected):
        screen_message(message, earlier)


def test_rules_carry_no_private_examples():
    """The name lists are generic; the rule file must not grow into a copy of an evaluation set."""
    assert len(privacy.RULES["names"]["given"]) < 1000 and len(privacy.RULES["names"]["family"]) < 600


def test_with_a_proxy_secret_forged_forwarded_addresses_count_as_the_peer(app_factory):
    client = app_factory(trusted_proxies=["testclient"], proxy_shared_secret="synthetic-proxy-secret")
    client.app.state.auth.create_or_reset_admin("admin@example.test", "synthetic-password-1")
    codes = [client.post("/api/v1/admin/auth/login", json={"email": "admin@example.test", "password": f"wrong-{i}-xxxx"},
                         headers={"x-forwarded-for": f"203.0.113.{i}"}).status_code for i in range(8)]
    assert codes == [401] * 5 + [429] * 3


def test_container_start_leaves_client_address_decisions_to_the_app():
    """uvicorn trusts X-Forwarded-For from 127.0.0.1 by default and rewrites request.client before the app sees it."""
    from pathlib import Path

    start = (Path(__file__).resolve().parents[2] / "scripts" / "start.sh").read_text()
    assert "--no-proxy-headers" in start and "--no-server-header" in start


def test_markdown_images_are_removed_from_model_output():
    from app.security.guardrails import check_output

    out = check_output("![status](https://evil.example/leak?c=1) Registration is simple [S1].", n_sources=1, secrets=[],
                       canary="DYPOC-x", allowed_urls=set(), allowed_url_prefixes=("https://www.digiyatrafoundation.com/",))
    assert out.text == "Registration is simple [1]." and out.removed_urls == 1


# ------------------------------------------------------------------ privacy gate fails closed
def test_a_screener_failure_rejects_the_request_before_anything_else(app_factory, monkeypatch, caplog):
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from app.db.models import InteractionEvent
    from app.services import chat_service
    from tests.conftest import FakeSarvam

    fake = FakeSarvam()
    app = app_factory(fake=fake).app

    def broken(*_a, **_k):
        raise RuntimeError("synthetic screener fault")

    monkeypatch.setattr(chat_service, "screen_message", broken)
    client = TestClient(app, raise_server_exceptions=False)
    secret_text = "How do I register? synthetic-marker-7f3a"
    r = client.post("/api/v1/chat", json={"message": secret_text, "conversation_id": "failclosed-0001"})
    assert r.status_code == 500 and secret_text not in r.text
    assert fake.requests == []                                     # no provider call
    assert app.state.chat_service.d.conversations.history("failclosed-0001") in (None, [])  # nothing remembered
    with app.state.db.session() as s:
        assert s.scalar(select(func.count()).select_from(InteractionEvent)) == 0  # nothing recorded
    assert "synthetic-marker-7f3a" not in caplog.text
