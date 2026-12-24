//! For tests: a root on disk with a bare repository written object by object (no git
//! program), a vault and a config.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use exo_git::{Kind, Oid};

static NEXT: AtomicU64 = AtomicU64::new(0);

/// A new empty directory under the system's temporary directory.
pub fn temp_dir(what: &str) -> PathBuf {
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let dir = std::env::temp_dir().join(format!("exo_tools-{}-{n}-{what}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn adler32(bytes: &[u8]) -> u32 {
    let (mut a, mut b) = (1u32, 0u32);
    for byte in bytes {
        a = (a + u32::from(*byte)) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}

/// A zlib stream of stored blocks: valid, and needs no compressor.
fn zlib_stored(bytes: &[u8]) -> Vec<u8> {
    let mut out = vec![0x78, 0x01];
    let mut chunks: Vec<&[u8]> = bytes.chunks(65535).collect();
    if chunks.is_empty() {
        chunks.push(&[]);
    }
    let last = chunks.len() - 1;
    for (i, chunk) in chunks.iter().enumerate() {
        out.push(if i == last { 1 } else { 0 });
        let len = chunk.len() as u16;
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&(!len).to_le_bytes());
        out.extend_from_slice(chunk);
    }
    out.extend_from_slice(&adler32(bytes).to_be_bytes());
    out
}

/// A bare repository being written.
pub struct GitDir {
    pub dir: PathBuf,
    clock: i64,
}

impl GitDir {
    pub fn create(dir: &Path) -> GitDir {
        std::fs::create_dir_all(dir.join("objects")).unwrap();
        std::fs::create_dir_all(dir.join("refs/heads")).unwrap();
        std::fs::write(dir.join("HEAD"), "ref: refs/heads/main\n").unwrap();
        std::fs::write(
            dir.join("config"),
            "[core]\n\trepositoryformatversion = 0\n\tbare = true\n",
        )
        .unwrap();
        GitDir {
            dir: dir.to_path_buf(),
            clock: 1_700_000_000,
        }
    }

    fn object(&self, kind: Kind, body: &[u8]) -> Oid {
        let oid = exo_git::hash_object(kind, body);
        let mut data = format!("{} {}\0", kind.name(), body.len()).into_bytes();
        data.extend_from_slice(body);
        let hex = oid.to_hex();
        let dir = self.dir.join("objects").join(&hex[..2]);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join(&hex[2..]), zlib_stored(&data)).unwrap();
        oid
    }

    pub fn blob(&self, bytes: &[u8]) -> Oid {
        self.object(Kind::Blob, bytes)
    }

    /// A tree of the files given as `(path, content)`; directories are made as needed.
    pub fn tree(&self, files: &[(&str, &[u8])]) -> Oid {
        // name -> either a blob or the files below a directory
        let mut names: Vec<String> = Vec::new();
        for (path, _) in files {
            let first = path.split('/').next().unwrap().to_string();
            if !names.contains(&first) {
                names.push(first);
            }
        }
        let mut entries: Vec<(Vec<u8>, u32, Oid)> = Vec::new();
        for name in names {
            let mut below: Vec<(&str, &[u8])> = Vec::new();
            let mut blob: Option<Oid> = None;
            for (path, content) in files {
                if *path == name {
                    blob = Some(self.blob(content));
                } else if let Some(rest) = path.strip_prefix(&format!("{name}/")) {
                    below.push((rest, content));
                }
            }
            match blob {
                Some(oid) => entries.push((name.into_bytes(), 0o100644, oid)),
                None => entries.push((name.into_bytes(), 0o40000, self.tree(&below))),
            }
        }
        // Git's order: a directory sorts as if its name ended in '/'.
        entries.sort_by(|a, b| {
            let mut ka = a.0.clone();
            if a.1 == 0o40000 {
                ka.push(b'/');
            }
            let mut kb = b.0.clone();
            if b.1 == 0o40000 {
                kb.push(b'/');
            }
            ka.cmp(&kb)
        });
        let mut body = Vec::new();
        for (name, mode, oid) in entries {
            body.extend_from_slice(format!("{mode:o} ").as_bytes());
            body.extend_from_slice(&name);
            body.push(0);
            body.extend_from_slice(oid.as_bytes());
        }
        self.object(Kind::Tree, &body)
    }

    /// A commit of `files` on `parents`, a minute after the last one.
    pub fn commit(
        &mut self,
        files: &[(&str, &[u8])],
        parents: &[Oid],
        author: &str,
        message: &str,
    ) -> Oid {
        let tree = self.tree(files);
        self.clock += 60;
        let mut body = format!("tree {}\n", tree.to_hex());
        for parent in parents {
            body.push_str(&format!("parent {}\n", parent.to_hex()));
        }
        body.push_str(&format!(
            "author {author} {} +0000\ncommitter {author} {} +0000\n\n{message}\n",
            self.clock, self.clock
        ));
        self.object(Kind::Commit, body.as_bytes())
    }

    pub fn set_ref(&self, name: &str, oid: &Oid) {
        let path = self.dir.join(name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, format!("{}\n", oid.to_hex())).unwrap();
    }
}

pub const CONFIG: &str = r#"schema       = 2
organisation = "alex"

[[repo]]
url = "https://example.test/acme/absent.git"
id  = "example.test/acme/absent"

[[repo]]
url  = "https://example.test/acme/tiny.git"
id   = "example.test/acme/tiny"
refs = ["HEAD", "feature"]

[people.alex]

[people.blake]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"
"#;

pub const TINY: &str = "example.test/acme/tiny";

pub const LIB_V1: &str = "/// Adds.\npub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n";
pub const LIB_V2: &str = "/// Adds.\npub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n\npub fn twice(a: i32) -> i32 {\n    add(a, a)\n}\n";
pub const TOOL_PY: &str = "def greet(name):\n    return 'hello ' + name\n";
pub const NOTE: &str = "---\ntitle: Ledger\ntype: decision\n---\n# Ledger\n\n- [decision] The ledger is append-only. #design\n";

/// What [`root`] made.
pub struct TestRoot {
    pub dir: PathBuf,
    pub git: GitDir,
    pub first: Oid,
    pub main: Oid,
    pub feature: Oid,
}

/// A root with one mirror (`example.test/acme/tiny`: two commits on `main`, one more
/// on `feature`), one configured repository without a mirror, and a vault of one note.
pub fn root(what: &str) -> TestRoot {
    let dir = temp_dir(what);
    std::fs::write(dir.join("exograph.toml"), CONFIG).unwrap();
    let mut git = GitDir::create(&dir.join("mirrors/example.test/acme/tiny.git"));
    let alex = "Alex Example <alex@example.test>";
    let first = git.commit(
        &[
            ("src/lib.rs", LIB_V1.as_bytes()),
            ("README.md", b"# tiny\n"),
        ],
        &[],
        alex,
        "Start",
    );
    let main = git.commit(
        &[
            ("src/lib.rs", LIB_V2.as_bytes()),
            ("README.md", b"# tiny\n"),
            ("bin/blob.bin", &[0u8, 159, 146, 150]),
        ],
        &[first],
        alex,
        "Add twice\n\nIt calls add.",
    );
    let feature = git.commit(
        &[
            ("src/lib.rs", LIB_V2.as_bytes()),
            ("README.md", b"# tiny\n"),
            ("tools/tool.py", TOOL_PY.as_bytes()),
        ],
        &[main],
        "Blake Example <blake@example.test>",
        "Add a tool",
    );
    git.set_ref("refs/heads/main", &main);
    git.set_ref("refs/heads/feature", &feature);
    let vault = dir.join("vaults/person/alex/decisions");
    std::fs::create_dir_all(&vault).unwrap();
    std::fs::write(vault.join("ledger.md"), NOTE).unwrap();
    TestRoot {
        dir,
        git,
        first,
        main,
        feature,
    }
}
