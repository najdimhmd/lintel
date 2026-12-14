#!/usr/bin/env bash
# Regenerate the checked-in macOS icons with the macOS icon tools.
set -euo pipefail
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
icons="$stage/Lintel.iconset"
mkdir "$icons"
for size in 16 32 128 256 512; do
  for scale in 1 2; do
    suffix=""
    if [[ $scale == 2 ]]; then suffix="@2x"; fi
    sips -s format png -z "$((size * scale))" "$((size * scale))" src/lintel_harness/watch/static/lintel.svg \
      --out "$icons/icon_${size}x${size}${suffix}.png"
  done
done
iconutil -c icns "$icons" -o apps/desktop/assets/Lintel.icns
cp "$icons/icon_256x256.png" apps/desktop/assets/Lintel.png
