"""The cartoon people and creatures: how each one is drawn for a given pose.

A figure is drawn around the middle of its head, in units where a head is about 200 wide. The caller
moves and scales the canvas. Nothing here knows about time; `Pose` holds everything that moves.
"""

import math
import random
from dataclasses import dataclass
from functools import lru_cache

import skia

from .looks import HAIR_COLORS, SKINS, TOPS
from .overlay import FONTS

INK = 0xFF1D1722
WHITE = 0xFFFFFFFF
LINE = 7.0


@dataclass
class Pose:
    open: float = 0.0  # mouth, 0 to 1
    wide: float = 0.3  # mouth, -1 is a small round one and 1 a broad one
    teeth: bool = False
    blink: float = 0.0
    look: tuple[float, float] = (0.0, 0.0)  # where the eyes and face turn, -1 to 1
    brow: float = 0.0
    tilt: float = 0.0  # degrees
    bob: float = 0.0
    laugh: float = 0.0
    mood: str = "neutral"
    left: tuple[float, float] | None = None  # hands, or None for hanging down
    right: tuple[float, float] | None = None
    prop: str = ""
    headphones: bool = False
    seated: bool = False  # nothing below the waist is visible


def rgb(color: str | int) -> int:
    return color if isinstance(color, int) else 0xFF000000 | int(color[1:], 16)


def mix(color: str | int, other: str | int, amount: float) -> int:
    a, b = rgb(color), rgb(other)
    parts = [(a >> s & 255) * (1 - amount) + (b >> s & 255) * amount for s in (16, 8, 0)]
    return 0xFF000000 | round(parts[0]) << 16 | round(parts[1]) << 8 | round(parts[2])


def dark(color: str | int, amount: float = 0.22) -> int:
    return mix(color, "#1a0f2e", amount)


def light(color: str | int, amount: float = 0.25) -> int:
    return mix(color, "#fff6e0", amount)


def fill(color: str | int, alpha: float = 1.0) -> skia.Paint:
    return skia.Paint(AntiAlias=True, Color=rgb(color), Alphaf=alpha)


def stroke(color: str | int = INK, width: float = LINE, alpha: float = 1.0) -> skia.Paint:
    return skia.Paint(
        AntiAlias=True, Color=rgb(color), Alphaf=alpha, Style=skia.Paint.kStroke_Style,
        StrokeWidth=width, StrokeCap=skia.Paint.kRound_Cap, StrokeJoin=skia.Paint.kRound_Join,
    )  # fmt: skip


def path(*steps) -> skia.Path:
    """("M", x, y), ("L", x, y), ("Q", ...), ("C", ...) and ("Z",), as in SVG."""
    made = skia.PathBuilder()
    calls = {"M": made.moveTo, "L": made.lineTo, "Q": made.quadTo, "C": made.cubicTo}
    for name, *numbers in steps:
        if name == "Z":
            made.close()
        else:
            calls[name](*numbers)
    return made.detach()


def oval(x: float, y: float, rx: float, ry: float) -> skia.Rect:
    return skia.Rect.MakeLTRB(x - rx, y - ry, x + rx, y + ry)


def box(x: float, y: float, width: float, height: float) -> skia.Rect:
    return skia.Rect.MakeXYWH(x, y, width, height)


def shape(canvas, outline, color, line: float = LINE, shade=None) -> None:
    """Fill, an optional shadow kept inside the shape, then ink."""
    if isinstance(outline, skia.Rect):
        builder = skia.PathBuilder()
        builder.addOval(outline)
        outline = builder.detach()
    canvas.drawPath(outline, fill(color))
    if shade is not None:
        canvas.save()
        canvas.clipPath(outline, doAntiAlias=True)
        shade()
        canvas.restore()
    if line:
        canvas.drawPath(outline, stroke(width=line))


def panel(canvas, rect: skia.Rect, radius: float, color, line: float = LINE) -> None:
    canvas.drawRoundRect(rect, radius, radius, fill(color))
    if line:
        canvas.drawRoundRect(rect, radius, radius, stroke(width=line))


# --- Looks --------------------------------------------------------------------------------------


def new_look(seed: int, high_voice: bool | None = None) -> dict:
    """A person made up from a number. A high or low voice only steers the hair and beard."""
    rng = random.Random(seed)
    long_hair = rng.random() < 0.45
    if high_voice is not None:
        long_hair = high_voice
    hair = rng.choice(("long", "bun", "bob", "curly") if long_hair else
                      ("short", "swoop", "buzz", "curly", "bald", "cap"))  # fmt: skip
    beard = "none" if long_hair else rng.choice(("none", "none", "stubble", "full", "moustache"))
    skin = rng.choice(SKINS)
    return {
        "skin": skin,
        "hair": hair,
        "hair_color": rng.choice(HAIR_COLORS[:2] if skin in SKINS[3:] else HAIR_COLORS),
        "beard": beard,
        "glasses": rng.choice(("none", "none", "round", "square")),
        "top": rng.choice(("tee", "hoodie", "jacket", "shirt")),
        "top_color": rng.choice(TOPS),
        "build": rng.choice(("slim", "average", "large")),
    }


def new_cast(seed: int, high_voices: list[bool]) -> list[dict]:
    """People who are easy to tell apart."""
    cast: list[dict] = []
    for high in high_voices:
        for _ in range(200):
            seed += 1
            look = new_look(seed, high)
            if all(
                look[key] != other[key] for other in cast for key in ("hair", "top_color", "top")
            ):
                break
        cast.append(look)
    return cast


# --- Faces --------------------------------------------------------------------------------------


def _eyes(canvas, pose: Pose, skin, gap: float = 40, size: float = 27, y: float = -8) -> None:
    look_x, look_y = pose.look
    mood = pose.mood
    if pose.laugh > 0.45 or (mood == "happy" and pose.blink > 0.5):
        for side in (-1, 1):
            x = side * gap
            arch = path(("M", x - 22, y + 8), ("Q", x, y - 24, x + 22, y + 8))
            canvas.drawPath(arch, stroke(width=8))
        return
    grow = 1.22 if mood == "shocked" else 1.0
    lid = {"tired": 0.46, "smug": 0.38, "angry": 0.2, "sad": 0.2}.get(mood, 0.06)
    lid = max(lid, pose.blink)
    for side in (-1, 1):
        x = side * gap
        eye = oval(x, y, size * grow, size * 1.16 * grow)

        def inside(x=x, side=side):
            pupil = 9.5 if mood == "shocked" else 12.5
            px, py = x + look_x * 11, y + look_y * 11 + 2
            canvas.drawCircle(px, py, pupil, fill(INK))
            canvas.drawCircle(px + 4, py - 5, 3.8, fill(WHITE))
            top = y - size * 1.2 * grow
            drop = lid * size * 2.4 * grow
            if mood != "shocked" or pose.blink > 0.1:
                slope = {"angry": 9, "sad": -9}.get(mood, 0) * side
                cover = path(("M", x - 40, top - 30), ("L", x + 40, top - 30),
                             ("L", x + 40, top + drop - slope), ("L", x - 40, top + drop + slope),
                             ("Z",))  # fmt: skip
                canvas.drawPath(cover, fill(dark(skin, 0.1)))
                canvas.drawLine(x - 40, top + drop + slope, x + 40, top + drop - slope,
                                stroke(width=6))  # fmt: skip

        shape(canvas, eye, WHITE, 6, inside)


def _brows(canvas, pose: Pose, color, gap: float = 40, y: float = -52) -> None:
    tilt = {"angry": 13, "sad": -11, "shocked": -4, "smug": 0}.get(pose.mood, -2)
    lift = pose.brow * 12 + {"shocked": 16, "angry": -9}.get(pose.mood, 0)
    if pose.laugh > 0.45:
        lift += 10
    for side in (-1, 1):
        x, up = side * gap, lift
        if pose.mood == "smug" and side == 1:
            up += 15
        inner, outer = x - side * 23, x + side * 25
        arch = path(("M", inner, y - up + tilt), ("Q", x, y - up - 11, outer, y - up - tilt * 0.5))
        canvas.drawPath(arch, stroke(color, 12))


def _mouth(canvas, pose: Pose, y: float = 52, size: float = 1.0) -> None:
    curve = {"happy": 13, "smug": 9, "sad": -13, "angry": -9, "tired": -4, "shocked": 0}
    bend = curve.get(pose.mood, 5)
    if pose.laugh > 0.35:
        half, drop = 45 * size, (26 + 34 * pose.laugh) * size
        shut = path(("M", -half, y - 12), ("Q", 0, y - 2, half, y - 12),
                    ("C", half, y + drop, -half, y + drop, -half, y - 12), ("Z",))  # fmt: skip
    elif pose.open < 0.07:
        half = (27 + 9 * pose.wide) * size
        shift = 9 if pose.mood == "smug" else 0
        line = path(("M", -half + shift, y - bend * 0.4),
                    ("Q", shift, y + bend, half + shift, y - bend * 0.4 - shift * 0.6))  # fmt: skip
        if pose.mood == "shocked":
            shape(canvas, oval(0, y + 4, 12 * size, 15 * size), 0xFF5C1A2C, 6)
        else:
            canvas.drawPath(line, stroke(width=8))
        return
    else:
        half = (29 + 15 * pose.wide) * size
        drop = (7 + 37 * pose.open) * size
        lift = min(drop * 0.55, 15) * (1 if pose.wide < 0 else 0.45)
        corner = y - bend * 0.35
        shut = path(("M", -half, corner), ("Q", 0, y - lift * 1.6 - 2, half, corner),
                    ("C", half * 0.95, y + drop * 1.05, -half * 0.95, y + drop * 1.05, -half,
                     corner), ("Z",))  # fmt: skip
    bounds = shut.computeTightBounds()

    def inside():
        tongue = oval(0, bounds.bottom() + 5, bounds.width() * 0.33, bounds.height() * 0.42)
        canvas.drawOval(tongue, fill(0xFFF0677B))
        if pose.teeth or pose.laugh > 0.35 or pose.open > 0.42:
            high = min(14 * size, bounds.height() * 0.36)
            canvas.drawRect(box(-half, bounds.top() - 2, half * 2, high + 4), fill(WHITE))

    shape(canvas, shut, 0xFF5C1A2C, 6.5, inside)


# --- People -------------------------------------------------------------------------------------

HALF = {"slim": 88, "average": 104, "large": 132}
SHOULDER = 178  # below the middle of the head


def _hair_back(canvas, look: dict) -> None:
    color = look["hair_color"]
    if look["hair"] == "long":
        back = path(("M", -104, -40), ("C", -150, 70, -136, 180, -118, 236),
                    ("Q", 0, 268, 118, 236), ("C", 136, 180, 150, 70, 104, -40), ("Z",))  # fmt: skip
        shape(canvas, back, dark(color, 0.18))
    elif look["hair"] == "bob":
        back = path(("M", -106, -40), ("C", -140, 40, -134, 100, -112, 128),
                    ("L", 112, 128), ("C", 134, 100, 140, 40, 106, -40), ("Z",))  # fmt: skip
        shape(canvas, back, dark(color, 0.18))
    elif look["hair"] == "bun":
        shape(canvas, oval(0, -148, 50, 44), color)
    elif look["hair"] == "curly":
        for x, y in ((-98, -44), (98, -44), (-108, 6), (108, 6)):
            shape(canvas, oval(x, y, 40, 40), dark(color, 0.18))


def _hair_front(canvas, look: dict) -> None:
    style, color = look["hair"], look["hair_color"]
    if style in ("long", "bob"):
        front = path(("M", -106, 6), ("C", -128, -120, -60, -146, 0, -146),
                     ("C", 60, -146, 128, -120, 106, 6), ("C", 98, -46, 70, -78, 30, -88),
                     ("C", -10, -62, -80, -56, -106, 6), ("Z",))  # fmt: skip
        shape(canvas, front, color)
    elif style == "bun":
        front = path(("M", -103, -8), ("C", -118, -112, -60, -134, 0, -134),
                     ("C", 60, -134, 118, -112, 103, -8), ("C", 90, -66, 50, -92, 0, -92),
                     ("C", -50, -92, -90, -66, -103, -8), ("Z",))  # fmt: skip
        shape(canvas, front, color)
    elif style == "short":
        front = path(("M", -103, -6), ("C", -122, -92, -92, -146, -20, -144),
                     ("C", 60, -156, 122, -110, 103, -6), ("L", 90, -34), ("L", 78, -78),
                     ("Q", 10, -64, -66, -84), ("L", -88, -36), ("Z",))  # fmt: skip
        shape(canvas, front, color)
    elif style == "swoop":
        front = path(("M", -103, -8), ("C", -120, -80, -104, -128, -56, -134),
                     ("C", -30, -188, 84, -186, 116, -126), ("C", 128, -84, 112, -40, 103, -8),
                     ("L", 88, -62), ("C", 40, -76, -10, -84, -60, -74), ("L", -88, -40),
                     ("Z",))  # fmt: skip
        shape(canvas, front, color)
        canvas.drawPath(path(("M", -34, -128), ("Q", 24, -146, 78, -114)),
                        stroke(dark(color, 0.35), 6))  # fmt: skip
    elif style == "buzz":
        front = path(("M", -101, -22), ("C", -108, -104, -56, -127, 0, -127),
                     ("C", 56, -127, 108, -104, 101, -22), ("C", 84, -76, 46, -90, 0, -90),
                     ("C", -46, -90, -84, -76, -101, -22), ("Z",))  # fmt: skip
        shape(canvas, front, mix(color, look["skin"], 0.25))
    elif style == "curly":
        spots = [(-88, -78, 38), (-50, -116, 42), (0, -132, 44), (52, -116, 42), (88, -78, 38)]
        for x, y, size in spots:
            shape(canvas, oval(x, y, size, size), color)
        for x, y, size in spots:  # hide the ink between the curls
            canvas.drawCircle(x * 0.93, y * 0.93, size - 6, fill(color))
        for x, y in ((-60, -110), (4, -128), (62, -106)):
            curl = path(("M", x - 14, y + 6), ("Q", x, y - 18, x + 14, y + 2))
            canvas.drawPath(curl, stroke(dark(color, 0.4), 5))
    elif style == "cap":
        cap = path(("M", -106, -52), ("C", -112, -150, -40, -156, 0, -156),
                   ("C", 40, -156, 112, -150, 106, -52), ("Z",))  # fmt: skip
        shape(canvas, cap, look["top_color"])
        brim = path(("M", -110, -54), ("C", -60, -86, 60, -86, 110, -54),
                    ("C", 80, -30, -80, -30, -110, -54), ("Z",))  # fmt: skip
        shape(canvas, brim, dark(look["top_color"], 0.3))
        canvas.drawCircle(0, -156, 8, fill(INK))
        for side in (-1, 1):
            canvas.drawLine(side * 101, -34, side * 98, 4, stroke(look["hair_color"], 14))


def _head(canvas, look: dict, pose: Pose) -> None:
    skin = look["skin"]
    turn = pose.look[0] * 9
    for side in (-1, 1):
        shape(canvas, oval(side * 103 - turn * 0.6, 8, 20, 27), dark(skin, 0.06))
    head = path(("M", 0, -128), ("C", 72, -128, 106, -84, 104, -14), ("C", 103, 62, 62, 112, 0, 112),
                ("C", -62, 112, -103, 62, -104, -14), ("C", -106, -84, -72, -128, 0, -128),
                ("Z",))  # fmt: skip
    beard = look["beard"]

    def shade():
        canvas.drawOval(oval(-34, -14, 132, 142), fill(light(skin, 0.13)))
        if beard in ("full", "stubble"):
            hair = path(("M", -120, -4), ("C", -92, 20, -78, 26, -56, 28), ("Q", 0, 14, 56, 28),
                        ("C", 78, 26, 92, 20, 120, -4), ("L", 120, 130), ("L", -120, 130),
                        ("Z",))  # fmt: skip
            canvas.drawPath(hair, fill(look["hair_color"], 1.0 if beard == "full" else 0.28))

    shape(canvas, head, dark(skin, 0.1), shade=shade)
    canvas.save()
    canvas.translate(turn, pose.look[1] * 6)
    if pose.mood in ("happy", "smug") or pose.laugh > 0.4:
        for side in (-1, 1):
            canvas.drawOval(oval(side * 66, 32, 19, 12), fill("#ff5a6e", 0.28))
    if beard == "full":
        canvas.drawOval(oval(0, 57, 50, 30), fill(dark(skin, 0.04)))
    _eyes(canvas, pose, skin)
    if look["glasses"] != "none":
        for side in (-1, 1):
            if look["glasses"] == "round":
                canvas.drawCircle(side * 41, -7, 39, fill(WHITE, 0.14))
                canvas.drawCircle(side * 41, -7, 39, stroke(width=8))
            else:
                frame = box(side * 41 - 38, -37, 76, 58)
                canvas.drawRoundRect(frame, 12, 12, fill(WHITE, 0.14))
                canvas.drawRoundRect(frame, 12, 12, stroke(width=9))
            canvas.drawLine(side * 80, -10, side * 100, -14, stroke(width=8))
    _brows(canvas, pose, dark(look["hair_color"], 0.25))
    nose = path(("M", -4, 4), ("C", 22, 6, 22, 30, -6, 28))
    canvas.drawPath(nose, stroke(dark(skin, 0.5), 7))
    _mouth(canvas, pose)
    if beard == "moustache" or beard == "full":
        tash = path(("M", 0, 32), ("C", 24, 20, 48, 34, 54, 48), ("C", 34, 44, 18, 48, 0, 42),
                    ("C", -18, 48, -34, 44, -54, 48), ("C", -48, 34, -24, 20, 0, 32),
                    ("Z",))  # fmt: skip
        shape(canvas, tash, look["hair_color"], 4)
    canvas.restore()
    _hair_front(canvas, look)
    if pose.headphones:
        band = path(("M", -112, 0), ("C", -122, -190, 122, -190, 112, 0))
        canvas.drawPath(band, stroke(INK, 24))
        canvas.drawPath(band, stroke("#4a4658", 11))
        for side in (-1, 1):
            panel(canvas, box(side * 114 - 21, -34, 42, 82), 18, "#4a4658")


def _limb(canvas, points: list[tuple[float, float]], color, width: float) -> None:
    (ax, ay), (bx, by), (cx, cy) = points
    bend = path(("M", ax, ay), ("Q", bx, by, cx, cy))
    canvas.drawPath(bend, stroke(INK, width + 2 * LINE))
    canvas.drawPath(bend, stroke(color, width))


def _elbow(shoulder, hand, side: int) -> tuple[float, float]:
    """The bend of an arm whose length stays about the same wherever the hand goes."""
    dx, dy = hand[0] - shoulder[0], hand[1] - shoulder[1]
    away = math.hypot(dx, dy) or 1
    out = math.sqrt(max(0, 152**2 - (away / 2) ** 2))
    middle = (shoulder[0] + hand[0]) / 2, (shoulder[1] + hand[1]) / 2
    # Of the two ways to bend, take the one that points down and outward.
    first = middle[0] - dy / away * out, middle[1] + dx / away * out
    second = middle[0] + dy / away * out, middle[1] - dx / away * out
    return max((first, second), key=lambda p: p[1] + side * p[0] * 0.7)


def _arm(canvas, look: dict, side: int, hand, prop: str = "") -> None:
    half = HALF[look["build"]]
    shoulder = side * (half - 16), SHOULDER + 22
    hand = hand or (side * (half + 14), SHOULDER + 300)
    elbow = _elbow(shoulder, hand, side)
    sleeve = look["top_color"]
    wide = 44 if look["build"] != "large" else 52
    if look["top"] == "tee":
        _limb(canvas, [shoulder, elbow, hand], look["skin"], wide - 10)
        # The sleeve covers the first third of the same curve.
        t = 0.36
        a = [shoulder[i] + (elbow[i] - shoulder[i]) * t for i in (0, 1)]
        b = [elbow[i] + (hand[i] - elbow[i]) * t for i in (0, 1)]
        end = [a[i] + (b[i] - a[i]) * t for i in (0, 1)]
        _limb(canvas, [shoulder, a, end], sleeve, wide)
    else:
        _limb(canvas, [shoulder, elbow, hand], dark(sleeve, 0.08), wide)
    if prop:
        canvas.save()
        canvas.translate(hand[0], hand[1])
        draw_prop(canvas, prop)
        canvas.restore()
    shape(canvas, oval(hand[0], hand[1], 25, 25), look["skin"])


def _body(canvas, look: dict, pose: Pose) -> None:
    half, top, color = HALF[look["build"]], look["top"], look["top_color"]
    waist = SHOULDER + 268
    if not pose.seated:
        for side in (-1, 1):
            hip, foot = side * half * 0.42, side * half * 0.52
            _limb(
                canvas, [(hip, waist - 20), (hip, waist + 120), (foot, waist + 262)], "#34405e", 58
            )
            shoe = path(("M", foot - 34, waist + 292), ("C", foot - 36, waist + 246, foot + 34,
                        waist + 246, foot + 34 + side * 14, waist + 292), ("Z",))  # fmt: skip
            shape(canvas, shoe, "#f2efe8")
    canvas.drawLine(0, 90, 0, SHOULDER, stroke(INK, 62 + 2 * LINE))
    canvas.drawLine(0, 90, 0, SHOULDER, stroke(dark(look["skin"], 0.18), 62))
    belly = half * (1.12 if look["build"] == "large" else 0.94)
    torso = path(("M", -34, SHOULDER - 26), ("C", -half * 0.8, SHOULDER - 18, -half, SHOULDER, -half,
                 SHOULDER + 50), ("C", -half * 0.96, SHOULDER + 130, -belly, waist - 70, -belly, waist),
                 ("L", belly, waist), ("C", belly, waist - 70, half * 0.96, SHOULDER + 130, half,
                 SHOULDER + 50), ("C", half, SHOULDER, half * 0.8, SHOULDER - 18, 34, SHOULDER - 26),
                 ("Q", 0, SHOULDER + 6, -34, SHOULDER - 26), ("Z",))  # fmt: skip

    def shade():
        canvas.drawOval(
            oval(-half * 0.35, SHOULDER + 110, half * 1.15, 210), fill(light(color, 0.1))
        )
        if top == "jacket":
            shirt = path(("M", -34, SHOULDER - 40), ("L", 34, SHOULDER - 40), ("L", 22, waist),
                         ("L", -22, waist), ("Z",))  # fmt: skip
            canvas.drawPath(shirt, fill("#f4f0e6"))
            for side in (-1, 1):
                flap = path(("M", side * 34, SHOULDER - 34), ("L", side * 66, SHOULDER + 24),
                            ("L", side * 40, SHOULDER + 40), ("L", side * 20, SHOULDER + 130))  # fmt: skip
                canvas.drawPath(flap, stroke())
                canvas.drawLine(side * 20, SHOULDER + 130, side * 22, waist, stroke())
        elif top == "suit":
            shirt = path(("M", -36, SHOULDER - 40), ("L", 36, SHOULDER - 40), ("L", 0, SHOULDER + 150),
                         ("Z",))  # fmt: skip
            shape(canvas, shirt, "#f4f0e6")
            tie = path(("M", -11, SHOULDER - 8), ("L", 11, SHOULDER - 8), ("L", 17, SHOULDER + 92),
                       ("L", 0, SHOULDER + 116), ("L", -17, SHOULDER + 92), ("Z",))  # fmt: skip
            shape(canvas, tie, "#c8364a", 5)
            canvas.drawLine(0, SHOULDER + 150, 0, waist, stroke())
        elif top == "shirt":
            canvas.drawLine(0, SHOULDER, 0, waist, stroke(width=5))
            for y in range(SHOULDER + 46, waist, 52):
                canvas.drawCircle(11, y, 5, fill(INK))

    shape(canvas, torso, dark(color, 0.1), shade=shade)
    if top == "hoodie":
        hood = path(("M", -62, SHOULDER - 18), ("C", -52, SHOULDER + 34, 52, SHOULDER + 34, 62,
                    SHOULDER - 18), ("C", 40, SHOULDER - 44, -40, SHOULDER - 44, -62, SHOULDER - 18),
                    ("Z",))  # fmt: skip
        shape(canvas, hood, dark(color, 0.25))
        for side in (-1, 1):
            canvas.drawLine(
                side * 20, SHOULDER + 18, side * 22, SHOULDER + 74, stroke("#f4f0e6", 6)
            )
    elif top == "shirt":
        for side in (-1, 1):
            collar = path(("M", 0, SHOULDER + 6), ("L", side * 38, SHOULDER - 34),
                          ("L", side * 46, SHOULDER + 22), ("Z",))  # fmt: skip
            shape(canvas, collar, light(color, 0.35), 5)


def person(canvas, look: dict, pose: Pose) -> None:
    shake = math.sin(pose.bob * 6.0) * 5 * pose.laugh
    canvas.save()
    canvas.translate(0, shake)
    lean = pose.tilt
    canvas.save()
    canvas.rotate(lean, 0, 100)
    _hair_back(canvas, look)
    canvas.restore()
    _body(canvas, look, pose)
    if pose.left is None or pose.left[1] > 60:
        _arm(canvas, look, -1, pose.left)
    raised = pose.right is not None and pose.right[1] <= 60
    if not raised:
        _arm(canvas, look, 1, pose.right, pose.prop)
    canvas.save()
    canvas.rotate(lean, 0, 100)
    canvas.translate(0, shake * 0.8)
    _head(canvas, look, pose)
    canvas.restore()
    if pose.left is not None and pose.left[1] <= 60:
        _arm(canvas, look, -1, pose.left)
    if raised:
        _arm(canvas, look, 1, pose.right, pose.prop)
    canvas.restore()


# --- Creatures and things that talk --------------------------------------------------------------


def _fridge(canvas, pose: Pose) -> None:
    body = box(-150, -210, 300, 740)
    panel(canvas, body, 34, "#cfd9e2", 9)
    canvas.drawRoundRect(box(-138, -198, 84, 716), 26, 26, fill("#eef4f8"))
    canvas.drawLine(-146, 130, 146, 130, stroke(width=8))
    for y, size in ((-60, 130), (180, 170)):
        panel(canvas, box(104, y, 20, size), 10, "#8896a4", 6)
    panel(canvas, box(-96, -140, 186, 210), 22, "#a8f0e0", 8)
    canvas.save()
    canvas.translate(-3, -34)
    canvas.scale(0.86, 0.86)
    _eyes(canvas, pose, "#6fd0bf")
    _brows(canvas, pose, INK)
    _mouth(canvas, pose)
    canvas.restore()
    panel(canvas, box(-90, 190, 62, 74), 5, "#ffe27a", 5)
    canvas.drawCircle(-59, 190, 9, fill("#e8455a"))
    for side in (-1, 1):
        panel(canvas, box(side * 104 - 22, 526, 44, 24), 6, "#5a6470", 6)


def _pet(canvas, pose: Pose, coat: str, cat: bool) -> None:
    wag = math.sin(pose.bob * 3) * 26
    tail = path(("M", 86, 330), ("C", 170, 320, 170 + wag, 230, 150 + wag, 170))
    canvas.drawPath(tail, stroke(INK, 44))
    canvas.drawPath(tail, stroke(coat, 30))
    torso = path(("M", -62, 80), ("C", -130, 190, -124, 330, -110, 392), ("L", 110, 392),
                 ("C", 124, 330, 130, 190, 62, 80), ("Z",))  # fmt: skip
    shape(
        canvas, torso, coat, shade=lambda: canvas.drawOval(oval(0, 250, 62, 120), fill("#fbf1df"))
    )
    for side in (-1, 1):
        shape(canvas, oval(side * 52, 388, 44, 26), "#fbf1df")
    if cat:
        for side in (-1, 1):
            ear = path(
                ("M", side * 100, -30), ("L", side * 98, -152), ("L", side * 24, -104), ("Z",)
            )
            shape(canvas, ear, coat)
    head = oval(0, 0, 120, 104)
    shape(canvas, head, coat,
          shade=lambda: canvas.drawOval(oval(0, 62, 74, 62), fill("#fbf1df")))  # fmt: skip
    if not cat:
        for side in (-1, 1):
            ear = path(("M", side * 70, -92), ("C", side * 170, -110, side * 176, 40, side * 128, 62),
                       ("C", side * 100, 40, side * 96, -30, side * 70, -92), ("Z",))  # fmt: skip
            shape(canvas, ear, dark(coat, 0.35))
        panel(canvas, box(-66, 96, 132, 26), 12, "#e8455a", 6)
        shape(canvas, oval(0, 130, 16, 16), "#ffcf4a", 5)
    canvas.save()
    canvas.translate(pose.look[0] * 8, 0)
    _eyes(canvas, pose, coat, gap=44, y=-18)
    _brows(canvas, pose, dark(coat, 0.5), gap=44, y=-62)
    shape(canvas, oval(0, 24, 20 if not cat else 12, 14 if not cat else 9), INK, 0)
    _mouth(canvas, pose, y=60, size=0.85)
    if cat:
        for side in (-1, 1):
            for lift in (-8, 8):
                canvas.drawLine(side * 62, 36 + lift * 0.4, side * 118, 32 + lift, stroke(width=4))
    canvas.restore()


def _phone(canvas, pose: Pose) -> None:
    buzz = math.sin(pose.bob * 9) * 3 * min(1, pose.open * 3)
    canvas.save()
    canvas.rotate(buzz)
    panel(canvas, box(-138, -230, 276, 560), 46, "#2a2736", 9)
    panel(canvas, box(-118, -206, 236, 512), 30, "#8fd0ff", 0)
    canvas.drawRoundRect(box(-34, -196, 68, 16), 8, 8, fill("#2a2736"))
    canvas.save()
    canvas.translate(0, -10)
    _eyes(canvas, pose, "#5aa8e0")
    _brows(canvas, pose, INK)
    _mouth(canvas, pose)
    canvas.restore()
    for x, color in ((-70, "#ff7a59"), (0, "#ffd24a"), (70, "#7be08a")):
        canvas.drawRoundRect(box(x - 26, 226, 52, 52), 14, 14, fill(color))
    canvas.restore()


def _robot(canvas, pose: Pose) -> None:
    canvas.drawLine(0, -110, 0, -168, stroke(width=10))
    shape(canvas, oval(0, -176, 17, 17), "#ff5a6e")
    canvas.drawLine(0, 90, 0, 200, stroke(INK, 60))
    panel(canvas, box(-128, 160, 256, 290), 36, "#9fb2c8", 8)
    panel(canvas, box(-72, 214, 144, 96), 16, "#33405a", 6)
    for i, color in enumerate(("#ff5a6e", "#ffd24a", "#7be08a")):
        canvas.drawCircle(-40 + 40 * i, 262, 13, fill(color))
    for side in (-1, 1):
        reach = path(("M", side * 126, 220), ("Q", side * 200, 300, side * 164, 400))
        canvas.drawPath(reach, stroke(INK, 38))
        canvas.drawPath(reach, stroke("#7f93ab", 24))
        shape(canvas, oval(side * 118, 0, 18, 32), "#7f93ab")
        panel(canvas, box(side * 62 - 24, 446, 48, 120), 12, "#7f93ab")
    panel(canvas, box(-114, -110, 228, 214), 44, "#c4d2e2", 8)
    panel(canvas, box(-92, -78, 184, 158), 30, "#e8f3ff", 6)
    canvas.save()
    canvas.scale(0.88, 0.88)
    _eyes(canvas, pose, "#b9cde4")
    _brows(canvas, pose, INK)
    _mouth(canvas, pose)
    canvas.restore()


CREATURES = {
    "fridge": _fridge,
    "dog": lambda canvas, pose: _pet(canvas, pose, "#d99a54", False),
    "cat": lambda canvas, pose: _pet(canvas, pose, "#8d8aa0", True),
    "phone": _phone,
    "robot": _robot,
}


# --- Things to hold ------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _letters() -> skia.Typeface:
    return skia.Typeface.MakeFromFile(str(FONTS / "Poppins-ExtraBold.ttf"))


def draw_prop(canvas, name: str) -> None:
    """Drawn around the hand that holds it."""
    if name == "phone":
        canvas.rotate(-12)
        panel(canvas, box(-32, -92, 64, 118), 12, "#2a2736", 6)
        canvas.drawRoundRect(box(-24, -82, 48, 96), 6, 6, fill("#8fd0ff"))
    elif name == "coffee":
        cup = path(("M", -36, -70), ("L", 36, -70), ("L", 26, 34), ("L", -26, 34), ("Z",))
        shape(canvas, cup, "#f7f3ea", 6)
        panel(canvas, box(-41, -86, 82, 20), 8, "#7a4a2e", 6)
        canvas.drawRect(box(-29, -40, 58, 34), fill("#c98a55"))
    elif name == "beer":
        panel(canvas, box(26, -56, 34, 60), 14, "#e8eef2", 7)
        panel(canvas, box(-36, -80, 72, 112), 10, "#ffb930", 6)
        for x in (-24, 2, 26):
            shape(canvas, oval(x, -84, 21, 18), WHITE, 5)
    elif name == "pizza":
        slice_ = path(("M", -52, -84), ("Q", 0, -112, 52, -84), ("L", 0, 40), ("Z",))
        shape(canvas, slice_, "#ffd062", 6)
        canvas.drawPath(path(("M", -52, -84), ("Q", 0, -112, 52, -84)), stroke(INK, 26))
        canvas.drawPath(path(("M", -52, -84), ("Q", 0, -112, 52, -84)), stroke("#c98443", 14))
        for x, y in ((-16, -56), (18, -52), (0, -18)):
            canvas.drawCircle(x, y, 11, fill("#d8432f"))
    elif name == "cheese":
        bag = path(("M", -52, -84), ("L", 52, -84), ("L", 46, 44), ("L", -46, 44), ("Z",))
        shape(canvas, bag, "#ffd24a", 6)
        canvas.drawRect(box(-49, -84, 98, 20), fill("#e8455a"))
        font = skia.Font(_letters(), 25)
        canvas.drawString("CHEESE", -47, -22, font, fill(INK))
        for x, y, turn in ((-22, 8, 20), (8, 2, -30), (24, 16, 40), (-4, 22, 0)):
            canvas.save()
            canvas.translate(x, y)
            canvas.rotate(turn)
            canvas.drawLine(-10, 0, 10, 0, stroke("#fff3b8", 8))
            canvas.restore()
    elif name == "money":
        for turn in (-24, -4, 16):
            canvas.save()
            canvas.rotate(turn)
            panel(canvas, box(-28, -112, 56, 104), 6, "#7fc27a", 5)
            canvas.drawCircle(0, -60, 14, stroke("#3f7a45", 5))
            canvas.restore()
    elif name == "book":
        panel(canvas, box(-54, -86, 108, 120), 6, "#e8455a", 6)
        canvas.drawLine(-36, -84, -36, 32, stroke(width=5))
    elif name == "mic":
        canvas.drawLine(0, 28, 0, -40, stroke(INK, 26))
        canvas.drawLine(0, 28, 0, -40, stroke("#3a3648", 14))
        shape(canvas, oval(0, -58, 25, 28), "#8d8a9c", 6)


def figure(canvas, who: str, look: dict, pose: Pose) -> None:
    """Draw a person, or one of the creatures by name."""
    if who in CREATURES:
        shake = math.sin(pose.bob * 6) * 5 * pose.laugh
        canvas.save()
        canvas.rotate(pose.tilt, 0, 300)
        canvas.translate(0, shake)
        CREATURES[who](canvas, pose)
        canvas.restore()
    else:
        person(canvas, look, pose)
