import difflib
import gzip
import hashlib
import io
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

import av

from tinyasr import Commit, Language, Model, Partial, Piece, Result, Stream, StreamLimitError, Word, _audio, _models
from tinyasr.cli import main

FIXTURE = Path(__file__).parent / 'fixtures' / 'arabic.wav'
ENGLISH = FIXTURE.with_name('english.wav')
posix = unittest.skipUnless(os.name == 'posix', 'needs POSIX signals or pipes')


def decode(path):
    return b''.join(_audio.chunks(path))


def cli(*args, env=None, command='transcribe'):
    return subprocess.run(
        [str(Path(sys.executable).with_name('tinyasr')), command, *map(str, args)],
        capture_output=True, encoding='utf-8', env=env, timeout=30,
    )


def transcode(path, codec):
    with av.open(str(FIXTURE)) as source, av.open(str(path), 'w') as dest:
        stream = dest.add_stream(codec, rate=44_100)
        stream.layout = 'stereo'
        resampler = av.AudioResampler(format=stream.codec_context.format, layout='stereo', rate=44_100)
        for frame in source.decode(audio=0):
            for resampled in resampler.resample(frame):
                dest.mux(stream.encode(resampled))
        for resampled in resampler.resample(None):
            dest.mux(stream.encode(resampled))
        dest.mux(stream.encode(None))


def fixture_pcm(path=FIXTURE):
    resampler = av.AudioResampler(format='s16', layout='mono', rate=16_000)
    with av.open(str(path)) as source:
        frames = [f for audio in source.decode(audio=0) for f in resampler.resample(audio)]
    frames.extend(resampler.resample(None))
    pcm = b''.join(memoryview(f.planes[0])[:f.samples * 2] for f in frames)
    if sys.byteorder == 'big':
        return b''.join(pcm[i:i + 2][::-1] for i in range(0, len(pcm), 2))
    return pcm


class StreamCliTests(unittest.TestCase):
    def run_stream(self, chunks, updates):
        stream = MagicMock(spec=Stream)
        stream.__enter__.return_value = stream
        stream.push.side_effect = updates
        stream.finish.return_value = (Commit((Word('أهلا', 0, 0.1, False),)),)
        stdin = Mock(buffer=Mock(read1=Mock(side_effect=chunks)))
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch('tinyasr.cli.Model', return_value=Mock(stream=Mock(return_value=stream))),
              patch('sys.stdin', stdin), redirect_stdout(stdout), redirect_stderr(stderr)):
            status = main(['stream', '--model', 'ar', '--offline'])
        return status, [json.loads(line) for line in stdout.getvalue().splitlines()], stderr.getvalue(), stream

    def test_short_reads_and_eof(self):
        status, events, stderr, stream = self.run_stream(
            [b'a', b'bcd', b'e', b'f', b''], [(Language('ar'), Partial((), ())), ()],
        )
        self.assertEqual((status, stderr), (0, ''))
        self.assertEqual(stream.push.call_args_list, [call(b'abcd'), call(b'ef')])
        stream.finish.assert_called_once_with()
        self.assertEqual(events, [
            {'type': 'language', 'code': 'ar'},
            {'type': 'partial', 'open': [], 'tail': []},
            {'type': 'commit', 'words': [{'text': 'أهلا', 'start': 0, 'end': 0.1, 'join': False}]},
        ])

    def test_incomplete_sample_cancels(self):
        status, events, stderr, stream = self.run_stream([b'abc', b''], [()])
        self.assertEqual((status, events), (1, []))
        self.assertIn('incomplete 16-bit PCM sample', stderr)
        stream.push.assert_called_once_with(b'ab')
        stream.finish.assert_not_called()
        stream.__exit__.assert_called_once()

    def test_limit_flushes_the_same_prefix_regardless_of_read_size(self):
        with patch('tinyasr.cli._STREAM_MAX_BYTES', 4):
            for chunks, status in (([b'abcdef'], 1), ([b'ab', b'cdef'], 1), ([b'abcd', b'ef'], 1),
                                   ([b'abcd', b''], 0)):
                with self.subTest(chunks=chunks):
                    actual, events, stderr, stream = self.run_stream(chunks, [(), ()])
                    self.assertEqual(actual, status)
                    self.assertEqual(b''.join(c.args[0] for c in stream.push.call_args_list), b'abcd')
                    self.assertEqual([event['type'] for event in events], ['commit'])
                    self.assertEqual('preview limit' in stderr, status != 0)
                    stream.finish.assert_called_once_with()

    def test_closed_stdin_does_not_load_model(self):
        stderr = io.StringIO()
        with (patch('tinyasr.cli.Model') as model, patch('sys.stdin', None), redirect_stderr(stderr)):
            self.assertEqual(main(['stream', '--model', 'ar']), 1)
        model.assert_not_called()
        self.assertEqual(stderr.getvalue(), 'tinyasr: binary stdin is unavailable\n')


class LocalTests(unittest.TestCase):
    def test_model_catalog(self):
        output = cli(command='models')
        self.assertEqual(output.returncode, 0, output.stderr)
        header, *rows = [line.split('\t') for line in output.stdout.splitlines()]
        self.assertEqual(header, ['ID', 'FORMAT', 'VERSION', 'SHA256'])
        models = {name: (fmt, version, digest) for name, fmt, version, digest in rows}
        self.assertEqual(set(models), set(_models.ASSETS))
        self.assertEqual(models['ar'], ('TZF7', '-', _models.ASSETS['ar']['sha256']))
        self.assertEqual(models['silero_vad'], ('ONNX', '6.3', _models.ASSETS['silero_vad']['sha256']))
        self.assertEqual(models['tinylid'], ('TLID', '-', _models.ASSETS['tinylid']['sha256']))
        self.assertTrue({'silero_vad', 'tinylid'}.isdisjoint(_models.MODEL_IDS))

    def test_join(self):
        result = Result((Piece('zh', (Word('你好', 0, 1, False), Word('。', 1, 2, True))),))
        self.assertEqual(result.text, '你好。')

    def test_resample_and_flush(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'stereo.wav'
            with wave.open(str(path), 'wb') as audio:
                audio.setparams((2, 2, 44_100, 0, 'NONE', 'not compressed'))
                audio.writeframes(b'\x00' * (44_100 * 4))
            self.assertEqual(decode(path), b'\x00' * (16_000 * 4))

    def test_bad_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bad.wav'
            path.write_bytes(b'not audio')
            with self.assertRaisesRegex(ValueError, 'could not decode'):
                decode(path)
            with self.assertRaisesRegex(ValueError, 'not a local audio file'):
                decode(Path('https://example.com/audio.wav'))
            video = Path(directory) / 'video.avi'
            with av.open(str(video), 'w') as dest:
                stream = dest.add_stream('mpeg4', rate=25)
                stream.width = stream.height = 16
                stream.pix_fmt = 'yuv420p'
                frame = av.VideoFrame(16, 16, 'yuv420p')
                dest.mux(stream.encode(frame))
                dest.mux(stream.encode(None))
            with self.assertRaisesRegex(ValueError, 'no audio stream'):
                decode(video)

    def test_truncated_wav(self):
        data = FIXTURE.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'truncated.wav'
            path.write_bytes(data[:len(data) // 2])
            with self.assertRaisesRegex(ValueError, 'corrupt audio'):
                decode(path)

    def test_audio_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            for gap in (0, 8):
                path = Path(directory) / f'gap-{gap}.mka'
                with av.open(str(FIXTURE)) as source, av.open(str(path), 'w') as dest:
                    stream = dest.add_stream('pcm_s16le', rate=22_050)
                    stream.layout = 'mono'
                    for i, frame in enumerate(source.decode(audio=0)):
                        if i > 0:
                            frame.pts += 22_050 * gap
                        dest.mux(stream.encode(frame))
                    dest.mux(stream.encode(None))
                if gap:
                    with self.assertRaisesRegex(ValueError, 'discontinuous audio timestamps'):
                        decode(path)
                else:
                    self.assertEqual(decode(path), decode(FIXTURE))

    def test_ogg_opus_timestamp_jitter(self):
        def make_opus(path, shift):
            with av.open(str(path), 'w', options={'page_duration': '20000'}) as dest:
                stream = dest.add_stream('libopus', rate=48_000)
                stream.layout = 'mono'

                def mux(packets):
                    for packet in packets:
                        if packet.pts >= 8 * 960:
                            packet.pts += shift
                            packet.dts += shift
                        dest.mux(packet)

                for i in range(20):
                    frame = av.AudioFrame('s16', 'mono', 960)
                    frame.sample_rate = 48_000
                    frame.time_base = Fraction(1, 48_000)
                    frame.pts = 960 * i
                    frame.planes[0].update(bytes(960 * 2))
                    mux(stream.encode(frame))
                mux(stream.encode(None))

        with tempfile.TemporaryDirectory() as directory:
            regular = Path(directory) / 'regular.ogg'
            jitter = Path(directory) / 'jitter.ogg'
            gap = Path(directory) / 'gap.ogg'
            make_opus(regular, 0)
            make_opus(jitter, -648)  # 13.5 ms, including across the short final frame
            make_opus(gap, 1440)  # 30 ms, larger than an Opus frame
            expected = decode(regular)
            self.assertEqual(len(expected), 6400 * 4)
            self.assertEqual(decode(jitter), expected)
            with self.assertRaisesRegex(ValueError, 'discontinuous audio timestamps'):
                decode(gap)

    def test_invalid_threads_without_loading(self):
        for threads in (0, 65, 2**64, 1.5):
            with self.subTest(threads=threads), patch.object(_models, 'load') as load:
                with self.assertRaisesRegex(ValueError, 'integer from 1 to 64'):
                    Model('ar', threads=threads)
                load.assert_not_called()
        fail = cli(FIXTURE, '--model', 'ar', '--offline', '--threads', 2**64)
        self.assertEqual(fail.returncode, 1)
        self.assertEqual(fail.stderr, 'tinyasr: threads must be an integer from 1 to 64\n')

    @posix
    def test_named_pipe_is_not_a_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'model.tzf'
            os.mkfifo(path)
            fail = cli(FIXTURE, '--model', path, '--offline')
            self.assertEqual(fail.returncode, 1)
            self.assertIn('not a regular model file', fail.stderr)

    def test_invalid_model_cli(self):
        fail = cli(FIXTURE, '--model', 'not-a-model', '--offline', '--json')
        self.assertEqual(fail.returncode, 1)
        self.assertEqual(fail.stdout, '')
        self.assertIn('unknown model', fail.stderr)

    def test_invalid_model_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'invalid.tzf'
            path.write_bytes(b'invalid')
            with self.assertRaises(ValueError):
                Model(path, vad=path, offline=True)

    def test_detector_only_for_a_choice_it_can_hear(self):
        for codes, language, detects in (
            (['ar', 'ar-EG'], None, False), (['uz-Latn', 'uz-Cyrl'], None, False), (['en', 'es'], None, True),
            (['en', 'es'], 'ES', False), (['en', 'es'], ['es'], False), (['en', 'es', 'it'], ['it', 'EN'], True),
            (['ku-Kurmanji', 'ku-Sorani'], None, True), (['ku-Kurmanji', 'ku-Sorani'], 'ku-Sorani', False),
        ):
            with (self.subTest(codes=codes, language=language), patch.object(_models, 'load', return_value=(b'', b'')),
                  patch.object(_models, 'load_detector', return_value=b''), patch('tinyasr.NativeDetector') as detector,
                  patch('tinyasr.NativeModel') as native):
                native.return_value.languages.return_value = codes
                Model('ar').stream(language=language)
                languages, chosen = native.return_value.stream.call_args.args
                self.assertEqual(languages, [language] if isinstance(language, str) else language or codes)
                self.assertIs(chosen, detector.return_value if detects else None)
                self.assertEqual(detector.called, detects)


class CacheTests(unittest.TestCase):
    def test_missing_detector_offline(self):
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(_models, 'user_cache_path', return_value=Path(directory)),
              self.assertRaisesRegex(FileNotFoundError, 'tinylid.*offline mode.*pass a single language')):
            _models.load_detector(True)

    def test_verification_and_recovery(self):
        data = b'valid bytes'
        digest = hashlib.sha256(data).hexdigest()
        asset = dict(url='https://example.com/model.gz', size=len(data), sha256=digest)
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with (patch.dict(_models.ASSETS, ar=asset), patch.object(_models, 'user_cache_path', return_value=cache),
                  patch.object(_models, 'build_opener') as opener):
                with self.assertRaisesRegex(FileNotFoundError, 'offline mode'):
                    _models._cached('ar', True)
                opener.assert_not_called()
                path = cache / f'{digest}.gz'
                for invalid in (b'x' * len(data), data[:-1], data + b'x'):
                    opener.return_value.open.return_value = io.BytesIO(invalid)
                    with self.assertRaisesRegex(OSError, 'SHA-256 mismatch'):
                        _models._cached('ar', False)
                    self.assertEqual(list(cache.iterdir()), [])
                opener.return_value.open.return_value = io.BytesIO(data)
                self.assertEqual(_models._cached('ar', False), path)
                self.assertEqual(path.read_bytes(), data)
                opener.reset_mock(side_effect=True)
                for offline in (False, True):
                    self.assertEqual(_models._cached('ar', offline), path)
                path.write_bytes(b'x' * len(data))
                with self.assertRaisesRegex(FileNotFoundError, 'corrupt'):
                    _models._cached('ar', True)
                opener.assert_not_called()
                opener.return_value.open.return_value = io.BytesIO(data)
                self.assertEqual(_models._cached('ar', False).read_bytes(), data)


@unittest.skipUnless(os.environ.get('TINYASR_TEST_LIVE'), 'requires model downloads')
class InstalledSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cache.cleanup)
        cls.cache = Path(cache.name)

    def test_arabic(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(_models, 'user_cache_path', return_value=self.cache):
                model = Model('ar', threads=2)
                self.assertIn('ar', model.languages)
                duration = len(decode(FIXTURE)) / 64_000
                for suffix, codec in (('wav', None), ('mp3', 'libmp3lame'), ('m4a', 'aac')):
                    path = FIXTURE if codec is None else root / f'arabic.{suffix}'
                    if codec:
                        transcode(path, codec)
                    result = model.transcribe(path, language='AR')
                    self.assertTrue(result.text)
                    self.assertTrue(result.words)
                    previous_end = 0
                    for word in result.words:
                        self.assertLessEqual(previous_end, word.start)
                        self.assertLessEqual(word.start, word.end)
                        self.assertLessEqual(word.end, duration + 0.1)
                        previous_end = word.end
                with self.assertRaisesRegex(ValueError, 'unsupported language'):
                    model.transcribe(FIXTURE, language=['ar', 'typo'])
                with patch.object(_models, 'build_opener', side_effect=AssertionError('unexpected network')):
                    cached = Model('ar', offline=True)
                    recognizer = _models._cached('ar', True)
                    with gzip.open(recognizer, 'rb') as f:
                        self.assertEqual(f.read(4).decode('ascii'), _models.ASSETS['ar']['format'])
                    vad = root / 'vad.onnx'
                    vad.write_bytes(gzip.decompress(_models._cached('silero_vad', True).read_bytes()))
                wav = cached.transcribe(FIXTURE)
                self.assertTrue(wav.text)
                silence = root / 'silence.wav'
                with wave.open(str(silence), 'wb') as f:
                    f.setparams((1, 2, 16_000, 0, 'NONE', 'not compressed'))
                    f.writeframes(bytes(32_000))
                self.assertEqual(cached.transcribe(silence), Result(()))
                command = cli(FIXTURE, '--model', recognizer, '--vad', vad, '--offline', '--json',
                              env=os.environ | {'PYTHONIOENCODING': 'ascii'})
                self.assertEqual(command.returncode, 0, command.stderr)
                self.assertEqual(command.stderr, '')
                output = json.loads(command.stdout)
                self.assertEqual(output['text'], wav.text)
                self.assertEqual(output['pieces'][0]['words'][0]['start'], wav.pieces[0].words[0].start)
                plain = cli(FIXTURE, '--model', recognizer, '--vad', vad, '--offline')
                self.assertEqual((plain.returncode, plain.stdout), (0, wav.text + '\n'), plain.stderr)
                self.assertEqual(len(list(self.cache.iterdir())), 2)
                if os.name != 'posix':
                    return  # The interrupt below needs SIGALRM.
                interrupted = subprocess.run([sys.executable, '-c', '''
import signal
import sys
from pathlib import Path
from tinyasr import Model, _audio

model = Model(sys.argv[2], vad=sys.argv[3], offline=True)
pcm = b''.join(_audio.chunks(Path(sys.argv[1]))) * 40
signal.signal(signal.SIGALRM, signal.default_int_handler)
signal.setitimer(signal.ITIMER_REAL, 0.1)
try:
    model._native.transcribe([pcm], ['ar'], None)
except KeyboardInterrupt:
    sys.exit(130)
''', str(FIXTURE), str(recognizer), str(vad)], capture_output=True, timeout=20)
                self.assertEqual(interrupted.returncode, 130, interrupted.stderr.decode())

    def test_stream(self):
        with patch.object(_models, 'user_cache_path', return_value=self.cache):
            model = Model('ar', threads=2)
        with self.assertRaisesRegex(ValueError, 'unsupported language'):
            model.stream(language='typo')

        pcm = fixture_pcm()

        with model.stream(language='AR') as stream, model.stream() as other:
            self.assertEqual(other.push(bytes(640)), ())
            self.assertEqual(stream.push(b''), ())
            with self.assertRaises(TypeError):
                stream.push(bytearray(pcm[:2]))
            with self.assertRaisesRegex(ValueError, 'complete 16-bit'):
                stream.push(b'\x00')
            with self.assertRaisesRegex(ValueError, 'exceeds 1 second'):
                stream.push(bytes(32_002))
            events = []
            other_events = []
            for i in range(0, len(pcm), 5002):
                chunk = pcm[i:i + 5002]
                events.extend(stream.push(chunk))
                other_events.extend(other.push(chunk))
            self.assertTrue(any(isinstance(e, Partial) and (e.open or e.tail) for e in events))
            events.extend(stream.finish())
            words = [word for e in events if isinstance(e, Commit) for word in e.words]
            self.assertTrue(words)
            previous_end = 0
            for word in words:
                self.assertLessEqual(previous_end, word.start)
                self.assertLessEqual(word.start, word.end)
                previous_end = word.end
            self.assertEqual(stream.finish(), ())
            with self.assertRaisesRegex(RuntimeError, 'closed'):
                stream.push(b'')
            for _ in range(4):
                other_events.extend(other.push(bytes(32_000)))
            self.assertTrue(any(isinstance(e, Commit) and e.words for e in other_events))
            other.finish()

        with model.stream() as cancelled:
            cancelled.push(bytes(640))
        self.assertEqual(cancelled.finish(), ())
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            cancelled.push(b'\x00\x00')

        with model.stream() as capped:
            silence = bytes(32_000)
            for _ in range(299):
                capped.push(silence)
            capped.push(silence[:-2])
            with self.assertRaises(StreamLimitError):
                capped.push(b'\x00' * 4)
            capped.push(b'\x00' * 2)  # Rejection must not consume samples.
            with self.assertRaises(StreamLimitError):
                capped.push(b'\x00' * 2)
            self.assertFalse(any(isinstance(e, Commit) for e in capped.finish()))

    def test_detection(self):
        with patch.object(_models, 'user_cache_path', return_value=self.cache):
            model = Model('en-es-it-pt', threads=2)
            # Spanish first: English must come from detection, not from the fallback.
            choice = ['es', 'en']
            named = model.transcribe(ENGLISH, language='en')
            self.assertTrue(named.text)
            self.assertEqual(model.transcribe(ENGLISH, language=choice), named)

        def live(pcm, language):
            with model.stream(language=language) as stream:
                pushed = [stream.push(pcm[i:i + 5120]) for i in range(0, len(pcm), 5120)]
                last = stream.finish()
            events = [event for update in (*pushed, last) for event in update]
            text = ' '.join(w.text for e in events if isinstance(e, Commit) for w in e.words)
            return pushed, last, [e for e in events if isinstance(e, Language)], text

        pcm = fixture_pcm(ENGLISH)
        _, _, languages, expected = live(pcm, 'en')
        self.assertEqual(languages, [])
        pushed, last, languages, text = live(pcm, choice)
        self.assertEqual(languages, [Language('en')])
        self.assertFalse(any(isinstance(event, Language) for event in last), 'not decided while live')
        # The detector is unsure of synthetic speech, so nothing may be decided in the first 5 seconds.
        self.assertFalse(any(pushed[:31]), 'decided without confidence')
        # Live output varies a little between runs.
        self.assertGreater(difflib.SequenceMatcher(None, text.split(), expected.split()).ratio(), 0.8)

        # Too short to decide live: finish() does, and recognizes the held audio.
        pushed, last, languages, text = live(pcm[:60_000], choice)
        self.assertFalse(any(pushed))
        self.assertEqual(last[0], Language('en'))
        self.assertTrue(text)

        # Without speech the first language is used.
        _, _, languages, text = live(bytes(32_000 * 3), choice)
        self.assertEqual((languages, text), ([Language('es')], ''))
        pushed, _, languages, _ = live(bytes(32_000 * 31), choice)
        self.assertEqual(languages, [Language('es')])
        self.assertTrue(any(pushed), 'still waiting for speech after 30 seconds')

    @posix
    def test_stream_cli_flush_and_interrupt(self):
        with patch.object(_models, 'user_cache_path', return_value=self.cache):
            recognizer = _models._cached('ar', False)
            vad = _models._cached('silero_vad', False)
        pcm = fixture_pcm()
        split = 32_000 * 4 + 1
        command = [str(Path(sys.executable).with_name('tinyasr')), 'stream', '--model', str(recognizer),
                   '--vad', str(vad), '--offline', '--language', 'ar']
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as child:
                try:
                    child.stdin.write(pcm[:split])
                    child.stdin.flush()
                    output = b''
                    deadline = time.monotonic() + 15
                    while True:
                        if any(e['type'] == 'partial' and (e['open'] or e['tail'])
                               for e in map(json.loads, output.split(b'\n')[:-1])):
                            break
                        ready, _, _ = select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, 'no partial event before stdin closed')
                        block = os.read(child.stdout.fileno(), 4096)
                        self.assertTrue(block, 'stream exited before emitting a partial event')
                        output += block
                    if interrupt:
                        child.send_signal(signal.SIGINT)
                        self.assertEqual(child.wait(timeout=10), 130)
                        remaining, stderr = child.communicate(timeout=10)
                        self.assertIn(b'interrupted', stderr)
                    else:
                        remaining, stderr = child.communicate(pcm[split:], timeout=15)
                        self.assertEqual(child.returncode, 0, stderr)
                        self.assertEqual(stderr, b'')
                    events = list(map(json.loads, (output + remaining).splitlines()))
                    commits = [e for e in events if e['type'] == 'commit' and e['words']]
                    self.assertEqual(bool(commits), not interrupt)
                finally:
                    if child.poll() is None:
                        child.kill()

    @posix
    def test_stream_cli_closed_stdout(self):
        with patch.object(_models, 'user_cache_path', return_value=self.cache):
            recognizer = _models._cached('ar', False)
            vad = _models._cached('silero_vad', False)
        command = [str(Path(sys.executable).with_name('tinyasr')), 'stream', '--model', str(recognizer),
                   '--vad', str(vad), '--offline']
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, 'wb') as stdout:
            child = subprocess.run(command, input=fixture_pcm(), stdout=stdout, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(child.returncode, 1, child.stderr)
        self.assertEqual(child.stderr.splitlines(), [b'tinyasr: [Errno 32] Broken pipe'])

    def run_stream_subprocess(self, script):
        with patch.object(_models, 'user_cache_path', return_value=self.cache):
            recognizer = _models._cached('ar', False)
            vad = _models._cached('silero_vad', False)
        command = [sys.executable, '-c', script, str(FIXTURE), str(recognizer), str(vad)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(sys.platform == 'linux', 'fork regression runs on Linux')
    def test_stream_rejects_use_after_fork(self):
        self.run_stream_subprocess('''
import os
import signal
import sys
from tinyasr import Model

model = Model(sys.argv[2], vad=sys.argv[3], offline=True)
stream = model.stream()
stream.push(bytes(640))
pid = os.fork()
if pid == 0:
    signal.alarm(3)
    for call in (lambda: stream.push(bytes(640)), stream.finish, stream.close):
        try:
            call()
        except RuntimeError as exc:
            assert 'inherited from another process' in str(exc), exc
        else:
            raise AssertionError('inherited stream was not rejected')
    del call, stream  # Destruction must not touch the inherited worker either.
    sys.exit(0)

assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
stream.push(bytes(640))
stream.close()
''')

    @posix
    def test_interrupt_stream_finish(self):
        self.run_stream_subprocess('''
import signal
import sys
from array import array
from pathlib import Path
from tinyasr import Model, _audio

samples = array('f')
samples.frombytes(b''.join(_audio.chunks(Path(sys.argv[1]))))
pcm = array('h', (max(-32768, min(32767, round(x * 32768))) for x in samples))
if sys.byteorder == 'big':
    pcm.byteswap()
raw = pcm.tobytes()

model = Model(sys.argv[2], vad=sys.argv[3], offline=True)
with model.stream() as stream:
    for i in range(0, len(raw), 5120):
        stream.push(raw[i:i + 5120])

    def interrupt(*_):
        # The callback must run while finish still has the native stream borrowed.
        try:
            stream.push(b'')
        except RuntimeError as exc:
            assert 'borrowed' in str(exc), exc
        else:
            raise AssertionError('finish was not in progress when the signal ran')
        raise KeyboardInterrupt

    signal.signal(signal.SIGALRM, interrupt)
    signal.setitimer(signal.ITIMER_REAL, 0.001)
    try:
        stream.finish()
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError('finish was not interrupted')
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)

    assert stream.finish() == ()
    try:
        stream.push(bytes(2))
    except RuntimeError as exc:
        assert 'closed' in str(exc), exc
    else:
        raise AssertionError('interrupted stream remained open')
''')
