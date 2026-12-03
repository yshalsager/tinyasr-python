"""Local-file speech recognition with TinyASR."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import _audio, _models
from ._native import NativeModel

__all__ = ['Model', 'Piece', 'Result', 'Word']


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


class Model:
    """Load a recognizer and VAD once for reuse across local audio files."""

    def __init__(
        self, model: str | Path, *, vad: str | Path | None = None, offline: bool = False, threads: int = 1,
    ) -> None:
        if not isinstance(threads, int) or not 1 <= threads <= 64:
            raise ValueError('threads must be an integer from 1 to 64')
        asr_data, vad_data = _models.load(model, vad, offline)
        self._native = NativeModel(asr_data, vad_data, threads)

    @property
    def languages(self) -> tuple[str, ...]:
        return tuple(self._native.languages())

    def transcribe(self, path: str | Path, *, language: str | Sequence[str] | None = None) -> Result:
        """Decode a local recording; timestamps are in seconds from its start."""
        languages = [language] if isinstance(language, str) else list(language or ())
        allowed = {code.lower() for code in self.languages}
        for code in languages:
            if code.lower() not in allowed:
                raise ValueError(f'unsupported language {code!r}; model languages: {", ".join(self.languages)}')
        pcm = _audio.decode(Path(path))
        return Result(tuple(
            Piece(code, tuple(Word(*word) for word in words))
            for code, words in self._native.transcribe(pcm, languages)
        ))
