"""Hyprland IPC: socket discovery, socket1 queries, socket2 event stream + line parsing."""

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path

log = logging.getLogger(__name__)

# Events we care about -> number of comma-separated fields. The last field may itself
# contain commas (window titles), so we split at most n-1 times.
_ARITY = {
    "activewindowv2": 1,  # address
    "windowtitlev2": 2,  # address, title
    "closewindow": 1,  # address
}

CONNECTED = "connected"  # pseudo-event yielded after every (re)connect


def socket_dir() -> Path:
    """Directory holding Hyprland's sockets.

    Prefers $HYPRLAND_INSTANCE_SIGNATURE, but falls back to the newest instance dir:
    the env var can be missing (uwsm/systemd launch) or stale (Hyprland restarted).
    """
    base = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "hypr"
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and (base / sig / ".socket2.sock").exists():
        return base / sig
    socks = list(base.glob("*/.socket2.sock"))
    if not socks:
        raise FileNotFoundError(f"no Hyprland instance under {base}")
    return max(socks, key=lambda p: p.stat().st_mtime).parent


def normalize_address(addr: str) -> str | None:
    """Events send bare hex ('55b5…'), queries send '0x55b5…'. Use the 0x form; '' -> None."""
    if not addr:
        return None
    return addr if addr.startswith("0x") else f"0x{addr}"


def parse_event(line: str) -> tuple[str, list[str]] | None:
    """'name>>a,b' -> ('name', ['a', 'b']) for events we track; None for everything else."""
    name, sep, data = line.rstrip("\n").partition(">>")
    n = _ARITY.get(name)
    if not sep or n is None:
        return None
    return name, data.split(",", n - 1)


async def _request(payload: str) -> bytes:
    reader, writer = await asyncio.open_unix_connection(socket_dir() / ".socket.sock")
    try:
        writer.write(payload.encode())
        await writer.drain()
        return await reader.read()  # Hyprland closes the connection after replying
    finally:
        writer.close()


async def query(cmd: str) -> dict | list:
    """Run a JSON query on socket1, e.g. query('activewindow')."""
    return json.loads(await _request(f"j/{cmd}"))


async def dispatch(args: str) -> str:
    """`hyprctl dispatch <args>` over socket1; returns Hyprland's reply ('ok' on success)."""
    return (await _request(f"dispatch {args}")).decode(errors="replace").strip()


async def events() -> AsyncIterator[tuple[str, list[str]]]:
    """Yield parsed socket2 events forever, reconnecting with backoff if the socket drops.

    Yields (CONNECTED, []) after each successful connect so the caller can resync state.
    """
    delay = 1.0
    while True:
        try:
            reader, writer = await asyncio.open_unix_connection(socket_dir() / ".socket2.sock")
        except OSError as e:
            log.warning("cannot connect to Hyprland (%s); retrying in %.0fs", e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
            continue
        delay = 1.0
        yield CONNECTED, []
        try:
            async for raw in reader:
                ev = parse_event(raw.decode(errors="replace"))
                if ev:
                    yield ev
        finally:
            writer.close()
        log.warning("Hyprland event socket closed; reconnecting")
