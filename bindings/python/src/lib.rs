#![forbid(unsafe_code)]

mod stream;

use std::sync::Arc;

use pyo3::{exceptions::PyValueError, prelude::*};
use stream::{MAX_SESSION_SAMPLES, NativeStream, StreamLimitError};
use tinyasr::{DEFAULT_BEAM, Files, Models, Transcription, Word};

type Words = Vec<(String, f32, f32, bool)>;
type Piece = (String, Words);

fn into_words(words: Vec<Word>) -> Words {
    words
        .into_iter()
        .map(|w| (w.text, w.start, w.end, w.join))
        .collect()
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

    fn stream(&self, languages: Vec<String>) -> PyResult<NativeStream> {
        NativeStream::start(Arc::clone(&self.0), languages)
    }

    fn transcribe(
        &self,
        py: Python<'_>,
        pcm: &[u8],
        languages: Vec<String>,
    ) -> PyResult<Vec<Piece>> {
        let mut transcription = py.detach(|| {
            let audio: Vec<_> = pcm
                .chunks_exact(4)
                .map(|b| f32::from_ne_bytes([b[0], b[1], b[2], b[3]]))
                .collect();
            let languages: Vec<_> = languages.iter().map(String::as_str).collect();
            Transcription::new(&self.0, &audio, &languages, DEFAULT_BEAM)
        });
        py.check_signals()?;
        let mut pieces = Vec::new();
        loop {
            let words = py.detach(|| transcription.next());
            py.check_signals()?;
            let Some(words) = words else { break };
            pieces.push((transcription.lang().to_owned(), into_words(words)));
        }
        Ok(pieces)
    }
}

#[pymodule(gil_used = true)]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<NativeModel>()?;
    m.add_class::<NativeStream>()?;
    m.add("_STREAM_MAX_BYTES", MAX_SESSION_SAMPLES * 2)?;
    m.add("StreamLimitError", m.py().get_type::<StreamLimitError>())
}
