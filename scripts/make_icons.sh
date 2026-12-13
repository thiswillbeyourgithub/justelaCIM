#!/usr/bin/env zsh
# Render every PNG icon from the single source web/icons/icon.svg, and the
# 1200x630 social card web/og.png from web/og.svg. Run it after editing either
# SVG and commit the PNGs (the build only copies them, so it needs no rsvg).
# Needs rsvg-convert (Debian/Ubuntu package librsvg2-bin).
set -euo pipefail
cd "${0:A:h}/../web"
for size in 192 512; do
    rsvg-convert -w $size -h $size icons/icon.svg -o icons/icon-$size.png
done
# iOS ignores the manifest and wants a 180x180 square without transparency.
rsvg-convert -w 180 -h 180 icons/icon.svg -o icons/apple-touch-icon.png
rsvg-convert -w 1200 -h 630 og.svg -o og.png
