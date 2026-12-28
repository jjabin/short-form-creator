"""Turns part of a comedy recording into an animated video project."""

import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import direct, edit, listen
from .config import Account
from .edit import Library
from .story import SPEAKERS, Writer

CAPTION_HEIGHT = 1130  # over the chest, clear of the face
TITLE_HEIGHT = 370


@dataclass
class Clip:
    """What the person asked for."""

    source: Path
    start: float = 0.0
    seconds: float | None = None
    stage: str = "standup"
    speakers: int = 1
    title: str = ""
    credit: str = ""


def seconds_of(text: str) -> float:
    """75, 1:15 or 1:02:03, in seconds."""
    if not re.fullmatch(r"\d+(:[0-5]?\d){0,2}(\.\d+)?", text):
        raise ValueError(f"{text!r} is not a time like 1:15")
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def _cut(clip: Clip, folder: Path) -> str:
    """Keep the chosen part in the media folder, where the editor finds it."""
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{edit.RECORDING}{secrets.token_hex(4)}.flac"
    command = ["ffmpeg", "-v", "error", "-ss", f"{clip.start:.3f}", "-i", str(clip.source), "-vn"]
    command += ["-t", f"{min(clip.seconds or listen.MAX_CLIP, listen.MAX_CLIP):.3f}"]
    command += ["-ac", "1", "-ar", "48000", str(folder / name)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise listen.ListenError(f"Could not cut {clip.source.name}: {result.stderr.strip()[:200]}")
    return name


def _wanted(clip: Clip, turns: list[listen.Turn], writer: Writer) -> dict:
    """Title, caption and shots, from the model if there is one."""
    if writer.key or "api.deepseek.com" not in writer.base_url:
        plan = direct.by_model(turns, clip.stage, writer)
    else:
        # The first sentence is the best title that can be had without understanding the joke.
        words, title = turns[0].text.split(), ""
        while words and len(f"{title} {words[0]}") <= 60:
            title = f"{title} {words.pop(0)}".strip()
        title = f"{title.rstrip('.,;: ')}{'...' if words else ''}"
        plan = {"title": title, "caption": title, "hashtags": ["standup", "comedy", "animation"],
                "shots": direct.by_words(turns, clip.stage)}  # fmt: skip
        if clip.stage == "podcast":
            plan["hashtags"][0] = "podcast"
    if clip.title:
        plan["title"] = clip.title
    if clip.credit:
        plan["caption"] += f"\n\nOriginal audio: {clip.credit}"
    return plan


def project(clip: Clip, account: Account, media: Path, seed: int, writer: Writer) -> dict:
    """Listen to the clip and lay out the whole video, ready to render or edit."""
    from . import toon  # needs a package that the other formats do not

    if not clip.source.is_file():
        raise FileNotFoundError(f"There is no file {clip.source}")
    if not 1 <= clip.speakers <= len(SPEAKERS["animated"]):
        raise ValueError("a clip can have 1 to 4 speakers")
    heard = listen.listen(clip.source, clip.start, clip.seconds, clip.speakers)
    plan = _wanted(clip, heard.turns, writer)
    ids = SPEAKERS["animated"]
    lines = [{"id": edit.TITLE, "speaker": edit.TITLE, "text": plan["title"]}]
    for i, (turn, shot) in enumerate(zip(heard.turns, plan["shots"])):
        begins = 0.0 if i == 0 else turn.words[0].start
        last = i + 1 == len(heard.turns)
        lines.append(
            {
                "id": f"l{i + 1}",
                "speaker": ids[turn.speaker],
                "text": turn.text,
                "pause": 0,
                # Each part runs until the next one starts, so the laughs in between stay.
                "clip": [begins, heard.seconds if last else heard.turns[i + 1].words[0].start],
                "words": [[word.text, word.start, word.end] for word in turn.words],
                "shot": shot,
            }
        )
    cast = toon.new_cast(seed, heard.high_voices)
    raw = {
        "format": "animated",
        "recording": {
            "file": _cut(clip, media),
            "set": clip.stage,
            "credit": clip.credit,
            "cast": [{"id": who, **look} for who, look in zip(ids, cast)],
            "laughs": [list(laugh) for laugh in heard.laughs],
        },
        "lines": lines,
        "captions": {"y": CAPTION_HEIGHT, "size": 92, "words": 4},
        "card": {"y": TITLE_HEIGHT},
        "look": {"palette": account.palette, "seed": seed},
        "post": {"caption": plan["caption"], "hashtags": plan["hashtags"]},
    }
    return edit.clean(raw, Library(account, media))
