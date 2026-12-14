"""Web dashboard: pages render, data aggregation, and safety (localhost-only, title escaping)."""

import json
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from hyprhours import db, rules, web


@pytest.fixture
def env(tmp_path, monkeypatch):
    for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(var, str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))  # no real Omarchy theme -> fallback colors
    return db.connect(), rules.load()


def add(conn, start, minutes, app_class, title, idle=0):
    iid = db.open_interval(conn, start, app_class, title, 1, is_idle=idle)
    db.set_end(conn, iid, start + minutes * 60)


def today_at(hour, minute=0):
    return datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


def test_binds_localhost_only():
    assert web.HOST == "127.0.0.1" and web.URL == "http://127.0.0.1:8765"


@pytest.mark.parametrize("path", ["/", "/week", "/heatmap", "/rules", "/healthz"])
def test_pages_render_empty_and_with_data(env, path):
    conn, _ = env
    client = TestClient(web.create_app())
    assert client.get(path).status_code == 200
    add(conn, time.time() - 1200, 10, "Alacritty", "nvim")
    add(conn, time.time() - 600, 5, "chromium", "YouTube")
    resp = client.get(path)
    assert resp.status_code == 200
    if path == "/healthz":
        h = resp.json()
        assert h["app"] == web.APP_ID and h["pid"] > 0 and not web.is_stale(h)
        assert web.is_stale({**h, "code": h["code"] - 1})
    elif path in ("/", "/rules"):
        assert "hyprhours" in resp.text


def test_page_controlled_titles_cannot_break_out(env):
    conn, _ = env
    evil = '</script><script>alert(1)</script>'
    add(conn, time.time() - 600, 5, "chromium", evil)
    html = TestClient(web.create_app()).get("/").text
    assert evil not in html  # neither in the JSON blob nor in the escaped table
    blob = html.split('<script id="page-data" type="application/json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(blob)["data"]["top_titles"][0]["title"] == evil


def test_today_blocks_merge_contiguous_same_category(env):
    conn, r = env
    add(conn, today_at(9), 30, "Alacritty", "nvim")
    add(conn, today_at(9, 30), 30, "kitty", "make")   # contiguous, same category -> merged
    add(conn, today_at(10), 15, "chromium", "YouTube")
    add(conn, today_at(11), 15, "Alacritty", "nvim")   # gap before -> new block
    d = web.today_data(conn, r, now=today_at(12))
    assert [(b["category"], round((b["end"] - b["start"]) / 60)) for b in d["blocks"]] == [
        ("coding", 60), ("distraction", 15), ("coding", 15)]
    assert d["hours"][0]["label"] == "09" and d["total"] == 90 * 60
    assert d["categories"][0] == {"name": "coding", "seconds": 75 * 60, "share": 75 / 90}


def test_idle_time_is_excluded(env):
    conn, r = env
    add(conn, today_at(9), 30, "Alacritty", "nvim")
    add(conn, today_at(9, 30), 60, None, None, idle=1)
    assert web.today_data(conn, r, now=today_at(12))["total"] == 30 * 60


def test_heatmap_splits_at_hour_boundaries(env):
    conn, _ = env
    start = today_at(9, 30)
    add(conn, start, 90, "Alacritty", "nvim")  # 09:30-11:00
    d = web.heatmap_data(conn, rules.load(), now=today_at(12))
    row = d["rows"][datetime.fromtimestamp(start).weekday()]["cells"]
    assert [row[h]["minutes"] for h in (9, 10, 11)] == [30, 60, 0]
    assert row[10]["level"] == 1.0


def test_week_has_seven_days(env):
    conn, r = env
    add(conn, today_at(9) - 86400, 60, "Alacritty", "nvim")
    d = web.week_data(conn, r)
    assert len(d["days"]) == 7 and d["days"][-2]["per_cat"] == {"coding": 3600}


def test_theme_falls_back_and_distraction_uses_accent(env):
    t = web.theme()
    assert t == web.DEFAULT_THEME
    assert web.category_colors(["distraction", "coding", "gaming"], t["accent"]) == {
        "distraction": t["accent"], "coding": web.CATEGORY_COLORS["coding"], "gaming": web.EXTRA_COLORS[0]}


def test_ignored_windows_are_left_out_everywhere(env):
    conn, r = env
    add(conn, today_at(9), 30, "Alacritty", "nvim")
    add(conn, today_at(10), 20, "hyprhours", "Alacritty")                     # tt dash
    add(conn, today_at(11), 10, "chrome-127.0.0.1__-Default", "hyprhours · Today")  # tt web
    now = today_at(12)
    today = web.today_data(conn, r, now=now)
    assert today["total"] == 30 * 60 and [c["name"] for c in today["categories"]] == ["coding"]
    assert [a["label"] for a in today["top_apps"]] == ["Alacritty"]
    assert web.week_data(conn, r, now=now)["days"][-1]["per_cat"] == {"coding": 1800}
    assert sum(c["minutes"] for row in web.heatmap_data(conn, r, now=now)["rows"] for c in row["cells"]) == 30


def test_top_apps_nest_browser_sites(env):
    conn, r = env
    add(conn, today_at(9), 10, "chromium", "Refactor parser module - Claude")
    add(conn, today_at(9, 10), 5, "chromium", "cooking basics - YouTube")
    apps = web.today_data(conn, r, now=today_at(12))["top_apps"]
    assert apps[0]["label"] == "chromium"
    assert apps[0]["split"] == [{"category": "coding", "seconds": 600}, {"category": "distraction", "seconds": 300}]
    assert [c["label"] for c in apps[0]["children"]] == ["chromium › Claude", "chromium › YouTube"]
    html = TestClient(web.create_app()).get("/").text
    assert "chromium ›" in html and "Claude" in html
