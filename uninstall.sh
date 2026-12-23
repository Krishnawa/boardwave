#!/usr/bin/env bash
# Removes what install.sh added. Packages installed by apt stay.
set -eu
rm -rf "${BOARDWAVE_HOME:-$HOME/.local/share/boardwave}"
rm -f "$HOME/.local/bin/boardwave" "$HOME/.local/share/applications/boardwave.desktop"
rm -rf "$HOME/.local/share/kicad"/*/scripting/plugins/boardwave
echo "BoardWave removed."
