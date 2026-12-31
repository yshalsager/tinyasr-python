"""Build the sdist and a wheel from it, without local build paths in the wheel."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent

# Rust panic locations survive stripping, so remap build paths as well.
remap = {Path.home(): '/build/home', ROOT: '/build/source', gettempdir(): '/build/tmp'}
flags = '\x1f'.join(f'--remap-path-prefix={path}={name}' for path, name in remap.items())
subprocess.run(['uv', 'build', '--no-sources'], cwd=ROOT, env=os.environ | {'CARGO_ENCODED_RUSTFLAGS': flags}, check=True)

wheel = max((ROOT / 'dist').glob('*.whl'), key=lambda path: path.stat().st_mtime)
with ZipFile(wheel) as archive:
    for name in archive.namelist():
        data = archive.read(name).lower()
        for path in (Path.home(), ROOT):
            if any(form.lower().encode() in data for form in (str(path), path.as_posix())):
                sys.exit(f'{wheel}: {name} contains the build path {path}')
