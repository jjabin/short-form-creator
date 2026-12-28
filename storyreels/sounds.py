"""Short sound effects, made from scratch so there is nothing to license or download."""

import numpy as np

RATE = 24_000
# Name and length in seconds.
SOUNDS = {"pop": 0.12, "whoosh": 0.5, "hit": 1.1, "ding": 1.2, "riser": 0.7}


def _noise(count: int) -> np.ndarray:
    return np.random.default_rng(7).uniform(-1, 1, count)


def _smooth(signal: np.ndarray, width: int) -> np.ndarray:
    return np.convolve(signal, np.ones(width) / width, "same")


def make(name: str) -> np.ndarray:
    seconds = SOUNDS[name]
    count = int(seconds * RATE)
    t = np.arange(count) / RATE
    if name == "pop":
        sound = np.sin(2 * np.pi * (500 + 3000 * t) * t) * np.exp(-t * 40)
    elif name == "whoosh":
        swell = np.sin(np.pi * t / seconds) ** 2
        bright = np.clip(t / seconds, 0, 1)
        sound = (_smooth(_noise(count), 24) * (1 - bright) + _smooth(_noise(count), 6) * bright) * 3
        sound *= swell
    elif name == "hit":
        # A falling low note with a short burst of noise in front.
        phase = 2 * np.pi * (46 * t + 3.4 * (1 - np.exp(-t * 14)))
        sound = np.sin(phase) * np.exp(-t * 4) + 0.5 * _smooth(_noise(count), 8) * np.exp(-t * 45)
    elif name == "ding":
        sound = sum(
            np.sin(2 * np.pi * f * t) * a for f, a in ((1320, 0.6), (2640, 0.25), (3960, 0.1))
        )
        sound = sound * np.exp(-t * 5)
    else:
        rise = (t / seconds) ** 2
        phase = 2 * np.pi * (180 * t + 420 * t**2 / seconds)
        sound = (0.4 * np.sin(phase) + _smooth(_noise(count), 5)) * rise
    fade = np.minimum(1, np.minimum(np.arange(count), np.arange(count)[::-1]) / (0.004 * RATE))
    sound = sound * fade
    return (0.8 * sound / np.abs(sound).max()).astype(np.float32)
