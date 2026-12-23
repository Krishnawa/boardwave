#!/usr/bin/env bash
# Installs BoardWave for the current user on Ubuntu 24.04 / Debian 13 or newer.
# openEMS is built from source at a fixed version. Nothing outside the home folder changes, except packages from apt.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${BOARDWAVE_HOME:-$HOME/.local/share/boardwave}"
bin="$HOME/.local/bin"
project_commit=71dec6f66771743e1a4a432a59838ad2784ba504
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

if [ -x "$dest/openEMS/bin/openEMS" ] && [ -x "$dest/venv/bin/python" ] && "$dest/venv/bin/python" -c "import openEMS, CSXCAD" 2>/dev/null; then
  say "1/5  System packages are already there (updating)"
elif command -v apt-get >/dev/null; then
  say "1/5  System packages (asks for your password)"
  sudo=""; [ "$(id -u)" = 0 ] || sudo="sudo"
  $sudo apt-get update -qq
  $sudo apt-get install -y -qq --no-install-recommends git cmake g++ python3-venv python3-dev libhdf5-dev \
    libboost-all-dev libcgal-dev libtinyxml-dev libvtk9-dev libxcb-cursor0 libxkbcommon-x11-0 libegl1 libgl1
else
  echo "This is not a Debian or Ubuntu system. Install these yourself, then run again if a step fails:"
  echo "git cmake g++ python venv + headers, HDF5, Boost, CGAL, TinyXML, VTK 9, xcb-cursor"
fi

mkdir -p "$dest" "$bin"
if [ ! -x "$dest/openEMS/bin/openEMS" ]; then
  say "2/5  Building openEMS (about 5 to 15 minutes)"
  src="$dest/src"
  [ -d "$src/.git" ] || git clone -q https://github.com/thliebig/openEMS-Project.git "$src"
  git -C "$src" checkout -q "$project_commit"
  git -C "$src" submodule update -q --init fparser CSXCAD openEMS
  mkdir -p "$src/build"
  (cd "$src/build" && cmake -DBUILD_APPCSXCAD=NO -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest/openEMS" .. \
    && make -j"$(nproc)") > "$dest/build.log" 2>&1 || { tail -30 "$dest/build.log"; echo "openEMS did not build. Full log: $dest/build.log"; exit 1; }
else
  say "2/5  openEMS is already built"
fi

say "3/5  Python packages"
[ -x "$dest/venv/bin/python" ] || python3 -m venv "$dest/venv"
pip="$dest/venv/bin/pip"
"$pip" install -q --upgrade pip setuptools cython
"$pip" install -q "$here"
if ! "$dest/venv/bin/python" -c "import openEMS" 2>/dev/null; then
  export CSXCAD_INSTALL_PATH="$dest/openEMS" OPENEMS_INSTALL_PATH="$dest/openEMS" CSXCAD_NOSCM=1 OPENEMS_NOSCM=1
  "$pip" install -q "$dest/src/CSXCAD/python"
  "$pip" install -q --no-build-isolation "$dest/src/openEMS/python"
fi

say "4/5  Program and menu entry"
printf '#!/bin/sh\nexec "%s/venv/bin/python" -m boardwave "$@"\n' "$dest" > "$bin/boardwave"
chmod +x "$bin/boardwave"
apps="$HOME/.local/share/applications"; mkdir -p "$apps"
cp "$here/boardwave/icon.svg" "$dest/icon.svg"
cat > "$apps/boardwave.desktop" <<D
[Desktop Entry]
Type=Application
Name=BoardWave
Comment=Signal, power and field simulation for KiCad boards
Exec=$bin/boardwave %f
Icon=$dest/icon.svg
Categories=Science;Electronics;Engineering;
Terminal=false
D

say "5/5  KiCad button"
found=0
flatpak_kicad="$HOME/.var/app/org.kicad.KiCad/data/kicad"
for v in "$HOME/.local/share/kicad"/*/ "$flatpak_kicad"/*/; do
  [[ "$(basename "$v")" =~ ^[0-9]+\.[0-9]+$ ]] && [ -d "$v" ] || continue
  mkdir -p "${v}scripting/plugins"
  rm -rf "${v}scripting/plugins/boardwave"
  cp -r "$here/kicad_plugin" "${v}scripting/plugins/boardwave"
  case "$v" in "$flatpak_kicad"*) kind=" (Flatpak)";; *) kind="";; esac
  echo "Added to KiCad $(basename "$v")$kind"; found=1
done
[ $found = 1 ] || echo "KiCad has not been started by this user yet. Start it once, then run install.sh again to add the button."
if [ -d "$flatpak_kicad" ]; then
  # Flatpak KiCad can't start programs outside its sandbox. Its button writes a small file, and this unit opens BoardWave for it.
  units="$HOME/.config/systemd/user"; mkdir -p "$units" "$HOME/.cache/boardwave/requests" "$HOME/.cache/boardwave/kicad"
  cat > "$units/boardwave-kicad.service" <<D
[Unit]
Description=Open the board KiCad asked for in BoardWave

[Service]
Type=oneshot
ExecStart=$bin/boardwave --from-kicad
KillMode=process
D
  cat > "$units/boardwave-kicad.path" <<D
[Unit]
Description=Watch for the BoardWave button in Flatpak KiCad

[Path]
DirectoryNotEmpty=%h/.cache/boardwave/requests

[Install]
WantedBy=default.target
D
  if systemctl --user daemon-reload && systemctl --user enable --now -q boardwave-kicad.path; then
    echo "The button in Flatpak KiCad is ready"
  else
    echo "Could not start the helper for Flatpak KiCad. Open boards from inside BoardWave instead."
  fi
fi

"$dest/venv/bin/python" -c "import boardwave, openEMS, CSXCAD; print('BoardWave', boardwave.__version__, 'with openEMS', openEMS.__version__)"
echo "Start it with:  boardwave   (or: $bin/boardwave)"
case ":$PATH:" in *":$bin:"*) ;; *) echo "Note: $bin is not on your PATH yet. Log out and in again, or use the full path.";; esac
