#!/bin/sh
# Launch the Session Migrate Console (graphical dashboard) on Linux/macOS.
# Requires Python 3.11+; run from a clone or after installing the package.
set -eu
cd "$(dirname "$0")"
exec python3 -m session_migrate.gui "$@"
