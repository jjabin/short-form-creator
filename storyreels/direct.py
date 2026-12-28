"""Decides how each line of an animated clip is acted out.

The story model reads the whole bit and directs it. Without a model, a few plain words in the lines
are enough to pick places and props, and everything can be changed in the editor.
"""

import re

from . import looks
from .listen import Turn
from .story import StoryError, Writer

_PLACE_WORDS = {
    "office": r"office|meeting|boss|coworkers?|desk|interview|at work|zoom|email",
    "kitchen": r"kitchen|fridge|cook(?:ing|ed)?|oven|dishes|microwave|cheese|breakfast",
    "bedroom": r"bed|bedroom|sleep(?:ing)?|asleep|woke|wake up|pillow|three in the morning|at 3",
    "living room": r"couch|sofa|tv|television|living room|my mom'?s house|netflix|at home",
    "clinic": r"doctor|therapist|therapy|hospital|nurse|dentist|appointment",
    "restaurant": r"restaurant|waiter|waitress|menu|dinner|first date|bar|bartender",
    "store": r"store|cashier|groceries|grocery|aisle|walmart|target|costco|checkout",
    "car": r"car|driv(?:e|ing)|drove|traffic|uber|highway|parking",
    "street": r"street|walk(?:ing|ed)? (?:down|home)|sidewalk|neighbor|outside|bus",
}
_OTHER_WORDS = {
    "fridge": r"fridge|refrigerator", "dog": r"dog|puppy", "cat": r"cat|kitten",
    "phone": r"siri|my phone", "robot": r"robot|alexa|chatgpt|a\.?i\.?",
    "mom": r"mom|mother|grandma|mama", "dad": r"dad|father|grandpa", "boss": r"boss|manager",
    "doctor": r"doctor|therapist|dentist|nurse",
    "partner": r"wife|husband|girlfriend|boyfriend|date",
    "stranger": r"stranger|cop|cashier|waiter|bartender|neighbor|this guy|some guy|a guy",
}  # fmt: skip
_PROP_WORDS = {
    "phone": r"text(?:s|ed|ing)?|call(?:s|ed)|photo|picture|phone|email", "coffee": r"coffee|latte",
    "beer": r"beer|drunk|drink(?:s|ing)?", "pizza": r"pizza", "cheese": r"cheese",
    "money": r"money|dollars?|\$\d+\S*|rent|paid|pay(?:ing)?", "book": r"book|diary",
}  # fmt: skip
_QUOTE = r"(?:he|she|it|they|\w+) (?:said|says|goes|told me|asked|was like|is like)\b"


def _find(menu: dict[str, str], text: str) -> str:
    return next(
        (name for name, words in menu.items() if re.search(rf"(?<!\w)(?:{words})(?!\w)", text)), ""
    )


def by_words(turns: list[Turn], stage: str) -> list[dict]:
    """Act out the lines that name a place, and come back to the set for the rest."""
    shots, run = [], 0
    for i, turn in enumerate(turns):
        text = turn.text.lower()
        place, other = _find(_PLACE_WORDS, text), _find(_OTHER_WORDS, text)
        prop = _find(_PROP_WORDS, text)
        # Open and close on the person talking, and never stay away from them for long.
        away = 0 < i < len(turns) - 1 and run < 3 and (place or (run and other))
        run = run + 1 if away else 0
        if not away:
            shots.append({})
            continue
        quote = re.search(_QUOTE, text) and not re.search(r"\bi (?:said|say|go|was like)\b", text)
        shots.append(
            {
                "place": place or shots[-1].get("place") or "plain",
                "other": other,
                "voice": "other" if other and quote else "self",
                "prop": "" if quote or prop == other else prop,
            }
        )
    return shots


SYSTEM = f"""You direct animated comedy shorts. You get the transcript of a real recording, line by
line, and choose the pictures. The sound never changes. Reply with one JSON object only:
{{"title": "...", "caption": "...", "hashtags": ["...", "..."],
 "shots": [{{"line": 1, "place": "kitchen", "other": "mom", "voice": "self", "mood": "shocked",
 "prop": ""}}]}}

- title: the setup in under 10 words, shown over the first seconds. Never give away a punchline.
- caption: one or two sentences for Instagram that invite a comment.
- shots: one entry for each line that is acted out or needs a mood. Lines left out stay on the set.
- place: "" stays on the set with the person talking, or one of: {", ".join(looks.PLACES)}.
  "plain" is a colorful backdrop for things that happen nowhere in particular.
- other: who else is in an acted-out scene, or "". One of: {", ".join(looks.OTHERS)}.
- voice: "other" when the line quotes the other character, so that their lips move. Else "self".
- mood: the face of whoever is talking. One of: {", ".join(looks.MOODS)}.
- prop: what the person talking holds, or "". One of: {", ".join(looks.PROPS)}.

What works: act out what the words describe, so that someone watching without sound can follow.
Keep a scene for as long as the story stays there. Return to the set for opinions and for most
punchlines, because the face sells them. Use the same other character for the same person."""


def by_model(turns: list[Turn], stage: str, writer: Writer) -> dict:
    listing = "\n".join(
        f"{i}. [person {turn.speaker + 1}] {turn.text}" for i, turn in enumerate(turns, 1)
    )

    def check(raw: dict) -> dict:
        shots: list[dict] = [{} for _ in turns]
        for shot in raw.get("shots") or []:
            if not isinstance(shot, dict) or shot.get("line") not in range(1, len(turns) + 1):
                raise StoryError(f"every shot needs a line from 1 to {len(turns)}")
            menus = {"place": looks.PLACES, "other": looks.OTHERS, "voice": ("self", "other"),
                     "mood": looks.MOODS, "prop": looks.PROPS}  # fmt: skip
            for key, menu in menus.items():
                if shot.get(key) and shot[key] not in menu:
                    raise StoryError(f"{key} must be one of {', '.join(menu)}")
            shots[shot["line"] - 1] = {key: shot.get(key) or "" for key in menus}
        title = str(raw.get("title") or "").strip()
        if not 0 < len(title) <= 90:
            raise StoryError("title must be 1 to 90 characters")
        tags = raw.get("hashtags")
        return {
            "title": title,
            "caption": str(raw.get("caption") or title),
            "hashtags": tags if isinstance(tags, list) else [],
            "shots": shots,
        }

    kind = "stand-up set" if stage == "standup" else "podcast"
    return writer.ask_json(SYSTEM, f"The recording is a {kind}.\n\n{listing}", check)
