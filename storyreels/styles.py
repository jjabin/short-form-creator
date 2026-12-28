"""The menu the team picks from: what stories are about (areas) and how they are told (styles).

Both are plain data. config.yaml can change any entry here or add new ones.
"""

from dataclasses import dataclass

AREAS = {
    "horror": "creepy first-person encounters and night-shift stories with a twist",
    "revenge": "petty, clever and harmless revenge on someone who had it coming",
    "family": "family secrets, weddings, inheritances and in-laws who go too far",
    "dating": "dates and relationships that take a turn nobody expected",
    "work": "terrible bosses, strange customers and quitting in style",
    "mystery": "small everyday mysteries with clues the viewer can solve before the end",
    "kindness": "strangers being unexpectedly good to each other, with a last line that lands",
    "scifi": "one impossible thing happens in an otherwise ordinary life",
}


@dataclass(frozen=True)
class Style:
    """How a video is told and how it looks. Empty settings leave the account's own choice."""

    format: str  # narrated or chat
    writing: str = ""  # what the writer is told
    scene: str = ""
    palette: str = ""
    speed: float = 0.0
    caption_words: int = 0  # how many words are on screen at once


STYLES = {
    "classic": Style("narrated"),
    "texts": Style("chat"),
    "slowburn": Style(
        "narrated",
        "Slow burn. Quiet, precise details that are each a little more wrong than the last. "
        "Never name the threat. The last line makes it clear what it was.",
        scene="rain",
        speed=1.02,
    ),
    "rapidfire": Style(
        "narrated",
        "Rapid fire and funny. Very short sentences, one absurd escalation per line, dry delivery.",
        scene="rings",
        speed=1.25,
        caption_words=1,
    ),
    "rules": Style(
        "narrated",
        "Told as a numbered list of rules or notes someone was given. Each one hints at why the "
        "one before it exists, and the last one changes what all of them mean.",
        scene="road",
    ),
    "verdict": Style(
        "narrated",
        "A dispute where both sides have a real point. Tell it fairly, reveal one fact late that "
        "complicates it, and end by asking who was wrong. Viewers should honestly disagree.",
        scene="road",
        caption_words=2,
    ),
    "confession": Style(
        "narrated",
        "An intimate confession, as if to one trusted friend. The narrator admits something small "
        "first and the real thing last.",
        scene="lanterns",
        speed=1.05,
    ),
    "wrongnumber": Style(
        "chat",
        "It starts as a wrong number or a message meant for someone else, and neither person can "
        "stop replying.",
        scene="lanterns",
    ),
    "livetexts": Style(
        "chat",
        "Texts sent while something is happening right now. The gap between what one person knows "
        "and what the other can see drives the tension.",
        scene="rain",
    ),
}
