"""Fetch the pinned TinyASR source into vendor/tinyasr. With --verify, also check its contents."""

import hashlib
import io
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

REV = 'c2e03f26442ab2e4b9e14c3919a85eede2f86d84'
SHA256 = '564f87a40e841c308b36db84156cf27c5939f825eabe597e7ac387df6a700f44'
DEST = Path(__file__).resolve().parent.parent / 'vendor' / 'tinyasr'


def fetch() -> None:
    DEST.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='.tinyasr.', dir=DEST.parent) as work:
        upstream, source = Path(work, 'upstream'), Path(work, 'source')

        def git(*args: str) -> bytes:
            return subprocess.run(['git', '-C', upstream, *args], check=True, stdout=subprocess.PIPE).stdout

        upstream.mkdir()
        git('init', '--quiet')
        git('remote', 'add', 'origin', 'https://github.com/dkaraush/tinyasr.git')
        git('fetch', '--depth=1', '--filter=blob:none', 'origin', REV)
        # Fetch only the source and notice blobs; upstream also tracks hundreds of MiB of models.
        git('sparse-checkout', 'set', '--no-cone', '/Cargo.toml', '/LICENSE', '/README.md', '/include/', '/src/')
        git('checkout', '--quiet', '--detach', REV)
        # Git for Windows would convert line endings.
        archive = git('-c', 'core.autocrlf=false', 'archive', REV, 'Cargo.toml', 'LICENSE', 'README.md', 'include', 'src')

        def current_time(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
            # Cargo would take the commit date for older than an existing build.
            member = tarfile.data_filter(member, path)
            return member and member.replace(mtime=None, deep=False)

        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(source, filter=current_time)
        (source / '.upstream-revision').write_bytes(f'{REV}\n'.encode())
        source.rename(DEST)


def verify() -> None:
    digest = hashlib.sha256()
    # Compare the parts: Windows paths sort without regard to case.
    for path in sorted(DEST.rglob('*'), key=lambda path: path.parts):
        if not path.is_file() or path == DEST / '.upstream-revision':
            continue
        name = path.relative_to(DEST).as_posix()
        data = path.read_bytes()
        if name == 'Cargo.toml':
            # Maturin adds this field when packaging the upstream crate in the sdist.
            data = data.replace(b'\nreadme = "README.md"\n', b'\n', 1)
        digest.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
    if digest.hexdigest() != SHA256:
        sys.exit(f'{DEST} does not match the pinned TinyASR source. Move it out of the way and retry.')


revision = DEST / '.upstream-revision'
if not DEST.exists():
    fetch()
elif not (DEST / 'Cargo.toml').is_file() or not revision.is_file() or revision.read_text().strip() != REV:
    sys.exit(f'Move {DEST} out of the way before fetching TinyASR {REV}.')
if '--verify' in sys.argv[1:]:
    verify()
