import subprocess
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from storyreels import animate, compose, direct, edit, listen, pipeline, story, typed
from storyreels.config import Account, Config
from storyreels.edit import EditError, Library
from storyreels.listen import Heard, Turn
from storyreels.voice import RATE, Word

ACCOUNT = Account("a", "@a", "n", approval="auto")
SHOT = {"place": "kitchen", "other": "fridge", "voice": "other", "mood": "smug", "prop": ""}


class NoModel:
    key, base_url = "", "https://api.deepseek.com"


def turn(speaker, start, text):
    words = text.split()
    return Turn(speaker, [Word(w, start + i / 4, start + i / 4 + 0.2) for i, w in enumerate(words)])


HEARD = Heard(
    [
        turn(0, 0.5, "My fridge sent me a text."),
        turn(1, 2.0, "What did it say?"),
        turn(0, 3.0, "It said, buy cheese."),
    ],
    laughs=[(4.1, 5.8, 0.9)],
    seconds=6.0,
    high_voices=[False, True],
)


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "show.wav"
    sound = "sine=frequency=300:duration=8"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", sound, str(path)], check=True)
    return path


@pytest.fixture
def library(tmp_path):
    return Library(ACCOUNT, tmp_path / "media")


@pytest.fixture
def project(recording, library, monkeypatch):
    pytest.importorskip("skia")
    monkeypatch.setattr(listen, "listen", lambda *_: HEARD)
    clip = animate.Clip(recording, 0, 6, "podcast", 2, credit="@comic")
    return animate.project(clip, ACCOUNT, library.media, 3, NoModel())


# --- Listening ------------------------------------------------------------------------------------


def test_word_pieces_become_words():
    tokens = [" fr", "id", "ge", ".", "$", "200", " at", "3"]
    words = listen.join_tokens(tokens, [i / 10 for i in range(8)], [0.1] * 8)
    assert [w.text for w in words] == ["fridge.", "$200", "at", "3"]
    assert words[0].end == pytest.approx(0.3)  # the full stop is not part of the sound


def test_a_sentence_goes_to_whoever_says_most_of_it():
    said = [*turn(0, 0, "One two three four.").words, *turn(0, 1.2, "Five six.").words]
    lines = listen.split_lines(said, [(0, 0.9, 7), (0.9, 3, 4)])
    assert [(line.speaker, line.text) for line in lines] == [
        (0, "One two three four."),
        (1, "Five six."),
    ]


def test_laughs_are_found_between_words_and_silence_is_not():
    said = [Word("One", 0.0, 1.0), Word("two", 3.0, 4.0), Word("three", 6.0, 7.0)]
    samples = np.random.default_rng(0).normal(0, 0.1, 7 * listen.RATE).astype(np.float32)
    samples[4 * listen.RATE : 6 * listen.RATE] = 0
    laughs = listen.find_laughs(said, samples, np.zeros(14))
    assert len(laughs) == 1
    assert laughs[0][:2] == pytest.approx((1.0, 3.0), abs=0.1)


def test_the_best_parts_end_in_laughter_and_do_not_overlap():
    scores = np.zeros(400)  # 200 seconds
    scores[118:120] = 1  # at one minute
    scores[300:304] = 1  # at two and a half
    first, second = listen.best_windows(scores, 2, 30)
    assert first + 30 >= 152 > first + 20
    assert second + 30 >= 60 > second + 20


def test_voices_are_told_apart_by_pitch():
    t = np.arange(listen.RATE) / listen.RATE
    said = [Word("a", 0.2, 0.4), Word("b", 0.5, 0.7)]
    assert listen.high_voice(np.sin(2 * np.pi * 210 * t), said)
    assert not listen.high_voice(np.sin(2 * np.pi * 110 * t), said)


@pytest.mark.parametrize(("text", "seconds"), [("75", 75), ("1:15", 75), ("1:02:03.5", 3723.5)])
def test_times_can_be_written_like_a_player_shows_them(text, seconds):
    assert animate.seconds_of(text) == seconds


# --- The project ----------------------------------------------------------------------------------


def test_the_whole_recording_plays_without_gaps(project, library):
    timeline = compose.Timeline(project, None, library)
    assert timeline.seconds == pytest.approx(6.0, abs=0.01)
    clips = [line["clip"] for line in project["lines"][1:]]
    assert all(a[1] == b[0] for a, b in pairwise(clips))
    assert timeline.laughs == [(4.1, 5.8, 0.9)]
    assert "@comic" in project["post"]["caption"]


def test_deleting_a_line_cuts_its_sound_and_moves_what_follows(project, library):
    before = compose.Timeline(project, None, library)
    changed = edit.apply(project, [{"op": "remove_line", "id": "l2"}], library)
    after = compose.Timeline(changed, None, library)
    assert before.seconds - after.seconds == pytest.approx(1.0, abs=0.01)
    assert after.laughs[0][0] == pytest.approx(3.1, abs=0.01)
    assert after.spoken[-1].words[0].start == pytest.approx(2.0, abs=0.01)
    assert len(after.samples) == round(after.seconds * RATE)


def test_new_words_keep_the_old_timing(project, library):
    changed = edit.apply(
        project, [{"op": "line", "id": "l1", "text": "My fridge texted."}], library
    )
    words = compose.Timeline(changed, None, library).spoken[1].words
    assert [w.text for w in words] == ["My", "fridge", "texted."]
    assert (words[0].start, words[-1].end) == pytest.approx((0.5, 1.95), abs=0.01)


@pytest.mark.parametrize(
    "change",
    [
        {"op": "add_line", "after": "l1", "text": "Something never said"},
        {"op": "line", "id": "l1", "shot": {"place": "the moon"}},
        {"op": "line", "id": "l1", "speaker": "d"},
        {"op": "set", "path": "recording.file", "value": "../../secret.mp3"},
        {"op": "set", "path": "recording.cast", "value": []},
    ],
)
def test_changes_that_cannot_be_drawn_are_refused(project, library, change):
    with pytest.raises(EditError):
        edit.apply(project, [change], library)


def test_a_recording_cannot_be_sped_up_by_typing(project, library):
    with pytest.raises(EditError, match="recording"):
        typed.quick(project, "faster", library)


def test_other_formats_do_not_gain_new_settings():
    lines = [{"speaker": "narrator", "text": "Hello there"}] * 3
    made = story.parse({"format": "narrated", "title": "T", "lines": lines}, check_length=False)
    project = edit.from_story(made, ACCOUNT, 1)
    assert "recording" not in project
    assert "shot" not in project["lines"][1]


# --- The picture ----------------------------------------------------------------------------------


def test_shots_cover_the_video_and_cut_to_the_laugh(project, library):
    from storyreels.stage import Stage

    changed = edit.apply(project, [{"op": "line", "id": "l3", "shot": SHOT}], library)
    timeline = compose.Timeline(changed, None, library)
    shots = Stage(changed, timeline).shots
    assert shots[0].start == 0
    assert shots[-1].end == timeline.seconds
    assert all(a.end == b.start for a, b in pairwise(shots))
    assert [(s.place, s.focus) for s in shots if s.line == 3] == [
        ("kitchen", "other"),
        ("podcast", "b"),
    ]
    assert shots[-1].reaction


def test_every_place_and_character_can_be_drawn(project, library):
    from storyreels import looks
    from storyreels.stage import Stage

    for i in range(max(len(looks.PLACES), len(looks.OTHERS))):
        shot = {
            "place": looks.PLACES[i % len(looks.PLACES)],
            "other": looks.OTHERS[i % len(looks.OTHERS)],
            "mood": looks.MOODS[i % len(looks.MOODS)],
            "prop": looks.PROPS[i % len(looks.PROPS)],
        }
        changed = edit.apply(project, [{"op": "line", "id": "l1", "shot": shot}], library)
        frame = Stage(changed, compose.Timeline(changed, None, library)).at(20)
        assert frame.shape == (1920, 1080, 3)
        assert frame.std() > 10


def test_a_frame_does_not_depend_on_the_ones_before(project, library):
    from storyreels.stage import Stage

    stage = Stage(project, compose.Timeline(project, None, library))
    first = stage.at(40)
    stage.at(150)
    assert np.array_equal(stage.at(40), first)


def test_lips_move_with_the_words_only(project, library):
    from storyreels.stage import loudness, mouths

    timeline = compose.Timeline(project, None, library)
    shapes = mouths(timeline.spoken, loudness(timeline.samples, 180))
    assert shapes[20:55, 0].max() > 0.3
    assert shapes[150:, 0].max() == 0  # the laugh at the end


# --- Directing and the queue ----------------------------------------------------------------------


def test_plain_words_choose_places_but_the_ends_stay_on_the_set():
    lines = ["Hello.", "She says he's carrying my stress.", "My boss said you're late to the office.",
             "Bye."]  # fmt: skip
    shots = direct.by_words([turn(0, i, text) for i, text in enumerate(lines)], "standup")
    assert shots[0] == shots[1] == shots[3] == {}  # "carrying" is not a car
    assert (shots[2]["place"], shots[2]["other"], shots[2]["voice"]) == ("office", "boss", "other")


def test_a_model_can_only_direct_with_what_exists():
    class Model:
        def ask_json(self, _system, _prompt, check):
            self.check = check
            return check({"title": "Hi", "shots": [{"line": 2, "place": "kitchen"}]})

    model = Model()
    plan = direct.by_model(HEARD.turns, "podcast", model)
    assert [bool(shot) for shot in plan["shots"]] == [False, True, False]
    for bad in ({"line": 9, "place": "kitchen"}, {"line": 1, "place": "moon"}):
        with pytest.raises(story.StoryError):
            model.check({"title": "Hi", "shots": [bad]})


def test_a_clip_always_waits_for_review(recording, tmp_path, monkeypatch, project):
    monkeypatch.setattr(compose, "export", lambda _p, _l, output, _n: Path(output))
    pipe = pipeline.Pipeline(Config(tmp_path / "data", {"a": ACCOUNT}), writer=NoModel())
    post = pipe.store.get(pipe.animate(ACCOUNT, animate.Clip(recording, 0, 6, "podcast", 2)))
    assert (post["status"], post["format"]) == ("review", "animated")
    saved, _ = edit.load(tmp_path / "data", post["id"])
    # Publishing reads the story back, so it has to survive that.
    assert story.parse(edit.to_story(saved).__dict__ | {"lines": [
        {"speaker": x["speaker"], "text": x["text"]} for x in saved["lines"][1:]]},
        check_length=False).format == "animated"  # fmt: skip
