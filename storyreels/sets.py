"""The places a clip is set in. Each is drawn once, 1080 by 1920, with the floor near FLOOR."""

import random
from collections.abc import Callable

import skia

from .background import H, W
from .toon import INK, WHITE, box, dark, fill, light, mix, oval, panel, path, shape, stroke

FLOOR = 1430


def _room(canvas, wall: str, floor: str, skirting: str = "#fff6e0") -> None:
    canvas.clear(int(wall[1:], 16) | 0xFF000000)
    canvas.drawRect(box(0, FLOOR, W, H - FLOOR), fill(floor))
    canvas.drawRect(box(0, FLOOR - 34, W, 34), fill(skirting))
    for y in (FLOOR - 34, FLOOR):
        canvas.drawLine(-10, y, W + 10, y, stroke(width=6))


def _boards(canvas, color: str) -> None:
    for i in range(-6, 7):
        canvas.drawLine(W / 2 + i * 120, FLOOR, W / 2 + i * 260, H, stroke(dark(color, 0.3), 5))


def _window(canvas, x: float, y: float, width: float, height: float, sky: str) -> None:
    panel(canvas, box(x - 16, y - 16, width + 32, height + 32), 10, "#fff6e0", 7)
    canvas.drawRect(box(x, y, width, height), fill(sky))
    canvas.save()
    canvas.clipRect(box(x, y, width, height))
    for shift in (0.1, 0.42):
        glint = path(("M", x + width * shift, y + height), ("L", x + width * (shift + 0.35), y),
                     ("L", x + width * (shift + 0.5), y), ("L", x + width * (shift + 0.15), y + height),
                     ("Z",))  # fmt: skip
        canvas.drawPath(glint, fill(WHITE, 0.2))
    canvas.restore()
    canvas.drawRect(box(x, y, width, height), stroke(width=6))
    canvas.drawLine(x + width / 2, y, x + width / 2, y + height, stroke(width=8))


def _picture(canvas, x: float, y: float, width: float, height: float, color: str) -> None:
    panel(canvas, box(x, y, width, height), 6, "#fff6e0", 7)
    canvas.drawRect(box(x + 18, y + 18, width - 36, height - 36), fill(color))
    canvas.drawCircle(x + width * 0.62, y + height * 0.42, height * 0.12, fill("#fff6e0"))
    hill = path(("M", x + 18, y + height - 18), ("Q", x + width * 0.4, y + height * 0.35,
                x + width - 18, y + height - 18), ("Z",))  # fmt: skip
    canvas.drawPath(hill, fill(dark(color, 0.35)))


def _plant(canvas, x: float, y: float, size: float = 1.0) -> None:
    canvas.save()
    canvas.translate(x, y)
    canvas.scale(size, size)
    for lean, tall in ((-90, 170), (-46, 240), (0, 270), (50, 235), (94, 165)):
        leaf = path(("M", 0, -80), ("Q", lean * 0.2 - 34, -tall * 0.7, lean, -tall - 60),
                    ("Q", lean * 0.6 + 34, -tall * 0.6, 0, -80), ("Z",))  # fmt: skip
        shape(canvas, leaf, "#3da36a", 6)
    pot = path(("M", -58, -100), ("L", 58, -100), ("L", 42, 0), ("L", -42, 0), ("Z",))
    shape(canvas, pot, "#e07a4a")
    canvas.restore()


# --- Where the talking happens -------------------------------------------------------------------


def standup(canvas, accent: str) -> None:
    wall = mix("#6a2e3a", accent, 0.16)
    canvas.clear(wall)
    rng = random.Random(2)
    for row in range(26):
        for column in range(-1, 8):
            x = column * 164 + (82 if row % 2 else 0)
            brick = mix(wall, "#c96a55", rng.uniform(0.08, 0.3))
            canvas.drawRoundRect(box(x + 5, row * 58 + 5, 154, 48), 7, 7, fill(brick))
    # A sign, a curtain at each side, then the light.
    for side in (0, 1):
        for fold in range(3):
            x = fold * 52 if side == 0 else W - 52 - fold * 52
            curtain = path(("M", x - 6, 0), ("L", x + 58, 0), ("Q", x + 46, 760, x + 60, FLOOR),
                           ("L", x - 8, FLOOR), ("Q", x + 8, 760, x - 6, 0), ("Z",))  # fmt: skip
            shape(canvas, curtain, dark("#c22f45", 0.1 + 0.12 * (fold % 2)), 6)
    canvas.drawRect(box(0, FLOOR, W, H), fill("#8a5636"))
    _boards(canvas, "#8a5636")
    canvas.drawLine(-10, FLOOR, W + 10, FLOOR, stroke(width=8))
    # The stool with the glass of water every comic has.
    for x in (815, 925):
        canvas.drawLine(870 + (x - 870) * 0.5, 1330, x, 1590, stroke(INK, 26))
        canvas.drawLine(870 + (x - 870) * 0.5, 1330, x, 1590, stroke("#c98a55", 13))
    panel(canvas, box(800, 1296, 140, 36), 14, "#c98a55")
    panel(canvas, box(846, 1220, 48, 76), 6, "#cfeeff", 6)
    canvas.drawRect(box(852, 1250, 36, 42), fill("#7cc7f2"))
    shade = skia.Paint(AntiAlias=True, Shader=skia.GradientShader.MakeRadial(
        (W / 2, 800), 1080, [0x00100820, 0x22100820, 0xD8100820], [0, 0.42, 1]))  # fmt: skip
    canvas.drawPaint(shade)
    beam = path(("M", W / 2 - 90, -40), ("L", W / 2 + 90, -40), ("L", W / 2 + 480, 1640),
                ("L", W / 2 - 480, 1640), ("Z",))  # fmt: skip
    canvas.drawPath(beam, fill("#fff2c4", 0.1))
    canvas.drawOval(oval(W / 2, 1610, 480, 90), fill("#fff2c4", 0.24))


def podcast(canvas, accent: str) -> None:
    wall = mix("#2d3558", accent, 0.14)
    canvas.clear(wall)
    # Sound panels.
    for row in range(8):
        for column in range(6):
            x, y = column * 184 - 12, row * 184 - 20
            tone = light(wall, 0.05 if (row + column) % 2 else 0.1)
            canvas.drawRoundRect(box(x + 6, y + 6, 172, 172), 16, 16, fill(tone))
            for i in (1, 2, 3):
                canvas.drawLine(x + 20, y + i * 44, x + 164, y + i * 44, stroke(dark(wall, 0.3), 5))
    glow = skia.Paint(AntiAlias=True, Shader=skia.GradientShader.MakeRadial(
        (W / 2, 330), 620, [mix(accent, WHITE, 0.1) & 0x66FFFFFF, 0x00000000]))  # fmt: skip
    canvas.drawPaint(glow)
    # A lit speech bubble instead of a name, so it suits any show.
    bubble = path(("M", 420, 250), ("L", 660, 250), ("Q", 700, 250, 700, 290), ("L", 700, 390),
                  ("Q", 700, 430, 660, 430), ("L", 560, 430), ("L", 500, 490), ("L", 505, 430),
                  ("L", 420, 430), ("Q", 380, 430, 380, 390), ("L", 380, 290),
                  ("Q", 380, 250, 420, 250), ("Z",))  # fmt: skip
    canvas.drawPath(bubble, stroke(accent, 26, 0.35))
    canvas.drawPath(bubble, stroke(mix(accent, WHITE, 0.6), 10))
    for x in (478, 540, 602):
        canvas.drawCircle(x, 340, 13, fill(mix(accent, WHITE, 0.6)))
    for x in (0, 830):  # shelves
        panel(canvas, box(x, 640, 250, 24), 5, "#c98a55", 6)
    for i, (color, tall) in enumerate((("#e8455a", 118), ("#ffd24a", 96), ("#2fa77c", 128),
                                       ("#e8e2f4", 104))):  # fmt: skip
        panel(canvas, box(26 + i * 40, 640 - tall, 38, tall), 4, color, 6)
    _plant(canvas, 955, 640, 0.62)


# --- Where stories are acted out ------------------------------------------------------------------


def office(canvas, accent: str) -> None:
    _room(canvas, "#cfe0e8", "#7d8ca3")
    _window(canvas, 80, 330, 400, 420, "#9bd4f5")
    for x, tall in ((110, 190), (210, 270), (330, 150), (400, 230)):
        canvas.drawRect(box(x, 750 - tall, 70, tall), fill("#6fa9cf"))
    canvas.drawLine(280, 330, 280, 750, stroke(width=8))
    panel(canvas, box(610, 340, 390, 290), 10, WHITE)
    for i, tall in enumerate((60, 110, 86, 170)):
        canvas.drawRect(
            box(660 + i * 78, 590 - tall, 50, tall), fill(accent if i == 3 else "#9fb2c8")
        )
    canvas.drawPath(path(("M", 660, 480), ("L", 750, 440), ("L", 830, 460), ("L", 930, 380)),
                    stroke("#e8455a", 8))  # fmt: skip
    _plant(canvas, 970, FLOOR - 4, 1.1)


def kitchen(canvas, accent: str) -> None:
    _room(canvas, "#ffe3b0", "#d9805a")
    for row in range(5):
        for column in range(12):
            tone = "#fff3d8" if (row + column) % 2 else "#ffe9c2"
            canvas.drawRect(box(column * 92, 700 + row * 76, 89, 73), fill(tone))
    for x in (30, 290, 760):
        panel(canvas, box(x, 260, 240, 330), 12, "#4fa3a0")
        panel(canvas, box(x + 28, 290, 184, 270), 8, "#66b9b4", 5)
        canvas.drawCircle(x + 200, 520, 10, fill(INK))
    panel(canvas, box(-20, 1050, W + 40, 40), 6, "#fff6e0")
    canvas.drawRect(box(-20, 1090, W + 40, FLOOR - 1124), fill("#4fa3a0"))
    for x in (120, 420, 720, 1000):
        canvas.drawLine(x, 1090, x, FLOOR - 34, stroke(width=6))
        canvas.drawCircle(x - 34, 1160, 10, fill(INK))
    panel(canvas, box(610, 960, 130, 90), 18, "#e8455a")  # a toaster
    canvas.drawRoundRect(box(640, 930, 70, 34), 8, 8, fill("#c98a55"))
    canvas.drawRoundRect(box(640, 930, 70, 34), 8, 8, stroke(width=6))
    for y in range(FLOOR, H, 110):
        canvas.drawLine(0, y, W, y, stroke("#b5603f", 4))


def living_room(canvas, accent: str) -> None:
    _room(canvas, "#f3c9a5", "#a8674a")
    _boards(canvas, "#a8674a")
    _picture(canvas, 110, 330, 300, 230, "#5fb0c9")
    _picture(canvas, 460, 300, 190, 250, accent)
    canvas.drawLine(930, 700, 930, FLOOR, stroke(width=16))
    shade = path(("M", 850, 700), ("L", 1010, 700), ("L", 970, 540), ("L", 890, 540), ("Z",))
    shape(canvas, shade, "#ffd97a")
    canvas.drawOval(oval(W / 2, 1660, 500, 110), fill("#e8d5b0"))
    canvas.drawOval(oval(W / 2, 1660, 500, 110), stroke(width=6))
    panel(canvas, box(120, 960, 760, 330), 60, "#6a62b8")
    for x in (170, 510):
        panel(canvas, box(x, 1130, 320, 150), 34, "#8078d0", 6)
    for x in (70, 800):
        panel(canvas, box(x, 1080, 130, 330), 50, "#5a52a8")


def bedroom(canvas, accent: str) -> None:
    _room(canvas, "#4b4a86", "#38365f", "#6a68a8")
    _window(canvas, 640, 320, 340, 430, "#1f2450")
    canvas.drawCircle(900, 430, 46, fill("#fff2c4"))
    for x, y in ((690, 380), (740, 560), (850, 640), (930, 580), (700, 690)):
        canvas.drawCircle(x, y, 5, fill(WHITE))
    _picture(canvas, 150, 360, 280, 220, accent)
    panel(canvas, box(60, 880, 960, 420), 50, "#8a5636")
    for x in (150, 580):
        panel(canvas, box(x, 1010, 350, 170), 60, "#e8e6ff")
    panel(canvas, box(40, 1150, 1000, 290), 50, "#e07a9f")
    canvas.drawLine(50, 1230, 1030, 1230, stroke(light("#e07a9f", 0.5), 12))


def clinic(canvas, accent: str) -> None:
    _room(canvas, "#d8f0e4", "#93b8ab")
    panel(canvas, box(660, 330, 280, 360), 8, WHITE)
    canvas.drawRect(box(774, 380, 52, 170), fill("#e8455a"))
    canvas.drawRect(box(715, 439, 170, 52), fill("#e8455a"))
    for i in range(3):
        canvas.drawLine(710, 600 + i * 28, 890, 600 + i * 28, stroke("#9fb2c8", 9))
    for i, width in enumerate((230, 180)):  # diplomas
        panel(canvas, box(110 + i * 280, 360 + i * 30, width, 170), 6, "#fff6e0")
        for y in (410, 440, 470):
            canvas.drawLine(145 + i * 280, y + i * 30, 75 + width + i * 280, y + i * 30,
                            stroke("#9a8f80", 6))  # fmt: skip
    # The couch.
    panel(canvas, box(60, 1020, 230, 260), 70, "#c9674a")
    panel(canvas, box(60, 1170, 930, 170), 50, "#d97a58")
    for x in (120, 920):
        canvas.drawLine(x, 1340, x, FLOOR + 16, stroke(width=22))


def restaurant(canvas, accent: str) -> None:
    _room(canvas, "#8f3f4a", "#5a2a35", "#c9674a")
    for x in (230, 850):
        canvas.drawLine(x, -10, x, 380, stroke(width=7))
        lamp = path(("M", x - 110, 480), ("Q", x, 280, x + 110, 480), ("Z",))
        shape(canvas, lamp, "#ffd24a")
        canvas.drawCircle(x, 640, 230, fill("#ffe27a", 0.12))
    _picture(canvas, 410, 420, 260, 300, "#e0a050")
    for x in (-40, 660):
        panel(canvas, box(x, 900, 460, 520), 60, "#b8505e")
        for i in (1, 2, 3):
            canvas.drawLine(x + i * 115, 930, x + i * 115, 1380, stroke("#8f3f4a", 6))


def store(canvas, accent: str) -> None:
    _room(canvas, "#e9eef2", "#b9c4cf")
    rng = random.Random(5)
    for shelf in range(4):
        y = 520 + shelf * 220
        x = 20
        while x < W - 60:
            width, tall = rng.randint(50, 100), rng.randint(90, 160)
            panel(canvas, box(x, y - tall, width, tall), 10,
                  rng.choice(("#e8455a", "#ffd24a", "#2f7fd6", "#2fa77c", "#e07a4a")), 6)  # fmt: skip
            canvas.drawRect(box(x + 8, y - tall * 0.6, width - 16, tall * 0.28), fill("#fff6e0"))
            x += width + 10
        panel(canvas, box(-20, y, W + 40, 30), 4, "#8d99a8", 6)
        for tag in range(5):
            canvas.drawRect(box(60 + tag * 220, y + 5, 60, 20), fill("#ffe27a"))


def street(canvas, accent: str) -> None:
    canvas.clear(0xFF9AD6F2)
    canvas.drawCircle(860, 330, 80, fill("#ffe27a"))
    for x, y in ((180, 330), (560, 260)):
        for shift, size in ((-60, 44), (0, 62), (62, 48)):
            canvas.drawCircle(x + shift, y, size, fill(WHITE, 0.9))
    fronts = ((-30, 620, 330, "#e08a6a"), (300, 480, 380, "#f0c070"), (680, 560, 430, "#8fa8d8"))
    for x, top, width, color in fronts:
        panel(canvas, box(x, top, width, 1000), 4, color)
        for row in range(3):
            for column in range(3):
                panel(canvas, box(x + 36 + column * (width - 40) / 3, top + 60 + row * 150,
                                  (width - 120) / 3, 96), 4, "#5b7f9c", 5)  # fmt: skip
        for stripe in range(6):
            canvas.drawRect(box(x + stripe * width / 6, 1090, width / 6, 80),
                            fill(accent if stripe % 2 else "#fff6e0"))  # fmt: skip
        canvas.drawRect(box(x, 1090, width, 80), stroke(width=6))
        canvas.drawRect(box(x + 40, 1190, width - 80, 230), fill("#6fa9cf"))
        canvas.drawRect(box(x + 40, 1190, width - 80, 230), stroke(width=6))
    canvas.drawRect(box(0, FLOOR, W, H), fill("#c9c4cf"))
    canvas.drawLine(-10, FLOOR, W + 10, FLOOR, stroke(width=8))
    for i in range(-3, 4):
        canvas.drawLine(W / 2 + i * 240, FLOOR, W / 2 + i * 420, H, stroke("#a9a3b3", 5))
    canvas.drawRect(box(0, 1790, W, 140), fill("#5a5a70"))
    canvas.drawLine(-10, 1790, W + 10, 1790, stroke(width=8))


def car(canvas, accent: str) -> None:
    canvas.clear(0xFF9AD6F2)
    canvas.drawRect(box(0, 760, W, 300), fill("#7cc07a"))
    road = path(("M", 470, 760), ("L", 610, 760), ("L", 900, 1100), ("L", 180, 1100), ("Z",))
    canvas.drawPath(road, fill("#6a6a80"))
    for y, size in ((790, 10), (850, 18), (930, 30)):
        canvas.drawLine(W / 2, y, W / 2, y + size * 1.6, stroke(WHITE, size * 0.5))
    for x, y, size in ((110, 730, 70), (240, 750, 50), (840, 740, 60), (980, 720, 84)):
        shape(canvas, oval(x, y, size, size * 1.2), "#3da36a", 6)
    frame = path(("M", 0, 0), ("L", W, 0), ("L", W, 1100), ("L", 1010, 1100),
                 ("Q", 1000, 420, 880, 330), ("L", 200, 330), ("Q", 80, 420, 70, 1100), ("L", 0, 1100),
                 ("Z",))  # fmt: skip
    shape(canvas, frame, "#4a4660")
    panel(canvas, box(410, 350, 260, 96), 30, "#2f2c40")
    canvas.drawRoundRect(box(426, 364, 228, 68), 22, 22, fill("#b7dcee"))
    canvas.drawRect(box(0, 1080, W, H - 1080), fill("#3a3650"))


def plain(canvas, accent: str) -> None:
    """Rays of color, for a line that has no place of its own."""
    base = mix(accent, "#fff6e0", 0.25)
    canvas.clear(base)
    for i in range(12):
        canvas.save()
        canvas.translate(W / 2, 900)
        canvas.rotate(i * 30)
        ray = path(("M", 0, 0), ("L", -230, -1700), ("L", 230, -1700), ("Z",))
        canvas.drawPath(ray, fill(light(base, 0.28)))
        canvas.restore()
    canvas.drawOval(oval(W / 2, 1650, 460, 80), fill(INK, 0.18))


DRAW: dict[str, Callable] = {
    "standup": standup, "podcast": podcast, "office": office, "kitchen": kitchen,
    "living room": living_room, "bedroom": bedroom, "clinic": clinic, "restaurant": restaurant,
    "store": store, "street": street, "car": car, "plain": plain,
}  # fmt: skip


# --- In front of the people -----------------------------------------------------------------------


def dashboard(canvas) -> None:
    dash = path(("M", -20, 1320), ("Q", W / 2, 1230, W + 20, 1320), ("L", W + 20, H), ("L", -20, H),
                ("Z",))  # fmt: skip
    shape(canvas, dash, "#5a5572")
    wheel = oval(320, 1430, 210, 190)
    canvas.drawOval(wheel, stroke(INK, 58))
    canvas.drawOval(wheel, stroke("#2f2c40", 42))
    shape(canvas, oval(320, 1430, 62, 56), "#2f2c40")
    panel(canvas, box(640, 1370, 300, 150), 20, "#8fd0ff")


def desk(canvas, accent: str) -> None:
    top = path(("M", -20, 1330), ("L", W + 20, 1330), ("L", W + 20, H), ("L", -20, H), ("Z",))
    shape(canvas, top, "#a8674a")
    canvas.drawRect(box(-20, 1330, W + 40, 46), fill("#d9976a"))
    canvas.drawLine(-20, 1376, W + 20, 1376, stroke(width=6))
    canvas.drawRect(box(0, 1700, W, 26), fill(accent))


def boom_mic(canvas, x: float, y: float, side: int, size: float = 1.0) -> None:
    """A studio microphone pointing up at a mouth, on an arm from below."""
    canvas.save()
    canvas.translate(x, y)
    canvas.scale(size, size)
    arm = path(("M", 0, 50), ("Q", side * 40, 190, side * 170, 420))
    canvas.drawPath(arm, stroke(INK, 32))
    canvas.drawPath(arm, stroke("#6a6680", 18))
    canvas.rotate(side * -14)
    panel(canvas, box(-40, -62, 80, 130), 36, "#3a3648", 8)
    for i in range(3):
        canvas.drawLine(-26, -28 + i * 24, 26, -28 + i * 24, stroke("#8d8a9c", 6))
    canvas.restore()


def crowd(canvas, t: float, laugh: float, seed: int = 3) -> None:
    """The backs of the front rows, which bounce when they laugh."""
    import math

    rng = random.Random(seed)
    for row, (y, size, tone) in enumerate(((1690, 78, "#2a1c3a"), (1830, 98, "#180f24"))):
        for i in range(6 - row):
            x = (i + 0.5) * W / (6 - row) + rng.uniform(-22, 22) + row * 10
            pace, phase = rng.uniform(15, 21), rng.uniform(0, 6)
            up = abs(math.sin(t * pace / 2 + phase)) * 26 * laugh + math.sin(t * 1.3 + phase) * 3
            sway = math.sin(t * 7 + phase) * 7 * laugh
            style = rng.random()
            body = oval(x, y - up + size * 1.75, size * 1.55, size)
            canvas.drawOval(body, fill(tone))
            canvas.drawOval(oval(x + sway, y - up, size * 0.8, size * 0.92), fill(tone))
            if style < 0.3:
                canvas.drawCircle(x + sway, y - up - size * 1.02, size * 0.34, fill(tone))
            elif style < 0.6:
                canvas.drawOval(oval(x + sway, y - up + 14, size * 0.98, size * 1.05), fill(tone))
            # Someone throws a hand up on the biggest laughs.
            if laugh > 0.7 and style > 0.72:
                hand = path(("M", x + size, y + 60), ("Q", x + size * 1.7, y - 20,
                            x + size * 1.25 + sway, y - 110 - up))  # fmt: skip
                canvas.drawPath(hand, stroke(tone, 36))
