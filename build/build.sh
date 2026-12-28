#!/bin/bash
# Builds build/out/dist/LeagueDirector.app
set -e
cd "$(dirname "$0")"
../run.sh --setup
../.venv/bin/python -m pip install --quiet --disable-pip-version-check pyinstaller==6.16.0
../.venv/bin/python -m PyInstaller build.spec --noconfirm --workpath=out/build --distpath=out/dist
echo "Built $PWD/out/dist/LeagueDirector.app"
