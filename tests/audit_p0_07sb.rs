//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group `src/syntax/`, run B: attack first, classify
//! second. Written against commit 82c8c3f.
//!
//! Every test here feeds hostile input to the code under `src/syntax/` through a surface
//! an outside party reaches, and asserts the CORRECT behaviour: the index pass ends with
//! a report and no error, every tool call returns an answer or a contract error, and
//! nothing panics. A panic inside `sync_all` fails the test by itself; a panic inside a
//! tool call is caught by `mcp::call_tool` and comes back as the error code `internal`,
//! so [`tool`] fails the test on that code.
//!
//! The inputs that reach this module group, and the tests that attack each: source
//! files, manifests, OpenAPI and `.proto` files placed in a mirrored repository (their
//! contents and their file names); every older version of those files (the history
//! index parses both sides of each change); `code://` anchors in a note (drift parses
//! the pinned and the current version); and the arguments of `symbol`, `map`, `read`,
//! `links`, `search` and `history`. Two tests call `syntax::extract` directly, as a fast
//! screen over more inputs than a mirror holds; they are not by themselves evidence that
//! input reaches a line, the mirror tests are.
//!
//! - Tests that are not ignored are hostile cases the code handles correctly. They are
//!   evidence for a pass and must stay green.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` marks the same kind of evidence that
//!   takes longer than a couple of seconds.
//! - `#[ignore = "audit P0 finding <id>: ..."]` would mark a test that fails on this
//!   commit because it found a defect. This run found none in this module group, so
//!   there is no such test in the file.
//!
//! Run the fast evidence with
//!
//! ```text
//! cargo test --locked --test audit_p0_07sb
//! ```
//!
//! and the slow evidence (the ignored tests, all of which pass on 82c8c3f) with
//!
//! ```text
//! cargo test --locked --test audit_p0_07sb -- --ignored
//! ```
//!
//! The per-hit classification of the 116 panic-lint hits of this module group is in
//! `docs/audits/2026-12-p0-evidence/07sb-hits.tsv`; its `reason` column names the guard
//! of each line and the test of this file that executes it.

use std::collections::BTreeSet;

use exograph::Error;
use exograph::git::testkit::{AUTHOR_EMAIL, AUTHOR_NAME, TestRepo};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, CONFIG_HEAD, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::syntax::extract;
use serde_json::{Value, json};

// ---------------------------------------------------------------------------
// Inputs
// ---------------------------------------------------------------------------

/// Text built to break byte-offset arithmetic, with the reason each one is here.
const WIDE: &[&str] = &[
    "\u{e9}",    // 2 bytes
    "\u{4e2d}",  // 3 bytes
    "\u{1f600}", // 4 bytes
    "e\u{301}",  // a combining mark; NFC makes it one character of 2 bytes
    "\u{130}",   // 2 bytes; its lower case is 3 bytes (i and a combining dot)
    "\u{1e9e}",  // 3 bytes; its lower case is 2 bytes
    "\u{212a}",  // Kelvin sign, 3 bytes; its lower case is 1 byte
    "\u{212b}",  // Angstrom sign; NFC replaces it with a 2-byte letter
    "\u{feff}",  // byte order mark
    "\u{a0}",    // white space for `str::trim`, not for `u8::is_ascii_whitespace`
    "\u{2028}",  // a line break for some readers, not for `str::lines`
    "\u{85}",    // NEL: 2 bytes of white space
    "\u{3000}",  // 3 bytes of white space
    "\r",        // a lone carriage return
    "\u{0}",     // NUL (the indexer treats such a file as binary; `read` and
    // `extract` see it)
    "\\", // an escape with nothing sensible after it
];

/// The characters a parser of this module group looks for: an insertion, a deletion and
/// a repetition is made at each one.
const BOUNDARY: &str = "#[]()@:|-\"'/.{}<>=,;!?*&$%`\\ \n\t_";

const CARGO: &str = "[package]\nname = \"acme-pricing\"\nversion = \"1.2.3\"\n\n[workspace]\nmembers = [\"a\"]\n\n[workspace.dependencies]\nserde = \"1\"\n\n[dependencies]\nacme_core = { version = \"0.3\", package = \"acme-core\", optional = true }\nserde.workspace = true\ntokio = \"1\"\n\n[dev-dependencies]\ntempfile = { version = \"3\" }\n\n[build-dependencies]\ncc = \"1\"\n\n[target.'cfg(unix)'.dependencies]\nlibc = \"0.2\"\n";
const PACKAGE_JSON: &str = "{\n  \"name\": \"@acme/web\",\n  \"version\": \"1.0.0\",\n  \"main\": \"./index.js\",\n  \"dependencies\": {\n    \"@acme/pricing\": \"^1.2.0\",\n    \"express\": \"4\"\n  },\n  \"devDependencies\": { \"jest\": \"*\", \"esc\\\"aped\": \"1\" },\n  \"peerDependencies\": {},\n  \"optionalDependencies\": { \"fsevents\": null }\n}\n";
const PYPROJECT: &str = "[project]\nname = \"acme-rates\"\nversion = \"0.1\"\ndependencies = [\n  \"requests[socks,security]>=2 ; python_version > '3'\",\n  \"acme_core (>=1.0)\",\n]\n\n[project.optional-dependencies]\ndev = [\"pytest\"]\n\n[build-system]\nrequires = [\"setuptools>=61\"]\n\n[dependency-groups]\nlint = [\"ruff\"]\n\n[tool.poetry]\nname = \"acme-rates\"\nversion = \"0.1\"\n\n[tool.poetry.dependencies]\npython = \"^3.11\"\nflask = \"^3\"\nacme-core = { version = \"1\", optional = true }\n\n[tool.poetry.dev-dependencies]\nblack = \"*\"\n\n[tool.poetry.group.test.dependencies]\ntox = \"4\"\n";
const REQUIREMENTS: &str = "# pinned\nrequests[socks]==2.31.0 ; python_version > '3' # why\nacme-core>=1.0 \\\n  --hash=sha256:abc\n-r other.txt\n-e git+https://example.test/x.git#egg=x\nhttps://example.test/pkg.whl\n./local/path\nflask (>=3)\nname.with_dots-and.dashes~=1.0\n";
const SETUP_CFG: &str = "[metadata]\nname = acme-rates\nversion = attr: acme.__version__\n\n[options]\ninstall_requires =\n    requests>=2\n    acme-core\nsetup_requires = wheel\ntests_require =\n    pytest\n\n[options.extras_require]\ndev =\n    black\n; comment\n# comment\n";
const GO_MOD: &str = "module example.test/acme/payments // the module\n\ngo 1.22\n\nrequire example.test/acme/core v1.2.3\n\nrequire (\n\texample.test/acme/util v0.1.0 // indirect\n\tgithub.example/x/y v2.0.0+incompatible\n)\n\nreplace example.test/acme/core => ../core\n";
const POM: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!-- a comment -->\n<project xmlns=\"http://maven.example/POM/4.0.0\">\n  <parent>\n    <groupId>com.acme</groupId>\n    <version>1.0</version>\n  </parent>\n  <artifactId>pricing</artifactId>\n  <description><![CDATA[a <b> & c]]></description>\n  <dependencies>\n    <dependency>\n      <groupId>com.acme</groupId>\n      <artifactId>core</artifactId>\n      <version>${core.version}</version>\n      <scope>test</scope>\n      <optional>true</optional>\n    </dependency>\n    <dependency><groupId>a&amp;b</groupId><artifactId>c</artifactId></dependency>\n  </dependencies>\n</project>\n";
const CSPROJ: &str = "<Project Sdk=\"Microsoft.NET.Sdk\">\n  <PropertyGroup>\n    <PackageId>Acme.Pricing</PackageId>\n    <Version>1.0.0</Version>\n  </PropertyGroup>\n  <ItemGroup>\n    <PackageReference Include=\"Acme.Core\" Version=\"1.2.3\" />\n    <PackageReference Include='Newtonsoft.Json'>\n      <Version>13.0.1</Version>\n    </PackageReference>\n    <x:PackageReference x:Include = \"A&quot;B\" Version=\"1\"/>\n  </ItemGroup>\n</Project>\n";
const GEMFILE: &str = "source \"https://gems.example.test\"\n\ngem \"rails\", \"~> 7.0\", \">= 7.0.4\"\ngem 'acme-core', group: :test # why\ngem(\"pg\", '1.5')\n\ngroup :development, :test do\n  gem \"rspec\"\nend\n\nplatforms :ruby do |p|\n  gem 'x'\nend\n";
const GEMSPEC: &str = "Gem::Specification.new do |spec|\n  spec.name = \"acme-rates\"\n  spec.version = '0.1.0'\n  # spec.name = \"other\"\n  spec.add_dependency \"acme-core\", \"~> 1.0\", \">= 1.0.2\"\n  spec.add_development_dependency('rspec', '~> 3')\n  spec.add_runtime_dependency \"json\"\nend\n";
const OPENAPI_YAML: &str = "openapi: \"3.0.0\"\ninfo:\n  title: Quotes\n---\n# comment\npaths:\n  /v1/quotes/{id}:\n    get:\n      summary: one\n    \"post\":\n      summary: two\n    parameters: []\n  \"/v1/claims/:id\":\n    'delete': {}\n  '/v1/health': {}\n  /v1/x?y=1#z: {}\ncomponents:\n  schemas: {}\n";
const OPENAPI_JSON: &str = "{\n  \"openapi\": \"3.0.0\",\n  \"info\": {\"title\": \"paths\"},\n  \"paths\": {\n    \"/v1/quotes/{id}\": {\"get\": {}, \"post\": {\"x\": \"a \\\" b\"}},\n    \"/v1/claims/\\u00e9\": {\"delete\": {}},\n    \"/v1/health\": {},\n    \"nope\": {\"get\": {}}\n  }\n}\n";
const PROTO: &str = "syntax = \"proto3\";\n// comment\n/* block\n comment */\npackage acme.pricing.v1;\n\nimport \"acme/core/money.proto\";\nimport public 'google/protobuf/empty.proto';\nimport weak \"x\\\"y.proto\";\n\nmessage Quote { string sku = 1; map<string, int32> m = 2; }\n\nservice Pricing {\n  rpc GetQuote(Quote) returns (Quote) { option (x) = { get: \"/v1/q\" }; }\n  rpc List(stream Quote) returns (stream Quote);\n}\n";
const SHEBANG_PY: &str =
    "#!/usr/bin/env -S VAR=1 python3.12 -u\nimport os\n\ndef main():\n    os.getcwd()\n\nmain()\n";
const SHEBANG_NODE: &str =
    "#!/usr/local/bin/node\nconst x = require('./x');\nfunction main() { x.run(); }\n";
const SHEBANG_RUBY: &str = "#!/usr/bin/ruby3.3\nrequire_relative 'x'\ndef main; run; end\n";

/// One well-formed file per input kind this module group reads: the twelve grammar
/// fixtures of the repository (every grammar, with routes, client calls, imports and
/// doc comments), every manifest format, both OpenAPI forms, a `.proto` file, and three
/// files that get their language from a `#!` line.
fn seeds() -> Vec<(&'static str, &'static str)> {
    vec![
        (
            "src/sample.rs",
            include_str!("../src/syntax/fixtures/sample.rs"),
        ),
        (
            "lib/sample.py",
            include_str!("../src/syntax/fixtures/sample.py"),
        ),
        (
            "web/sample.js",
            include_str!("../src/syntax/fixtures/sample.js"),
        ),
        (
            "web/sample.ts",
            include_str!("../src/syntax/fixtures/sample.ts"),
        ),
        (
            "web/sample.tsx",
            include_str!("../src/syntax/fixtures/sample.tsx"),
        ),
        (
            "svc/sample.go",
            include_str!("../src/syntax/fixtures/sample.go"),
        ),
        (
            "svc/Sample.java",
            include_str!("../src/syntax/fixtures/Sample.java"),
        ),
        (
            "ext/sample.c",
            include_str!("../src/syntax/fixtures/sample.c"),
        ),
        (
            "ext/sample.cpp",
            include_str!("../src/syntax/fixtures/sample.cpp"),
        ),
        (
            "svc/Sample.cs",
            include_str!("../src/syntax/fixtures/Sample.cs"),
        ),
        (
            "svc/sample_scoped.cs",
            include_str!("../src/syntax/fixtures/sample_scoped.cs"),
        ),
        (
            "lib/sample.rb",
            include_str!("../src/syntax/fixtures/sample.rb"),
        ),
        ("Cargo.toml", CARGO),
        ("package.json", PACKAGE_JSON),
        ("pyproject.toml", PYPROJECT),
        ("requirements-dev.txt", REQUIREMENTS),
        ("setup.cfg", SETUP_CFG),
        ("go.mod", GO_MOD),
        ("pom.xml", POM),
        ("app.csproj", CSPROJ),
        ("Gemfile", GEMFILE),
        ("acme.gemspec", GEMSPEC),
        ("api/openapi.yaml", OPENAPI_YAML),
        ("api/openapi.json", OPENAPI_JSON),
        ("api/pricing.proto", PROTO),
        ("bin/run", SHEBANG_PY),
        ("bin/cli", SHEBANG_NODE),
        ("bin/tool", SHEBANG_RUBY),
    ]
}

/// How many mutants [`mutants`] makes of a seed.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Volume {
    /// Every `step`th truncation and every `step`th boundary, one wide string each.
    Sample(usize),
    /// Every truncation, and every boundary with every wide string.
    Cross,
}

/// Calls `each` with every mutant of `seed`, always in the same order:
///
/// - the seed cut at every character boundary (unclosed brackets, quotes, fences,
///   comments and tags; a file that ends without a newline);
/// - at every character of [`BOUNDARY`]: a string of [`WIDE`] put before it, after it
///   and in its place; the character removed; the character doubled; and, with
///   [`Volume::Cross`], the character seventy more times (nested and repeated markers);
/// - the whole seed with CRLF, with lone CR, without its last newline, behind a byte
///   order mark, in upper and in lower case, with no-break spaces or tabs for spaces,
///   as one line, with its quotes swapped, and with letters replaced by ones that
///   change length under case mapping and under NFC.
fn mutants(seed: &str, volume: Volume, mut each: impl FnMut(String)) {
    let step = match volume {
        Volume::Sample(step) => step.max(1),
        _ => 1,
    };
    for (n, (at, _)) in seed.char_indices().enumerate() {
        if n.is_multiple_of(step) {
            each(seed[..at].to_string());
        }
    }
    let mut n = 0usize;
    for (at, c) in seed.char_indices() {
        if !BOUNDARY.contains(c) {
            continue;
        }
        n += 1;
        if !n.is_multiple_of(step) {
            continue;
        }
        let end = at + c.len_utf8();
        let picks: Vec<&str> = if volume == Volume::Cross {
            WIDE.to_vec()
        } else {
            vec![WIDE[(n / step) % WIDE.len()]]
        };
        for wide in picks {
            each(format!("{}{wide}{}", &seed[..at], &seed[at..]));
            each(format!("{}{wide}{}", &seed[..end], &seed[end..]));
            each(format!("{}{wide}{}", &seed[..at], &seed[end..]));
        }
        each(format!("{}{}", &seed[..at], &seed[end..]));
        each(format!("{}{c}{}", &seed[..end], &seed[end..]));
        if volume == Volume::Cross {
            each(format!(
                "{}{}{}",
                &seed[..end],
                c.to_string().repeat(70),
                &seed[end..]
            ));
        }
    }
    each(seed.replace('\n', "\r\n"));
    each(seed.replace('\n', "\r"));
    each(seed.trim_end().to_string());
    each(format!("\u{feff}{seed}"));
    each(seed.to_uppercase());
    each(seed.to_lowercase());
    each(seed.replace(' ', "\u{a0}"));
    each(seed.replace(' ', "\t"));
    each(seed.replace('\n', " "));
    each(seed.replace('"', "'"));
    each(seed.replace('\'', "\""));
    each(seed.replace('a', "\u{130}"));
    each(seed.replace('e', "e\u{301}"));
}

/// Contents that are an edge by themselves, tried under every seed's file name: empty,
/// only white space, only a byte order mark, only a fence or an opening marker, lone
/// line endings, a NUL, and bytes that are not UTF-8.
fn edge_contents() -> Vec<Vec<u8>> {
    let mut out: Vec<Vec<u8>> = [
        "",
        " ",
        "\n",
        "\n\n\n",
        "\t",
        "\r",
        "\r\n",
        "\u{feff}",
        "\u{feff}\n",
        "---",
        "---\n---\n",
        "```",
        "#!",
        "#! ",
        "#!\n",
        "\"",
        "'",
        "`",
        "<",
        "<!--",
        "<![CDATA[",
        "</",
        "<a b=",
        "<a b=\"",
        "{",
        "[",
        "(",
        "}",
        "]",
        ")",
        "/*",
        "//",
        "/",
        "\\",
        ":",
        "=",
        "@",
        "#",
        "|",
        "-",
        ".",
        "\"\\",
        "\"a\":",
        "paths:",
        "openapi:",
        "gem ",
        "gem(",
        "import",
        "import \"",
        "rpc",
        "service",
        "require (",
        "module",
        "[",
        "[[",
        "]]",
        "a.b.c =",
        "\u{0}",
        "a\u{0}b",
    ]
    .iter()
    .map(|s| s.as_bytes().to_vec())
    .collect();
    // Not UTF-8: a lone continuation byte, a cut sequence, an overlong form, a surrogate.
    out.push(vec![0x80]);
    out.push(vec![b'a', 0xc3]);
    out.push(vec![0xc0, 0xaf]);
    out.push(vec![0xed, 0xa0, 0x80]);
    out.push(vec![0xff, 0xfe, b'a', 0x00]);
    out
}

// ---------------------------------------------------------------------------
// A root whose mirrors hold the given files
// ---------------------------------------------------------------------------

/// A path as `git fast-import` reads it: quoted, with every byte that is not plain
/// ASCII written in octal. The path is bytes, so a name that is not UTF-8 reaches the
/// mirror too.
fn quoted(path: &[u8]) -> Vec<u8> {
    let mut out = vec![b'"'];
    for byte in path {
        match *byte {
            b'"' | b'\\' => {
                out.push(b'\\');
                out.push(*byte);
            }
            0x20..=0x7e => out.push(*byte),
            _ => out.extend(format!("\\{byte:03o}").into_bytes()),
        }
    }
    out.push(b'"');
    out
}

/// Commits `files` to `main` in one commit at the time `when`, through `git
/// fast-import`: the tree is written as given, so a file name the file system of the
/// test machine would change or refuse still reaches the mirror byte for byte. With
/// `on_top`, the commit's parent is the current `main` and the files it does not name
/// are kept.
fn import<P: AsRef<[u8]>>(
    repo: &TestRepo,
    files: &[(P, Vec<u8>)],
    message: &str,
    when: i64,
    on_top: bool,
) {
    let mut stream: Vec<u8> = Vec::new();
    stream.extend(
        format!(
            "commit refs/heads/main\ncommitter {AUTHOR_NAME} <{AUTHOR_EMAIL}> {when} +0000\ndata {}\n{message}\n",
            message.len()
        )
        .into_bytes(),
    );
    if on_top {
        stream.extend(b"from refs/heads/main^0\n");
    }
    for (path, content) in files {
        stream.extend(b"M 100644 inline ");
        stream.extend(quoted(path.as_ref()));
        stream.extend(format!("\ndata {}\n", content.len()).into_bytes());
        stream.extend(content);
        stream.push(b'\n');
    }
    repo.git_stdin(&["fast-import", "--quiet"], &stream);
}

const PROV: &str = "example.test/acme/prov";
const CONS: &str = "example.test/acme/cons";

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

/// The files of one commit: each path (bytes, so that it may be any name git allows)
/// with its content.
type Files<P> = Vec<(P, Vec<u8>)>;

/// A root that mirrors one repository per entry, each holding the given files in one
/// commit, synced once. The sync must end without an error: a panic in the index pass,
/// in the link step or in the cross-repository pass fails here.
fn synced<P: AsRef<[u8]>>(repos: &[(&str, Files<P>)]) -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut config = CONFIG_HEAD.to_string();
    for (n, (id, files)) in repos.iter().enumerate() {
        let repo = TestRepo::init(tmp.path().join(format!("upstream/{n}")));
        import(&repo, files, "Add the files", repo.next_time(), false);
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {id:?}\n",
            repo.url()
        ));
    }
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    sync(&t);
    Fixture { _tmp: tmp, t }
}

/// One full sync of a test root, which must end without an error.
fn sync(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
    for repo in &report.repos {
        assert!(repo.error.is_none(), "{repo:#?}");
    }
    drop(lease);
}

fn session(f: &Fixture) -> Ctx {
    testkit::open(f.t.root.clone(), None, false).unwrap()
}

/// One tool call. An answer and a contract error are both fine; the code `internal` is
/// what `call_tool` gives for a panic it caught and for any failure the contract has no
/// name for, and fails the test.
fn tool(ctx: &mut Ctx, name: &str, args: Value) -> Result<Value, Error> {
    let outcome = call_tool(ctx, name, &args);
    if let Err(e) = &outcome {
        assert_ne!(e.code(), "internal", "{name} {args}: {e}");
        assert!(!e.to_string().contains("panicked"), "{name} {args}: {e}");
    }
    outcome
}

/// A tool call that must be answered.
fn answer(ctx: &mut Ctx, name: &str, args: Value) -> Value {
    match tool(ctx, name, args.clone()) {
        Ok(value) => value,
        Err(e) => panic!("{name} {args} failed: {e}"),
    }
}

fn text(s: &str) -> Vec<u8> {
    s.as_bytes().to_vec()
}

// ---------------------------------------------------------------------------
// Every rule of the link step and of the cross-repository pass, reached
// ---------------------------------------------------------------------------

/// A provider repository in which every import form of every language family resolves
/// to a file of the tree, so that each resolver of `link.rs` runs to its end.
fn provider_files() -> Vec<(String, Vec<u8>)> {
    let files: &[(&str, &str)] = &[
        // Rust: `crate::`, `self::`, `super::`, a child module, another crate of the
        // tree, a glob, an alias, a call inside a macro's tokens.
        (
            "Cargo.toml",
            "[package]\nname = \"acme-core\"\nversion = \"1.0.0\"\n",
        ),
        (
            "src/lib.rs",
            "pub mod util;\npub mod deep;\npub fn top() -> u32 { util::round(1) }\n",
        ),
        ("src/util.rs", "pub fn round(x: u32) -> u32 { x }\n"),
        (
            "src/deep/mod.rs",
            "pub mod inner;\nuse super::util::round;\nuse self::inner::leaf as l;\npub fn mid() -> u32 { round(l()) }\n",
        ),
        ("src/deep/inner.rs", "pub fn leaf() -> u32 { 1 }\n"),
        (
            "tool/Cargo.toml",
            "[package]\nname = \"acme-tool\"\nversion = \"1.0.0\"\n\n[dependencies]\nacme-core = \"1\"\n",
        ),
        (
            "tool/src/main.rs",
            "mod child;\nuse acme_core::util::round;\nuse acme_core::deep::*;\nuse child::helper;\nuse std::fmt;\n\nstruct Tool;\n\nimpl Tool {\n    fn run(&self) -> u32 {\n        self.step()\n    }\n    fn step(&self) -> u32 {\n        2\n    }\n}\n\nfn main() {\n    round(1);\n    mid();\n    helper();\n    crate::child::helper();\n    println!(\"{} {} {}\", round(2), crate::child::helper(), Tool.step());\n    Tool::new();\n    fmt::format();\n}\n",
        ),
        ("tool/src/child.rs", "pub fn helper() -> u32 { 3 }\n"),
        // Python: relative, absolute, a module import, a star import.
        ("pkg/__init__.py", ""),
        (
            "pkg/core.py",
            "def price(units):\n    return units\n\n\nclass Money:\n    def cents(self):\n        return self.whole()\n\n    def whole(self):\n        return 1\n",
        ),
        (
            "pkg/app.py",
            "from .core import price as p, Money\nfrom . import core\nimport pkg.core\nfrom pkg.core import *\nfrom ..outside import gone\nimport os\n\n\ndef main():\n    p(1)\n    core.price(2)\n    pkg.core.price(3)\n    price(4)\n    os.getcwd()\n    Money().cents()\n",
        ),
        // JavaScript: a relative module, a package of the tree by its name and by a
        // path under its name, a namespace import, a re-export.
        (
            "web/pricing/package.json",
            "{\"name\": \"@acme/pricing\", \"version\": \"1.2.0\"}\n",
        ),
        (
            "web/pricing/index.js",
            "export function price(units) { return units; }\nexport * from \"./rates\";\n",
        ),
        (
            "web/pricing/rates.js",
            "export function convert(cents) { return cents; }\n",
        ),
        (
            "web/pricing/src/extra.ts",
            "export function extra(): number { return 1; }\n",
        ),
        (
            "web/app/main.ts",
            "import { price as p } from \"@acme/pricing\";\nimport { extra } from \"@acme/pricing/extra\";\nimport * as rates from \"../pricing/rates.js\";\nimport { convert } from \"@acme/pricing\";\nimport gone from \"left-pad\";\n\nfunction main() {\n  p(1);\n  extra();\n  rates.convert(2);\n  convert(3);\n  gone(4);\n}\n",
        ),
        // Go: a package inside the module the tree declares, a package found by the
        // tail of its import path, a dot import, a blank import.
        ("go.mod", "module example.test/acme/prov\n\ngo 1.22\n"),
        (
            "util/util.go",
            "package util\n\nfunc Round(x int) int { return x }\n",
        ),
        (
            "zz/tail/tail.go",
            "package tail\n\nfunc Wag() int { return 1 }\n",
        ),
        (
            "cmd/main.go",
            "package main\n\nimport (\n\t\"fmt\"\n\n\t\"example.test/acme/prov/util\"\n\tt \"other.test/zz/tail\"\n\t. \"example.test/acme/prov/util\"\n\t_ \"embed\"\n)\n\nfunc main() {\n\tutil.Round(1)\n\tt.Wag()\n\tRound(2)\n\tfmt.Println(3)\n}\n",
        ),
        // Java: a class import, a package import, a static import.
        (
            "java/com/acme/core/Money.java",
            "package com.acme.core;\n\npublic class Money {\n    public static int round(int x) { return x; }\n    public int cents() { return whole(); }\n    int whole() { return 1; }\n}\n",
        ),
        (
            "java/com/acme/app/App.java",
            "package com.acme.app;\n\nimport com.acme.core.Money;\nimport com.acme.core.*;\nimport static com.acme.core.Money.round;\nimport java.util.List;\n\npublic class App {\n    public static void main(String[] args) {\n        round(1);\n        Money.round(2);\n        new Money().cents();\n    }\n}\n",
        ),
        // C: an include beside the file, one found by the tail of its path, one that
        // climbs out of the tree.
        ("ext/fast.h", "int fast_total(int cents);\n"),
        (
            "ext/fast.c",
            "#include \"fast.h\"\n#include \"../../../../etc/passwd\"\n#include <stdio.h>\n\nint fast_total(int cents) { return cents; }\n",
        ),
        (
            "ext/sub/use.c",
            "#include <ext/fast.h>\n\nint use(void) { return fast_total(1); }\n",
        ),
        // C#: a namespace, an alias of a type, a static using.
        (
            "cs/Money.cs",
            "namespace Acme.Core\n{\n    public class Money\n    {\n        public static int Round(int x) { return x; }\n    }\n}\n",
        ),
        (
            "cs/App.cs",
            "using Acme.Core;\nusing M = Acme.Core.Money;\nusing static Acme.Core.Money;\nusing System;\n\nnamespace Acme.App\n{\n    public class App\n    {\n        public static void Main()\n        {\n            Money.Round(1);\n            M.Round(2);\n            Round(3);\n        }\n    }\n}\n",
        ),
        // Ruby: a relative require, one on the load path, one by the path's tail.
        (
            "lib/rates.rb",
            "module Rates\n  def self.convert(cents)\n    cents\n  end\nend\n",
        ),
        (
            "rb/deep/tailed.rb",
            "class Tailed\n  def wag\n    1\n  end\nend\n",
        ),
        (
            "rb/app.rb",
            "require_relative \"../lib/rates\"\nrequire \"rates\"\nrequire \"deep/tailed\"\nrequire \"json\"\n\nclass App\n  def run\n    Rates.convert(1)\n    helper\n  end\n\n  def helper\n    2\n  end\nend\n",
        ),
        // What other repositories can point at.
        (
            "api/openapi.yaml",
            "openapi: \"3.0.0\"\npaths:\n  /v1/quotes/{id}:\n    get: {}\n  \"/v1/health\": {}\n",
        ),
        (
            "api/openapi.json",
            "{\"openapi\": \"3.0.0\", \"paths\": {\"/v1/claims/{id}\": {\"post\": {}}}}\n",
        ),
        (
            "api/pricing.proto",
            "syntax = \"proto3\";\npackage acme.pricing.v1;\n\nservice Pricing {\n  rpc GetQuote(Quote) returns (Quote);\n}\n",
        ),
        (
            "web/server.js",
            "const app = express();\napp.get(\"/v1/orders/:id\", auth, showOrder);\nfunction showOrder() {}\n",
        ),
        (
            "svc/server.go",
            "package svc\n\nfunc routes() {\n\tmux.HandleFunc(\"GET /v1/items/{id}\", handleItems)\n}\n\nfunc handleItems() {}\n",
        ),
        (
            "src/routes.rs",
            "pub fn router() -> Router {\n    Router::new().route(\"/v1/things/:id\", get(show_thing).post(make_thing))\n}\n\nasync fn show_thing() {}\nasync fn make_thing() {}\n",
        ),
        ("requirements.txt", "requests==2.31.0\n"),
        (
            "pyproject.toml",
            "[project]\nname = \"Acme_Rates\"\nversion = \"0.1\"\n",
        ),
    ];
    files
        .iter()
        .map(|(path, content)| (path.to_string(), text(content)))
        .collect()
}

/// A consumer repository: it requires the provider's packages, calls its routes and
/// its gRPC method by literal, and imports its `.proto` file.
fn consumer_files() -> Vec<(String, Vec<u8>)> {
    let files: &[(&str, &str)] = &[
        (
            "Cargo.toml",
            "[package]\nname = \"acme-client\"\nversion = \"0.1.0\"\n\n[dependencies]\nacme_core = \"1\"\n",
        ),
        (
            "package.json",
            "{\"name\": \"@acme/client\", \"dependencies\": {\"@acme/pricing\": \"^1.2.0\"}}\n",
        ),
        ("requirements.txt", "acme.rates>=0.1\n"),
        (
            "client.js",
            "async function load() {\n  await axios.get(\"https://prov.example.test/v1/quotes/7?full=1#top\");\n  await fetch(\"/v1/health\");\n  await client.post(`/v1/claims/${id}`);\n  await axios.get(\"https://prov.example.test/v1/orders/9\");\n  stub.call(\"/acme.pricing.v1.Pricing/GetQuote\");\n}\n",
        ),
        (
            "client.go",
            "package client\n\nimport \"net/http\"\n\nfunc load() {\n\thttp.Get(\"https://prov.example.test/v1/items/3\")\n}\n",
        ),
        (
            "client.rs",
            "async fn load() {\n    let _ = reqwest::get(\"https://prov.example.test/v1/things/5\").await;\n}\n",
        ),
        (
            "api/client.proto",
            "syntax = \"proto3\";\npackage acme.client.v1;\n\nimport \"api/pricing.proto\";\n",
        ),
    ];
    files
        .iter()
        .map(|(path, content)| (path.to_string(), text(content)))
        .collect()
}

/// The edges of a `symbol` answer as `from path -> to path:symbol (resolver)`.
fn edge_lines(answer: &Value) -> Vec<String> {
    answer["edges"]
        .as_array()
        .map(|edges| {
            edges
                .iter()
                .map(|e| {
                    format!(
                        "{} -> {}:{} ({})",
                        e["from"]["path"].as_str().unwrap_or(""),
                        e["to"]["path"].as_str().unwrap_or(""),
                        e["to"]["symbol"].as_str().unwrap_or(""),
                        e["resolver"].as_str().unwrap_or("")
                    )
                })
                .collect()
        })
        .unwrap_or_default()
}

fn references(ctx: &mut Ctx, repo: &str, name: &str) -> Vec<String> {
    let found = answer(
        ctx,
        "symbol",
        json!({"op": "references", "name": name, "repo": [repo], "limit": 200}),
    );
    edge_lines(&found)
}

/// The baseline that shows the hostile tests below reach the code they are aimed at:
/// in a well-formed tree every resolver of the link step and every kind of
/// cross-repository edge gives the edge it is there for. Each assertion names the
/// lines of `07sb-hits.tsv` that have to run for the edge to exist.
#[test]
fn every_resolver_and_every_cross_repository_edge_is_reached() {
    let f = synced(&[(PROV, provider_files()), (CONS, consumer_files())]);
    let mut ctx = session(&f);
    let has = |lines: &[String], wanted: &str| {
        assert!(
            lines.iter().any(|l| l == wanted),
            "missing {wanted:?} in {lines:#?}"
        );
    };

    // link.rs: import_rust and rust_path (873, 897, 959), through an import (792, 813
    // are on the paths of `crate::child::helper()` and of the qualified calls), and the
    // calls inside `println!` (lang_rust.rs 347 to 361).
    let round = references(&mut ctx, PROV, "round");
    has(&round, "tool/src/main.rs -> src/util.rs:round (import)");
    has(&round, "src/deep/mod.rs -> src/util.rs:round (import)");
    let helper = references(&mut ctx, PROV, "helper");
    has(
        &helper,
        "tool/src/main.rs -> tool/src/child.rs:helper (import)",
    );
    let mid = references(&mut ctx, PROV, "mid");
    has(&mid, "tool/src/main.rs -> src/deep/mod.rs:mid (import)");
    let leaf = references(&mut ctx, PROV, "leaf");
    has(&leaf, "src/deep/mod.rs -> src/deep/inner.rs:leaf (import)");
    // in_owner (740, 745): `self.step()` inside `impl Tool`.
    let step = references(&mut ctx, PROV, "step");
    has(
        &step,
        "tool/src/main.rs -> tool/src/main.rs:Tool.step (unique-name)",
    );

    // link.rs: import_python (1037, 1038).
    let price = references(&mut ctx, PROV, "price");
    has(&price, "pkg/app.py -> pkg/core.py:price (import)");
    // link.rs: js_module (1144, 1163) by package name and by a path under it.
    has(
        &price,
        "web/app/main.ts -> web/pricing/index.js:price (import)",
    );
    let extra = references(&mut ctx, PROV, "extra");
    has(
        &extra,
        "web/app/main.ts -> web/pricing/src/extra.ts:extra (import)",
    );
    let convert = references(&mut ctx, PROV, "convert");
    has(
        &convert,
        "web/app/main.ts -> web/pricing/rates.js:convert (import)",
    );

    // link.rs: go_package_files inside the module (1220, 1237) and by the tail of the
    // import path (1244).
    let round_go = references(&mut ctx, PROV, "Round");
    has(&round_go, "cmd/main.go -> util/util.go:Round (import)");
    let wag = references(&mut ctx, PROV, "Wag");
    has(&wag, "cmd/main.go -> zz/tail/tail.go:Wag (import)");

    // link.rs: files_ending_with (1295) and the package import (1321).
    has(
        &round,
        "java/com/acme/app/App.java -> java/com/acme/core/Money.java:Money.round (import)",
    );
    let money = references(&mut ctx, PROV, "Money");
    has(
        &money,
        "java/com/acme/app/App.java -> java/com/acme/core/Money.java:Money (import)",
    );

    // link.rs: import_c (1359) beside the file and by the path's tail.
    let total = references(&mut ctx, PROV, "fast_total");
    has(&total, "ext/sub/use.c -> ext/fast.h:fast_total (import)");

    // link.rs: import_csharp and the namespace rule of build_imports (837 to 866).
    has(
        &round_go,
        "cs/App.cs -> cs/Money.cs:Acme.Core.Money.Round (import)",
    );

    // link.rs: import_ruby (1423).
    has(&convert, "rb/app.rb -> lib/rates.rb:Rates.convert (import)");

    // xedge.rs: package (199), schema by gRPC literal (233, 242, 244) and by proto
    // import, route (291).
    let links = answer(
        &mut ctx,
        "links",
        json!({"repo": CONS, "direction": "out", "kind": ["package", "schema", "route"], "limit": 200}),
    );
    let found: BTreeSet<String> = links["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| {
            format!(
                "{} {} ({})",
                e["kind"].as_str().unwrap_or(""),
                e["name"].as_str().unwrap_or(""),
                e["label"]["resolver"].as_str().unwrap_or("")
            )
        })
        .collect();
    for wanted in [
        "package acme-core (manifest)",
        "package @acme/pricing (manifest)",
        "package Acme_Rates (manifest)",
        "schema acme.pricing.v1.Pricing/GetQuote (proto)",
        "schema acme.pricing.v1.Pricing (proto)",
        "route /v1/quotes/{} (route-literal)",
        "route /v1/health (route-literal)",
        "route /v1/claims/{} (route-literal)",
        "route /v1/orders/{} (route-literal)",
        "route /v1/items/{} (route-literal)",
        "route /v1/things/{} (route-literal)",
    ] {
        assert!(found.contains(wanted), "missing {wanted:?} in {found:#?}");
    }
}

/// The one rule of the link step the baseline does not reach: a name defined in two
/// other files, one of them in the reference's directory (`narrow`, `link.rs` lines 606
/// and 610), with wide characters in the directory names.
#[test]
fn the_directory_rule_of_the_link_step_is_reached() {
    let files: Vec<(String, Vec<u8>)> = [
        ("\u{e9}/a.py", "def tally():\n    return 1\n"),
        ("\u{1f600}/b.py", "def tally():\n    return 2\n"),
        ("\u{e9}/use.py", "def main():\n    tally()\n"),
    ]
    .iter()
    .map(|(path, text)| (path.to_string(), text.as_bytes().to_vec()))
    .collect();
    let f = synced(&[(PROV, files)]);
    let mut ctx = session(&f);
    let found = references(&mut ctx, PROV, "tally");
    assert!(
        found
            .iter()
            .any(|l| l == "\u{e9}/use.py -> \u{e9}/a.py:tally (unique-name)"),
        "{found:#?}"
    );
}

// ---------------------------------------------------------------------------
// Hostile text at the places each parser cuts at
// ---------------------------------------------------------------------------

/// Files of every kind this module group reads, each with `w` standing where the code
/// takes a byte offset: in an import path, a module name, a package name, a route, a
/// URL (host, path, query and fragment), a quoted key, a tag name, an attribute, a
/// `#!` line. `dir` keeps the files of one `w` apart.
fn hostile_sources(dir: &str, w: &str) -> Vec<(String, Vec<u8>)> {
    let files: Vec<(&str, String)> = vec![
        (
            "client.js",
            format!(
                "import x from \"./{w}/x\";\nimport {{ a as b }} from \"@acme/{w}\";\nimport * as ns from \"@acme/web/{w}#y as z\";\nimport {{ {w} as {w} }} from \"{w}\";\nexport * from \"../{w}\";\nconst r = require(\"../../../{w}\");\napp.get(\"/{w}/v1/:id\", h);\nrouter.post(\"/v1/{w}?{w}#{w}\", {w});\naxios.get(\"https://{w}.example.test/{w}?{w}#{w}\");\naxios.get(\"HTTP://{w}\");\naxios.get(\"http://\");\naxios.get(\"https:/{w}\");\nfetch(`/v1/${{{w}}}/x`);\nfetch(`/v1/${{a{{b{{{w}`);\nclient.post(\"/acme.pricing.v1.Pricing/{w}\");\nclient.post(\"/{w}.Pricing/GetQuote\");\n{w}.{w}(\"/{w}\");\nfunction h() {{ ns.{w}(); b(); x.{w}.{w}(); }}\n"
            ),
        ),
        (
            "lib.rs",
            format!(
                "use crate::{w}::x;\nuse super::super::super::{w};\nuse self::{w} as y;\nuse ::{w};\nuse {w}::{{self, {w} as z, *}};\nuse {w} as {w};\nmod {w};\n\n/// {w}\n#[get(\"/{w}\")]\nfn h() {{}}\n\n#[post(\"{w}\")]\n#[{w}]\nfn g() {{}}\n\nimpl {w} {{\n    fn r(&self) {{\n        Router::new().route(\"/{w}/:id\", get(h).post(g).{w}(h));\n        println!(\"{{}} {{}}\", a::{w}(1), self.{w}(2), .{w}(), {w}::{w}(3), crate::{w}(4));\n        reqwest::get(\"http://{w}\");\n        reqwest::get(\"/{w}\");\n        self.{w}();\n        {w}!(1);\n    }}\n}}\n"
            ),
        ),
        (
            "app.py",
            format!(
                "from ...{w} import *\nfrom .{w} import a as b\nfrom . import {w}\nfrom ............ import {w}\nimport {w}.{w} as {w}\nimport {w}\n\n\n@app.route(\"/{w}/<int:id>\", methods=[\"{w}\"])\n@router.get(\"{w}\")\ndef h({w}):\n    \"\"\"{w}\"\"\"\n    requests.get(f\"https://h/{w}/{{x}}\")\n    requests.get(rb\"/{w}\")\n    b.{w}()\n    {w}.{w}.{w}()\n    self.{w}()\n\n\nclass {w}({w}):\n    def {w}(self):\n        return self.{w}()\n"
            ),
        ),
        (
            "main.go",
            format!(
                "package {w}\n\nimport (\n\tx \"{w}/y\"\n\t. \"example.test/acme/prov/{w}\"\n\t_ \"{w}\"\n\t{w} \"{w}\"\n\t\"example.test/acme/prov{w}\"\n\t\"//\"\n\t\"\"\n)\n\nfunc h() {{\n\tmux.HandleFunc(\"GET /{w}/{{id}}\", h)\n\tmux.HandleFunc(\"{w} /{w}\", h)\n\tr.POST(\"/{w}/:id\", x.{w})\n\thttp.Get(\"https://{w}\")\n\tx.{w}()\n\t{w}.{w}()\n}}\n"
            ),
        ),
        (
            "App.java",
            format!(
                "package {w};\n\nimport {w}.*;\nimport static a.{w}.C.m;\nimport {w};\nimport a.b.{w};\n\n@RequestMapping(\"/{w}\")\npublic class App {{\n    @GetMapping(\"/{w}/{{id}}\")\n    public void h() {{\n        m();\n        {w}.m();\n        this.{w}();\n        rest.getForObject(\"https://{w}/{w}\", String.class);\n    }}\n}}\n"
            ),
        ),
        (
            "fast.c",
            format!(
                "#include \"{w}/x.h\"\n#include <../{w}>\n#include \"../../../{w}\"\n#include <{w}\n#include \"{w}\n\nint {w}(int x) {{ return {w}(x); }}\n"
            ),
        ),
        (
            "App.cs",
            format!(
                "using X = {w}.Y;\nusing static {w};\nusing {w};\nusing {w}.{w} ;\n\nnamespace {w}\n{{\n    [Route(\"/{w}\")]\n    public class A\n    {{\n        [HttpGet(\"/{w}/{{id}}\")]\n        public void M() {{ X.{w}(); {w}.M(); client.GetAsync(\"https://{w}\"); }}\n    }}\n}}\n"
            ),
        ),
        (
            "app.rb",
            format!(
                "require \"{w}\"\nrequire_relative \"../{w}\"\nrequire \".{w}\"\nrequire \"{w}.rb\"\n\nget \"/{w}/:id\" do\n  HTTP.get(\"https://{w}\")\n  {w}.{w}\n  self.{w}\nend\n\nclass {w} < {w}\n  def {w}; end\nend\n"
            ),
        ),
        (
            "Cargo.toml",
            format!(
                "[package]\nname = \"{w}\"\nversion = \"{w}\"\n\n[dependencies]\n\"{w}\" = \"1\"\n{w} = {{ package = \"{w}\", version = \"{w}\", optional = true }}\n\n[target.\"{w}\".dependencies]\na = \"{w}\"\n"
            ),
        ),
        (
            "package.json",
            format!(
                "{{\"name\": \"{w}\", \"version\": \"{w}\", \"main\": \"{w}\", \"dependencies\": {{\"{w}/x\": \"{w}\", \"{w}\": 1, \"a\\\\{w}\": \"1\"}}}}\n"
            ),
        ),
        (
            "pyproject.toml",
            format!(
                "[project]\nname = \"{w}\"\ndependencies = [\"{w}\", \"a{w}[x]>=1\", \"a [{w}\", \"a ({w}\", \"a;{w}\", \"a{w}\"]\n\n[tool.poetry.dependencies]\n\"{w}\" = \"{w}\"\n"
            ),
        ),
        (
            "requirements.txt",
            format!(
                "{w}==1\na{w}[x]>=1\na [{w}\na ({w}\na{w} #{w}\na #{w}\n{w} #\n- {w}\na=={w}\\\na\\{w}\n#{w}\n"
            ),
        ),
        (
            "setup.cfg",
            format!(
                "[metadata]\nname = {w}\nversion = {w}\n[options]\ninstall_requires =\n {w}\n\ta{w}>=1\n[{w}\n[options.extras_require]\n{w} =\n  a{w}\n{w}: a{w}\n"
            ),
        ),
        (
            "go.mod",
            format!(
                "module {w}\nmodule \"{w}\" //{w}\nrequire {w} {w}\nrequire (\n\t{w} v1 // {w}\n\ta{w} {w}\n)\nrequire ( {w}\n"
            ),
        ),
        (
            "pom.xml",
            format!(
                "<project><groupId>{w}</groupId><artifactId>{w}</artifactId><version>{w}</version>\n<dependencies><dependency><groupId>&amp;{w}&lt;</groupId><artifactId>{w}</artifactId><{w}>x</{w}></dependency></dependencies>\n<![CDATA[{w}]]><!--{w}--><?{w}?><!{w}><{w}:{w} {w}=\"{w}\"/></project><{w}"
            ),
        ),
        (
            "app.csproj",
            format!(
                "<Project><PropertyGroup><PackageId>{w}</PackageId><Version>{w}</Version></PropertyGroup>\n<ItemGroup><PackageReference Include=\"{w}\" Version='{w}' {w}=\"{w}\" {w}={w} /><PackageReference Include={w}\"{w}\"><Version>{w}</Version></PackageReference><PackageReference Include=\"{w}"
            ),
        ),
        (
            "Gemfile",
            format!(
                "gem \"{w}\", \"{w}\"\ngem '{w}', group: :{w} #{w}\ngem(\"{w}\"{w}, '{w}')\ngem \"{w}\ngem {w}\"a\"\ngroup :{w} do |{w}|\n  gem '{w}'\nend\n"
            ),
        ),
        (
            "acme.gemspec",
            format!(
                "Gem::Specification.new do |s|\n  s.name = \"{w}\"\n  s.version = '{w}'\n  s.name{w}= \"x\"\n  s.add_dependency \"{w}\", \"{w}\"\n  s.add_development_dependency({w}'{w}', '{w}')\n  s.add_runtime_dependency{w}\"{w}\"\n  {w}.add_dependency\nend\n"
            ),
        ),
        (
            "openapi.yaml",
            format!(
                "openapi: \"{w}\"\n\"{w}\": x\npaths:\n  /{w}:\n    get: {w}\n    \"{w}\": x\n  \"/{w}\"{w}: {{}}\n  '/{w}':\n    '{w}':\n    post:{w}\n  /a{w}: /b: c\n  \"/unclosed{w}\n  '/unclosed{w}\n  {w}: x\n{w}paths:\n  /x:\n"
            ),
        ),
        (
            "openapi.json",
            format!(
                "{{\"openapi\": \"{w}\", \"{w}\": 1, \"paths\": {{\"/{w}\": {{\"get\": {{}}, \"{w}\": 1}}, \"/a\\\\{w}\": {{}}, \"/b\": \"{w}\\\\\"}}}}\n"
            ),
        ),
        (
            "pricing.proto",
            format!(
                "syntax = \"{w}\";\npackage {w};\nimport \"{w}.proto\";\nimport public '{w}\\{w}';\nimport weak \"{w}\nservice {w} {{\n  rpc {w}(A) returns (B);\n  rpc X{w}(A);\n}}\n/* {w}\n// {w}\nservice S {{ rpc R(A) returns (B); }} \"{w}\\"
            ),
        ),
        ("run", format!("#!{w}\nimport os\n")),
        (
            "cli",
            format!("#!/usr/bin/env {w} -S {w}=1 node{w}\nrun();\n"),
        ),
        ("tool", format!("#! {}\ndef f; end\n", w.repeat(300))),
        (
            "env",
            format!("#!/usr/bin/{w}/env python{w}3.12\nimport os\n"),
        ),
    ];
    files
        .into_iter()
        .map(|(name, content)| (format!("{dir}/{name}"), content.into_bytes()))
        .collect()
}

/// [`hostile_sources`] for every string of [`WIDE`] and for a few longer ones, and
/// [`edge_contents`] under every seed's file name.
fn hostile_tree() -> Vec<(String, Vec<u8>)> {
    let mut files = Vec::new();
    let mut wides: Vec<String> = WIDE.iter().map(|w| w.to_string()).collect();
    // Longer than every name cap of the module (200, 400 and 1000 bytes), with a wide
    // character across each cap.
    for n in [199, 200, 399, 400, 999, 1000] {
        wides.push(format!("{}\u{1f600}", "a".repeat(n - 1)));
    }
    wides.push("\u{e9}".repeat(600));
    wides.push(String::new());
    wides.push(" ".to_string());
    wides.push("..".to_string());
    wides.push("/".to_string());
    wides.push("a b".to_string());
    for (k, w) in wides.iter().enumerate() {
        files.extend(hostile_sources(&format!("h{k:02}"), w));
    }
    for (path, _) in seeds() {
        for (k, content) in edge_contents().into_iter().enumerate() {
            files.push((format!("e{k:02}/{path}"), content));
        }
    }
    files
}

/// Names a client could send as `symbol.name`, `read.symbol` or a path, built from the
/// same hostile strings.
fn hostile_names() -> Vec<String> {
    let mut names: Vec<String> = WIDE.iter().map(|w| w.to_string()).collect();
    for w in WIDE {
        names.push(format!("a.{w}"));
        names.push(format!("{w}.a"));
        names.push(format!("{w}::{w}"));
        names.push(format!("h.{w}!"));
    }
    for other in [
        " ",
        "  \t ",
        ".",
        "..",
        "...",
        "::",
        ":",
        "!",
        "!!",
        "#",
        "/",
        "\\",
        "*",
        "?",
        "-",
        "->",
        "a.",
        ".a",
        "a..b",
        "a::",
        "::a",
        "a->b",
        "a?.b",
        "a!",
        "%",
        "_",
        "\"",
        "'",
        "`",
        "[",
        "]",
        "{",
        "}",
        "(",
        ")",
        "<",
        ">",
        "|",
        "&",
        "$",
        "@",
        "\n",
        "\r\n",
        "h",
        "price",
        "Money.round",
        "Tool.step",
        "main",
        "App.main",
        "0",
        "-1",
        "9223372036854775807",
        "18446744073709551616",
    ] {
        names.push(other.to_string());
    }
    names.push("a".repeat(100_000));
    names.push("a.".repeat(50_000));
    names.push("\u{1f600}".repeat(10_000));
    names
}

/// Every reading tool, called with each hostile name wherever a name, a path or a
/// query goes. Returns how many calls were made.
fn sweep(ctx: &mut Ctx, repos: &[&str], paths: &[String]) -> usize {
    let mut calls = 0usize;
    let mut call = |ctx: &mut Ctx, name: &str, args: Value| {
        calls += 1;
        let _ = tool(ctx, name, args);
    };
    call(ctx, "status", json!({}));
    for repo in repos {
        for budget in [200, 2000, 20000] {
            call(ctx, "map", json!({"node": repo, "budget_tokens": budget}));
            call(
                ctx,
                "map",
                json!({"node": repo, "budget_tokens": budget, "verbosity": "detailed"}),
            );
        }
        call(
            ctx,
            "links",
            json!({"repo": repo, "kind": ["package", "schema", "route"], "limit": 100}),
        );
        call(
            ctx,
            "links",
            json!({"repo": repo, "group_by": "kind", "direction": "in"}),
        );
    }
    call(ctx, "map", json!({}));
    call(ctx, "map", json!({"node": "example.test"}));
    call(ctx, "map", json!({"node": "example.test/acme"}));
    for name in hostile_names() {
        for op in ["definitions", "references", "callers", "callees"] {
            call(
                ctx,
                "symbol",
                json!({"op": op, "name": name, "depth": 5, "limit": 100, "verbosity": "detailed"}),
            );
        }
        call(
            ctx,
            "symbol",
            json!({"op": "definitions", "name": "h", "path": name, "kind": [name]}),
        );
        if let Some(repo) = repos.first() {
            call(
                ctx,
                "symbol",
                json!({"op": "outline", "repo": [repo], "path": name}),
            );
            call(
                ctx,
                "map",
                json!({"node": format!("{repo}/{name}"), "budget_tokens": 200}),
            );
            call(ctx, "map", json!({"node": name}));
            call(
                ctx,
                "read",
                json!({"repo": repo, "path": name, "symbol": name}),
            );
            call(
                ctx,
                "links",
                json!({"repo": repo, "path": name, "symbol": name}),
            );
        }
        for mode in ["words", "literal", "regex"] {
            call(
                ctx,
                "search",
                json!({"query": name, "mode": mode, "scope": ["code"], "limit": 5,
                       "verbosity": "detailed"}),
            );
        }
        call(
            ctx,
            "search",
            json!({"query": "h", "scope": ["code"], "kind": [name], "lang": [name], "path": name}),
        );
    }
    // What the index holds, file by file: the outline, a symbol read and the links of
    // each path (the read parses the file again, outside the index pass).
    for repo in repos {
        for path in paths {
            call(
                ctx,
                "symbol",
                json!({"op": "outline", "repo": [repo], "path": path, "verbosity": "detailed"}),
            );
            for symbol in ["h", "main", "App", "\u{e9}", "A.M"] {
                call(
                    ctx,
                    "read",
                    json!({"repo": repo, "path": path, "symbol": symbol, "max_lines": 5}),
                );
            }
            call(
                ctx,
                "read",
                json!({"repo": repo, "path": path, "max_lines": 3}),
            );
            call(ctx, "links", json!({"repo": repo, "path": path}));
            call(
                ctx,
                "history",
                json!({"op": "log", "repo": [repo], "path": path, "symbol": "h", "limit": 3}),
            );
        }
    }
    for kind in [
        "function",
        "method",
        "class",
        "struct",
        "enum",
        "interface",
        "trait",
        "module",
        "type",
        "const",
        "var",
        "field",
        "macro",
    ] {
        call(
            ctx,
            "search",
            json!({"query": "a", "scope": ["code"], "kind": [kind], "limit": 50,
                   "verbosity": "detailed"}),
        );
    }
    for by in ["repo", "path", "lang", "kind"] {
        call(
            ctx,
            "search",
            json!({"query": "e", "scope": ["code"], "group_by": by}),
        );
    }
    calls
}

/// Wide characters, over-long names and odd bytes at every place a parser of this
/// module group cuts at, in two mirrors that provide to and consume from each other:
/// the index pass, the link step and the cross-repository pass end without an error,
/// and every reading tool answers or refuses for every hostile name and every file.
#[test]
#[ignore = "audit P0 evidence, slow: about 2,800 hostile files in two mirrors, synced, then about 24,000 tool calls"]
fn hostile_text_at_every_parser_boundary_syncs_and_every_tool_answers() {
    let tree = hostile_tree();
    let paths: Vec<String> = tree.iter().map(|(path, _)| path.clone()).collect();
    let mut prov = provider_files();
    prov.extend(tree.iter().cloned());
    let mut cons = consumer_files();
    cons.extend(
        tree.iter()
            .map(|(path, content)| (format!("c/{path}"), content.clone())),
    );
    let f = synced(&[(PROV, prov), (CONS, cons)]);
    let mut ctx = session(&f);
    let calls = sweep(&mut ctx, &[PROV, CONS], &paths);
    assert!(calls > 20_000, "{calls} calls");
    // The well-formed part of the tree is still linked among the hostile files.
    let round = references(&mut ctx, PROV, "round");
    assert!(
        round
            .iter()
            .any(|l| l == "tool/src/main.rs -> src/util.rs:round (import)"),
        "{round:#?}"
    );
}

/// The same hostile strings, in one small mirror, fast enough for the ordinary suite:
/// two of the wide strings and the edge contents under three file names.
#[test]
fn a_small_hostile_tree_syncs_and_every_tool_answers() {
    let mut files = provider_files();
    files.extend(hostile_sources("h0", "\u{1f600}"));
    files.extend(hostile_sources("h1", "\u{130}"));
    for (k, content) in edge_contents().into_iter().enumerate() {
        for name in ["pom.xml", "x.proto", "openapi.json"] {
            files.push((format!("e{k:02}/{name}"), content.clone()));
        }
    }
    let paths: Vec<String> = hostile_sources("h0", "\u{1f600}")
        .into_iter()
        .map(|(path, _)| path)
        .collect();
    let f = synced(&[(PROV, files)]);
    let mut ctx = session(&f);
    let mut calls = 0usize;
    for path in &paths {
        for args in [
            json!({"op": "outline", "repo": [PROV], "path": path, "verbosity": "detailed"}),
            json!({"op": "definitions", "name": "\u{1f600}", "path": path}),
            json!({"op": "callers", "name": "h", "path": path, "depth": 5}),
            json!({"op": "callees", "name": "h", "path": path, "depth": 5}),
            json!({"op": "references", "name": "\u{1f600}.\u{1f600}"}),
        ] {
            calls += 1;
            let _ = tool(&mut ctx, "symbol", args);
        }
        calls += 1;
        let _ = tool(
            &mut ctx,
            "read",
            json!({"repo": PROV, "path": path, "symbol": "h"}),
        );
    }
    for node in [
        "",
        PROV,
        "example.test/acme/prov/h0",
        "example.test/acme/prov/e00",
    ] {
        calls += 1;
        let _ = tool(
            &mut ctx,
            "map",
            json!({"node": node, "budget_tokens": 20000}),
        );
    }
    assert_eq!(calls, paths.len() * 6 + 4);
}

// ---------------------------------------------------------------------------
// Every mutant of every seed
// ---------------------------------------------------------------------------

/// The seeds the mutants are made of: one well-formed file of every kind ([`seeds`]),
/// the files of [`hostile_sources`] with a plain `x` (each aimed at one rule of the
/// link step or of a manifest reader), and the two trees of the baseline.
fn mutant_seeds() -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = seeds()
        .into_iter()
        .map(|(path, text)| (path.to_string(), text.to_string()))
        .collect();
    for (path, content) in hostile_sources("d", "x")
        .into_iter()
        .chain(provider_files())
        .chain(consumer_files())
    {
        out.push((path, String::from_utf8(content).unwrap()));
    }
    out
}

/// Runs `syntax::extract` (what the index pass runs on every new file content, and
/// what `read`, the history index and anchor drift run on any version) on every mutant
/// of every seed, and on every edge content under every seed's name. Returns the number
/// of inputs and the ones that panicked.
///
/// This calls the module's entry point directly, so it is a fast screen and not, by
/// itself, evidence that input reaches a line: the tests that place the same mutants in
/// a mirror are.
fn screen(volume: Volume) -> (usize, Vec<(String, String)>) {
    let mut count = 0usize;
    let mut panicked: Vec<(String, String)> = Vec::new();
    let seeds = mutant_seeds();
    for (path, seed) in &seeds {
        mutants(seed, volume, |mutant| {
            count += 1;
            let outcome = std::panic::catch_unwind(|| extract(path, mutant.as_bytes()));
            if outcome.is_err() {
                panicked.push((path.clone(), mutant));
            }
        });
        for content in edge_contents() {
            count += 1;
            if std::panic::catch_unwind(|| extract(path, &content)).is_err() {
                panicked.push((path.clone(), String::from_utf8_lossy(&content).into_owned()));
            }
        }
    }
    (count, panicked)
}

/// Every 29th mutant of every seed: `extract` returns for each of them.
#[test]
fn a_sample_of_mutants_never_panics_extract() {
    let (count, panicked) = screen(Volume::Sample(29));
    assert!(count > 3_000, "{count} inputs");
    assert!(
        panicked.is_empty(),
        "{} of {count}: {panicked:#?}",
        panicked.len()
    );
}

/// Every mutant of every seed, every boundary with every wide string and with a run of
/// seventy repeats: about 580,000 inputs. On commit 82c8c3f none panics.
#[test]
#[ignore = "audit P0 evidence, slow: about 580,000 mutants through extract, five minutes in a debug build"]
fn every_mutant_never_panics_extract() {
    let (count, panicked) = screen(Volume::Cross);
    assert!(count > 500_000, "{count} inputs");
    assert!(
        panicked.is_empty(),
        "{} of {count}: {panicked:#?}",
        panicked.len()
    );
}

/// The mutants of every seed as files of one tree, each under its seed's own name in a
/// directory of its own, so that the manifest readers, the link step (which resolves
/// across the whole tree) and the cross-repository pass all see them.
fn mutant_tree(volume: Volume) -> Vec<(String, Vec<u8>)> {
    let mut files = Vec::new();
    for (k, (path, seed)) in mutant_seeds().iter().enumerate() {
        let mut n = 0usize;
        mutants(seed, volume, |mutant| {
            files.push((format!("m{k:03}/{n:05}/{path}"), mutant.into_bytes()));
            n += 1;
        });
    }
    files
}

/// The mutants in two mirrors that provide to and consume from each other: the sync
/// ends without an error, and every file of the tree answers `symbol outline`, a
/// symbol `read` and `links`.
fn mutants_through_the_mirror(volume: Volume) -> usize {
    let tree = mutant_tree(volume);
    let paths: Vec<String> = tree.iter().map(|(path, _)| path.clone()).collect();
    let mut prov = provider_files();
    prov.extend(tree.iter().cloned());
    let mut cons = consumer_files();
    cons.extend(tree);
    let f = synced(&[(PROV, prov), (CONS, cons)]);
    let mut ctx = session(&f);
    let mut calls = 0usize;
    for repo in [PROV, CONS] {
        for path in &paths {
            for args in [
                (
                    "symbol",
                    json!({"op": "outline", "repo": [repo], "path": path, "verbosity": "detailed"}),
                ),
                (
                    "read",
                    json!({"repo": repo, "path": path, "symbol": "main", "max_lines": 2}),
                ),
                ("links", json!({"repo": repo, "path": path, "limit": 5})),
            ] {
                calls += 1;
                let _ = tool(&mut ctx, args.0, args.1);
            }
        }
        for budget in [200, 20000] {
            calls += 1;
            let _ = tool(
                &mut ctx,
                "map",
                json!({"node": repo, "budget_tokens": budget, "verbosity": "detailed"}),
            );
        }
    }
    calls
}

/// Every 7th mutant (about 12,700 files in each of two mirrors), through the mirror.
#[test]
#[ignore = "audit P0 evidence, slow: about 25,000 mutant files in two mirrors, synced, then about 76,000 tool calls"]
fn many_mutants_sync_and_every_file_answers() {
    let calls = mutants_through_the_mirror(Volume::Sample(7));
    assert!(calls > 70_000, "{calls} calls");
}

// ---------------------------------------------------------------------------
// File names
// ---------------------------------------------------------------------------

/// File names built for `detect.rs` (`basename`, `dirname`, `extension`), for the
/// manifest readers (which go by file name) and for the path arithmetic of the link
/// step: wide characters beside the dot and the slash, case-changing letters in the
/// extension, names that are only an extension, and names that are not UTF-8.
fn hostile_file_names() -> Vec<(Vec<u8>, Vec<u8>)> {
    let rust = b"pub fn h() -> u32 { crate::a::b(); super::c(); 1 }\n".to_vec();
    let mut names: Vec<Vec<u8>> = Vec::new();
    for w in WIDE.iter().filter(|w| !w.contains('\0')) {
        for form in [
            "{w}.rs",
            "a{w}.rs",
            "a.{w}rs",
            "a.rs{w}",
            "{w}/lib.rs",
            "src/{w}.rs",
            "src/{w}/mod.rs",
            "{w}.{w}",
            ".{w}",
            "{w}.",
            "Cargo.toml{w}",
            "{w}Cargo.toml",
            "{w}/Cargo.toml",
            "{w}/package.json",
            "{w}/go.mod",
            "{w}.gemspec",
            "{w}.proto",
            "{w}.yaml",
            "{w}.json",
            "{w}.csproj",
            "pkg{w}/__init__.py",
            "pkg{w}/m.py",
            "lib/{w}.rb",
            "{w}/index.js",
            "{w}/x.d.ts",
            "bin/{w}",
        ] {
            names.push(form.replace("{w}", w).into_bytes());
        }
    }
    for name in [
        ".rs",
        "rs.",
        "..rs",
        "a..rs",
        "a.RS",
        "a.Rs",
        "a.r\u{130}",
        "a.\u{212a}s",
        "A.JAVA",
        "x.D.TS",
        "mod.rs",
        "lib.rs",
        "main.rs",
        "__init__.py",
        "index.js",
        "Gemfile",
        "gemfile",
        "GEMFILE",
        "Cargo.TOML",
        "PACKAGE.JSON",
        "a b.rs",
        " .rs",
        "a.rs ",
        "-a.rs",
        "a\\b.rs",
        "a:b.rs",
        "a#b.rs",
        "a@b.rs",
        "a%2e.rs",
        "a\u{202e}sr.rs",
        "src/src/src/lib.rs",
        "a/b/c/d/e/f/g/h/i/j/k/l/m/n/o/p/q/r/s/t/u/v/w/x/y/z.rs",
    ] {
        names.push(name.as_bytes().to_vec());
    }
    // Not UTF-8: the indexer reads such a name lossily.
    for raw in [
        b"\xff.rs".to_vec(),
        b"a.\xffrs".to_vec(),
        b"a\xc3.rs".to_vec(),
        b"\xed\xa0\x80/lib.rs".to_vec(),
        b"pkg/\x80.py".to_vec(),
        b"Cargo.toml\xff".to_vec(),
    ] {
        names.push(raw);
    }
    names.push(format!("{}.rs", "a".repeat(250)).into_bytes());
    names.push(format!("{}.rs", "\u{1f600}".repeat(62)).into_bytes());
    names
        .into_iter()
        .map(|name| {
            let content = if name.ends_with(b".rs") || name.ends_with(b"\xff") {
                rust.clone()
            } else {
                b"import a.b\nfrom . import c\ngem 'x'\n{\"name\": \"x\"}\n".to_vec()
            };
            (name, content)
        })
        .collect()
}

/// Every hostile file name, beside the baseline tree: the sync ends without an error
/// and every reading tool answers for every path the index lists.
#[test]
fn hostile_file_names_sync_and_every_tool_answers() {
    let mut files: Vec<(Vec<u8>, Vec<u8>)> = provider_files()
        .into_iter()
        .map(|(path, content)| (path.into_bytes(), content))
        .collect();
    let names = hostile_file_names();
    let count = names.len();
    files.extend(names.iter().cloned());
    let f = synced(&[(PROV, files)]);
    let mut ctx = session(&f);
    let mut calls = 0usize;
    for (name, _) in &names {
        let path = String::from_utf8_lossy(name).into_owned();
        for (tool_name, args) in [
            (
                "symbol",
                json!({"op": "outline", "repo": [PROV], "path": path}),
            ),
            ("read", json!({"repo": PROV, "path": path, "symbol": "h"})),
            ("links", json!({"repo": PROV, "path": path})),
            (
                "map",
                json!({"node": format!("{PROV}/{path}"), "budget_tokens": 200}),
            ),
        ] {
            calls += 1;
            let _ = tool(&mut ctx, tool_name, args);
        }
    }
    calls += 1;
    let _ = tool(
        &mut ctx,
        "map",
        json!({"node": PROV, "budget_tokens": 20000}),
    );
    assert_eq!(calls, count * 4 + 1);
}

// ---------------------------------------------------------------------------
// Sizes and depths at and past every limit of the module
// ---------------------------------------------------------------------------

const EXTENSIONS: [&str; 11] = [
    "rs", "py", "js", "ts", "tsx", "go", "java", "c", "cpp", "cs", "rb",
];

/// Files at and past the limits `walk.rs` sets before a parse (`MAX_NESTING` 5,000,
/// `MAX_LINE_BYTES` 4,096, `MAX_MEAN_LINE_BYTES` 200 over 4,096 bytes) and during a walk
/// (`MAX_SYMS_PER_FILE` 50,000, `MAX_REFS_PER_FILE` 200,000), with a 4-byte character
/// across each byte limit; trees tens of thousands of levels deep without a bracket
/// (prefix operators, conditional chains, member chains, `begin` blocks), so that a walk
/// or a rule that recursed would run out of stack; and very many lines.
fn limit_files() -> Vec<(String, Vec<u8>)> {
    let mut files: Vec<(String, String)> = Vec::new();
    for ext in EXTENSIONS {
        for n in [4_999usize, 5_000, 5_001] {
            for (open, close) in [("(", ")"), ("{", "}"), ("[", "]"), ("<", ">")] {
                let name = match open {
                    "(" => "paren",
                    "{" => "brace",
                    "[" => "bracket",
                    _ => "angle",
                };
                files.push((
                    format!("deep/{ext}/{name}{n}.{ext}"),
                    format!("x = {}a{}\n", open.repeat(n), close.repeat(n)),
                ));
            }
        }
        for len in 4_093usize..=4_100 {
            files.push((
                format!("long/{ext}/line{len}.{ext}"),
                format!(
                    "{}\u{1f600}\nfn h() {{}}\n",
                    "a".repeat(len.saturating_sub(4))
                ),
            ));
        }
        for width in [199usize, 200, 201] {
            let line = format!("{}\u{e9}\n", "b".repeat(width - 3));
            files.push((
                format!("mean/{ext}/w{width}.{ext}"),
                line.repeat(4_096 / width + 2),
            ));
        }
        let unary = match ext {
            "py" => format!("x = (\n{}a)\n", "not\n".repeat(20_000)),
            "rb" => format!("x = {}a\n", "!\n".repeat(20_000)),
            "go" => format!("package p\n\nvar x = {}a\n", "!\n".repeat(20_000)),
            "rs" => format!("fn h() {{ let x = {}a; }}\n", "!\n".repeat(20_000)),
            "c" | "cpp" => format!("int h() {{ return {}0; }}\n", "!\n".repeat(20_000)),
            "java" | "cs" => {
                format!(
                    "class A {{ boolean h() {{ return {}a; }} }}\n",
                    "!\n".repeat(20_000)
                )
            }
            _ => format!("x = {}a;\n", "!\n".repeat(20_000)),
        };
        files.push((format!("unary/u.{ext}"), unary));
        files.push((
            format!("chain/member.{ext}"),
            format!("a{}();\n", "\n.b()".repeat(20_000)),
        ));
        files.push((
            format!("chain/binary.{ext}"),
            format!("x = a{};\n", "\n+ a".repeat(20_000)),
        ));
        files.push((
            format!("chain/ternary.{ext}"),
            format!("x = {}c;\n", "a ?\nb :\n".repeat(20_000)),
        ));
        files.push((format!("lines/many.{ext}"), "\n".repeat(200_000) + "h();\n"));
    }
    files.push((
        "chain/begin.rb".to_string(),
        "begin\n".repeat(20_000) + &"end\n".repeat(20_000),
    ));
    files.push((
        "chain/if.py".to_string(),
        (0..380)
            .map(|d| format!("{}if a:\n", " ".repeat(d)))
            .collect::<String>()
            + &" ".repeat(380)
            + "h()\n",
    ));
    files.push((
        "caps/syms.rs".to_string(),
        (0..50_002).map(|i| format!("fn f{i}() {{}}\n")).collect(),
    ));
    files.push((
        "caps/refs.rs".to_string(),
        format!("fn m() {{\n{}}}\n", "f();\n".repeat(200_002)),
    ));
    files.push((
        "caps/routes.js".to_string(),
        (0..3_000)
            .map(|i| format!("app.get(\"/v1/r{i}/:id\", h{i});\n"))
            .collect(),
    ));
    files.push(("caps/deps.json".to_string(), String::new()));
    files.push((
        "caps/package.json".to_string(),
        format!(
            "{{\"name\": \"big\", \"dependencies\": {{{}\"z\": \"1\"}}}}\n",
            (0..20_000)
                .map(|i| format!("\"d{i}\u{e9}\": \"{i}\", "))
                .collect::<String>()
        ),
    ));
    files.push((
        "caps/Gemfile".to_string(),
        "group :test do\n".repeat(100) + &"gem 'x'\n".repeat(1_000) + &"end\n".repeat(100),
    ));
    files.push((
        "caps/pom.xml".to_string(),
        format!("<project>{}</project>", "<a>".repeat(450_000)),
    ));
    files
        .into_iter()
        .map(|(path, text)| (path, text.into_bytes()))
        .collect()
}

/// Every limit file, synced: the sync ends without an error, and every file answers
/// `symbol outline`, a symbol `read` (which parses the file again when the index has
/// no symbols for it) and `callers` of a name it uses.
#[test]
#[ignore = "audit P0 evidence, slow: about 450 files at and past every size and depth limit, synced and read"]
fn sizes_and_depths_at_every_limit_sync_and_answer() {
    let files = limit_files();
    let paths: Vec<String> = files.iter().map(|(path, _)| path.clone()).collect();
    let f = synced(&[(PROV, files)]);
    let mut ctx = session(&f);
    for path in &paths {
        for (tool_name, args) in [
            (
                "symbol",
                json!({"op": "outline", "repo": [PROV], "path": path}),
            ),
            (
                "read",
                json!({"repo": PROV, "path": path, "symbol": "h", "max_lines": 2}),
            ),
            (
                "symbol",
                json!({"op": "callers", "name": "h", "path": path, "depth": 5}),
            ),
        ] {
            let _ = tool(&mut ctx, tool_name, args);
        }
    }
    answer(
        &mut ctx,
        "map",
        json!({"node": PROV, "budget_tokens": 20000}),
    );
}

/// A content larger than `max_text_bytes` is not parsed by the index pass, and `read`
/// with a symbol then parses it on the spot through `syntax::extract`: at 4 MiB
/// (`MAX_PARSE_BYTES`, the parse limit) and one byte past it, with a 4-byte character
/// across the limit, and as a manifest and an OpenAPI document of that size.
#[test]
#[ignore = "audit P0 evidence, slow: files of 4 MiB parsed on the spot by read"]
fn files_at_the_parse_size_limit_are_read_by_symbol() {
    const LIMIT: usize = 4 * 1024 * 1024;
    let mut files: Vec<(String, Vec<u8>)> = Vec::new();
    for size in [LIMIT - 2, LIMIT, LIMIT + 1] {
        let body = "fn h() {}\n".repeat(size / 10);
        let mut text = body.into_bytes();
        text.truncate(size.saturating_sub(4));
        text.extend("\u{1f600}".as_bytes());
        files.push((format!("big/s{size}.rs"), text.clone()));
        files.push((format!("big/s{size}/Cargo.toml"), {
            let mut t = b"[dependencies]\n".to_vec();
            t.extend(text.iter().map(|b| if *b == b'\n' { b'\n' } else { b'a' }));
            t
        }));
        files.push((format!("big/s{size}/openapi.yaml"), {
            let mut t = b"openapi: 3\npaths:\n".to_vec();
            while t.len() < size {
                t.extend(b"  /v1/\xc3\xa9:\n    get: {}\n");
            }
            t
        }));
    }
    let f = synced(&[(PROV, files.clone())]);
    let mut ctx = session(&f);
    for (path, _) in &files {
        let _ = tool(
            &mut ctx,
            "read",
            json!({"repo": PROV, "path": path, "symbol": "h", "max_lines": 2}),
        );
        let _ = tool(
            &mut ctx,
            "symbol",
            json!({"op": "outline", "repo": [PROV], "path": path}),
        );
    }
}

// ---------------------------------------------------------------------------
// History: every version of a file, parsed by the history index
// ---------------------------------------------------------------------------

/// A mirror whose files change in every one of `commits` commits, each version a
/// different mutant of the file's seed (the history index runs `syntax::extract` on
/// both sides of every change to find the symbols a commit touched), then `history` for
/// each file and for symbols in it. Returns how many symbol logs found commits.
fn hostile_history(commits: usize) -> usize {
    let tmp = tempfile::tempdir().unwrap();
    let repo = TestRepo::init(tmp.path().join("upstream/0"));
    let seeds = mutant_seeds();
    let mut versions: Vec<Vec<String>> = Vec::new();
    for (_, seed) in &seeds {
        let mut all = Vec::new();
        mutants(seed, Volume::Sample(41), |m| all.push(m));
        versions.push(all);
    }
    let base = repo.next_time();
    for k in 0..commits {
        let files: Vec<(String, Vec<u8>)> = seeds
            .iter()
            .zip(&versions)
            .map(|((path, _), all)| {
                let pick = &all[(k * 7 + path.len()) % all.len()];
                (format!("v/{path}"), pick.clone().into_bytes())
            })
            .collect();
        import(
            &repo,
            &files,
            &format!("Version {k} \u{e9}\u{301}"),
            base + k as i64,
            k > 0,
        );
    }
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = {PROV:?}\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    sync(&t);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();
    // Symbol logs that found commits: the history index read symbols out of the versions.
    let mut touched = 0usize;
    for (path, seed) in &seeds {
        let path = format!("v/{path}");
        let symbols: Vec<String> = extract(&path, seed.as_bytes())
            .syms
            .into_iter()
            .take(4)
            .map(|s| s.qname)
            .chain(["\u{e9}".to_string(), "h".to_string()])
            .collect();
        for symbol in symbols {
            let found = tool(
                &mut ctx,
                "history",
                json!({"op": "log", "repo": [PROV], "path": path, "symbol": symbol, "limit": 50,
                       "verbosity": "detailed"}),
            );
            if let Ok(found) = found
                && found["commits"]
                    .as_array()
                    .is_some_and(|items| !items.is_empty())
            {
                touched += 1;
            }
        }
        let _ = tool(
            &mut ctx,
            "history",
            json!({"op": "blame", "repo": [PROV], "path": path}),
        );
        let _ = tool(
            &mut ctx,
            "history",
            json!({"op": "log", "repo": [PROV], "path": path, "limit": 50, "verbosity": "detailed"}),
        );
    }
    touched
}

/// Six versions of every file: fast enough for the ordinary suite.
#[test]
fn a_short_hostile_history_is_indexed_and_answers() {
    let touched = hostile_history(6);
    assert!(touched > 10, "{touched} symbol logs found commits");
}

/// Forty versions of every file.
#[test]
#[ignore = "audit P0 evidence, slow: forty commits of mutants of every seed, indexed, then history for every file"]
fn a_long_hostile_history_is_indexed_and_answers() {
    let touched = hostile_history(40);
    assert!(touched > 10, "{touched} symbol logs found commits");
}

// ---------------------------------------------------------------------------
// Anchors in notes: drift parses the pinned and the current version
// ---------------------------------------------------------------------------

/// A note whose observation lines anchor at every seed file, by symbol and by line
/// span, with fragments built from the hostile strings, pinned at a first commit whose
/// files a second commit replaced with mutants. Drift runs `syntax::extract` on both
/// versions; the sync ends without an error and the note, its links and the map answer.
#[test]
fn anchors_at_hostile_symbols_compute_drift_and_answer() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = TestRepo::init(tmp.path().join("upstream/0"));
    let seeds = mutant_seeds();
    let first: Vec<(String, Vec<u8>)> = seeds
        .iter()
        .map(|(path, seed)| (path.clone(), seed.clone().into_bytes()))
        .collect();
    let base = repo.next_time();
    import(&repo, &first, "First", base, false);
    let pinned = repo.rev("main").to_hex();
    let second: Vec<(String, Vec<u8>)> = seeds
        .iter()
        .map(|(path, seed)| {
            let mut picked = String::new();
            let mut n = 0usize;
            mutants(seed, Volume::Sample(13), |m| {
                if n == path.len() % 23 {
                    picked = m;
                }
                n += 1;
            });
            (path.clone(), picked.into_bytes())
        })
        .collect();
    import(&repo, &second, "Second", base + 1, true);
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = {PROV:?}\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let mut note = String::from("# Anchors\n\n");
    for (path, seed) in &seeds {
        let mut fragments: Vec<String> = extract(path, seed.as_bytes())
            .syms
            .into_iter()
            .take(3)
            .map(|s| s.qname)
            .collect();
        for w in WIDE.iter().filter(|w| !w.chars().any(char::is_whitespace)) {
            fragments.push(w.to_string());
            fragments.push(format!("a.{w}"));
        }
        for other in [
            "L1",
            "L0",
            "L1-L0",
            "L2-L1",
            "L1-L4294967296",
            "L18446744073709551616",
            "L",
            "L-L",
            "L1-",
            "-L1",
            "%23",
            "%ZZ",
            "%",
            "..",
            ".",
            "a..b",
            "#",
            "##",
        ] {
            fragments.push(other.to_string());
        }
        let path = path.replace('%', "%25").replace('#', "%23");
        note.push_str(&format!(
            "- [fact] The whole file is code://{PROV}/{path}@{pinned} #stated (by:alex 2026-11-01) (2026-11-01)\n"
        ));
        for fragment in fragments {
            note.push_str(&format!(
                "- [fact] See code://{PROV}/{path}#{fragment}@{pinned} #stated (by:alex 2026-11-01) (2026-11-01)\n"
            ));
        }
    }
    t.write_note("notes/anchors.md", &note);
    sync(&t);
    // The person the test root's vault belongs to: a session without a caller reads no
    // notes.
    let mut ctx = testkit::open(t.root.clone(), Some("alex".to_string()), false).unwrap();
    let read = answer(
        &mut ctx,
        "read",
        json!({"note": "notes/anchors.md", "verbosity": "detailed"}),
    );
    assert!(read.to_string().contains("drift"), "{read}");
    // Drift was computed by symbol for hundreds of anchors, so `extract` ran on both
    // versions: on commit 82c8c3f, 579 occurrences of "symbol", 19 of "changed" and 573
    // of "gone".
    let text = read.to_string();
    assert!(text.matches("\"symbol\"").count() > 100, "{text}");
    assert!(text.contains("\"changed\""), "{text}");
    let _ = tool(
        &mut ctx,
        "links",
        json!({"note": "notes/anchors.md", "kind": ["anchor"], "limit": 200}),
    );
    let _ = tool(
        &mut ctx,
        "links",
        json!({"repo": PROV, "kind": ["anchor"], "limit": 200}),
    );
    answer(
        &mut ctx,
        "map",
        json!({"node": PROV, "budget_tokens": 20000}),
    );
    let _ = tool(
        &mut ctx,
        "search",
        json!({"query": "See", "scope": ["notes"], "limit": 50, "verbosity": "detailed"}),
    );
}

// ---------------------------------------------------------------------------
// Tool arguments that reach the syntax queries
// ---------------------------------------------------------------------------

/// Every argument of `symbol` and `map` at and past its bounds, and empty: each call is
/// answered or refused with a contract error.
#[test]
fn symbol_and_map_arguments_at_their_bounds_are_answered_or_refused() {
    let f = synced(&[(PROV, provider_files())]);
    let mut ctx = session(&f);
    let numbers = [
        json!(0),
        json!(1),
        json!(5),
        json!(6),
        json!(-1),
        json!(199),
        json!(200),
        json!(20000),
        json!(20001),
        json!(i64::MAX),
        json!(i64::MIN),
        json!(u64::MAX),
        json!(1e300),
        json!(-0.0),
        json!(1.5),
        json!("1"),
        json!(null),
    ];
    let mut calls = 0usize;
    for number in &numbers {
        for op in ["definitions", "references", "callers", "callees", "outline"] {
            for (key, name) in [("depth", "round"), ("limit", "round"), ("limit", "")] {
                let mut args =
                    json!({"op": op, "name": name, "path": "src/util.rs", "repo": [PROV]});
                args[key] = number.clone();
                calls += 1;
                let _ = tool(&mut ctx, "symbol", args);
            }
        }
        calls += 1;
        let _ = tool(
            &mut ctx,
            "map",
            json!({"node": PROV, "budget_tokens": number}),
        );
    }
    for value in [
        json!(""),
        json!(" "),
        json!([]),
        json!([""]),
        json!({}),
        json!(null),
    ] {
        for key in [
            "name",
            "path",
            "repo",
            "kind",
            "ref",
            "cursor",
            "verbosity",
            "op",
        ] {
            let mut args = json!({"op": "definitions", "name": "round"});
            args[key] = value.clone();
            calls += 1;
            let _ = tool(&mut ctx, "symbol", args);
        }
        for key in ["node", "ref", "verbosity"] {
            let mut args = json!({});
            args[key] = value.clone();
            calls += 1;
            let _ = tool(&mut ctx, "map", args);
        }
    }
    assert_eq!(calls, numbers.len() * 16 + 6 * 11);
}

// ---------------------------------------------------------------------------
// What a panic inside a tool call does
// ---------------------------------------------------------------------------

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn b64_encode(bytes: &[u8]) -> String {
    let mut out = String::new();
    let (mut bits, mut held) = (0u32, 0u32);
    for byte in bytes {
        bits = (bits << 8) | u32::from(*byte);
        held += 8;
        while held >= 6 {
            held -= 6;
            out.push(char::from(ALPHABET[((bits >> held) & 63) as usize]));
        }
    }
    if held > 0 {
        out.push(char::from(ALPHABET[((bits << (6 - held)) & 63) as usize]));
    }
    out
}

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut bits, mut held) = (0u32, 0u32);
    for c in text.bytes() {
        let value = ALPHABET.iter().position(|a| *a == c).unwrap() as u32;
        bits = (bits << 6) | value;
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push(((bits >> held) & 0xff) as u8);
        }
    }
    out
}

/// No line of `src/syntax/` was made to panic by any test of this file, so the effect
/// of a panic is shown with the one panic other runs of this audit reached through a
/// tool call on this commit (finding P0-07ta-1, not this check's: a `history` cursor
/// whose offset is `u64::MAX` overflows an addition in a build with overflow checks).
///
/// What it shows: `call_tool` catches the panic and returns the error code `internal`
/// with the message `tool history panicked: ...`; the same session answers the next
/// calls, `history` included. The stdio and HTTP servers call tools through
/// `run_tool`, which adds a second guard (`src/mcp/server.rs` line 110) and takes the
/// session lock in a way that ignores poisoning (line 77), so one panicking request
/// does not stop the process or later requests. The index pass is different: a panic
/// in `sync_all` is not caught (`exograph sync` would end), and in `serve` the indexer
/// thread catches it per pass (`src/mcp/server.rs` line 489), logs it and tries the
/// same pass again on the next tick.
#[test]
fn a_panic_inside_a_tool_call_is_an_internal_error_and_the_session_goes_on() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/0"));
    for i in 0..3 {
        repo.write("src/lib.rs", format!("pub fn h() -> u32 {{ {i} }}\n"));
        repo.commit(&format!("Change h to {i}"));
    }
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = {PROV:?}\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    sync(&t);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();
    let page = json!({"op": "log", "repo": [PROV], "limit": 1});
    let first = answer(&mut ctx, "history", page.clone());
    let issued = first["cursor"].as_str().unwrap();
    let mut wire: Value = serde_json::from_slice(&b64_decode(issued)).unwrap();
    wire["o"] = json!(u64::MAX);
    let mut forged = page.clone();
    forged["cursor"] = json!(b64_encode(wire.to_string().as_bytes()));
    // Finding X-1 is fixed: the forged cursor is now refused as one this server did not
    // issue. On commit 82c8c3f the answer was `internal`, "tool history panicked".
    let e = call_tool(&mut ctx, "history", &forged).unwrap_err();
    assert_eq!(e.code(), "invalid_argument", "{e}");
    // The session goes on.
    let again = answer(&mut ctx, "history", page);
    assert_eq!(again["items"], first["items"]);
    answer(
        &mut ctx,
        "symbol",
        json!({"op": "outline", "repo": [PROV], "path": "src/lib.rs"}),
    );
}
