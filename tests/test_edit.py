import json
import shutil
import subprocess
import threading
import time

import httpx
import numpy as np
import pytest
from PIL import Image

from storyreels import background, compose, edit, story, studio, typed, voice
from storyreels.config import Account, Config
from storyreels.edit import EditError, Library
from storyreels.store import Store
from storyreels.voice import Word

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
ACCOUNT = Account("one", "@one", "spooky")


class Narrator:
    """Every word lasts a tenth of a second."""

    def __init__(self):
        self.said = []

    def say(self, text, _voice, _speed):
        self.said.append(text)
        words = text.split()
        sound = np.sin(np.arange(len(words) * voice.RATE // 10) / 8) * 0.3
        return sound.astype(np.float32), [
            Word(w, i / 10, i / 10 + 0.1) for i, w in enumerate(words)
        ]


def make(fmt="narrated", lines=5):
    speakers = ["narrator"] if fmt == "narrated" else ["me", "them"]
    rows = [
        {"speaker": speakers[i % len(speakers)], "text": f"This is line {i}"}
        for i in range(1, lines + 1)
    ]
    raw = {"format": fmt, "title": "A title", "lines": rows, "style": "slowburn"}
    return story.parse(raw, check_length=False)


@pytest.fixture
def library(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    return Library(ACCOUNT, media)


@pytest.fixture
def project():
    return edit.from_story(make(), ACCOUNT, seed=1)


def test_a_story_survives_the_trip_through_a_project():
    made = make("chat")
    made.area, made.blend = "horror", ["a lost dog", "a haunted lift"]
    made.hashtags, made.character = ["storytime"], "Dana"
    # A new Story field must be added to edit.py, or saving in the editor would lose it.
    assert all(vars(made).values()), "give every field a value here"
    assert edit.to_story(edit.from_story(made, ACCOUNT, 1)) == made


def test_a_style_sets_the_look_the_editor_opens_with(project):
    dressed = ACCOUNT.dressed("slowburn")
    assert project["look"]["palette"] == dressed.palette
    assert project["look"]["background"] == dressed.scene
    assert project["captions"]["words"] == dressed.caption_words


@pytest.mark.parametrize(
    "change",
    [
        {"op": "set", "path": "look.palette", "value": "beige"},
        {"op": "set", "path": "look.background", "value": "../../secret.mp4"},
        {"op": "set", "path": "captions.size", "value": "huge"},
        {"op": "set", "path": "captions.size", "value": float("nan")},
        {"op": "set", "path": "lines", "value": []},
        {"op": "remove_line", "id": "title"},
        {"op": "remove_line", "id": "nope"},
        {"op": "line", "id": "l1", "start": 4},
        {"op": "add_item", "kind": "sound", "line": "l1", "sound": "nope"},
        {"op": "add_item", "kind": "media", "line": "l1", "file": "/etc/passwd"},
        {"op": "explode"},
    ],
)
def test_bad_changes_are_refused_and_change_nothing(project, library, change):
    before = json.dumps(project)
    good = {"op": "set", "path": "speed", "value": 1.5}
    with pytest.raises(EditError):
        edit.apply(project, [good, change], library)
    assert json.dumps(project) == before


def test_an_item_stays_when_its_line_is_removed(project, library):
    item = {"op": "add_item", "kind": "text", "line": "l3", "offset": 0.1, "text": "Wait"}
    changed = edit.apply(project, [item, {"op": "remove_line", "id": "l3"}], library)
    assert [i["line"] for i in changed["items"]] == ["l2"]


def test_items_move_with_their_line(project, library):
    item = {"op": "add_item", "kind": "text", "line": "l3", "text": "Wait"}
    changed = edit.apply(project, [item], library)
    before = compose.Timeline(changed, Narrator(), library).span(changed["items"][0])[0]
    later = edit.apply(changed, [{"op": "line", "id": "l1", "pause": 1.2}], library)
    after = compose.Timeline(later, Narrator(), library).span(later["items"][0])[0]
    assert after - before == pytest.approx(1.0, abs=0.04)


def test_polish_twice_is_the_same_as_once(project, library):
    once = edit.apply(project, [{"op": "polish"}], library)
    assert edit.apply(once, [{"op": "polish"}], library) == once
    assert len(once["items"]) == 3


def test_words_can_be_said_differently_from_how_they_are_shown(project, library):
    change = {"op": "line", "id": "l1", "text": "At 3:14 AM", "say": "at three fourteen A M"}
    changed = edit.apply(project, [change], library)
    narrator = Narrator()
    spoken = compose.Timeline(changed, narrator, library).spoken[1]
    assert "at three fourteen A M" in narrator.said
    assert [w.text for w in spoken.words] == ["At", "3:14", "AM"]
    assert spoken.words[-1].end == pytest.approx(spoken.end)


# --- Typed changes ---


@pytest.mark.parametrize(
    ("text", "path", "expected"),
    [
        ("Make the captions bigger!", "captions.size", lambda old, new: new > old),
        ("captions down please", "captions.y", lambda old, new: new > old),
        ("make the captions yellow", "captions.color", lambda _, new: new == "#ffd60a"),
        ("turn off the captions", "captions.show", lambda _, new: new is False),
        ("progress bar on", "look.progress", lambda _, new: new is True),
        ("slow it down", "speed", lambda old, new: new < old),
        ("make it faster", "speed", lambda old, new: new > old),
        ("background darker", "look.dim", lambda old, new: new > old),
        ("use the ocean colors", "look.palette", lambda _, new: new == "ocean"),
        ("rain background", "look.background", lambda _, new: new == "rain"),
        ("give me a new background", "look.background", lambda old, new: new != old),
    ],
)
def test_common_requests_need_no_model(project, library, text, path, expected):
    changed, note = typed.quick(project, text, library)

    def read(source):
        for key in path.split("."):
            source = source[key]
        return source

    assert expected(read(project), read(changed))
    assert note


def test_line_numbers_mean_what_was_on_screen(project, library):
    changed, _ = typed.quick(project, "delete line 1 and delete line 2", library)
    assert [line["id"] for line in changed["lines"]] == ["title", "l3", "l4", "l5"]


def test_rewriting_a_line_keeps_every_word(project, library):
    text = 'change line 2 to "He ran, and make it faster was all he said"'
    changed, _ = typed.quick(project, text, library)
    assert changed["lines"][2]["text"] == "He ran, and make it faster was all he said"
    assert changed["speed"] == project["speed"]


def test_a_chat_has_no_captions_to_change(library):
    chat = edit.from_story(make("chat"), ACCOUNT, 1)
    with pytest.raises(EditError, match="chat video"):
        typed.quick(chat, "captions bigger", library)


def test_half_understood_requests_go_to_the_model(project, library):
    assert typed.quick(project, "captions bigger and make the ending sadder", library) is None


def test_the_model_gets_a_chance_to_fix_a_bad_change(project, library, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    replies = [
        {"changes": [{"op": "line", "id": "l99", "text": "Boo"}], "note": "x"},
        {"changes": [{"op": "line", "id": "l5", "text": "Boo"}], "note": "Scarier ending."},
    ]
    seen = []

    def answer(request):
        seen.append(json.loads(request.content))
        content = json.dumps(replies[len(seen) - 1])
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    editor = typed.Editor(httpx.Client(transport=httpx.MockTransport(answer)))
    changed, note = editor.change(project, "make the ending scarier", {}, library, [])
    assert (changed["lines"][-1]["text"], note) == ("Boo", "Scarier ending.")
    assert "l99" in seen[1]["messages"][-1]["content"]
    assert seen[0]["thinking"] == {"type": "disabled"}


# --- Voice cache ---


def test_a_line_is_only_spoken_once(tmp_path):
    inner = Narrator()
    first, words = voice.CachedNarrator(tmp_path, inner).say("Hello over there", "am_x", 1.1)
    again, same = voice.CachedNarrator(tmp_path, inner).say("Hello over there", "am_x", 1.1)
    assert inner.said == ["Hello over there"]
    assert np.allclose(first, again) and words == same


# --- Picture and sound ---


@needs_ffmpeg
def test_every_kind_of_item_is_drawn(project, library):
    Image.new("RGB", (40, 30), (255, 0, 0)).save(library.media / "red.png")
    source = "color=c=lime:size=320x180:rate=30:duration=0.5"
    clip = library.media / "green.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, str(clip)], check=True)
    ops = [
        {"op": "set", "path": "card.show", "value": False},
        {"op": "set", "path": "captions.show", "value": False},
        {"op": "add_item", "kind": "media", "line": "title", "file": "green.mp4", "full": True},
        {"op": "add_item", "kind": "media", "line": "title", "file": "red.png", "y": 600},
        {"op": "add_item", "kind": "text", "line": "title", "text": "Hi", "color": "#0000ff"}
        | {"y": 1500, "size": 200},
    ]
    changed = edit.apply(project, ops, library)
    timeline = compose.Timeline(changed, Narrator(), library)
    picture = compose.Picture(changed, timeline, library)
    frame = picture.at(35)  # after the clip has run out, so its last frame is held
    picture.close()
    assert frame[100, 100].argmax() == 1
    assert frame[600, 540].argmax() == 0
    assert frame[1500, 415].argmax() == 2


@needs_ffmpeg
def test_sound_effects_are_heard_where_they_are_placed(project, library, tmp_path):
    ops = [
        {"op": "set", "path": "sound.voice_volume", "value": 0},
        {"op": "add_item", "kind": "sound", "line": "l4", "sound": "hit", "length": 0.3},
    ]
    changed = edit.apply(project, ops, library)
    timeline = compose.Timeline(changed, Narrator(), library)
    compose.mix(changed, timeline, library, tmp_path / "out.wav")
    import soundfile

    samples, rate = soundfile.read(tmp_path / "out.wav")
    start = timeline.span(changed["items"][0])[0]
    assert np.abs(samples[: int((start - 0.05) * rate)]).max() < 0.001
    assert np.abs(samples[int(start * rate) : int((start + 0.3) * rate)]).max() > 0.05


# --- The server ---


@pytest.fixture
def server(tmp_path):
    config = Config(tmp_path, {"one": ACCOUNT})
    store = Store(tmp_path / "queue.db")
    video = tmp_path / "videos" / "1.mp4"
    video.parent.mkdir()
    video.write_bytes(b"old")
    post = store.add("one", make(lines=3), video, "approved")
    project = edit.from_story(make(lines=3), ACCOUNT, 1)
    edit.save(tmp_path, post, project, project)
    running = studio.server(config, 0, Narrator())
    threading.Thread(target=running.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{running.server_address[1]}"
    with httpx.Client(base_url=address, headers={"X-Studio": "1"}, timeout=60) as client:
        yield client, store, post, video
    running.shutdown()
    running.server_close()


def wait_for_export(client, post):
    for _ in range(600):
        job = client.get(f"/api/edit/{post}/export").json()
        if job["state"] != "working":
            return job
        time.sleep(0.1)
    raise AssertionError("the export never finished")


def test_other_websites_cannot_use_the_editor(server):
    client, _, post, _ = server
    url = f"/api/posts/{post}/decide"
    body = {"verdict": "reject"}
    assert client.post(url, json=body, headers={"Origin": "https://evil.test"}).status_code == 403
    assert client.post(url, json=body, headers={"X-Studio": ""}).status_code == 403
    assert client.get("/api/posts", headers={"Host": "evil.test"}).status_code == 403
    assert client.get("/api/posts", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/posts").json()[0]["status"] == "approved"


def test_only_known_file_types_can_be_added(server):
    client, *_ = server
    assert client.post("/api/media?name=run.sh", content=b"x").status_code == 400
    assert client.post("/api/media?name=not-a-picture.mp4", content=b"x").status_code == 500


@needs_ffmpeg
def test_editing_and_saving_a_video(server):
    client, store, post, video = server
    url = f"/api/edit/{post}"
    state = client.get(url).json()
    assert not state["unsaved"]
    frame = client.get(f"{url}/frame?t=0.5")
    assert frame.headers["content-type"] == "image/jpeg" and frame.content[:2] == b"\xff\xd8"

    state = client.post(f"{url}/typed", json={"text": "change line 1 to Brand new words"}).json()
    assert state["unsaved"]
    # An edited video must be approved again before the scheduler may post it.
    assert store.get(post)["status"] == "review"
    assert client.post(f"/api/posts/{post}/decide", json={"verdict": "approve"}).status_code == 400

    client.post(f"{url}/export", json={"approve": True})
    assert wait_for_export(client, post)["state"] == "done"
    row = store.get(post)
    assert row["status"] == "approved" and "Brand new words" in row["story"]
    assert row["video"] != str(video) and video.read_bytes() == b"old"
    seconds = client.get(url).json()["seconds"]
    assert background.duration(edit.Path(row["video"])) == pytest.approx(seconds, abs=0.1)


def test_changing_only_the_caption_does_not_make_a_new_video(server):
    client, store, post, video = server
    url = f"/api/edit/{post}"
    project = client.get(url).json()["project"]
    project["post"]["caption"] = "New caption"
    assert client.put(url, json=project).json()["unsaved"]
    client.post(f"{url}/export", json={})
    assert wait_for_export(client, post)["state"] == "done"
    row = store.get(post)
    assert (row["video"], row["status"]) == (str(video), "review")
    assert json.loads(row["story"])["caption"] == "New caption"


def test_a_posted_video_cannot_be_changed(server):
    client, store, post, _ = server
    url = f"/api/edit/{post}"
    project = client.get(url).json()["project"]
    project["post"]["caption"] = "Too late"
    client.put(url, json=project)
    store.update(post, status="published")
    assert client.get(url).status_code == 400
    assert not store.revise(post, make(), edit.Path("other.mp4"))
