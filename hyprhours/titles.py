"""Title normalization: strip volatile decorations so cosmetic title changes don't split intervals."""

import re

# Spinner / progress / status glyphs that terminals and TUIs put around titles:
# Braille spinners, circle/quadrant spinners, Claude Code's ✳✶✻✽✢·, unsaved-file dots, hourglasses, bars.
_GLYPHS = "⠀-⣿◐◑◒◓◴◵◶◷◰◱◲◳◜◝◞◟✳✶✻✽✢·•●○◉⏳⌛▁▂▃▄▅▆▇█"

# Leading run of glyphs and notification counters: "◐ ", "(3) ", "[2] ", "(99+) ", in any mix.
_PREFIX = re.compile(rf"^(?:(?:[{_GLYPHS}]|\(\d+\+?\)|\[\d+\+?\])\s*)+")
_SUFFIX_GLYPHS = re.compile(rf"\s*[{_GLYPHS}]+$")
_BROWSER_SUFFIX = re.compile(
    r"\s+[-–—]\s+(?:Chromium|Google Chrome|(?:Mozilla )?Firefox|Brave|Vivaldi)$"
)


def normalize(title: str | None) -> str | None:
    """'(3) Lofi radio - YouTube - Chromium' -> 'Lofi radio - YouTube'; '' / glyph-only -> None."""
    if not title:
        return None
    t = _SUFFIX_GLYPHS.sub("", title.strip())
    t = _BROWSER_SUFFIX.sub("", t)
    t = _PREFIX.sub("", t).strip()
    return t or None
