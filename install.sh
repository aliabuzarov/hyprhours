#!/usr/bin/env bash
# hyprhours installer: installs the `hyprhours` (+ `hrs`) command with uv, then adds it to
# your Hyprland and Waybar configs via `hyprhours setup` (which backs up each folder first).
#
#   ./install.sh             install + setup
#   ./install.sh --dry-run   show what setup would change; installs nothing, changes nothing
#   ./install.sh --no-setup  only install the command (run `hyprhours setup ...` later)
#   ./install.sh --dev       editable install (for working on hyprhours itself)
set -euo pipefail
cd "$(dirname "$0")"

dry_run=0 setup=1 editable=()
for arg in "$@"; do
  case $arg in
    --dry-run) dry_run=1 ;;
    --no-setup) setup=0 ;;
    --dev) editable=(--editable) ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (see --help)" >&2; exit 2 ;;
  esac
done

if [[ -z ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; then
  echo "hyprhours needs a running Hyprland session (HYPRLAND_INSTANCE_SIGNATURE is not set)." >&2
  exit 1
fi
if ! command -v uv >/dev/null; then
  echo "hyprhours is installed with uv: https://docs.astral.sh/uv/getting-started/installation/" >&2
  echo "  e.g. 'sudo pacman -S uv' on Arch, then run ./install.sh again." >&2
  exit 1
fi

if (( dry_run )); then
  echo "== hyprhours setup hypr --dry-run"
  uv run --quiet hyprhours setup hypr --dry-run
  echo "== hyprhours setup waybar --dry-run"
  uv run --quiet hyprhours setup waybar --dry-run
  exit 0
fi

uv tool install --force --python '>=3.13' "${editable[@]}" .
bin="$(uv tool dir --bin)/hyprhours"
case ":$PATH:" in
  *":$(uv tool dir --bin):"*) ;;
  *) echo "Note: $(uv tool dir --bin) is not on your PATH; run 'uv tool update-shell' to add it." ;;
esac

if (( setup )); then
  "$bin" setup hypr
  if command -v waybar >/dev/null; then "$bin" setup waybar; fi
fi
echo
echo "hyprhours is installed. Try:  hrs today   ·   hrs dash   ·   hrs web"
echo "Uninstall:  hyprhours uninstall [--purge]  &&  uv tool uninstall hyprhours"
