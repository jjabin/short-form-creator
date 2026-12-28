import json

import httpx
import pytest

from storyreels import story

LINES = ["The lights went out and somebody in the kitchen said my name twice."] * 10
GOOD = {"title": "A voice in the kitchen", "lines": LINES, "caption": "Hm", "hashtags": ["#a b"]}


def writer(replies, monkeypatch, seen=None):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.test/v1")
    replies = iter(replies)

    def handle(request):
        if seen is not None:
            seen.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}}]})

    return story.Writer(httpx.Client(transport=httpx.MockTransport(handle)))


def test_bad_replies_are_sent_back_until_one_is_usable(monkeypatch):
    seen = []
    short = json.dumps({**GOOD, "lines": ["One.", "Two.", "Three."]})
    result = writer(["   ", short, json.dumps(GOOD)], monkeypatch, seen).write("narrated", "x", [])
    assert result.title == "A voice in the kitchen"
    assert seen[0][0] == "http://llm.test/v1/chat/completions"
    assert "words" in seen[2][1]["messages"][-1]["content"]


def test_a_used_title_is_refused(monkeypatch):
    with pytest.raises(story.StoryError, match="already used"):
        writer([json.dumps(GOOD)] * 3, monkeypatch).write(
            "narrated", "x", ["a VOICE in the kitchen"]
        )


def test_missing_key_is_explained(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    with pytest.raises(story.StoryError, match="LLM_API_KEY"):
        story.Writer().write("narrated", "x", [])


def test_text_is_reduced_to_what_the_font_can_draw():
    parsed = story.parse(
        {**GOOD, "format": "narrated", "title": "It\u2019s \U0001f631 caf\u00e9\u2014now"}
    )
    assert parsed.title == "It's café, now"
    assert parsed.hashtags == ["ab"]


def test_caption_stays_within_instagrams_limit():
    parsed = story.parse({**GOOD, "format": "narrated", "caption": "x" * 5000})
    assert len(parsed.full_caption()) <= 2200
    assert parsed.full_caption().endswith("#ab")


def test_chat_needs_both_people():
    lines = [{"speaker": "me", "text": "hello there"}] * 4
    with pytest.raises(story.StoryError, match="both people"):
        story.parse({"format": "chat", "title": "t", "lines": lines}, check_length=False)
