"""Loads config.yaml into typed settings and rejects mistakes early."""

import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

FORMATS = ("narrated", "chat")
PALETTES = ("ember", "ocean", "candy", "lime")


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
    approval: str = "manual"
    ai_label: bool = True
    backgrounds: Path | None = None
    music: Path | None = None
    user_id_env: str = ""
    token_env: str = ""

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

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
class Config:
    data_dir: Path
    accounts: dict[str, Account]
    queue_size: int = 3

    def account(self, name: str) -> Account:
        try:
            return self.accounts[name]
        except KeyError:
            known = ", ".join(self.accounts)
            raise ConfigError(f"No account called {name!r}. Known accounts: {known}") from None


def _account(name: str, raw: dict, base: Path) -> Account:
    raw = dict(raw or {})
    instagram = raw.pop("instagram", None) or {}
    known = {f.name for f in fields(Account)} - {"name", "user_id_env", "token_env"}
    if unknown := set(raw) - known:
        raise ConfigError(f"{name}: unknown setting {', '.join(sorted(unknown))}")
    for key in ("handle", "niche"):
        if not raw.get(key):
            raise ConfigError(f"{name}: {key} is required")
    for key in ("backgrounds", "music"):
        if raw.get(key):
            raw[key] = base / raw[key]
            if not raw[key].is_dir():
                raise ConfigError(f"{name}: {key} folder {raw[key]} does not exist")

    account = Account(
        name=name,
        user_id_env=instagram.get("user_id_env", ""),
        token_env=instagram.get("token_env", ""),
        **raw,
    )
    if not account.formats or set(account.formats) - set(FORMATS):
        raise ConfigError(f"{name}: formats must be chosen from {', '.join(FORMATS)}")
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
    accounts = {
        name: _account(name, settings, base)
        for name, settings in (raw.get("accounts") or {}).items()
    }
    if not accounts:
        raise ConfigError("config.yaml has no accounts")
    return Config(
        data_dir=base / raw.get("data_dir", "data"),
        accounts=accounts,
        queue_size=int(raw.get("queue_size", 3)),
    )
