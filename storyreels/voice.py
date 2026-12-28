"""Local text to speech with Kokoro, plus the time each word is spoken."""

import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np

RATE = 24_000
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Spoken:
    """One spoken line, placed on the video's timeline."""

    speaker: str
    text: str
    start: float
    end: float
    words: list[Word]


def model_dir() -> Path:
    default = Path.home() / ".cache" / "storyreels"
    return Path(os.environ.get("STORYREELS_MODELS") or default)


def fetch(url: str, path: Path) -> Path:
    """Download a file unless it is already here."""
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        print(f"Downloading {path.name}...")
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
            r.raise_for_status()
            with partial.open("wb") as out:
                for chunk in r.iter_bytes(1 << 20):
                    out.write(chunk)
        partial.replace(path)
    return path


def download_models() -> list[Path]:
    """Fetch the voice model on first use (about 340 MB)."""
    return [fetch(f"{MODEL_URL}/{name}", model_dir() / name) for name in MODEL_FILES]


def display_words(text: str) -> list[str]:
    """Split text for captions, attaching stray punctuation to the word before it."""
    words: list[str] = []
    for token in text.split():
        if words and not re.search(r"\w", token):
            words[-1] += token
        else:
            words.append(token)
    return words


def align(words: list[str], groups: list[tuple[float, float]], sizes: list[int]) -> list[Word]:
    """Match written words to spoken groups.

    `sizes` is how many spoken groups each word should cover ("911" is three). When the total
    disagrees with what was spoken, time is shared out by word length instead.
    """
    if not groups:
        return []
    if sum(sizes) == len(groups) and all(sizes):
        out, at = [], 0
        for word, size in zip(words, sizes):
            out.append(Word(word, groups[at][0], groups[at + size - 1][1]))
            at += size
        return out
    start, end = groups[0][0], groups[-1][1]
    edges = np.cumsum([0] + [len(word) + 1 for word in words]) / sum(len(w) + 1 for w in words)
    times = start + edges * (end - start)
    return [Word(w, float(a), float(b)) for w, a, b in zip(words, times, times[1:])]


class Narrator:
    def __init__(self):
        from kokoro_onnx import Kokoro

        model, voices = download_models()
        self.kokoro = Kokoro(str(model), str(voices))

    def _groups(self, phonemes: str) -> int:
        return sum(bool(re.search(r"\w", part)) for part in phonemes.split())

    def say(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, list[Word]]:
        """Speak one line. Returns the audio and its words, timed from the line's start."""
        if voice not in self.kokoro.voices:
            raise ValueError(f"Unknown voice {voice!r}")
        # The model reads accents and quirks from the first letters, which also pick the language.
        lang = "en-gb" if voice.startswith("b") else "en-us"
        audio, words, offset = [], [], 0.0
        for sentence in re.split(r"(?<=[.!?…])\s+", text):
            tokens = display_words(sentence)
            if not tokens or not re.search(r"\w", sentence):
                continue
            samples, _, timings = self.kokoro.create_timed(sentence, voice, speed=speed, lang=lang)
            groups: list[tuple[float, float]] = []
            fresh = True
            for t in timings:
                if t.phoneme == " ":
                    fresh = True
                elif re.match(r"[\wˈˌ]", t.phoneme):
                    if fresh:
                        groups.append((t.start, t.end))
                    else:
                        groups[-1] = (groups[-1][0], t.end)
                    fresh = False
            tokenizer = self.kokoro.tokenizer
            sizes = [self._groups(tokenizer.phonemize(token, lang)) for token in tokens]
            for word in align(tokens, groups, sizes):
                words.append(Word(word.text, word.start + offset, word.end + offset))
            gap = np.zeros(int(0.16 * RATE), np.float32)
            audio += [samples.astype(np.float32), gap]
            offset += (len(samples) + len(gap)) / RATE
        if not audio:
            raise ValueError(f"Nothing to say in {text!r}")
        return np.concatenate(audio[:-1]), words


class CachedNarrator:
    """Remembers every spoken line on disk, so only new words need the voice model."""

    def __init__(self, folder: Path, narrator=None):
        self.folder = folder
        self._narrator = narrator
        self._lock = threading.Lock()

    def say(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, list[Word]]:
        key = hashlib.sha256(json.dumps([text, voice, round(speed, 3)]).encode()).hexdigest()[:32]
        path = self.folder / f"{key}.npz"
        with self._lock:
            if not path.is_file():
                self._narrator = self._narrator or Narrator()
                samples, words = self._narrator.say(text, voice, speed)
                self.folder.mkdir(parents=True, exist_ok=True)
                partial = path.with_suffix(".part")
                with partial.open("wb") as out:
                    np.savez(
                        out,
                        samples=(np.clip(samples, -1, 1) * 32767).astype(np.int16),
                        words=np.array([w.text for w in words]),
                        times=np.array([(w.start, w.end) for w in words]),
                    )
                partial.replace(path)
        with np.load(path) as saved:
            samples = saved["samples"].astype(np.float32) / 32767
            pairs = zip(saved["words"].tolist(), saved["times"].tolist())
            return samples, [Word(text, *times) for text, times in pairs]


def voice_names() -> list[str]:
    """English voices in the downloaded model, or none if it is not here yet."""
    path = model_dir() / MODEL_FILES[1]
    if not path.is_file():
        return []
    with np.load(path) as voices:
        return sorted(name for name in voices.files if name[0] in "ab")


def _pop(high: bool) -> np.ndarray:
    """A short synthesized message sound."""
    t = np.arange(int(0.09 * RATE)) / RATE
    pitch = (880 if high else 620) + 2400 * t
    return (0.16 * np.sin(2 * np.pi * pitch * t) * np.exp(-t * 45)).astype(np.float32)


@dataclass
class Cue:
    """One line to speak: what is shown, what is said if that differs, and how."""

    speaker: str
    text: str
    voice: str
    speed: float
    pause: float
    say: str = ""


def relabel(words: list[Word], text: str) -> list[Word]:
    """Put different written words on the timing of what was said."""
    shown = display_words(text)
    if not words or not shown:
        return []
    return align(shown, [(w.start, w.end) for w in words], [1] * len(shown))


def speak(cues: list[Cue], chat: bool, narrator) -> tuple[np.ndarray, list[Spoken]]:
    """Speak every line in order."""
    lead_in = 0.15
    parts, spoken, at = [np.zeros(int(lead_in * RATE), np.float32)], [], lead_in
    for cue in cues:
        speaker, text = cue.speaker, cue.text
        samples, words = narrator.say(cue.say or text, cue.voice, cue.speed)
        if cue.say:
            words = relabel(words, text)
        length = len(samples) / RATE
        if chat and speaker != "title":
            pop = _pop(speaker == "me")
            samples = np.concatenate([pop, samples])
            shift = len(pop) / RATE
        else:
            shift = 0.0
        spoken.append(
            Spoken(
                speaker,
                text,
                at,
                at + shift + length,
                [Word(w.text, at + shift + w.start, at + shift + w.end) for w in words],
            )
        )
        silence = np.zeros(int(cue.pause * RATE), np.float32)
        parts += [samples, silence]
        at += (len(samples) + len(silence)) / RATE
    parts.append(np.zeros(int(1.0 * RATE), np.float32))
    return np.concatenate(parts), spoken
