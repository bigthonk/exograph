//! Tries a real remote by hand: opens it, lists its branches, tags and notes, and
//! fetches the pack of all of them, counting its bytes. Uses the system trust store.
//! Cargo only (it opens sockets).
//!
//! Usage: remote <url> [pack limit in MiB, default 64]

#![allow(clippy::collapsible_if)]

use exo_smart::{NetConnector, Remote};
use exo_tls::exo_trust::TrustStore;
use std::time::Duration;

/// Counts what is written.
struct Count(u64);

impl std::io::Write for Count {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0 += buf.len() as u64;
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let mib: u64 = args.get(2).map_or(64, |m| m.parse().expect("limit"));
    let store = match TrustStore::system() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("trust store: {e}");
            std::process::exit(1);
        }
    };
    let connector = NetConnector {
        store,
        timeout: Duration::from_secs(30),
        limit: Duration::from_secs(3600),
    };
    let mut remote = match Remote::open(connector, &args[1]) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("open: {e}");
            std::process::exit(1);
        }
    };
    let refs = match remote.ls_refs(&["refs/heads/", "refs/tags/", "refs/notes/"]) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("ls-refs: {e}");
            std::process::exit(1);
        }
    };
    let mut wants: Vec<String> = Vec::new();
    for r in &refs {
        if r.name == "HEAD" {
            println!(
                "HEAD -> {}",
                r.symref_target.as_deref().unwrap_or("(detached)")
            );
        }
        if let Some(oid) = &r.oid {
            if !wants.contains(oid) {
                wants.push(oid.clone());
            }
        }
    }
    println!("{}: {} refs", remote.url().display(), refs.len());
    let mut count = Count(0);
    match remote.fetch(&wants, &[], &mut count, mib << 20) {
        Ok(n) => println!("pack: {n} bytes"),
        Err(e) => {
            eprintln!("fetch: {e}");
            std::process::exit(1);
        }
    }
}
