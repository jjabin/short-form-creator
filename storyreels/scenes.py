"""More generated backgrounds.

at(index) draws frame number `index` from scratch, so any moment of a video can be reached at once.
"""

import math
import random

import cv2
import numpy as np

from .background import FPS, PALETTES, H, Rings, W, _gradient

BITS = 4  # sub-pixel drawing
ONE = 1 << BITS


def _point(x: float, y: float) -> tuple[int, int]:
    return round(x * ONE), round(y * ONE)


def _shade(color, amount: float) -> tuple[int, ...]:
    return tuple(int(c * amount) for c in color)


def _soft(layer: np.ndarray, blur: float) -> np.ndarray:
    """Blur a quarter-size layer and bring it up to full size."""
    return cv2.resize(cv2.GaussianBlur(layer, (0, 0), blur), (W, H))


class Rain:
    """City lights out of focus, behind rain."""

    def __init__(self, palette: str, seed: int):
        top, bottom, colors = PALETTES[palette]
        rng = random.Random(seed)
        self.base = _gradient(top, bottom)
        self.lights = []
        for _ in range(2):  # two sets of lights that take turns being bright
            layer = np.zeros((H // 4, W // 4, 3), np.uint8)
            for _ in range(26):
                spot = np.zeros_like(layer)
                center = rng.randrange(W // 4), round(rng.triangular(170, H // 4, 330))
                color = _shade(rng.choice(colors), rng.uniform(0.18, 0.5))
                cv2.circle(spot, center, rng.randint(9, 30), color, -1, cv2.LINE_AA)
                layer = cv2.add(layer, spot)
            self.lights.append(_soft(layer, 2.2))
        # Depth decides each drop's length, speed and brightness together.
        self.drops = [
            (rng.uniform(0, W), rng.uniform(0, H), rng.uniform(0.35, 1)) for _ in range(150)
        ]
        self.phase = rng.uniform(0, math.tau)

    def at(self, index: int) -> np.ndarray:
        t = index / FPS
        swing = 0.5 + 0.5 * math.sin(self.phase + t * 0.9)
        glow = cv2.addWeighted(
            self.lights[0], 0.45 + 0.55 * swing, self.lights[1], 1 - 0.55 * swing, 0
        )
        water = np.zeros((H, W, 3), np.uint8)
        for start_x, start_y, depth in self.drops:
            tail = 90 * depth
            falls, y = divmod(start_y + 1700 * depth * t, H + tail)
            x = (start_x + falls * 0.618 * W) % W + 0.12 * y  # a new place for every fall
            tone = _shade((150, 165, 190), 0.25 + 0.45 * depth**2)
            ends = _point(x, y), _point(x - tail * 0.12, y - tail)
            cv2.line(water, *ends, tone, 1 + round(2 * depth), cv2.LINE_AA, BITS)
        return cv2.add(cv2.add(self.base, glow), water)

    def close(self) -> None:
        pass


class Road:
    """Driving at night over a glowing grid, toward a low sun."""

    HORIZON = 1180

    def __init__(self, palette: str, seed: int):
        top, bottom, colors = PALETTES[palette]
        rng = random.Random(seed)
        horizon, middle = self.HORIZON, W / 2
        base = _gradient(top, bottom)
        for _ in range(130):
            tone = _shade((255, 255, 255), rng.uniform(0.15, 0.6))
            spot = rng.randrange(W), rng.randrange(horizon - 40)
            cv2.circle(base, spot, rng.choice((1, 1, 2)), tone, -1, cv2.LINE_AA)
        # The sun fades from one color to another and is cut into stripes near the horizon.
        radius, sun_y = 250, horizon - 70
        disc = np.zeros((H, W), np.uint8)
        cv2.circle(disc, (W // 2, sun_y), radius, 255, -1, cv2.LINE_AA)
        for i in range(6):
            y = horizon - 24 - i * 38
            disc[y : y + 16 - 2 * i] = 0
        mix = np.clip((np.arange(H) - (sun_y - radius)) / (2 * radius), 0, 1)[:, None]
        fill = (np.array(colors[2]) * (1 - mix) + np.array(colors[0]) * mix)[:, None, :]
        alpha = disc[..., None] / 255 * 0.85
        base = (base * (1 - alpha) + fill * alpha).astype(np.uint8)
        halo = np.zeros((H // 4, W // 4, 3), np.uint8)
        cv2.circle(halo, (W // 8, sun_y // 4), radius // 4, _shade(colors[0], 0.45), -1)
        base = cv2.add(base, _soft(halo, 26))
        base[horizon:] = _gradient(_shade(colors[1], 0.16), bottom)[: H - horizon]
        for lane in range(-40, 41):
            ends = _point(middle + lane * 26, horizon), _point(middle + lane * 330, H)
            cv2.line(base, *ends, _shade(colors[1], 0.55), 3, cv2.LINE_AA, BITS)
        cv2.line(base, (0, horizon), (W, horizon), colors[1], 4, cv2.LINE_AA)
        self.base, self.color, self.start = base, colors[1], rng.random()

    def at(self, index: int) -> np.ndarray:
        travel = (self.start + 1.5 * index / FPS) % 1
        frame = self.base.copy()
        for i in range(18):
            y = self.HORIZON + (H - self.HORIZON) * 0.9 / max(i + 1 - travel, 0.05)
            if y > H + 20:
                continue
            nearness = min(1.0, (y - self.HORIZON) / 320)
            tone = _shade(self.color, 0.3 + 0.6 * nearness)
            ends = _point(0, y), _point(W, y)
            cv2.line(frame, *ends, tone, 1 + round(5 * nearness), cv2.LINE_AA, BITS)
        return frame

    def close(self) -> None:
        pass


class Lanterns:
    """Soft lights drifting upward."""

    def __init__(self, palette: str, seed: int):
        top, bottom, colors = PALETTES[palette]
        rng = random.Random(seed)
        self.base = _gradient(bottom, _shade(top, 1.4))
        self.lights = [
            (
                rng.uniform(0, W // 4),
                rng.uniform(0, H // 4),
                rng.uniform(5, 26),
                rng.uniform(0, math.tau),
                rng.choice(colors),
            )
            for _ in range(34)
        ]

    def at(self, index: int) -> np.ndarray:
        t = index / FPS
        layer = np.zeros((H // 4, W // 4, 3), np.uint8)
        for start_x, start_y, size, phase, color in self.lights:
            # Larger lights are nearer: dimmer and faster.
            pulse = 0.7 + 0.3 * math.sin(phase + t * 1.3)
            tone = _shade(color, pulse * (0.75 - size / 48))
            rises, gone = divmod(H // 4 - start_y + (4 + size * 0.5) * t, H // 4 + 2 * size)
            x = (start_x + rises * 0.618 * W / 4) % (W // 4) + 7 * math.sin(phase + t * 0.5)
            spot = np.zeros_like(layer)
            center = _point(x, H // 4 + size - gone)
            cv2.circle(spot, center, round(size * ONE), tone, -1, cv2.LINE_AA, BITS)
            layer = cv2.add(layer, spot)
        return cv2.add(self.base, _soft(layer, 2.5))

    def close(self) -> None:
        pass


SCENES = {"rings": Rings, "rain": Rain, "road": Road, "lanterns": Lanterns}
