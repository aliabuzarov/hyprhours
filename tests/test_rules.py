import pytest

from hyprhours import rules
from hyprhours.rules import UNCATEGORIZED, Rules


@pytest.fixture(scope="module")
def default_rules():
    return rules.load(rules.DEFAULTS)


@pytest.mark.parametrize(
    "app_class, title, category",
    [
        # realistic classes/titles
        ("Alacritty", "README.md build notes", "coding"),
        ("chromium", "YouTube", "distraction"),
        ("chromium", "cooking basics - YouTube", "distraction"),
        ("chromium", "WhatsApp", "comms"),
        # web apps (omarchy-launch-webapp)
        ("chrome-youtube.com__-Default", "YouTube", "distraction"),
        ("chrome-youtube.com__-Default", "YouTube", "distraction"),
        ("chrome-x.com__-Default", "Home / X", "distraction"),
        ("chrome-x.com__-Default", "Home / X", "distraction"),
        ("chrome-web.whatsapp.com__-Default", "WhatsApp", "comms"),
        ("chrome-messages.google.com__web_conversations-Default", "Messages", "comms"),
        # study wins over distraction (first match)
        ("chromium", "Calculus 1 Lecture 4 - YouTube", "study"),
        ("org.gnome.Evince", "notes.pdf", "study"),
        ("chromium", "week3_slides.pdf", "study"),
        # other defaults
        ("chromium", "Home / X", "distraction"),
        ("chromium", "hyprwm/Hyprland: Dynamic tiling - GitHub", "coding"),
        ("code-oss", "main.py - project", "coding"),
        ("steam_app_123456", "Some Game", "distraction"),
        ("org.telegram.desktop", "Telegram", "comms"),
        # case-insensitive, None-safe
        ("ALACRITTY", None, "coding"),
        (None, None, UNCATEGORIZED),
        # terminals/editors stay coding even with distracting titles
        ("Alacritty", "yt-dlp https://youtube.com/watch?v=abc", "coding"),
        ("Alacritty", "x", "coding"),
        # AI assistants & dev sites (by the tab's site part), even with distracting words
        ("chromium", "Refactor parser module - Claude", "coding"),
        ("chromium", "New chat - Claude", "coding"),
        ("chromium", "YouTube API question - Claude", "coding"),
        ("chromium", "Claude", "coding"),
        ("chromium", "ChatGPT", "coding"),
        ("chromium", "Sorting a list - ChatGPT", "coding"),
        ("chromium", "GitHub - hyprwm/Hyprland: Dynamic tiling Wayland compositor", "coding"),
        ("chromium", "Fix crash · Issue #42 · hyprwm/Hyprland · GitHub", "coding"),
        ("chromium", "python - How to sort a dict - Stack Overflow", "coding"),
        ("chrome-chatgpt.com__-Default", "ChatGPT", "coding"),
        ("chromium", "Claude Monet paintings - Wikipedia", UNCATEGORIZED),
        # music, and the tracker's own dashboards are ignored
        ("Spotify", "Spotify", "music"),
        ("Spotify", "Some Artist - Some Song", "music"),
        ("hyprhours", "Alacritty", "ignore"),
        ("chrome-127.0.0.1__-Default", "hyprhours · Today", "ignore"),
        ("chromium", "localhost:5173 - my app", "coding"),  # your own dev server still counts
        # system upkeep, typing practice, and New Tab ignored
        ("org.omarchy.btop", "Alacritty", "system"),
        ("org.omarchy.impala", "Alacritty", "system"),
        ("org.omarchy.wiremix", "Alacritty", "system"),
        ("org.omarchy.lazydocker", "Alacritty", "coding"),   # dev tool stays coding
        ("org.omarchy.cliamp", "Alacritty", "music"),
        ("chromium", "Speedtest - check your internet speed", "system"),
        ("chromium", "internet speed test - Google Search", "system"),
        ("chromium", "Monkeytype", "study"),
        ("chromium", "New Tab", "ignore"),
        ("chromium", "New Tab page design ideas", UNCATEGORIZED),  # anchored: only the empty tab
        # main apps (real window classes) — class beats a distracting title
        ("md.obsidian.Obsidian", "YouTube ideas - vault", "writing"),
        ("obsidian", "Daily note", "writing"),
        ("obsidian", "Calculus notes", "study"),            # study keywords still win
        ("Typora", "README.md", "writing"),
        ("libreoffice-writer", "report.odt", "writing"),
        ("chromium", "Essay draft - Google Docs", "writing"),
        ("chrome-figma.com__-Default", "Landing page", "creative"),
        ("chromium", "Logo ideas – Figma", "creative"),
        ("org.kde.kdenlive", "project_01.kdenlive", "creative"),
        ("com.obsproject.Studio", "OBS 31.0", "creative"),
        ("chrome-app.hey.com__calendar_weeks_-Default", "Calendar", "planning"),
        ("chrome-launchpad.37signals.com__-Default", "Basecamp", "planning"),
        ("chrome-app.fizzy.do__-Default", "Fizzy", "planning"),
        ("chrome-app.hey.com__-Default", "Imbox", "comms"),
        ("chrome-app.zoom.us__-Default", "Zoom Meeting", "comms"),
        ("chrome-photos.google.com__-Default", "Photos", "personal"),
        ("chrome-maps.google.com__-Default", "Google Maps", "personal"),
        ("org.gnome.Nautilus", "Downloads", "system"),
        ("1Password", None, "system"),
        ("TUI.float", "dust", "system"),
        ("chrome-grok.com__-Default", "Grok", "coding"),
        ("chromium", "Regex question - Grok", "coding"),
        # no false positives from substrings / case
        ("chromium", "x", UNCATEGORIZED),
        ("chrome-dropbox.com__-Default", "Dropbox", UNCATEGORIZED),
        ("chromium", "Xcode release notes", UNCATEGORIZED),
        ("chromium", "Example Domain", UNCATEGORIZED),
    ],
)
def test_default_categories(default_rules, app_class, title, category):
    assert default_rules.categorize(app_class, title) == category


def test_first_match_wins_and_both_fields_must_match():
    r = Rules({"rules": [
        {"category": "a", "class": "chromium", "title": "docs"},
        {"category": "b", "class": "chromium"},
        {"category": "c", "title": "docs"},
    ]})
    assert r.categorize("chromium", "Python docs") == "a"
    assert r.categorize("chromium", "News") == "b"
    assert r.categorize("firefox", "Python docs") == "c"


def test_rule_without_patterns_is_catch_all():
    assert Rules({"rules": [{"category": "other"}]}).categorize("x", "y") == "other"


def test_redaction(default_rules):
    assert default_rules.redacts("1Password")
    assert default_rules.redacts("signal")
    assert not default_rules.redacts("signal-desktop-beta")  # ^signal$ is anchored
    assert not default_rules.redacts("chromium")
    assert not default_rules.redacts(None)


@pytest.mark.parametrize("data, message", [
    ({"rules": [{"class": "x"}]}, "needs a `category`"),
    ({"rules": [{"category": "a", "clas": "x"}]}, "unknown keys"),
    ({"rules": [{"category": "a", "title": "("}]}, "invalid regex"),
    ({"rule": []}, "unknown top-level keys"),
])
def test_invalid_rules_have_clear_errors(data, message):
    with pytest.raises(ValueError, match=message):
        Rules(data)


def test_load_creates_user_file_from_defaults(tmp_path):
    path = tmp_path / "hyprhours" / "rules.yaml"
    r = rules.load(path)
    assert path.read_text() == rules.DEFAULTS.read_text()
    assert r.categorize("Alacritty", "x") == "coding"
