import gzip
import hashlib
import json
from importlib.resources import files
from os import fstat
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from urllib.request import HTTPRedirectHandler, build_opener

from platformdirs import user_cache_path

ASSETS = json.loads(files(__package__).joinpath('models.json').read_text(encoding='utf-8'))
VAD = 'silero_vad'
LID = 'tinylid'
MODEL_IDS = tuple(name for name in ASSETS if name not in (VAD, LID))


class _HTTPSRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith('https://'):
            raise OSError('refusing a non-HTTPS model redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _cached(name: str, offline: bool) -> Path:
    asset = ASSETS[name]
    url, size, digest = asset['url'], asset['size'], asset['sha256']
    cache = user_cache_path('tinyasr')
    path = cache / f'{digest}.gz'
    try:
        if path.is_file():
            with path.open('rb') as f:
                if fstat(f.fileno()).st_size == size and hashlib.file_digest(f, 'sha256').hexdigest() == digest:
                    return path
    except FileNotFoundError:
        pass
    if offline:
        raise FileNotFoundError(f'{name}: missing or corrupt cached model in offline mode ({path})')

    if not url.startswith('https://'):
        raise ValueError(f'{name}: model URL must use HTTPS')
    cache.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=cache, delete=False) as f:
            temp = Path(f.name)
            sha = hashlib.sha256()
            total = 0
            with build_opener(_HTTPSRedirects()).open(url, timeout=30) as response:
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > size:
                        break
                    sha.update(chunk)
                    f.write(chunk)
        if total != size or sha.hexdigest() != digest:
            raise OSError('size or SHA-256 mismatch')
        temp.replace(path)
    except OSError as exc:
        raise OSError(f'{name}: could not download verified model: {exc}') from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return path


def _read(path: Path) -> bytes:
    if not S_ISREG(path.stat().st_mode):
        raise ValueError(f'not a regular model file: {path}')
    with path.open('rb') as f:
        magic = f.read(2)
        f.seek(0)
        if magic == b'\x1f\x8b':
            with gzip.GzipFile(fileobj=f) as uncompressed:
                return uncompressed.read()
        return f.read()


def load(model: str | Path, vad: str | Path | None, offline: bool) -> tuple[bytes, bytes]:
    if isinstance(model, str) and model in MODEL_IDS:
        recognizer = _cached(model, offline)
    else:
        recognizer = Path(model)
        if isinstance(model, str) and recognizer.name == model and not recognizer.is_file():
            raise ValueError(f'unknown model {model!r} or missing file; model IDs: {", ".join(MODEL_IDS)}')
    asr = _read(recognizer)
    return asr, _read(Path(vad) if vad is not None else _cached(VAD, offline))


def load_detector(offline: bool) -> bytes:
    try:
        return _read(_cached(LID, offline))
    except OSError as exc:
        raise type(exc)(f'{exc}; pass a single language to do without language detection') from exc
