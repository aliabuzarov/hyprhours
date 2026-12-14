"""Top apps grouping + browser sites, with realistic (normalized, made-up) titles."""

import pytest

from hyprhours.report import is_browser, site_of, top_apps


@pytest.mark.parametrize("title, site", [
    # site in the suffix
    ("API design review - Claude", "Claude"),
    ("Refactor parser module - Claude", "Claude"),
    ("New chat - Claude", "Claude"),
    ("cooking basics - YouTube", "YouTube"),
    ("rust lifetimes - Google Search", "Google Search"),
    ("weather tomorrow - Google Search", "Google Search"),
    ("pasta recipes - Google Search", "Google Search"),
    # home pages: site first, tagline last
    ("Keyquest | A minimalistic, customizable typing game", "Keyquest"),
    ("Mapster by Acme - The Fastest Way To Plan A Trip", "Mapster by Acme"),
    # no separator -> full title
    ("YouTube", "YouTube"),
    ("Rezepte für Sonntag", "Rezepte für Sonntag"),
    ("budget-friendly hiking boots", "budget-friendly hiking boots"),  # hyphen, no spaces
    ("New Tab", "New Tab"),
    ("WhatsApp", "WhatsApp"),
    ("ChatGPT", "ChatGPT"),
    ("youtube.com", "youtube.com"),
    # other separators
    ("python - How to sort a dict - Stack Overflow", "Stack Overflow"),
    ("Release notes — Hyprland", "Hyprland"),
    (None, "(no title)"),
    ("", "(no title)"),
])
def test_site_of_real_titles(title, site):
    assert site_of(title) == site


@pytest.mark.parametrize("app_class, browser", [
    ("chromium", True), ("google-chrome", True), ("firefox", True),
    ("chrome-youtube.com__-Default", False),  # web apps are their own app
    ("Alacritty", False), (None, False),
])
def test_is_browser(app_class, browser):
    assert is_browser(app_class) is browser


ROWS = [  # (category, app_class, title, seconds) — a realistic browser mix
    ("uncategorized", "chromium", "API design review - Claude", 191),
    ("uncategorized", "chromium", "Refactor parser module - Claude", 151),
    ("uncategorized", "chromium", "Rezepte für Sonntag", 152),
    ("distraction", "chromium", "YouTube", 49),
    ("distraction", "chromium", "cooking basics - YouTube", 5),
    ("comms", "chromium", "WhatsApp", 23),
    ("coding", "Alacritty", "README.md build notes", 1254),
    ("coding", "Alacritty", "user@host:~", 95),
    ("music", "Spotify", "Spotify", 44),
]


def test_top_apps_one_row_per_app_with_split():
    apps = top_apps(ROWS, limit=10)
    assert [a.label for a in apps] == ["Alacritty", "chromium", "Spotify"]
    alacritty, chromium, spotify = apps
    assert alacritty.split() == [("coding", 1349)] and alacritty.children == []
    assert chromium.seconds == 571
    assert chromium.split() == [("uncategorized", 494), ("distraction", 54), ("comms", 23)]
    assert chromium.category == "uncategorized"


def test_browser_sites_nested_and_merged():
    chromium = top_apps(ROWS, limit=10)[1]
    assert [(s.label, s.seconds) for s in chromium.children] == [
        ("chromium › Claude", 342),              # two Claude tabs merged into one site
        ("chromium › Rezepte für Sonntag", 152),  # no suffix -> full title
        ("chromium › YouTube", 54),              # "YouTube" + "... - YouTube"
        ("chromium › WhatsApp", 23),
    ]
    assert chromium.children[2].split() == [("distraction", 54)]


def test_limits():
    apps = top_apps(ROWS, limit=2, sites=2)
    assert len(apps) == 2 and len(apps[1].children) == 2
