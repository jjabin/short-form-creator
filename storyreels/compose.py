"""Turns an editable video into sound and frames.

The editor's preview and the exported file both come from here, so what you see is what is posted.
"""

import subprocess
import tempfile
from collections.abc import Callable
from functools import lru_cache
from math import exp
from pathlib import Path

import cv2
import numpy as np
import soundfile
from PIL import Image, ImageOps

from . import background, overlay, sounds
from .background import FPS, H, W
from .edit import IMAGE_SUFFIXES, Library, to_rgb
from .scenes import SCENES
from .voice import RATE, Cue, Spoken, speak


class Timeline:
    """The spoken lines with their times, and where every item falls."""

    def __init__(self, project: dict, narrator):
        voices = project["voices"]
        cues = [
            Cue(
                speaker=line["speaker"],
                text=line["text"],
                voice=line["voice"]
                or (voices["them"] if line["speaker"] == "them" else voices["narrator"]),
                speed=line["speed"] or project["speed"],
                pause=line["pause"],
                say=line["say"],
            )
            for line in project["lines"]
        ]
        self.samples, self.spoken = speak(cues, project["format"] == "chat", narrator)
        self.seconds = len(self.samples) / RATE
        self.starts = {
            line["id"]: spoken.start for line, spoken in zip(project["lines"], self.spoken)
        }

    def span(self, item: dict) -> tuple[float, float]:
        start = min(max(0.0, self.starts[item["line"]] + item["offset"]), self.seconds)
        start = round(start * FPS) / FPS  # on a frame, so nothing shows up one frame late
        return start, min(start + item["length"], self.seconds)


# --- Sound --------------------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _decode(path: Path, _modified: float) -> np.ndarray:
    command = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1"]
    result = subprocess.run([*command, "-ar", str(RATE), "-"], capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Could not read the sound {path.name}")
    return np.frombuffer(result.stdout, np.float32)


def _effects(project: dict, timeline: Timeline, library: Library) -> np.ndarray:
    track = np.zeros(len(timeline.samples), np.float32)
    for item in project["items"]:
        if item["kind"] != "sound":
            continue
        if item["sound"] in sounds.SOUNDS:
            sound = sounds.make(item["sound"])
        else:
            path = library.path(item["sound"])
            sound = _decode(path, path.stat().st_mtime)
        start, end = timeline.span(item)
        at = int(start * RATE)
        sound = sound[: min(int((end - start) * RATE), len(track) - at)]
        track[at : at + len(sound)] += sound * item["volume"]
    return track


def mix(project: dict, timeline: Timeline, library: Library, output: Path) -> None:
    """Voice, effects and music at Instagram's loudness, as a WAV file."""
    with tempfile.TemporaryDirectory() as folder:
        voice, effects = Path(folder) / "voice.wav", Path(folder) / "effects.wav"
        volume = project["sound"]["voice_volume"]
        soundfile.write(voice, np.clip(timeline.samples * volume, -1, 1), RATE)
        soundfile.write(effects, np.clip(_effects(project, timeline, library), -1, 1), RATE)
        command = ["ffmpeg", "-y", "-v", "error", "-i", str(voice), "-i", str(effects)]
        filters = "[1:a]aresample=48000[fx];"
        if project["sound"]["music"]:
            music = library.path(project["sound"]["music"])
            command += ["-stream_loop", "-1", "-i", str(music)]
            # The music dips whenever someone is speaking.
            filters += (
                "[0:a]aresample=48000,asplit[v][key];"
                f"[2:a]aresample=48000,volume={project['sound']['music_volume']}[m];"
                "[m][key]sidechaincompress=threshold=0.03:ratio=6:release=400[d];"
                "[v][fx][d]amix=inputs=3:duration=first:normalize=0"
            )
        else:
            filters += "[0:a]aresample=48000[v];[v][fx]amix=inputs=2:duration=first:normalize=0"
        filters += ",loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"
        command += [
            "-filter_complex", filters, "-map", "[a]", "-t", f"{timeline.seconds:.3f}",
            "-ac", "2", "-c:a", "pcm_s16le", str(output),
        ]  # fmt: skip
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f"The sound could not be mixed: {result.stderr.strip()[:300]}")


# --- Picture ------------------------------------------------------------------------------------


class Media:
    """A picture or clip placed over the background, in a box or filling the frame."""

    def __init__(self, item: dict, path: Path, start: float, end: float):
        self.start, self.end, self.full = start, end, item["full"]
        self.clip = self.image = None
        still = path.suffix.lower() in IMAGE_SUFFIXES
        if still:
            with Image.open(path) as opened:
                picture = ImageOps.exif_transpose(opened).convert("RGBA")
            width, height = picture.size
        else:
            stream = background.probe(path)["streams"][0]
            width, height = stream["width"], stream["height"]
        if self.full:
            self.size = (W, H)
        else:
            shown = item["width"] // 2 * 2
            self.size = (shown, min(max(2, round(shown * height / width / 2) * 2), 2 * H))
        self.x, self.y = item["x"] - self.size[0] // 2, item["y"] - self.size[1] // 2
        if still:
            fitted = ImageOps.fit(picture, self.size, Image.Resampling.LANCZOS)
            self.image = np.asarray(fitted)
        else:
            self.clip = background.Clip(path, *self.size, loop=False)

    def draw(self, frame: np.ndarray, t: float) -> None:
        if not self.start <= t < self.end:
            return
        if self.clip:
            picture = self.clip.at(round((t - self.start) * FPS))
            if self.full:
                frame[:] = picture
                return
            picture = np.dstack([picture, np.full(picture.shape[:2], 255, np.uint8)])
        else:
            picture = self.image
        if self.full:
            overlay.blend(frame, picture, 0, 0)
        else:
            overlay.blend(frame, picture, self.x, self.y)

    def close(self) -> None:
        if self.clip:
            self.clip.close()


class Picture:
    """Draws any frame of a video."""

    def __init__(self, project: dict, timeline: Timeline, library: Library):
        look = project["look"]
        self.look, self.timeline = look, timeline
        if look["background"] in SCENES:
            self.source = SCENES[look["background"]](look["palette"], look["seed"])
        else:
            self.source = background.Clip(library.path(look["background"]))
        self.beats = [spoken.start for spoken in timeline.spoken[1:]]

        colors = background.PALETTES[look["palette"]][2]
        behind, front = [], []
        self.boxes: dict[str, tuple[int, int]] = {}  # drawn size of each item placed by hand
        for item in project["items"]:
            span = timeline.span(item)
            if item["kind"] == "media":
                media = Media(item, library.path(item["file"]), *span)
                (behind if item["full"] else front).append(media)
                self.boxes[item["id"]] = media.size
            elif item["kind"] == "text":
                place = (item["x"], item["y"], item["size"], to_rgb(item["color"]), item["box"])
                sticker = overlay.Sticker(item["text"], *span, *place)
                front.append(sticker)
                self.boxes[item["id"]] = sticker.image.shape[1::-1]
        self.media = [layer for layer in behind + front if isinstance(layer, Media)]
        self.layers = [*behind, *self._words(project, timeline.spoken, colors), *front]
        if look["progress"]:
            color = project["captions"]["color"]
            fill = to_rgb(color) if color else colors[2]
            self.layers.append(overlay.Progress(timeline.seconds, fill))

    @staticmethod
    def _words(project: dict, spoken: list[Spoken], colors: list) -> list:
        layers, style = [], project["captions"]
        card = project["card"]
        if project["format"] == "chat":
            layers.append(overlay.Chat(project["contact"], spoken, colors[0]))
        elif style["show"]:
            layers.append(
                overlay.Captions(
                    spoken[1:] if card["show"] else spoken,
                    to_rgb(style["color"]) if style["color"] else colors[2],
                    style["y"],
                    style["size"],
                    style["words"],
                    style["upper"],
                )
            )
        if card["show"]:
            layers.append(overlay.HookCard(spoken[0], project["handle"], colors[0], card["y"]))
        return layers

    def _zoom(self, frame: np.ndarray, t: float) -> np.ndarray:
        """Push in on the background as each line starts, then ease back."""
        since = min((t - beat for beat in self.beats if beat <= t), default=None)
        if since is None or not self.look["zoom"]:
            return frame
        scale = 1 + self.look["zoom"] * min(1, since / 0.1) * exp(-max(0, since - 0.1) / 0.45)
        if scale < 1.002:
            return frame
        matrix = np.float32([[scale, 0, W / 2 * (1 - scale)], [0, scale, H / 2 * (1 - scale)]])
        return cv2.warpAffine(frame, matrix, (W, H), flags=cv2.INTER_LINEAR)

    def at(self, index: int) -> np.ndarray:
        t = index / FPS
        frame = self._zoom(self.source.at(index), t)
        if self.look["dim"]:
            frame = cv2.convertScaleAbs(frame, alpha=1 - self.look["dim"])
        for layer in self.layers:
            layer.draw(frame, t)
        return frame

    def close(self) -> None:
        self.source.close()
        for media in self.media:
            media.close()


# --- Export -------------------------------------------------------------------------------------


def _encoder(sound: Path, seconds: float, output: Path) -> list[str]:
    return [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(sound),
        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-map", "0:v", "-map", "1:a", "-t", f"{seconds:.3f}",
        # Instagram wants H.264 with closed GOPs, AAC, the index first and no edit lists.
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-profile:v", "high",
        "-g", str(FPS * 2), "-flags", "+cgop", "-bf", "0",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2",
        "-movflags", "+faststart", "-use_editlist", "0", str(output),
    ]  # fmt: skip


def export(
    project: dict,
    library: Library,
    output: Path,
    narrator,
    progress: Callable[[float], None] = lambda done: None,
) -> float:
    """Write the finished video to `output`. Returns its length in seconds."""
    timeline = Timeline(project, narrator)
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.stem}.part.mp4")
    total = round(timeline.seconds * FPS)
    with tempfile.TemporaryDirectory() as folder:
        sound = Path(folder) / "sound.wav"
        mix(project, timeline, library, sound)
        picture = Picture(project, timeline, library)
        command = _encoder(sound, timeline.seconds, partial)
        encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
        try:
            for index in range(total):
                encoder.stdin.write(picture.at(index).tobytes())
                if index % FPS == 0:
                    progress(index / total)
        except BrokenPipeError:
            pass  # ffmpeg stopped early; its exit code is reported below
        except BaseException:
            encoder.kill()
            raise
        finally:
            picture.close()
            try:
                encoder.stdin.close()
            except BrokenPipeError:
                pass
            code = encoder.wait()
            if code:
                partial.unlink(missing_ok=True)
    if code:
        raise RuntimeError(f"ffmpeg failed with exit code {code}")
    partial.replace(output)
    progress(1.0)
    return timeline.seconds
