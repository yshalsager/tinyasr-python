"""Build and audit the Linux release wheel from the sdist, in a manylinux container."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE = 'quay.io/pypa/manylinux_2_28_x86_64@sha256:13fcfc34ebda190dc5781b8abef30bb4ebd41b947cc9e48af93a21ce73492fd4'
BUILD = r'''
export PATH="$CARGO_HOME/bin:/opt/python/cp312-cp312/bin:$PATH"
export RUSTFLAGS="--remap-path-prefix=/tmp/source=/build/source --remap-path-prefix=$CARGO_HOME=/build/cargo"
curl --proto "=https" --tlsv1.2 -fsS https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal --default-toolchain "$1"
mkdir /tmp/source
tar -xzf "$3" --strip-components=1 -C /tmp/source
cd /tmp/source
python scripts/fetch_upstream.py --verify
uvx --from "$2" maturin build --release --locked --compatibility manylinux_2_28 \
    --interpreter /opt/python/cp312-cp312/bin/python --out /dist
auditwheel show /dist/*manylinux_2_28_x86_64.whl
'''

sdists = list((ROOT / 'dist').glob('*.tar.gz'))
if len(sdists) != 1:
    sys.exit('Build exactly one sdist in dist/ first: mise run sdist')
rust = tomllib.loads((ROOT / 'mise.toml').read_text())['tools']['rust']
maturin = tomllib.loads((ROOT / 'pyproject.toml').read_text())['build-system']['requires'][0]
subprocess.run([
    'docker', 'run', '--rm', '--platform', 'linux/amd64', '--user', f'{os.getuid()}:{os.getgid()}',
    '--mount', f'type=bind,src={ROOT / "dist"},dst=/dist',
    '-e', 'GIT_ALLOW_PROTOCOL=', '-e', 'UV_CACHE_DIR=/tmp/uv-cache', '-e', 'UV_TOOL_DIR=/tmp/uv-tools',
    '-e', 'RUSTUP_HOME=/tmp/rustup', '-e', 'CARGO_HOME=/tmp/cargo',
    IMAGE, 'bash', '-euo', 'pipefail', '-c', BUILD, 'bash', rust, maturin, f'/dist/{sdists[0].name}',
], check=True)
