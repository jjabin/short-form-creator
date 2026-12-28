import json
import shutil
import subprocess
from itertools import islice, pairwise

import numpy as np
import pytest

from storyreels import background, overlay, render, story, voice
from storyreels.config import Account
from storyreels.voice import Word, align


def test_numbers_spoken_as_several_words_stay_aligned():
    groups = [(0, 1), (1, 2), (2, 3), (3, 4)]
    words = align(["call", "911"], groups, [1, 3])
    assert [(w.start, w.end) for w in words] == [(0, 1), (1, 4)]


def test_alignment_falls_back_to_word_length():
    words = align(["of", "the", "night"], [(0.0, 1.0), (1.0, 2.0)], [1, 1, 1])
    assert words[0].start == 0 and words[-1].end == 2
    assert all(a.end == b.start for a, b in pairwise(words))


def test_captions_break_after_punctuation():
    words = [Word(t, 0, 0) for t in ["He", "left.", "Then", "I", "ran", "away", "fast"]]
    groups = [[w.text for w in g] for g in overlay.group_words(words)]
    assert groups == [["He", "left."], ["Then", "I", "ran"], ["away", "fast"]]


def test_ball_never_leaves_the_innermost_ring():
    rings = background.Rings("ocean", seed=3)
    broken = rings.made
    for _ in range(60 * background.FPS * rings.SUBSTEPS):
        rings._step(1 / background.FPS / rings.SUBSTEPS)
        assert np.hypot(*rings.pos) < rings.rings[0]["radius"] + 40
        rings.sparks.clear()
    assert rings.made > broken  # and it does break some


class SilentNarrator:
    """Stands in for the voice model: every word lasts a tenth of a second."""

    def say(self, text, _voice, _speed):
        words = text.split()
        audio = np.random.default_rng(0).normal(0, 0.05, len(words) * voice.RATE // 10)
        return audio.astype(np.float32), [
            Word(w, i / 10, i / 10 + 0.1) for i, w in enumerate(words)
        ]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("fmt", ["narrated", "chat"])
def test_rendered_file_meets_the_reel_spec(fmt, tmp_path):
    speakers = ["me", "them", "me"] if fmt == "chat" else ["narrator"] * 3
    lines = [{"speaker": s, "text": "Hello over there"} for s in speakers]
    made = story.parse({"format": fmt, "title": "A title", "lines": lines}, check_length=False)
    output = tmp_path / "out.mp4"
    seconds = render.render(made, Account("a", "@a", "n"), output, SilentNarrator(), seed=1)

    probe = ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)]
    streams = json.loads(subprocess.check_output(probe))["streams"]
    video, audio = streams
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"], video["r_frame_rate"]) == (1080, 1920, "30/1")
    assert (audio["codec_name"], audio["sample_rate"]) == ("aac", "48000")
    assert abs(float(video["duration"]) - seconds) < 0.1
    data = output.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")
    assert b"elst" not in data[: data.index(b"mdat")]
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_own_footage_is_cropped_and_looped(tmp_path):
    clip = tmp_path / "clip.mp4"
    source = "testsrc=size=320x180:rate=30:duration=0.2"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, str(clip)], check=True)
    account = Account("a", "@a", "n", backgrounds=tmp_path)
    frames = background.frames(account, 1)
    assert {f.shape for f in islice(frames, 12)} == {(1920, 1080, 3)}
    frames.close()
