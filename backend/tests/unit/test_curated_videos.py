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
    item = recommend(question, [previous] if previous else [])
    assert (item.id if item else None) == expected
    if item:
        assert item in VIDEOS and item.enabled
        assert item.url.startswith("https://www.youtube.com/watch?v=")


@pytest.mark.parametrize(("earlier", "expected"), [  # newest first
    (["What if I don't have Aadhaar?", "Can I do that using DigiLocker?", "How do I register for Digi Yatra?"], "registration"),
    (["क्या आधार ज़रूरी है?", "How do I register using DigiLocker?"], "digilocker"),
    (["How does the international trial work?", "How do I register for Digi Yatra?"], None),  # the subject changed
    (["What is the weather in Delhi?", "How do I register for Digi Yatra?"], None),
])
def test_video_request_finds_the_latest_subject_with_a_tutorial(earlier, expected):
    for request in ("Can you show me a video?", "वीडियो दिखाओ", "video dikhao", "koi video hai kya?", "क्या कोई वीडियो है?"):
        item = recommend(request, earlier)
        assert (item.id if item else None) == expected


def test_video_follow_up_works_without_collected_videos(app_factory):
    """Production has no API-collected video records: the reviewed links must carry the whole flow."""
    client = app_factory()
    for question in ("How do I register for Digi Yatra?", "What if I don't have Aadhaar?", "Can you show me a video?"):
        body = client.post("/api/v1/chat", json={"message": question, "conversation_id": "video-chain-1"}).json()
    assert body["status"] == "answered"
    assert [s["url"] for s in body["sources"]] == ["https://www.youtube.com/watch?v=-nlJBCwg0nM"]


def test_recommendation_uses_same_allowlist_for_three_providers_and_preserves_answer(app_factory):
    client = app_factory()
    service = client.app.state.chat_service
    question = "How do I register using DigiLocker?"
    source_status = service._response(ChatRequest(message=question, conversation_id="test-video"), "Grounded answer", "answered")
    for provider in ("sarvam", "anthropic", "novita"):
        req = ChatRequest(message=question, conversation_id="test-video", provider=provider)
        value = service._recommend_video(req, assess_input(question), source_status)
        assert value.answer == source_status.answer
        assert len(value.sources) == 1
        assert value.sources[0].source_type == "curated_video"
        assert value.sources[0].url == "https://www.youtube.com/watch?v=7z7iLNSkFg4"
