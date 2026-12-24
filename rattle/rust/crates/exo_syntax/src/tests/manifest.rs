//! `Cargo.toml` into `dep` rows: the reference's cases (`src/syntax/manifest.rs`), and
//! TOML meant to break the reader.

use super::odd::{Rng, damage};
use crate::{Dep, MAX_DEPS_PER_FILE, MAX_FIELD_BYTES, manifest, manifest_kind};

pub(crate) type Row<'a> = (
    &'a str,
    &'a str,
    &'a str,
    Option<&'a str>,
    Option<&'a str>,
    u32,
);

pub(crate) fn rows(path: &str, text: &str) -> Vec<Dep> {
    match manifest(path, text.as_bytes()) {
        Ok(deps) => deps,
        Err(error) => panic!("{path}: {error}"),
    }
}

pub(crate) fn check(path: &str, text: &str, wanted: &[Row<'_>]) {
    let deps = rows(path, text);
    let mut got: Vec<Row<'_>> = Vec::new();
    for d in &deps {
        assert_eq!(d.local_id as usize, got.len(), "{path}: local id");
        got.push((
            d.ecosystem.as_str(),
            d.role.as_str(),
            d.package.as_str(),
            d.version.as_deref(),
            d.scope.as_deref(),
            d.line.unwrap_or(0),
        ));
    }
    assert_eq!(got, wanted, "{path}");
}

#[test]
fn a_manifest_is_known_by_its_name() {
    assert_eq!(manifest_kind("Cargo.toml"), Some("cargo"));
    assert_eq!(manifest_kind("crates/a/Cargo.toml"), Some("cargo"));
    assert_eq!(manifest_kind("package.json"), Some("npm"));
    assert_eq!(manifest_kind("pyproject.toml"), Some("pyproject"));
    assert_eq!(manifest_kind("setup.cfg"), Some("setup.cfg"));
    assert_eq!(manifest_kind("go.mod"), Some("go.mod"));
    assert_eq!(manifest_kind("a/pom.xml"), Some("pom"));
    assert_eq!(manifest_kind("Gemfile"), Some("gemfile"));
    assert_eq!(manifest_kind("src/App.csproj"), Some("csproj"));
    assert_eq!(manifest_kind("a.gemspec"), Some("gemspec"));
    assert_eq!(manifest_kind("requirements.txt"), Some("requirements"));
    assert_eq!(manifest_kind("requirements-dev.txt"), Some("requirements"));
    assert_eq!(manifest_kind("dev-requirements.txt"), Some("requirements"));
    assert_eq!(manifest_kind("requirements/base.txt"), Some("requirements"));
    assert_eq!(manifest_kind("notes.txt"), None);
    assert_eq!(manifest_kind("Cargo.lock"), None);
    assert_eq!(manifest_kind("cargo.toml"), None);
    assert_eq!(manifest_kind("xCargo.toml"), None);
    assert_eq!(manifest_kind(""), None);
    assert_eq!(manifest_kind("test-requirements.txt"), Some("requirements"));
    assert_eq!(manifest_kind("package-lock.json"), None);
    // No rows for what is no manifest; every format the reference reads is read here.
    assert_eq!(
        manifest("src/lib.rs", b"[package]\nname = \"a\"\n"),
        Ok(Vec::new())
    );
    assert_eq!(manifest("package.json", b"{}"), Ok(Vec::new()));
    assert_eq!(manifest("pom.xml", b"<project/>"), Ok(Vec::new()));
    assert_eq!(manifest("Gemfile", b"gem 'a'\n").map(|d| d.len()), Ok(1));
    assert_eq!(manifest("pom.xml", b"\xff<project/>"), Ok(Vec::new()));
}

#[test]
fn cargo_manifest() {
    let text = r#"[package]
name = "payments"
version = "0.3.0"
edition = "2021"

[dependencies]
pricing-core = "0.1"
serde = { version = "1", features = ["derive"], optional = true }
renamed = { package = "real-name", version = "2" }
local = { path = "../local" }
shared = { workspace = true }

[dev-dependencies]
tempfile = "3"

[build-dependencies]
cc = "1.0"

[target.'cfg(unix)'.dependencies]
libc = "0.2"

[dependencies.tokio]
version = "1.40"
features = ["rt"]
"#;
    check(
        "Cargo.toml",
        text,
        &[
            ("cargo", "provides", "payments", Some("0.3.0"), None, 2),
            (
                "cargo",
                "requires",
                "pricing-core",
                Some("0.1"),
                Some("runtime"),
                7,
            ),
            ("cargo", "requires", "serde", Some("1"), Some("optional"), 8),
            (
                "cargo",
                "requires",
                "real-name",
                Some("2"),
                Some("runtime"),
                9,
            ),
            ("cargo", "requires", "local", None, Some("runtime"), 10),
            ("cargo", "requires", "shared", None, Some("runtime"), 11),
            ("cargo", "requires", "tempfile", Some("3"), Some("dev"), 14),
            ("cargo", "requires", "cc", Some("1.0"), Some("build"), 17),
            (
                "cargo",
                "requires",
                "libc",
                Some("0.2"),
                Some("runtime"),
                20,
            ),
            (
                "cargo",
                "requires",
                "tokio",
                Some("1.40"),
                Some("runtime"),
                22,
            ),
        ],
    );
}

#[test]
fn cargo_workspace_and_inherited_version() {
    let text = "[workspace]\nmembers = [\"a\"]\n\n[workspace.dependencies]\nserde = \"1\"\n";
    check(
        "Cargo.toml",
        text,
        &[("cargo", "requires", "serde", Some("1"), Some("runtime"), 5)],
    );
    let text = "[package]\nname = \"a\"\nversion.workspace = true\n";
    check(
        "Cargo.toml",
        text,
        &[("cargo", "provides", "a", None, None, 2)],
    );
}

/// Checked against the reference: these are the rows it stores for this text.
#[test]
fn the_toml_a_manifest_may_be_written_in() {
    let text = "# comment
[package]
name = \"edge\"   # trailing
version = \"\"\"
1.0\"\"\"
authors = [\"a [b]\", 'c # d']

[dependencies]
a.version = \"1\"
a.optional = true
\"quoted-key\" = '2'
b = { version = \"3\", package = \"real-b\", features = [\"x\", \"y\"] }
c = { git = \"https://e.test/c\", branch = \"m\" }
d = 5
e = \"  4  \"
f = { version = \"\" }
multi = { version = \"1\",
  optional = true }

[dependencies.g]
path = \"../g\"

[dependencies.h]

[target.'cfg(windows)'.dev-dependencies]
w = \"0.1\"
[target.\"cfg(unix)\".build-dependencies.u]
version = \"9\"

[workspace.dependencies]
ws = { version = \"7\" }
[[bin]]
name = \"x\"
[features]
default = [\"a\"]
[dev-dependencies]
z = \"1\" 
y = \"\\u00e9\\t2\"
";
    check(
        "edge/Cargo.toml",
        text,
        &[
            ("cargo", "provides", "edge", Some("1.0"), None, 3),
            ("cargo", "requires", "a", Some("1"), Some("optional"), 9),
            (
                "cargo",
                "requires",
                "quoted-key",
                Some("2"),
                Some("runtime"),
                11,
            ),
            (
                "cargo",
                "requires",
                "real-b",
                Some("3"),
                Some("runtime"),
                12,
            ),
            ("cargo", "requires", "c", None, Some("runtime"), 13),
            ("cargo", "requires", "e", Some("4"), Some("runtime"), 15),
            ("cargo", "requires", "f", None, Some("runtime"), 16),
            (
                "cargo",
                "requires",
                "multi",
                Some("1"),
                Some("optional"),
                17,
            ),
            ("cargo", "requires", "g", None, Some("runtime"), 20),
            ("cargo", "requires", "h", None, Some("runtime"), 23),
            ("cargo", "requires", "w", Some("0.1"), Some("dev"), 26),
            ("cargo", "requires", "u", Some("9"), Some("build"), 27),
            ("cargo", "requires", "ws", Some("7"), Some("runtime"), 31),
            ("cargo", "requires", "z", Some("1"), Some("dev"), 37),
            ("cargo", "requires", "y", Some("\u{e9}\t2"), Some("dev"), 38),
        ],
    );
}

/// The reference reads a broken manifest as far as its TOML reader recovers. Each case
/// is a text and the rows the reference stores for it.
#[test]
fn broken_manifests_give_the_rows_the_reference_gives() {
    let cases: [(&str, &[Row<'_>]); 20] = [
        ("[package\nname = ", &[]),
        ("[package]\nname = 5\n[dependencies]\nx = 5\n", &[]),
        (
            "[package]\nname = \"never closed\n",
            &[("cargo", "provides", "never closed", None, None, 2)],
        ),
        (
            "[package]\nname = \"\"\"never closed\n",
            &[("cargo", "provides", "never closed", None, None, 2)],
        ),
        (
            "[package]\nname = \"bad \\q escape\"\n",
            &[("cargo", "provides", "bad \\q escape", None, None, 2)],
        ),
        (
            "[package]\nname = \"\\ud800\"\n",
            &[("cargo", "provides", "\u{fffd}", None, None, 2)],
        ),
        (
            "package = \"not a table\"\ndependencies = \"nor this\"\n",
            &[],
        ),
        (
            "[dependencies]\n= \"1\"\n.a = \"1\"\na. = \"1\"\n",
            &[("cargo", "requires", "a", None, Some("runtime"), 4)],
        ),
        (
            "[[package]]\nname = \"a\"\n[[dependencies]]\nb = \"1\"\n",
            &[],
        ),
        (
            "[dependencies]\nx = { version = \"1\"\n",
            &[("cargo", "requires", "x", Some("1"), Some("runtime"), 2)],
        ),
        (
            "[package]\nname = \"a\"\n!!!\n[dependencies]\nb = \"1\"\n???\nc = \"2\"\n",
            &[("cargo", "provides", "a", None, None, 2)],
        ),
        (
            "[dependencies]\nx = { version = \"1\"\ny = \"2\"\n[dev-dependencies]\nz = \"3\"\n",
            &[("cargo", "requires", "x", None, Some("runtime"), 2)],
        ),
        (
            "[dependencies]\na = \"1\" b = \"2\"\nc = \"3\"\n",
            &[
                ("cargo", "requires", "a", Some("1"), Some("runtime"), 2),
                ("cargo", "requires", "c", Some("3"), Some("runtime"), 3),
            ],
        ),
        (
            "[dependencies]\na = \"1\"\na = \"2\"\n[dependencies]\nb = \"1\"\n",
            &[
                ("cargo", "requires", "a", Some("1"), Some("runtime"), 2),
                ("cargo", "requires", "b", Some("1"), Some("runtime"), 5),
            ],
        ),
        (
            "[package]\nname = \"a\"\nname = \"b\"\n",
            &[("cargo", "provides", "a", None, None, 2)],
        ),
        (
            "[dependencies]\na = { version = \"1\" } # c\nb = { version = \"2\", }\nc = {version=\"3\"}x\nd = \"4\"\n",
            &[
                ("cargo", "requires", "a", Some("1"), Some("runtime"), 2),
                ("cargo", "requires", "b", Some("2"), Some("runtime"), 3),
                ("cargo", "requires", "c", Some("3"), Some("runtime"), 4),
                ("cargo", "requires", "d", Some("4"), Some("runtime"), 5),
            ],
        ),
        (
            "[dependencies]\na = 'lit\\n'\nb = \"\"\"\\\n   1\"\"\"\nc = '''\n2'''\n",
            &[
                ("cargo", "requires", "a", Some("lit\\n"), Some("runtime"), 2),
                ("cargo", "requires", "b", Some("1"), Some("runtime"), 3),
                ("cargo", "requires", "c", Some("2"), Some("runtime"), 5),
            ],
        ),
        (
            "dependencies.a = \"1\"\ndependencies.b.version = \"2\"\n[package]\nname=\"p\"\nversion=\"1\"\n",
            &[
                ("cargo", "requires", "a", Some("1"), Some("runtime"), 1),
                ("cargo", "requires", "b", Some("2"), Some("runtime"), 2),
                ("cargo", "provides", "p", Some("1"), None, 4),
            ],
        ),
        (
            "[dependencies] # c\na = \"1\"\n[ dev-dependencies ]\nb = \"1\"\n[target . 'x' . dependencies]\nc = \"1\"\n",
            &[
                ("cargo", "requires", "a", Some("1"), Some("runtime"), 2),
                ("cargo", "requires", "b", Some("1"), Some("dev"), 4),
                ("cargo", "requires", "c", Some("1"), Some("runtime"), 6),
            ],
        ),
        (
            "[package]\nname = \"\"\nversion = \"1\"\n[dependencies]\n\"\" = \"1\"\n",
            &[],
        ),
    ];
    for (text, wanted) in cases {
        check("Cargo.toml", text, wanted);
    }
}

#[test]
fn hostile_manifests_give_no_rows_and_no_panic() {
    let deep = format!("x = {}1{}\n", "[".repeat(100_000), "]".repeat(100_000));
    let braces = format!("[dependencies]\nx = {}\n", "{ a = ".repeat(100_000));
    let dots = format!("[dependencies]\n{} = 1\n", "a.".repeat(100_000));
    let quotes = "\"".repeat(100_001);
    let cases: [&str; 7] = [
        &deep,
        &braces,
        &quotes,
        "[package\nname = ",
        "[package]\nname = 5\n[dependencies]\nx = 5\n",
        "[[package]]\nname = \"a\"\n[[dependencies]]\nb = \"1\"\n",
        "=\n=\n=\n[\n[[\n]]\n{\n}\n\"\n'\n\\\n.\n,\n",
    ];
    for text in cases {
        assert_eq!(
            rows("Cargo.toml", text),
            [],
            "{}",
            &text[..text.len().min(60)]
        );
    }
    // A key of a hundred thousand parts is a table like any other.
    check(
        "Cargo.toml",
        &dots,
        &[("cargo", "requires", "a", None, Some("runtime"), 2)],
    );
    let headers = format!("[{}]\n{}", "a.".repeat(50_000), "b = 1\n".repeat(50_000));
    assert_eq!(rows("Cargo.toml", &headers), []);
    // Not UTF-8.
    assert_eq!(
        manifest("Cargo.toml", b"[package]\nname = \"\xff\"\n"),
        Ok(Vec::new())
    );
}

#[test]
fn overlong_fields_are_dropped_and_rows_are_capped() {
    let long = "a".repeat(MAX_FIELD_BYTES + 1);
    let text = format!(
        "[package]\nname = \"{long}\"\n[dependencies]\n{long} = \"1\"\nb = \"{long}\"\nc = \"1\"\n"
    );
    check(
        "Cargo.toml",
        &text,
        &[("cargo", "requires", "c", Some("1"), Some("runtime"), 6)],
    );
    let mut text = String::from("[dependencies]\n");
    let mut i = 0;
    while i < MAX_DEPS_PER_FILE + 50 {
        text.push_str(&format!("d{i} = \"1\"\n"));
        i += 1;
    }
    let deps = rows("Cargo.toml", &text);
    assert_eq!(deps.len(), MAX_DEPS_PER_FILE);
    assert_eq!(deps[0].package, "d0");
    assert_eq!(deps[0].line, Some(2));
    assert_eq!(
        deps[MAX_DEPS_PER_FILE - 1].line,
        Some(MAX_DEPS_PER_FILE as u32 + 1)
    );
}

#[test]
fn damaged_manifests_never_panic_and_keep_file_order() {
    let seed = "[package]\nname = \"a\"\nversion = \"1.0.0\"\n\n[dependencies]\nb = { version = \"2\", optional = true }\nc = \"3\"\n\n[dev-dependencies.d]\nversion = \"4\"\n\n[target.'cfg(unix)'.dependencies]\ne = { package = \"f\" }\n";
    let mut rng = Rng(0x2545_f491_4f6c_dd1d);
    let mut round = 0;
    while round < 2_000 {
        let text = damage(seed, &mut rng);
        let deps = rows("Cargo.toml", &text);
        let lines = text.split('\n').count() as u32;
        let mut before = 0;
        for d in &deps {
            assert_eq!(d.ecosystem, "cargo");
            assert!(d.role == "provides" || d.role == "requires");
            assert!(!d.package.is_empty() && d.package.len() <= MAX_FIELD_BYTES);
            let line = d.line.unwrap_or(0);
            assert!(line >= 1 && line <= lines && line >= before, "{text}");
            before = line;
        }
        assert_eq!(deps, rows("Cargo.toml", &text));
        round += 1;
    }
}
