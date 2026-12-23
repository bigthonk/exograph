//! HTTP by hand: a client that sees every header, and a server that hands requests to
//! `git http-backend`, so that `sync` has a remote to clone from.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub struct Answer {
    pub status: String,
    /// Lower-case names, in the order received.
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

/// Sends one request on a connection of its own. With `until`, the answer is a stream
/// that stays open: it is read to the end of the event that holds that text, and what
/// came with it but after it is dropped.
pub fn request(port: u16, head: &str, body: &str, until: Option<&str>) -> std::io::Result<Answer> {
    let mut stream = Timed {
        stream: TcpStream::connect(("127.0.0.1", port))?,
        until: Instant::now() + Duration::from_secs(60),
    };
    // In one write: what a server says when it refuses by the head alone can hang on
    // whether the body is there yet. It may also close before all of it is sent.
    let _ = stream.write_all(format!("{head}{body}").as_bytes());
    let mut reader = BufReader::new(stream);
    let mut status = String::new();
    reader.read_line(&mut status)?;
    let status = status
        .strip_suffix("\r\n")
        .ok_or_else(|| std::io::Error::other(format!("no status line: {status:?}")))?
        .to_string();
    let headers = read_headers(&mut reader)?;
    let find = |name: &str| {
        headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.as_str())
    };
    let lengths = |(name, _): &&(String, String)| {
        matches!(name.as_str(), "transfer-encoding" | "content-length")
    };
    if headers.iter().filter(lengths).count() > 1 {
        return Err(std::io::Error::other("more than one header for the length"));
    }
    let length = match find("content-length") {
        Some(v) if !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) => {
            Some(v.parse().map_err(std::io::Error::other)?)
        }
        Some(v) => return Err(std::io::Error::other(format!("no length: {v:?}"))),
        None => None,
    };
    let chunked = match find("transfer-encoding") {
        Some("chunked") => true,
        Some(v) => return Err(std::io::Error::other(format!("no such encoding: {v:?}"))),
        None => false,
    };
    let mut answer = Vec::new();
    // Where the event that `until` waits for ends.
    let end = |answer: &[u8]| {
        let text = String::from_utf8_lossy(answer);
        let from = text.find(until?)?;
        Some(from + text[from..].find("\n\n")? + 2)
    };
    if head.starts_with("HEAD ") {
        // Its content-length is that of a body that is not sent.
    } else if chunked {
        loop {
            let mut size = String::new();
            reader.read_line(&mut size)?;
            let digits = size
                .strip_suffix("\r\n")
                .filter(|digits| digits.bytes().all(|b| b.is_ascii_hexdigit()))
                .ok_or_else(|| std::io::Error::other(format!("no size: {size:?}")))?;
            let size = usize::from_str_radix(digits, 16).map_err(std::io::Error::other)?;
            let mut chunk = vec![0; size + 2];
            reader.read_exact(&mut chunk)?;
            if !chunk.ends_with(b"\r\n") {
                return Err(std::io::Error::other("a chunk that does not end in CRLF"));
            }
            answer.extend_from_slice(&chunk[..size]);
            if let Some(end) = end(&answer) {
                answer.truncate(end);
                break;
            }
            if size == 0 {
                break;
            }
        }
    } else if let Some(length) = length {
        answer.resize(length, 0);
        reader.read_exact(&mut answer)?;
    } else {
        reader.read_to_end(&mut answer)?;
    }
    Ok(Answer {
        status,
        headers,
        body: answer,
    })
}

/// A connection with one deadline for all that is done on it: a server that keeps saying
/// something, but not what is waited for, does not hold up the suite.
struct Timed {
    stream: TcpStream,
    until: Instant,
}

impl Timed {
    fn left(&self) -> std::io::Result<Option<Duration>> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(std::io::ErrorKind::TimedOut.into());
        }
        Ok(Some(left))
    }
}

impl Read for Timed {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        self.stream.set_read_timeout(self.left()?)?;
        self.stream.read(buffer)
    }
}

impl Write for Timed {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.stream.set_write_timeout(self.left()?)?;
        self.stream.write(bytes)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.stream.flush()
    }
}

fn read_headers(reader: &mut impl BufRead) -> std::io::Result<Vec<(String, String)>> {
    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        reader.read_line(&mut line)?;
        if line == "\r\n" {
            return Ok(headers);
        }
        let Some((name, value)) = line.strip_suffix("\r\n").and_then(|l| l.split_once(':')) else {
            return Err(std::io::Error::other(format!("no header: {line:?}")));
        };
        headers.push((
            name.to_ascii_lowercase(),
            value.trim_matches([' ', '\t']).to_string(),
        ));
    }
}

/// git with nothing of the caller's environment but `PATH`: no other repository, and
/// nobody's configuration.
pub fn quiet_git() -> Command {
    let mut git = Command::new("git");
    git.env_clear()
        .envs(std::env::var_os("PATH").map(|path| ("PATH", path)))
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1");
    git
}

/// Serves the bare repositories under `dir`, read only, until the process ends; the
/// port. Those under `private/` are for `dan` with the password `sesame`.
pub fn serve_git(dir: &Path) -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind a port for git");
    let port = listener.local_addr().expect("the port").port();
    let dir = dir.to_path_buf();
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let dir = dir.clone();
            std::thread::spawn(move || {
                let _ = answer_git(stream, &dir);
            });
        }
    });
    port
}

fn answer_git(stream: TcpStream, dir: &Path) -> std::io::Result<()> {
    let mut reader = BufReader::new(stream.try_clone()?);
    let mut line = String::new();
    reader.read_line(&mut line)?;
    let headers = read_headers(&mut reader)?;
    let find = |name: &str| {
        headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.as_str())
            .unwrap_or("")
    };
    let mut words = line.split(' ');
    let (method, target) = (words.next().unwrap_or(""), words.next().unwrap_or(""));
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let mut body = vec![0; find("content-length").parse().unwrap_or(0)];
    reader.read_exact(&mut body)?;
    let mut stream = stream;
    if path.starts_with("/private/") && find("authorization") != "Basic ZGFuOnNlc2FtZQ==" {
        let refusal = "HTTP/1.1 401 Unauthorized\r\nwww-authenticate: Basic realm=\"git\"\r\ncontent-length: 0\r\nconnection: close\r\n\r\n";
        return stream.write_all(refusal.as_bytes());
    }
    let mut child = quiet_git()
        .arg("http-backend")
        .env("GIT_PROJECT_ROOT", dir)
        .env("GIT_HTTP_EXPORT_ALL", "1")
        .env("REQUEST_METHOD", method)
        .env("PATH_INFO", path)
        .env("QUERY_STRING", query)
        .env("CONTENT_TYPE", find("content-type"))
        .env("CONTENT_LENGTH", body.len().to_string())
        .env("HTTP_CONTENT_ENCODING", find("content-encoding"))
        .env("GIT_PROTOCOL", find("git-protocol"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let mut stdin = child.stdin.take().expect("piped");
    let writer = std::thread::spawn(move || {
        let _ = stdin.write_all(&body);
    });
    let output = child.wait_with_output()?;
    let _ = writer.join();
    let mut answer = BufReader::new(output.stdout.as_slice());
    let headers = read_headers(&mut answer)?;
    let mut rest = Vec::new();
    answer.read_to_end(&mut rest)?;
    let status = headers
        .iter()
        .find(|(n, _)| n == "status")
        .map(|(_, v)| v.as_str())
        .unwrap_or("200 OK");
    let mut out = format!(
        "HTTP/1.1 {status}\r\nconnection: close\r\ncontent-length: {}\r\n",
        rest.len()
    );
    for (name, value) in headers.iter().filter(|(n, _)| n != "status") {
        out.push_str(&format!("{name}: {value}\r\n"));
    }
    out.push_str("\r\n");
    stream.write_all(out.as_bytes())?;
    stream.write_all(&rest)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The body of an answer sent as it is given here, if it is taken.
    fn taken(answer: &'static str) -> Option<String> {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("the port").port();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept");
            let _ = stream.read(&mut [0; 1024]);
            let _ = stream.write_all(answer.as_bytes());
        });
        let answer = request(port, "GET / HTTP/1.1\r\n\r\n", "", None);
        server.join().expect("the server");
        Some(String::from_utf8(answer.ok()?.body).expect("text"))
    }

    #[test]
    fn an_answer_is_taken_only_when_its_framing_is_right() {
        for right in [
            "HTTP/1.1 200 OK\r\ncontent-length: 4\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n4\r\ntest\r\n0\r\n\r\n",
        ] {
            assert_eq!(taken(right).as_deref(), Some("test"), "{right:?}");
        }
        for wrong in [
            "HTTP/1.1 200 OK\ncontent-length: 4\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4\r\n\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4\r\ncontent-length: 0\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4, 0\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: +4\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length:\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4\r\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\r\n\r\n4\r\ntest\r\n0\r\n\r\n",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n+4\r\ntest\r\n0\r\n\r\n",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: gzip\r\n\r\ntest",
            "HTTP/1.1 200 OK\r\ncontent-length: 4\r\ntransfer-encoding: chunked\r\n\r\n4\r\ntest\r\n0\r\n\r\n",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n4\ntest\r\n0\r\n\r\n",
            "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n4\r\ntestXX0\r\n\r\n",
        ] {
            assert_eq!(taken(wrong), None, "{wrong:?}");
        }
    }
}
