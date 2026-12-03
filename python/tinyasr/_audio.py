from fractions import Fraction
from pathlib import Path

import av


def decode(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError(f'not a local audio file: {path}')
    resampler = av.AudioResampler(format='flt', layout='mono', rate=16_000)
    pcm = bytearray()

    def append(frames):
        for frame in frames:
            pcm.extend(memoryview(frame.planes[0])[:frame.samples * 4])

    try:
        # FFmpeg uses this open file; demuxers may not open other URLs or files.
        with path.open('rb') as f, av.open(f, options={'protocol_whitelist': 'pipe'}) as container:
            if not container.streams.audio:
                raise ValueError(f'no audio stream in {path}')
            origin = None
            samples = 0
            frame_size = 0
            for packet in container.demux(container.streams.audio[0]):
                if packet.is_corrupt:
                    raise ValueError(f'corrupt audio packet in {path}')
                for frame in packet.decode():
                    if frame.is_corrupt:
                        raise ValueError(f'corrupt audio frame in {path}')
                    frame_size = max(frame_size, frame.samples)
                    if frame.pts is not None and frame.time_base is not None:
                        tick = frame.time_base * frame.sample_rate
                        offset = frame.pts * tick - samples
                        if origin is None:
                            origin = offset
                        # Allow timestamp rounding and sub-frame jitter up to 20 ms.
                        # Use the largest frame seen so a short tail doesn't shrink the budget.
                        tolerance = max(1, tick, min(frame_size - 1, frame.sample_rate // 50))
                        if abs(offset - origin) > tolerance:
                            raise ValueError(f'discontinuous audio timestamps in {path}')
                    frame.time_base = Fraction(1, frame.sample_rate)
                    frame.pts = samples
                    samples += frame.samples
                    append(resampler.resample(frame))
            append(resampler.resample(None))
    except av.FFmpegError as exc:
        raise ValueError(f'could not decode {path}: {exc}') from exc
    return bytes(pcm)
