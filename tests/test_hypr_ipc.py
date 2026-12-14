"""Hyprland IPC: event-line parsing, socket discovery, reconnecting event stream, socket1 requests."""

import asyncio
import os
import time

import pytest

from hyprhours import hypr_ipc
from hyprhours.hypr_ipc import CONNECTED, normalize_address, parse_event


# --- line parsing (line formats as sent by Hyprland 0.56.2) ---------------------------------

@pytest.mark.parametrize("line, expected", [
    ("activewindowv2>>5f3a2b1c0d10\n", ("activewindowv2", ["5f3a2b1c0d10"])),
    ("activewindowv2>>\n", ("activewindowv2", [""])),  # no window focused (empty workspace)
    ("windowtitlev2>>5f3a2b1c0d10,(4) WhatsApp - Chromium\n",
     ("windowtitlev2", ["5f3a2b1c0d10", "(4) WhatsApp - Chromium"])),
    # titles may contain commas and '>>': only the first comma separates the fields
    ("windowtitlev2>>abc,Hello, world >> again\n", ("windowtitlev2", ["abc", "Hello, world >> again"])),
    ("windowtitlev2>>abc,\n", ("windowtitlev2", ["abc", ""])),
    ("closewindow>>5f3a2b1c7e20\n", ("closewindow", ["5f3a2b1c7e20"])),
    ("windowtitlev2>>abc,no newline", ("windowtitlev2", ["abc", "no newline"])),
])
def test_parse_tracked_events(line, expected):
    assert parse_event(line) == expected


@pytest.mark.parametrize("line", [
    "activewindow>>Alacritty,✳ README.md build notes\n",  # v1: we use v2 + a query instead
    "windowtitle>>5f3a2b1c4a30\n",
    "workspacev2>>2,2\n",
    "openwindow>>5f3a2b1c7e20,4,org.gnome.Nautilus,Loading…\n",
    "garbage without separator\n",
    "\n",
])
def test_ignore_untracked_or_malformed(line):
    assert parse_event(line) is None


@pytest.mark.parametrize("raw, expected", [
    ("5f3a2b1c0d10", "0x5f3a2b1c0d10"),
    ("0x5f3a2b1c0d10", "0x5f3a2b1c0d10"),
    ("", None),
])
def test_normalize_address(raw, expected):
    assert normalize_address(raw) == expected


# --- socket discovery --------------------------------------------------------------------

@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return tmp_path


def make_instance(runtime, sig, mtime):
    d = runtime / "hypr" / sig
    d.mkdir(parents=True)
    (d / ".socket2.sock").touch()
    os.utime(d / ".socket2.sock", (mtime, mtime))
    return d


def test_socket_dir_prefers_env(runtime, monkeypatch):
    current = make_instance(runtime, "current", time.time() - 100)
    make_instance(runtime, "newer", time.time())
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "current")
    assert hypr_ipc.socket_dir() == current


@pytest.mark.parametrize("env", [None, "stale-from-before-a-restart"])
def test_socket_dir_falls_back_to_newest_instance(runtime, monkeypatch, env):
    make_instance(runtime, "old", time.time() - 100)
    newest = make_instance(runtime, "new", time.time())
    if env:
        monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", env)
    else:
        monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert hypr_ipc.socket_dir() == newest


def test_socket_dir_without_hyprland(runtime, monkeypatch):
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    with pytest.raises(FileNotFoundError):
        hypr_ipc.socket_dir()


# --- event stream + socket1 against fake Hyprland sockets ------------------------------------

@pytest.fixture
def fake_hypr(runtime, monkeypatch):
    d = runtime / "hypr" / "s"
    d.mkdir(parents=True)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "s")
    return d


def test_events_parse_chunked_lines_and_reconnect(fake_hypr):
    sessions = [
        # first connection: a line split across two writes, an untracked event, then Hyprland goes away
        [b"activewindowv2>>ab", b"c\nworkspacev2>>2,2\nwindowtitlev2>>abc,Title, with comma\n"],
        # after the reconnect
        [b"closewindow>>abc\n"],
    ]

    async def run():
        async def serve(reader, writer):
            for chunk in sessions.pop(0):
                writer.write(chunk)
                await writer.drain()
                await asyncio.sleep(0.01)
            writer.close()

        server = await asyncio.start_unix_server(serve, fake_hypr / ".socket2.sock")
        got = []
        async for ev in hypr_ipc.events():
            got.append(ev)
            if len(got) == 5:
                break
        server.close()
        return got

    assert asyncio.run(asyncio.wait_for(run(), 5)) == [
        (CONNECTED, []),
        ("activewindowv2", ["abc"]),
        ("windowtitlev2", ["abc", "Title, with comma"]),
        (CONNECTED, []),  # resync signal after the reconnect
        ("closewindow", ["abc"]),
    ]


def test_query_and_dispatch_use_socket1(fake_hypr):
    (fake_hypr / ".socket2.sock").touch()  # an instance is identified by its event socket
    requests = []

    async def run():
        async def serve(reader, writer):
            req = (await reader.read(1024)).decode()
            requests.append(req)
            writer.write(b'{"address": "0xabc", "class": "Alacritty"}' if req.startswith("j/") else b"ok")
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(serve, fake_hypr / ".socket.sock")
        w = await hypr_ipc.query("activewindow")
        reply = await hypr_ipc.dispatch("movetoworkspacesilent special:blocked,address:0xabc")
        server.close()
        return w, reply

    w, reply = asyncio.run(asyncio.wait_for(run(), 5))
    assert w == {"address": "0xabc", "class": "Alacritty"} and reply == "ok"
    assert requests == ["j/activewindow", "dispatch movetoworkspacesilent special:blocked,address:0xabc"]
