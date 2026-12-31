#![forbid(unsafe_code)]

mod detect;
mod stream;

use std::sync::Arc;

use detect::{Held, Languages, NativeDetector};
use pyo3::{exceptions::PyValueError, prelude::*};
use stream::{MAX_SESSION_SAMPLES, NativeStream, StreamLimitError};
use tinyasr::{DEFAULT_BEAM, Files, Models, SAMPLE_RATE, Transcription, Word};

type Words = Vec<(String, f32, f32, bool)>;
type Piece = (String, Words);

// shortcut: only a file's first minute decides its language, listen further if long intros without speech matter.
const DETECT_SAMPLES: usize = 60 * SAMPLE_RATE as usize;

fn into_words(words: Vec<Word>) -> Words {
    words
        .into_iter()
        .map(|w| (w.text, w.start, w.end, w.join))
        .collect()
}

fn samples(pcm: &[u8]) -> PyResult<Vec<f32>> {
    if !pcm.len().is_multiple_of(4) {
        return Err(PyValueError::new_err("PCM must contain complete 32-bit samples"));
    }
    Ok(pcm.chunks_exact(4).map(|b| f32::from_ne_bytes([b[0], b[1], b[2], b[3]])).collect())
}

#[pyclass(frozen)]
struct NativeModel(Arc<Models>);

#[pymethods]
impl NativeModel {
    #[new]
    fn new(py: Python<'_>, asr: &[u8], vad: &[u8], threads: usize) -> PyResult<Self> {
        py.detach(|| {
            let mut model = Models::load(Files { asr, vad }).map_err(PyValueError::new_err)?;
            model.set_threads(threads);
            Ok(Self(Arc::new(model)))
        })
    }

    fn languages(&self) -> Vec<&str> {
        self.0.langs()
    }

    /// With a detector, it chooses among `languages`; without, the first is used.
    fn stream(&self, languages: Vec<String>, detector: Option<&NativeDetector>) -> PyResult<NativeStream> {
        NativeStream::start(Arc::clone(&self.0), Languages::new(languages, detector)?)
    }

    /// `chunks` yields native-endian f32 PCM bytes; the engine keeps only a bounded window of them.
    fn transcribe(
        &self,
        py: Python<'_>,
        chunks: &Bound<'_, PyAny>,
        languages: Vec<String>,
        detector: Option<&NativeDetector>,
    ) -> PyResult<Vec<Piece>> {
        let languages = Languages::new(languages, detector)?;
        let mut chunks = chunks.try_iter()?;
        let mut next = || chunks.next().map(|chunk| samples(chunk?.extract()?));
        let mut held = Held::default();
        while languages.detects() && held.samples < DETECT_SAMPLES {
            let Some(audio) = next() else { break };
            held.push(audio?);
        }
        let detected = py.detach(|| languages.detect(&held));
        let language = detected.as_ref().map_or(languages.first(), |(code, _)| code);
        let mut transcription =
            Transcription::new(&self.0, language, DEFAULT_BEAM).map_err(PyValueError::new_err)?;
        let mut pieces = Vec::new();
        for audio in held.chunks.into_iter().map(Ok).chain(std::iter::from_fn(next)) {
            let audio = audio?;
            py.detach(|| transcription.push(&audio));
            drain(py, &mut transcription, &mut pieces)?;
        }
        py.detach(|| transcription.finish());
        drain(py, &mut transcription, &mut pieces)?;
        Ok(pieces)
    }
}

/// Collects every piece the engine has ready; `next` is `None` while it waits for more audio.
fn drain(py: Python<'_>, transcription: &mut Transcription<'_>, pieces: &mut Vec<Piece>) -> PyResult<()> {
    loop {
        py.check_signals()?;
        let words = py.detach(|| transcription.next());
        let Some(words) = words else { return Ok(()) };
        pieces.push((transcription.lang().to_owned(), into_words(words)));
    }
}

#[pymodule(gil_used = true)]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<NativeModel>()?;
    m.add_class::<NativeDetector>()?;
    m.add_class::<NativeStream>()?;
    m.add("_STREAM_MAX_BYTES", MAX_SESSION_SAMPLES * 2)?;
    m.add("StreamLimitError", m.py().get_type::<StreamLimitError>())
}
