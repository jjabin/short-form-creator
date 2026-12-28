"""Loads config.yaml into typed settings and rejects mistakes early."""

import os
import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from .styles import AREAS, STYLES, Style

FORMATS = ("narrated", "chat")
PALETTES = ("ember", "ocean", "candy", "lime")
SCENES = ("rings", "rain", "road", "lanterns")


class ConfigError(Exception):
    pass


@dataclass
class Account:
    name: str
    handle: str
    niche: str
    formats: list[str] = field(default_factory=lambda: ["narrated"])
    voice: str = "am_michael"
    second_voice: str = "af_heart"
    speed: float = 1.12
    palette: str = "ember"
    post_times: list[str] = field(default_factory=list)
    timezone: str = "UTC"
    schedule: str = "fixed"
    scene: str = "rings"
    caption_words: int = 3
    areas: dict[str, str] = field(default_factory=dict)
    styles: dict[str, Style] = field(default_factory=dict)
    characters: dict[str, str] = field(default_factory=dict)  # recurring, by name
    seconds: list[float] = field(default_factory=list)  # shortest and longest video wanted
    blend: float = 0.0  # share of stories made by fusing two ideas, from 0 to 1
    approval: str = "manual"
    ai_label: bool = True
    backgrounds: Path | None = None
    music: Path | None = None
    style_menu: dict[str, Style] = field(default_factory=lambda: STYLES)  # every known style
    user_id_env: str = ""
    token_env: str = ""

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def dressed(self, style: str) -> "Account":
        """This account with a style's look and pace applied. Unknown styles change nothing."""
        chosen = self.style_menu.get(style)
        if not chosen:
            return self
        names = ("scene", "palette", "speed", "caption_words")
        return replace(self, **{n: getattr(chosen, n) for n in names if getattr(chosen, n)})

    def credentials(self) -> tuple[str, str]:
        """The Instagram user ID and token, read from the environment."""
        values = []
        for env in (self.user_id_env, self.token_env):
            value = os.environ.get(env, "").strip() if env else ""
            if not value:
                raise ConfigError(f"{self.name}: {env or 'instagram credentials'} is not set")
            values.append(value)
        return values[0], values[1]


@dataclass
class Team:
    """Settings for the experts who plan every account together."""

    direction: str = ""  # what you want, in your own words; every expert follows it
    meet_every_hours: float = 24
    rewrites: int = 2  # how often a story can be sent back before it is filmed
    trends: list[str] = field(default_factory=lambda: ["US"])  # Google Trends countries


@dataclass
class Config:
    data_dir: Path
    accounts: dict[str, Account]
    queue_size: int = 3
    team: Team | None = None

    def account(self, name: str) -> Account:
        try:
            return self.accounts[name]
        except KeyError:
            known = ", ".join(self.accounts)
            raise ConfigError(f"No account called {name!r}. Known accounts: {known}") from None


def _choose(name: str, kind: str, chosen: list, menu: dict) -> dict:
    if not isinstance(chosen, list):
        raise ConfigError(f"{name}: {kind} must be a list")
    if unknown := [str(c) for c in chosen if c not in menu]:
        raise ConfigError(
            f"{name}: unknown {kind} {', '.join(unknown)}. Choose from {', '.join(menu)}"
        )
    return {c: menu[c] for c in chosen}


def _styles(raw: dict) -> dict[str, Style]:
    styles = dict(STYLES)
    for name, settings in raw.items():
        try:
            style = replace(styles.get(name) or Style("narrated"), **(settings or {}))
        except TypeError as error:
            raise ConfigError(f"style {name}: {error}") from None
        if style.format not in FORMATS:
            raise ConfigError(f"style {name}: format must be one of {', '.join(FORMATS)}")
        if style.scene and style.scene not in SCENES:
            raise ConfigError(f"style {name}: scene must be one of {', '.join(SCENES)}")
        if style.palette and style.palette not in PALETTES:
            raise ConfigError(f"style {name}: palette must be one of {', '.join(PALETTES)}")
        styles[name] = style
    return styles


def _team(raw: dict | bool | None) -> Team | None:
    if not raw and raw != {}:
        return None
    try:
        team = Team(**(raw if isinstance(raw, dict) else {}))
        team.direction = str(team.direction or "").strip()
        team.meet_every_hours = float(team.meet_every_hours)
        team.rewrites = int(team.rewrites)
        team.trends = [str(country) for country in team.trends or []]
    except (TypeError, ValueError) as error:
        raise ConfigError(f"team: {error}") from None
    if team.meet_every_hours < 1 or team.rewrites < 0:
        raise ConfigError("team: meet_every_hours must be at least 1 and rewrites at least 0")
    return team


def _account(name: str, raw: dict, base: Path, areas: dict, styles: dict) -> Account:
    raw = dict(raw or {})
    instagram = raw.pop("instagram", None) or {}
    known = {f.name for f in fields(Account)} - {"name", "style_menu", "user_id_env", "token_env"}
    if unknown := set(raw) - known:
        raise ConfigError(f"{name}: unknown setting {', '.join(sorted(unknown))}")
    for key in ("handle", "niche"):
        if not raw.get(key):
            raise ConfigError(f"{name}: {key} is required")
    if raw.get("styles") and raw.get("formats"):
        raise ConfigError(f"{name}: use styles or formats, not both. Each style has a format")
    raw["areas"] = _choose(name, "areas", raw.get("areas") or [], areas)
    if raw.get("styles"):
        raw["styles"] = _choose(name, "styles", raw["styles"], styles)
        raw["formats"] = list(dict.fromkeys(s.format for s in raw["styles"].values()))
    else:
        raw.pop("styles", None)
    for key in ("backgrounds", "music"):
        if raw.get(key):
            raw[key] = base / raw[key]
            if not raw[key].is_dir():
                raise ConfigError(f"{name}: {key} folder {raw[key]} does not exist")

    account = Account(
        name=name,
        style_menu=styles,
        user_id_env=instagram.get("user_id_env", ""),
        token_env=instagram.get("token_env", ""),
        **raw,
    )
    if not account.formats or set(account.formats) - set(FORMATS):
        raise ConfigError(f"{name}: formats must be chosen from {', '.join(FORMATS)}")
    if not account.styles:
        plain = {"narrated": "classic", "chat": "texts"}
        account.styles = {plain[f]: styles[plain[f]] for f in account.formats}
    if account.scene not in SCENES:
        raise ConfigError(f"{name}: scene must be one of {', '.join(SCENES)}")
    if not isinstance(account.characters, dict) or not all(account.characters.values()):
        raise ConfigError(f"{name}: characters must be a list of name: description lines")
    account.characters = {str(k): str(v) for k, v in account.characters.items()}
    if account.seconds:
        try:
            shortest, longest = map(float, account.seconds)
        except (TypeError, ValueError):
            raise ConfigError(f"{name}: seconds must look like [61, 90]") from None
        if not 20 <= shortest < longest <= 180 or longest < shortest * 1.25:
            raise ConfigError(
                f"{name}: seconds must be between 20 and 180, with the longest at least 25% more"
            )
    if isinstance(account.blend, bool) or not isinstance(account.blend, (int, float)):
        raise ConfigError(f"{name}: blend must be a number from 0 to 1")
    if not 0 <= account.blend <= 1:
        raise ConfigError(f"{name}: blend must be a number from 0 to 1")
    if account.schedule not in ("fixed", "team"):
        raise ConfigError(f"{name}: schedule must be fixed or team")
    if account.palette not in PALETTES:
        raise ConfigError(f"{name}: palette must be one of {', '.join(PALETTES)}")
    if account.approval not in ("manual", "auto"):
        raise ConfigError(f"{name}: approval must be manual or auto")
    for time in account.post_times:
        # Unquoted 12:30 reaches us as the integer 750, so insist on strings.
        if not isinstance(time, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
            raise ConfigError(f'{name}: post_times must look like "09:30", in quotes')
    try:
        ZoneInfo(account.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"{name}: unknown timezone {account.timezone!r}") from None
    return account


def load(path: Path) -> Config:
    if not path.is_file():
        raise ConfigError(f"{path} not found. Copy config.example.yaml to config.yaml first.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    base = path.resolve().parent
    areas = {**AREAS, **{k: str(v) for k, v in (raw.get("areas") or {}).items()}}
    styles = _styles(raw.get("styles") or {})
    accounts = {
        name: _account(name, settings, base, areas, styles)
        for name, settings in (raw.get("accounts") or {}).items()
    }
    if not accounts:
        raise ConfigError("config.yaml has no accounts")
    return Config(
        data_dir=base / raw.get("data_dir", "data"),
        accounts=accounts,
        queue_size=int(raw.get("queue_size", 3)),
        team=_team(raw.get("team")) if "team" in raw else None,
    )
