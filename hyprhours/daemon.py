"""Tracker daemon: follow Hyprland focus, record intervals, idle/sleep, control socket, status file."""

import asyncio
import contextlib
import json
import logging
import os
import signal
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dbus_next import BusType, Message
from dbus_next.aio import MessageBus

from . import db, focus, hypr_ipc, rules, settings, titles

log = logging.getLogger("hyprhours")

MERGE_S = 3.0  # a title change this soon after an interval opened renames it instead of splitting
TICK_S = 30.0  # heartbeat: persist end_ts of the open interval + refresh the status file
ICON = "\U000f051b"  # nf-md-timer_outline
# Windows that only exist while nobody is at the keyboard: focused = idle, not usage.
# (The screensaver also resets hypridle's timer, which triggers `hyprhours active` while it is up.)
IDLE_CLASSES = {"org.omarchy.screensaver"}

LOGIN1 = {
    "destination": "org.freedesktop.login1",
    "path": "/org/freedesktop/login1",
    "interface": "org.freedesktop.login1.Manager",
}


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def status_path() -> Path:
    return runtime_dir() / "hyprhours-status.json"


def control_path() -> Path:
    return runtime_dir() / "hyprhours.sock"


def signal_waybar() -> None:
    """Make Waybar re-run custom/hyprhours now instead of at its next 30 s poll. The signal
    number is the one `hyprhours setup waybar` put in the module (saved in settings.toml)."""
    number = int(settings.load()["waybar_signal"])
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text() == "waybar\n":
                os.kill(int(comm.parent.name), signal.SIGRTMIN + number)
        except (OSError, ValueError):
            pass  # process vanished or isn't ours


async def notify(summary: str, body: str = "") -> None:
    try:
        proc = await asyncio.create_subprocess_exec(
            "notify-send", "-a", "hyprhours", summary, body,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
    except OSError as e:
        log.warning("notify-send failed: %s", e)


def fmt_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    m = int(seconds) // 60
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


@dataclass
class Interval:
    id: int
    start: float
    end: float  # last end_ts written to the DB


class Tracker:
    def __init__(self, conn) -> None:
        self.conn = conn
        self.address: str | None = None
        self.app_class: str | None = None
        self.title: str | None = None  # normalized
        self.workspace: int | None = None
        self.workspace_name: str | None = None
        self.interval: Interval | None = None  # open interval (normal or idle)
        self.focus: focus.FocusSession | None = None
        self._focus_task: asyncio.Task | None = None
        self.idle = False
        self.sleeping = False
        self._rules: rules.Rules | None = None
        self._rules_mtime: float | None = -1.0  # sentinel: always load on first use (creates the file)
        self._last_status: str | None = None
        self.request_quit = None  # set by run(): stops the daemon cleanly (`quit` command)

    @property
    def away(self) -> bool:
        return self.idle or self.app_class in IDLE_CLASSES

    # --- Hyprland events -------------------------------------------------------------

    async def handle(self, name: str, args: list[str]) -> None:
        if name == hypr_ipc.CONNECTED:
            await self.refresh_focus()
        elif name == "activewindowv2":
            # Hyprland re-sends activewindowv2 after every title change of the focused
            # window; windowtitlev2 already covered that, so only re-query on a real switch.
            if hypr_ipc.normalize_address(args[0]) != self.address:
                await self.refresh_focus()
        elif name == "windowtitlev2":
            if hypr_ipc.normalize_address(args[0]) == self.address:
                await self.on_title(self.clean_title(args[1]))

    async def refresh_focus(self) -> None:
        """Ask socket1 for the full active-window state, then start a new interval."""
        w = await hypr_ipc.query("activewindow")
        self.address = w.get("address") or None
        self.app_class = w.get("class") or None
        self.title = self.clean_title(w.get("title"))
        self.workspace = (w.get("workspace") or {}).get("id")
        self.workspace_name = (w.get("workspace") or {}).get("name")
        if not (self.idle or self.sleeping):  # while idle/asleep just remember the window
            self.start_interval()
            await self.focus_check(window_changed=True)

    def clean_title(self, raw: str | None) -> str | None:
        """Normalized title, or None for classes in rules.yaml `redact_titles_for`."""
        return None if self.redacts(self.app_class) else titles.normalize(raw)

    def redacts(self, app_class: str | None) -> bool:
        r = self.current_rules()
        return r is not None and r.redacts(app_class)

    def current_rules(self) -> rules.Rules | None:
        """rules.yaml, reloaded when it appears or changes (None if it never loaded)."""
        path = rules.rules_path()
        mtime = path.stat().st_mtime if path.exists() else None
        if mtime != self._rules_mtime:
            self._rules_mtime = mtime
            try:
                self._rules = rules.load(path)
            except (ValueError, rules.yaml.YAMLError) as e:
                log.error("%s (keeping previous rules)", e)
        return self._rules

    async def on_title(self, title: str | None) -> None:
        if title == self.title:
            return  # cosmetic change (spinner, counter, ...): just keep extending
        self.title = title
        if self.interval is None or self.away or self.sleeping:
            return
        if time.time() - self.interval.start < MERGE_S:
            db.set_title(self.conn, self.interval.id, title)
            log.debug("rename #%d -> %r", self.interval.id, title)
        else:
            self.start_interval()
        await self.focus_check(window_changed=False)

    # --- focus mode (only active between `hyprhours focus N` and the session's end) --------------

    async def focus_check(self, window_changed: bool) -> None:
        """During a session: move distraction apps to special:blocked; nudge on distraction tabs."""
        if not self.focus or self.away or self.sleeping or not self.address:
            return
        verdict = focus.classify(self.current_rules(), self.app_class, self.title)
        label = self.title or self.app_class or "window"
        if verdict == "block" and window_changed:
            ws = self.workspace_name if (self.workspace_name or "").startswith("special:") else str(self.workspace)
            self.focus.record_block(self.address, ws, label)
            reply = await hypr_ipc.dispatch(f"movetoworkspacesilent {focus.BLOCKED_WORKSPACE},address:{self.address}")
            log.info("focus: blocked %s (%s): %s", label, self.address, reply)
            await notify("Back to work", f"{label} is parked until the focus session ends")
        elif verdict == "nudge":
            self.focus.nudges += 1
            log.info("focus: nudge for %s", label)
            await notify("Back to work", f"{label} — {focus.fmt_remaining(self.focus.remaining())} of focus left")

    async def start_focus(self, minutes: float) -> None:
        if self.focus:
            raise ValueError("a focus session is already running (hyprhours focus stop)")
        if not 0 < minutes <= 600:
            raise ValueError("minutes must be between 1 and 600")
        now = time.time()
        self.focus = focus.FocusSession(now, now + minutes * 60)
        self._focus_task = spawn(self._focus_timer())
        log.info("focus: %g min session", minutes)
        self.write_status()
        await self.focus_check(window_changed=True)  # already on a distraction? act now

    async def _focus_timer(self) -> None:
        # re-check the wall clock at least every TICK_S, so a suspend can't stretch the session
        while self.focus and (left := self.focus.end - time.time()) > 0:
            await asyncio.sleep(min(left, TICK_S))
        if self.focus:
            await self.end_focus(stopped=False)

    async def end_focus(self, stopped: bool) -> str | None:
        """End the session: return blocked windows, notify a summary. None if none was running."""
        session, self.focus = self.focus, None
        if session is None:
            return None
        if self._focus_task and self._focus_task is not asyncio.current_task():
            self._focus_task.cancel()
        self._focus_task = None
        for address, ws in session.blocked.items():  # back where they were, without stealing focus
            await hypr_ipc.dispatch(f"movetoworkspacesilent {ws},address:{address}")
        text = session.summary(self.category_seconds(since=session.start), time.time())
        log.info("focus: ended (%s)", "stopped" if stopped else "done")
        await notify("Focus session stopped" if stopped else "Focus session done", text)
        self.write_status()
        return text

    # --- idle (hypridle -> hyprhours idle / active) -------------------------------------------

    def set_idle(self, since: float) -> None:
        """No input for `since` seconds: the idle period started back then, not now."""
        if self.idle:
            return
        now = time.time()
        at = now - since
        if self.interval:
            db.set_end(self.conn, self.interval.id, now)  # flush heartbeat lag before clipping
        db.truncate_after(self.conn, at)
        self.interval = None  # clipped (or deleted) above
        self.idle = True
        log.info("idle since %s", datetime.fromtimestamp(at).strftime("%H:%M:%S"))
        self.start_interval(at)

    async def set_active(self) -> None:
        if not self.idle:
            return
        self.idle = False
        log.info("active")
        if self.sleeping:
            return
        await self.refresh_focus()  # closes the idle interval, opens one for the focused window

    # --- sleep (logind PrepareForSleep) ---------------------------------------------------

    def prepare_for_sleep(self) -> None:
        self.sleeping = True
        log.info("going to sleep")
        self.start_interval()  # closes the open interval, opens nothing

    async def resume_from_sleep(self) -> None:
        self.sleeping = False
        log.info("resumed")
        if self.idle:
            self.start_interval()  # still idle: new idle interval from now
        else:
            await self.refresh_focus()

    # --- intervals -----------------------------------------------------------------------

    def start_interval(self, at: float | None = None) -> None:
        """Close the open interval at `at` and open whatever the current state calls for."""
        at = time.time() if at is None else at
        self.end_interval(at)
        if self.sleeping:
            pass
        elif self.away:
            iid = db.open_interval(self.conn, at, None, None, None, is_idle=1)
            self.interval = Interval(iid, at, at)
            log.debug("open #%d idle", iid)
        elif self.address:  # no focused window (empty workspace) = nothing to record
            iid = db.open_interval(self.conn, at, self.app_class, self.title, self.workspace)
            self.interval = Interval(iid, at, at)
            log.debug("open #%d ws=%s %s %r", iid, self.workspace, self.app_class, self.title)
        self.write_status()

    def end_interval(self, at: float) -> None:
        if self.interval:
            db.set_end(self.conn, self.interval.id, at)
            log.debug("close #%d (%.1fs)", self.interval.id, at - self.interval.start)
            self.interval = None

    def tick(self) -> None:
        if self.interval:
            now = time.time()
            db.set_end(self.conn, self.interval.id, now)
            self.interval.end = now
        self.write_status()

    # --- status --------------------------------------------------------------------------

    def today_by_category(self) -> dict[str, float]:
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return self.category_seconds(since=midnight)

    def category_seconds(self, since: float) -> dict[str, float]:
        now = time.time()
        r = self.current_rules()

        def category(app_class, title) -> str:
            return r.categorize(app_class, title) if r else rules.UNCATEGORIZED

        totals: dict[str, float] = {}
        for app_class, title, seconds in db.usage(self.conn, since, now):
            cat = category(app_class, title)
            totals[cat] = totals.get(cat, 0) + seconds
        if self.interval and not self.away:  # the DB end_ts of the open interval lags by up to TICK_S
            cat = category(self.app_class, self.title)
            totals[cat] = totals.get(cat, 0) + now - max(self.interval.end, since)
        totals.pop(rules.IGNORE, None)  # e.g. time in the tracker's own dashboards
        return totals

    def today_seconds(self) -> float:
        return sum(self.today_by_category().values())

    def status(self) -> dict:
        return {
            "idle": self.idle,
            "sleeping": self.sleeping,
            "app_class": self.app_class,
            "title": self.title,
            "today_seconds": round(self.today_seconds()),
            "focus": {
                "remaining": round(self.focus.remaining()),
                "end": self.focus.end,
                "blocked": len(self.focus.blocked),
                "nudges": self.focus.nudges,
            } if self.focus else None,
        }

    def tooltip(self) -> str:
        """'Today 6h 42m' / 'Coding 3h 12m · Study 1h 05m' / 'Distraction 48m' (+ 'Idle')."""
        by_cat = sorted(self.today_by_category().items(), key=lambda kv: kv[1], reverse=True)
        lines = [f"Focus: {focus.fmt_remaining(self.focus.remaining())} left"] if self.focus else []
        lines.append(f"Today {fmt_duration(sum(s for _, s in by_cat))}")
        parts = [f"{cat.capitalize()} {fmt_duration(s)}" for cat, s in by_cat if s >= 60]
        lines += [" · ".join(parts[i:i + 2]) for i in range(0, len(parts), 2)]
        if self.away:
            lines.append("Idle")
        return "\n".join(lines)

    def write_status(self) -> None:
        """Write the Waybar status file and signal Waybar, but only when it actually changed."""
        css_class = "focus" if self.focus else "idle" if self.away else "normal"
        payload = {"text": ICON, "tooltip": self.tooltip(), "class": css_class}
        text = json.dumps(payload)
        if text == self._last_status:
            return
        path = status_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text)
        os.replace(tmp, path)  # atomic: Waybar never reads a half-written file
        self._last_status = text
        signal_waybar()

    # --- control socket ------------------------------------------------------------------

    async def command(self, args: list[str]) -> dict:
        match args:
            case ["idle"]:
                self.set_idle(0)
            case ["idle", since]:
                self.set_idle(float(since))
            case ["active"]:
                await self.set_active()
            case ["status"]:
                pass
            case ["quit"]:  # used by `hyprhours uninstall`; reply first, then shut down
                if self.request_quit:
                    asyncio.get_running_loop().call_soon(self.request_quit)
                return {"ok": True}
            case ["focus", "start", minutes]:
                await self.start_focus(float(minutes))
            case ["focus", "stop"]:
                summary = await self.end_focus(stopped=True)
                if summary is None:
                    return {"error": "no focus session running"}
                return {**self.status(), "summary": summary}
            case _:
                return {"error": f"unknown command: {' '.join(args)}"}
        return self.status()

    def shutdown(self) -> None:
        self.end_interval(time.time())
        status_path().unlink(missing_ok=True)  # missing file = "Tracker not running"


# --- background tasks ------------------------------------------------------------------------

_tasks: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    """create_task that keeps a reference and logs failures (callbacks can't await)."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_task_done)
    return task


def _task_done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if not task.cancelled() and task.exception():
        log.error("background task failed", exc_info=task.exception())


async def heartbeat(tracker: Tracker) -> None:
    while True:
        await asyncio.sleep(TICK_S)
        tracker.tick()


async def serve_control(tracker: Tracker) -> asyncio.Server:
    """One line in, one JSON line out. Binding the socket also makes the daemon single-instance."""
    path = control_path()
    if path.exists():
        try:
            _, w = await asyncio.open_unix_connection(path)
            w.close()
            raise SystemExit("hyprhours daemon is already running")
        except (ConnectionRefusedError, FileNotFoundError):
            path.unlink(missing_ok=True)  # stale socket from a crashed daemon

    async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            args = (await reader.readline()).decode().split()
            if not args:
                return  # probe (e.g. another daemon's single-instance check): nothing to answer
            try:
                reply = await tracker.command(args)
            except ValueError as e:
                reply = {"error": str(e)}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass  # client hung up before reading the reply
        finally:
            writer.close()

    return await asyncio.start_unix_server(client, path)


async def watch_sleep(tracker: Tracker) -> None:
    """Close the interval on logind PrepareForSleep, holding a delay lock so it happens *before*
    suspend (otherwise a late handler would run after wake and count the sleep as usage)."""
    bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()

    async def inhibit() -> int:
        reply = await bus.call(Message(
            **LOGIN1, member="Inhibit", signature="ssss",
            body=["sleep", "hyprhours", "Close the open interval before suspend", "delay"],
        ))
        return reply.unix_fds[reply.body[0]]

    lock: int | None = await inhibit()

    async def on_prepare_for_sleep(going: bool) -> None:
        nonlocal lock
        if going:
            tracker.prepare_for_sleep()
            if lock is not None:
                os.close(lock)  # done: let the system suspend
                lock = None
        else:
            lock = await inhibit()
            await tracker.resume_from_sleep()

    def on_message(msg: Message) -> None:
        if msg.interface == LOGIN1["interface"] and msg.member == "PrepareForSleep":
            spawn(on_prepare_for_sleep(msg.body[0]))

    bus.add_message_handler(on_message)
    await bus.call(Message(
        destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
        interface="org.freedesktop.DBus", member="AddMatch", signature="s",
        body=["type='signal',sender='org.freedesktop.login1',"
              "interface='org.freedesktop.login1.Manager',member='PrepareForSleep'"],
    ))
    await bus.wait_for_disconnect()


async def run() -> None:
    loop = asyncio.get_running_loop()
    main_task = asyncio.current_task()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, main_task.cancel)

    tracker = Tracker(db.connect())
    tracker.request_quit = main_task.cancel
    server = await serve_control(tracker)
    spawn(heartbeat(tracker))
    spawn(watch_sleep(tracker))
    try:
        async for name, args in hypr_ipc.events():
            await tracker.handle(name, args)
    finally:
        if tracker.focus:  # don't leave windows parked in special:blocked
            with contextlib.suppress(Exception):
                await asyncio.wait_for(tracker.end_focus(stopped=True), 3)
        for task in list(_tasks):
            task.cancel()
        server.close()
        control_path().unlink(missing_ok=True)
        tracker.shutdown()


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("HYPRHOURS_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        asyncio.run(run())
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    main()
