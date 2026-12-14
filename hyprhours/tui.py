"""`hyprhours dash`: live Textual dashboard (opened in a floating terminal from the Waybar icon)."""

import typer
from rich.bar import Bar
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Footer, Static

from . import cli
from .focus import fmt_remaining
from .rules import color

REFRESH_S = 5.0


class Dash(App):
    TITLE = "hyprhours"
    CSS = """
    Screen { padding: 1 2; background: ansi_default; }  /* terminal (Omarchy theme) background */
    #now, #cats { margin-bottom: 1; }
    """
    BINDINGS = [("q", "quit", "Quit"), ("r", "refresh", "Refresh")]

    def compose(self) -> ComposeResult:
        yield Static(id="now")
        yield Static(id="cats")
        yield Static(id="titles")
        yield Footer()

    def on_mount(self) -> None:
        if "textual-ansi" in self.available_themes:
            self.theme = "textual-ansi"  # use the terminal's (Omarchy theme) colors
        self.action_refresh()
        self.set_interval(REFRESH_S, self.action_refresh)

    def action_refresh(self) -> None:
        status = cli.request("status")
        try:
            rows = cli._usage(1)
        except typer.Exit:
            self.query_one("#now", Static).update(Text("Error in rules.yaml — run `hyprhours today` for details", "red"))
            return
        total = sum(r[3] for r in rows)
        self.query_one("#now", Static).update(self._now(status, total))
        self.query_one("#cats", Static).update(self._categories(rows, total))
        self.query_one("#titles", Static).update(self._titles(rows))

    @staticmethod
    def _now(status: dict | None, total: float) -> Text:
        text = Text.assemble(("Today ", "bold"), (cli._dur(total), "bold"), " active\n")
        if status is None:
            text.append("Tracker not running", "red")
        elif status["idle"]:
            text.append("Idle", "dim")
        elif status["app_class"]:
            text.append("Now  ", "dim")
            text.append(status["app_class"])
            if status["title"]:
                text.append(f" — {status['title'][:120]}", "dim")
        if status and status.get("focus"):
            text.append("\nFocus  ", "dim")
            text.append(f"{fmt_remaining(status['focus']['remaining'])} left", "bold red")
        return text

    @staticmethod
    def _categories(rows, total: float) -> Table | Text:
        cats = cli._sum(rows, lambda r: (r[0],))
        if not cats:
            return Text("No activity recorded today.", "dim")
        table = Table(box=None, show_header=False, expand=True, padding=(0, 1, 0, 0))
        table.add_column(no_wrap=True)
        table.add_column(ratio=1)
        table.add_column(justify="right", no_wrap=True)
        table.add_column(justify="right", no_wrap=True, style="dim")
        top = cats[0][1]
        for (cat,), s in cats:
            table.add_row(cli._cat(cat), Bar(size=top, begin=0, end=s, color=color(cat)), cli._dur(s), f"{s / total:.0%}")
        return table

    @staticmethod
    def _titles(rows, limit: int = 5) -> Table:
        table = Table(title="Top titles", title_justify="left", title_style="bold", box=None,
                      show_header=False, expand=True, padding=(0, 1, 0, 0))
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        table.add_column(no_wrap=True, overflow="ellipsis", max_width=14, style="dim")
        table.add_column(justify="right", no_wrap=True)
        for (cat, cls, title), s in cli._sum(rows, lambda r: (r[0], r[1], r[2]))[:limit]:
            table.add_row(Text.assemble(("● ", color(cat)), title or "(no title)"), cls or "—", cli._dur(s))
        return table
