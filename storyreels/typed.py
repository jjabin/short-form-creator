"""Edits typed in plain words.

Common requests are matched here and applied at once, with no model and no key. Anything else goes
to the story model, which answers with a list of changes for edit.apply.
"""

import json
import re

import httpx

from . import background, looks
from .config import PALETTES, SCENES
from .edit import IMAGE_SUFFIXES, MUSIC_SUFFIXES, EditError, Library, apply
from .sounds import SOUNDS
from .story import StoryError, Writer

COLORS = {
    "red": "#ff3b3b", "orange": "#ff9500", "yellow": "#ffd60a", "green": "#34e07a",
    "blue": "#3ea6ff", "purple": "#b266ff", "pink": "#ff5caa", "white": "#ffffff",
    "teal": "#2fe0d0", "gold": "#ffc83d",
}  # fmt: skip

Reply = tuple[list[dict], str]


def _set(path: str, value: object) -> dict:
    return {"op": "set", "path": path, "value": value}


def _line_id(project: dict, number: str) -> str:
    lines = project["lines"]
    index = len(lines) - 1 if number == "last" else int(number)
    if not 1 <= index < len(lines):
        raise EditError(f"There is no line {number}. This video has lines 1 to {len(lines) - 1}.")
    return lines[index]["id"]


def _more(match: re.Match, *words: str) -> bool:
    return match["way"].lower() in words


def _size(project, m) -> Reply:
    grow = _more(m, "bigger", "larger")
    return [_set("captions.size", project["captions"]["size"] * (1.2 if grow else 0.83))], (
        f"Captions are {'bigger' if grow else 'smaller'}."
    )


def _height(project, m) -> Reply:
    up = _more(m, "up", "higher")
    return [_set("captions.y", project["captions"]["y"] + (-140 if up else 140))], (
        f"Captions moved {'up' if up else 'down'}."
    )


def _pace(project, m) -> Reply:
    up = _more(m, "faster", "speed")
    return [_set("speed", project["speed"] * (1.08 if up else 0.92))], (
        f"The voice is a little {'faster' if up else 'slower'}."
    )


def _music_level(project, m) -> Reply:
    if not project["sound"]["music"]:
        raise EditError("This video has no music yet. Pick a track under Sound first.")
    up = _more(m, "louder", "up")
    level = max(project["sound"]["music_volume"], 0.05) * (1.4 if up else 0.7)
    return [_set("sound.music_volume", level)], f"Music is {'louder' if up else 'quieter'}."


def _dim(project, m) -> Reply:
    darker = _more(m, "darker")
    change = 0.2 if darker else -0.2
    return [_set("look.dim", project["look"]["dim"] + change)], (
        f"The background is {'darker' if darker else 'brighter'}."
    )


def _pause(project, m) -> Reply:
    line = _line_id(project, m["line"])
    now = next(row["pause"] for row in project["lines"] if row["id"] == line)
    longer = _more(m, "longer", "add")
    return [{"op": "line", "id": line, "pause": now + 0.5 if longer else now / 2}], (
        f"The pause after line {m['line']} is {'longer' if longer else 'shorter'}."
    )


def _switch(path: str, what: str):
    def rule(_project, m) -> Reply:
        on = _more(m, "on", "show", "add")
        value = (0.08 if on else 0) if path == "look.zoom" else on
        return [_set(path, value)], f"{what} {'on' if on else 'off'}."

    return rule


def _next_scene(now: str) -> str:
    return SCENES[(SCENES.index(now) + 1) % len(SCENES)] if now in SCENES else SCENES[0]


_WAY = r"(?P<way>{})"
_PALETTE = (
    rf"(?:use |switch to |make it )?(?:the )?(?P<palette>{'|'.join(PALETTES)})"
    r"(?: colou?rs| palette| look)?"
)
_LINE = r"line (?P<line>\d+|last)"


def _toggle(noun: str, path: str, label: str) -> list[tuple]:
    on_off = _WAY.format("on|off|show|hide|add|remove")
    rule = _switch(path, label)
    return [
        (rf"(?:turn )?{on_off} (?:the )?{noun}", rule),
        (rf"(?:turn )?(?:the )?{noun} {on_off}", rule),
    ]


RULES = [
    (rf"(?:make )?(?:the )?captions? {_WAY.format('bigger|larger|smaller')}", _size),
    (rf"(?:move |put )?(?:the )?captions? {_WAY.format('up|higher|down|lower')}", _height),
    (
        rf"(?:make |turn )?(?:the )?captions? (?P<color>{'|'.join(COLORS)}|#[0-9a-f]{{6}})",
        lambda _, m: (
            [_set("captions.color", COLORS.get(m["color"].lower(), m["color"]))],
            f"The spoken word is now {m['color']}.",
        ),
    ),
    *_toggle("captions?", "captions.show", "Captions are"),
    *_toggle("progress bar", "look.progress", "The progress bar is"),
    *_toggle("zooms?", "look.zoom", "Zoom is"),
    (rf"(?:make (?:it|the voice) |talk |speak )?{_WAY.format('faster|slower')}", _pace),
    (rf"{_WAY.format('speed|slow')} (?:it|the voice) (?:up|down)", _pace),
    (
        r"(?:remove|mute|no|stop|turn off) (?:the )?music|music off",
        lambda *_: ([_set("sound.music", "")], "Music removed."),
    ),
    (rf"(?:make |turn )?(?:the )?music {_WAY.format('louder|quieter|up|down')}", _music_level),
    (
        rf"(?:make )?(?:the )?background {_WAY.format('darker|brighter|lighter')}",
        _dim,
    ),
    (
        r"(?:give me )?(?:a )?(?:new|different|another) background",
        lambda p, _: (
            [
                _set("look.background", _next_scene(p["look"]["background"])),
                _set("look.seed", p["look"]["seed"] + 1),
            ],
            f"The background is now {_next_scene(p['look']['background'])}.",
        ),
    ),
    (
        rf"(?:use |switch to )?(?:the |a )?(?P<scene>{'|'.join(SCENES)}) background",
        lambda _, m: (
            [_set("look.background", m["scene"].lower())],
            f"The background is now {m['scene'].lower()}.",
        ),
    ),
    (
        _PALETTE,
        lambda _, m: (
            [_set("look.palette", m["palette"].lower())],
            f"Colors changed to {m['palette'].lower()}.",
        ),
    ),
    (
        rf"(?:delete|remove|cut) (?:the )?{_LINE}",
        lambda p, m: (
            [{"op": "remove_line", "id": _line_id(p, m["line"])}],
            f"Removed line {m['line']}.",
        ),
    ),
    (
        rf"(?:(?:make )?(?:a |the )?{_WAY.format('longer|shorter|add')}(?: a)? pause) after {_LINE}",
        _pause,
    ),
    (
        r"polish(?: it| this| the video)?|make (?:it|this) (?:more|look more) polished",
        lambda *_: (
            [{"op": "polish"}],
            "Polished: zoom on each line, a progress bar, and sound on the first and last lines.",
        ),
    ),
]
REWRITE = re.compile(
    rf"(?:change|rewrite|set) {_LINE} to:? (?P<text>.+)", re.IGNORECASE | re.DOTALL
)
RENAME = re.compile(
    r"(?:change|rewrite|set) (?:the )?title to:? (?P<text>.+)", re.IGNORECASE | re.DOTALL
)


def _one(project: dict, text: str) -> Reply | None:
    for pattern, rule in RULES:
        if match := re.fullmatch(pattern, text, re.IGNORECASE):
            ops, note = rule(project, match)
            if project["format"] == "chat" and ops[0].get("path", "").startswith("captions."):
                raise EditError("This is a chat video, so it has messages instead of captions.")
            if project["format"] == "animated" and ops[0].get("path") == "speed":
                raise EditError("This is a real recording, so its pace stays as it is.")
            return ops, note
    return None


def _quoted(text: str) -> str:
    return re.sub(r'^["“](.*)["”]$', r"\1", text.strip(), flags=re.DOTALL)


def quick(project: dict, text: str, library: Library) -> tuple[dict, str] | None:
    """Apply a request made only of common edits. None means it needs the model."""
    text = " ".join(text.split())
    if match := REWRITE.fullmatch(text):
        ops = [
            {"op": "line", "id": _line_id(project, match["line"].lower()), "say": ""}
            | {"text": _quoted(match["text"])}
        ]
        return apply(project, ops, library), f"Line {match['line']} rewritten."
    if match := RENAME.fullmatch(text):
        ops = [{"op": "line", "id": "title", "say": "", "text": _quoted(match["text"])}]
        return apply(project, ops, library), "Title changed."
    bare = re.sub(
        r"^(?:please|can you|could you) |[.!?]+$| please[.!]?$", "", text, flags=re.IGNORECASE
    )
    current, notes = project, []
    ops: list[dict] = []
    for clause in re.split(r",? and (?:then )?|, (?:then )?|; ?", bare):
        # Line numbers mean what the person sees now, so look them up before anything changes.
        reply = _one(current, clause)
        if reply is None:
            return None
        ops += reply[0]
        notes.append(reply[1])
        current = apply(project, [op for op in ops if op["op"] != "remove_line"], library)
    return apply(project, ops, library), " ".join(notes)


SYSTEM = """You edit short vertical videos. You get a project as JSON and a request in plain words.
Reply with one JSON object only: {"changes": [...], "note": "one short sentence on what you did"}.
If the request cannot be done with these changes, reply {"changes": [], "note": "why not"}.

Changes:
{"op": "set", "path": "captions.size", "value": 120}   any setting outside lines and items
{"op": "line", "id": "l3", "text": "...", "pause": 0.5}   text, say, voice, speed, pause
{"op": "add_line", "after": "l3", "text": "...", "speaker": "them"}
{"op": "remove_line", "id": "l3"}
{"op": "move_line", "id": "l3", "after": "l5"}
{"op": "add_item", "kind": "text", "line": "l3", "offset": 0, "length": 2, "text": "...",
 "x": 540, "y": 960, "size": 84, "color": "#ffcc00", "box": true}
{"op": "add_item", "kind": "media", "line": "l3", "offset": 0, "length": 2, "file": "...",
 "full": true}
{"op": "add_item", "kind": "sound", "line": "l3", "offset": 0, "length": 1, "sound": "hit",
 "volume": 0.6}
{"op": "item", "id": "i1", "size": 100}   change an item
{"op": "remove_item", "id": "i1"}
{"op": "polish"}   zoom, progress bar and sound accents in one step

What things mean:
- The frame is 1080 wide and 1920 high; x and y are the middle of a thing. Instagram's own buttons
  cover the top 270 and everything below 1250, so keep words between those.
- The line with id "title" is the hook. People say "line 1" for the first line after it.
- text is shown and spoken. say, if not empty, is spoken instead, to fix a pronunciation.
- speed is 1.12 for a normal pace; 0 on a line means it follows the video. pause is the silence
  after a line, in seconds.
- captions.words is how many words show at once, captions.color the spoken word's color ("" follows
  the palette). look.dim darkens the background, look.zoom (0.08 is normal) pushes in on each line.
- An item starts offset seconds after its line starts and lasts length seconds.
- Only change what was asked. When rewriting lines keep the story's facts, voice and length, in
  plain spoken English with no emoji."""


ANIMATED = """This video animates a real recording. Lines are parts of it, so text only changes the
captions, lines cannot be added, and voice, say and speed do nothing. Each line also has a shot, which
is replaced as a whole: {"op": "line", "id": "l3", "shot": {"place": "kitchen", "other": "mom",
"voice": "other", "mood": "happy", "prop": "phone"}}. An empty place stays on the set. voice says whose
lips move, "self" or "other". The people are changed with {"op": "set", "path": "recording.cast",
"value": [...]} holding everyone, and the set with "recording.set"."""


def _prompt(project: dict, text: str, starts: dict, library: Library, voices: list[str]) -> str:
    choices = {
        "palettes": list(PALETTES),
        "backgrounds": [*SCENES, *library.names(background.VIDEO_SUFFIXES)],
        "media": library.names(IMAGE_SUFFIXES | background.VIDEO_SUFFIXES),
        "music": library.names(MUSIC_SUFFIXES),
        "sounds": [*SOUNDS, *library.names(MUSIC_SUFFIXES)],
        "voices": voices,
    }
    order = [line["id"] for line in project["lines"][1:]]
    extra = []
    if project["format"] == "animated":
        extra = [ANIMATED]
        choices |= {name.lower(): getattr(looks, name) for name in (
            "SETS", "PLACES", "OTHERS", "MOODS", "PROPS", "HAIR", "BEARDS", "GLASSES", "CLOTHES",
            "BUILDS")}  # fmt: skip
        # The times of single words are long and of no use here.
        lines = [{k: v for k, v in line.items() if k != "words"} for line in project["lines"]]
        project = project | {"lines": lines}
    return "\n\n".join(
        [
            *extra,
            f"Project:\n{json.dumps(project, ensure_ascii=False)}",
            f"Line ids in order, starting from line 1: {json.dumps(order)}",
            f"Line start times in seconds: {json.dumps(starts)}",
            f"Choices: {json.dumps(choices, ensure_ascii=False)}",
            f"Request: {text}",
        ]
    )


class Editor(Writer):
    """The story model, asked for changes instead of stories."""

    def change(
        self, project: dict, text: str, starts: dict, library: Library, voices: list[str]
    ) -> tuple[dict, str]:
        """Apply a typed request. Returns the changed project and a note on what was done."""
        if done := quick(project, text, library):
            return done
        deepseek = "api.deepseek.com" in self.base_url
        if deepseek and not self.key:
            raise EditError(
                "That one needs the story model, and LLM_API_KEY is not set in .env. "
                'Without it, simple requests work, such as "captions bigger" or "delete line 4".'
            )
        if deepseek:
            # DeepSeek thinks before answering unless told not to, which is slow for small edits.
            self.options = {"thinking": {"type": "disabled"}}

        def check(raw: dict) -> tuple[dict, str]:
            try:
                changed = apply(project, raw.get("changes") or [], library)
            except EditError as error:
                raise StoryError(str(error)) from None  # goes back to the model to fix
            return changed, str(raw.get("note") or "Done.")[:300]

        try:
            return self.ask_json(SYSTEM, _prompt(project, text, starts, library, voices), check)
        except (StoryError, httpx.HTTPError) as error:
            raise EditError(f"The story model could not make that change: {error}") from None
