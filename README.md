# hyprhours

**Screen Time for Hyprland:** see where your hours go, per app, site and category, from a Waybar
icon, your terminal or a local web dashboard. Event-driven, about 28 MB of RAM, and all data stays
on your machine.

<!-- Screenshots: replace the placeholders below before publishing -->
| Waybar icon + tooltip | `hrs dash` (TUI) | `hrs web` (dashboard) |
|---|---|---|
| ![Waybar icon](docs/screenshots/waybar.png) | ![Terminal dashboard](docs/screenshots/dash.png) | ![Web dashboard](docs/screenshots/web.png) |

```
$ hrs today
Today — 6h 42m active
 Category       Time  Share
 coding        3h 12m   48%  ████████████████
 study         1h 05m   16%  █████
 distraction      48m   12%  ████
 ...
Top apps
 Alacritty            2h 40m  (coding)
 chromium             2h 10m  (coding 52m · study 41m · distraction 37m)
   chromium › Claude     52m  (coding)
   chromium › YouTube    37m  (distraction)
```

## Features

- **Automatic tracking.** It records which window has focus and for how long, using Hyprland's
  event socket. Nothing polls.
- **Categories you control.** `coding`, `study`, `writing`, `distraction`… are decided by simple
  regex rules on window class or title. Changing a rule re-categorizes your whole history.
- **Per site, not just "the browser".** Browser time is broken down by site, e.g.
  `chromium › Claude` or `chromium › YouTube`.
- **Honest numbers.**
  - Idle time is detected through hypridle and backdated to your last input.
  - Suspend is handled through logind.
  - Cosmetic title changes (spinners, unread counters, ` - Chromium`) don't split your time.
- **Waybar icon.** Its tooltip shows today's total per category. Left-click opens the TUI and
  right-click the web dashboard. The icon updates instantly through a Waybar signal.
- **TUI** (`hrs dash`): a live terminal dashboard in a small floating window.
- **Web dashboard** (`hrs web`):
  - **Pages:** a Today timeline with a donut chart, a week view, an hour × weekday heatmap, and
    a rules page that lists uncategorized items.
  - **Colors:** your Omarchy theme's, when it has one.
  - **Lifecycle:** it starts on demand and exits after 10 idle minutes.
- **Focus mode** (`hrs focus 50`):
  - **Distraction apps** are parked on a hidden workspace until the session ends.
  - **Distraction tabs** get a "Back to work" notification.
  - **At the end** you get a summary, and parked windows come back.
- **Light on your battery.** The daemon is one thread, wakes on events plus a 30 s heartbeat,
  and uses about 28 MB of RAM.

## Requirements

- **Hyprland ≥ 0.53**: needed for the dashboard window rules. Tracking itself works on older
  versions.
- **[uv](https://docs.astral.sh/uv/)**, which provides Python ≥ 3.13 automatically.
- **Optional:**
  - Waybar, for the icon.
  - hypridle, for idle detection; without it, idle time counts as usage.
  - A Nerd Font, for the icon glyph.
  - A Chromium-based browser, for the app-style web window; others open it as a normal tab.
- Works great on [Omarchy](https://omarchy.org), and doesn't depend on it.

## Install

```sh
git clone https://github.com/aliabuzarov/hyprhours
cd hyprhours
./install.sh --dry-run   # optional: shows exactly what would change in your configs
./install.sh
```

`install.sh` installs the `hyprhours` command (and the short alias `hrs`) with `uv tool`, then
runs the two setup steps below. To set things up by hand instead, run `./install.sh --no-setup`.

## Setup

All config edits happen only through these two commands. Each one:
- **Shows first:** with `--dry-run` it prints the exact diff and changes nothing.
- **Backs up:** it copies the whole folder to `~/.config/<name>.bak-<timestamp>` before writing.
- **Uses marked blocks** (`>>> hyprhours >>>`), so running it again updates in place and
  `uninstall` removes exactly what was added.

```sh
hyprhours setup hypr [--dry-run]
hyprhours setup waybar [--dry-run] [--before bluetooth]
```

**`setup hypr`** does three things:
- **Autostart:** adds an `exec-once` for the daemon. It goes in `autostart.conf` if your
  `hyprland.conf` sources one, and it's wrapped in `uwsm-app` when uwsm is present.
- **Dashboard window:** adds rules that float it top-right, just under your bar. The position
  is computed from your bar height, gaps and border.
- **Idle detection:** adds a hypridle listener. Its timeout is chosen to fire *before* your
  shortest existing screensaver/lock listener, at most 120 s, because some screensavers reset
  hypridle's timer. hypridle is then restarted.

**`setup waybar`** does three things:
- **Module:** adds `custom/hyprhours` to `modules-right`, before `bluetooth` by default.
- **Instant updates:** picks a free Waybar signal for them.
- **Styling:** adds `#custom-hyprhours` to the selector list that styles your other icons
  (`#cpu, #battery, …`), so it looks like them. Focus mode tints it with your theme's
  `@accent` when one is defined. Then it validates the JSONC and reloads Waybar.

To start tracking right away, without logging out, `setup hypr` also starts the daemon.

## Usage

| Command | |
|---|---|
| `hrs today` | Today per category, top apps (with sites) and titles |
| `hrs week` | The last 7 days, one row per day |
| `hrs top [-d 7] [-n 15]` | Top apps and titles over N days |
| `hrs uncategorized [-d 7]` | What no rule matches yet: the input for new rules |
| `hrs dash [--window]` | Live TUI (`q` quits). `--window` opens or focuses its floating window |
| `hrs web` | Web dashboard on `127.0.0.1:8765` |
| `hrs focus 50` · `hrs focus` · `hrs focus stop` | Focus session: start / time left / stop |
| `hrs status [--json]` | Daemon state (`--json` is exactly what Waybar shows) |

`hyprhours` and `hrs` are the same command.

## Categories: writing rules

Rules live in `~/.config/hyprhours/rules.yaml`, which is created from
[the defaults](hyprhours/defaults/rules.yaml) on first use. They're checked **top to bottom,
and the first match wins**:

```yaml
redact_titles_for:          # never store window titles for these apps (regex on class)
  - 1password

rules:
  - category: ignore        # special: stored, but left out of every report
    class: ^hyprhours$
  - category: coding
    class: alacritty|kitty|^code$
  - category: distraction
    class: youtube\.com     # a web app: chrome-youtube.com__-Default
  - category: study
    title: \.pdf\b|lecture
  - category: music         # any category name works; it gets a color automatically
    class: ^spotify$
```

- **Matching:**
  - `class` and `title` are **case-insensitive regexes**, searched anywhere in the window's
    class or title.
  - If a rule has both, both must match. A rule with neither matches everything.
  - To make part of a pattern case-sensitive, wrap it in `(?-i:…)`.
- **Finding values:** `hyprctl clients` shows classes and titles, and `hrs uncategorized` shows
  what's left to categorize.
- **Order matters:**
  - Put **apps** (class rules) before **title** rules, so an Obsidian note called "YouTube
    ideas" still counts as writing.
  - Put **topics** before **sites**, so an AI chat *about* your hobby isn't counted as coding.
- **Titles are normalized before they're stored**, so match the clean form. For example,
  `(3) Lofi radio - YouTube - Chromium` is stored as `Lofi radio - YouTube`.
- **Web apps** (`chromium --app=…`) get classes like `chrome-<host>__<path>-<profile>`, so match
  the host.
- **Changes apply to all history,** because categories are computed when you look at the data.
  The daemon also picks up `redact_titles_for` changes automatically.
- **Don't chase 100%.** A small uncategorized share is fine. Add a rule when something is big
  and recurring, not for one-off titles.

## Focus mode

```sh
hrs focus 50     # 50-minute session
hrs focus        # time left
hrs focus stop   # end early (you still get the summary)
```

- **Distraction apps**, where the window *class* alone matches a `distraction` rule (a YouTube
  or X web app, Steam…): you get a "Back to work" notification and the window is parked in the
  hidden workspace `special:blocked`.
- **Distraction tabs**, where only the *title* matches: you get the notification, and the
  browser stays (moving it would hide all your tabs).
- **When the session ends** (time's up, `stop`, or the daemon stopping): parked windows return
  to their workspace, and you get a summary like `50m session · Coding 41m · Study 6m`.

Outside a session, focus mode does nothing.

## Privacy

**All data stays local.** hyprhours has no network code apart from a web server that listens
on `127.0.0.1` only. There's no telemetry, no accounts and no cloud.

| What | Where |
|---|---|
| History: start/end, window class, normalized title, workspace, idle flag | `~/.local/share/hyprhours/hyprhours.db` (SQLite) |
| Your rules, settings | `~/.config/hyprhours/` |
| Live status for Waybar, control socket | `$XDG_RUNTIME_DIR/hyprhours-status.json`, `hyprhours.sock` |

- **Keeping titles out:** use `redact_titles_for` for apps whose titles you never want stored
  (password managers, messengers…).
- **Deleting your history:** `hyprhours uninstall --purge`, or delete the database file.

## Uninstall

```sh
hyprhours uninstall [--dry-run] [--purge]
uv tool uninstall hyprhours
```

`uninstall` does four things:
- **Stops the daemon.** Any windows parked by focus mode come back.
- **Stops the web server.**
- **Removes everything `setup` added** (the autostart line, idle listener, window rules, Waybar
  module and styling), after backing up each folder, then reloads Hyprland, hypridle and Waybar.
- **With `--purge`, also deletes your history and rules.** It asks first.

## Tested on

| | Version |
|---|---|
| Omarchy | 3.8.5 (Arch Linux) |
| Hyprland | 0.56.2 |
| Waybar | 0.15.0 |
| hypridle | 0.1.8 |
| Python | 3.14 (via uv 0.13.7) |
| Terminal / browser | Alacritty via xdg-terminal-exec / Chromium 155 |

Other terminals are detected through `xdg-terminal-exec`, `$TERMINAL`, Alacritty, kitty, foot,
Ghostty or WezTerm. Other Chromium-based browsers are detected too. Reports from other setups
are very welcome.

## Troubleshooting

- **Icon is dimmed ("hyprhours not running"):** start the daemon with `hyprhours daemon &`, or
  check `pgrep -a hyprhours`.
- **See what the daemon does:** stop it, then run `HYPRHOURS_LOG_LEVEL=DEBUG hyprhours daemon`
  in a terminal.
- **Idle never detected:** playing media (video, music) holds an idle inhibitor, so hypridle
  doesn't fire. That's intentional: watching counts as usage.
- **Port 8765 busy:** something else is listening on `127.0.0.1:8765`. Check with
  `ss -ltnp | grep 8765`.

## Development

```sh
uv sync
uv run pytest                    # 240+ tests: rules, titles, intervals/idle/sleep/focus, IPC, setup, web
./install.sh --dev               # editable install
```

`CLAUDE.md` describes the architecture and the design decisions behind it.

## License

MIT, see [LICENSE](LICENSE). Bundles Chart.js 4.4.1 (MIT).
