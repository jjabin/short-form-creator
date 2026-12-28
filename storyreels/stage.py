"""Plays an animated clip: who is on screen, where the camera is, and how everybody moves.

Like the other backgrounds, at(index) draws any frame from scratch, so the editor can jump around.
"""

import math
import random
import re
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
import skia

from . import sets, toon
from .background import FPS, PALETTES, H, W
from .looks import CREATURES, ROLES
from .toon import Pose
from .voice import RATE, Spoken

DETAIL = 2  # places are painted this much larger, so that close-ups stay sharp
REACTION = 0.8  # a laugh at least this long gets its own shot
LONG_SHOT = 4.5  # a line longer than this changes camera halfway

# How far each letter opens the mouth, and how broad it makes it.
_LETTERS = {
    "a": (0.95, 0.35), "e": (0.55, 0.85), "i": (0.45, 0.95), "o": (0.75, -0.7), "u": (0.4, -0.9),
    "y": (0.35, 0.8), "w": (0.28, -1.0), "r": (0.3, -0.35), "l": (0.4, 0.4), "h": (0.45, 0.3),
    "m": (0.0, 0.2), "b": (0.0, 0.2), "p": (0.0, 0.2), "f": (0.12, 0.3), "v": (0.12, 0.3),
}  # fmt: skip
_OTHER_LETTER = (0.24, 0.5)
_TOOTHY = set("fvszcxtdj")
_HANDS = ((-190, 330), (-214, 205), (-150, 250), (-226, 120), (-120, 300), (-200, 262))


@dataclass
class Shot:
    start: float
    end: float
    kind: str  # wide, medium or close
    place: str
    line: int  # index into the spoken lines
    focus: str = ""  # a cast id, or "other"
    reaction: bool = False


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def loudness(samples: np.ndarray, frames: int) -> np.ndarray:
    """How loud each video frame is, where 1 is a normal loud syllable."""
    size = RATE // FPS
    padded = np.zeros(frames * size, np.float32)
    padded[: min(len(samples), len(padded))] = samples[: len(padded)]
    level = np.sqrt((padded.reshape(frames, size) ** 2).mean(axis=1))
    talking = level[level > level.max() * 0.08]
    return np.clip(level / (np.percentile(talking, 85) if len(talking) else 1), 0, 1.3)


def mouths(spoken: list[Spoken], level: np.ndarray) -> np.ndarray:
    """For every frame: how open, how wide, and whether teeth show."""
    frames = len(level)
    shapes = np.zeros((frames, 3), np.float32)
    shapes[:, 1] = 0.3
    for line in spoken:
        for word in line.words:
            letters = re.sub(r"[^a-z]", "", word.text.lower()) or "a"
            first = max(0, round(word.start * FPS))
            last = min(frames, max(first + 1, round(word.end * FPS)))
            for frame in range(first, last):
                letter = letters[min(len(letters) - 1, (frame - first) * len(letters)
                                     // max(1, last - first))]  # fmt: skip
                opened, wide = _LETTERS.get(letter, _OTHER_LETTER)
                force = 0.45 + 0.6 * min(1.1, level[frame])
                shapes[frame] = opened * force, wide, letter in _TOOTHY
    smooth = shapes.copy()
    smooth[1:-1, :2] = (shapes[:-2, :2] + 2 * shapes[1:-1, :2] + shapes[2:, :2]) / 4
    return smooth


def plan_shots(project: dict, spoken: list[Spoken], laughs: list, seconds: float) -> list[Shot]:
    """Cut between cameras on the lines, and to a reaction when people laugh."""
    stage, lines = project["recording"]["set"], project["lines"]
    shots: list[Shot] = []
    turn = 0
    for i in range(1, len(lines)):
        line, now = lines[i], spoken[i]
        start = 0.0 if i == 1 else now.start
        end = spoken[i + 1].start if i + 1 < len(lines) else seconds
        shot, last = line["shot"], i == len(lines) - 1
        talker = "other" if shot["place"] and shot["voice"] == "other" else line["speaker"]
        said = now.words[-1].end if now.words else now.start
        spoken_until = end
        for a, b, _ in laughs:
            if a < end and min(b, end) - max(a, said) >= REACTION and max(a, said) > start + 0.3:
                spoken_until = max(a, said)
                break
        if shot["place"]:
            place = shot["place"]
            before = shots[-1] if shots else None
            same = before and before.place == place
            kind = "close" if talker == "other" or (same and before.kind == "wide") else "wide"
        else:
            place = stage
            if stage == "standup":
                kind = "close" if last else ("medium", "close", "medium", "wide")[turn % 4]
            else:
                short = spoken_until - start < 1.1
                kind = "wide" if not last and (short or turn % 4 == 3) else "close"
            turn += 1
        parts = [(start, spoken_until, kind)]
        if spoken_until - start > LONG_SHOT and now.words:
            middle = (start + spoken_until) / 2
            cut = min((w.start for w in now.words), key=lambda at: abs(at - middle))
            swap = {"wide": "close", "close": "medium", "medium": "close"}[kind]
            if place == "podcast" and swap == "medium":
                swap = "wide"
            parts = [(start, cut, kind), (cut, spoken_until, swap)]
        shots += [Shot(a, b, k, place, i, talker) for a, b, k in parts if b > a]
        if end - spoken_until > 0.05:
            if stage == "standup":
                shots.append(Shot(spoken_until, end, "wide", stage, i, line["speaker"], True))
            else:
                # Whoever just heard the joke is the one to watch.
                others = [
                    p["id"] for p in project["recording"]["cast"] if p["id"] != line["speaker"]
                ]
                kind = "close" if others and (last or turn % 2) else "wide"
                focus = others[0] if others else line["speaker"]
                shots.append(Shot(spoken_until, end, kind, stage, i, focus, True))
    return shots


@lru_cache(maxsize=6)
def _place(name: str, accent: int) -> skia.Image:
    surface = skia.Surface(W * DETAIL, H * DETAIL)
    canvas = surface.getCanvas()
    canvas.scale(DETAIL, DETAIL)
    sets.DRAW[name](canvas, accent)
    return surface.makeImageSnapshot()


# How large each creature is next to a person, and how far its feet are below its middle.
_STANDING = {"fridge": (1.42, 550), "dog": (1.9, 414), "cat": (1.9, 414), "phone": (1.35, 520),
             "robot": (1.3, 566)}  # fmt: skip
_PERSON = (1.2, 738)
_GROUND = 1660


class Stage:
    def __init__(self, project: dict, timeline):
        recording = project["recording"]
        self.lines, self.set = project["lines"], recording["set"]
        self.cast = {person["id"]: person for person in recording["cast"]}
        self.spoken, self.laughs = timeline.spoken, timeline.laughs
        self.seed = project["look"]["seed"]
        self.accent = toon.rgb(
            "#{:02x}{:02x}{:02x}".format(*PALETTES[project["look"]["palette"]][2][0])
        )
        frames = max(3, round(timeline.seconds * FPS) + 1)
        self.level = loudness(timeline.samples, frames)
        self.mouth = mouths(self.spoken, self.level)
        self.shots = plan_shots(project, self.spoken, self.laughs, timeline.seconds)
        self.pixels = np.zeros((H, W, 4), np.uint8)
        self.surface = skia.Surface(self.pixels, colorType=skia.kRGBA_8888_ColorType)

    # --- Acting ---

    def _laugh(self, t: float) -> float:
        level = 0.0
        for start, end, strength in self.laughs:
            rise, fall = _ease((t - start) / 0.25), _ease((end - t) / 0.5)
            level = max(level, strength * min(rise, fall))
        return level

    def _rng(self, who: str, step: int) -> random.Random:
        return random.Random(f"{self.seed}{who}{step}")

    def _pose(self, who: str, t: float, talking: bool) -> Pose:
        """Everything that moves by itself: breathing, blinking, glances, lips and hands."""
        frame = min(int(t * FPS), len(self.level) - 1)
        offset = self._rng(who, -1).uniform(0, 3)
        beat, part = divmod(t + offset, 3.1)
        blink_at = self._rng(who, int(beat)).uniform(0.3, 2.7)
        pose = Pose(bob=(t + offset) * 5.2)
        pose.blink = max(0.0, 1 - abs(part - blink_at) / 0.075)
        pose.tilt = 1.6 * math.sin(t * 0.9 + offset * 2)
        if talking:
            opened, wide, teeth = self.mouth[frame]
            pose.open, pose.wide, pose.teeth = float(opened), float(wide), bool(teeth)
            push = float(self.level[max(0, frame - 3) : frame + 4].mean())
            pose.brow = max(0.0, push - 0.55) * 1.6
            pose.tilt += 3.2 * math.sin(t * 2.7 + offset) * push
        # Hands and eyes settle on a new spot a little faster than once a second.
        step, along = divmod((t + offset) / 0.85, 1)
        old, new = (self._rng(who, 1000 + int(step) + i) for i in (0, 1))
        blend = _ease(along / 0.4)
        a, b = old.choice(_HANDS), new.choice(_HANDS)
        if talking:
            pose.left = tuple(a[i] + (b[i] - a[i]) * blend for i in (0, 1))
        glance = old.uniform(-0.7, 0.7) * (1 - blend) + new.uniform(-0.7, 0.7) * blend
        pose.look = glance, 0.0
        return pose

    # --- Drawing ---

    def _shot(self, t: float) -> Shot:
        for shot in self.shots:
            if t + 1 / FPS <= shot.end + 1e-6:  # a frame belongs to the shot that begins in it
                return shot
        return self.shots[-1]

    @staticmethod
    def _put(canvas, who: str, look: dict, pose: Pose, x: float, y: float, size: float) -> None:
        canvas.save()
        canvas.translate(x, y + 2.5 * math.sin(pose.bob * 0.42))
        canvas.scale(size, size)
        toon.figure(canvas, who, look, pose)
        canvas.restore()

    def _talking(self, shot: Shot, t: float) -> bool:
        words = self.spoken[shot.line].words
        return bool(words) and words[0].start - 0.1 <= t <= words[-1].end + 0.15

    def _standup(self, canvas, shot: Shot, t: float) -> None:
        who, laugh = self.lines[shot.line]["speaker"], self._laugh(t)
        pose = self._pose(who, t, self._talking(shot, t))
        pose.mood = self.lines[shot.line]["shot"]["mood"]
        if shot.reaction and pose.mood == "neutral":
            pose.mood = "smug"
        pose.right, pose.prop = (76, 158), "mic"
        if shot.reaction:
            pose.right = 128, 262
        self._put(canvas, who, self.cast[who], pose, W / 2, 936, 0.9)
        sets.crowd(canvas, t, laugh)

    def _podcast(self, canvas, shot: Shot, t: float) -> None:
        talker, laugh = self.lines[shot.line]["speaker"], self._laugh(t)
        talking = self._talking(shot, t)
        spots = self._seats()
        for who, (x, side, size) in spots.items():
            mine = talking and who == talker
            pose = self._pose(who, t, mine)
            pose.seated = pose.headphones = True
            if mine:
                pose.mood = self.lines[shot.line]["shot"]["mood"]
                pose.look = (side * 0.55 + pose.look[0] * 0.35, 0)
            else:
                # Listen to whoever is talking, nod now and then, and laugh along.
                pose.look = (math.copysign(0.75, spots[talker][0] - x) if who != talker else 0.2, 0)
                pose.tilt += 2.4 * math.sin(t * 3.1) if talking else 0
                pose.laugh = laugh * (0.4 if who == talker else 1.0)
                pose.mood = "happy" if laugh > 0.1 else "neutral"
                if laugh > 0.3:
                    pose.tilt += side * -5 * laugh
            self._put(canvas, who, self.cast[who], pose, x, 850, size)
        sets.desk(canvas, self.accent)
        for x, side, size in spots.values():
            sets.boom_mic(canvas, x + side * 104 * size, 1062, -side, 0.8 * size)

    def _seats(self) -> dict[str, tuple[float, int, float]]:
        """Where each person sits: the middle, which way is inward, and the size."""
        count = len(self.cast)
        if count == 1:
            return {next(iter(self.cast)): (W / 2, 1, 1.1)}
        size = 1.0 if count == 2 else 0.72 if count == 3 else 0.6
        step = (W - 600) if count == 2 else (W - 330) / (count - 1)
        left = 300 if count == 2 else 165
        return {who: (left + step * i, 1 if i < count / 2 else -1, size)
                for i, who in enumerate(self.cast)}  # fmt: skip

    def _acted(self, canvas, shot: Shot, t: float) -> None:
        line = self.lines[shot.line]
        who, wish, talking = line["speaker"], line["shot"], self._talking(shot, t)
        other = wish["other"]
        quoting = other and wish["voice"] == "other"
        x = 320 if other else W / 2
        pose = self._pose(who, t, talking and not quoting)
        pose.mood = wish["mood"] if not quoting else "neutral"
        if other:
            pose.look = (0.7 if quoting else 0.35 + pose.look[0] * 0.5, 0)
        if wish["prop"]:
            pose.prop, pose.right = wish["prop"], (118, 246)
        elif talking and not quoting and pose.left:
            # Mirror the free hand now and then, so both arms get used.
            pose.right = -pose.left[0] * 0.92, pose.left[1] + 34
        size, feet = _PERSON
        self._put(canvas, who, self.cast[who], pose, x, _GROUND - feet * size, size)
        if other:
            answer = self._pose(other, t, talking and bool(quoting))
            answer.mood = wish["mood"] if quoting else "neutral"
            answer.look = (-0.6, 0)
            size, feet = _STANDING.get(other, _PERSON)
            look = (
                {} if other in CREATURES else toon.new_look(self._look_seed(other)) | ROLES[other]
            )
            self._put(canvas, other, look, answer, 770, _GROUND - feet * size, size)
        if shot.place == "car":
            sets.dashboard(canvas)

    def _look_seed(self, other: str) -> int:
        """The same friend looks the same all video long, and not like the person talking."""
        taken = {person["hair"] for person in self.cast.values()}
        for step in range(20):
            seed = self._rng(other, step).randrange(1 << 30)
            if toon.new_look(seed)["hair"] not in taken:
                break
        return seed

    def _camera(self, shot: Shot, t: float) -> tuple[float, float, float]:
        """Zoom and the point in the middle of the picture."""
        along = (t - shot.start) / max(shot.end - shot.start, 0.1)
        push = 1 + 0.045 * min(along, 1.0)
        if shot.place == "standup":
            zoom, y = {"wide": (1.2, 1100), "medium": (1.55, 1050), "close": (2.3, 1000)}[shot.kind]
            return zoom * push, W / 2, y
        if shot.place == "podcast":
            x, _, size = self._seats()[
                shot.focus if shot.focus in self.cast else next(iter(self.cast))
            ]
            if shot.kind == "wide":
                return push, W / 2, 960
            return 1.85 / size * push, x, 850 + 85 * size
        if shot.kind == "wide":
            return push, W / 2, 960
        line = self.lines[shot.line]
        other = line["shot"]["other"]
        if shot.focus == "other" and other:
            size, feet = _STANDING.get(other, _PERSON)
            return 1.6 * push, 770, _GROUND - feet * size + 95
        size, feet = _PERSON
        return 1.6 * push, 320 if other else W / 2, _GROUND - feet * size + 95

    def at(self, index: int) -> np.ndarray:
        t = index / FPS
        shot = self._shot(t)
        zoom, x, y = self._camera(shot, t)
        # Never look past the edge of the painted place.
        x = min(max(x, W / 2 / zoom), W - W / 2 / zoom)
        y = min(max(y, H / 2 / zoom), H - H / 2 / zoom)
        canvas = self.surface.getCanvas()
        canvas.save()
        canvas.translate(W / 2, H / 2)
        canvas.scale(zoom, zoom)
        canvas.translate(-x, -y)
        canvas.drawImageRect(_place(shot.place, self.accent), skia.Rect.MakeWH(W, H),
                             skia.SamplingOptions(skia.FilterMode.kLinear))  # fmt: skip
        if shot.place == "standup":
            self._standup(canvas, shot, t)
        elif shot.place == "podcast":
            self._podcast(canvas, shot, t)
        else:
            self._acted(canvas, shot, t)
        canvas.restore()
        self.surface.flushAndSubmit()
        return cv2.cvtColor(self.pixels, cv2.COLOR_RGBA2RGB)

    def close(self) -> None:
        pass
