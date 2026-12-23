#!/usr/bin/env bash
# Removes what install.sh added. Packages installed by apt stay.
set -eu
rm -rf "${BOARDWAVE_HOME:-$HOME/.local/share/boardwave}"
rm -f "$HOME/.local/bin/boardwave" "$HOME/.local/share/applications/boardwave.desktop"
rm -rf "$HOME/.local/share/kicad"/*/scripting/plugins/boardwave "$HOME/.var/app/org.kicad.KiCad/data/kicad"/*/scripting/plugins/boardwave
if [ -f "$HOME/.config/systemd/user/boardwave-kicad.path" ]; then
  systemctl --user disable --now -q boardwave-kicad.path || true
  rm -f "$HOME/.config/systemd/user"/boardwave-kicad.{path,service}
  systemctl --user daemon-reload || true
fi
rm -rf "$HOME/.cache/boardwave"
echo "BoardWave removed."
