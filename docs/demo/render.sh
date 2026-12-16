#!/usr/bin/env bash
# Renders demo.html to ../demo.gif.
# Needs Chromium (set CHROME for another binary), Node 22 or newer, ffmpeg, and
# a connection for the fonts.
set -eu
cd "$(dirname "${BASH_SOURCE[0]}")"
FPS=20
FRAMES="$(mktemp -d)"
trap 'rm -rf "$FRAMES"' EXIT
node render.mjs "$FRAMES" "$FPS"
# No dithering: the page is flat color, and dither noise makes the file bigger.
ffmpeg -v error -y -framerate "$FPS" -i "$FRAMES/%04d.png" \
  -vf "split[a][b];[a]palettegen=max_colors=64:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" \
  -loop 0 ../demo.gif
