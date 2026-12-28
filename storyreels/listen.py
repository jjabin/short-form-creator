"""Listens to a recording: which words are said when, by whom, and where people laugh.

Everything runs on this computer. The models are fetched once, about 550 MB in total.
"""

import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

import numpy as np

from .voice import Word, fetch, model_dir

RATE = 16_000
_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
WORDS = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
TURNS = "sherpa-onnx-pyannote-segmentation-3-0"
SOUNDS = "sherpa-onnx-ced-tiny-audio-tagging-2024-04-19"
VOICES = "wespeaker_en_voxceleb_resnet34_LM.onnx"
_FOLDERS = {
    WORDS: "asr-models",
    TURNS: "speaker-segmentation-models",
    SOUNDS: "audio-tagging-models",
}
_LAUGHS = ("Laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle", "Applause",
           "Cheering", "Clapping")  # fmt: skip

# What the model writes down when it hears a laugh or a murmur.
_NOISE = re.compile(r"(?i)\W*(?:(?:ha|he|ah|oh|uh|um|h?m+)+|yeah|yes|okay|wow|no|so)\W*")

MAX_CLIP = 180.0
THREADS = 4


class ListenError(RuntimeError):
    pass


@dataclass
class Turn:
    """One line of the clip, as it was said."""

    speaker: int
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


@dataclass
class Heard:
    turns: list[Turn]
    laughs: list[tuple[float, float, float]]  # start, end, strength
    seconds: float
    high_voices: list[bool] = field(default_factory=list)  # one for each speaker


def _sherpa():
    try:
        import sherpa_onnx
    except ImportError:
        raise ListenError(
            'Animating clips needs more packages: pip install -e ".[animate]"'
        ) from None
    return sherpa_onnx


def _model(name: str) -> Path:
    folder = model_dir() / name
    if folder.exists():
        return folder
    if name == VOICES:
        # "recongition" is how the release itself is spelled.
        return fetch(f"{_RELEASES}/speaker-recongition-models/{VOICES}", folder)
    archive = fetch(f"{_RELEASES}/{_FOLDERS[name]}/{name}.tar.bz2", folder.with_suffix(".tar.bz2"))
    with tempfile.TemporaryDirectory(dir=model_dir()) as scratch:
        with tarfile.open(archive) as packed:
            packed.extractall(scratch, filter="data")
        (Path(scratch) / name).replace(folder)
    archive.unlink()
    return folder


def read(path: Path, start: float = 0.0, seconds: float | None = None) -> np.ndarray:
    """The sound of any audio or video file, as one channel."""
    command = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(path), "-vn"]
    if seconds:
        command += ["-t", f"{seconds:.3f}"]
    command += ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode or not result.stdout:
        reason = result.stderr.decode(errors="replace").strip()[:200]
        raise ListenError(f"Could not read any sound from {path.name}. {reason}".strip())
    return np.frombuffer(result.stdout, np.float32)


@lru_cache(maxsize=1)
def _recognizer():
    folder = _model(WORDS)
    parts = [str(folder / f"{name}.int8.onnx") for name in ("encoder", "decoder", "joiner")]
    return _sherpa().OfflineRecognizer.from_transducer(
        *parts, str(folder / "tokens.txt"), num_threads=THREADS, model_type="nemo_transducer"
    )


def words(samples: np.ndarray, laughter: np.ndarray, step: float = 0.5) -> list[Word]:
    """Every word with its time. Long gaps are heard again, because the model sometimes skips a
    short reply that comes right after a laugh. It also imagines words in laughter, so those
    are left out."""
    said = _transcribe(samples)
    edges = [0.0, *(edge for word in said for edge in (word.start, word.end)), len(samples) / RATE]
    for start, end in zip(edges[::2], edges[1::2]):
        if said and end - start > 1.2:
            missed = _transcribe(samples[int(start * RATE) : int(end * RATE)])
            if sum(not _NOISE.fullmatch(word.text) for word in missed) < 2:
                continue
            first, last = missed[0].start + start, missed[-1].end + start
            heard = laughter[int(first / step) : int(last / step) + 1]
            if not len(heard) or heard.max() < 0.1:
                said += [Word(w.text, w.start + start, w.end + start) for w in missed]
    return sorted(said, key=lambda word: word.start)


def _transcribe(samples: np.ndarray) -> list[Word]:
    recognizer = _recognizer()
    stream = recognizer.create_stream()
    stream.accept_waveform(RATE, samples)
    recognizer.decode_stream(stream)
    result = stream.result
    return join_tokens(result.tokens, result.timestamps, result.durations)


def join_tokens(tokens: list[str], starts: list[float], lengths: list[float]) -> list[Word]:
    """Put word pieces back together. A piece that begins with a space begins a word."""
    made: list[Word] = []
    for token, start, length in zip(tokens, starts, lengths):
        text, end = token.strip(), start + length
        if not text:
            continue
        # The model leaves out some spaces before numbers.
        begins = token[0] == " " or not made or (text[0] in "$£€" and made[-1].text[-1] in ".?!,")
        begins = begins or (text[0].isdigit() and made[-1].text[-1].isalpha())
        if begins:
            made.append(Word(text, float(start), float(end)))
        else:
            made[-1].text += text
            if re.search(r"\w", text):  # punctuation is heard in the silence after the word
                made[-1].end = float(end)
    for word, following in pairwise(made):
        word.end = min(max(word.end, word.start + 0.08), max(following.start, word.start + 0.04))
    return made


def _laughter(samples: np.ndarray, step: float = 0.5) -> np.ndarray:
    """How likely it is that people laugh or clap, for each step of the recording."""
    sherpa, folder = _sherpa(), _model(SOUNDS)
    tagger = sherpa.AudioTagging(
        sherpa.AudioTaggingConfig(
            model=sherpa.AudioTaggingModelConfig(
                ced=str(folder / "model.int8.onnx"), num_threads=THREADS
            ),
            labels=str(folder / "class_labels_indices.csv"),
            top_k=30,
        )
    )
    scores = []
    for at in range(0, max(1, len(samples) - RATE // 2), int(step * RATE)):
        stream = tagger.create_stream()
        stream.accept_waveform(RATE, samples[at : at + RATE])
        scores.append(sum(e.prob for e in tagger.compute(stream) if e.name in _LAUGHS))
    return np.array(scores, np.float32)


def find_laughs(
    said: list[Word], samples: np.ndarray, scores: np.ndarray, step: float = 0.5
) -> list[tuple[float, float, float]]:
    """Sound in the gaps between words, kept where it is laughter or as loud as it."""
    hop = RATE // 20
    level = np.array([np.sqrt((samples[i : i + hop] ** 2).mean() + 1e-12)
                      for i in range(0, len(samples), hop)])  # fmt: skip
    seconds = len(samples) / RATE
    speech = [level[int(w.start * 20) : int(w.end * 20) + 1] for w in said]
    normal = float(np.median(np.concatenate(speech))) if speech else float(level.max())
    edges = [0.0, *(edge for word in said for edge in (word.start, word.end)), seconds]
    found = []
    for start, end in zip(edges[::2], edges[1::2]):
        if end - start < 0.45:
            continue
        part = level[int(start * 20) : max(int(end * 20), int(start * 20) + 1)]
        heard = scores[int(start / step) : int(end / step) + 1]
        likely = float(heard.max()) if len(heard) else 0.0
        loud = part > normal * (0.06 if likely > 0.1 else 0.25)
        if loud.mean() < 0.25 or not (likely > 0.1 or part.max() > normal * 0.6):
            continue
        where = np.flatnonzero(loud)
        a, b = start + float(where[0]) / 20, min(end, start + float(where[-1] + 1) / 20)
        if b - a >= 0.4:
            strength = min(1.0, 0.45 + 0.35 * likely + 0.12 * (b - a))
            found.append((round(a, 3), round(b, 3), round(strength, 3)))
    return found


def _turns(samples: np.ndarray, speakers: int) -> list[tuple[float, float, int]]:
    sherpa = _sherpa()
    split = sherpa.OfflineSpeakerDiarization(
        sherpa.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(_model(TURNS) / "model.onnx")
                ),
                num_threads=THREADS,
            ),
            embedding=sherpa.SpeakerEmbeddingExtractorConfig(
                model=str(_model(VOICES)), num_threads=THREADS
            ),
            clustering=sherpa.FastClusteringConfig(num_clusters=speakers),
        )
    )
    return [(s.start, s.end, s.speaker) for s in split.process(samples).sort_by_start_time()]


def _speaker_at(word: Word, turns: list[tuple[float, float, int]]) -> int:
    middle = (word.start + word.end) / 2
    return min(turns, key=lambda t: max(t[0] - middle, middle - t[1], 0))[2]


MAX_WORDS = 16


def split_lines(said: list[Word], turns: list[tuple[float, float, int]]) -> list[Turn]:
    """Cut the words into sentences and give each one to whoever says most of it."""
    sentences: list[list[Word]] = [[]]
    for word, following in zip(said, [*said[1:], None]):
        sentences[-1].append(word)
        if following is None:
            break
        gap, length = following.start - word.end, len(sentences[-1])
        ends = re.search(r"[.?!]\W?$", word.text)
        comma = word.text.endswith((",", ";", ":"))
        if ends or gap > 0.7 or (comma and length >= MAX_WORDS // 2) or length >= 2 * MAX_WORDS:
            sentences.append([])
    lines = []
    for sentence in sentences:
        voices = [_speaker_at(word, turns) for word in sentence] if turns else [0] * len(sentence)
        lines.append(Turn(max(set(voices), key=voices.count), sentence))
    # Number the people in the order they first speak.
    order = {who: i for i, who in enumerate(dict.fromkeys(line.speaker for line in lines))}
    for line in lines:
        line.speaker = order[line.speaker]
    return lines


def high_voice(samples: np.ndarray, said: list[Word]) -> bool:
    """Whether someone's usual pitch is above 160 Hz."""
    size, low, high, pitches = RATE // 20, RATE // 320, RATE // 75, []
    for word in said:
        middle = int((word.start + word.end) / 2 * RATE)
        part = samples[max(0, middle - size) : middle + size].astype(np.float64)
        if len(part) < 2 * size or not part.any():
            continue
        part = part - part.mean()
        match = np.fft.irfft(np.abs(np.fft.rfft(part, 2 * len(part))) ** 2)[: len(part)]
        lag = low + int(match[low:high].argmax())
        if match[lag] > 0.4 * match[0]:  # otherwise it is not a clear note
            pitches.append(RATE / lag)
    return bool(pitches) and float(np.median(pitches)) > 160


def listen(path: Path, start: float, seconds: float | None, speakers: int) -> Heard:
    samples = read(path, start, min(seconds or MAX_CLIP, MAX_CLIP))
    laughter = _laughter(samples)
    said = words(samples, laughter)
    if len(said) < 4:
        raise ListenError("Hardly any English speech was heard in that part of the recording")
    laughs = find_laughs(said, samples, laughter)
    turns = _turns(samples, speakers) if speakers > 1 else []
    lines = split_lines(said, turns)
    voices = [
        high_voice(samples, [word for line in lines if line.speaker == who for word in line.words])
        for who in range(max(line.speaker for line in lines) + 1)
    ]
    return Heard(lines, laughs, len(samples) / RATE, voices)


# --- Finding the good part ------------------------------------------------------------------------


def best_windows(scores: np.ndarray, count: int, length: float, step: float = 0.5) -> list[float]:
    """Start times of the stretches with the most laughter, best first and not overlapping."""
    size = max(1, round(length / step))
    if len(scores) <= size:
        return [0.0]
    # A laugh right at the start belongs to a joke that is no longer in the clip, so the setup
    # counts for little and a big laugh near the end counts most.
    weights = 0.3 + 1.2 * np.linspace(0, 1, size) ** 2
    totals = np.convolve(scores, weights[::-1], "valid")
    chosen: list[float] = []
    while len(chosen) < count and totals.max() > 0:
        best = int(totals.argmax())
        chosen.append(best * step)
        totals[max(0, best - size + 1) : best + size] = 0
    return chosen


def find_moments(path: Path, count: int, length: float) -> list[tuple[float, float]]:
    """The funniest parts of a long recording, each cut to begin and end with whole sentences."""
    samples = read(path)
    moments = []
    laughter, step = _laughter(samples), 0.5
    for at in best_windows(laughter, count, length, step):
        first = max(0.0, at - 8)
        part = samples[int(first * RATE) : int((at + length + 6) * RATE)]
        moments.append(
            snap(
                words(part, laughter[int(first / step) :]),
                at - first,
                length,
                len(part) / RATE,
                first,
            )
        )
    return moments


def snap(
    said: list[Word], start: float, length: float, available: float, shift: float = 0.0
) -> tuple[float, float]:
    """Move a cut to the nearest beginning of a sentence, and end after the laugh."""
    openings = [b.start for a, b in pairwise(said) if a.text[-1] in ".?!"]
    openings = [w.start for w in said[:1]] + openings
    begin = min(openings, key=lambda s: abs(s - start), default=start)
    limit = min(available, begin + length + 6)
    stops = [b.start - 0.08 for a, b in pairwise(said)
             if a.text[-1] in ".?!" and begin + 5 < b.start <= limit]  # fmt: skip
    stops.append(min(available, limit))
    end = min(stops, key=lambda s: abs(s - (begin + length)))
    return round(max(0.0, begin - 0.12) + shift, 2), round(end + shift, 2)
