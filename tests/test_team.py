import json
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from storyreels import config, scenes, story, team
from storyreels.instagram import Instagram
from storyreels.pipeline import Pipeline

NOW = datetime(2026, 12, 28, 17, 10, tzinfo=timezone.utc)
LINES = ["The lights went out and somebody in the kitchen said my name twice."] * 10
SETTINGS = """
queue_size: 2
team: {direction: "more twists", trends: [US]}
areas: {pets: "animals who know too much"}
accounts:
  one: {handle: "@one", niche: spooky, areas: [horror, pets], styles: [slowburn, texts],
        approval: auto, schedule: team, post_times: ["12:00"],
        instagram: {user_id_env: ONE_ID, token_env: ONE_TOKEN}}
  two: {handle: "@two", niche: petty, post_times: ["18:00"]}
"""
FEED = b"""<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item>
<title>snow day</title><ht:news_item><ht:news_item_title>Schools close</ht:news_item_title>
</ht:news_item></item></channel></rss>"""


def video(n, area="", style="classic"):
    return {"area": area, "style": style, "premise": f"p{n}", "hook": f"hook {n}", "why": "w"}


def good_plan():
    return {
        "summary": "Two accounts, one voice each.",
        "settled": [],
        "lessons": ["too early to say"],
        "accounts": {
            "one": {
                "stands_for": "dread",
                "post_times": ["17:00"],
                "videos": [video(1, "pets", "texts"), video(2, "horror", "slowburn")],
            },
            "two": {"stands_for": "petty", "post_times": [], "videos": [video(3), video(4)]},
        },
    }


class FakeModel:
    """Answers each kind of request the way a well-behaved model would, and keeps the prompts."""

    def __init__(self):
        self.prompts, self.plan, self.fixes, self.breaks = [], good_plan(), [], ""
        self.resembles, self.words = [], 0

    def __call__(self, request):
        system, prompt = (m["content"] for m in json.loads(request.content)["messages"][:2])
        self.prompts.append((system, prompt))
        if "You are the LEAD" in prompt:
            reply = self.plan
        elif "Now answer the others" in prompt:
            reply = {"say": f"answer {len(self.prompts)}", "agree": "SCHEDULER" not in system}
        elif "Give the team your view" in prompt:
            reply = {"say": f"view {len(self.prompts)}"}
        elif '"pull"' in prompt:
            fix = [self.fixes.pop(0)] if self.fixes else []
            reply = {"hook": 7, "pull": 7, "ending": 7, "share": 7, "must_fix": fix}
            reply["breaks_rules"] = self.breaks
            reply["resembles"] = self.resembles.pop(0) if self.resembles else ""
        elif '"caption"' in prompt and "Check this draft" in prompt:
            reply = {"caption": "Would you go in?", "hashtags": ["#a b", "c"], "must_fix": []}
        else:
            reply = {"title": f"Title {len(self.prompts)}", "lines": LINES}
            if self.words:
                reply["lines"] = ["word"] * self.words
            if "text message conversation" in prompt:
                speakers = ("me", "them") * 5
                reply["lines"] = [{"speaker": s, "text": t} for s, t in zip(speakers, LINES)]
        content = {"choices": [{"message": {"content": json.dumps(reply)}}]}
        return httpx.Response(200, json=content)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(SETTINGS)
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("ONE_ID", "1")
    monkeypatch.setenv("ONE_TOKEN", "t")
    monkeypatch.setattr(team, "trending", lambda *_: ["snow day (Schools close)"])
    model = FakeModel()

    def meta(request):
        if request.url.path.endswith("/insights"):
            data = [("reach", 2000), ("shares", 50), ("ig_reels_avg_watch_time", 20000)]
            data = [{"name": n, "values": [{"value": v}]} for n, v in data]
            return httpx.Response(200, json={"data": data})
        return httpx.Response(200, json={"id": "9", "status_code": "FINISHED", "permalink": "l"})

    def draw(_story, _account, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"video")

    pipe = Pipeline(
        config.load(path),
        writer=story.Writer(httpx.Client(transport=httpx.MockTransport(model))),
        render=draw,
        instagram=lambda u, t: Instagram(u, t, httpx.Client(transport=httpx.MockTransport(meta))),
    )
    return pipe, model


def test_everyone_hears_everyone_and_the_plan_is_followed(setup):
    pipe, model = setup
    notes = pipe.tick(NOW)
    assert notes[0].startswith("team: new plan")
    meeting = [p for _, p in model.prompts[:9]]
    assert "view 1" in meeting[1] and "view 4" in meeting[4]  # each hears those before
    assert "Scheduler: I disagree. answer 8" in meeting[8]  # and the lead hears it all
    assert all("more twists" in p and "snow day" in p for p in meeting)

    made = [json.loads(p["story"]) for p in pipe.store.posts("one")]
    assert [(m["area"], m["style"], m["format"]) for m in made] == [
        ("pets", "texts", "chat"),
        ("horror", "slowburn", "narrated"),
    ]
    assert made[0]["caption"] == "Would you go in?" and made[0]["hashtags"] == ["ab", "c"]
    assert any("Premise: p1" in p and "animals who know" in p for _, p in model.prompts)

    pipe.tick(NOW)  # posts one and refills
    count = len(model.prompts)
    pipe.tick(NOW)  # one meeting a day, and the queues are full
    assert len(model.prompts) == count


def test_the_scheduler_moves_the_time_without_adding_posts(setup):
    pipe, _ = setup
    pipe.tick(NOW)
    account = pipe.config.account("one")
    assert pipe.post_times(account) == ["17:00"]
    pipe.tick(NOW)
    assert [p["slot"] for p in pipe.store.posts("one", "published")] == ["2026-12-28 17:00"]
    plan = good_plan()
    plan["accounts"]["one"]["post_times"] = ["18:00"]
    pipe.board.agree(pipe.board.open_meeting(), plan)
    pipe.tick(NOW + timedelta(hours=1))
    assert len(pipe.store.posts("one", "published")) == 1


def test_results_reach_the_next_meeting(setup, monkeypatch):
    pipe, _ = setup
    monkeypatch.setattr("storyreels.pipeline.video_seconds", lambda _: 40.0)
    for _ in range(3):
        pipe.tick(NOW)
    facts = json.loads(pipe.team.facts(NOW))["results_so_far"]
    expected = {"posts": 1, "reach": 2000, "sends_per_1000_reached": 25, "percent_watched": 50}
    assert facts["one / area pets"] == facts["one / posted at 17:00"] == expected


def test_a_draft_is_sent_back_with_the_notes(setup):
    pipe, model = setup
    pipe.team.meet(NOW)
    model.fixes = ["Start with the phone ringing."]
    post = pipe.make(pipe.config.account("one"))
    assert any("- Start with the phone ringing." in p for _, p in model.prompts)
    talk = [line["text"] for line in pipe.board.talk(post=post)]
    assert "phone ringing" in talk[0] and talk[2].endswith("ready")


def test_a_story_that_breaks_the_rules_is_never_filmed(setup):
    pipe, model = setup
    pipe.team.meet(NOW)
    model.breaks = "names a real person"
    with pytest.raises(team.TurnedDown, match="real person"):
        pipe.make(pipe.config.account("one"))
    assert not pipe.store.posts()
    assert pipe.board.next_idea("one")[1]["premise"] == "p2"


def test_a_failed_meeting_keeps_the_last_plan_and_waits(setup):
    pipe, model = setup
    pipe.team.meet(NOW)
    with pipe.store.db:
        pipe.store.db.execute("UPDATE meetings SET started = 0")
    model.plan = {"summary": "?"}
    assert "the meeting failed" in pipe._meet(NOW)[0]
    assert pipe.board.plan()["summary"] == good_plan()["summary"]
    assert pipe._meet(NOW) == []


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda a: a.pop("two"), "two is missing"),
        (lambda a: a["one"].update(post_times=["03:00"]), "dead hours"),
        (lambda a: a["one"].update(post_times=["09:00", "18:00"]), "exactly 1"),
        (lambda a: a["one"]["videos"][0].update(area="work"), "area must be"),
        (lambda a: a["one"]["videos"][0].update(style="rapidfire"), "style must be"),
        (lambda a: a["one"]["videos"][0].update(area="horror"), "more than one area"),
        (lambda a: a["two"]["videos"][0].update(premise="P4"), "share a premise"),
    ],
)
def test_plans_that_cannot_be_carried_out_are_sent_back(setup, change, message):
    pipe, _ = setup
    plan = good_plan()
    change(plan["accounts"])
    with pytest.raises(story.StoryError, match=message):
        team.check_plan(plan, pipe.config, {"one": 2, "two": 2})


def test_two_ideas_are_blended_into_one_story(setup):
    pipe, model = setup
    pipe.config.account("one").blend = 0.5
    with pytest.raises(story.StoryError, match="at least 1 must blend"):
        team.check_plan(good_plan(), pipe.config, {"one": 2, "two": 2})
    model.plan["accounts"]["one"]["videos"][0]["blend"] = ["a lost dog", "a haunted lift"]
    pipe.team.meet(NOW)
    post = pipe.store.get(pipe.make(pipe.config.account("one")))
    assert json.loads(post["story"])["blend"] == ["a lost dog", "a haunted lift"]
    assert any("1. a lost dog\n2. a haunted lift" in p for _, p in model.prompts)


def test_a_draft_too_close_to_a_known_story_is_sent_back(setup):
    pipe, model = setup
    pipe.team.meet(NOW)
    model.resembles = ["The Vanishing Hitchhiker"]
    post = pipe.make(pipe.config.account("one"))
    assert any("- Too close to The Vanishing Hitchhiker" in p for _, p in model.prompts)
    assert len(pipe.board.talk(post=post)) == 4


@pytest.mark.parametrize("share, count", [(0, 0), (0.5, 4), (1, 8)])
def test_without_a_team_the_share_of_blends_is_kept(setup, share, count):
    pipe, _ = setup
    pipe.config.team = None
    account = pipe.config.account("one")
    account.blend = share
    for _ in range(8):
        pipe.make(account)
    made = [json.loads(p["story"]) for p in pipe.store.posts("one")]
    assert sum(bool(m["blend"]) for m in made) == count
    assert all(m["blend"][0] != m["blend"][1] for m in made if m["blend"])
    assert min(Counter((m["area"], m["style"]) for m in made).values()) == 2


CAST = {"Marlow": "a tired night clerk", "Ines": "a bus driver"}


def test_characters_come_back_and_remember(setup):
    pipe, model = setup
    account = pipe.config.account("one")
    account.characters = dict(CAST)
    with pytest.raises(story.StoryError, match="character must be Marlow or Ines"):
        team.check_plan(good_plan(), pipe.config, {"one": 2, "two": 2})
    for planned in model.plan["accounts"]["one"]["videos"]:
        planned["character"] = "Marlow"
    pipe.team.meet(NOW)
    first = pipe.store.get(pipe.make(account))
    model.prompts.clear()
    second = pipe.store.get(pipe.make(account))
    assert json.loads(second["story"])["character"] == "Marlow"
    prompt = model.prompts[0][1]
    assert "a tired night clerk" in prompt and f"- {first['title']} It ended with" in prompt


def test_length_is_learned_from_the_accounts_own_videos(setup, monkeypatch):
    pipe, model = setup
    pipe.config.team = None
    account = pipe.config.account("one")
    account.seconds, account.styles = [61, 90], {"slowburn": account.styles["slowburn"]}
    low, high = pipe.words(account, "slowburn")
    assert 61 < low * 0.42 / 1.02 and high * 0.42 / 1.02 < 90  # a slow voice still fits
    monkeypatch.setattr(model, "words", (low + high) // 2)
    post = pipe.store.get(pipe.make(account))
    assert f"{low} to {high} words" in model.prompts[-1][1]
    monkeypatch.setattr("storyreels.pipeline.video_seconds", lambda _: 45.0)
    assert pipe.words(account, "slowburn")[0] > high  # it ran short, so ask for more
    assert "45 seconds long instead of 61 to 90" in pipe._off_length(account, post)


def test_trend_feed_is_read():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=FEED))
    )
    assert team.trending("US", client) == ["snow day (Schools close)"]


def test_without_a_team_areas_and_styles_take_turns(setup):
    pipe, model = setup
    pipe.config.team = None
    for _ in range(4):
        pipe.make(pipe.config.account("one"))
    made = [json.loads(p["story"]) for p in pipe.store.posts("one")]
    assert len({(m["area"], m["style"]) for m in made}) == 4
    assert len(model.prompts) == 4  # no reviews


def test_styles_dress_the_account(setup):
    pipe, _ = setup
    account = pipe.config.account("one")
    look = account.dressed("slowburn")
    assert (look.scene, look.speed, look.palette) == ("rain", 1.02, account.palette)
    assert account.dressed("") is account
    assert set(scenes.SCENES) | {"rings"} == set(config.SCENES)


@pytest.mark.parametrize("name", scenes.SCENES)
def test_scenes_can_jump_to_any_frame(name):
    first, second = (scenes.SCENES[name]("ember", 5) for _ in range(2))
    first.at(0)
    frame = first.at(90)
    assert frame.shape == (1920, 1080, 3) and (frame == second.at(90)).all()
    assert (frame != first.at(91)).any()


@pytest.mark.parametrize(
    "line, message",
    [
        ("styles: [slowburn], formats: [chat]", "not both"),
        ("areas: [cooking]", "unknown areas cooking"),
        ("schedule: whenever", "schedule must be"),
        ("blend: 50", "from 0 to 1"),
        ("seconds: 61", "look like"),
        ("seconds: [61, 62]", "at least 25%"),
        ("characters: [Bob]", "name: description"),
    ],
)
def test_setting_mistakes_are_explained(tmp_path, line, message):
    path = tmp_path / "config.yaml"
    path.write_text(f'accounts:\n  a: {{handle: "@a", niche: x, {line}}}\n')
    with pytest.raises(config.ConfigError, match=message):
        config.load(path)
