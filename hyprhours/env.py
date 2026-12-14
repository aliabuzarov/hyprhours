"""Detect the desktop's pieces (terminal, browser, uwsm...) instead of hardcoding them."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def has(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def executable() -> str:
    """Absolute path of the `hyprhours` command, for the configs `setup` writes."""
    found = shutil.which("hyprhours")
    if found:
        return os.path.abspath(found)  # tidy 'a/../bin' PATH entries, but keep the stable symlink
    return str(Path(sys.argv[0]).resolve())


def launch_prefix() -> list[str]:
    """Under uwsm (e.g. Omarchy) apps run in their own systemd scope; elsewhere start them directly."""
    return ["uwsm-app", "--"] if has("uwsm-app") else []


def spawn(argv: list[str]) -> None:
    """Start a long-running program detached from this process (it outlives the CLI)."""
    subprocess.Popen(launch_prefix() + argv, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- terminal --------------------------------------------------------------------------------

# terminal binary -> argv that runs `cmd` in a new window whose class/app-id is `app_id`
TERMINALS = {
    "alacritty": lambda app_id, cmd: ["alacritty", "--class", app_id, "-e", *cmd],
    "kitty": lambda app_id, cmd: ["kitty", "--class", app_id, *cmd],
    "foot": lambda app_id, cmd: ["foot", "--app-id", app_id, *cmd],
    "ghostty": lambda app_id, cmd: ["ghostty", f"--class={app_id}", "-e", *cmd],
    "wezterm": lambda app_id, cmd: ["wezterm", "start", "--class", app_id, "--", *cmd],
}


def terminal_command(app_id: str, cmd: list[str]) -> list[str] | None:
    """How to open `cmd` in a terminal window with class `app_id` (None: no known terminal)."""
    if has("xdg-terminal-exec"):  # honors the user's configured terminal (Omarchy, many distros)
        return ["xdg-terminal-exec", f"--app-id={app_id}", "-e", *cmd]
    preferred = Path(os.environ.get("TERMINAL", "")).name
    if preferred in TERMINALS and has(preferred):
        return TERMINALS[preferred](app_id, cmd)
    for name, build in TERMINALS.items():
        if has(name):
            return build(app_id, cmd)
    return None


# --- browser ---------------------------------------------------------------------------------

# Chromium-family browsers support --app=URL (a window without tabs/toolbar)
APP_MODE_BROWSERS = ["chromium", "google-chrome-stable", "google-chrome", "brave", "brave-browser",
                     "vivaldi-stable", "vivaldi", "microsoft-edge-stable", "helium"]


def _desktop_exec(desktop_id: str) -> str | None:
    """First word of Exec= in the .desktop file (e.g. 'chromium.desktop' -> 'chromium')."""
    data_dirs = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share"),
                 *os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")]
    for d in data_dirs:
        f = Path(d) / "applications" / desktop_id
        if f.is_file():
            m = re.search(r"^Exec=(\S+)", f.read_text(errors="replace"), re.MULTILINE)
            if m:
                return Path(m.group(1)).name
    return None


def default_browser() -> str | None:
    try:
        desktop_id = subprocess.run(["xdg-settings", "get", "default-web-browser"],
                                    capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return _desktop_exec(desktop_id) if desktop_id else None


def browser_app_command(url: str) -> list[str]:
    """Open `url` as an app window: the default browser if it supports --app, else any
    installed Chromium-family browser, else a normal tab via xdg-open."""
    default = default_browser()
    if default in APP_MODE_BROWSERS and has(default):
        return [default, f"--app={url}"]
    for name in APP_MODE_BROWSERS:
        if has(name):
            return [name, f"--app={url}"]
    return ["xdg-open", url]


# --- windows (Hyprland) -----------------------------------------------------------------------

def focus_window(class_re: str | None = None, title_re: str | None = None) -> bool:
    """Focus the first window whose class or title matches; False if there is none."""
    try:
        out = subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5).stdout
        clients = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    for c in clients:
        if (class_re and re.search(class_re, c.get("class", ""))) or (title_re and re.search(title_re, c.get("title", ""))):
            subprocess.run(["hyprctl", "dispatch", "focuswindow", f"address:{c['address']}"],
                           capture_output=True, timeout=5)
            return True
    return False
