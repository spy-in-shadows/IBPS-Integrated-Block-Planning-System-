#!/usr/bin/env bash
# One command for the whole pipeline. Finds a Python 3.11+, keeps a Mac awake
# while it runs, and passes any options through to pipeline.py, for example:
#   tools/pipeline/run.sh                # all remaining prompts
#   tools/pipeline/run.sh --only P01     # just one
#   tools/pipeline/run.sh --dry-run
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

PY=""
for c in python3.13 python3.12 python3.11 python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 &&
     "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Need Python 3.11 or newer. On a Mac: brew install python@3.12" >&2
  exit 1
fi

if command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i "$PY" tools/pipeline/pipeline.py "$@"
fi
exec "$PY" tools/pipeline/pipeline.py "$@"
