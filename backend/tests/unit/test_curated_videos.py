import pytest

from app.schemas.chat import ChatRequest
from app.security.guardrails import assess_input
from app.services.curated_videos import VIDEOS, recommend


@pytest.mark.parametrize(("question", "previous", "expected"), [
    ("How do I download Digi Yatra?", None, "registration"),
    ("Digi Yatra ka registration kaise karu?", None, "registration"),
    ("आधार से पंजीकरण कैसे करूँ?", None, "aadhaar"),
    ("How do I register using DigiLocker?", None, "digilocker"),
    ("मैं डिजी यात्रा में अपने बच्चे को कैसे जोड़ सकता हूँ?", None, "dependents"),
    ("डिजी यात्रा में अपनी पहचान कैसे हटाएँ?", None, "credential-delete"),
    ("Digi Yatra pe boarding pass kaise add karu?", None, "smart-share"),
    ("How do I use Digi Yatra at the airport?", None, None),
    ("How do I register my international ePassport?", None, None),
    ("What if facial recognition fails at the e-gate?", None, None),
    ("Can you show me a video for that?", "How do I register using DigiLocker?", "digilocker"),
    ("Can you show me a video for that?", "How do I register my international ePassport?", None),
    ("Can you show me a video for that?", "How do I download Chrome?", None),
    ("How do I delete my account?", "How do I delete a credential?", None),
    ("What is the weather in Delhi?", "How do I register for Digi Yatra?", None),
    ("How do I register with a Driving Licence?", None, None),
])
def test_match_curated_video(question, previous, expected):
    item = recommend(question, previous)
    assert (item.id if item else None) == expected
    if item:
        assert item in VIDEOS and item.enabled
        assert item.url.startswith("https://www.youtube.com/watch?v=")


def test_recommendation_uses_same_allowlist_for_three_providers_and_preserves_answer(app_factory):
    client = app_factory()
    service = client.app.state.chat_service
    question = "How do I register using DigiLocker?"
    source_status = service._response(ChatRequest(message=question, conversation_id="test-video"), "Grounded answer", "answered")
    for provider in ("sarvam", "anthropic", "novita"):
        req = ChatRequest(message=question, conversation_id="test-video", provider=provider)
        value = service._recommend_video(req, assess_input(question), source_status, None)
        assert value.answer == source_status.answer
        assert len(value.sources) == 1
        assert value.sources[0].source_type == "curated_video"
        assert value.sources[0].url == "https://www.youtube.com/watch?v=7z7iLNSkFg4"
