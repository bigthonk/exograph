//! Fetches a URL path from a host over TLS with the system trust store and prints the
//! status line and the length of the response, to try the client against real servers.
//! Cargo only (it opens sockets).
//!
//! Usage: get <host> <path>

use exo_tls::exo_trust::TrustStore;
use exo_tls::{Config, TlsStream};
use std::io::{Read, Write};
use std::net::TcpStream;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let (host, path) = (&args[1], &args[2]);
    let store = TrustStore::system().expect("trust store");
    let tcp = TcpStream::connect((host.as_str(), 443)).expect("connect");
    tcp.set_read_timeout(Some(std::time::Duration::from_secs(20)))
        .expect("timeout");
    let config = Config {
        store: &store,
        alpn: &["http/1.1"],
    };
    let mut tls = match TlsStream::connect(tcp, host, &config) {
        Ok(t) => t,
        Err(e) => {
            println!("{host}: {e}");
            std::process::exit(1);
        }
    };
    let request = format!(
        "GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: git/2.43.0\r\nGit-Protocol: version=2\r\nConnection: close\r\n\r\n"
    );
    tls.write_all(request.as_bytes()).expect("write");
    let mut response = Vec::new();
    let result = tls.read_to_end(&mut response);
    let status = String::from_utf8_lossy(response.split(|b| *b == b'\n').next().unwrap_or(b""));
    let alpn = String::from_utf8_lossy(tls.alpn().unwrap_or(b"-")).to_string();
    match result {
        Ok(_) => println!(
            "{host}: {} ({} bytes, ALPN {alpn}, ended with close_notify)",
            status.trim(),
            response.len()
        ),
        Err(e) => println!(
            "{host}: {} ({} bytes, ALPN {alpn}), then: {e}",
            status.trim(),
            response.len()
        ),
    }
}
