"""An editable video: everything that decides how one video looks and sounds, as plain JSON.

The pipeline makes one of these for each video, the editor changes it, and compose.py turns it into
frames and sound. Whatever comes in, from the page or from a model, goes through `clean`, so the
renderer only ever sees values it can draw.
"""

import copy
import json
import os
import re
import uuid
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from . import background, looks
from .config import PALETTES, SCENES, Account
from .overlay import CAPTION_Y
from .sounds import SOUNDS
from .story import HASHTAG_LIMIT, SPEAKERS, Line, Story, _clean

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MUSIC_SUFFIXES = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
MAX_LINES, MAX_ITEMS = 500, 60  # only to stop runaway input; far above any three-minute story
TITLE = "title"
RECORDING = "animated-clip-"  # how the sound of an animated clip is named in the media folder


class EditError(ValueError):
    pass


@dataclass
class Library:
    """The files a video may use: the account's own folders plus what was added in the editor."""

    account: Account
    media: Path | None = None

    def _folders(self) -> list[Path]:
        return [f for f in (self.media, self.account.backgrounds, self.account.music) if f]

    def names(self, suffixes: set[str]) -> list[str]:
        found = set()
        for folder in self._folders():
            if folder.is_dir():
                found |= {p.name for p in folder.iterdir() if p.suffix.lower() in suffixes}
        return sorted(found)

    def path(self, name: str) -> Path:
        # Only a bare file name is accepted, so a video can never point outside these folders.
        if name and Path(name).name == name:
            for folder in self._folders():
                if (folder / name).is_file():
                    return folder / name
        raise EditError(f"There is no file called {name!r}")

    def has(self, name: str, suffixes: set[str]) -> bool:
        try:
            return self.path(name).suffix.lower() in suffixes
        except EditError:
            return False


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:6]}"


def to_hex(color: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*color)


def to_rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def highlight(palette: str) -> str:
    return to_hex(background.PALETTES[palette][2][2])


def from_story(story: Story, account: Account, seed: int) -> dict:
    """The video exactly as the pipeline makes it."""
    account = account.dressed(story.style)
    lines = [{"id": TITLE, "speaker": TITLE, "text": story.title, "pause": 0.4}]
    for number, line in enumerate(story.lines, 1):
        lines.append({"id": f"l{number}", "speaker": line.speaker, "text": line.text, "pause": 0.2})
    clip = background.pick(account.backgrounds, background.VIDEO_SUFFIXES, seed)
    if account.backgrounds and not clip:
        raise FileNotFoundError(f"No video files in {account.backgrounds}")
    music = background.pick(account.music, MUSIC_SUFFIXES, seed)
    return clean(
        {
            "format": story.format,
            "area": story.area,
            "style": story.style,
            "character": story.character,
            "blend": story.blend,
            "handle": account.handle,
            "contact": story.contact,
            "voices": {"narrator": account.voice, "them": account.second_voice},
            "speed": account.speed,
            "lines": lines,
            "look": {
                "palette": account.palette,
                "background": clip.name if clip else account.scene,
                "seed": seed,
            },
            "captions": {"words": account.caption_words},
            "sound": {"music": music.name if music else ""},
            "post": {"caption": story.caption, "hashtags": story.hashtags},
        },
        Library(account),
    )


def to_story(project: dict) -> Story:
    title, *lines = project["lines"]
    return Story(
        format=project["format"],
        title=title["text"],
        lines=[Line(line["speaker"], line["text"]) for line in lines],
        caption=project["post"]["caption"],
        contact=project["contact"],
        hashtags=project["post"]["hashtags"],
        area=project["area"],
        style=project["style"],
        character=project["character"],
        blend=project["blend"],
    )


# --- Cleaning -----------------------------------------------------------------------------------


def _number(value: object, default: float, low: float, high: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise EditError(f"{value!r} is not a number")
    return round(min(max(float(value), low), high), 3)


def _flag(value: object, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise EditError(f"{value!r} must be true or false")
    return value


def _color(value: object, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise EditError(f"{value!r} is not a color like #ffcc00")
    return value.lower()


def _voice(value: object, default: str) -> str:
    if not value:
        return default
    if not isinstance(value, str) or not re.fullmatch(r"[a-z]{2}_[a-z0-9]+", value):
        raise EditError(f"{value!r} is not a voice name")
    return value


def _part(raw: dict, name: str) -> dict:
    part = raw.get(name)
    if part is None:
        return {}
    if not isinstance(part, dict):
        raise EditError(f"{name} must be an object")
    return part


def _clean_lines(raw: object, fmt: str) -> list[dict]:
    speakers = SPEAKERS[fmt]
    lines, seen = [], set()
    if not isinstance(raw, list) or not all(isinstance(line, dict) for line in raw):
        raise EditError("lines must be a list of objects")
    if len(raw) > MAX_LINES:
        raise EditError(f"a video can have at most {MAX_LINES} lines")
    for index, line in enumerate(raw):
        first = index == 0
        text = _clean(line.get("text"))
        if not re.search(r"\w", text):
            raise EditError("the title is empty" if first else f"line {index} has no words")
        if first and len(text) > 90:
            raise EditError("the title can have at most 90 characters")
        if not first and line.get("speaker") not in speakers:
            raise EditError(f"line {index} needs a speaker from {', '.join(speakers)}")
        line_id = TITLE if first else str(line.get("id") or new_id("l"))[:20]
        if line_id in seen:
            line_id = new_id("l")
        seen.add(line_id)
        say = _clean(line.get("say"))
        lines.append(
            {
                "id": line_id,
                "speaker": TITLE if first else line["speaker"],
                "text": text,
                "say": say if re.search(r"\w", say) and say != text else "",
                "voice": _voice(line.get("voice"), ""),
                "speed": _number(line.get("speed") or None, 0, 0.5, 2.0),
                "pause": _number(line.get("pause"), 0.4 if first else 0.2, 0, 5),
            }
        )
        if fmt == "animated":
            lines[-1] |= {"say": "", "voice": "", "speed": 0}
            lines[-1]["pause"] = 0 if first else _number(line.get("pause"), 0, 0, 5)
            if not first:
                lines[-1] |= _clean_clip(line, index)
    if len(lines) < 2:
        raise EditError("the video needs a title and at least one line")
    return lines


def _choice(value: object, options: tuple[str, ...], what: str) -> str:
    if value not in options:
        raise EditError(f"{what} must be one of {', '.join(o or 'nothing' for o in options)}")
    return value


def _clean_clip(line: dict, index: int) -> dict:
    """The part of the recording a line plays, and how it is acted out."""
    clip = line.get("clip")
    if not isinstance(clip, list) or len(clip) != 2:
        raise EditError(f"line {index} has no part of the recording; lines cannot be added here")
    start, end = (_number(at, 0, 0, 3600) for at in clip)
    if end - start < 0.05:
        raise EditError(f"line {index} plays nothing of the recording")
    heard = []
    for word in line.get("words") or []:
        if not isinstance(word, list) or len(word) != 3:
            raise EditError(f"the words of line {index} need a text, a start and an end")
        heard.append([str(word[0])[:40], *(_number(at, 0, 0, 3600) for at in word[1:])])
    shot = _part(line, "shot")
    other = _choice(shot.get("other") or "", ("", *looks.OTHERS), "the other character")
    return {
        "clip": [start, end],
        "words": heard,
        "shot": {
            "place": _choice(shot.get("place") or "", ("", *looks.PLACES), "the place"),
            "other": other,
            "voice": _choice(shot.get("voice") or "self", ("self", "other"), "voice")
            if other
            else "self",
            "mood": _choice(shot.get("mood") or "neutral", looks.MOODS, "the mood"),
            "prop": _choice(shot.get("prop") or "", ("", *looks.PROPS), "the prop"),
        },
    }


def _clean_recording(raw: dict, library: Library, lines: list[dict]) -> dict:
    name = str(raw.get("file") or "")
    if not library.has(name, MUSIC_SUFFIXES):
        raise EditError(f"the recording {name!r} is missing")
    cast = raw.get("cast")
    if not isinstance(cast, list) or not all(isinstance(person, dict) for person in cast):
        raise EditError("the cast must be a list of objects")
    people = []
    for person in cast:
        people.append(
            {
                "id": _choice(person.get("id"), SPEAKERS["animated"], "a cast id"),
                "skin": _color(person.get("skin"), looks.SKINS[0]),
                "hair": _choice(person.get("hair"), looks.HAIR, "hair"),
                "hair_color": _color(person.get("hair_color"), looks.HAIR_COLORS[0]),
                "beard": _choice(person.get("beard"), looks.BEARDS, "beard"),
                "glasses": _choice(person.get("glasses"), looks.GLASSES, "glasses"),
                "top": _choice(person.get("top"), looks.CLOTHES, "clothes"),
                "top_color": _color(person.get("top_color"), looks.TOPS[0]),
                "build": _choice(person.get("build"), looks.BUILDS, "build"),
            }
        )
    ids = [person["id"] for person in people]
    if len(set(ids)) != len(ids) or {line["speaker"] for line in lines[1:]} - set(ids):
        raise EditError("everyone who speaks needs one place in the cast")
    laughs = []
    for laugh in raw.get("laughs") or []:
        if not isinstance(laugh, list) or len(laugh) != 3:
            raise EditError("a laugh needs a start, an end and a strength")
        start, end, strength = laugh
        laughs.append([_number(start, 0, 0, 3600), _number(end, 0, 0, 3600)])
        laughs[-1].append(_number(strength, 0.5, 0, 1))
    return {
        "file": name,
        "set": _choice(raw.get("set"), looks.SETS, "the set"),
        "credit": _clean(raw.get("credit"))[:60],
        "cast": people,
        "laughs": laughs,
    }


def _clean_item(item: object, line_ids: set[str], library: Library, palette: str) -> dict:
    if not isinstance(item, dict):
        raise EditError("every item must be an object")
    kind = item.get("kind")
    if item.get("line") not in line_ids:
        raise EditError(f"item {item.get('id') or kind} is attached to a line that does not exist")
    out = {
        "id": str(item.get("id") or new_id("i"))[:20],
        "kind": kind,
        "line": item["line"],
        "offset": _number(item.get("offset"), 0, -5, 60),
        "length": _number(item.get("length"), 2, 0.2, 180),
    }
    if kind == "text":
        text = _clean(item.get("text"))[:120]
        if not text:
            raise EditError("a text item needs text")
        return out | {
            "text": text,
            "x": round(_number(item.get("x"), 540, 0, background.W)),
            "y": round(_number(item.get("y"), 960, 0, background.H)),
            "size": round(_number(item.get("size"), 84, 30, 220)),
            "color": _color(item.get("color"), highlight(palette)),
            "box": _flag(item.get("box"), True),
        }
    if kind == "media":
        name = str(item.get("file") or "")
        if not library.has(name, IMAGE_SUFFIXES | background.VIDEO_SUFFIXES):
            raise EditError(f"there is no picture or clip called {name!r}")
        return out | {
            "file": name,
            "full": _flag(item.get("full"), False),
            "x": round(_number(item.get("x"), 540, 0, background.W)),
            "y": round(_number(item.get("y"), 960, 0, background.H)),
            "width": round(_number(item.get("width"), 600, 60, 1400)),
        }
    if kind == "sound":
        name = str(item.get("sound") or "")
        if name not in SOUNDS and not library.has(name, MUSIC_SUFFIXES):
            raise EditError(f"there is no sound called {name!r}")
        return out | {"sound": name, "volume": _number(item.get("volume"), 0.6, 0, 2)}
    raise EditError("an item's kind must be text, media or sound")


def clean(raw: object, library: Library) -> dict:
    """A complete, valid copy of a project, or an EditError that says what is wrong."""
    if not isinstance(raw, dict):
        raise EditError("the project is not an object")
    fmt = raw.get("format")
    if fmt not in SPEAKERS:
        raise EditError(f"format must be one of {', '.join(SPEAKERS)}")
    lines = _clean_lines(raw.get("lines"), fmt)
    look, captions, card, sound, voices, post = (
        _part(raw, name) for name in ("look", "captions", "card", "sound", "voices", "post")
    )
    palette = look.get("palette") or PALETTES[0]
    if palette not in PALETTES:
        raise EditError(f"palette must be one of {', '.join(PALETTES)}")
    backdrop = str(look.get("background") or SCENES[0])
    if backdrop not in SCENES and not library.has(backdrop, background.VIDEO_SUFFIXES):
        raise EditError(f"there is no background clip called {backdrop!r}")
    music = str(sound.get("music") or "")
    if music and not library.has(music, MUSIC_SUFFIXES):
        raise EditError(f"there is no music track called {music!r}")
    items = raw.get("items") or []
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise EditError(f"items must be a list of at most {MAX_ITEMS}")
    tags = post.get("hashtags") or []
    if not isinstance(tags, list):
        raise EditError("hashtags must be a list")
    blend = raw.get("blend") or []
    if not isinstance(blend, list):
        raise EditError("blend must be a list")
    tags = [tag for tag in (re.sub(r"\W", "", str(tag)) for tag in tags) if tag]
    ids = {line["id"] for line in lines}
    account = library.account
    recording = {}
    if fmt == "animated":
        recording = {"recording": _clean_recording(_part(raw, "recording"), library, lines)}
    return recording | {
        "format": fmt,
        "area": str(raw.get("area") or ""),
        "style": str(raw.get("style") or ""),
        "character": str(raw.get("character") or ""),
        "blend": [str(idea) for idea in blend],
        "handle": str(raw.get("handle") or account.handle)[:40],
        "contact": _clean(raw.get("contact"))[:40] or "Unknown",
        "voices": {
            "narrator": _voice(voices.get("narrator"), account.voice),
            "them": _voice(voices.get("them"), account.second_voice),
        },
        "speed": _number(raw.get("speed"), account.speed, 0.5, 2.0),
        "lines": lines,
        "captions": {
            "show": _flag(captions.get("show"), True),
            "size": round(_number(captions.get("size"), 104, 50, 180)),
            "y": round(_number(captions.get("y"), CAPTION_Y, 150, 1800)),
            "words": round(_number(captions.get("words"), 3, 1, 6)),
            # Empty follows the palette.
            "color": _color(captions.get("color") or None, ""),
            "upper": _flag(captions.get("upper"), False),
        },
        "card": {
            "show": _flag(card.get("show"), True),
            "y": round(_number(card.get("y"), CAPTION_Y, 200, 1700)),
        },
        "look": {
            "palette": palette,
            "background": backdrop,
            "seed": int(_number(look.get("seed"), 0, 0, 2**31)),
            "dim": _number(look.get("dim"), 0, 0, 0.85),
            "zoom": _number(look.get("zoom"), 0, 0, 0.25),
            "progress": _flag(look.get("progress"), False),
        },
        "sound": {
            "voice_volume": _number(sound.get("voice_volume"), 1, 0, 2),
            "music": music,
            "music_volume": _number(sound.get("music_volume"), 0.22, 0, 1),
        },
        "items": [_clean_item(item, ids, library, palette) for item in items],
        "post": {
            "caption": str(post.get("caption") or lines[0]["text"]).strip()[:2200],
            "hashtags": tags[:HASHTAG_LIMIT],
        },
    }


# --- Changes ------------------------------------------------------------------------------------

SETTINGS = ("voices", "captions", "card", "look", "sound", "post", "recording")
TOP_SETTINGS = ("speed", "contact", "handle")


def _find(rows: list[dict], row_id: object, what: str) -> int:
    for index, row in enumerate(rows):
        if row["id"] == row_id:
            return index
    raise EditError(f"there is no {what} {row_id!r}")


def _merge(row: dict, change: dict, fixed: tuple[str, ...] = ("id",)) -> None:
    for key, value in change.items():
        if key in ("op", *fixed):
            continue
        if key not in row:
            raise EditError(f"{key!r} cannot be changed here; use {', '.join(row)}")
        row[key] = value


def remove_line(project: dict, line_id: str) -> None:
    index = _find(project["lines"], line_id, "line")
    if index == 0:
        raise EditError("the title cannot be removed; change its text or hide the card")
    before = project["lines"][index - 1]["id"]
    del project["lines"][index]
    for item in project["items"]:
        if item["line"] == line_id:
            item["line"], item["offset"] = before, 0


def _apply(project: dict, op: dict) -> None:
    lines, items = project["lines"], project["items"]
    kind = op.get("op")
    if kind == "set":
        path, value = str(op.get("path") or ""), op.get("value")
        group, _, name = path.partition(".")
        if path in TOP_SETTINGS:
            project[path] = value
        elif group in SETTINGS and name in project.get(group, {}):
            project[group][name] = value
        else:
            raise EditError(f"there is no setting {path!r}")
    elif kind == "line":
        _merge(lines[_find(lines, op.get("id"), "line")], op)
    elif kind == "add_line":
        index = _find(lines, op.get("after"), "line")
        speaker = op.get("speaker") or ("narrator" if project["format"] == "narrated" else "me")
        lines.insert(
            index + 1, {"id": new_id("l"), "speaker": speaker, "text": op.get("text"), "pause": 0.2}
        )
    elif kind == "remove_line":
        remove_line(project, op.get("id"))
    elif kind == "move_line":
        index = _find(lines, op.get("id"), "line")
        if index == 0:
            raise EditError("the title always comes first")
        line = lines.pop(index)
        lines.insert(_find(lines, op.get("after"), "line") + 1, line)
    elif kind == "add_item":
        item = {key: value for key, value in op.items() if key != "op"}
        items.append(item | {"id": new_id("i"), "kind": op.get("kind")})
    elif kind == "item":
        _merge(items[_find(items, op.get("id"), "item")], op, ("id", "kind"))
    elif kind == "remove_item":
        del items[_find(items, op.get("id"), "item")]
    elif kind == "polish":
        polish(project)
    else:
        raise EditError(f"there is no change called {kind!r}")


def apply(project: dict, ops: object, library: Library) -> dict:
    """A changed copy of the project. Either every change works or none is made."""
    if not isinstance(ops, list) or not all(isinstance(op, dict) for op in ops):
        raise EditError("changes must be a list of objects")
    changed = copy.deepcopy(project)
    for op in ops:
        _apply(changed, op)
    return clean(changed, library)


def polish(project: dict) -> None:
    """One step from plain to finished: motion on each line, a progress bar and sound accents."""
    project["look"] |= {"zoom": 0.08, "progress": True}
    lines = project["lines"]
    wanted = [(lines[1]["id"], "whoosh", -0.15, 0.45)]
    if len(lines) > 3:
        # The last line is the payoff, so it gets a beat of silence and then a hit.
        if project["format"] != "animated":  # a comedian's own timing is better left alone
            lines[-2]["pause"] = max(lines[-2]["pause"], 0.55)
        wanted += [(lines[-2]["id"], "riser", 0, 0.35), (lines[-1]["id"], "hit", 0, 0.7)]
    for line, sound, offset, volume in wanted:
        if not any(i["line"] == line and i.get("sound") == sound for i in project["items"]):
            project["items"].append(
                {
                    "id": new_id("i"),
                    "kind": "sound",
                    "sound": sound,
                    "line": line,
                    "offset": offset,
                    "length": SOUNDS[sound],
                    "volume": volume,
                }
            )


# --- Saving -------------------------------------------------------------------------------------


def _file(data_dir: Path, post_id: int) -> Path:
    return data_dir / "edits" / f"{int(post_id)}.json"


def save(data_dir: Path, post_id: int, project: dict, exported: dict) -> None:
    """Keep the project, and the version that the finished video was made from."""
    path = _file(data_dir, post_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    partial.write_text(
        json.dumps({"project": project, "exported": exported}, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(partial, path)


def load(data_dir: Path, post_id: int) -> tuple[dict, dict] | None:
    path = _file(data_dir, post_id)
    if not path.is_file():
        return None
    saved = json.loads(path.read_text(encoding="utf-8"))
    return saved["project"], saved["exported"]
