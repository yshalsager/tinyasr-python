"""Local speech recognition with TinyASR."""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Self

from . import _audio, _models
from ._native import NativeDetector, NativeModel, NativeStream, StreamLimitError

__all__ = ['Commit', 'Language', 'Model', 'Partial', 'Piece', 'Result', 'Stream', 'StreamLimitError', 'Word']


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start: float
    end: float
    join: bool


@dataclass(frozen=True, slots=True)
class Piece:
    language: str
    words: tuple[Word, ...]


@dataclass(frozen=True, slots=True)
class Result:
    pieces: tuple[Piece, ...]

    @property
    def words(self) -> tuple[Word, ...]:
        return tuple(word for piece in self.pieces for word in piece.words)

    @property
    def text(self) -> str:
        return ''.join((' ' if i and not word.join else '') + word.text for i, word in enumerate(self.words))


@dataclass(frozen=True, slots=True)
class Partial:
    """Replace the uncommitted draft with these words."""

    open: tuple[Word, ...]
    tail: tuple[Word, ...]


@dataclass(frozen=True, slots=True)
class Commit:
    """Append these final words and clear the previous draft."""

    words: tuple[Word, ...]


@dataclass(frozen=True, slots=True)
class Language:
    """The detected language, sent once. Not sent when there was nothing to detect."""

    code: str


class Stream:
    """A recording created by Model.stream(). Use from one caller at a time."""

    def __init__(self, native: NativeStream) -> None:
        self._native = native

    @staticmethod
    def _events(updates) -> tuple[Partial | Commit | Language, ...]:
        events = []
        for kind, words, tail, code in updates:
            if kind == 'language':
                events.append(Language(code))
            elif kind == 'commit':
                events.append(Commit(tuple(Word(*word) for word in words)))
            else:
                events.append(Partial(tuple(Word(*word) for word in words), tuple(Word(*word) for word in tail)))
        return tuple(events)

    def push(self, pcm: bytes) -> tuple[Partial | Commit | Language, ...]:
        """Accept up to one second of raw 16 kHz mono signed 16-bit little-endian PCM."""
        if not isinstance(pcm, bytes):
            raise TypeError('PCM must be bytes')
        return self._events(self._native.push(pcm))

    def finish(self) -> tuple[Partial | Commit | Language, ...]:
        """Flush final events and close the stream. Subsequent calls return no events."""
        return self._events(self._native.finish())

    def close(self) -> None:
        """Cancel the recording without flushing."""
        self._native.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class Model:
    """Load a recognizer and VAD once for reuse across files and live sessions."""

    def __init__(
        self, model: str | Path, *, vad: str | Path | None = None, offline: bool = False, threads: int = 1,
    ) -> None:
        if not isinstance(threads, int) or not 1 <= threads <= 64:
            raise ValueError('threads must be an integer from 1 to 64')
        asr_data, vad_data = _models.load(model, vad, offline)
        self._native = NativeModel(asr_data, vad_data, threads)
        self._vad, self._offline, self._threads = vad_data, offline, threads

    @property
    def languages(self) -> tuple[str, ...]:
        return tuple(self._native.languages())

    @cached_property
    def _detector(self) -> NativeDetector:
        return NativeDetector(_models.load_detector(self._offline), self._vad, self._threads)

    def _languages(self, language: str | Sequence[str] | None) -> tuple[list[str], NativeDetector | None]:
        """The languages to choose from, and the detector if there is a choice it can hear."""
        languages = [language] if isinstance(language, str) else list(language or self.languages)
        allowed = {code.lower() for code in self.languages}
        for code in languages:
            if code.lower() not in allowed:
                raise ValueError(f'unsupported language {code!r}; model languages: {", ".join(self.languages)}')
        # Variants of one language sound the same to the detector, except the two Kurdish ones.
        bases = {code.lower().split('-')[0] for code in languages}
        choice = len(bases) > 1 or (bases == {'ku'} and len(languages) > 1)
        return languages, self._detector if choice else None

    def stream(self, *, language: str | Sequence[str] | None = None) -> Stream:
        """Start a live preview session accepting at most five minutes of audio.

        With several languages, events start once the first seconds of speech have decided which one is spoken.
        """
        return Stream(self._native.stream(*self._languages(language)))

    def transcribe(self, path: str | Path, *, language: str | Sequence[str] | None = None) -> Result:
        """Decode a local recording; timestamps are in seconds from its start.

        The recording is recognized in one language. With several, its first minute decides which.
        """
        languages, detector = self._languages(language)
        return Result(tuple(
            Piece(code, tuple(Word(*word) for word in words))
            for code, words in self._native.transcribe(_audio.chunks(Path(path)), languages, detector)
        ))
