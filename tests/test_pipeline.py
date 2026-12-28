import json
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from storyreels import config, story
from storyreels.instagram import Instagram, InstagramError, Uncertain
from storyreels.pipeline import Pipeline, due_slot
from storyreels.store import Store

NOON = datetime(2026, 12, 28, 12, 10, tzinfo=timezone.utc)


class FakeWriter:
    count = 0

    def write(self, fmt, niche, avoid):
        self.count += 1
        lines = [{"speaker": s, "text": "hi"} for s in ("me", "them", "me")]
        if fmt == "narrated":
            lines = ["one", "two", "three"]
        raw = {"format": fmt, "title": f"{niche} {self.count}", "lines": lines}
        return story.parse(raw, check_length=False)


class FakeMeta:
    """Plays the part of graph.facebook.com and rupload.facebook.com."""

    def __init__(self):
        self.calls, self.live, self.fail = [], [], {}

    def __call__(self, request):
        path = request.url.path.rsplit("/", 1)[-1]
        step = "upload" if request.url.host == "rupload.facebook.com" else path
        self.calls.append((step, request))
        if step in self.fail:
            result = self.fail[step]
            if isinstance(result, Exception):
                raise result
            return result
        if step == "media":
            return httpx.Response(200, json={"id": f"box{len(self.calls)}"})
        if step == "upload":
            return httpx.Response(200, json={"success": True})
        if step == "media_publish":
            self.live.append(parse_qs(request.content.decode())["creation_id"][0])
            return httpx.Response(200, json={"id": "reel1"})
        if step.startswith("box"):
            code = "PUBLISHED" if step in self.live else "FINISHED"
            return httpx.Response(200, json={"status_code": code})
        return httpx.Response(200, json={"permalink": "https://instagram.test/reel1"})

    def client(self, user_id, token):
        return Instagram(user_id, token, httpx.Client(transport=httpx.MockTransport(self)))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    settings = tmp_path / "config.yaml"
    settings.write_text(
        """
queue_size: 2
accounts:
  one: {handle: "@one", niche: spooky, formats: [narrated, chat], approval: auto,
        post_times: ["12:00"], instagram: {user_id_env: ONE_ID, token_env: ONE_TOKEN}}
  two: {handle: "@two", niche: petty, post_times: ["12:00"],
        instagram: {user_id_env: TWO_ID, token_env: TWO_TOKEN}}
"""
    )
    monkeypatch.setenv("ONE_ID", "111")
    monkeypatch.setenv("ONE_TOKEN", "secret-one")
    meta = FakeMeta()

    def draw(_story, _account, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"video")

    pipe = Pipeline(config.load(settings), writer=FakeWriter(), render=draw, instagram=meta.client)
    return pipe, meta


def states(pipe, account):
    return [post["status"] for post in pipe.store.posts(account)]


def test_a_day_of_running(setup):
    pipe, meta = setup
    pipe.tick(NOON)  # nothing ready yet, so it fills the queues
    assert states(pipe, "one") == ["approved", "approved"]
    assert states(pipe, "two") == ["review", "review"]  # waits for a person
    assert [p["format"] for p in pipe.store.posts("one")] == ["narrated", "chat"]

    for _ in range(3):  # repeated runs in the same slot post once
        pipe.tick(NOON)
    assert states(pipe, "one") == ["published", "approved", "approved"]
    assert len(meta.live) == 1
    assert pipe.store.get(1)["link"] == "https://instagram.test/reel1"


def test_publish_request_contents(setup):
    pipe, meta = setup
    pipe.publish(pipe.make(pipe.config.account("one")))
    (_, create), (_, upload) = meta.calls[:2]
    form = parse_qs(create.content.decode())
    assert create.url.path.endswith("/111/media")
    assert form["media_type"] == ["REELS"] and form["is_ai_generated"] == ["true"]
    assert upload.headers["authorization"] == "OAuth secret-one"
    assert (upload.headers["offset"], upload.headers["file_size"]) == ("0", "5")
    assert upload.content == b"video"


def test_unapproved_video_is_never_posted(setup, monkeypatch):
    pipe, meta = setup
    monkeypatch.setenv("TWO_ID", "2")
    monkeypatch.setenv("TWO_TOKEN", "t")
    post = pipe.make(pipe.config.account("two"))
    with pytest.raises(config.ConfigError, match="not approved"):
        pipe.publish(post)
    assert not meta.calls


def test_refused_upload_frees_the_slot(setup):
    pipe, meta = setup
    post = pipe.make(pipe.config.account("one"))
    meta.fail["upload"] = httpx.Response(400, json={"debug_info": {"message": "bad file"}})
    with pytest.raises(InstagramError, match="bad file"):
        pipe.publish(post, "2026-12-28 12:00")
    assert pipe.store.get(post)["status"] == "failed"
    assert not pipe.store.slot_used("one", "2026-12-28 12:00")


@pytest.mark.parametrize("went_live", [True, False])
def test_lost_publish_answer_never_posts_twice(setup, went_live):
    pipe, meta = setup
    account = pipe.config.account("one")
    post = pipe.make(account)
    meta.fail["media_publish"] = httpx.ReadTimeout("timeout")
    with pytest.raises(Uncertain):
        pipe.publish(post)
    assert pipe.store.get(post)["status"] == "publishing"
    if went_live:
        meta.live.append(pipe.store.get(post)["container_id"])

    assert pipe.recover(account) == []  # too recent: another run may still own it
    with pipe.store.db:
        pipe.store.db.execute("UPDATE posts SET updated = 0")
    del meta.fail["media_publish"]
    pipe.recover(account)
    assert pipe.store.get(post)["status"] == "published"
    assert len(meta.live) == 1


def test_one_broken_account_does_not_stop_the_others(setup):
    pipe, _ = setup
    pipe.tick(NOON)
    pipe.store.move(3, "review", "approved")  # account two has no credentials set
    notes = pipe.tick(NOON)
    assert any(n.startswith("one: posted") for n in notes)
    assert any(n.startswith("two: problem: two: TWO_ID is not set") for n in notes)
    assert pipe.store.get(3)["status"] == "approved"


def test_only_one_run_can_claim_a_post_or_slot(tmp_path, setup):
    pipe, _ = setup
    first, second = (pipe.make(pipe.config.account("one")) for _ in range(2))
    other = Store(pipe.config.data_dir / "queue.db")
    assert pipe.store.claim(first, "slot") and not other.claim(first, None)
    assert not other.claim(second, "slot")


def test_slots_follow_the_accounts_own_clock():
    account = config.Account("a", "@a", "n", post_times=["23:30"], timezone="America/New_York")
    at = lambda hour, minute: datetime(2026, 12, 28, hour, minute, tzinfo=timezone.utc)
    assert due_slot(account, at(4, 29)) is None
    assert due_slot(account, at(5, 10)) == "2026-12-27 23:30"  # past midnight locally
    assert due_slot(account, at(7, 0)) is None  # too late


@pytest.mark.parametrize(
    "line, message",
    [
        ("post_times: [12:30]", "in quotes"),
        ("aproval: auto", "unknown setting"),
        ("timezone: Mars", "timezone"),
    ],
)
def test_config_mistakes_are_explained(tmp_path, line, message):
    path = tmp_path / "config.yaml"
    path.write_text(f'accounts:\n  a:\n    handle: "@a"\n    niche: x\n    {line}\n')
    with pytest.raises(config.ConfigError, match=message):
        config.load(path)


def test_example_config_and_stories_load(monkeypatch):
    from pathlib import Path

    root = Path(__file__).parent.parent
    assert len(config.load(root / "config.example.yaml").accounts) == 2
    for path in (root / "examples").glob("*.json"):
        assert json.loads(path.read_text())["format"] == story.load(path).format
