#!/usr/bin/env bash
# Installs dn-yt-picker for the current user. Uses no sudo. Re-run to update the app files.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/Applications/dn-yt-picker}"
need=()
for c in python3 ffmpeg; do command -v "$c" >/dev/null || need+=("$c"); done
if [ ${#need[@]} -gt 0 ]; then
  echo "Missing: ${need[*]}"
  echo "Install them yourself, for example:  sudo dnf install ${need[*]}"
  exit 2
fi
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  mkdir -p "$DEST/app" "$DEST/bin"
  cp -r "$SRC/app/." "$DEST/app/"
  cp "$SRC/bin/dn-yt-picker" "$DEST/bin/"
  cp "$SRC/README.md" "$SRC/update-yt-dlp.sh" "$DEST/" 2>/dev/null || true
  cp -r "$SRC/tests" "$DEST/" 2>/dev/null || true
fi
chmod +x "$DEST/bin/dn-yt-picker" "$DEST/update-yt-dlp.sh" 2>/dev/null || true
[ -x "$DEST/venv/bin/python" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/python" -m pip install --quiet --upgrade pip
"$DEST/venv/bin/python" -m pip install --quiet --upgrade yt-dlp mutagen
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/dn-yt-picker.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DN YouTube Picker
Comment=Find and pick YouTube sources for songs DroppedNeedle could not get
Exec=$DEST/bin/dn-yt-picker
Icon=$DEST/app/static/icon.svg
Terminal=false
Categories=AudioVideo;Audio;
EOF
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
echo "Installed to $DEST"
echo "yt-dlp: $("$DEST/venv/bin/yt-dlp" --version)"
echo "Start it from the app menu (DN YouTube Picker) or run: $DEST/bin/dn-yt-picker"
