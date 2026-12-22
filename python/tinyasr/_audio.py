from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path

import av


def chunks(path: Path) -> Iterator[bytes]:
    """Yield 16 kHz mono float32 PCM as it is decoded, so long files never sit in memory whole."""
    if not path.is_file():
        raise ValueError(f'not a local audio file: {path}')
    resampler = av.AudioResampler(format='flt', layout='mono', rate=16_000)

    def pcm(frames):
        for frame in frames:
            yield bytes(memoryview(frame.planes[0])[:frame.samples * 4])

    try:
        # FFmpeg uses this open file; demuxers may not open other URLs or files.
        with path.open('rb') as f, av.open(f, options={'protocol_whitelist': 'pipe'}) as container:
            if not container.streams.audio:
                raise ValueError(f'no audio stream in {path}')
            origin = None
            sample_time_base = None
            samples = 0
            frame_size = 0
            for packet in container.demux(container.streams.audio[0]):
                if packet.is_corrupt:
                    raise ValueError(f'corrupt audio packet in {path}')
                for frame in packet.decode():
                    if frame.is_corrupt:
                        raise ValueError(f'corrupt audio frame in {path}')
                    frame_size = max(frame_size, frame.samples)
                    pts, time_base, rate = frame.pts, frame.time_base, frame.sample_rate
                    if pts is not None and time_base is not None:
                        # Most audio clocks land on whole samples; keep that arithmetic in integers.
                        num, den = time_base.numerator * rate, time_base.denominator
                        whole, remainder = divmod(num, den)
                        tick = Fraction(num, den) if remainder else whole
                        offset = pts * tick - samples
                        if origin is None:
                            origin = offset
                        # Allow timestamp rounding and sub-frame jitter up to 20 ms.
                        # Use the largest frame seen so a short tail doesn't shrink the budget.
                        tolerance = max(1, tick, min(frame_size - 1, rate // 50))
                        if abs(offset - origin) > tolerance:
                            raise ValueError(f'discontinuous audio timestamps in {path}')
                    if sample_time_base is None or sample_time_base.denominator != rate:
                        sample_time_base = Fraction(1, rate)
                    frame.time_base = sample_time_base
                    frame.pts = samples
                    samples += frame.samples
                    yield from pcm(resampler.resample(frame))
            yield from pcm(resampler.resample(None))
    except av.FFmpegError as exc:
        raise ValueError(f'could not decode {path}: {exc}') from exc
