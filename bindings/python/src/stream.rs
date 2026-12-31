use std::{
    process,
    sync::{Arc, mpsc},
    thread,
    time::Duration,
};

use pyo3::{
    exceptions::{PyOSError, PyRuntimeError, PyValueError},
    prelude::*,
};
use tinyasr::{Event, Models, SAMPLE_RATE};

use crate::{
    Words,
    detect::{Languages, LiveEvents, LiveSession},
    into_words,
};

pyo3::create_exception!(tinyasr, StreamLimitError, PyValueError);

const MAX_PUSH_SAMPLES: usize = SAMPLE_RATE as usize;
// shortcut: the upstream core can retain silence until the next commit; cap preview sessions until it is fixed.
pub(crate) const MAX_SESSION_SAMPLES: usize = 5 * 60 * MAX_PUSH_SAMPLES;
const SIGNAL_POLL: Duration = Duration::from_millis(20);

enum Command {
    Push(Vec<f32>),
    Finish,
}

type Request = (Command, mpsc::SyncSender<Result<LiveEvents, String>>);
type Update = (&'static str, Words, Words, Option<String>);

struct Worker {
    tx: mpsc::SyncSender<Request>,
    thread: thread::JoinHandle<()>,
}

#[pyclass]
pub(crate) struct NativeStream {
    worker: Option<Worker>,
    samples: usize,
    pid: u32,
}

impl Drop for NativeStream {
    fn drop(&mut self) {
        if process::id() != self.pid
            && let Some(worker) = self.worker.take()
        {
            // A fork can copy a locked channel without its worker. Let the OS reclaim it in the child.
            std::mem::forget(worker);
        }
    }
}

impl NativeStream {
    pub(crate) fn start(model: Arc<Models>, languages: Languages) -> PyResult<Self> {
        let (tx, rx) = mpsc::sync_channel::<Request>(0);
        let thread = thread::Builder::new()
            .name("tinyasr-stream".into())
            .spawn(move || {
                // The pinned Session borrows the model and cannot move between threads.
                let mut session = LiveSession::new(&model, languages);
                while let Ok((command, reply)) = rx.recv() {
                    let events = match command {
                        Command::Push(samples) => session.push(samples),
                        Command::Finish => {
                            let _ = reply.send(session.finish());
                            break;
                        }
                    };
                    if reply.send(events).is_err() {
                        break;
                    }
                }
            })
            .map_err(|e| PyOSError::new_err(format!("could not start TinyASR stream: {e}")))?;
        Ok(Self {
            worker: Some(Worker { tx, thread }),
            samples: 0,
            pid: process::id(),
        })
    }

    fn check_process(&self) -> PyResult<()> {
        if process::id() != self.pid {
            return Err(PyRuntimeError::new_err(
                "cannot use a stream inherited from another process; create a new model and stream in the child",
            ));
        }
        Ok(())
    }

    fn request(&mut self, py: Python<'_>, command: Command) -> PyResult<Vec<Update>> {
        let worker = self
            .worker
            .as_ref()
            .ok_or_else(|| PyRuntimeError::new_err("stream is closed"))?;
        let failed = || PyRuntimeError::new_err("TinyASR stream worker stopped unexpectedly");
        let result = (|| {
            py.check_signals()?;
            // One reply slot lets the worker exit even if Python stops waiting for it.
            let (reply, mut response) = mpsc::sync_channel(1);
            let tx = &worker.tx;
            py.detach(move || tx.send((command, reply)))
                .map_err(|_| failed())?;
            loop {
                let rx = &mut response;
                let status = py.detach(move || rx.recv_timeout(SIGNAL_POLL));
                py.check_signals()?;
                match status {
                    Ok(events) => return events.map_err(PyValueError::new_err),
                    Err(mpsc::RecvTimeoutError::Timeout) => continue,
                    Err(mpsc::RecvTimeoutError::Disconnected) => return Err(failed()),
                }
            }
        })();
        if result.is_err() {
            // Do not join an interrupted inference; dropping the channels lets it exit afterward.
            self.worker = None;
        }
        let (language, events) = result?;
        let language = language.map(|code| ("language", vec![], vec![], Some(code)));
        Ok(language
            .into_iter()
            .chain(events.into_iter().filter_map(|event| match event {
                Event::Commit(words) => Some(("commit", into_words(words), vec![], None)),
                Event::Partial { open, tail } => {
                    Some(("partial", into_words(open), into_words(tail), None))
                }
                // Only emitted with a tinypar paragraph model, which this binding never loads.
                Event::Eou { .. } | Event::Replace(_) => None,
            }))
            .collect())
    }
}

#[pymethods]
impl NativeStream {
    fn push(&mut self, py: Python<'_>, pcm: &[u8]) -> PyResult<Vec<Update>> {
        self.check_process()?;
        if self.worker.is_none() {
            return Err(PyRuntimeError::new_err("stream is closed"));
        }
        if !pcm.len().is_multiple_of(2) {
            return Err(PyValueError::new_err(
                "PCM must contain complete 16-bit samples",
            ));
        }
        let count = pcm.len() / 2;
        if count > MAX_PUSH_SAMPLES {
            return Err(PyValueError::new_err(
                "stream chunk exceeds 1 second of audio",
            ));
        }
        if self.samples + count > MAX_SESSION_SAMPLES {
            return Err(StreamLimitError::new_err(
                "stream exceeds the 5-minute preview limit",
            ));
        }
        if count == 0 {
            return Ok(vec![]);
        }
        let audio = pcm
            .chunks_exact(2)
            .map(|b| f32::from(i16::from_le_bytes([b[0], b[1]])) / 32768.0)
            .collect();
        let events = self.request(py, Command::Push(audio))?;
        self.samples += count;
        Ok(events)
    }

    fn finish(&mut self, py: Python<'_>) -> PyResult<Vec<Update>> {
        self.check_process()?;
        if self.worker.is_none() {
            return Ok(vec![]);
        }
        let events = self.request(py, Command::Finish)?;
        self.close(py)?;
        Ok(events)
    }

    fn close(&mut self, py: Python<'_>) -> PyResult<()> {
        self.check_process()?;
        if let Some(Worker { tx, thread }) = self.worker.take() {
            drop(tx);
            py.detach(move || thread.join())
                .map_err(|_| PyRuntimeError::new_err("TinyASR stream worker panicked"))?;
        }
        Ok(())
    }
}
