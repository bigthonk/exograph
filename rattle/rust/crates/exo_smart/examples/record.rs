//! Records a session against `gen/server.py`, for `gen/record.sh`: opens the repository
//! (through a redirect), lists its refs, fetches everything, then fetches the main branch
//! with its parent as a have. Prints each connection's bytes in both directions as hex,
//! and what the client made of them. Cargo only (it opens sockets).
//!
//! Usage: record <url> <have>

use exo_smart::{Connector, FetchError, Remote, Url};
use std::cell::RefCell;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::rc::Rc;

type Log = Rc<RefCell<Vec<(Vec<u8>, Vec<u8>)>>>;

/// A connection that adds what went each way to the log when it is dropped.
struct Recorder {
    inner: TcpStream,
    sent: Vec<u8>,
    got: Vec<u8>,
    log: Log,
}

impl Read for Recorder {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = self.inner.read(buf)?;
        self.got.extend_from_slice(&buf[..n]);
        Ok(n)
    }
}

impl Write for Recorder {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let n = self.inner.write(buf)?;
        self.sent.extend_from_slice(&buf[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

impl Drop for Recorder {
    fn drop(&mut self) {
        // Whatever the client did not read is part of the response too.
        let _ = self.inner.read_to_end(&mut self.got);
        self.log.borrow_mut().push((
            std::mem::take(&mut self.sent),
            std::mem::take(&mut self.got),
        ));
    }
}

struct Recording {
    log: Log,
}

impl Connector for Recording {
    type Stream = Recorder;
    fn connect(&mut self, url: &Url) -> Result<Recorder, FetchError> {
        let inner = TcpStream::connect((url.host.as_str(), url.port)).map_err(FetchError::Io)?;
        Ok(Recorder {
            inner,
            sent: Vec::new(),
            got: Vec::new(),
            log: self.log.clone(),
        })
    }
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let log: Log = Rc::new(RefCell::new(Vec::new()));
    let mut remote = Remote::open(Recording { log: log.clone() }, &args[1]).expect("open");
    println!("URL {}", remote.url().display());
    let refs = remote
        .ls_refs(&["refs/heads/", "refs/tags/", "refs/notes/"])
        .expect("ls-refs");
    let mut wants: Vec<String> = Vec::new();
    let mut main = String::new();
    for r in &refs {
        println!(
            "REF {} {} {} {}",
            r.name,
            r.oid.as_deref().unwrap_or("-"),
            r.symref_target.as_deref().unwrap_or("-"),
            r.peeled.as_deref().unwrap_or("-")
        );
        if let Some(oid) = &r.oid {
            if !wants.contains(oid) {
                wants.push(oid.clone());
            }
            if r.name == "refs/heads/main" {
                main = oid.clone();
            }
        }
    }
    let mut pack = Vec::new();
    remote
        .fetch(&wants, &[], &mut pack, 1 << 20)
        .expect("fetch");
    println!("PACK {}", hex(&pack));
    let mut thin = Vec::new();
    remote
        .fetch(&[main], &[args[2].clone()], &mut thin, 1 << 20)
        .expect("fetch with a have");
    println!("THIN {}", hex(&thin));
    drop(remote);
    for (sent, got) in log.borrow().iter() {
        println!("EXCHANGE {} {}", hex(sent), hex(got));
    }
}
