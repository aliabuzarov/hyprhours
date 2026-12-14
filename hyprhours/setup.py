"""`hyprhours setup hypr|waybar` and `hyprhours uninstall`: the only places that edit your configs.

Every edit lives between `>>> hyprhours >>>` / `<<< hyprhours <<<` markers (or is a single
`custom/hyprhours` / `#custom-hyprhours` token), so setup is idempotent and uninstall removes
exactly what setup added. Changes are planned first (`--dry-run` shows them as diffs); applying
them backs up the whole config folder to `~/.config/<name>.bak-<timestamp>` first.
"""

import difflib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import env, settings

BEGIN, END = ">>> hyprhours >>>", "<<< hyprhours <<<"
MODULE = "custom/hyprhours"
CSS_ID = "#custom-hyprhours"
DASH_CLASS = "hyprhours"
DASH_SIZE = (700, 450)
ICON = "\U000f051b"  # nf-md-timer_outline
STATUS_FALLBACK = {"text": ICON, "class": "stopped", "tooltip": "hyprhours not running"}


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


@dataclass
class Change:
    path: Path
    old: str
    new: str

    def diff(self) -> str:
        return "".join(difflib.unified_diff(self.old.splitlines(True), self.new.splitlines(True),
                                            f"{self.path} (current)", f"{self.path} (after)"))


# --- marked blocks ---------------------------------------------------------------------------

def _block_re(comment: str) -> re.Pattern:
    open_ = re.escape(comment)
    return re.compile(rf"\n?[ \t]*{open_} {re.escape(BEGIN)}[^\n]*\n.*?[ \t]*{open_} {re.escape(END)}[^\n]*\n?", re.S)


def put_block(text: str, body: str, comment: str = "#") -> str:
    """Replace our marked block, or append it (after a blank line) if there is none."""
    close = " */" if comment == "/*" else ""
    block = f"\n{comment} {BEGIN}{close}\n{body.rstrip()}\n{comment} {END}{close}\n"
    pattern = _block_re(comment)
    if pattern.search(text):
        return pattern.sub(lambda _: block, text, count=1)
    return text.rstrip("\n") + "\n" + block


def drop_block(text: str, comment: str = "#") -> str:
    return _block_re(comment).sub("\n", text, count=1).rstrip("\n") + "\n" if _block_re(comment).search(text) else text


# --- Hyprland ----------------------------------------------------------------------------------

@dataclass
class HyprInfo:
    version: tuple[int, int, int]
    reserved_top: int  # bar height (exclusive zone) on the focused monitor
    gaps_out: tuple[int, int, int, int]  # top right bottom left
    border: int


def _hyprctl_json(*args) -> object:
    return json.loads(subprocess.run(["hyprctl", *args, "-j"], capture_output=True, text=True, timeout=5).stdout)


def hypr_info() -> HyprInfo:
    tag = _hyprctl_json("version").get("tag", "v0.0.0")
    version = tuple(int(x) for x in re.findall(r"\d+", tag)[:3])
    monitors = _hyprctl_json("monitors")
    mon = next((m for m in monitors if m.get("focused")), monitors[0])
    gaps = _hyprctl_json("getoption", "general:gaps_out")
    values = [int(x) for x in str(gaps.get("custom") or gaps.get("int", 0)).split()] or [0]
    values = (values * 4)[:4] if len(values) == 1 else (values + values)[:4]
    border = int(_hyprctl_json("getoption", "general:border_size").get("int", 0))
    return HyprInfo(version, int(mon["reserved"][1]), tuple(values), border)


def window_rules(info: HyprInfo) -> str:
    """Float the dashboard window top-right, just under the bar (Hyprland >= 0.53 rule syntax).
    `move` uses the fixed width, not window_w: move is evaluated before the size rule applies."""
    w, h = DASH_SIZE
    top, right = info.gaps_out[0], info.gaps_out[1]
    x = w + right + info.border
    y = info.reserved_top + top + info.border
    m = f"match:class ^{DASH_CLASS}$"
    return (f"windowrule = float on, {m}\n"
            f"windowrule = size {w} {h}, {m}\n"
            f"windowrule = move (monitor_w-{x}) {y}, {m}")


def idle_timeout(hypridle_text: str) -> int:
    """Fire before the user's own shortest listener (screensaver/lock), at most 120 s: e.g.
    Omarchy's screensaver at 150 s resets hypridle's timer, so a later listener would fire late."""
    text = drop_block(hypridle_text)
    timeouts = [int(t) for t in re.findall(r"^\s*timeout\s*=\s*(\d+)", text, re.M)]
    return max(30, min([120, *(t - 30 for t in timeouts)]))


def plan_hypr(exe: str, info: HyprInfo, hypr_dir: Path) -> tuple[list[Change], list[str]]:
    changes, notes = [], []
    main = hypr_dir / "hyprland.conf"
    if not main.exists():
        raise SystemExit(f"{main} not found: is Hyprland configured?")
    main_old = main.read_text()
    autostart = hypr_dir / "autostart.conf"
    use_autostart = autostart.exists() and "autostart.conf" in main_old  # Omarchy-style split config
    launch = " ".join(env.launch_prefix() + [exe, "daemon"])
    autostart_body = f"# screen time daemon (records the focused window; see `hyprhours today`)\nexec-once = {launch}"

    parts = []  # one marked block per file
    if info.version >= (0, 53, 0):
        parts.append(f"# hyprhours dashboard window (`hyprhours dash --window`)\n{window_rules(info)}")
    else:
        notes.append(f"Hyprland {'.'.join(map(str, info.version))} < 0.53: skipped the dashboard window rules "
                     "(they use the 0.53+ syntax); the dashboard opens as a normal window.")
    if use_autostart:
        changes.append(Change(autostart, autostart.read_text(), put_block(autostart.read_text(), autostart_body)))
    else:
        parts.append(autostart_body)
    main_new = put_block(main_old, "\n\n".join(parts)) if parts else drop_block(main_old)
    changes.insert(0, Change(main, main_old, main_new))

    hypridle = hypr_dir / "hypridle.conf"
    if hypridle.exists():
        old = hypridle.read_text()
        t = idle_timeout(old)
        body = ("# mark idle before your screensaver/lock listeners fire (idle time isn't counted)\n"
                f"listener {{\n    timeout = {t}\n    on-timeout = {exe} idle --since {t}\n"
                f"    on-resume = {exe} active\n}}")
        changes.append(Change(hypridle, old, put_block(old, body)))
    else:
        notes.append(f"{hypridle} not found: idle time will be counted as usage (install hypridle to fix).")
    return [c for c in changes if c.old != c.new], notes


# --- Waybar ------------------------------------------------------------------------------------

def _tokens(text: str):
    """(kind, value, start, end) for JSONC: kind is 'str' or a punctuation char; comments skipped."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            i = text.find("\n", i) if "\n" in text[i:] else n
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
        elif c == '"':
            j = i + 1
            while text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            yield "str", json.loads(text[i:j + 1]), i, j + 1
            i = j + 1
        elif c in "{}[],:":
            yield c, c, i, i + 1
            i += 1
        else:
            i += 1


def strip_jsonc(text: str) -> str:
    out, last = [], 0
    for kind, _, start, end in _tokens(text):
        out.append(re.sub(r"//[^\n]*|/\*.*?\*/", "", text[last:start], flags=re.S))
        out.append(text[start:end])
        last = end
    out.append(re.sub(r"//[^\n]*|/\*.*?\*/", "", text[last:], flags=re.S))
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def parse_jsonc(text: str):
    return json.loads(strip_jsonc(text))


def used_signals(config: dict) -> set[int]:
    return {int(v["signal"]) for k, v in config.items() if isinstance(v, dict) and k != MODULE and "signal" in v}


def free_signal(config: dict) -> int:
    """11 if free (Omarchy uses 7-10), else the next free one upwards, low numbers last."""
    used = used_signals(config)
    return next(n for n in [*range(11, 31), *range(1, 11)] if n not in used)


def waybar_module(exe: str, signal_number: int) -> dict:
    fallback = json.dumps(STATUS_FALLBACK, ensure_ascii=False, separators=(",", ":"))
    return {
        "exec": f"cat $XDG_RUNTIME_DIR/hyprhours-status.json 2>/dev/null || echo '{fallback}'",
        "return-type": "json",
        "interval": 30,
        "signal": signal_number,
        "on-click": f"{exe} dash --window",
        "on-click-right": f"{exe} web",
        "tooltip": True,
    }


def add_to_config(text: str, module: dict, before: str = "bluetooth") -> str:
    """Put MODULE into modules-right (before `before`, else first) and its definition, in a
    marked block, at the top of the bar object. Comments and formatting are kept."""
    text = remove_from_config(text)
    toks = list(_tokens(text))
    if not toks or toks[0][0] != "{":
        raise ValueError("expected a single bar object (multi-bar configs: add the module by hand)")
    # 1) the modules-right entry
    for k, (kind, value, start, _) in enumerate(toks):
        if kind == "str" and value == "modules-right" and toks[k + 1][0] == ":" and toks[k + 2][0] == "[":
            arr = k + 2
            break
    else:
        raise ValueError('no "modules-right" array found')
    items = []
    depth = 0
    for kind, value, start, end in toks[arr + 1:]:
        if kind in "[{":
            depth += 1
        elif kind in "]}":
            if depth == 0:
                close = start
                break
            depth -= 1
        elif kind == "str" and depth == 0:
            items.append((value, start))
    target = next((s for v, s in items if v == before), items[0][1] if items else None)
    if target is None:
        pos = close
        text = text[:pos] + f'"{MODULE}"' + text[pos:]
    else:
        line_start = text.rfind("\n", 0, target) + 1
        indent = text[line_start:target]
        sep = "\n" + indent if indent.strip() == "" and line_start > 0 else " "
        text = text[:target] + f'"{MODULE}",{sep}' + text[target:]
    # 2) the module definition, right after the opening brace of the bar object (unchanged
    #    offset: the entry above was inserted after it)
    brace_line_end = text.index("\n", toks[0][2]) + 1
    nxt = text[brace_line_end:]
    indent = re.match(r"[ \t]*", nxt).group(0) or "  "
    body = json.dumps({MODULE: module}, indent=len(indent.expandtabs()), ensure_ascii=False)[1:-1].strip("\n")
    block = f"{indent}// {BEGIN}\n{body},\n{indent}// {END}\n"
    return text[:brace_line_end] + block + text[brace_line_end:]


def remove_from_config(text: str) -> str:
    text = _block_re("//").sub("\n", text, count=1) if _block_re("//").search(text) else text
    for kind, value, start, end in _tokens(text):
        if kind == "str" and value == MODULE:
            rest = list(_tokens(text[end:]))
            if rest and rest[0][0] == ",":
                after_comma = end + rest[0][3]
                nxt = rest[1][2] + end if len(rest) > 1 else after_comma
                return text[:start] + text[nxt:]
            prev_comma = text.rfind(",", 0, start)
            return text[:prev_comma] + text[end:]
    return text


def _css_without_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), css, flags=re.S)


def has_accent(css: str, css_dir: Path) -> bool:
    """Is `@accent` defined in style.css or a file it @imports (e.g. an Omarchy theme)?"""
    if re.search(r"@define-color\s+accent\b", css):
        return True
    for imp in re.findall(r'@import\s+(?:url\()?["\']([^"\']+)["\']', css):
        try:
            if re.search(r"@define-color\s+accent\b", (css_dir / imp).read_text()):
                return True
        except OSError:
            pass
    return False


def add_to_css(css: str, css_dir: Path, before: str = "bluetooth") -> str:
    """Join the selector list that styles the right-side icons (#cpu...), so the icon looks like
    its neighbours; then a marked block for the focus/stopped states and neighbour spacing."""
    css = remove_from_css(css)
    plain = _css_without_comments(css)
    joined = False
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", plain):
        selectors, body = m.group(1), m.group(2)
        if re.search(r"#cpu\b", selectors) and "," in selectors and re.search(r"margin|min-width", body):
            pos = m.start(1) + re.search(r"#cpu\b", selectors).start()
            line_start = plain.rfind("\n", 0, pos) + 1
            sep = "\n" if plain[line_start:pos].strip() == "" else " "
            css = css[:pos] + f"{CSS_ID},{sep}" + css[pos:]
            joined = True
            break
    accent = "@accent" if has_accent(css, css_dir) else "#e06c75"
    rules = [f"{CSS_ID}.focus {{\n  color: {accent};\n}}", f"{CSS_ID}.stopped {{\n  opacity: 0.5;\n}}"]
    if joined:  # neighbours often space themselves with right margins only (e.g. Omarchy)
        n = re.search(rf"(?:^|\}})\s*#{re.escape(before)}\s*\{{([^}}]*)\}}", _css_without_comments(css))
        if n and "margin-right" in n.group(1) and not re.search(r"margin(-left)?\s*:", n.group(1)):
            right = re.search(r"margin-right\s*:\s*([^;]+);", n.group(1)).group(1).strip()
            rules.insert(0, f"/* same spacing as #{before}, which sits next to it */\n"
                            f"{CSS_ID} {{\n  margin-left: 0;\n  margin-right: {right};\n}}")
    else:
        rules.insert(0, f"{CSS_ID} {{\n  padding: 0 8px;\n}}")
    return put_block(css, "\n\n".join(rules), comment="/*")


def remove_from_css(css: str) -> str:
    css = drop_block(css, comment="/*")
    return re.sub(rf"{re.escape(CSS_ID)},(\n| )", "", css, count=1)


def find_waybar_config(waybar_dir: Path) -> Path | None:
    return next((p for p in (waybar_dir / n for n in ("config.jsonc", "config", "config.json")) if p.exists()), None)


def plan_waybar(exe: str, waybar_dir: Path, before: str = "bluetooth") -> tuple[list[Change], list[str], int]:
    config_path = find_waybar_config(waybar_dir)
    if not config_path:
        raise SystemExit(f"No Waybar config in {waybar_dir}")
    old = config_path.read_text()
    signal_number = free_signal(parse_jsonc(old))
    new = add_to_config(old, waybar_module(exe, signal_number), before)
    if MODULE not in parse_jsonc(new).get("modules-right", []):  # validate before anything is written
        raise SystemExit("Edited Waybar config doesn't validate; nothing was changed.")
    changes = [Change(config_path, old, new)]
    notes = [f"Waybar signal {signal_number} (free in your config) lets the daemon update the icon instantly."]
    css = waybar_dir / "style.css"
    if css.exists():
        changes.append(Change(css, css.read_text(), add_to_css(css.read_text(), waybar_dir, before)))
    return [c for c in changes if c.old != c.new], notes, signal_number


# --- uninstall ---------------------------------------------------------------------------------

def plan_uninstall(hypr_dir: Path, waybar_dir: Path) -> list[Change]:
    changes = []
    for name in ("hyprland.conf", "autostart.conf", "hypridle.conf"):
        p = hypr_dir / name
        if p.exists():
            changes.append(Change(p, p.read_text(), drop_block(p.read_text())))
    config_path = find_waybar_config(waybar_dir)
    if config_path:
        changes.append(Change(config_path, config_path.read_text(), remove_from_config(config_path.read_text())))
    css = waybar_dir / "style.css"
    if css.exists():
        changes.append(Change(css, css.read_text(), remove_from_css(css.read_text())))
    return [c for c in changes if c.old != c.new]


# --- applying ------------------------------------------------------------------------------------

def backup(folder: Path) -> Path:
    dest = folder.with_name(f"{folder.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copytree(folder, dest, symlinks=True)
    return dest


def apply(changes: list[Change]) -> list[Path]:
    """Back up every touched config folder once, then write the changes. Returns the backups."""
    backups = [backup(folder) for folder in dict.fromkeys(c.path.parent for c in changes)]
    for c in changes:
        c.path.write_text(c.new)
    return backups


def reload_hyprland() -> str:
    subprocess.run(["hyprctl", "reload"], capture_output=True, timeout=10)
    return subprocess.run(["hyprctl", "configerrors"], capture_output=True, text=True, timeout=10).stdout.strip()


def restart_hypridle() -> None:
    """hypridle doesn't reload its config by itself."""
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", "hypridle.service"]).returncode == 0:
        subprocess.run(["systemctl", "--user", "restart", "hypridle.service"])
        return
    subprocess.run(["pkill", "-x", "hypridle"])
    env.spawn(["hypridle"])


def reload_waybar() -> bool:
    """`killall -SIGUSR2 waybar` reloads config and style; returns whether Waybar still runs."""
    subprocess.run(["killall", "-SIGUSR2", "waybar"], capture_output=True)
    time.sleep(1.5)
    return subprocess.run(["pgrep", "-x", "waybar"], capture_output=True).returncode == 0


def save_signal(number: int) -> None:
    settings.save({**settings.load(), "waybar_signal": number})
