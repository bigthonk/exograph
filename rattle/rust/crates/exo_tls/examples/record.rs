//! Records a handshake against a test server, for `gen/record.sh`: connects with fixed
//! randomness and time, sends an HTTP/1.0 request, reads the response to close_notify,
//! and prints both directions as hex. A refused handshake prints what was exchanged up
//! to the refusal and the error. Cargo only (it opens a socket and reads files).
//!
//! Usage: record <host:port> <host for the certificate> <root.pem> <unix time>

use exo_tls::exo_trust::TrustStore;
use exo_tls::{Config, Entropy, TlsStream};
use std::cell::RefCell;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::rc::Rc;

/// A stream that keeps a copy of every byte in each direction, in buffers that outlive
/// it (a refused handshake drops the stream).
struct Recorder {
    inner: TcpStream,
    from_server: Rc<RefCell<Vec<u8>>>,
    from_client: Rc<RefCell<Vec<u8>>>,
}

impl Read for Recorder {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = self.inner.read(buf)?;
        self.from_server.borrow_mut().extend_from_slice(&buf[..n]);
        Ok(n)
    }
}

impl Write for Recorder {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let n = self.inner.write(buf)?;
        self.from_client.borrow_mut().extend_from_slice(&buf[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

/// The fixed randomness that the replay tests use too (`tests::entropy`).
fn entropy() -> Entropy {
    let mut e = Entropy {
        random: [0; 32],
        session_id: [0; 32],
        key: [0; 32],
    };
    for i in 0..32 {
        e.random[i] = i as u8;
        e.session_id[i] = 0x80 | i as u8;
        e.key[i] = 0x40 ^ (i as u8).wrapping_mul(7);
    }
    e
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let store = TrustStore::from_file(&args[3]).expect("root");
    let now: i64 = args[4].parse().expect("time");
    let from_server = Rc::new(RefCell::new(Vec::new()));
    let from_client = Rc::new(RefCell::new(Vec::new()));
    let rec = Recorder {
        inner: TcpStream::connect(&args[1]).expect("connect"),
        from_server: from_server.clone(),
        from_client: from_client.clone(),
    };
    let config = Config {
        store: &store,
        alpn: &["http/1.1"],
    };
    let mut response = Vec::new();
    let mut alpn = Vec::new();
    match TlsStream::connect_with(rec, &args[2], &config, now, &entropy()) {
        Ok(mut tls) => {
            tls.write_all(b"GET / HTTP/1.0\r\n\r\n").expect("write");
            tls.read_to_end(&mut response).expect("read");
            tls.close().expect("close");
            alpn = tls.alpn().unwrap_or(b"").to_vec();
        }
        Err(e) => println!("ERROR {e}"),
    }
    println!("CLIENT {}", hex(&from_client.borrow()));
    println!("SERVER {}", hex(&from_server.borrow()));
    println!("RESPONSE {}", hex(&response));
    println!("ALPN {}", hex(&alpn));
}
