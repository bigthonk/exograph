//! Records a clone or a fetch against `exo_smart`'s `gen/server.py`, for
//! `gen/record.sh`: runs it into the mirror given and prints each connection's bytes in
//! both directions as hex. Cargo only (it opens sockets).
//!
//! Usage: record clone|fetch <url> <mirror directory>

use exo_fetch::{Options, ensure, fetch};
use exo_smart::{Connector, FetchError, Url};
use std::cell::RefCell;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::Path;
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
    let connector = Recording { log: log.clone() };
    let mirror = Path::new(&args[3]);
    if args[1] == "clone" {
        assert!(ensure(mirror, &args[2], connector, &[], &Options::DEFAULT).expect("clone"));
    } else {
        fetch(mirror, &args[2], connector, &[], &Options::DEFAULT).expect("fetch");
    }
    for (sent, got) in log.borrow().iter() {
        println!("EXCHANGE {} {}", hex(sent), hex(got));
    }
}
