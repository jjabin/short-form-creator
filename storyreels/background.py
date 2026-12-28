"""What plays behind the story: your own footage, or a generated ball-and-rings animation."""

import math
import random
import subprocess
from collections.abc import Iterator
from itertools import count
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
        self.rng = random.Random(seed)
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

    def frames(self) -> Iterator[np.ndarray]:
        cx, cy = self.CENTER
        bits = 4  # sub-pixel drawing
        one = 1 << bits

        def point(x: float, y: float) -> tuple[int, int]:
            return round((cx + x) * one), round((cy + y) * one)

        def shade(color, amount: float):
            return tuple(int(c * amount) for c in color)

        while True:
            for _ in range(self.SUBSTEPS):
                self._step(1 / FPS / self.SUBSTEPS)
            self.trail = (self.trail + [tuple(self.pos)])[-16:]
            self.flash *= 0.8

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
                cv2.ellipse(
                    frame, point(0, 0), axes, 0, start, stop, color, width, cv2.LINE_AA, bits
                )
                small = (round(radius / 4), round(radius / 4))
                middle = (round(cx / 4), round(cy / 4))
                cv2.ellipse(glow, middle, small, 0, start, stop, shade(color, 0.6), 4)

            for spark in self.sparks:
                spark[0] += spark[2] / FPS
                spark[1] += spark[3] / FPS
                spark[3] += 500 / FPS
                spark[4] -= 1.6 / FPS
            self.sparks = [s for s in self.sparks if s[4] > 0]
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
            yield cv2.add(frame, glow)


def footage(folder: Path, seed: int) -> Iterator[np.ndarray]:
    """Loop one of the user's own clips, cropped to fill the frame."""
    clips = sorted(p for p in folder.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES)
    if not clips:
        raise FileNotFoundError(f"No video files in {folder}")
    clip = random.Random(seed).choice(clips)
    command = [
        "ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(clip), "-an",
        "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]  # fmt: skip
    process = subprocess.Popen(command, stdout=subprocess.PIPE)
    try:
        while len(data := process.stdout.read(W * H * 3)) == W * H * 3:
            yield np.frombuffer(data, np.uint8).reshape(H, W, 3).copy()
        raise RuntimeError(f"Could not read video frames from {clip}")
    finally:
        process.kill()
        process.stdout.close()
        process.wait()


def frames(account, seed: int) -> Iterator[np.ndarray]:
    if account.backgrounds:
        return footage(account.backgrounds, seed)
    if account.scene != "rings":
        from .scenes import SCENES

        scene = SCENES[account.scene](account.palette, seed)
        return (scene.at(index) for index in count())
    return Rings(account.palette, seed).frames()
