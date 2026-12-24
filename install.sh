#!/usr/bin/env bash
# Installs BoardWave for the current user on Ubuntu 24.04 / Debian 13 or newer.
# openEMS is built from source at a fixed version. Nothing outside the home folder changes, except packages from apt.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${BOARDWAVE_HOME:-$HOME/.local/share/boardwave}"
bin="$HOME/.local/bin"
project_commit=71dec6f66771743e1a4a432a59838ad2784ba504
kisi_version=0.3.4
kisi_sha=b558079a154b71a9260d3389b70f258b2028ae8edcdee56e7d8a60f373b2d732
node_version=22.24.0
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

if [ -x "$dest/openEMS/bin/openEMS" ] && [ -x "$dest/venv/bin/python" ] && "$dest/venv/bin/python" -c "import openEMS, CSXCAD" 2>/dev/null; then
  say "1/6  System packages are already there (updating)"
elif command -v apt-get >/dev/null; then
  say "1/6  System packages (asks for your password)"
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
  say "2/6  Building openEMS (about 5 to 15 minutes)"
  src="$dest/src"
  [ -d "$src/.git" ] || git clone -q https://github.com/thliebig/openEMS-Project.git "$src"
  git -C "$src" checkout -q "$project_commit"
  git -C "$src" submodule update -q --init fparser CSXCAD openEMS
  mkdir -p "$src/build"
  (cd "$src/build" && cmake -DBUILD_APPCSXCAD=NO -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest/openEMS" .. \
    && make -j"$(nproc)") > "$dest/build.log" 2>&1 || { tail -30 "$dest/build.log"; echo "openEMS did not build. Full log: $dest/build.log"; exit 1; }
else
  say "2/6  openEMS is already built"
fi

say "3/6  Python packages"
[ -x "$dest/venv/bin/python" ] || python3 -m venv "$dest/venv"
pip="$dest/venv/bin/pip"
"$pip" install -q --upgrade pip setuptools cython
"$pip" install -q "$here"
if ! "$dest/venv/bin/python" -c "import openEMS" 2>/dev/null; then
  export CSXCAD_INSTALL_PATH="$dest/openEMS" OPENEMS_INSTALL_PATH="$dest/openEMS" CSXCAD_NOSCM=1 OPENEMS_NOSCM=1
  "$pip" install -q "$dest/src/CSXCAD/python"
  "$pip" install -q --no-build-isolation "$dest/src/openEMS/python"
fi

say "4/6  KiSI, the checker behind the whole-board tools"
# A separate program (GPL-3.0-only) at a fixed version. BoardWave starts it and reads its answers. Without it, the other tools still work.
fetch() {  # fetch URL SHA256 FILE
  curl -fsSL --retry 3 "$1" -o "$3.part" 2>/dev/null || wget -q "$1" -O "$3.part" || { rm -f "$3.part"; return 1; }
  if [ "$(sha256sum < "$3.part" | cut -d' ' -f1)" = "$2" ]; then mv "$3.part" "$3"; else rm -f "$3.part"; echo "$1 is not the file that was expected"; return 1; fi
}
add_kisi() {
  mkdir -p "$dest/kisi"
  if [ ! -f "$dest/kisi/kisi.mjs" ] || [ "$(sha256sum < "$dest/kisi/kisi.mjs" | cut -d' ' -f1)" != "$kisi_sha" ]; then
    fetch "https://github.com/riehlies/kisi/releases/download/v$kisi_version/kisi.mjs" "$kisi_sha" "$dest/kisi/kisi.mjs" || return 1
  fi
  cp "$here/LICENSE" "$dest/kisi/LICENSE"
  echo "KiSI $kisi_version, GPL-3.0-only, source: https://github.com/riehlies/kisi/tree/v$kisi_version" > "$dest/kisi/SOURCE"
  # KiSI needs Node.js 18 or newer. A copy only for BoardWave is added when the system has none.
  if [ ! -x "$dest/node/bin/node" ] && ! node -e 'process.exit(parseInt(process.versions.node) >= 18 ? 0 : 1)' 2>/dev/null; then
    case "$(uname -m)" in
      x86_64) arch=x64; sum=d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2 ;;
      aarch64) arch=arm64; sum=2c80687029b236cb3db838be270e061391b6cee0bf32ac9aa303a3f15c405152 ;;
      *) echo "Install Node.js 18 or newer yourself: there is no ready copy for $(uname -m)"; return 1 ;;
    esac
    fetch "https://nodejs.org/dist/v$node_version/node-v$node_version-linux-$arch.tar.xz" "$sum" "$dest/node.tar.xz" || return 1
    mkdir -p "$dest/node/bin"
    tar -xJf "$dest/node.tar.xz" -C "$dest/node" --strip-components=1 "node-v$node_version-linux-$arch/bin/node" "node-v$node_version-linux-$arch/LICENSE" || return 1
    rm -f "$dest/node.tar.xz"
  fi
}
if add_kisi; then echo "KiSI $kisi_version is ready"; else echo "KiSI could not be added, so the Whole board tools won't run. Everything else works. Run install.sh again to retry."; fi

say "5/6  Program and menu entry"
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

say "6/6  KiCad button"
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
