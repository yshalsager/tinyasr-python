# Live transcription plan

**Status:** Python and stdin CLI previews implemented locally. Microphone capture is still planned. File transcription is unchanged.

## Decision: one session per recording

Start with short, user-controlled dictation sessions. Reuse the loaded model, but create a new Rust `Session` for each recording. Stop flushes the last words; cancel drops the session without a final pass. First ship a Python chunk API and a CLI that reads raw audio from stdin. Add microphone capture only after those work.

This borrows the recording lifecycle from [TinyVox](https://github.com/esurkov1/TinyVox/tree/f76c65eaaf1ff063f4327c10a8c1cd85b1ce932e). Its [microphone adapter](https://github.com/esurkov1/TinyVox/blob/f76c65eaaf1ff063f4327c10a8c1cd85b1ce932e/src/audio.rs#L45-L68) captures and resamples on macOS; its [recognition worker](https://github.com/esurkov1/TinyVox/blob/f76c65eaaf1ff063f4327c10a8c1cd85b1ce932e/src/engine.rs#L149-L190) calls `push()` while recording and `finish()` when the user stops. We will not copy its unbounded audio queue, platform-specific capture, or desktop UI.

## Phase 1: time-limited Python preview

Add `Model.stream(language=...)`. Reuse the loaded recognizer, VAD, verified cache, and language validation. `push()` takes immutable `bytes` of raw **16 kHz mono signed 16-bit little-endian PCM**, not WAV or Opus. Reject incomplete samples, recommend 80–160 ms chunks, and convert each chunk to the core's float format. No new Python dependencies.

```python
with model.stream(language='ar') as stream:
    for pcm in audio_chunks:
        for event in stream.push(pcm):
            handle(event)
    for event in stream.finish():
        handle(event)
```

Reuse `Word`, including `join` and timestamps in seconds from the first input sample. Return `Partial(open, tail)` to replace the current draft, `Commit(words)` to append permanent words, and `Language(code)` for the detected language. Preserve event order; keep the engine's end-of-turn probabilities private. Live text may differ from file transcription, and a pause does not guarantee a commit by a fixed deadline.

Keep the binding free of unsafe code. The pinned Rust `Session` borrows `Models` and is not `Send`: its options allow a clock closure without a `Send` bound. Share the loaded model via `Arc<Models>` and construct each session inside its worker thread. Use a standard-library handoff with no queued backlog: accept one request at a time and release the Python GIL during the wait. Reject overlapping calls to the same stream rather than interleaving samples. Reject stream operations after a fork; child processes must create their own model and stream. `finish()` flushes and closes; a repeat returns no events, and pushes after closure fail clearly. Exiting the context without `finish()` cancels the recording. Surface worker failures and make cleanup deterministic. A detached Rust channel wait does not by itself deliver Python signals: use short timed reply waits with `Python::check_signals()` between them. On interrupt, close the stream and drop the reply receiver so the worker can exit after the current native call rather than block sending a reply. This does not interrupt an inference call already running. The preview limits each push to one second of audio. Measure cancellation and worker shutdown latency before changing this limit. Two streams may share `Models`, but the pinned core's thread pool falls back to serial execution on contention (`par.rs`), so single-stream latency does not establish multi-stream capacity.

**Preview cap: five minutes of accepted audio per session.** Reject a chunk that would cross the cap before passing any of it to Rust. Raise `StreamLimitError` (a `ValueError` subclass) so the caller can catch the limit inside the context, finish the accepted audio, and start a new session. Never silently drop samples or rotate sessions. This caps input duration, not total process memory or the number of sessions an application opens.

## Phase 2: stdin CLI

`tinyasr stream --model ar --language ar --offline` starts the CLI preview. Read the same raw PCM from stdin in small blocks with `read1()` and emit one JSON event per line to stdout. In a Linux pipe probe, `read1(5120)` returned a 640-byte write before EOF; `read(5120)` waited for more input. Flush each event as it arrives. Preserve an odd trailing byte between reads and reject it if still unmatched at EOF. EOF flushes the recording; Ctrl+C cancels it. If input exceeds the preview cap, split the last read at the remaining sample budget, flush the first five minutes, report the limit on stderr, and exit nonzero. Keep the existing file CLI unchanged.

## Phase 3: optional microphone adapter

Evaluate capture after the API and stdin CLI work on target platforms. [`sounddevice.RawInputStream`](https://python-sounddevice.readthedocs.io/en/latest/api/raw-streams.html) is a candidate. Verify microphone permissions, PortAudio availability, and resampling for devices that cannot capture at 16 kHz. Keep capture optional: the callback must hand samples to a bounded buffer rather than run recognition; if it fills, report overflow instead of silently dropping audio. Do not copy TinyVox's hotkey, overlay, or paste behavior into the Python package.

## Gate for indefinite streaming

TinyVox's vendored `session.rs` was byte-for-byte identical to the [TinyASR source pinned during this research](https://github.com/dkaraush/tinyasr/blob/979d2682ddc14cf88ddedf9e661049765f239143/src/session.rs). The core trims audio after commits but keeps appending it during extended silence. TinyVox releases that state when the user stops or cancels; it does not solve growth within one recording. Bounding the handoff does not bound the core's retained audio.

In a Linux Rust prototype, replaying the 10.29 s Arabic fixture at real-time pace with 160 ms chunks and four recognition threads gave a first nonempty partial at **1.33 s**. Push round-trip time was **149 ms at the 95th percentile** and **180 ms at the slowest**. The fixture produced 12 nonempty partial updates and nine final words on `finish()`; none were committed before EOF. A separate silence run grew from about **105 MiB process RSS at 60 s** to **146 MiB at 640 s** of input. These are one-run measurements without Python or a microphone, not performance promises.

At upstream HEAD `074a32767c4e9a1088355399156372b38ee09354` (checked during this research), `session.rs` and `lib.rs` are identical to the pinned versions; bumping the pin to that commit does not fix retention. Additional unpaced Rust checks on Linux showed:

| Fixture | Words committed before EOF / total | First final word |
| --- | ---: | ---: |
| Arabic speech only | 0 / 9 | 0.40 s |
| Same speech with 4 s trailing silence | 9 / 9 | 0.40 s |
| 60 s initial silence, then speech | 0 / 8 | 60.52 s |
| 288.96 s initial silence, then speech | 0 / 8 | 289.48 s |

Use the trailing-silence fixture to exercise a pre-EOF commit. The near-cap run shows timestamps stay on the original timeline after idle input; word count still changed, so do not claim identical recognition after long silence.

The current pin, `c2e03f26442ab2e4b9e14c3919a85eede2f86d84`, still retains silence: an unpaced Rust check on Linux with one thread grew from **80 MiB RSS at 60 s** of silence to **94 MiB at 300 s** and **115 MiB at 640 s**, about the size of the raw audio. Speech after it was still recognized at the right time (first word at 640.52 s). Keep the preview cap until an upstream fix lands and a new pinned core passes long-silence and long-speech memory tests. Include speech after long silence to verify that trimming old audio preserves absolute timestamps. Do not claim indefinite or bounded-memory streaming before that.

## Acceptance checks

- Replay the Arabic fixture in uneven chunks. Verify a nonempty partial before EOF, final words, event order, monotonic committed timestamps, and `Word.join`. Use a separate speech-plus-pause fixture if checking commits before EOF; do not require exact agreement with file mode.
- Test silence, invalid PCM and language, the exact sample cap and rejection without consuming audio, repeated finish, push after close, cancellation and worker failure, and two independent streams sharing a model. Verify warm-cache and local-model offline use.
- Test stdin framing and flush behavior with a slow producer, including EOF and Ctrl+C. Measure first-partial latency, per-chunk processing and cancellation time, and process memory over silence and speech on Linux x86-64 and macOS arm64 before making real-time claims. Repeat with two streams sharing one model. Test actual capture separately before claiming microphone support.
- Exercise the installed `abi3-py312` wheel without Rust or FFmpeg on `PATH`. Keep file transcription in the same suite.
