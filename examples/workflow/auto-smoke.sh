#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  printf 'Usage: bash examples/workflow/auto-smoke.sh RUN [single|comparison]\n' >&2
  exit 2
fi

run="$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$1")"
checkout="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$checkout"
case "${2:-comparison}" in
  single) project=project.json ;;
  comparison) project=comparison.json ;;
  *) printf 'Mode must be single or comparison.\n' >&2; exit 2 ;;
esac
# The adaptive fixture delegates neutral direct requests to fake_provider.py.
ISPOPT_PROVIDER_COMMAND="$(python3 -c 'import json, sys; print(json.dumps([sys.executable, sys.argv[1]]))' "$checkout/examples/workflow/adaptive_provider.py")"
export ISPOPT_PROVIDER_COMMAND
python3 -m ispopt.workflow auto "$run" "examples/workflow/$project" --provider local --trust-local-adapter
