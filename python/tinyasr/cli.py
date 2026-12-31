import argparse
import json
import os
import sys
from dataclasses import asdict
from io import BufferedReader

from . import Commit, Language, Model, Partial, StreamLimitError
from ._models import ASSETS, MODEL_IDS
from ._native import _STREAM_MAX_BYTES


def _stream(model: Model, languages: list[str] | None, source: BufferedReader) -> None:
    kinds = {Partial: 'partial', Commit: 'commit', Language: 'language'}

    def emit(events):
        for event in events:
            print(json.dumps({'type': kinds[type(event)], **asdict(event)}), flush=True)

    with model.stream(language=languages) as stream:
        carry = b''
        remaining = _STREAM_MAX_BYTES
        while chunk := source.read1(5120):
            chunk = carry + chunk
            end = len(chunk) - len(chunk) % 2
            carry = chunk[end:]
            accepted = min(end, remaining)
            if accepted:
                emit(stream.push(chunk[:accepted]))
                remaining -= accepted
            if end > accepted:
                emit(stream.finish())
                raise StreamLimitError('stream exceeds the 5-minute preview limit')
        if carry:
            raise ValueError('stdin ended with an incomplete 16-bit PCM sample')
        emit(stream.finish())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='tinyasr', description='Transcribe local audio files or raw PCM from stdin.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('models', help='list pinned model files without downloading them')
    transcribe = commands.add_parser('transcribe', help='transcribe a local audio file')
    transcribe.add_argument('audio')
    transcribe.add_argument('--json', action='store_true', help='output JSON with word timestamps')
    stream = commands.add_parser(
        'stream', help='read raw audio from stdin and write one JSON event per line',
        description='Read 16 kHz mono signed 16-bit little-endian PCM (no WAV header) from stdin. '
                    'Write one JSON event per line. Preview: up to five minutes of audio.',
    )
    for command in (transcribe, stream):
        command.add_argument('--model', required=True, help=f'local path or model ID ({", ".join(MODEL_IDS)})')
        command.add_argument('--vad', help='local Silero VAD file (raw or gzip)')
        command.add_argument('--offline', action='store_true', help='never download models')
        command.add_argument('--language', action='append',
                             help='language code; repeat to detect one among several (default: all of the model)')
        command.add_argument('--threads', type=int, default=1)
    args = parser.parse_args(argv)
    if args.command == 'models':
        print('ID', 'FORMAT', 'VERSION', 'SHA256', sep='\t')
        for name, asset in ASSETS.items():
            print(name, asset['format'], asset.get('version', '-'), asset['sha256'], sep='\t')
        return 0
    source = None
    if args.command == 'stream':
        source = getattr(sys.stdin, 'buffer', None)
        if source is None:
            print('tinyasr: binary stdin is unavailable', file=sys.stderr)
            return 1
    try:
        model = Model(args.model, vad=args.vad, offline=args.offline, threads=args.threads)
        if source is not None:
            _stream(model, args.language, source)
            return 0
        result = model.transcribe(args.audio, language=args.language)
    except BrokenPipeError as exc:
        # Prevent Python from retrying the failed stdout flush during shutdown.
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        print(f'tinyasr: {exc}', file=sys.stderr)
        return 1
    except (OSError, ValueError, EOFError, RuntimeError) as exc:
        print(f'tinyasr: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('tinyasr: interrupted', file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps({'text': result.text, **asdict(result)}))
    else:
        if sys.platform == 'win32':
            # Redirected output defaults to a legacy code page that cannot hold most languages.
            sys.stdout.reconfigure(encoding='utf-8')
        print(result.text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
