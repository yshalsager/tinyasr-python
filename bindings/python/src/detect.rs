use std::sync::Arc;

use pyo3::{exceptions::PyValueError, prelude::*};
use tinyasr::{Event, Models, Options, SAMPLE_RATE, Session, lid};

const SECOND: usize = SAMPLE_RATE as usize;
/// Live audio held before the first try; a second more before each next one.
const LIVE_FIRST: usize = 2 * SECOND;
/// Until this much is held, only an answer with this probability counts.
const LIVE_SURE: usize = 5 * SECOND;
const LIVE_CONFIDENCE: f32 = 0.8;
/// Without speech by then, the first language is used.
const LIVE_LIMIT: usize = 30 * SECOND;

/// The tinylid model, hearing only the speech in the audio.
#[pyclass(frozen)]
pub(crate) struct NativeDetector(Arc<lid::Model>);

#[pymethods]
impl NativeDetector {
    #[new]
    fn new(py: Python<'_>, lid: &[u8], vad: &[u8], threads: usize) -> PyResult<Self> {
        py.detach(|| {
            let mut model = lid::Model::from_bytes(lid).map_err(PyValueError::new_err)?;
            model.set_vad(vad).map_err(PyValueError::new_err)?;
            model.set_threads(threads);
            Ok(Self(Arc::new(model)))
        })
    }
}

/// The languages a recognition may use, and what chooses among them. Without a detector it is the first.
pub(crate) struct Languages {
    codes: Vec<String>,
    detector: Option<Arc<lid::Model>>,
}

impl Languages {
    pub(crate) fn new(codes: Vec<String>, detector: Option<&NativeDetector>) -> PyResult<Self> {
        if codes.is_empty() {
            return Err(PyValueError::new_err("no language given"));
        }
        Ok(Self { codes, detector: detector.map(|d| Arc::clone(&d.0)) })
    }

    pub(crate) fn first(&self) -> &str {
        &self.codes[0]
    }

    pub(crate) fn detects(&self) -> bool {
        self.detector.is_some()
    }

    /// The likeliest language and its probability; `None` without speech.
    pub(crate) fn detect(&self, held: &Held) -> Option<(String, f32)> {
        let codes: Vec<_> = self.codes.iter().map(String::as_str).collect();
        self.detector.as_ref()?.detect(&held.chunks.concat(), &codes)
    }
}

/// Audio waiting for its language, in the chunks it came in: the engine's output depends on them.
#[derive(Default)]
pub(crate) struct Held {
    pub(crate) chunks: Vec<Vec<f32>>,
    pub(crate) samples: usize,
}

impl Held {
    pub(crate) fn push(&mut self, chunk: Vec<f32>) {
        self.samples += chunk.len();
        self.chunks.push(chunk);
    }
}

/// A live session that holds its audio until the language is known.
pub(crate) struct LiveSession<'m> {
    model: &'m Models,
    languages: Languages,
    session: Option<Session<'m>>,
    held: Held,
    next_try: usize,
}

/// The language, once, when detection settles it; then the session's events.
pub(crate) type LiveEvents = (Option<String>, Vec<Event>);

impl<'m> LiveSession<'m> {
    pub(crate) fn new(model: &'m Models, languages: Languages) -> Self {
        let next_try = if languages.detects() { LIVE_FIRST } else { 0 };
        Self { model, languages, session: None, held: Held::default(), next_try }
    }

    pub(crate) fn push(&mut self, audio: Vec<f32>) -> Result<LiveEvents, String> {
        if let Some(session) = &mut self.session {
            return Ok((None, session.push(&audio)));
        }
        self.held.push(audio);
        if self.held.samples < self.next_try {
            return Ok((None, vec![]));
        }
        self.next_try = self.held.samples + SECOND;
        let language = match self.languages.detect(&self.held) {
            Some((code, p)) if p >= LIVE_CONFIDENCE || self.held.samples >= LIVE_SURE => code,
            None if !self.languages.detects() || self.held.samples >= LIVE_LIMIT => self.languages.first().to_owned(),
            _ => return Ok((None, vec![])),
        };
        self.start(&language)
    }

    pub(crate) fn finish(&mut self) -> Result<LiveEvents, String> {
        let (mut language, mut events) = (None, vec![]);
        if self.session.is_none() {
            let code = self.languages.detect(&self.held).map(|(code, _)| code);
            (language, events) = self.start(&code.unwrap_or_else(|| self.languages.first().to_owned()))?;
        }
        if let Some(session) = &mut self.session {
            events.extend(session.finish());
        }
        Ok((language, events))
    }

    fn start(&mut self, language: &str) -> Result<LiveEvents, String> {
        let mut session = Session::new(self.model, language, Options::default())?;
        let language = self.languages.detects().then(|| session.lang().to_owned());
        let events = std::mem::take(&mut self.held).chunks.iter().flat_map(|chunk| session.push(chunk)).collect();
        self.session = Some(session);
        Ok((language, events))
    }
}
