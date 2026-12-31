"""Test a wheel outside the checkout: python scripts/test_wheel.py <python-or-its-directory> <wheel>"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

TEST = '''
import shutil, sys, unittest
from pathlib import Path
import tinyasr
assert Path(tinyasr.__file__).is_relative_to(Path(sys.prefix)), tinyasr.__file__
assert not any(shutil.which(x) for x in ("cargo", "rustc", "gcc", "cc", "clang", "ffmpeg"))
print(sys.version, tinyasr.__file__, flush=True)
suite = unittest.defaultTestLoader.discover("tests")
raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
'''

if len(sys.argv) != 3:
    sys.exit(__doc__)
python, wheel = sys.argv[1], Path(sys.argv[2]).resolve()
with TemporaryDirectory() as work:
    shutil.copytree(Path(__file__).resolve().parent.parent / 'tests', Path(work, 'tests'))
    subprocess.run(['uv', 'venv', '--python', python, 'env'], cwd=work, check=True)
    subprocess.run(['uv', 'pip', 'install', '--python', 'env', '--only-binary=:all:', wheel], cwd=work, check=True)
    bin = Path(work, 'env', 'Scripts' if os.name == 'nt' else 'bin')
    env = os.environ | {'PATH': str(bin), 'TINYASR_TEST_LIVE': '1'}
    env.pop('PYTHONPATH', None)
    subprocess.run([bin / 'python', '-c', TEST], cwd=work, env=env, check=True)
