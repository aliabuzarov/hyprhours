"""hyprhours: screen time for Hyprland."""


def main() -> None:
    """`hyprhours` / `hrs` entry point. `hyprhours daemon` bypasses Typer/Rich to keep the long-running daemon's RAM low."""
    import sys

    if sys.argv[1:] == ["daemon"]:
        from .daemon import main as daemon_main

        return daemon_main()
    from .cli import app

    app()
