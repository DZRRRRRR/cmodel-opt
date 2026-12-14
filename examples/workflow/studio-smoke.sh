#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf 'Usage: bash examples/workflow/studio-smoke.sh NEW_RUN\n' >&2
  exit 2
fi

run="$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$1")"
checkout="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$checkout"

bash examples/workflow/smoke.sh "$run" comparison
python3 -m ispopt.studio --run "$run" --html "$run-studio.html" --json "$run-studio.json"
printf 'Open %s or import %s in the studio.\n' "$run-studio.html" "$run-studio.json"
