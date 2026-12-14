"""Report helpers shared by `hyprhours today` / `top` and the web dashboard.

Top apps are grouped by app (one row each, with the category split inside the row);
browsers additionally get their sites as nested rows ("chromium › Claude").
"""

import re
from dataclasses import dataclass, field

BROWSERS = re.compile(
    r"^(chromium|google-chrome|chrome|brave-browser|firefox|librewolf|zen|vivaldi-stable|microsoft-edge)$",
    re.IGNORECASE,
)
_SEPARATOR = re.compile(r"\s+[-–—|]\s+")


def is_browser(app_class: str | None) -> bool:
    return bool(app_class and BROWSERS.match(app_class))


def site_of(title: str | None) -> str:
    """The site of a browser tab, from its (normalized) title.

    Usually the last ' - ' / ' | ' part: 'Refactor parser module - Claude' -> 'Claude'.
    Home pages often put the site first and a tagline last ('Keyquest | A minimalistic,
    customizable typing game'): if the last part reads like a sentence (>= 4 words) and the
    first part is short (<= 3 words), the first part wins. No separator -> the whole title.
    """
    if not title or not title.strip():
        return "(no title)"
    parts = [p for p in _SEPARATOR.split(title.strip()) if p]
    if len(parts) < 2:
        return title.strip()
    first, last = parts[0], parts[-1]
    if len(last.split()) >= 4 and len(first.split()) <= 3:
        return first
    return last


@dataclass
class AppRow:
    label: str
    seconds: float = 0.0
    categories: dict[str, float] = field(default_factory=dict)
    children: list["AppRow"] = field(default_factory=list)

    def add(self, category: str, seconds: float) -> None:
        self.seconds += seconds
        self.categories[category] = self.categories.get(category, 0.0) + seconds

    def split(self) -> list[tuple[str, float]]:
        """Categories inside this row, largest first."""
        return sorted(self.categories.items(), key=lambda kv: kv[1], reverse=True)

    @property
    def category(self) -> str:
        return self.split()[0][0]


def top_apps(rows, limit: int, sites: int = 5) -> list[AppRow]:
    """rows: (category, app_class, title, seconds). Apps by total time; each browser gets its
    top `sites` sites as children."""
    apps: dict[str, AppRow] = {}
    by_site: dict[str, dict[str, AppRow]] = {}
    for category, app_class, title, seconds in rows:
        name = app_class or "—"
        apps.setdefault(name, AppRow(name)).add(category, seconds)
        if is_browser(app_class):
            site = site_of(title)
            by_site.setdefault(name, {}).setdefault(site, AppRow(f"{name} › {site}")).add(category, seconds)
    ranked = sorted(apps.values(), key=lambda a: a.seconds, reverse=True)[:limit]
    for app in ranked:
        app.children = sorted(by_site.get(app.label, {}).values(), key=lambda a: a.seconds, reverse=True)[:sites]
    return ranked
