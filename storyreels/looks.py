"""What an animated clip can be made of: plain names and colors, so nothing needs to be installed."""

SKINS = ("#ffd9b8", "#f3bd8f", "#d9975f", "#a9683d", "#7a4527", "#5a321e")
HAIR_COLORS = ("#2b1d1a", "#5b3420", "#94552c", "#d9a441", "#c4512d", "#8a8792", "#3a2f55")
TOPS = ("#e8455a", "#2f7fd6", "#f0a02c", "#2fa77c", "#7d55c7", "#3b4256", "#e06f9f")

# Choices for each person, as the editor offers them.
HAIR = ("short", "swoop", "buzz", "curly", "cap", "long", "bob", "bun", "bald")
BEARDS = ("none", "stubble", "full", "moustache")
GLASSES = ("none", "round", "square")
CLOTHES = ("tee", "hoodie", "jacket", "shirt", "suit")
BUILDS = ("slim", "average", "large")

SETS = ("standup", "podcast")
# Where a line can be acted out. Empty stays on the set.
PLACES = ("office", "kitchen", "living room", "bedroom", "clinic", "restaurant", "store",
          "street", "car", "plain")  # fmt: skip
MOODS = ("neutral", "happy", "smug", "shocked", "angry", "sad", "tired")
PROPS = ("phone", "coffee", "beer", "pizza", "cheese", "money", "book")
CREATURES = ("fridge", "dog", "cat", "phone", "robot")

# The other person in an acted-out scene.
ROLES = {
    "friend": {},
    "partner": {"top": "tee"},
    "mom": {"hair": "bun", "hair_color": "#8a8792", "glasses": "round", "beard": "none",
            "top": "shirt", "top_color": "#e06f9f", "build": "average"},
    "dad": {"hair": "bald", "hair_color": "#8a8792", "beard": "moustache", "top": "shirt",
            "top_color": "#2fa77c", "build": "large"},
    "boss": {"hair": "swoop", "beard": "none", "top": "suit", "top_color": "#3b4256"},
    "doctor": {"glasses": "square", "top": "jacket", "top_color": "#eef2f5"},
    "stranger": {"hair": "cap", "top": "hoodie", "top_color": "#3b4256"},
}  # fmt: skip
OTHERS = (*ROLES, *CREATURES)
