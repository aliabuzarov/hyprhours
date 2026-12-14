import pytest

from hyprhours.titles import normalize


@pytest.mark.parametrize(
    "raw, expected",
    [
        # Claude Code in Alacritty: spinner frames and the idle marker are the same title
        ("◑ README.md build notes", "README.md build notes"),
        ("◐ README.md build notes", "README.md build notes"),
        ("✳ README.md build notes", "README.md build notes"),
        ("✶ README.md build notes", "README.md build notes"),
        # Braille spinners (npm, cargo, many TUIs), leading or trailing
        ("⠋ npm install", "npm install"),
        ("⣾⣽ building", "building"),
        ("cargo build ⠙", "cargo build"),
        # notification counters
        ("(3) Inbox", "Inbox"),
        ("[2] Inbox", "Inbox"),
        ("(99+) Inbox", "Inbox"),
        ("(4) WhatsApp - Chromium", "WhatsApp"),
        ("(3) WhatsApp - Chromium", "WhatsApp"),
        # YouTube tabs: keep "- YouTube" (rules match on it), drop counter + browser
        ("YouTube - Chromium", "YouTube"),
        ("(12) Lofi hip hop radio - beats to relax - YouTube - Chromium",
         "Lofi hip hop radio - beats to relax - YouTube"),
        ("(1) Calculus 1 Lecture 4 - YouTube - Google Chrome", "Calculus 1 Lecture 4 - YouTube"),
        # browser suffixes
        ("Refactor parser module - Claude - Chromium", "Refactor parser module - Claude"),
        ("New Tab - Chromium", "New Tab"),
        ("Reddit — Mozilla Firefox", "Reddit"),
        # mixed: glyph then counter
        ("● (2) main.py - Visual Studio Code", "main.py - Visual Studio Code"),
        # things that must NOT change
        ("Calculus (Lecture 3).pdf", "Calculus (Lecture 3).pdf"),
        ("Report 2024 (3) final", "Report 2024 (3) final"),
        ("Chromium - Wikipedia", "Chromium - Wikipedia"),
        ("Home", "Home"),
        ("Loading…", "Loading…"),
        # empty / decoration-only
        ("", None),
        (None, None),
        ("◐", None),
        ("  ", None),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected
