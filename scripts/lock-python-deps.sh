#!/usr/bin/env bash
# Regenerates the pinned, hashed Python lock files from the requirements.in
# files. Edit a requirements.in (the direct dependencies, with loose ranges),
# then run this and commit both files.
#
#   pip install uv   # once
#   scripts/lock-python-deps.sh            # keep current versions where possible
#   scripts/lock-python-deps.sh --upgrade  # move everything to the newest allowed
#
# Images run Python 3.11 (the Dockerfiles), so the locks are resolved for 3.11
# whatever Python runs this script.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=3.11.9
COMMON=(--python-version "$PY" --generate-hashes --quiet "$@")

# 1. Everything together: what the test suite installs.
uv pip compile tests/requirements.in -o tests/requirements.txt "${COMMON[@]}" \
  --custom-compile-command "scripts/lock-python-deps.sh"

# 2. Each service on its own, held to the same versions as step 1.
for svc in api worker controller; do
  uv pip compile "$svc/requirements.in" -o "$svc/requirements.txt" -c tests/requirements.txt \
    "${COMMON[@]}" --custom-compile-command "scripts/lock-python-deps.sh"
done
