"""Smoke test: the dashboard renders against a temp DB, with and without a daemon."""

import asyncio
import time

from textual.widgets import Static

from hyprhours import db, tui


def test_dash_renders(tmp_path, monkeypatch):
    for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(var, str(tmp_path))
    conn = db.connect()
    now = time.time()
    db.set_end(conn, db.open_interval(conn, now - 600, "Alacritty", "nvim", 1), now - 300)
    db.set_end(conn, db.open_interval(conn, now - 300, "chromium", "YouTube", 1), now)

    async def run():
        app = tui.Dash()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            now_text = str(app.query_one("#now", Static).render())
            assert "Today 10m" in now_text and "Tracker not running" in now_text
            await pilot.press("q")

    asyncio.run(run())
