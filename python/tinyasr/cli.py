import argparse
import json
import sys
from dataclasses import asdict

from . import Model
from ._models import ASSETS, MODEL_IDS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='tinyasr', description='Transcribe local audio.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('models', help='list pinned model files without downloading them')
    transcribe = commands.add_parser('transcribe', help='transcribe a local audio file')
    transcribe.add_argument('audio')
    transcribe.add_argument('--model', required=True, help=f'local path or model ID ({", ".join(MODEL_IDS)})')
    transcribe.add_argument('--vad', help='local Silero VAD file (raw or gzip)')
    transcribe.add_argument('--offline', action='store_true', help='never download models')
    transcribe.add_argument('--language', action='append', help='restrict recognition to this code (repeatable)')
    transcribe.add_argument('--threads', type=int, default=1)
    transcribe.add_argument('--json', action='store_true', help='output JSON with word timestamps')
    args = parser.parse_args(argv)
    if args.command == 'models':
        print('ID', 'FORMAT', 'VERSION', 'SHA256', sep='\t')
        for name, asset in ASSETS.items():
            print(name, asset['format'], asset.get('version', '-'), asset['sha256'], sep='\t')
        return 0
    try:
        model = Model(args.model, vad=args.vad, offline=args.offline, threads=args.threads)
        result = model.transcribe(args.audio, language=args.language)
    except (OSError, ValueError, EOFError) as exc:
        print(f'tinyasr: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('tinyasr: interrupted', file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps({'text': result.text, **asdict(result)}))
    else:
        print(result.text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
