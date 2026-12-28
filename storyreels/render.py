"""Combines voice, background and overlays into a Reel that Instagram accepts."""

import random
import subprocess
import tempfile
from pathlib import Path

import soundfile

from . import background, overlay
from .background import FPS, H, W
from .story import Story
from .voice import RATE, Narrator, narrate

MUSIC_SUFFIXES = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}


def _music(folder: Path | None, seed: int) -> Path | None:
    if not folder:
        return None
    tracks = sorted(p for p in folder.iterdir() if p.suffix.lower() in MUSIC_SUFFIXES)
    return random.Random(seed).choice(tracks) if tracks else None


def _command(voice: Path, music: Path | None, seconds: float, output: Path) -> list[str]:
    command = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(voice),
    ]  # fmt: skip
    level = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    if music:
        command += ["-stream_loop", "-1", "-i", str(music)]
        # The music dips whenever someone is speaking.
        audio = (
            "[1:a]aresample=48000,asplit[v][key];"
            "[2:a]aresample=48000,volume=0.22[m];"
            "[m][key]sidechaincompress=threshold=0.03:ratio=6:release=400[d];"
            f"[v][d]amix=inputs=2:duration=first:normalize=0,{level}[a]"
        )
    else:
        audio = f"[1:a]{level}[a]"
    return command + [
        "-filter_complex", f"[0:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[vid];{audio}",
        "-map", "[vid]", "-map", "[a]", "-t", f"{seconds:.3f}",
        # Instagram wants H.264 with closed GOPs, AAC, the index first and no edit lists.
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-profile:v", "high",
        "-g", str(FPS * 2), "-flags", "+cgop", "-bf", "0",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2",
        "-movflags", "+faststart", "-use_editlist", "0", str(output),
    ]  # fmt: skip


def render(story: Story, account, output: Path, narrator: Narrator, seed: int) -> float:
    """Render a story to `output`. Returns its length in seconds."""
    account = account.dressed(story.style)
    samples, spoken = narrate(story, account, narrator)
    seconds = len(samples) / RATE
    layers = overlay.build(story, account, spoken)
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.stem}.part.mp4")

    with tempfile.TemporaryDirectory() as folder:
        voice = Path(folder) / "voice.wav"
        soundfile.write(voice, samples, RATE)
        command = _command(voice, _music(account.music, seed), seconds, partial)
        frames = background.frames(account, seed)
        encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
        try:
            for index in range(round(seconds * FPS)):
                frame = next(frames)
                for layer in layers:
                    layer.draw(frame, index / FPS)
                encoder.stdin.write(frame.tobytes())
        except BrokenPipeError:
            pass  # ffmpeg stopped early; its exit code is reported below
        finally:
            frames.close()
            try:
                encoder.stdin.close()
            except BrokenPipeError:
                pass
            code = encoder.wait()
    if code:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed with exit code {code}")
    partial.replace(output)
    return seconds
