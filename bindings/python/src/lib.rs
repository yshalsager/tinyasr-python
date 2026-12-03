#![forbid(unsafe_code)]

use pyo3::{exceptions::PyValueError, prelude::*};
use tinyasr::{DEFAULT_BEAM, Files, Models, Transcription};

type Piece = (String, Vec<(String, f32, f32, bool)>);

#[pyclass(frozen)]
struct NativeModel(Models);

#[pymethods]
impl NativeModel {
    #[new]
    fn new(py: Python<'_>, asr: &[u8], vad: &[u8], threads: usize) -> PyResult<Self> {
        py.detach(|| {
            let mut model = Models::load(Files { asr, vad }).map_err(PyValueError::new_err)?;
            model.set_threads(threads);
            Ok(Self(model))
        })
    }

    fn languages(&self) -> Vec<&str> {
        self.0.langs()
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
            pieces.push((
                transcription.lang().to_owned(),
                words
                    .into_iter()
                    .map(|w| (w.text, w.start, w.end, w.join))
                    .collect(),
            ));
        }
        Ok(pieces)
    }
}

#[pymodule(gil_used = true)]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<NativeModel>()
}
