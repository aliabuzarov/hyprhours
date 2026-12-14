"""`hyprhours` (alias `hrs`) command-line interface."""

import json
import socket
from typing import Annotated

import typer

app = typer.Typer(help="hyprhours: screen time for Hyprland. (`hrs` is a short alias.)", no_args_is_help=True)


def request(command: str) -> dict | None:
    """Send one command to the daemon's control socket; its JSON reply, or None if not running."""
    from .daemon import control_path

    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(5)
        try:
            s.connect(str(control_path()))
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        s.sendall(command.encode() + b"\n")
        return json.loads(s.makefile().readline())


def send(command: str) -> dict:
    """request() for CLI commands: errors are printed and exit non-zero."""
    reply = request(command)
    if reply is None:
        typer.echo("hyprhours daemon is not running (start it with `hyprhours daemon`, or log in again after `hyprhours setup hypr`)", err=True)
        raise typer.Exit(1)
    if "error" in reply:
        typer.echo(reply["error"], err=True)
        raise typer.Exit(1)
    return reply


# --- reports -----------------------------------------------------------------------------

Days = Annotated[int, typer.Option("--days", "-d", min=1, help="How many days back, including today.")]
Limit = Annotated[int, typer.Option("--limit", "-n", min=1, help="Rows to show.")]


def _day_start(days_ago: int = 0) -> float:
    from datetime import datetime, timedelta

    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return (midnight - timedelta(days=days_ago)).timestamp()


def _open():
    """(db connection, rules), with rules.yaml errors shown as a clean message."""
    from . import db, rules

    try:
        r = rules.load()
    except (ValueError, rules.yaml.YAMLError) as e:
        typer.echo(f"Error in rules: {e}", err=True)
        raise typer.Exit(1)
    return db.connect(), r


def _usage(days: int):
    """Categorized usage rows [(category, app_class, title, seconds)] for the last `days` days."""
    import time

    from . import db

    from .rules import IGNORE

    conn, r = _open()
    rows = db.usage(conn, _day_start(days - 1), time.time())
    categorized = [(r.categorize(c, t), c, t, s) for c, t, s in rows]
    return [row for row in categorized if row[0] != IGNORE]


def _sum(rows, key) -> list[tuple[tuple, float]]:
    totals: dict[tuple, float] = {}
    for row in rows:
        k = key(row)
        totals[k] = totals.get(k, 0) + row[3]
    return sorted(totals.items(), key=lambda kv: kv[1], reverse=True)


def _dur(seconds: float) -> str:
    from .daemon import fmt_duration

    return fmt_duration(seconds)


def _cat(category: str) -> str:
    from .rules import color

    return f"[{color(category)}]{category}[/]"


def _split(app_row) -> str:
    """'(uncategorized 12m · distraction 57s)', or just '(coding)' for a single category."""
    parts = app_row.split()
    if len(parts) == 1:
        return f"({_cat(parts[0][0])})"
    return "(" + " · ".join(f"{_cat(c)} {_dur(s)}" for c, s in parts) + ")"


def _print_top(console, rows, limit: int) -> None:
    from rich.table import Table

    from rich.text import Text

    from .report import top_apps

    apps = Table(title="Top apps", title_justify="left", box=None, header_style="bold")
    apps.add_column("App", overflow="ellipsis", max_width=44, no_wrap=True)
    apps.add_column("Time", justify="right")
    apps.add_column("Categories")
    for app_row in top_apps(rows, limit):
        apps.add_row(app_row.label, _dur(app_row.seconds), _split(app_row))
        for site in app_row.children:  # browsers: one nested row per site
            app_name, _, site_name = site.label.partition(" › ")
            apps.add_row(Text.assemble("  ", (f"{app_name} › ", "dim"), site_name), _dur(site.seconds), _split(site))

    titles = Table(title="Top titles", title_justify="left", box=None, header_style="bold")
    titles.add_column("Title", overflow="ellipsis", max_width=60, no_wrap=True)
    titles.add_column("App", overflow="ellipsis", max_width=24, no_wrap=True)
    titles.add_column("Category")
    titles.add_column("Time", justify="right")
    for (cat, cls, title), s in _sum(rows, lambda r: (r[0], r[1], r[2]))[:limit]:
        titles.add_row(title or "[dim](no title)[/]", cls or "—", _cat(cat), _dur(s))

    console.print(apps)
    console.print()
    console.print(titles)


@app.command()
def today(limit: Limit = 5) -> None:
    """Today's time per category, plus top apps and titles."""
    from rich.console import Console
    from rich.table import Table

    from .rules import color

    console = Console()
    rows = _usage(1)
    if not rows:
        console.print("No activity recorded today.")
        return
    total = sum(r[3] for r in rows)
    table = Table(title=f"Today — {_dur(total)} active", title_justify="left", box=None, header_style="bold")
    table.add_column("Category")
    table.add_column("Time", justify="right")
    table.add_column("Share", justify="right")
    table.add_column("")
    for (cat,), s in _sum(rows, lambda r: (r[0],)):
        table.add_row(_cat(cat), _dur(s), f"{s / total:.0%}", f"[{color(cat)}]{'█' * max(1, round(s / total * 30))}[/]")
    console.print(table)
    console.print()
    _print_top(console, rows, limit)


@app.command()
def week() -> None:
    """Time per category for each of the last 7 days."""
    import time
    from datetime import datetime

    from rich.console import Console
    from rich.table import Table

    from . import db
    from .rules import IGNORE

    conn, r = _open()
    now = time.time()
    days = []
    for ago in range(6, -1, -1):
        start = _day_start(ago)
        end = min(_day_start(ago - 1), now) if ago else now
        per_cat: dict[str, float] = {}
        for c, t, s in db.usage(conn, start, end):
            cat = r.categorize(c, t)
            if cat != IGNORE:
                per_cat[cat] = per_cat.get(cat, 0) + s
        days.append((datetime.fromtimestamp(start).strftime("%a %d"), per_cat))

    totals: dict[str, float] = {}
    for _, per_cat in days:
        for cat, s in per_cat.items():
            totals[cat] = totals.get(cat, 0) + s
    cats = sorted(totals, key=totals.get, reverse=True)

    table = Table(title="Last 7 days", title_justify="left", box=None, header_style="bold")
    table.add_column("Day")
    for cat in cats:
        table.add_column(_cat(cat), justify="right")
    table.add_column("Total", justify="right", style="bold")
    for label, per_cat in days:
        cells = [_dur(per_cat[c]) if per_cat.get(c) else "[dim]·[/]" for c in cats]
        table.add_row(label, *cells, _dur(sum(per_cat.values())) if per_cat else "[dim]·[/]")
    table.add_section()
    table.add_row("Total", *[_dur(totals[c]) for c in cats], _dur(sum(totals.values())))
    Console().print(table)


@app.command()
def top(days: Days = 7, limit: Limit = 15) -> None:
    """Top apps and titles over the last N days."""
    from rich.console import Console

    rows = _usage(days)
    if not rows:
        typer.echo("No activity recorded.")
        return
    _print_top(Console(), rows, limit)


@app.command()
def uncategorized(days: Days = 7, limit: Limit = 20) -> None:
    """Top uncategorized apps/titles, to help you write rules."""
    from rich.console import Console
    from rich.table import Table

    from .rules import UNCATEGORIZED, rules_path

    rows = [r for r in _usage(days) if r[0] == UNCATEGORIZED]
    console = Console()
    if not rows:
        console.print(f"Nothing uncategorized in the last {days} day(s).")
        return
    table = Table(title=f"Uncategorized — last {days} day(s)", title_justify="left", box=None, header_style="bold")
    table.add_column("Class (for `class:`)")
    table.add_column("Title (for `title:`)", overflow="ellipsis", max_width=60, no_wrap=True)
    table.add_column("Time", justify="right")
    for (_, cls, title), s in _sum(rows, lambda r: (r[0], r[1], r[2]))[:limit]:
        table.add_row(cls or "—", title or "[dim](no title)[/]", _dur(s))
    console.print(table)
    console.print(f"\n[dim]Add rules in {rules_path()}[/]")


@app.command()
def focus(
    minutes: Annotated[str | None, typer.Argument(help="Session length in minutes, or 'stop'.")] = None,
) -> None:
    """Focus mode: `hrs focus 50` starts a 50-min session, `hrs focus stop` ends it early."""
    from datetime import datetime

    from .focus import fmt_remaining

    if minutes is None:
        f = send("status")["focus"]
        typer.echo(f"Focus: {fmt_remaining(f['remaining'])} left" if f else "No focus session running.")
    elif minutes == "stop":
        typer.echo(send("focus stop")["summary"])
    else:
        try:
            value = float(minutes)
        except ValueError:
            typer.echo("Usage: hyprhours focus <minutes> | stop", err=True)
            raise typer.Exit(2)
        f = send(f"focus start {value}")["focus"]
        until = datetime.fromtimestamp(f["end"]).strftime("%H:%M")
        typer.echo(f"Focus: {fmt_remaining(f['remaining'])} until {until}. "
                   "Distraction apps get parked in special:blocked; `hrs focus stop` ends early.")


@app.command()
def status(
    as_json: Annotated[bool, typer.Option("--json", help="Print what the Waybar module shows.")] = False,
) -> None:
    """Current tracker state (`--json`: the Waybar status, also when the daemon is down)."""
    from .daemon import ICON, fmt_duration, status_path
    from .focus import fmt_remaining

    if as_json:
        try:
            typer.echo(status_path().read_text())
        except FileNotFoundError:
            typer.echo(json.dumps({"text": ICON, "class": "stopped", "tooltip": "Tracker not running"}))
        return
    s = request("status")
    if s is None:
        typer.echo("Tracker not running")
        raise typer.Exit(1)
    now = "idle" if s["idle"] else f"{s['app_class'] or '—'} — {s['title'] or ''}".rstrip(" —")
    typer.echo(f"Today {fmt_duration(s['today_seconds'])} · now: {now}")
    if s["focus"]:
        typer.echo(f"Focus: {fmt_remaining(s['focus']['remaining'])} left")


@app.command()
def dash(
    window: Annotated[bool, typer.Option("--window", help="Open (or focus) it in its own floating terminal window.")] = False,
) -> None:
    """Live dashboard (q to quit). The Waybar icon runs `dash --window`."""
    if window:
        from . import env
        from .setup import DASH_CLASS

        if env.focus_window(class_re=f"^{DASH_CLASS}$"):
            return
        argv = env.terminal_command(DASH_CLASS, [env.executable(), "dash"])
        if argv is None:
            typer.echo("No supported terminal found (xdg-terminal-exec, $TERMINAL, alacritty, kitty, foot, "
                       "ghostty, wezterm). Run `hyprhours dash` in your terminal instead.", err=True)
            raise typer.Exit(1)
        env.spawn(argv)
        return
    from .tui import Dash

    Dash().run()


@app.command()
def web(
    serve: Annotated[bool, typer.Option("--serve", hidden=True, help="Run the server in the foreground.")] = False,
) -> None:
    """Open the web dashboard (starts the local server on 127.0.0.1:8765 if needed)."""
    import sys
    import time

    from . import env
    from . import web as w

    if serve:
        w.serve()
        return
    h = w.health()
    if h and w.is_stale(h) and h.get("pid"):  # code changed since that server started (update): replace it
        import os
        import signal

        os.kill(h["pid"], signal.SIGTERM)
        deadline = time.time() + 5
        while w.running() and time.time() < deadline:
            time.sleep(0.1)
    if not w.running():
        env.spawn([sys.executable, "-m", "hyprhours.web"])  # detached; exits after 10 idle minutes
        deadline = time.time() + 10
        while not w.running():
            if time.time() > deadline:
                typer.echo(f"Web server did not start on {w.URL} (port {w.PORT} busy?)", err=True)
                raise typer.Exit(1)
            time.sleep(0.2)
    # focus the dashboard window if it's open, else open it as an app window (browser --app=URL)
    if not env.focus_window(title_re=r"^hyprhours · "):
        env.spawn(env.browser_app_command(w.URL))


setup_app = typer.Typer(help="Add hyprhours to your Hyprland / Waybar config (backups first; --dry-run shows the diff).")
app.add_typer(setup_app, name="setup")
DryRun = Annotated[bool, typer.Option("--dry-run", help="Only show what would change.")]


def _show_or_apply(changes, dry_run: bool) -> bool:
    """Print the diffs (dry run) or back up + write. Returns True if something was written."""
    from . import setup as s

    if not changes:
        typer.echo("Already set up: nothing to change.")
        return False
    for c in changes:
        typer.echo(c.diff())
    if dry_run:
        typer.echo("(dry run: nothing was changed)")
        return False
    for b in s.apply(changes):
        typer.echo(f"Backup: {b}")
    for c in changes:
        typer.echo(f"Updated {c.path}")
    return True


@setup_app.command("hypr")
def setup_hypr(dry_run: DryRun = False) -> None:
    """Autostart the daemon, idle detection (hypridle) and the dashboard window rules."""
    from . import env
    from . import setup as s

    exe = env.executable()
    changes, notes = s.plan_hypr(exe, s.hypr_info(), s.config_home() / "hypr")
    for n in notes:
        typer.echo(f"Note: {n}")
    if not _show_or_apply(changes, dry_run):
        return
    errors = s.reload_hyprland()
    typer.echo("Hyprland reloaded" + (f", config errors:\n{errors}" if errors else " (no config errors)."))
    if any(c.path.name == "hypridle.conf" for c in changes):
        s.restart_hypridle()
        typer.echo("hypridle restarted.")
    if request("status") is None:
        env.spawn([exe, "daemon"])
        typer.echo("Daemon started (from now on Hyprland starts it at login).")


@setup_app.command("waybar")
def setup_waybar(
    dry_run: DryRun = False,
    before: Annotated[str, typer.Option(help="Put the icon before this module in modules-right.")] = "bluetooth",
) -> None:
    """Add the Waybar icon (module, styling, instant updates)."""
    from . import env
    from . import setup as s

    changes, notes, signal_number = s.plan_waybar(env.executable(), s.config_home() / "waybar", before)
    for n in notes:
        typer.echo(f"Note: {n}")
    if not _show_or_apply(changes, dry_run):
        return
    s.save_signal(signal_number)
    if s.reload_waybar():
        typer.echo("Waybar reloaded and running.")
    else:
        typer.echo("Waybar is not running after the reload! Restore the backup above or start it again.", err=True)
        raise typer.Exit(1)


@app.command()
def uninstall(
    purge: Annotated[bool, typer.Option("--purge", help="Also delete your history and rules.")] = False,
    dry_run: DryRun = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask before --purge deletes data.")] = False,
) -> None:
    """Stop hyprhours and remove everything `setup` added (backups first). Then: `uv tool uninstall hyprhours`."""
    import shutil
    import time

    from . import db, rules, settings
    from . import setup as s
    from . import web as w

    changes = s.plan_uninstall(s.config_home() / "hypr", s.config_home() / "waybar")
    data_dirs = [d for d in (db.db_path().parent, rules.rules_path().parent, settings.path().parent) if d.exists()]
    data_dirs = list(dict.fromkeys(data_dirs))
    if dry_run:
        _show_or_apply(changes, dry_run=True)
        if purge:
            typer.echo("Would delete: " + ", ".join(map(str, data_dirs)))
        return
    if purge and data_dirs and not yes and not typer.confirm(f"Delete {', '.join(map(str, data_dirs))}?"):
        raise typer.Abort()
    if request("quit") is not None:  # stop the daemon (it returns any windows parked by focus mode)
        typer.echo("Daemon stopped.")
    h = w.health()
    if h and h.get("pid"):
        import os
        import signal

        os.kill(h["pid"], signal.SIGTERM)
        typer.echo("Web dashboard server stopped.")
    if _show_or_apply(changes, dry_run=False):
        if any(c.path.parent.name == "hypr" for c in changes):
            s.reload_hyprland()
            if any(c.path.name == "hypridle.conf" for c in changes):
                s.restart_hypridle()
        if any(c.path.parent.name == "waybar" for c in changes):
            s.reload_waybar()
    if purge:
        time.sleep(0.5)  # let the daemon close the database
        for d in data_dirs:
            shutil.rmtree(d)
            typer.echo(f"Deleted {d}")
    typer.echo("Done. To remove the program itself: uv tool uninstall hyprhours")


@app.command()
def version() -> None:
    """Show the installed version."""
    from importlib.metadata import version as pkg_version

    typer.echo(pkg_version("hyprhours"))


@app.command()
def daemon() -> None:
    """Run the tracker daemon (started by Hyprland exec-once)."""
    from .daemon import main

    main()


@app.command()
def idle(
    since: Annotated[
        float, typer.Option(min=0, max=3600, help="Seconds without input so far (backdates the idle start).")
    ] = 0,
) -> None:
    """Mark the user idle (called by hypridle on-timeout)."""
    send(f"idle {since}")


@app.command()
def active() -> None:
    """Mark the user active again (called by hypridle on-resume)."""
    send("active")
