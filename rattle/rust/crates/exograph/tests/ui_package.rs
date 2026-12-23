//! The binary as it is shipped: copied alone into a new folder and started there with
//! nothing on `PATH` and no variable that leads to a checkout or to Node. (It does not hide
//! a checkout that is on the machine.) Its pages and API are asked for over HTTP, as a
//! browser does. Cargo only: this file is outside
//! `src/`, so the Rattle build never sees it, and it starts programs.
//!
//! With `--features ui` it checks the built UI, and without it the page that says how to
//! build one. `EXOGRAPH_UI_TEST_BIN` names another binary to check, such as a release;
//! a relative path starts at this crate's folder, where cargo runs its tests.

use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

/// How long the server may take to start, and to answer.
const PATIENCE: Duration = Duration::from_secs(60);

struct Server {
    child: Child,
    dir: PathBuf,
    addr: String,
    token: String,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

struct Answer {
    status: u16,
    headers: BTreeMap<String, String>,
    body: Vec<u8>,
}

impl Answer {
    fn header(&self, name: &str) -> &str {
        self.headers.get(name).map_or("", String::as_str)
    }

    fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

fn start() -> Server {
    let built = std::env::var_os("EXOGRAPH_UI_TEST_BIN").map_or_else(
        || PathBuf::from(env!("CARGO_BIN_EXE_exograph")),
        PathBuf::from,
    );
    let dir = std::env::temp_dir().join(format!("exograph-package-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    for sub in ["home", "root/vaults/org", "empty"] {
        std::fs::create_dir_all(dir.join(sub)).unwrap();
    }
    let config = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\nteams = []\n";
    std::fs::write(dir.join("root/exograph.toml"), config).unwrap();
    std::fs::copy(&built, dir.join("exograph"))
        .unwrap_or_else(|e| panic!("cannot copy {}: {e}", built.display()));
    let mut child = Command::new(dir.join("exograph"))
        .args([
            "ui",
            "--root",
            "root",
            "--as",
            "person:alice",
            "--port",
            "0",
        ])
        .current_dir(&dir)
        .env_clear()
        .env("HOME", dir.join("home"))
        .env("PATH", dir.join("empty"))
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    // Read to the end on a thread of its own: a silent server cannot stop the test, and a
    // full pipe cannot stop the server.
    let stderr = BufReader::new(child.stderr.take().unwrap());
    let (send, lines) = mpsc::channel();
    std::thread::spawn(move || {
        for line in stderr.lines().map_while(Result::ok) {
            let _ = send.send(line);
        }
    });
    let mut server = Server {
        child,
        dir,
        addr: String::new(),
        token: String::new(),
    };
    let mut seen = String::new();
    let started = Instant::now();
    while let Ok(line) = lines.recv_timeout(PATIENCE.saturating_sub(started.elapsed())) {
        if let Some((_, link)) = line.split_once("http://")
            && let Some((addr, token)) = link.split_once("/#token=")
        {
            server.addr = addr.to_string();
            server.token = token.trim().to_string();
            return server;
        }
        seen.push_str(&line);
        seen.push('\n');
    }
    panic!("no link from the server: it ended, or took too long:\n{seen}");
}

fn ask(server: &Server, method: &str, target: &str, headers: &[(&str, &str)]) -> Answer {
    let mut stream = TcpStream::connect(&server.addr).unwrap();
    stream.set_read_timeout(Some(PATIENCE)).unwrap();
    let mut request = format!(
        "{method} {target} HTTP/1.1\r\nhost: {}\r\nconnection: close\r\n",
        server.addr
    );
    for (name, value) in headers {
        request.push_str(&format!("{name}: {value}\r\n"));
    }
    request.push_str("\r\n");
    stream.write_all(request.as_bytes()).unwrap();
    let mut bytes = Vec::new();
    stream.read_to_end(&mut bytes).unwrap();
    let end = bytes.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    let head = String::from_utf8(bytes[..end].to_vec()).unwrap();
    let mut lines = head.split("\r\n");
    let status = lines
        .next()
        .unwrap()
        .split(' ')
        .nth(1)
        .unwrap()
        .parse()
        .unwrap();
    let headers = lines
        .filter_map(|line| line.split_once(':'))
        .map(|(name, value)| (name.to_ascii_lowercase(), value.trim().to_string()))
        .collect();
    Answer {
        status,
        headers,
        body: bytes[end + 4..].to_vec(),
    }
}

#[test]
fn the_binary_alone_serves_its_pages_and_api() {
    let server = start();

    let deep = ask(&server, "GET", "/notes/org/handbook", &[]);
    assert_eq!(deep.status, 200);
    assert_eq!(deep.header("content-type"), "text/html; charset=utf-8");
    let index = deep.text();
    if cfg!(feature = "ui") {
        the_built_ui(&server, &index);
    } else {
        assert!(index.contains("not built into this binary"), "{index}");
    }

    let missing = ask(&server, "GET", "/assets/missing.js", &[]);
    assert_eq!(
        (missing.status, missing.text().as_str()),
        (404, "not found\n")
    );

    // An unknown API route is an API error, never the index: a page cannot hide it.
    let bearer = format!("Bearer {}", server.token);
    let known = ("authorization", bearer.as_str());
    let refused = ask(&server, "GET", "/api/nope", &[]);
    assert_eq!(refused.status, 401);
    let unknown = ask(&server, "GET", "/api/nope", &[known]);
    assert_eq!(unknown.status, 404);
    assert!(
        unknown.text().contains("\"code\":\"not_found\""),
        "{}",
        unknown.text()
    );
    for answer in [&refused, &unknown] {
        assert_eq!(answer.header("content-type"), "application/json");
        assert!(
            answer.text().starts_with("{\"error\":"),
            "{}",
            answer.text()
        );
    }
    let session = ask(&server, "GET", "/api/session", &[known]);
    assert_eq!(session.status, 200, "{}", session.text());
    assert!(
        session.text().contains("person:alice"),
        "{}",
        session.text()
    );
}

/// Every hashed script and style the index loads, and every one a script loads later (a
/// view's chunk and what it shares with others), comes whole, compressed to the same bytes,
/// and once per entity tag.
fn the_built_ui(server: &Server, index: &str) {
    assert!(index.contains("<div id=\"root\">"), "{index}");
    let mut files: Vec<String> = index
        .split('"')
        .filter(|part| part.starts_with("/assets/"))
        .map(str::to_string)
        .collect();
    for extension in [".js", ".css"] {
        assert!(files.iter().any(|f| f.ends_with(extension)), "{index}");
    }
    let first = files.len();
    let mut next = 0;
    while next < files.len() {
        let path = files[next].clone();
        let path = path.as_str();
        next += 1;
        let media = if path.ends_with(".css") {
            "text/css; charset=utf-8"
        } else {
            "text/javascript; charset=utf-8"
        };
        let plain = ask(server, "GET", path, &[]);
        assert_eq!(plain.status, 200, "{path}");
        assert_eq!(plain.header("content-type"), media, "{path}");
        assert_eq!(plain.header("content-encoding"), "", "{path}");
        assert!(
            plain.header("cache-control").contains("immutable"),
            "{path}"
        );
        assert_eq!(
            plain.header("content-length"),
            plain.body.len().to_string(),
            "{path}"
        );
        if path.ends_with(".js") {
            // A script names another file as "./<name>" or, to load it early, "assets/<name>".
            for part in plain.text().split(['"', '\'', '`']) {
                let name = part
                    .strip_prefix("./")
                    .or_else(|| part.strip_prefix("assets/"));
                if let Some(name) = name
                    && (name.ends_with(".js") || name.ends_with(".css"))
                {
                    let found = format!("/assets/{name}");
                    if !files.contains(&found) {
                        files.push(found);
                    }
                }
            }
        }
        let zipped = ask(server, "GET", path, &[("accept-encoding", "gzip")]);
        if zipped.header("content-encoding") == "gzip" {
            assert!(zipped.body.len() < plain.body.len(), "{path}");
            assert!(gunzip(&zipped.body, &plain.body) == plain.body, "{path}");
        } else {
            // ui/scripts/postbuild.mjs makes no copy of a file this small, or of one that
            // compression does not shrink, which no script or style of this size is.
            assert!(plain.body.len() < 1024, "{path} has no compressed copy");
            assert!(zipped.body == plain.body, "{path}");
        }
        let head = ask(server, "HEAD", path, &[]);
        assert_eq!(
            head.header("content-length"),
            plain.header("content-length"),
            "{path}"
        );
        assert!(head.body.is_empty(), "{path}");
        let tag = plain.header("etag").to_string();
        let fresh = ask(server, "GET", path, &[("if-none-match", tag.as_str())]);
        assert_eq!((fresh.status, fresh.body.len()), (304, 0), "{path}");
        assert!(!fresh.headers.contains_key("content-length"), "{path}");
    }
    assert!(files.len() > first, "no script names another file");
}

/// Decompresses `gzip`, expected to hold `plain`. `exo_inflate` reads zlib, which wraps the
/// same deflate stream in another header and ends in the Adler-32 of the plain bytes.
fn gunzip(gzip: &[u8], plain: &[u8]) -> Vec<u8> {
    // Ten bytes of header with no optional field, then the stream, a CRC and a length.
    assert_eq!(gzip[..4], [0x1f, 0x8b, 8, 0]);
    let (mut a, mut b) = (1u32, 0u32);
    for byte in plain {
        a = (a + u32::from(*byte)) % 65521;
        b = (b + a) % 65521;
    }
    let mut zlib = vec![0x78, 0x9c];
    zlib.extend(&gzip[10..gzip.len() - 8]);
    zlib.extend((b << 16 | a).to_be_bytes());
    exo_inflate::decompress_to_vec(&zlib, plain.len()).expect("the compressed copy differs")
}
