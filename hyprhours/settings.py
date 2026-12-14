"""~/.config/hyprhours/settings.toml: values chosen by `hyprhours setup` (e.g. the Waybar signal)."""

import json
import os
import tomllib
from pathlib import Path

DEFAULTS = {"waybar_signal": 11}


def path() -> Path:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "hyprhours" / "settings.toml"


def load() -> dict:
    try:
        data = tomllib.loads(path().read_text())
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    return {**DEFAULTS, **data}


def save(values: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Written by `hyprhours setup`; safe to edit."]
    lines += [f"{k} = {json.dumps(v)}" for k, v in sorted(values.items())]  # ints/strings/bools
    p.write_text("\n".join(lines) + "\n")
