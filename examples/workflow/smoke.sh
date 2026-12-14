#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 3 ]]; then
  printf 'Usage: bash examples/workflow/smoke.sh NEW_RUN [single|comparison] [PROJECT_DIR]\n' >&2
  exit 2
fi

run="$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$1")"
checkout="$(cd "$(dirname "$0")/../.." && pwd)"
project_dir="$(cd "${3:-$checkout/examples/workflow}" && pwd)"
cd "$checkout"

case "${2:-single}" in
  single) project=project.json ;;
  comparison) project=comparison.json ;;
  *) printf 'Mode must be single or comparison.\n' >&2; exit 2 ;;
esac

ISPOPT_PROVIDER_COMMAND="$(python3 -c 'import json, sys; print(json.dumps([sys.executable, sys.argv[1]]))' "$project_dir/fake_provider.py")"
export ISPOPT_PROVIDER_COMMAND
python3 -m ispopt.workflow init "$run" "$project_dir/$project" --trust-local-adapter
if [[ "$project" == project.json ]]; then
  python3 -m ispopt.workflow run "$run" --provider local
else
  python3 -m ispopt.workflow run "$run" --provider local --group direct-01
  python3 -m ispopt.workflow run "$run" --provider local --group system-01
fi
python3 -m ispopt.workflow lock "$run"
python3 -m ispopt.workflow audit "$run"
python3 -m ispopt.workflow export "$run" "${run}-export"
