# TinyASR for Python

Local-file speech recognition with the TinyASR Rust engine. Audio and transcripts stay on your machine. On first use, a model ID downloads the selected recognizer and shared Silero VAD (Arabic is about 30 MiB plus 2 MiB); later runs use the SHA-256-verified per-user cache. Installation and import do not download models.

## Install and transcribe

Once release wheels are available, use standard CPython 3.12+ on Linux x86-64 (glibc 2.28+) or macOS arm64 (14+; planned). Wheel-only installs never try to compile. PyAV wheels provide the needed libraries; no FFmpeg executable or Rust toolchain is required.

```sh
uv tool install --python 3.12 --no-build tinyasr
# Or, in an existing virtual environment: uv pip install --only-binary=:all: tinyasr
tinyasr transcribe lecture.mp3 --model ar --json
tinyasr transcribe lecture.m4a --model ar --offline
```

Run `tinyasr models` to list the pinned recognizers and shared Silero VAD without downloading anything. `TZF7` and similar labels are file formats, not versions of the trained weights. The SHA-256 identifies the exact compressed file; the version column shows an upstream version when known.

Without `--json`, the CLI writes plain text. JSON is one document with `text` and `pieces`; each piece has a language and timed `words` (`text`, `start`, `end`, `join`). Times are seconds relative to the first audio sample. Files with detected corruption or discontinuous audio timestamps are rejected rather than returning partial text or misleading times. Silent recordings succeed with empty text and pieces. See `tinyasr transcribe --help` for IDs and options.

```python
from tinyasr import Model

model = Model('ar', threads=2)
result = model.transcribe('lecture.mp3', language='ar')
print(result.text)
for word in result.words:
    print(word.start, word.end, word.text)
# The same model can transcribe more files without reloading.
```

To bypass downloads entirely, supply both files (gzip or raw): `Model('./model.tzf.gz', vad='./silero_vad.onnx', offline=True)` or pass `--model ./model.tzf.gz --vad ./silero_vad.onnx --offline`. With a model ID and `--offline`, missing or corrupt cached data is an error; omit `--offline` to download or restore it. Only use trusted local model files: user-supplied paths bypass the manifest checks. `language` can be a single code or a list of allowed codes; by default the recognizer can use any of `model.languages`.

The API accepts 1–64 recognition threads, decodes the first audio stream, and buffers the entire recording in memory; a one-hour mono 16 kHz float buffer alone is ~220 MiB, before copies and model state. There is no streaming, microphone input, URL input, or Tafrigh integration. No initial wheel support for musl/Alpine, PyPy, or free-threaded CPython.

## Develop and build

```sh
mise install
mise run dev
mise run test
mise run sdist
mise run linux-wheel  # requires Docker; builds from dist/*.tar.gz with audit enabled
```

On the first development or packaging run, mise fetches the pinned TinyASR commit over HTTPS and extracts the Rust source into the ignored `vendor/tinyasr/` directory. Run `mise run fetch-upstream` first if invoking Cargo or uv directly from a fresh checkout. The release sdist contains that source and its [notices](NOTICE.md), but not the model files or web app. Building from the sdist needs the ordinary build dependencies, not an upstream clone.

`mise run build` uses uv for a source distribution and a local wheel rebuilt from it. The Linux release wheel instead uses the pinned manylinux container. The lockfiles pin Rust and Python dependencies.

CI follows Boko's artifact-first approach: check tag versions, build from the sdist, then test the exact wheels in fresh uv environments on two CPython versions. See [release steps](docs/release.md) for the manual release gate; no publishing workflow is enabled.
