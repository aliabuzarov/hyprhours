"""Interval logic of the daemon, driven directly (no Hyprland) with a fake clock."""

import asyncio
import json
import time

import pytest

from hyprhours import daemon, db, titles


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(daemon.time, "time", c)
    return c


@pytest.fixture
def waybar_signals(monkeypatch):
    calls = []
    monkeypatch.setattr(daemon, "signal_waybar", lambda: calls.append(1))  # never signal the real Waybar
    return calls


@pytest.fixture
def tracker(tmp_path, monkeypatch, clock, waybar_signals):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # never touch the real rules.yaml
    return daemon.Tracker(db.connect(tmp_path / "t.db"))


def focus(t, address, app_class=None, title=None):
    """What refresh_focus() does after its socket1 query."""
    t.address, t.app_class, t.title, t.workspace = address, app_class, titles.normalize(title), 1
    t.start_interval()


def title_event(t, address, raw_title):
    asyncio.run(t.handle("windowtitlev2", [address.removeprefix("0x"), raw_title]))


def rows(t):
    return t.conn.execute("SELECT app_class, title, start_ts, end_ts FROM intervals ORDER BY id").fetchall()


def test_cosmetic_title_change_extends_regardless_of_age(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "◐ claude")
    for glyph in "◑✳◐✶":
        clock.now += 10
        title_event(tracker, "0xa", f"{glyph} claude")
    assert [(r[0], r[1]) for r in rows(tracker)] == [("Alacritty", "claude")]


def test_quick_title_change_renames_in_place(tracker, clock):
    focus(tracker, "0xa", "chromium", "Dashboard - Chromium")
    clock.now += daemon.MERGE_S - 1
    title_event(tracker, "0xa", "YouTube - Chromium")
    assert [r[1] for r in rows(tracker)] == ["YouTube"]


def test_later_title_change_splits(tracker, clock):
    focus(tracker, "0xa", "chromium", "Dashboard - Chromium")
    start = clock.now
    clock.now += daemon.MERGE_S + 1
    title_event(tracker, "0xa", "YouTube - Chromium")
    (c1, t1, s1, e1), (c2, t2, s2, e2) = rows(tracker)
    assert (t1, s1, e1) == ("Dashboard", start, clock.now)
    assert (t2, s2) == ("YouTube", clock.now)


def test_title_event_for_other_window_is_ignored(tracker, clock):
    focus(tracker, "0xa", "chromium", "Dashboard")
    clock.now += 10
    title_event(tracker, "0xb", "Something else")
    assert [r[1] for r in rows(tracker)] == ["Dashboard"]


def test_focus_change_closes_previous_interval(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 5
    focus(tracker, "0xb", "chromium", "YouTube")
    (_, _, s1, e1), (_, _, s2, _) = rows(tracker)
    assert e1 - s1 == 5 and s2 == e1


def test_empty_workspace_records_nothing(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 5
    focus(tracker, None)
    assert len(rows(tracker)) == 1 and tracker.interval is None


def test_heartbeat_persists_end_and_status(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += daemon.TICK_S
    tracker.tick()
    (_, _, start, end), = rows(tracker)
    assert end - start == daemon.TICK_S
    status = json.loads(daemon.status_path().read_text())
    assert status["class"] == "normal" and status["tooltip"] == "Today 30s"


def test_shutdown_closes_interval_and_removes_status(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 7
    tracker.shutdown()
    (_, _, start, end), = rows(tracker)
    assert end - start == 7 and not daemon.status_path().exists()


@pytest.mark.parametrize("seconds, text", [(0, "0s"), (59.9, "59s"), (61, "1m"), (3600, "1h 00m"), (24120, "6h 42m")])
def test_fmt_duration(seconds, text):
    assert daemon.fmt_duration(seconds) == text


# --- idle (hypridle) -------------------------------------------------------------------------

def all_rows(t):
    return t.conn.execute(
        "SELECT app_class, start_ts, end_ts, is_idle FROM intervals ORDER BY start_ts"
    ).fetchall()


def test_idle_is_backdated_and_trims_usage(tracker, clock):
    t0 = clock.now
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 60  # last input at t0+60
    focus(tracker, "0xs", "org.omarchy.screensaver", "screensaver")  # opened without input
    clock.now += 120
    tracker.set_idle(since=120)
    assert all_rows(tracker) == [
        ("Alacritty", t0, t0 + 60, 0),  # screensaver interval deleted, nvim clipped at last input
        (None, t0 + 60, t0 + 60, 1),
    ]
    assert json.loads(daemon.status_path().read_text())["class"] == "idle"


def test_idle_flushes_heartbeat_lag_before_clipping(tracker, clock):
    t0 = clock.now
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 100  # no tick: DB end_ts still t0
    tracker.set_idle(since=20)
    assert all_rows(tracker)[0] == ("Alacritty", t0, t0 + 80, 0)


def test_focus_and_titles_while_idle_record_nothing_new(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 10
    tracker.set_idle(since=0)
    clock.now += 10
    asyncio.run(tracker.handle("windowtitlev2", ["a", "something else"]))
    tracker.address, tracker.app_class = "0xb", "chromium"  # what refresh_focus sets while idle
    assert [r[3] for r in all_rows(tracker)] == [0, 1]


def test_active_closes_idle_and_reopens_focused_window(tracker, clock, monkeypatch):
    async def fake_query(cmd):
        return {"address": "0xb", "class": "chromium", "title": "YouTube - Chromium", "workspace": {"id": 1}}
    monkeypatch.setattr(daemon.hypr_ipc, "query", fake_query)
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 10
    tracker.set_idle(since=0)
    idle_start = clock.now
    clock.now += 300
    asyncio.run(tracker.set_active())
    rows_ = all_rows(tracker)
    assert rows_[1] == (None, idle_start, idle_start + 300, 1)
    assert rows_[2][0] == "chromium" and rows_[2][1] == idle_start + 300
    assert tracker.today_seconds() >= 0 and not tracker.idle


def test_idle_and_active_are_idempotent(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 10
    tracker.set_idle(since=0)
    tracker.set_idle(since=0)
    assert [r[3] for r in all_rows(tracker)] == [0, 1]


# --- sleep (logind) ----------------------------------------------------------------------

def test_sleep_closes_interval_and_wake_reopens(tracker, clock, monkeypatch):
    async def fake_query(cmd):
        return {"address": "0xa", "class": "Alacritty", "title": "nvim", "workspace": {"id": 1}}
    monkeypatch.setattr(daemon.hypr_ipc, "query", fake_query)
    t0 = clock.now
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 50
    tracker.prepare_for_sleep()
    assert tracker.interval is None
    clock.now += 3600  # asleep: nothing recorded
    asyncio.run(tracker.resume_from_sleep())
    assert all_rows(tracker) == [("Alacritty", t0, t0 + 50, 0), ("Alacritty", t0 + 3650, t0 + 3650, 0)]


def test_wake_while_idle_opens_idle_interval(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 10
    tracker.set_idle(since=0)
    tracker.prepare_for_sleep()
    clock.now += 3600
    asyncio.run(tracker.resume_from_sleep())
    assert [r[3] for r in all_rows(tracker)] == [0, 1, 1]
    assert tracker.interval is not None


# --- control commands --------------------------------------------------------------------

def test_commands(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    assert asyncio.run(tracker.command(["status"]))["app_class"] == "Alacritty"
    assert asyncio.run(tracker.command(["idle", "30"]))["idle"] is True
    assert "error" in asyncio.run(tracker.command(["bogus"]))


def test_screensaver_counts_as_idle(tracker, clock, monkeypatch):
    """Screensaver resets hypridle's timer -> `tt active` while it is up; still not usage."""
    async def fake_query(cmd):
        return {"address": "0xs", "class": "org.omarchy.screensaver", "title": "Alacritty", "workspace": {"id": 2}}
    monkeypatch.setattr(daemon.hypr_ipc, "query", fake_query)
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 120
    tracker.set_idle(since=120)
    clock.now += 30
    asyncio.run(tracker.set_active())  # hypridle on-resume fired by the screensaver
    clock.now += 90
    title_event(tracker, "0xs", "other title")
    assert [r[3] for r in all_rows(tracker)] == [1, 1]  # nvim interval trimmed to 0 and deleted
    assert tracker.today_seconds() == 0
    assert json.loads(daemon.status_path().read_text())["class"] == "idle"


def test_redacted_class_stores_no_title(tracker, clock, tmp_path):
    (tmp_path / "hyprhours").mkdir(exist_ok=True)
    (tmp_path / "hyprhours" / "rules.yaml").write_text("redact_titles_for: [1password]\n")
    tracker.address, tracker.app_class = "0xp", "1Password"
    tracker.title = tracker.clean_title("Bank login – 1Password")
    tracker.start_interval()
    clock.now += 10
    title_event(tracker, "0xp", "Other vault item")
    assert [r[1] for r in rows(tracker)] == [None]


def test_tooltip_lists_categories_two_per_line(tracker, clock):
    for addr, cls, title, minutes in [("0xa", "Alacritty", "nvim", 192), ("0xb", "chromium", "Lecture 3.pdf", 65),
                                      ("0xc", "chromium", "YouTube", 48), ("0xd", "Spotify", "Song", 10)]:
        focus(tracker, addr, cls, title)
        clock.now += minutes * 60
    focus(tracker, None)
    assert tracker.tooltip() == (
        "Today 5h 15m\nCoding 3h 12m · Study 1h 05m\nDistraction 48m · Music 10m"
    )


def test_status_written_and_signalled_only_on_change(tracker, clock, waybar_signals):
    focus(tracker, "0xa", "Alacritty", "nvim")
    n = len(waybar_signals)
    clock.now += 20
    tracker.tick()  # still "Today 20s"-ish -> changed text (seconds) -> one signal
    tracker.tick()  # same second, same text -> nothing
    assert len(waybar_signals) == n + 1


def test_rules_load_on_first_use_even_without_file(tracker, tmp_path):
    assert tracker.current_rules() is not None
    assert (tmp_path / "hyprhours" / "rules.yaml").exists()  # created from defaults
    assert tracker.redacts("1Password")


# --- focus mode ----------------------------------------------------------------------------

from hyprhours import focus as focus_mod  # noqa: E402
from hyprhours import rules as rules_mod  # noqa: E402


@pytest.fixture
def hypr(monkeypatch):
    """Fake Hyprland + notify-send that record what the daemon asks for."""
    class Fake:
        window: dict = {}
        dispatched: list = []
        notes: list = []
    f = Fake()
    f.dispatched, f.notes = [], []

    async def query(cmd):
        return f.window

    async def dispatch(args):
        f.dispatched.append(args)
        return "ok"

    async def notify(summary, body=""):
        f.notes.append((summary, body))

    monkeypatch.setattr(daemon.hypr_ipc, "query", query)
    monkeypatch.setattr(daemon.hypr_ipc, "dispatch", dispatch)
    monkeypatch.setattr(daemon, "notify", notify)
    return f


def show(t, f, address, app_class, title, ws=1, ws_name=None):
    """Hyprland focuses a window."""
    f.window = {"address": address, "class": app_class, "title": title,
                "workspace": {"id": ws, "name": ws_name or str(ws)}}
    asyncio.run(t.handle("activewindowv2", [address.removeprefix("0x")]))


YT_APP = "chrome-youtube.com__-Default"


def test_without_a_session_nothing_happens(tracker, clock, hypr):
    show(tracker, hypr, "0xy", YT_APP, "YouTube")
    show(tracker, hypr, "0xb", "chromium", "Docs - Chromium")
    clock.now += 10
    title_event(tracker, "0xb", "YouTube - Chromium")
    assert hypr.dispatched == [] and hypr.notes == []
    assert json.loads(daemon.status_path().read_text())["class"] == "normal"


def test_distraction_app_is_parked(tracker, clock, hypr):
    show(tracker, hypr, "0xa", "Alacritty", "nvim")
    asyncio.run(tracker.start_focus(50))
    status = json.loads(daemon.status_path().read_text())
    assert status["class"] == "focus" and status["tooltip"].startswith("Focus: 50m left\n")
    show(tracker, hypr, "0xy", YT_APP, "YouTube", ws=3)
    assert hypr.dispatched == ["movetoworkspacesilent special:blocked,address:0xy"]
    assert hypr.notes[0][0] == "Back to work"
    assert tracker.focus.blocked == {"0xy": "3"}


def test_distraction_tab_only_nudges(tracker, clock, hypr):
    show(tracker, hypr, "0xb", "chromium", "Docs - Chromium")
    asyncio.run(tracker.start_focus(25))
    clock.now += 10
    title_event(tracker, "0xb", "YouTube - Chromium")
    assert hypr.dispatched == []
    assert [n[0] for n in hypr.notes] == ["Back to work"] and tracker.focus.nudges == 1


def test_already_on_a_distraction_when_starting(tracker, clock, hypr):
    show(tracker, hypr, "0xy", YT_APP, "YouTube", ws=2)
    asyncio.run(tracker.start_focus(25))
    assert hypr.dispatched == ["movetoworkspacesilent special:blocked,address:0xy"]


def test_session_end_restores_windows_and_summarizes(tracker, clock, hypr):
    show(tracker, hypr, "0xa", "Alacritty", "nvim")
    asyncio.run(tracker.start_focus(50))
    clock.now += 60
    show(tracker, hypr, "0xy", YT_APP, "YouTube", ws=3)
    show(tracker, hypr, "0xs", YT_APP, "YouTube", ws=9, ws_name="special:scratchpad")
    show(tracker, hypr, "0xa", "Alacritty", "nvim")
    clock.now += 50 * 60
    asyncio.run(tracker._focus_timer())  # time is up
    assert hypr.dispatched[-2:] == ["movetoworkspacesilent 3,address:0xy",
                                   "movetoworkspacesilent special:scratchpad,address:0xs"]
    summary, body = hypr.notes[-1]
    assert summary == "Focus session done"
    assert body.startswith("50m session · Coding") and "Blocked: YouTube" in body
    assert tracker.focus is None
    assert json.loads(daemon.status_path().read_text())["class"] == "normal"


def test_stop_and_validation(tracker, clock, hypr):
    show(tracker, hypr, "0xa", "Alacritty", "nvim")
    assert "error" in asyncio.run(tracker.command(["focus", "stop"]))
    with pytest.raises(ValueError):
        asyncio.run(tracker.command(["focus", "start", "0"]))
    asyncio.run(tracker.command(["focus", "start", "30"]))
    with pytest.raises(ValueError, match="already running"):
        asyncio.run(tracker.command(["focus", "start", "30"]))
    assert asyncio.run(tracker.command(["status"]))["focus"]["remaining"] == 1800
    clock.now += 600
    reply = asyncio.run(tracker.command(["focus", "stop"]))
    assert reply["focus"] is None and reply["summary"].startswith("10m session")
    assert hypr.notes[-1][0] == "Focus session stopped"


@pytest.mark.parametrize("app_class, title, verdict", [
    (YT_APP, "YouTube", "block"),
    ("chrome-x.com__-Default", "Home / X", "block"),
    ("steam_app_123456", "Some Game", "block"),
    ("chromium", "YouTube", "nudge"),
    ("chromium", "Home / X", "nudge"),
    ("chromium", "Docs", None),
    ("Alacritty", "yt-dlp youtube.com", None),
    ("chromium", "Calculus Lecture 4 - YouTube", None),  # study wins
])
def test_classify(app_class, title, verdict):
    assert focus_mod.classify(rules_mod.load(rules_mod.DEFAULTS), app_class, title) == verdict


@pytest.mark.parametrize("seconds, text", [(1500, "25m"), (1499, "25m"), (1441, "25m"), (1440, "24m"), (61, "2m"), (45, "45s")])
def test_countdown_rounds_up(seconds, text):
    assert focus_mod.fmt_remaining(seconds) == text


def test_tooltip_ignores_own_dashboard(tracker, clock):
    focus(tracker, "0xa", "Alacritty", "nvim")
    clock.now += 600
    focus(tracker, "0xt", "hyprhours", "Alacritty")
    clock.now += 600
    focus(tracker, None)
    assert tracker.tooltip() == "Today 10m\nCoding 10m"
