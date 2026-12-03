#!/usr/bin/env bash
set -euo pipefail

shopt -s nullglob
sdists=(dist/*.tar.gz)
if (( ${#sdists[@]} != 1 )); then
    echo 'Build exactly one sdist in dist/ first: mise run sdist' >&2
    exit 1
fi
read -r rust maturin < <(python -c 'import tomllib; load = lambda path: tomllib.load(open(path, "rb")); print(load("mise.toml")["tools"]["rust"], load("pyproject.toml")["build-system"]["requires"][0])')

docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$PWD/dist,dst=/dist" \
    -e GIT_ALLOW_PROTOCOL= -e UV_CACHE_DIR=/tmp/uv-cache -e UV_TOOL_DIR=/tmp/uv-tools \
    -e RUSTUP_HOME=/tmp/rustup -e CARGO_HOME=/tmp/cargo \
    quay.io/pypa/manylinux_2_28_x86_64@sha256:13fcfc34ebda190dc5781b8abef30bb4ebd41b947cc9e48af93a21ce73492fd4 \
    bash -euo pipefail -c '
        export PATH="$CARGO_HOME/bin:/opt/python/cp312-cp312/bin:$PATH"
        export RUSTFLAGS="--remap-path-prefix=/tmp/source=/build/source --remap-path-prefix=$CARGO_HOME=/build/cargo"
        curl --proto "=https" --tlsv1.2 -fsS https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal --default-toolchain "$1"
        mkdir /tmp/source
        tar -xzf "$3" --strip-components=1 -C /tmp/source
        cd /tmp/source
        bash scripts/fetch-upstream.sh --verify
        uvx --from "$2" maturin build --release --locked --compatibility manylinux_2_28 \
            --interpreter /opt/python/cp312-cp312/bin/python --out /dist
        auditwheel show /dist/*manylinux_2_28_x86_64.whl
    ' bash "$rust" "$maturin" "/${sdists[0]}"
