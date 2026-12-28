"""Everything drawn over the background: hook card, captions and the chat window."""

import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .background import FPS, W
from .voice import Spoken, Word

FONTS = Path(__file__).parent / "fonts"
# Instagram covers the top, the bottom third and the right edge with its own buttons and text,
# so everything that must be read stays between these lines.
SAFE_TOP, SAFE_BOTTOM = 270, 1250
CAPTION_Y = 620


@lru_cache(maxsize=64)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Poppins-{weight}.ttf"), size)


def wrap(text: str, face: ImageFont.FreeTypeFont, width: float) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and face.getlength(joined) <= width:
            lines[-1] = joined
        else:
            lines.append(word)
    return lines


def blend(frame: np.ndarray, image: np.ndarray, x: int, y: int, opacity: float = 1.0) -> None:
    """Draw an RGBA image onto the frame in place, clipped to its edges."""
    left, top = max(x, 0), max(y, 0)
    right = min(x + image.shape[1], frame.shape[1])
    bottom = min(y + image.shape[0], frame.shape[0])
    if left >= right or top >= bottom or opacity <= 0:
        return
    patch = image[top - y : bottom - y, left - x : right - x].astype(np.uint16)
    alpha = (patch[..., 3:] * int(opacity * 256)) >> 8
    area = frame[top:bottom, left:right]
    area[:] = ((patch[..., :3] * alpha + area * (255 - alpha) + 127) // 255).astype(np.uint8)


def ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def _scaled(image: np.ndarray, scale: float) -> np.ndarray:
    if scale >= 0.999:
        return image
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


# --- Captions ---------------------------------------------------------------------------------


def group_words(words: list[Word], max_words: int = 3, max_chars: int = 16) -> list[list[Word]]:
    """Cut a line into the few words shown at a time, breaking after punctuation."""
    groups: list[list[Word]] = []
    for word in words:
        group = groups[-1] if groups else None
        if (
            group is None
            or len(group) >= max_words
            or len(" ".join(w.text for w in [*group, word])) > max_chars
            or re.search(r"[.,!?;:…]\"?$", group[-1].text)
        ):
            groups.append([word])
        else:
            group.append(word)
    return groups


@lru_cache(maxsize=48)
def caption_image(
    words: tuple[str, ...], active: int, color: tuple[int, int, int], size: int = 104
) -> np.ndarray:
    stroke, pad = max(4, round(size * 0.106)), 24
    text = " ".join(words)
    while font("ExtraBold", size).getlength(text) > W - 150 and size > 40:
        size -= 4
    face = font("ExtraBold", size)
    width, height = int(face.getlength(text)) + 2 * pad, int(size * 1.6)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Outlines first, so no word's outline covers its neighbour.
    for outline in (True, False):
        x = float(pad)
        for i, word in enumerate(words):
            fill = color if i == active else (255, 255, 255)
            if outline:
                black = (8, 8, 12, 255)
                draw.text(
                    (x, height / 2), word, black, face, "lm", stroke_width=stroke, stroke_fill=black
                )
            else:
                draw.text((x, height / 2), word, (*fill, 255), face, "lm")
            x += face.getlength(word + " ")
    return np.asarray(image)


class Captions:
    """A few words at a time, with the spoken one highlighted."""

    def __init__(
        self,
        spoken: list[Spoken],
        color: tuple[int, int, int],
        y: int = CAPTION_Y,
        size: int = 104,
        words: int = 3,
        upper: bool = False,
    ):
        self.y, self.color, self.size = y, color, size
        self.events = []  # start, end, the words, which one is spoken
        # Smaller letters and larger groups leave room for more characters.
        chars = max(16, round(16 * words / 3 * 104 / size))
        groups = [group for line in spoken for group in group_words(line.words, words, chars)]
        for g, group in enumerate(groups):
            texts = tuple(w.text.upper() if upper else w.text for w in group)
            upcoming = groups[g + 1][0].start if g + 1 < len(groups) else group[-1].end + 0.6
            for i, word in enumerate(group):
                end = group[i + 1].start if i + 1 < len(group) else min(upcoming, word.end + 0.6)
                self.events.append((word.start, end, texts, i))

    def draw(self, frame: np.ndarray, t: float) -> None:
        for start, end, texts, active in self.events:
            if start <= t < end:
                grow = ease_out((t - start) * FPS / 4) if active == 0 else 1.0
                image = caption_image(texts, active, self.color, self.size)
                image = _scaled(image, 0.82 + 0.18 * grow)
                h, w = image.shape[:2]
                blend(frame, image, (W - w) // 2, self.y - h // 2)
                return


# --- Hook card --------------------------------------------------------------------------------


def _avatar(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, letter: str, color) -> None:
    draw.ellipse((x, y, x + size, y + size), fill=color)
    draw.text(
        (x + size / 2, y + size / 2), letter, (255, 255, 255), font("SemiBold", size // 2), "mm"
    )


def _smooth(size: tuple[int, int], paint) -> np.ndarray:
    """Draw at double size and shrink, because Pillow's shapes have jagged edges."""
    image = Image.new("RGBA", (size[0] * 2, size[1] * 2), (0, 0, 0, 0))
    paint(ImageDraw.Draw(image))
    return cv2.resize(np.asarray(image), size, interpolation=cv2.INTER_AREA)


def hook_card(title: str, handle: str, color: tuple[int, int, int]) -> np.ndarray:
    width, pad = 900, 48
    size = 66
    while len(wrap(title, font("SemiBold", size), width - 2 * pad)) > 5:
        size -= 4
    face, step = font("SemiBold", size), round(size * 1.28)
    lines = wrap(title, face, width - 2 * pad)
    top = pad + 84 + 30
    height = top + step * len(lines) + pad - 10
    letter = (re.sub(r"\W", "", handle) or "S")[0].upper()

    def panel(draw):
        draw.rounded_rectangle((0, 0, width * 2 - 1, height * 2 - 1), 80, (255, 255, 255, 255))
        _avatar(draw, pad * 2, pad * 2, 168, letter, color)

    image = Image.fromarray(_smooth((width, height), panel))
    draw = ImageDraw.Draw(image)
    draw.text((pad + 106, pad + 42), handle, (70, 72, 84), font("Medium", 38), "lm")
    for i, line in enumerate(lines):
        draw.text((pad, top + step * i + step / 2), line, (16, 17, 24), face, "lm")
    return np.asarray(image)


class HookCard:
    """The title, shown as a post while it is read out."""

    def __init__(self, title: Spoken, handle: str, color, y: int = CAPTION_Y):
        self.image = hook_card(title.text, handle, color)
        self.y = y
        self.end = title.end + 0.25

    def draw(self, frame: np.ndarray, t: float) -> None:
        if t >= self.end:
            return
        # The first frame is also the cover, so the card is there from the start.
        opacity = min(1.0, (self.end - t) / 0.15)
        h, w = self.image.shape[:2]
        blend(frame, self.image, (W - w) // 2, self.y - h // 2, opacity)


# --- Things placed by hand in the editor ------------------------------------------------------


class Sticker:
    """A piece of text that pops in, plain with an outline or on a colored label."""

    def __init__(self, text: str, start: float, end: float, x: int, y: int, size: int, color, box):
        self.start, self.end, self.x, self.y = start, end, x, y
        self.image = self._image(text, size, color, box)

    @staticmethod
    def _image(text: str, size: int, color, box: bool) -> np.ndarray:
        face, step = font("ExtraBold", size), round(size * 1.22)
        lines = wrap(text, face, W - 140)
        pad = round(size * 0.45)
        width = int(max(face.getlength(line) for line in lines)) + 2 * pad
        height = step * len(lines) + 2 * round(pad * 0.6)
        bright = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2] > 140
        ink = (color if not box else (14, 14, 20) if bright else (255, 255, 255)) + (255,)

        def panel(draw):
            if box:
                corners = (0, 0, width * 2 - 1, height * 2 - 1)
                draw.rounded_rectangle(corners, round(size * 0.7), (*color, 255))

        image = Image.fromarray(_smooth((width, height), panel))
        draw = ImageDraw.Draw(image)
        outline = {} if box else {"stroke_width": max(3, size // 10), "stroke_fill": (8, 8, 12)}
        for i, line in enumerate(lines):
            at = (width / 2, height / 2 + step * (i - (len(lines) - 1) / 2))
            draw.text(at, line, ink, face, "mm", **outline)
        return np.asarray(image)

    def draw(self, frame: np.ndarray, t: float) -> None:
        if self.start <= t < self.end:
            image = _scaled(self.image, 0.7 + 0.3 * ease_out((t - self.start) * FPS / 5))
            h, w = image.shape[:2]
            blend(frame, image, self.x - w // 2, self.y - h // 2, min(1, (self.end - t) / 0.12))


class Credit:
    """Whose recording it is, small and always there."""

    def __init__(self, text: str):
        face, pad = font("SemiBold", 32), 20
        width = int(face.getlength(text)) + 2 * pad
        image = Image.new("RGBA", (width, 56), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        shadow = {"stroke_width": 4, "stroke_fill": (8, 8, 12, 255)}
        draw.text((width / 2, 28), text, (255, 255, 255, 255), face, "mm", **shadow)
        self.image = np.asarray(image)

    def draw(self, frame: np.ndarray, _t: float) -> None:
        height, width = self.image.shape[:2]
        blend(frame, self.image, (W - width) // 2, SAFE_BOTTOM + 14 - height // 2, 0.9)


class Progress:
    """A thin bar along the top that fills as the story plays."""

    HEIGHT = 10

    def __init__(self, seconds: float, color: tuple[int, int, int]):
        self.seconds, self.color = seconds, color

    def draw(self, frame: np.ndarray, t: float) -> None:
        bar = frame[: self.HEIGHT]
        bar[:] = bar // 3
        bar[:, : round(W * min(t / self.seconds, 1))] = self.color


# --- Chat window ------------------------------------------------------------------------------


class Chat:
    """A message thread that fills up as each message is spoken."""

    X, WIDTH = 70, 940
    HEADER = 150
    GAP, PAD = 16, 32
    HEIGHT = SAFE_BOTTOM - SAFE_TOP

    def __init__(self, contact: str, spoken: list[Spoken], color: tuple[int, int, int]):
        self.messages = [line for line in spoken if line.speaker != "title"]
        self.color = color
        self.bubbles = [self._bubble(line) for line in self.messages]
        self.tops, y = [], self.PAD
        for i, bubble in enumerate(self.bubbles):
            self.tops.append(y)
            following = self.messages[i + 1].speaker if i + 1 < len(self.messages) else None
            same = following == self.messages[i].speaker
            y += bubble.shape[0] + (self.GAP // 2 if same else self.GAP + 8)
        self.window = self._window(contact)
        self.body = self.HEIGHT - self.HEADER
        self.opens = spoken[0].end + 0.1  # the hook card has the screen to itself until then
        self.settled: tuple[int, np.ndarray] | None = None

    def _bubble(self, line: Spoken) -> np.ndarray:
        face, step, pad = font("Medium", 45), 58, 30
        lines = wrap(line.text, face, self.WIDTH * 0.68)
        width = int(max(face.getlength(text) for text in lines)) + 2 * pad
        height = step * len(lines) + 34
        mine = line.speaker == "me"
        fill = tuple(int(c * 0.82) for c in self.color) if mine else (52, 53, 64)
        # Dark text on bright palettes, white on the rest.
        bright = 0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2] > 140
        ink = (14, 14, 20) if mine and bright else (255, 255, 255)

        def panel(draw):
            draw.rounded_rectangle((0, 0, width * 2 - 1, height * 2 - 1), 72, (*fill, 255))

        image = Image.fromarray(_smooth((width, height), panel))
        draw = ImageDraw.Draw(image)
        for i, text in enumerate(lines):
            draw.text((pad, 17 + step * i + step / 2), text, ink, face, "lm")
        return np.asarray(image)

    def _window(self, contact: str) -> np.ndarray:
        def panel(draw):
            size = (self.WIDTH * 2 - 1, self.HEIGHT * 2 - 1)
            draw.rounded_rectangle((0, 0, *size), 88, (20, 21, 28, 255))
            draw.rectangle((0, self.HEADER * 2 - 3, size[0], self.HEADER * 2), (54, 56, 68, 255))
            _avatar(draw, 72, 54, 192, contact[0].upper(), (110, 114, 134))

        image = Image.fromarray(_smooth((self.WIDTH, self.HEIGHT), panel))
        draw = ImageDraw.Draw(image)
        draw.text((156, self.HEADER / 2), contact[:24], (255, 255, 255), font("SemiBold", 46), "lm")
        return np.asarray(image)

    def draw(self, frame: np.ndarray, t: float) -> None:
        if t < self.opens:
            return
        blend(
            frame,
            self._at(t),
            self.X,
            SAFE_TOP,
            (t - self.opens) / 0.15 if t < self.opens + 0.15 else 1.0,
        )

    def _at(self, t: float) -> np.ndarray:
        """The window at time t. Between messages nothing moves, so that image is reused."""
        shown = [i for i, line in enumerate(self.messages) if line.start <= t]
        last = shown[-1] if shown else -1
        enter = ease_out((t - self.messages[last].start) / 0.2) if shown else 1.0
        if enter == 1.0 and self.settled and self.settled[0] == last:
            return self.settled[1]
        window = self.window[..., :3].copy()
        if shown:

            def scroll(i: int) -> float:
                bottom = self.tops[i] + self.bubbles[i].shape[0] + self.PAD
                return max(0, bottom - self.body)

            before = scroll(last - 1) if last else 0
            offset = before + (scroll(last) - before) * enter
            body = window[self.HEADER :]
            for i in shown:
                bubble, fresh = self.bubbles[i], i == last
                y = round(self.tops[i] - offset + (1 - enter) * 40 * fresh)
                if y + bubble.shape[0] < 0:
                    continue
                mine = self.messages[i].speaker == "me"
                x = self.WIDTH - self.PAD - bubble.shape[1] if mine else self.PAD
                blend(body, bubble, x, y, enter if fresh else 1.0)
        image = np.dstack([window, self.window[..., 3]])
        if enter == 1.0:
            self.settled = (last, image)
        return image
