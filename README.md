# tinyasr-python

Independent Python bindings and a command-line tool for [TinyASR](https://github.com/dkaraush/tinyasr), a Rust speech recognition engine. Transcribe local audio with word timestamps. Audio and transcripts stay on your machine.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)](LICENSE)
[![GitHub Sponsors](https://img.shields.io/badge/GitHub-Sponsor-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/yshalsager)

## Installation

Not yet published to PyPI. Use the [development setup](#development) to try it from this checkout.

Once release wheels are available, install the CLI with `uv tool install --python 3.12 --no-build tinyasr` or the library with `pip install --only-binary=:all: tinyasr`. The wheel targets are standard CPython 3.12+ on Linux x86-64 (glibc 2.28+) and macOS arm64 (14+, not yet verified). Wheel installs need neither Rust nor an FFmpeg executable.

## Usage

### Command line

```sh
tinyasr transcribe lecture.mp3 --model ar
tinyasr transcribe lecture.m4a --model ar --json
tinyasr models
```

The CLI prints plain text by default. JSON includes the transcript and its pieces, with the language and word timestamps for each piece. Times are in seconds from the first audio sample. Silent files return an empty transcript. Files with detected corruption or discontinuous timestamps are rejected.

### Python

```python
from tinyasr import Model

model = Model('ar', threads=2)
result = model.transcribe('lecture.mp3', language='ar')
print(result.text)
for word in result.words:
    print(word.start, word.end, word.text)
```

Reuse a `Model` to transcribe more files without reloading it. Set `language` to a code or a list of codes to restrict recognition. TinyASR reads the first audio stream and buffers the whole recording in memory; it does not support streaming or remote URLs.

### Models and offline use

The first time you load a model by ID, TinyASR downloads the selected recognizer and shared Silero voice activity model. Later runs reuse the checksum-verified cache. `tinyasr models` lists the pinned files without downloading them. Labels such as `TZF7` describe the file format, not the version of the trained weights. The SHA-256 identifies the exact compressed file.

Use `--offline` on the command line or `offline=True` in Python to prevent downloads. If you use a model ID, both files must already be in the verified cache. To skip the cache entirely, pass both local files, raw or gzip-compressed. Only use trusted local model files.

```sh
tinyasr transcribe lecture.wav --model ./ar.tzf.gz --vad ./silero_vad.onnx --offline
```

```python
from tinyasr import Model

# Use the cache. A missing or corrupt cached file raises FileNotFoundError.
model = Model('ar', offline=True)

# Or use local files, even if the cache is empty.
model = Model('./ar.tzf.gz', vad='./silero_vad.onnx', offline=True)
print(model.transcribe('lecture.wav').text)
```

## Development

With [mise](https://mise.jdx.dev/) installed:

```sh
mise install
mise run dev
mise run test
mise run build
```

mise pins Rust, Python, and uv. The first run fetches the pinned Rust source; uv builds the extension and manages `.venv`. Run `uv run --locked tinyasr --help` to try the CLI from the checkout. Build artifacts go to `dist/`. See the [release checklist](docs/release.md) for portable wheels.

## License

[GPL-3.0-or-later](LICENSE), matching the [upstream TinyASR engine](https://github.com/dkaraush/tinyasr). See [NOTICE.md](NOTICE.md) for source and model attribution, including Silero VAD.
