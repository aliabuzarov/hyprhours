"""`hyprhours web`: local dashboard (FastAPI + Jinja2 + vendored Chart.js) on 127.0.0.1 only.

Started on demand by `hyprhours web`; exits by itself after IDLE_SHUTDOWN_S without requests.
"""

import asyncio
import json
import os
import time
import tomllib
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import db, report, rules
from ..daemon import fmt_duration

HOST = "127.0.0.1"  # never 0.0.0.0
PORT = 8765
URL = f"http://{HOST}:{PORT}"
APP_ID = "hyprhours"  # /healthz answer, so we never mistake another server on the port for ours
IDLE_SHUTDOWN_S = 600
WATCHDOG_S = 30  # how often the idle check runs
HERE = Path(__file__).parent

# Fallback theme: dark background, red accent (used when the Omarchy theme can't be read).
DEFAULT_THEME = {"background": "#1b1112", "foreground": "#f2e8e8", "surface": "#372223", "accent": "#d66b6b"}
# Category colors for the web (the Omarchy theme's ANSI palette is all reds, so categories get a
# distinct palette tuned for a dark background; distraction uses the theme's accent).
CATEGORY_COLORS = {"coding": "#8fbf6a", "study": "#6aa7d6", "comms": "#d6b36a", "music": "#b48ead",
                   "system": "#88c0d0", "personal": "#e0a070", "career": "#a0a0e0",
                   "writing": "#d8c8a8", "creative": "#e88fb4", "planning": "#7fc8a9",
                   rules.UNCATEGORIZED: "#6e5a5b", rules.IGNORE: "#4a3a3b"}
EXTRA_COLORS = ["#d0d080", "#c0a0d0", "#a8d8e8", "#e8b0a0", "#b0b0b0"]


def code_mtime() -> float:
    """Newest modification time of the tracker's code/templates/styles (to spot a stale server)."""
    package = HERE.parent
    files = [*package.rglob("*.py"), *(HERE / "templates").iterdir(), HERE / "static" / "style.css"]
    return max(f.stat().st_mtime for f in files)


def theme() -> dict[str, str]:
    """Colors from ~/.config/omarchy/current/theme/colors.toml, falling back to DEFAULT_THEME."""
    try:
        t = tomllib.loads((Path.home() / ".config/omarchy/current/theme/colors.toml").read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return dict(DEFAULT_THEME)
    return {
        "background": t.get("background", DEFAULT_THEME["background"]),
        "foreground": t.get("foreground", DEFAULT_THEME["foreground"]),
        "surface": t.get("selection_background", DEFAULT_THEME["surface"]),
        "accent": t.get("accent", DEFAULT_THEME["accent"]),
    }


def category_colors(categories, accent: str) -> dict[str, str]:
    colors, extra = {}, iter(EXTRA_COLORS * 4)
    for cat in categories:
        if cat == "distraction":
            colors[cat] = accent
        else:
            colors[cat] = CATEGORY_COLORS.get(cat) or next(extra)
    return colors


# --- data -------------------------------------------------------------------------------------

def midnight(d: date) -> float:
    return datetime.combine(d, datetime.min.time()).timestamp()


def _ranked(totals: dict, limit: int) -> list:
    return sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]


def today_data(conn, r: rules.Rules, now: float | None = None) -> dict:
    now = now or time.time()
    start = midnight(date.fromtimestamp(now))
    rows = [(s, e, c, t, r.categorize(c, t)) for s, e, c, t in db.intervals(conn, start, now)]
    rows = [row for row in rows if row[4] != rules.IGNORE]

    by_cat: dict[str, float] = {}
    by_title: dict[tuple, float] = {}
    blocks: list[dict] = []
    for s, e, c, t, cat in rows:
        by_cat[cat] = by_cat.get(cat, 0) + e - s
        by_title[(t, c, cat)] = by_title.get((t, c, cat), 0) + e - s
        if blocks and blocks[-1]["category"] == cat and s - blocks[-1]["end"] < 5:
            blocks[-1]["end"] = e  # contiguous run of the same category -> one block
        else:
            blocks.append({"start": s, "end": e, "category": cat})

    # timeline spans whole hours from the first activity until now
    span_start = start + 3600 * int((rows[0][0] - start) // 3600) if rows else now - 3600
    span_end = max(span_start + 3600, start + 3600 * -(-(now - start) // 3600))
    span = span_end - span_start
    for b in blocks:
        b["left"] = 100 * (b["start"] - span_start) / span
        b["width"] = max(100 * (b["end"] - b["start"]) / span, 0.15)
        b["label"] = (f"{b['category']} {datetime.fromtimestamp(b['start']):%H:%M}–"
                      f"{datetime.fromtimestamp(b['end']):%H:%M} ({fmt_duration(b['end'] - b['start'])})")
    hours = [{"left": 100 * (h - span_start) / span, "label": f"{datetime.fromtimestamp(h):%H}"}
             for h in range(int(span_start), int(span_end) + 1, 3600)]

    total = sum(by_cat.values())
    cats = _ranked(by_cat, 50)
    return {
        "total": total,
        "categories": [{"name": c, "seconds": s, "share": s / total if total else 0} for c, s in cats],
        "blocks": blocks,
        "hours": hours,
        "top_apps": [_app_row(a) for a in report.top_apps([(cat, c, t, e - s) for s, e, c, t, cat in rows], 10)],
        "top_titles": [{"title": t, "app": c, "category": cat, "seconds": s}
                       for (t, c, cat), s in _ranked(by_title, 10)],
    }


def _app_row(a: report.AppRow) -> dict:
    return {
        "label": a.label,
        "seconds": a.seconds,
        "category": a.category,
        "split": [{"category": c, "seconds": s} for c, s in a.split()],
        "children": [_app_row(child) for child in a.children],
    }


def week_data(conn, r: rules.Rules, now: float | None = None) -> dict:
    now = now or time.time()
    today = date.fromtimestamp(now)
    days, totals = [], {}
    for ago in range(6, -1, -1):
        d = today - timedelta(days=ago)
        per_cat: dict[str, float] = {}
        for c, t, s in db.usage(conn, midnight(d), min(midnight(d + timedelta(days=1)), now)):
            cat = r.categorize(c, t)
            if cat != rules.IGNORE:
                per_cat[cat] = per_cat.get(cat, 0) + s
        days.append({"label": f"{d:%a %d}", "per_cat": per_cat, "total": sum(per_cat.values())})
        for cat, s in per_cat.items():
            totals[cat] = totals.get(cat, 0) + s
    return {"days": days, "categories": [c for c, _ in _ranked(totals, 50)], "total": sum(totals.values())}


def heatmap_data(conn, r: rules.Rules, weeks: int = 4, now: float | None = None) -> dict:
    """Active minutes per (weekday, hour) over the last `weeks` weeks."""
    now = now or time.time()
    since = midnight(date.fromtimestamp(now) - timedelta(days=7 * weeks - 1))
    grid = [[0.0] * 24 for _ in range(7)]
    for s, e, c, t in db.intervals(conn, since, now):
        if r.categorize(c, t) == rules.IGNORE:
            continue
        while s < e:  # split at hour boundaries
            dt = datetime.fromtimestamp(s)
            boundary = (dt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
            grid[dt.weekday()][dt.hour] += min(e, boundary) - s
            s = boundary
    peak = max(max(row) for row in grid) or 1
    return {
        "weeks": weeks,
        "rows": [{"day": day, "cells": [{"minutes": round(v / 60), "level": v / peak} for v in row]}
                 for day, row in zip(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], grid)],
    }


def rules_data(conn, r: rules.Rules, days: int = 7, now: float | None = None) -> dict:
    now = now or time.time()
    since = midnight(date.fromtimestamp(now) - timedelta(days=days - 1))
    unc: dict[tuple, float] = {}
    for c, t, s in db.usage(conn, since, now):
        if r.categorize(c, t) == rules.UNCATEGORIZED:
            unc[(c, t)] = unc.get((c, t), 0) + s
    return {
        "path": str(rules.rules_path()),
        "rules": [{"category": x.category, "class": x.cls.pattern if x.cls else "",
                   "title": x.title.pattern if x.title else ""} for x in r.rules],
        "redact": [p.pattern for p in r.redact],
        "days": days,
        "uncategorized": [{"app": c, "title": t, "seconds": s} for (c, t), s in _ranked(unc, 30)],
    }


# --- app --------------------------------------------------------------------------------------

def create_app():
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse
    from fastapi.staticfiles import StaticFiles
    from fastapi.templating import Jinja2Templates

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.last_request = time.time()
    loaded = code_mtime()
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["dur"] = fmt_duration

    @app.middleware("http")
    async def touch(request, call_next):
        app.state.last_request = time.time()
        return await call_next(request)

    def page(request: Request, name: str, data: dict, categories=()) -> HTMLResponse:
        t = theme()
        colors = category_colors(categories, t["accent"])
        return templates.TemplateResponse(request, f"{name}.html", {
            "page": name, "theme": t, "colors": colors, "data": data,
            # window titles are page-controlled: escape "<" so a title can't close the <script> tag
            "data_json": json.dumps({"data": data, "colors": colors}).replace("<", "\\u003c"),
        })

    def load():
        return db.connect(), rules.load()

    @app.get("/healthz")
    def healthz() -> dict:
        return {"app": APP_ID, "pid": os.getpid(), "code": loaded}

    @app.get("/", response_class=HTMLResponse)
    def today(request: Request):
        conn, r = load()
        d = today_data(conn, r)
        return page(request, "today", d, [c["name"] for c in d["categories"]])

    @app.get("/week", response_class=HTMLResponse)
    def week(request: Request):
        conn, r = load()
        d = week_data(conn, r)
        return page(request, "week", d, d["categories"])

    @app.get("/heatmap", response_class=HTMLResponse)
    def heatmap(request: Request):
        conn, r = load()
        return page(request, "heatmap", heatmap_data(conn, r))

    @app.get("/rules", response_class=HTMLResponse)
    def rules_page(request: Request):
        conn, r = load()
        d = rules_data(conn, r)
        return page(request, "rules", d, sorted({x["category"] for x in d["rules"]}))

    return app


def serve() -> None:
    """Run the server in the foreground until IDLE_SHUTDOWN_S pass without a request."""
    import uvicorn

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning", access_log=False))

    async def watchdog() -> None:
        while not server.should_exit:
            await asyncio.sleep(WATCHDOG_S)
            if time.time() - app.state.last_request > IDLE_SHUTDOWN_S:
                server.should_exit = True

    async def main() -> None:
        task = asyncio.create_task(watchdog())
        await server.serve()
        task.cancel()

    asyncio.run(main())


def health() -> dict | None:
    """/healthz of *our* server on the port, or None (not running, or something else is there)."""
    try:
        with urllib.request.urlopen(f"{URL}/healthz", timeout=0.5) as resp:
            h = json.load(resp)
    except (OSError, ValueError):
        return None
    return h if isinstance(h, dict) and h.get("app") == APP_ID else None


def running() -> bool:
    return health() is not None


def is_stale(h: dict) -> bool:
    """Was this server started before the code on disk last changed (update / reinstall)?"""
    return h.get("code", 0) < code_mtime()
