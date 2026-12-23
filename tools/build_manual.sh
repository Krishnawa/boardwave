#!/bin/sh
# Rebuilds docs/BoardWave-manual.pdf from docs/manual.md. Needs pandoc and weasyprint.
set -e
cd "$(dirname "$0")/../docs"
sed 1d manual.md | pandoc -f gfm+implicit_figures -t html5 -s --toc --toc-depth=2 --css manual.css \
  --metadata title="BoardWave user manual" -o manual.html
"${PYTHON:-python3}" -m weasyprint manual.html BoardWave-manual.pdf
rm manual.html
