"""Local text to speech with Kokoro, plus the time each word is spoken."""

import os
import re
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


def download_models() -> list[Path]:
    """Fetch the voice model on first use (about 340 MB)."""
    paths = []
    for name in MODEL_FILES:
        path = model_dir() / name
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".part")
            print(f"Downloading {name}...")
            with httpx.stream("GET", f"{MODEL_URL}/{name}", follow_redirects=True, timeout=60) as r:
                r.raise_for_status()
                with partial.open("wb") as out:
                    for chunk in r.iter_bytes(1 << 20):
                        out.write(chunk)
            partial.replace(path)
        paths.append(path)
    return paths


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


def _pop(high: bool) -> np.ndarray:
    """A short synthesized message sound."""
    t = np.arange(int(0.09 * RATE)) / RATE
    pitch = (880 if high else 620) + 2400 * t
    return (0.16 * np.sin(2 * np.pi * pitch * t) * np.exp(-t * 45)).astype(np.float32)


def narrate(story, account, narrator: Narrator) -> tuple[np.ndarray, list[Spoken]]:
    """Speak the title and every line in order."""
    chat = story.format == "chat"
    voices = {"narrator": account.voice, "me": account.voice, "them": account.second_voice}
    script = [("title", story.title)] + [(line.speaker, line.text) for line in story.lines]

    lead_in = 0.15
    parts, spoken, at = [np.zeros(int(lead_in * RATE), np.float32)], [], lead_in
    for speaker, text in script:
        samples, words = narrator.say(text, voices.get(speaker, account.voice), account.speed)
        gap = 0.4 if speaker == "title" else 0.2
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
        silence = np.zeros(int(gap * RATE), np.float32)
        parts += [samples, silence]
        at += (len(samples) + len(silence)) / RATE
    parts.append(np.zeros(int(1.0 * RATE), np.float32))
    return np.concatenate(parts), spoken
