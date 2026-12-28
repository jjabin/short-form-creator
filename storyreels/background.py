"""What plays behind the story: your own footage, or a generated ball-and-rings animation.

Both kinds give any frame by number, so the editor can jump around a video and the export can walk
through it. Walking forwards is cheap; jumping back starts the source again.
"""

import json
import math
import random
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

W, H, FPS = 1080, 1920, 30

# Background top, background bottom, then ring and ball colors. All RGB.
PALETTES = {
    "ember": (
        (26, 12, 22),
        (8, 6, 14),
        [(255, 94, 58), (255, 149, 0), (255, 204, 77), (255, 59, 92)],
    ),
    "ocean": (
        (8, 24, 44),
        (4, 8, 20),
        [(0, 200, 255), (64, 124, 255), (72, 235, 200), (150, 110, 255)],
    ),
    "candy": (
        (40, 14, 48),
        (12, 6, 22),
        [(255, 92, 170), (178, 102, 255), (92, 200, 255), (255, 160, 122)],
    ),
    "lime": (
        (12, 30, 24),
        (4, 10, 10),
        [(170, 255, 80), (60, 230, 140), (255, 230, 80), (40, 200, 220)],
    ),
}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm"}


def _gradient(top, bottom) -> np.ndarray:
    return _painted_gradient(tuple(top), tuple(bottom)).copy()


@lru_cache(maxsize=8)
def _painted_gradient(top, bottom) -> np.ndarray:
    mix = np.linspace(0, 1, H)[:, None]
    column = np.array(top) * (1 - mix) + np.array(bottom) * mix
    noise = np.random.default_rng(0).uniform(-0.5, 0.5, (H, W, 1))  # hides banding
    return np.clip(column[:, None, :] + noise + 0.5, 0, 255).astype(np.uint8)


class Rings:
    """A ball bounces inside spinning rings and slips out through their gaps."""

    CENTER = (W / 2, 1290.0)
    INNER, SPACING, COUNT = 190.0, 46.0, 7
    GAP = math.radians(46)
    BALL = 21.0
    SPEED = 760.0
    SUBSTEPS = 6

    def __init__(self, palette: str, seed: int):
        top, bottom, self.colors = PALETTES[palette]
        self.base = _gradient(top, bottom)
        self.seed = seed
        self._reset()

    def _reset(self) -> None:
        self.index = -1
        self.rng = random.Random(self.seed)
        self.made = 0
        self.rings = [self._ring(i) for i in range(self.COUNT)]
        angle = self.rng.uniform(0, math.tau)
        self.pos = [0.0, 0.0]
        self.vel = [self.SPEED * math.cos(angle), self.SPEED * math.sin(angle)]
        self.trail: list[tuple[float, float]] = []
        self.sparks: list[list] = []
        self.flash = 0.0

    def _ring(self, index: int) -> dict:
        color = self.colors[self.made % len(self.colors)]
        self.made += 1
        return {
            "radius": self.INNER + self.SPACING * index,
            "angle": self.rng.uniform(0, math.tau),
            "spin": self.rng.choice((-1, 1)) * self.rng.uniform(0.7, 1.5),
            "color": color,
            "alpha": 1.0,
        }

    def _step(self, dt: float) -> None:
        for i, ring in enumerate(self.rings):
            ring["angle"] += ring["spin"] * dt
            ring["radius"] += (self.INNER + self.SPACING * i - ring["radius"]) * min(1, 5 * dt)
            ring["alpha"] = min(1.0, ring["alpha"] + 2 * dt)

        self.vel[1] += 700 * dt
        speed = math.hypot(*self.vel)
        # Hold the speed near its target so the motion never dies down or runs away.
        scale = 1 + (self.SPEED / speed - 1) * min(1, 2 * dt)
        self.vel = [v * scale for v in self.vel]
        self.pos = [p + v * dt for p, v in zip(self.pos, self.vel)]

        ring = self.rings[0]
        distance = math.hypot(*self.pos)
        limit = ring["radius"] - self.BALL - 6
        if distance < limit or distance == 0:
            return
        nx, ny = self.pos[0] / distance, self.pos[1] / distance
        offset = (math.atan2(ny, nx) - ring["angle"] + math.pi) % math.tau - math.pi
        if abs(offset) < self.GAP / 2 - self.BALL / ring["radius"]:
            self._break(ring)
            return
        outward = self.vel[0] * nx + self.vel[1] * ny
        if outward > 0:
            # A little randomness keeps the ball from settling into a loop.
            turn = self.rng.uniform(-0.2, 0.2)
            vx = self.vel[0] - 2 * outward * nx
            vy = self.vel[1] - 2 * outward * ny
            self.vel = [
                vx * math.cos(turn) - vy * math.sin(turn),
                vx * math.sin(turn) + vy * math.cos(turn),
            ]
            self.flash = 1.0
        self.pos = [nx * limit, ny * limit]

    def _break(self, ring: dict) -> None:
        for _ in range(46):
            angle = self.rng.uniform(0, math.tau)
            push = self.rng.uniform(60, 420)
            self.sparks.append(
                [
                    ring["radius"] * math.cos(angle),
                    ring["radius"] * math.sin(angle),
                    push * math.cos(angle),
                    push * math.sin(angle),
                    1.0,
                    ring["color"],
                ]
            )
        self.rings.pop(0)
        new = self._ring(self.COUNT - 1)
        new["radius"] += self.SPACING
        new["alpha"] = 0.0
        self.rings.append(new)

    def _advance(self) -> None:
        """Move the animation on by one frame."""
        self.index += 1
        for _ in range(self.SUBSTEPS):
            self._step(1 / FPS / self.SUBSTEPS)
        self.trail = (self.trail + [tuple(self.pos)])[-16:]
        self.flash *= 0.8
        for spark in self.sparks:
            spark[0] += spark[2] / FPS
            spark[1] += spark[3] / FPS
            spark[3] += 500 / FPS
            spark[4] -= 1.6 / FPS
        self.sparks = [s for s in self.sparks if s[4] > 0]

    def at(self, index: int) -> np.ndarray:
        if index < self.index:
            self._reset()
        while self.index < index:
            self._advance()
        return self._paint()

    def close(self) -> None:
        pass

    def _paint(self) -> np.ndarray:
        cx, cy = self.CENTER
        bits = 4  # sub-pixel drawing
        one = 1 << bits

        def point(x: float, y: float) -> tuple[int, int]:
            return round((cx + x) * one), round((cy + y) * one)

        def shade(color, amount: float):
            return tuple(int(c * amount) for c in color)

        glow = np.zeros((H // 4, W // 4, 3), np.uint8)
        frame = self.base.copy()
        for i, ring in enumerate(self.rings):
            level = ring["alpha"] * (1.0 - 0.09 * i)
            width = 11 + round(5 * self.flash) if i == 0 else 9
            radius = ring["radius"]
            start = math.degrees(ring["angle"] + self.GAP / 2)
            stop = start + 360 - math.degrees(self.GAP)
            color = shade(ring["color"], level)
            axes = (round(radius * one), round(radius * one))
            cv2.ellipse(frame, point(0, 0), axes, 0, start, stop, color, width, cv2.LINE_AA, bits)
            small = (round(radius / 4), round(radius / 4))
            middle = (round(cx / 4), round(cy / 4))
            cv2.ellipse(glow, middle, small, 0, start, stop, shade(color, 0.6), 4)

        for x, y, _, _, life, color in self.sparks:
            cv2.circle(
                frame,
                point(x, y),
                round(7 * life * one),
                shade(color, life),
                -1,
                cv2.LINE_AA,
                bits,
            )

        hot = self.rings[0]["color"]
        for i, (x, y) in enumerate(self.trail):
            age = (i + 1) / len(self.trail)
            size = round(self.BALL * age * one)
            cv2.circle(frame, point(x, y), size, shade(hot, age * 0.55), -1, cv2.LINE_AA, bits)
        ball = point(*self.pos)
        cv2.circle(frame, ball, round(self.BALL * one), (255, 255, 255), -1, cv2.LINE_AA, bits)
        spot = (round((cx + self.pos[0]) / 4), round((cy + self.pos[1]) / 4))
        cv2.circle(glow, spot, 11, hot, -1)

        glow = cv2.resize(cv2.GaussianBlur(glow, (0, 0), 9), (W, H))
        return cv2.add(frame, glow)


class Clip:
    """One of the user's own clips as frames of a fixed size. Loops, or holds its last frame."""

    def __init__(self, path: Path, width: int = W, height: int = H, loop: bool = True):
        self.path, self.size, self.loop = path, (width, height), loop
        self.seconds = duration(path)
        self.process = None
        self.index = -1
        self.frame: np.ndarray | None = None

    def _open(self, index: int) -> None:
        self.close()
        width, height = self.size
        start = index / FPS
        if self.loop:
            start %= self.seconds
        else:
            start = min(start, max(0.0, self.seconds - 2 / FPS))
        crop = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
        crop += f",fps={FPS}"
        command = [
            "ffmpeg", "-v", "error", "-stream_loop", "-1" if self.loop else "0",
            "-ss", f"{start:.3f}", "-i", str(self.path), "-an",
            "-vf", crop,
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]  # fmt: skip
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE)
        self.index = index - 1
        self.frame = None

    def at(self, index: int) -> np.ndarray:
        if self.process is None or index < self.index or index > self.index + FPS:
            self._open(index)
        width, height = self.size
        while self.index < index:
            data = self.process.stdout.read(width * height * 3)
            if len(data) == width * height * 3:
                self.frame = np.frombuffer(data, np.uint8).reshape(height, width, 3)
            elif self.loop or self.frame is None:
                raise RuntimeError(f"Could not read video frames from {self.path}")
            self.index += 1
        return self.frame.copy()

    def close(self) -> None:
        if self.process:
            self.process.kill()
            self.process.stdout.close()
            self.process.wait()
            self.process = None


def probe(path: Path) -> dict:
    command = [
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json",
        "-show_entries", "stream=width,height:format=duration", str(path),
    ]  # fmt: skip
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Could not read {path}: {result.stderr.strip()[:200]}")
    return json.loads(result.stdout)


def duration(path: Path) -> float:
    try:
        return max(float(probe(path)["format"]["duration"]), 1 / FPS)
    except (KeyError, ValueError):
        raise RuntimeError(f"Could not read the length of {path}") from None


def pick(folder: Path | None, suffixes: set[str], seed: int) -> Path | None:
    """The file a seed chooses from a folder."""
    if not folder:
        return None
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in suffixes)
    return random.Random(seed).choice(files) if files else None
