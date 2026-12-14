# hyprhours: contributor guide

Screen Time for Hyprland. This file explains how hyprhours is built and *why*, for human
contributors and AI coding assistants. User docs are in README.md. Personal notes go in
`CLAUDE.local.md`, which is gitignored.

## Ground rules

1. **Local and private.** There's no network code apart from the web dashboard, which binds
   **127.0.0.1 only**. There's no telemetry. Never commit real window titles: tests use made-up
   ones.
2. **Event-driven and light.** No busy loops or polling. The daemon wakes on Hyprland events
   plus a 30 s heartbeat. Budget: daemon RSS < 30 MB (`ps -o rss,cmd`). `hyprhours daemon` is
   dispatched in `hyprhours/__init__.py` *before* Typer/Rich are imported, and SQLite's page
   cache is capped at 512 KB.
3. **User configs are only touched by `hyprhours setup …` / `uninstall`:**
   - **Plan, then apply:** changes are planned first; `--dry-run` prints the diff.
   - **Back up:** the folder is copied to `~/.config/<name>.bak-<timestamp>` before writing.
   - **Marked blocks:** every edit is a `>>> hyprhours >>>` … `<<< hyprhours <<<` block, or a
     single `custom/hyprhours` / `#custom-hyprhours` token. Setup is idempotent, and uninstall
     restores files byte for byte; `tests/test_setup.py` checks both.
4. **Detect, don't hardcode** (`hyprhours/env.py`). This covers the terminal
   (xdg-terminal-exec → `$TERMINAL` → known ones), the browser (default if Chromium-family →
   any Chromium-family → xdg-open), uwsm (`uwsm-app --` prefix if present) and window focus
   (`hyprctl`). Omarchy is supported, not required.
5. **Tests for behavior changes.** Run them with `uv run pytest`. Fakes stand in for Hyprland
   sockets, notify-send and the clock.

## Architecture

```
Hyprland .socket2.sock events ─┐
hypridle → hyprhours idle/active┼─► daemon (asyncio, 1 thread) ─► SQLite WAL  ~/.local/share/hyprhours/hyprhours.db
logind PrepareForSleep (D-Bus) ─┘        │   control socket $XDG_RUNTIME_DIR/hyprhours.sock
                                         └─► $XDG_RUNTIME_DIR/hyprhours-status.json ─► Waybar (`cat`, + RT signal)
CLI (Typer/Rich) · TUI (Textual) · web (FastAPI + Jinja2 + vendored Chart.js) read the DB
```

| Module | Responsibility |
|---|---|
| `daemon.py` | Focus tracking, intervals, heartbeat, idle/sleep, control socket, status file, focus mode |
| `hypr_ipc.py` | Socket discovery, event-line parsing, socket1 query/dispatch, reconnecting event stream |
| `titles.py` | Title normalization (spinners, counters, browser suffixes) |
| `db.py` | Schema and queries (raw intervals only) |
| `rules.py` | `rules.yaml` → categorizer and title redaction; defaults in `hyprhours/defaults/rules.yaml` |
| `report.py` | Top apps with category split; browser sites (`chromium › Claude`) |
| `focus.py` | Focus session state, block-or-nudge decision, summary |
| `settings.py` | `~/.config/hyprhours/settings.toml` (e.g. the Waybar signal setup chose) |
| `env.py` | Detection of terminal, browser, uwsm; window focus |
| `setup.py` | Config planning/editing for `setup` and `uninstall` |
| `cli.py`, `tui.py`, `web/` | Front-ends |

## Design decisions (and why)

**Hyprland events (verified on 0.56.2)**
- **`activewindowv2>>address`:** on a *real* address change, query socket1 `j/activewindow`.
  That gives class, title and workspace id in one exact snapshot. `workspacev2` arrives *after*
  the focus events, so it can't be used for this.
- **`windowtitlev2>>address,title`:** a title change in the focused window, such as a browser
  tab switch.
- **Duplicate events:** Hyprland re-sends `activewindowv2` after every title change of the
  focused window. If the address hasn't changed, ignore it.
- **Reconnecting:** if `HYPRLAND_INSTANCE_SIGNATURE` is missing or stale (uwsm, a restart),
  fall back to the newest instance's socket folder.

**Intervals**
- **Focus change:** close the current interval and open a new one. No focused window means
  nothing is recorded.
- **Title change in the same window:**
  - If the *normalized* title is unchanged, just keep extending the interval.
  - If the interval is less than 3 s old, rename it in place. This collapses tab flicking.
  - Otherwise, split it.
- **Normalized titles are stored.** Everything else is raw. **Categories are computed at
  query time**, so editing a rule re-categorizes all history.

**Idle and sleep**
- **Backdating:** `hyprhours idle --since N` means the idle period started N s ago. Everything
  recorded after that point is replaced by one idle interval.
- **Timeout choice:** setup picks a hypridle timeout that fires before the user's shortest
  listener, at most 120 s. Some screensavers (Omarchy's at 150 s) reset hypridle's timer, so a
  later listener would fire minutes late.
- **Screensaver focus:** a focused screensaver window (`IDLE_CLASSES`) counts as idle. Its
  timer reset makes hypridle call `active` while the user is still away.
- **Sleep:** the daemon holds a logind *delay* inhibitor and closes the interval *before*
  suspend. Otherwise a late handler would count the whole sleep as usage.

**Status and Waybar**
- **Change-only writes:** the status file is written atomically, only when its content changes,
  and only then is Waybar signalled (`SIGRTMIN+N`).
- **Signal choice:** setup picks the first free N from 11 upwards (Omarchy uses 7–10).
  Waybar catches all RT signals, so sending one is always safe.

**Rules design**
- **Order:** ignore → study → system/music apps → editors/terminals → main apps by *class* →
  system titles → (user topic rules) → AI and dev sites by *site part* → distraction → comms →
  dev-site keywords.
- **Why that order:**
  - Class beats a distracting title, so an Obsidian note "YouTube ideas" counts as writing.
  - A topic beats its site, so an AI chat about cameras isn't coding.
  - The site part of the title is used, not words anywhere, so "Claude Monet - Wikipedia"
    isn't treated as Claude.
- **`ignore`:** stored, but left out of every report. The defaults ignore hyprhours' own windows.
- **Site extraction:** the last ` - `/` | ` part of the title. If that part reads like a
  sentence (≥ 4 words) and the first is short (≤ 3 words), the first part wins, which handles
  home pages.

**Focus mode**
- **Block or nudge:** if the window's *class alone* is a distraction (a web app, Steam), it is
  moved to `special:blocked`. If only its *title* is (a browser tab), the user is notified only.
  Parked windows return when the session ends, for any reason.
- **Timing:** the timer re-checks the wall clock every ≤ 30 s, so a suspend can't stretch a
  session. Countdowns round up.

**Web**
- **Startup:** started on demand and exits after 10 idle minutes.
- **Stale servers:** `/healthz` reports the pid and the code mtime it loaded, so `hyprhours web`
  can replace a server that's older than the code on disk.
- **Escaping:** titles are page-controlled. Jinja autoescapes, and the embedded JSON escapes `<`.

**Dashboard window**
- **Rule syntax:** Hyprland ≥ 0.53 (`windowrule = float on, match:class ^hyprhours$`).
- **Position:** `move` uses the fixed width, not `window_w`. `move` is evaluated before the
  `size` rule applies, so `window_w` would be the window's initial width.

## Development

```sh
uv sync && uv run pytest
./install.sh --dev                         # editable install of `hyprhours` / `hrs`
HYPRHOURS_LOG_LEVEL=DEBUG uv run hyprhours daemon   # stop the running daemon first
```
