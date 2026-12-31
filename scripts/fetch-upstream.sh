#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

rev=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
dest=vendor/tinyasr
verify() {
    if [[ ${1:-} != --verify ]]; then return; fi
    python - "$dest" <<'PY'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(root.rglob('*')):
    if not path.is_file() or path == root / '.upstream-revision':
        continue
    name = path.relative_to(root).as_posix()
    data = path.read_bytes()
    if name == 'Cargo.toml':
        # Maturin adds this field when packaging the upstream crate in the sdist.
        data = data.replace(b'\nreadme = "README.md"\n', b'\n', 1)
    digest.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
if digest.hexdigest() != '564f87a40e841c308b36db84156cf27c5939f825eabe597e7ac387df6a700f44':
    sys.exit(f'{root} does not match the pinned TinyASR source. Move it out of the way and retry.')
PY
}

if [[ -f "$dest/Cargo.toml" && -f "$dest/.upstream-revision" && $(< "$dest/.upstream-revision") == "$rev" ]]; then
    verify "$@"
    exit 0
fi
if [[ -e "$dest" ]]; then
    echo "Move $dest out of the way before fetching TinyASR $rev." >&2
    exit 1
fi

mkdir -p vendor
work=$(mktemp -d vendor/.tinyasr.XXXXXX)
trap 'rm -r -- "$work"' EXIT
git init --quiet "$work/upstream"
git -C "$work/upstream" remote add origin https://github.com/dkaraush/tinyasr.git
git -C "$work/upstream" fetch --depth=1 --filter=blob:none origin "$rev"
# Fetch only the source and notice blobs; upstream also tracks hundreds of MiB of models.
git -C "$work/upstream" sparse-checkout set --no-cone /Cargo.toml /LICENSE /README.md /include/ /src/
git -C "$work/upstream" checkout --quiet --detach "$rev"

mkdir "$work/source"
# -m: archive files carry the commit date, which cargo would take for older than an existing build.
git -C "$work/upstream" archive "$rev" Cargo.toml LICENSE README.md include src | tar -xmf - -C "$work/source"
printf '%s\n' "$rev" > "$work/source/.upstream-revision"
mv "$work/source" "$dest"
verify "$@"
