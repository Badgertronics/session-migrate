#!/bin/sh
# Launch the Session Migrate Console (graphical dashboard) on Linux/macOS.
# Requires Python 3.11+. Works both after `pip install .` and directly
# from a source clone: the clone layout keeps the package under src/, so
# src/ is prepended to PYTHONPATH when present (without this, plain
# `python3 -m session_migrate.gui` fails with ModuleNotFoundError).
set -eu
cd "$(dirname "$0")"
if [ -d src/session_migrate ]; then
  PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
  export PYTHONPATH
fi
exec python3 -m session_migrate.gui "$@"
