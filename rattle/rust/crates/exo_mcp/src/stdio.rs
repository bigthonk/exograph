//! The stdio transport: one JSON-RPC message a line, as rmcp 3.12.0's line transport
//! reads and writes them (NOTES.md, "Stdio").
//!
//! One thread and no queue: a message is read, handled and answered before the next
//! is read. [`on_line`] is the transport without its IO; [`serve`] adds a reader and
//! two writers, which the tests give as byte buffers.

use std::io::{Read, Write};

use exo_access::Caller;

use crate::jsonrpc::{self, DecodeError, INVALID_REQUEST, Outgoing};
use crate::session::{self, ServerInfo, Session, Tools};

/// The longest line read, its line end included: 16 MiB, as in rmcp. A longer line is
/// dropped whole and the next one is read.
pub const MAX_LINE: usize = 16 * 1024 * 1024;

const BOM: [u8; 3] = [0xEF, 0xBB, 0xBF];
const CHUNK: usize = 64 * 1024;

/// Why [`serve`] returned.
#[derive(Debug)]
pub enum End {
    /// The client closed the input. The ordinary end.
    Closed,
    /// The session could not go on; the text says why. Nothing was written to the
    /// output for the message that caused it.
    Fatal(String),
    /// Reading the input or writing the output failed.
    Io(std::io::Error),
}

/// What one line of input did.
#[derive(Clone, Debug, PartialEq)]
pub struct LineStep {
    pub state: Session,
    /// Lines to write, each without its line end.
    pub out: Vec<String>,
    pub fatal: Option<String>,
}

/// A line without its line end: `\r\n` and `\n` both end one, and a byte order mark
/// may start one.
fn content(line: &[u8]) -> &[u8] {
    let line = line.strip_suffix(b"\n").unwrap_or(line);
    let line = line.strip_suffix(b"\r").unwrap_or(line);
    if line.is_empty() {
        return line;
    }
    line.strip_prefix(BOM.as_slice()).unwrap_or(line)
}

/// Handles one line of input.
///
/// An empty line is skipped. Text that is not JSON is dropped without an answer, since
/// there is no id to answer to. JSON that is not a message is answered with `-32600`
/// and no id, unless it looks like a notification outside MCP, which is dropped.
pub fn on_line<T: Tools>(
    state: Session,
    line: &[u8],
    caller: Option<&Caller>,
    tools: &mut T,
) -> LineStep {
    let line = content(line);
    if line.is_empty() {
        return LineStep {
            state,
            out: Vec::new(),
            fatal: None,
        };
    }
    match jsonrpc::decode(line) {
        Ok(message) => {
            let step = session::handle(state, message, caller, tools);
            let mut out = Vec::with_capacity(step.out.len());
            for message in &step.out {
                out.push(message.to_json());
            }
            LineStep {
                state: step.state,
                out,
                fatal: step.fatal,
            }
        }
        Err(DecodeError::Syntax(_))
        | Err(DecodeError::Shape {
            ignorable: true, ..
        }) => LineStep {
            state,
            out: Vec::new(),
            fatal: None,
        },
        Err(DecodeError::Shape {
            ignorable: false, ..
        })
        | Err(DecodeError::ShapeThenMore) => {
            let refusal = Outgoing::error(None, INVALID_REQUEST, "Invalid request");
            LineStep {
                state,
                out: vec![refusal.to_json()],
                fatal: None,
            }
        }
    }
}

/// What [`LineReader::next`] found.
#[derive(Debug)]
pub enum Line {
    /// A whole line, its `\n` included.
    Whole(Vec<u8>),
    /// A line longer than the limit, already skipped to its end.
    TooLong,
    /// The end of the input. Bytes after the last `\n` are an unfinished message and
    /// are dropped.
    End,
    Failed(std::io::Error),
}

/// Splits a byte stream into lines of at most `max` bytes without ever holding more
/// than `max` bytes of one line.
#[derive(Debug)]
pub struct LineReader<R: Read> {
    input: R,
    max: usize,
    /// Bytes read and not yet given out.
    pending: Vec<u8>,
    /// Where in `pending` the next line starts.
    at: usize,
}

impl<R: Read> LineReader<R> {
    pub fn new(input: R, max: usize) -> LineReader<R> {
        LineReader {
            input,
            max,
            pending: Vec::new(),
            at: 0,
        }
    }

    /// Reads more input. `Ok(false)` at the end of the input.
    fn fill(&mut self) -> Result<bool, std::io::Error> {
        if self.at > 0 {
            self.pending.drain(..self.at.min(self.pending.len()));
            self.at = 0;
        }
        let mut chunk = vec![0u8; CHUNK];
        loop {
            match self.input.read(&mut chunk) {
                Ok(0) => return Ok(false),
                Ok(n) => {
                    self.pending
                        .extend_from_slice(chunk.get(..n).unwrap_or(&[]));
                    return Ok(true);
                }
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(e);
                    }
                }
            }
        }
    }

    /// The next line.
    #[allow(
        clippy::should_implement_trait,
        reason = "the native reader returns Line, including its own EOF case"
    )]
    pub fn next(&mut self) -> Line {
        let mut line: Vec<u8> = Vec::new();
        let mut too_long = false;
        loop {
            let rest = self.pending.get(self.at..).unwrap_or(&[]);
            if rest.is_empty() {
                match self.fill() {
                    Ok(true) => continue,
                    Ok(false) => return Line::End,
                    Err(e) => return Line::Failed(e),
                }
            }
            let newline = rest.iter().position(|b| *b == b'\n');
            let take = match newline {
                Some(index) => index.saturating_add(1),
                None => rest.len(),
            };
            if !too_long {
                if line.len().saturating_add(take) > self.max {
                    too_long = true;
                    line = Vec::new();
                } else {
                    line.extend_from_slice(rest.get(..take).unwrap_or(&[]));
                }
            }
            self.at = self.at.saturating_add(take);
            if newline.is_some() {
                return if too_long {
                    Line::TooLong
                } else {
                    Line::Whole(line)
                };
            }
        }
    }
}

/// Serves one session over a reader and a writer until the input ends.
///
/// Each answer is one line of compact JSON ending in `\n`, flushed before the next
/// line is read. `log` gets one line for each dropped over-long line; the caller adds
/// its own prefix by wrapping the writer.
pub fn serve<R: Read, W: Write, L: Write, T: Tools>(
    input: R,
    output: &mut W,
    log: &mut L,
    server: ServerInfo,
    caller: Option<&Caller>,
    tools: &mut T,
) -> End {
    serve_with(input, output, log, server, caller, tools, MAX_LINE)
}

/// [`serve`] with another line limit.
pub fn serve_with<R: Read, W: Write, L: Write, T: Tools>(
    input: R,
    output: &mut W,
    log: &mut L,
    server: ServerInfo,
    caller: Option<&Caller>,
    tools: &mut T,
    max_line: usize,
) -> End {
    let mut reader = LineReader::new(input, max_line);
    let mut state = Session::new(server);
    loop {
        let line = match reader.next() {
            Line::Whole(line) => line,
            Line::TooLong => {
                let _ = writeln!(
                    log,
                    "an incoming line was longer than {max_line} bytes and was dropped"
                );
                continue;
            }
            Line::End => return End::Closed,
            Line::Failed(e) => return End::Io(e),
        };
        let step = on_line(state, &line, caller, tools);
        state = step.state;
        for message in &step.out {
            let mut bytes = Vec::with_capacity(message.len().saturating_add(1));
            bytes.extend_from_slice(message.as_bytes());
            bytes.push(b'\n');
            if let Err(e) = output.write_all(&bytes) {
                return End::Io(e);
            }
        }
        if !step.out.is_empty()
            && let Err(e) = output.flush()
        {
            return End::Io(e);
        }
        if let Some(why) = step.fatal {
            return End::Fatal(why);
        }
    }
}
