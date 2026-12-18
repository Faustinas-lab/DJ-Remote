#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for arg in "$@"; do
  if [[ "$arg" == "--demo" ]]; then exec python3 server.py "$@"; fi
done
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Gyvas tiltas veikia macOS. Praktikai: bash Paleisti.command --demo" >&2; exit 2
fi
python312=/opt/homebrew/bin/python3.12
[[ -x "$python312" ]] || python312="$(command -v python3.12 || true)"
if [[ -z "$python312" ]]; then
  echo "Reikia Python 3.12. Jei turi Homebrew: brew install python@3.12" >&2; exit 2
fi
if [[ ! -x .venv312/bin/python ]]; then "$python312" -m venv .venv312; fi
if ! .venv312/bin/python -c 'import Quartz, rtmidi, qrcode' 2>/dev/null; then
  .venv312/bin/python -m pip install --only-binary=:all: -r requirements.txt
fi
for arg in "$@"; do
  if [[ "$arg" == "--deck-display" ]] && ! .venv312/bin/python -c 'import Vision' 2>/dev/null; then
    .venv312/bin/python -m pip install --only-binary=:all: pyobjc-framework-Vision==13.1
  fi
done
exec .venv312/bin/python server.py "$@"
