"""rules.yaml -> categorizer (query time) and title redaction (store time)."""

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULTS = Path(__file__).resolve().parent / "defaults" / "rules.yaml"
UNCATEGORIZED = "uncategorized"
IGNORE = "ignore"  # matched windows are left out of every report (e.g. the tracker's own dashboards)

# Rich color names; the TUI/web reuse them. Unknown categories cycle through EXTRA.
COLORS = {"coding": "green", "study": "blue", "distraction": "red", "comms": "yellow", "music": "magenta",
          "system": "cyan", "personal": "dark_orange", "career": "medium_purple",
          "writing": "wheat1", "creative": "hot_pink", "planning": "turquoise2",
          UNCATEGORIZED: "grey50", IGNORE: "grey30"}
EXTRA = ["cyan", "bright_green", "bright_blue", "bright_magenta", "bright_yellow"]


def rules_path() -> Path:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "hyprhours" / "rules.yaml"


_assigned: dict[str, str] = {}


def color(category: str) -> str:
    if category in COLORS:
        return COLORS[category]
    return _assigned.setdefault(category, EXTRA[len(_assigned) % len(EXTRA)])


def _regex(value, where: str) -> re.Pattern | None:
    if value is None:
        return None
    try:
        return re.compile(str(value), re.IGNORECASE)
    except re.error as e:
        raise ValueError(f"{where}: invalid regex {value!r}: {e}") from None


@dataclass
class Rule:
    category: str
    cls: re.Pattern | None
    title: re.Pattern | None

    def matches(self, app_class: str | None, title: str | None) -> bool:
        if self.cls and not self.cls.search(app_class or ""):
            return False
        if self.title and not self.title.search(title or ""):
            return False
        return True


class Rules:
    def __init__(self, data: dict, source: str = "rules.yaml") -> None:
        unknown = set(data) - {"rules", "redact_titles_for"}
        if unknown:
            raise ValueError(f"{source}: unknown top-level keys {sorted(unknown)}")
        self.rules: list[Rule] = []
        for i, r in enumerate(data.get("rules") or [], 1):
            where = f"{source} rule #{i}"
            if not isinstance(r, dict) or "category" not in r:
                raise ValueError(f"{where}: needs a `category`")
            if set(r) - {"category", "class", "title"}:
                raise ValueError(f"{where}: unknown keys {sorted(set(r) - {'category', 'class', 'title'})}")
            self.rules.append(Rule(str(r["category"]), _regex(r.get("class"), where), _regex(r.get("title"), where)))
        self.redact = [_regex(c, f"{source} redact_titles_for") for c in data.get("redact_titles_for") or []]
        self._cache: dict[tuple, str] = {}

    def categorize(self, app_class: str | None, title: str | None) -> str:
        key = (app_class, title)
        if key not in self._cache:
            self._cache[key] = next(
                (r.category for r in self.rules if r.matches(app_class, title)), UNCATEGORIZED
            )
        return self._cache[key]

    def redacts(self, app_class: str | None) -> bool:
        return any(p.search(app_class or "") for p in self.redact)


def load(path: Path | None = None) -> Rules:
    """Load the user's rules, creating them from the shipped defaults on first use."""
    path = path or rules_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DEFAULTS, path)
    return Rules(yaml.safe_load(path.read_text()) or {}, str(path))
