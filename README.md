# tinyasr-python

Independent Python bindings and a command-line tool for [TinyASR](https://github.com/dkaraush/tinyasr), a Rust speech recognition engine. Transcribe local audio with word timestamps. Audio and transcripts stay on your machine.

[![PyPI version](https://img.shields.io/pypi/v/tinyasr.svg)](https://pypi.org/project/tinyasr/)
[![GitHub release](https://img.shields.io/github/release/yshalsager/tinyasr-python.svg)](https://github.com/yshalsager/tinyasr-python/releases/)
[![GitHub Downloads](https://img.shields.io/github/downloads/yshalsager/tinyasr-python/total.svg)](https://github.com/yshalsager/tinyasr-python/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/yshalsager/tinyasr-python/python.yml?branch=main)](https://github.com/yshalsager/tinyasr-python/actions/workflows/python.yml)

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)](LICENSE)
[![GitHub Sponsors](https://img.shields.io/badge/GitHub-Sponsor-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/yshalsager)

## Installation

Install the CLI:

```sh
uv tool install --python 3.12 --no-build tinyasr
```

Or install the library in a Python environment:

```sh
pip install --only-binary=:all: tinyasr
```

Wheels are also available from [GitHub Releases](https://github.com/yshalsager/tinyasr-python/releases/latest). Wheels support standard CPython 3.12+ on Linux x86-64 (glibc 2.28+), macOS arm64 (14+) and Windows x64. All three platforms are tested in CI on CPython 3.12 and 3.14. Wheel installs need neither Rust nor an FFmpeg executable.

## Usage

### Command line

```sh
tinyasr transcribe lecture.mp3 --model ar
tinyasr transcribe lecture.m4a --model ar --json
tinyasr models
```

File transcription prints plain text by default. JSON includes the transcript and its pieces, with the language and word timestamps for each piece. Times are in seconds from the first audio sample. Silent files return an empty transcript. Files with detected corruption or discontinuous timestamps are rejected.

### Python

```python
from tinyasr import Model

model = Model('ar', threads=2)
result = model.transcribe('lecture.mp3', language='ar')
print(result.text)
for word in result.words:
    print(word.start, word.end, word.text)
```

Reuse a `Model` to transcribe more files without reloading it. File transcription reads the first audio stream and decodes it as it goes, so long recordings do not fill memory. Remote URLs are not supported.

### Choosing the language

Each recording is recognized in one language. Set `language` (`--language`) to its code if you know it: `model.languages` lists the codes, and results start sooner. Otherwise TinyASR detects it among the codes you list, or among all of the model's:

```python
model = Model('en-es-it-pt')
print(model.transcribe('talk.mp3').pieces[0].language)
model.transcribe('talk.mp3', language=['en', 'es'])  # On the command line: --language en --language es
```

- A file's first minute decides its language. A live session usually decides after 2 to 6 seconds of audio, or later if nobody speaks. Without speech, the first language listed is used.
- A recording that switches languages is still recognized in the one detected. Split it to transcribe each part in its own language.
- Variants of one language, such as `ar-EG` and `ar-MA`, sound the same to the detector: the first listed is used. It does tell the two Kurdish languages apart, less reliably than others.
- Detection downloads a small extra model (4 MB) on first use. Offline without it, pass a single language.

### Live preview: CLI and Python

The CLI accepts raw 16 kHz mono signed 16-bit little-endian PCM on stdin and emits one JSON event per line:

```sh
tinyasr stream --model ar --language ar --offline < audio.pcm
```

Events have a `type` of `partial` (`open`, `tail`), `commit` (`words`), or `language` (`code`, the detected language). A partial replaces the current draft; a commit adds final words. EOF flushes final words, and Ctrl+C cancels without flushing. If the input exceeds five minutes, the CLI transcribes and flushes exactly the first five minutes, reports the limit on stderr, and exits nonzero. WAV and Opus files require `tinyasr transcribe` instead.

Use `Model.stream()` when your application supplies audio as it arrives. Pass raw 16 kHz mono signed 16-bit little-endian PCM as `bytes`, not a WAV or Opus file. The preview accepts up to one second per `push()` and five minutes per session. A chunk that would cross the limit is rejected in full; you can still call `finish()` to flush the accepted audio.

```python
import sys

from tinyasr import Commit, Model, Partial, StreamLimitError

model = Model('ar', offline=True)  # Requires a warm cache or explicit local model files.

with model.stream(language='ar') as stream, open('audio.pcm', 'rb') as audio:
    for chunk in iter(lambda: audio.read(5120), b''):  # 160 ms per chunk
        try:
            events = stream.push(chunk)
        except StreamLimitError as exc:
            print(f'Recording cut short: {exc}', file=sys.stderr)
            break  # finish() below still flushes the accepted audio.
        for event in events:
            if isinstance(event, Partial):
                draft = event.open + event.tail  # Replaces the previous draft.
            elif isinstance(event, Commit):
                draft = ()
                print(event.words)  # Final words; append once.
    for event in stream.finish():
        if isinstance(event, Commit):
            print(event.words)
```

A `Language` event reports the detected language, once; nothing else arrives before it. The audio held until then is recognized in one go, so the `push()` that settles the language can take a second or two. Naming a single language avoids both. Word timestamps are relative to the first input sample. Leaving the context without `finish()` cancels the recording. When using subprocesses, create the model and stream in the child rather than inheriting them through a fork. The CLI does not capture from a microphone directly.

### Models and offline use

The first time you load a model by ID, TinyASR downloads the selected recognizer and shared Silero voice activity model. If it has to detect the language, it also downloads the shared tinylid detector. Later runs reuse the checksum-verified cache. `tinyasr models` lists the pinned files without downloading them. Labels such as `TZF7` describe the file format, not the version of the trained weights. The SHA-256 identifies the exact compressed file.

Use `--offline` on the command line or `offline=True` in Python to prevent downloads. If you use a model ID, both files must already be in the verified cache, and so must the detector if you leave the language open. To skip the cache entirely, pass both local files, raw or gzip-compressed. Only use trusted local model files.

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

[GPL-3.0-or-later](LICENSE). The [upstream TinyASR engine](https://github.com/dkaraush/tinyasr) and its models are Apache-2.0. See [NOTICE.md](NOTICE.md) for source and model attribution, including Silero VAD.
