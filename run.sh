#!/bin/bash
# Sets up a virtual environment in .venv and runs League Director from source.
# Use ./run.sh --setup to only create the environment.
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
    for name in python3.12 python3.13 python3.11 python3.10 python3; do
        if "$name" -c 'import sys; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))' 2>/dev/null; then
            python="$name"
            break
        fi
    done
    if [ -z "$python" ]; then
        echo "Python 3.10 to 3.13 is required. Install it from https://www.python.org/downloads/ or run: brew install python@3.12" >&2
        exit 1
    fi
    "$python" -m venv .venv
fi

.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements-macos.txt
if [ "$1" != "--setup" ]; then
    exec .venv/bin/python -u -m leaguedirector.app
fi
