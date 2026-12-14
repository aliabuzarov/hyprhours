"""`hyprhours setup` / `uninstall`: config edits on Omarchy-shaped (made-up) configs.

The key properties: the result is valid, setup is idempotent, and uninstall restores the
original files byte for byte.
"""

import json

import pytest

from hyprhours import setup as s

WAYBAR = """{
  // main bar
  "reload_style_on_change": true,
  "layer": "top",
  "height": 26,
  "modules-left": ["custom/omarchy", "hyprland/workspaces"],
  "modules-right": [
    "group/tray-expander",
    "bluetooth",
    "network",
    "cpu",
    "battery"
  ],
  "custom/update": { "exec": "check-updates", "signal": 7 },
  "custom/screenrecording-indicator": { "signal": 8 },
  "custom/idle-indicator": { "signal": 9 },
  "custom/notification-silencing-indicator": { "signal": 10 },
  "cpu": { "format": "x", "on-click": "btop" /* inline comment */ }
}
"""

CSS = """@import "../theme/waybar.css";

* {
  font-size: 12px;
}

#cpu,
#battery,
#pulseaudio {
  min-width: 12px;
  margin: 0 7.5px;
}

#bluetooth {
  margin-right: 17px;
}
"""

HYPRLAND = """# main config
source = ~/.config/hypr/autostart.conf

# Add any other personal Hyprland configuration below
"""
AUTOSTART = "# Extra autostart processes\n"
HYPRIDLE = """listener {
    timeout = 150
    on-timeout = screensaver
}

listener {
    timeout = 152
    on-timeout = lock
}
"""

EXE = "/home/user/.local/bin/hyprhours"
INFO = s.HyprInfo(version=(0, 56, 2), reserved_top=26, gaps_out=(4, 4, 4, 4), border=3)


# --- Waybar config -----------------------------------------------------------------------

def test_module_goes_before_bluetooth_with_a_free_signal():
    signal = s.free_signal(s.parse_jsonc(WAYBAR))
    assert signal == 11  # Omarchy uses 7-10
    new = s.add_to_config(WAYBAR, s.waybar_module(EXE, signal))
    cfg = s.parse_jsonc(new)  # still valid JSONC
    assert cfg["modules-right"] == ["group/tray-expander", "custom/hyprhours", "bluetooth", "network", "cpu", "battery"]
    m = cfg["custom/hyprhours"]
    assert m["signal"] == 11 and m["on-click"] == f"{EXE} dash --window" and m["on-click-right"] == f"{EXE} web"
    assert json.loads(m["exec"].split("echo '")[1].rstrip("'"))["class"] == "stopped"
    assert "// main bar" in new and "/* inline comment */" in new  # comments kept


def test_waybar_setup_is_idempotent_and_uninstall_restores_exactly():
    module = s.waybar_module(EXE, 11)
    once = s.add_to_config(WAYBAR, module)
    assert s.add_to_config(once, module) == once
    assert s.remove_from_config(once) == WAYBAR


def test_signal_skips_ones_in_use_searching_upwards():
    assert s.free_signal({"a": {"signal": 11}, "b": {"signal": 12}}) == 13
    assert s.free_signal({f"m{n}": {"signal": n} for n in range(11, 31)}) == 1


def test_falls_back_to_first_position_without_bluetooth():
    cfg = s.parse_jsonc(s.add_to_config(WAYBAR.replace('"bluetooth",\n    ', ""), s.waybar_module(EXE, 11)))
    assert cfg["modules-right"][0] == "custom/hyprhours"


def test_inline_modules_right():
    text = '{\n  "modules-right": ["network", "bluetooth"],\n  "layer": "top"\n}\n'
    new = s.add_to_config(text, s.waybar_module(EXE, 11))
    assert s.parse_jsonc(new)["modules-right"] == ["network", "custom/hyprhours", "bluetooth"]
    assert s.remove_from_config(new) == text


def test_multi_bar_config_is_refused():
    with pytest.raises(ValueError):
        s.add_to_config('[{"modules-right": []}]', s.waybar_module(EXE, 11))


# --- Waybar CSS --------------------------------------------------------------------------

@pytest.fixture
def css_dir(tmp_path):
    (tmp_path / "theme").mkdir()
    (tmp_path / "theme" / "waybar.css").write_text("@define-color accent #ff4a4a;\n")
    (tmp_path / "waybar").mkdir()
    return tmp_path / "waybar"


def test_css_joins_shared_rule_and_copies_neighbour_spacing(css_dir):
    new = s.add_to_css(CSS, css_dir)
    assert "#custom-hyprhours,\n#cpu,\n#battery," in new
    assert "color: @accent;" in new  # accent comes from the imported theme
    assert "margin-left: 0;\n  margin-right: 17px;" in new  # like #bluetooth
    assert s.add_to_css(new, css_dir) == new
    assert s.remove_from_css(new) == CSS


def test_css_without_theme_accent_or_shared_rule(tmp_path):
    new = s.add_to_css("#clock { margin: 0; }\n", tmp_path)
    assert "#custom-hyprhours {\n  padding: 0 8px;\n}" in new and "color: #e06c75;" in new
    assert s.remove_from_css(new) == "#clock { margin: 0; }\n"


# --- Hyprland ----------------------------------------------------------------------------

def test_window_rules_sit_under_the_bar():
    assert s.window_rules(INFO).splitlines() == [
        "windowrule = float on, match:class ^hyprhours$",
        "windowrule = size 700 450, match:class ^hyprhours$",
        "windowrule = move (monitor_w-707) 33, match:class ^hyprhours$",  # 700+4+3, 26+4+3
    ]


@pytest.mark.parametrize("text, timeout", [
    (HYPRIDLE, 120),                                   # screensaver at 150 -> fire before it
    ("listener {\n  timeout = 60\n}\n", 30),           # short lock: still >= 30 s
    ("listener {\n  timeout = 900\n}\n", 120),         # long lock: 120 s cap
    ("general {}\n", 120),                             # no listeners
])
def test_idle_timeout(text, timeout):
    assert s.idle_timeout(text) == timeout


def test_idle_timeout_ignores_our_own_listener():
    ours = s.put_block(HYPRIDLE, "listener {\n    timeout = 30\n}")
    assert s.idle_timeout(ours) == 120


@pytest.fixture
def hypr_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(s.env, "launch_prefix", lambda: ["uwsm-app", "--"])
    d = tmp_path / "hypr"
    d.mkdir()
    (d / "hyprland.conf").write_text(HYPRLAND)
    (d / "autostart.conf").write_text(AUTOSTART)
    (d / "hypridle.conf").write_text(HYPRIDLE)
    return d


def test_plan_hypr_omarchy_style(hypr_dir):
    changes, notes = s.plan_hypr(EXE, INFO, hypr_dir)
    by_name = {c.path.name: c.new for c in changes}
    assert "windowrule = move (monitor_w-707) 33, match:class ^hyprhours$" in by_name["hyprland.conf"]
    assert f"exec-once = uwsm-app -- {EXE} daemon" in by_name["autostart.conf"]
    assert "exec-once" not in by_name["hyprland.conf"]  # autostart.conf is sourced -> goes there
    assert f"on-timeout = {EXE} idle --since 120" in by_name["hypridle.conf"]
    assert notes == []


def test_plan_hypr_without_autostart_or_hypridle(tmp_path, monkeypatch):
    monkeypatch.setattr(s.env, "launch_prefix", lambda: [])
    d = tmp_path / "hypr"
    d.mkdir()
    (d / "hyprland.conf").write_text("monitor = , preferred, auto, 1\n")
    changes, notes = s.plan_hypr(EXE, INFO, d)
    new = changes[0].new
    assert f"exec-once = {EXE} daemon" in new and "windowrule = float on" in new
    assert new.count(s.BEGIN) == 1  # one block per file
    assert any("hypridle" in n for n in notes)


def test_old_hyprland_skips_window_rules(hypr_dir):
    changes, notes = s.plan_hypr(EXE, s.HyprInfo((0, 50, 0), 26, (4, 4, 4, 4), 3), hypr_dir)
    assert all("windowrule" not in c.new for c in changes) and "0.53" in notes[0]


def test_setup_twice_then_uninstall_restores_everything(hypr_dir, css_dir):
    waybar_dir = css_dir
    (waybar_dir / "config.jsonc").write_text(WAYBAR)
    (waybar_dir / "style.css").write_text(CSS)
    originals = {p: p.read_text() for p in [*hypr_dir.iterdir(), *waybar_dir.iterdir()]}
    for _ in range(2):  # running setup again must not duplicate anything
        hypr_changes, _ = s.plan_hypr(EXE, INFO, hypr_dir)
        waybar_changes, _, _ = s.plan_waybar(EXE, waybar_dir)
        for c in hypr_changes + waybar_changes:
            c.path.write_text(c.new)
    assert (hypr_dir / "hypridle.conf").read_text().count(s.BEGIN) == 1
    assert s.plan_hypr(EXE, INFO, hypr_dir)[0] == []  # nothing left to do
    for c in s.plan_uninstall(hypr_dir, waybar_dir):
        c.path.write_text(c.new)
    assert {p: p.read_text() for p in originals} == originals


def test_apply_backs_up_each_folder_once(hypr_dir):
    changes, _ = s.plan_hypr(EXE, INFO, hypr_dir)
    backups = s.apply(changes)
    assert len(backups) == 1 and backups[0].name.startswith("hypr.bak-")
    assert (backups[0] / "hyprland.conf").read_text() == HYPRLAND  # the backup is the original
    assert s.BEGIN in (hypr_dir / "hyprland.conf").read_text()


def test_diff_shows_the_change(hypr_dir):
    change = s.plan_hypr(EXE, INFO, hypr_dir)[0][0]
    assert "+windowrule = float on" in change.diff()
