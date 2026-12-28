"""The story script: its shape, its validation, and the model that writes it."""

import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

MIN_WORDS, MAX_WORDS = 90, 230
CAPTION_LIMIT = 2200
HASHTAG_LIMIT = 5  # Instagram's own limit since December 2025


# Who can speak in each format. An animated clip is made from a recording, never written.
SPEAKERS = {
    "narrated": ("narrator",),
    "chat": ("me", "them"),
    "animated": ("a", "b", "c", "d"),
}


class StoryError(Exception):
    pass


@dataclass
class Line:
    speaker: str  # "narrator", "me" / "them" in a chat, or a cast id in an animated clip
    text: str


@dataclass
class Story:
    format: str
    title: str
    lines: list[Line]
    caption: str
    contact: str = ""
    hashtags: list[str] = field(default_factory=list)
    area: str = ""
    style: str = ""
    character: str = ""
    blend: list[str] = field(default_factory=list)  # the two ideas it was made from

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def full_caption(self) -> str:
        tags = " ".join(f"#{tag}" for tag in self.hashtags)
        room = CAPTION_LIMIT - len(tags) - 2
        return f"{self.caption[:room].rstrip()}\n\n{tags}".strip()


def _clean(text: object) -> str:
    """Collapse whitespace and drop characters the caption font cannot draw."""
    text = str(text or "").translate(str.maketrans("‘’“”–", "''\"\"-")).replace("—", ", ")
    text = "".join(c for c in text if c.isascii() or "\u00c0" <= c <= "\u017f" or c in "…€£")
    return re.sub(r"\s+([,.!?])", r"\1", " ".join(text.split()))


def parse(
    raw: dict, check_length: bool = True, limits: tuple[int, int] = (MIN_WORDS, MAX_WORDS)
) -> Story:
    """Turn a model reply, a saved story or a hand-written file into a Story."""
    if not isinstance(raw, dict):
        raise StoryError("the story is not a JSON object")
    fmt = raw.get("format")
    if fmt not in SPEAKERS:
        raise StoryError("format must be narrated or chat")
    speakers = SPEAKERS[fmt]

    lines = []
    for item in raw.get("lines") or []:
        if isinstance(item, str):
            item = {"speaker": "narrator", "text": item}
        if not isinstance(item, dict) or item.get("speaker") not in speakers:
            raise StoryError(f"every line needs a speaker from {', '.join(speakers)}")
        text = _clean(item.get("text"))
        if re.search(r"\w", text):
            lines.append(Line(item["speaker"], text))

    title = _clean(raw.get("title"))
    if not title or len(title) > 90:
        raise StoryError("title must be 1 to 90 characters")
    if len(lines) < (1 if fmt == "animated" else 3):
        raise StoryError("the story needs at least 3 lines")
    words = sum(len(line.text.split()) for line in lines)
    if check_length and not limits[0] <= words <= limits[1]:
        raise StoryError(f"the story has {words} words; it needs {limits[0]} to {limits[1]}")
    if fmt == "chat" and len({line.speaker for line in lines}) < 2:
        raise StoryError("a chat needs messages from both people")

    tags = [re.sub(r"\W", "", str(tag)) for tag in raw.get("hashtags") or []]
    return Story(
        format=fmt,
        title=title,
        lines=lines,
        caption=str(raw.get("caption") or title).strip(),
        contact=_clean(raw.get("contact")) or "Unknown",
        hashtags=[tag for tag in tags if tag][:HASHTAG_LIMIT],
        area=str(raw.get("area") or ""),
        style=str(raw.get("style") or ""),
        character=str(raw.get("character") or ""),
        blend=[str(idea) for idea in raw.get("blend") or []],
    )


def load(path: Path) -> Story:
    return parse(json.loads(path.read_text(encoding="utf-8")), check_length=False)


SYSTEM = """You write original fiction for short vertical videos. Reply with one JSON object only.

What makes these work:
- The title is the hook: a specific, strange or tense situation in under 14 words. No clickbait
  phrases such as "you won't believe".
- Start in the middle of the action. Every line must raise a question or answer one.
- Concrete details (a time, an object, an exact quote) instead of general feelings.
- One turn halfway through and a real payoff in the last line that changes how the start reads.
- Plain spoken English, short sentences, contractions. It will be read aloud.
- No emoji, hashtags or stage directions inside the story.

Limits: everything is invented. No real people, brands or tragedies, nothing sexual, no hate,
no self-harm, no graphic violence, no medical or money advice. Never retell or lightly change an
existing story, film, joke, urban legend or viral post."""

SHAPES = {
    "narrated": """JSON shape:
{"format": "narrated", "title": "...", "lines": ["...", "..."],
 "caption": "one or two sentences that invite a comment", "hashtags": ["...", "..."]}
Use COUNT lines of one or two sentences, WORDS words in total, in first person.""",
    "chat": """JSON shape:
{"format": "chat", "title": "...", "contact": "name shown at the top of the chat",
 "lines": [{"speaker": "them", "text": "..."}, {"speaker": "me", "text": "..."}],
 "caption": "one or two sentences that invite a comment", "hashtags": ["...", "..."]}
It is a text message conversation. Use COUNT messages of 1 to 14 words, WORDS words in total. The whole story must be clear from the messages alone.""",
}

# The usual number of words, and the words in a line or message.
WORDS = {"narrated": (130, 190), "chat": (110, 180)}
PER_LINE = {"narrated": 11, "chat": 7}


def shape(fmt: str, words: tuple[int, int]) -> str:
    low, high = (round(count / PER_LINE[fmt]) for count in words)
    text = SHAPES[fmt].replace("COUNT", f"{low} to {high}")
    return text.replace("WORDS", f"{words[0]} to {words[1]}")


class Writer:
    """Asks an OpenAI-compatible chat endpoint (DeepSeek by default) for stories."""

    def __init__(self, client: httpx.Client | None = None):
        self.base_url = os.environ.get("LLM_BASE_URL", "").strip() or "https://api.deepseek.com"
        self.model = os.environ.get("LLM_MODEL", "").strip() or "deepseek-flash"
        self.key = os.environ.get("LLM_API_KEY", "").strip()
        self.options: dict = {}  # extra settings for the request
        self.client = client or httpx.Client(timeout=300)

    def _ask(self, messages: list[dict]) -> str:
        if not self.key and "api.deepseek.com" in self.base_url:
            raise StoryError("LLM_API_KEY is not set, so no story can be written")
        response = self.client.post(
            f"{self.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.key}"} if self.key else {},
            json={
                "model": self.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                **self.options,
            },
        )
        if response.is_error:
            raise StoryError(f"{self.model} returned {response.status_code}: {response.text[:300]}")
        return response.json()["choices"][0]["message"]["content"] or ""

    def write(self, fmt: str, niche: str, avoid: list[str], attempts: int = 3, words=None) -> Story:
        """Write one story, sending validation problems back to the model to fix.

        `words` is the fewest and most words allowed, when the video needs a certain length.
        """
        prompt = f"Write one new story.\nNiche: {niche}\n\n{shape(fmt, words or WORDS[fmt])}"
        if avoid:
            prompt += "\n\nAlready used, so pick a clearly different premise:\n- " + "\n- ".join(
                avoid
            )
        used = {title.casefold() for title in avoid}

        def usable(raw: dict) -> Story:
            story = parse({**raw, "format": fmt}, limits=words or (MIN_WORDS, MAX_WORDS))
            if story.title.casefold() in used:
                raise StoryError("that title was already used")
            return story

        return self.ask_json(SYSTEM, prompt, usable, attempts)

    def ask_json(self, system: str, prompt: str, check: Callable, attempts: int = 3):
        """Ask for a JSON object and return check(object). Problems go back to the model."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        problem = ""
        for _ in range(attempts):
            reply = self._ask(messages)
            try:
                raw = json.loads(re.sub(r"^\s*```(?:json)?|```\s*$", "", reply))
                if not isinstance(raw, dict):
                    raise StoryError("the reply is not a JSON object")
                return check(raw)
            except (json.JSONDecodeError, StoryError) as error:
                problem = str(error)
                messages += [
                    {"role": "assistant", "content": reply.strip() or "{}"},
                    {"role": "user", "content": f"Problem: {problem}. Send the full JSON again."},
                ]
        raise StoryError(f"no usable reply after {attempts} tries: {problem}")
