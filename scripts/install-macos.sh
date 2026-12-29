#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -d "/Applications/Google Chrome.app" ] && [ ! -d "$HOME/Applications/Google Chrome.app" ]; then
    printf '%s\n' "Install Google Chrome before continuing." >&2
    exit 1
fi
if command -v python3.12 >/dev/null 2>&1; then
    PYTHON=python3.12
else
    PYTHON=python3
fi
"$PYTHON" -c 'import sys; sys.exit("Python 3.12 or newer is required" if sys.version_info < (3, 12) else 0)'
"$PYTHON" -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
printf '%s\n' 'Start AUTopilot with .venv/bin/python -m autopilot'
