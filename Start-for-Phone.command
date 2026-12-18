#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec bash ./Paleisti.command --bind 0.0.0.0 --observe-flx6 "$@"
