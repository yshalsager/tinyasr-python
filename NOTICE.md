# Source and model notices

The TinyASR Python package and native binding are GPL-3.0-or-later. `mise run fetch-upstream` fetches [dkaraush/tinyasr commit `979d2682ddc14cf88ddedf9e661049765f239143`](https://github.com/dkaraush/tinyasr/tree/979d2682ddc14cf88ddedf9e661049765f239143) and extracts its Rust core, C header, README and GPL-3.0-or-later license into `vendor/tinyasr/`. The release sdist includes those sources and notices, plus the binding, lockfiles and build scripts; rebuilding from it does not fetch upstream.

The recognizers in `python/tinyasr/models.json` are fetched on demand from the same commit, with compressed file sizes and SHA-256 digests recorded from its Git blobs. Upstream licenses the recognizers under GPL-3.0-or-later and attributes their training data primarily to [ESPnet YODAS v3](https://huggingface.co/datasets/espnet/yodas3) (CC BY 3.0; see the dataset card for per-source attribution). These assets are not in the wheel or sdist. The decompressed bundled-by-upstream VAD matches [Silero VAD v6.3, `63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01`](https://github.com/snakers4/silero-vad/tree/63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01) (`f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31`). Its MIT notice is in `LICENSE-SILERO`.

See [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES) for the MIT notices of Rust dependencies included in the native extension.

The synthetic Arabic WAV in `tests/fixtures/` is project-authored test material, licensed under GPL-3.0-or-later. See the adjacent README for generation details. PyAV is a separately installed dependency; its wheels carry FFmpeg libraries, which are not included in TinyASR distributions.
