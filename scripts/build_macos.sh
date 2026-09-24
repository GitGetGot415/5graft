#!/bin/sh
set -eu
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_root"
if [ ! -x .venv/bin/python ]; then
  echo 'Create .venv and install the dev dependencies first (see README.md).' >&2
  exit 1
fi
.venv/bin/python -m PyInstaller --noconfirm --clean scripts/5graft.spec
