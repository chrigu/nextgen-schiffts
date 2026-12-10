"""The config file: one place and display defaults.

Location: $SCHIFFTS_CONFIG, else $XDG_CONFIG_HOME/schiffts/config.toml, else
~/.config/schiffts/config.toml.

    [place]
    name = "Zürich (ZH)"
    lat = 47.3769
    lon = 8.5417

    [display]
    hours = 2
    past = 0.5

Read with tomllib; written by a minimal writer for exactly these keys (other
keys and comments are not kept when the file is saved).
"""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from schiffts.geo import Place

DEFAULT_HOURS = 2.0
DEFAULT_PAST = 0.5
MAX_HOURS = 30.0  # forecasts reach ~28 h ahead
MAX_PAST = 6.0    # measurements go back ~6 h


class ConfigError(Exception):
    """The config file cannot be read or has invalid values."""


@dataclass(frozen=True)
class Config:
    place: Place | None = None
    hours: float = DEFAULT_HOURS
    past: float = DEFAULT_PAST


def config_path() -> Path:
    env = os.environ.get("SCHIFFTS_CONFIG")
    if env:
        return Path(env)
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "schiffts" / "config.toml"


def check_hours(hours: float) -> float:
    if not (math.isfinite(hours) and 0 < hours <= MAX_HOURS):
        raise ValueError(f"hours must be more than 0 and at most {MAX_HOURS:g}, not {hours:g}")
    return float(hours)


def check_past(past: float) -> float:
    if not (math.isfinite(past) and 0 <= past <= MAX_PAST):
        raise ValueError(f"past must be between 0 and {MAX_PAST:g}, not {past:g}")
    return float(past)


def _number(table: dict, key: str, where: str) -> float | None:
    v = table.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError(f"{where}.{key} must be a number, not {v!r}")
    return float(v)


def _table(data: dict, key: str) -> dict:
    v = data.get(key, {})
    if not isinstance(v, dict):
        raise ConfigError(f"[{key}] must be a table")
    return v


def parse(data: dict) -> Config:
    """Config from parsed TOML. Raises ConfigError (without the file name)."""
    place_t, display_t = _table(data, "place"), _table(data, "display")
    place = None
    if place_t:
        name = place_t.get("name")
        lat, lon = _number(place_t, "lat", "place"), _number(place_t, "lon", "place")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("place.name must be a non-empty string")
        if lat is None or lon is None:
            raise ConfigError("[place] needs lat and lon")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ConfigError(f"invalid coordinates: lat {lat}, lon {lon}")
        place = Place(name.strip(), lat, lon)
    hours = _number(display_t, "hours", "display")
    past = _number(display_t, "past", "display")
    try:
        hours = DEFAULT_HOURS if hours is None else check_hours(hours)
        past = DEFAULT_PAST if past is None else check_past(past)
    except ValueError as e:
        raise ConfigError(f"display.{e}") from None
    return Config(place, hours, past)


def load(path: Path | None = None) -> Config:
    """The config; defaults (and no place) if the file does not exist."""
    path = config_path() if path is None else path
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from None
    try:
        return parse(data)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


def toml_string(s: str) -> str:
    """A TOML basic string: escapes backslash, quote and control characters."""
    out = []
    for ch in s:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _toml_number(v: float) -> str:
    if not math.isfinite(v):
        raise ValueError(f"cannot write {v} to the config")
    return f"{v:g}" if v == int(v) and abs(v) < 1e15 else repr(float(v))


def dumps(cfg: Config) -> str:
    lines = []
    if cfg.place:
        lines += ["[place]",
                  f"name = {toml_string(cfg.place.name)}",
                  f"lat = {_toml_number(cfg.place.lat)}",
                  f"lon = {_toml_number(cfg.place.lon)}",
                  ""]
    lines += ["[display]",
              f"hours = {_toml_number(cfg.hours)}",
              f"past = {_toml_number(cfg.past)}"]
    return "\n".join(lines) + "\n"


def save(cfg: Config, path: Path | None = None) -> Path:
    """Write the config atomically; returns the path."""
    path = config_path() if path is None else path
    text = dumps(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        raise ConfigError(f"cannot write {path}: {e}") from None
    return path
