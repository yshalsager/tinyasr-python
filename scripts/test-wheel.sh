#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
    echo 'Usage: bash scripts/test-wheel.sh <python> <exact-wheel-path>' >&2
    exit 2
fi
python=$1
wheel="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
cp -R tests "$work/"
cd "$work"
uv venv --python "$python" env
uv pip install --python env/bin/python --only-binary=:all: "$wheel"
unset PYTHONPATH
PATH="$work/env/bin" TINYASR_TEST_LIVE=1 env/bin/python -c '
import shutil, sys, unittest
from pathlib import Path
import tinyasr
assert Path(tinyasr.__file__).is_relative_to(Path(sys.prefix)), tinyasr.__file__
assert not any(shutil.which(x) for x in ("cargo", "rustc", "gcc", "cc", "clang", "ffmpeg"))
print(sys.version, tinyasr.__file__, flush=True)
suite = unittest.defaultTestLoader.discover("tests")
raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
'
