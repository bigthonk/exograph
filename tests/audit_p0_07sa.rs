//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "s" (`src/syntax/`), run A. Written against commit
//! 82c8c3f.
//!
//! The 116 panic-lint hits of `src/syntax/` (75 `indexing_slicing`, 41 `string_slice`)
//! are classified one by one in `docs/audits/2026-12-p0-evidence/07sa-hits.tsv`. Every
//! one of them was classified "internal invariant", so this file holds no failing
//! reproducer. Its tests are the hostile cases the code handles correctly: files a
//! repository can hold (manifests, interface descriptions, source in the ten grammars,
//! odd paths, `#!` lines) sent through the surfaces a file reaches:
//!
//! - `exograph::syntax::extract`, the one function the indexer, the history stage, the
//!   `read` tool and the `search` tool hand a path and a file's bytes to;
//! - the whole pipeline: the files committed to a git repository, mirrored and indexed
//!   by `sync_all` (extract, link, cross-repository edges), then asked about through
//!   `exograph::mcp::call_tool`;
//! - the link step run over a shard whose rows were changed on disk.
//!
//! A test that is not ignored must pass. An ignored test is either a finding
//! (`#[ignore = "audit P0 finding <id>: ..."]`, asserts the correct behaviour and fails
//! on this commit; there is none in this file) or slow evidence
//! (`#[ignore = "audit P0 evidence, slow: ..."]`, passes).
//!
//! Run with:
//!
//! ```text
//! cargo test --locked --test audit_p0_07sa
//! cargo test --locked --test audit_p0_07sa -- --ignored
//! ```
//!
//! Three tests read or change shard rows with `rusqlite`, as `tests/syntax.rs` does; no
//! dependency is added.

use std::panic::{AssertUnwindSafe, catch_unwind};

use exograph::git::testkit::TestRepo;
use exograph::mcp::call_tool;
use exograph::store::testkit::{self, TestRoot};
use exograph::store::{self, NewBlob, RepoView, SyncOptions, sync_all};
use exograph::syntax;
use exograph::util::{Oid, sha256};
use rusqlite::Connection;
use serde_json::{Value, json};

const SERVICE: &str = "example.test/acme/service";
const CLIENT: &str = "example.test/acme/client";

/// Runs `extract` on one file and says what it panicked with, if it did.
fn panic_of(path: &str, bytes: &[u8]) -> Option<String> {
    let outcome = catch_unwind(|| {
        let _ = syntax::extract(path, bytes);
    });
    outcome.err().map(|panic| {
        let message = panic
            .downcast_ref::<String>()
            .cloned()
            .or_else(|| panic.downcast_ref::<&str>().map(|s| (*s).to_string()))
            .unwrap_or_else(|| "no message".to_string());
        format!(
            "{path}: {message}\n  input: {:?}",
            String::from_utf8_lossy(bytes)
        )
    })
}

/// Fails with every input that made `extract` panic.
fn assert_none_panics(what: &str, cases: &[(String, Vec<u8>)]) {
    let panics: Vec<String> = cases
        .iter()
        .filter_map(|(path, bytes)| panic_of(path, bytes))
        .collect();
    assert!(
        panics.is_empty(),
        "{what}: {} of {} inputs panicked:\n{}",
        panics.len(),
        cases.len(),
        panics.join("\n")
    );
}

/// The same file name with each of the given contents, every one in a directory of its
/// own so that the whole list can also be committed to one repository.
fn variants(group: &str, name: &str, contents: &[&str]) -> Vec<(String, Vec<u8>)> {
    contents
        .iter()
        .enumerate()
        .map(|(i, text)| (format!("{group}/{i:03}/{name}"), text.as_bytes().to_vec()))
        .collect()
}

// ---------------------------------------------------------------------------
// Hostile contents, by the reader they are aimed at
// ---------------------------------------------------------------------------

/// XML for `pom.xml` and `*.csproj`: tags, attributes, comments and CDATA that stop
/// early, and characters of two and three bytes wherever an offset is computed
/// (`src/syntax/manifest.rs`, `xml_events` and `xml_attributes`).
const XML: &[&str] = &[
    "<",
    "<<",
    "<>",
    "</>",
    "</",
    "<a",
    "<a ",
    "<a b",
    "<a b=",
    "<a b=\"",
    "<a b=\"é",
    "<a b='é'",
    "<a b='é'>",
    "<a b=\"x\"c='y'/>",
    "<a b=\"\"=''>",
    "<a =>",
    "<a ==\"\">",
    "<é é=\"é\"/>",
    "<a\u{2003}b=\"1\">",
    "<a b=\"1\"\u{a0}>",
    "<a b='1' c=\"2\" d=3 e='4'>",
    "<a b='1'c>",
    "<a b='",
    "<a b='x",
    "<a 'b'='c'>",
    "<a b=='c'>",
    "<a b='c'é>",
    "<a/ >",
    "<a//>",
    "</ é >",
    "<é:ü é:ü='é'/>",
    "<:>",
    "<a:>",
    "<!--",
    "<!-->",
    "<!--->",
    "<!---->",
    "<!--é",
    "<!--é-->é",
    "<![CDATA[",
    "<![CDATA[]",
    "<![CDATA[]]",
    "<![CDATA[]]>",
    "<![CDATA[é]]>",
    "<![CDATA[>",
    "<![CDATA[é",
    "<?",
    "<?xml",
    "<?é?>",
    "<!",
    "<!DOCTYPE é",
    "é<",
    "é",
    "é<é",
    "\u{feff}<a/>",
    "<project><groupId>é</groupId><artifactId>ü</artifactId><version>1</version>\
     <dependencies><dependency><groupId>é</groupId><artifactId>ü</artifactId>\
     <version>${é}</version><scope>é</scope></dependency></dependencies></project>",
    "<project><groupId>&amp;&lt;&gt;&quot;&apos;&</groupId><artifactId>&</artifactId></project>",
    "<project><dependencies><dependency><artifactId>é</artifactId></dependencies>",
    "<Project><ItemGroup><PackageReference Include=\"é\" Version='1'/>\
     <PackageReference Include='a\"b' Version=\"'\"/><PackageReference Include=é />\
     </ItemGroup><PropertyGroup><PackageId>é</PackageId><Version>ü</Version>\
     </PropertyGroup></Project>",
    "<Project><ItemGroup><PackageReference Include=\"A\"><Version>é</Version>\
     </PackageReference><ProjectReference Include='..\\é\\é.csproj'/></ItemGroup></Project>",
];

/// Lines for a `Gemfile` (`leading_strings`, `gem_version`, `gemfile`).
const GEMFILE: &[&str] = &[
    "gem ",
    "gem \"",
    "gem \"é",
    "gem 'é'",
    "gem 'é', \"ü\"",
    "gem 'a',",
    "gem 'a', ",
    "gem 'a', '",
    "gem('a'",
    "gem(\"é\", '~> 1', group: :test)",
    "gem ''",
    "gem '', ''",
    "gem 'a' 'b'",
    "gem \"a\"é",
    "gem 'a',é",
    "gem 'a' # é",
    "gem 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j'",
    "gem \u{a0}'a'",
    "gem (('a'",
    "gem 'é\u{2003}', '\u{2003}'",
    "group :test do\ngem 'é'\nend\nend\nend\ngem 'ü', group: :development",
    "source 'é' do\n  gem \"é\", \"ü\"\n",
];

/// Lines for a `*.gemspec` (`gemspec`, its `assigned` closure and `leading_strings`).
const GEMSPEC: &[&str] = &[
    "s.name = \"é",
    "s.name = 'é'",
    "s.name='é'; s.version = \"ü\"",
    "s.name",
    ".name",
    ".name=",
    ".name =",
    ".name = ",
    ".name = '",
    "é.name = 'é'.version = 'ü'",
    "s.add_dependency",
    "s.add_dependency(",
    "s.add_dependency 'é'",
    "s.add_dependency('é', \"ü\"",
    "s.add_runtime_dependency \"é\", '>= 1', '< 2'",
    "s.add_development_dependency'é'",
    "é.add_dependencyé",
    ".add_dependency.add_runtime_dependency.add_development_dependency 'x'",
    ".versioné = 'x'",
    ".nameé",
    "é.version\u{2003}= 'é'",
];

/// Lines for a `requirements.txt` (`requirements`, `parse_requirement`).
const REQUIREMENTS: &[&str] = &[
    "é",
    "é==1",
    "a é",
    "a #é",
    "aé #é",
    " #",
    "é #é #é",
    "a[é]==1",
    "a[é",
    "a[]",
    "a ; é",
    ";",
    "a==1 \\",
    "-r é",
    "a @ http://é",
    "a(é)",
    "a.b-c_d>=1,<2 # c",
    "a\u{a0}>=1",
    "\u{ff21}",
    "a/é",
    "a\u{2003}",
];

/// Block-style YAML under `openapi:` and `paths:` (`yaml_key`, `openapi_yaml`).
const YAML: &[&str] = &[
    "openapi: 3.0.0\npaths:\n  \"é",
    "openapi: 3.0.0\npaths:\n  \"é\"",
    "openapi: 3.0.0\npaths:\n  \"é\":",
    "openapi: 3.0.0\npaths:\n  'é",
    "openapi: 3.0.0\npaths:\n  'é'",
    "openapi: 3.0.0\npaths:\n  'é':",
    "openapi: 3.0.0\npaths:\n  \"/é\": \n    get:",
    "openapi: 3.0.0\npaths:\n  '/é':\n    'get':",
    "openapi: 3.0.0\npaths:\n  /é:\n    é:",
    "openapi: 3.0.0\npaths:\n  /é :",
    "openapi: 3.0.0\npaths:\n  /a:é",
    "openapi: 3.0.0\npaths:\n  /a:\té",
    "openapi: 3.0.0\npaths:\n  :",
    "openapi: 3.0.0\npaths:\n  ::",
    "openapi: 3.0.0\npaths:\n  \":",
    "openapi: 3.0.0\npaths:\n  \"\"",
    "openapi: 3.0.0\npaths:\n  \"\":",
    "openapi: 3.0.0\npaths:\n  ''",
    "openapi: 3.0.0\npaths:\n  /x:\n    \"get\"é:",
    "openapi: 3.0.0\npaths:\n  /x: # é\n    GET :\n    post:é",
    "openapi: 3.0.0\npaths:\n  é:é:é: é",
    "openapi: 3.0.0\npaths:\n  /é/{ü}/:é?x#y:\n    get:\n    put:\n  /é/{ü}:\n",
    "\"openapi\": 3\n\"paths\":\n  \"/x\":\n    \"get\":",
    "'swagger': \"2\"\n'paths':\n  '/x':\n    'post':",
    "\"é\": 1\nopenapi:\npaths:\n\t/x:\n\t\tget:",
    "openapi:\u{a0}3\npaths:\u{a0}\n\u{a0}/x:\n",
    "swagger: 2\npaths: {\"/x\": {}}\n  /y:\n",
    "openapi: 3\n---\npaths:\n# é\n  /x:\n      delete:\n    patch:\n",
];

/// JSON for an OpenAPI document. The first group parses, so `JsonKeys` runs over it;
/// the second does not, and the reader must stop at the parser's refusal.
const OPENAPI_JSON: &[&str] = &[
    "{\"openapi\":\"3\",\"paths\":{\"/é\":{\"get\":{},\"GET\":{},\"é\":{}}}}",
    "{\"swagger\":\"2\",\"paths\":{\"/a\\\"b\":{\"post\":{}},\"/a\\\\\":{},\"/\\u00e9\":{\"put\":1},\"/x\\ny\":{}}}",
    "{\"openapi\":\"3\",\"x\":\"\\\"paths\\\":\",\"paths\":{\"/p\":{\"get\":\"\\\"get\\\":\"}}}",
    "{\"openapi\":\"3\",\"paths\":{\"/\\\\\\\"\":{\"delete\":{}}}}",
    "{\"paths\":{\"/\":{}},\"openapi\":\"\\\\\"}",
    "{\"openapi\":\"é\\\\\\\"é\",\"paths\":{\"/é\\\\\\\\\":{\"patch\":{}}}}",
    "{\"openapi\":\"3\",\n\"paths\"\n:\n{\"/é\"\n\n:\n{\"get\"\u{20}:\n{}}}}",
    "{\"openapi\":\"3\",\"paths\":{\"/é\":{\"get\":{}},\"/é\":{\"post\":{}}},\"paths\":{\"/ü\":1}}",
    "{\"openapi\":\"3\",\"paths\":{\"/a\":{\"g\\u0065t\":{}},\"/\\ud83d\\ude00\":{\"head\":{}}}}",
    "{\"openapi\":\"3\",\"paths\":{\"/é",
    "\"paths\"\"openapi\"\\",
    "{\"openapi\":\"3\",\"paths\":{\"/é\\",
    "\"paths\":\"swagger\":\"",
];

/// `package.json` with keys that hold quotes, backslashes and non-ASCII (`npm`, which
/// looks every key up in `JsonKeys`).
const PACKAGE_JSON: &[&str] = &[
    "{\"name\":\"é\",\"dependencies\":{\"é\\\"\":\"1\",\"\\\\\":\"2\",\"a\\\\\":\"3\"},\"devDependencies\":{\"é\":\"é\"}}",
    "{\"name\":\"name\",\"version\":\"name\",\"dependencies\":{\"name\":\"name\",\"dependencies\":\"1\"}}",
    "{\"dependencies\":{\"\\u00e9\":\"1\",\"\\n\":\"2\",\"\":\"3\"},\"name\":\"\\\"\"}",
    "{\"name\":\"@é/ü\",\"peerDependencies\":{\"@é/ü\":\"\"},\"optionalDependencies\":{\"\\\"\\\\\":\"\\\\\"}}",
    "{\"name\":\"a\",\"dependencies\":{\"b\":\"1\"",
    "{\"name\":\"",
];

/// Protocol buffer source (`proto_tokens`, `proto`).
const PROTO: &[&str] = &[
    "\"",
    "\"\\",
    "'\\",
    "'é",
    "\"é\\",
    "/*",
    "/*é",
    "/* * /",
    "/**",
    "//",
    "//é",
    "/",
    "import",
    "import \"",
    "import \"é",
    "import public",
    "import weak \"é.proto\"",
    "import \"é.proto\";",
    "package",
    "package é",
    "package é;",
    "service",
    "service é",
    "service é {",
    "service é { rpc",
    "service é { rpc ü",
    "service é { rpc ü (",
    "service S { rpc M (A) returns (B); } } } rpc X (",
    "package a.b; service S { rpc M(A) returns (B) { option (x) = \"é\"; } rpc N(stream A) returns (stream B); }",
    "rpc",
    "é",
    "\u{feff}syntax = \"proto3\";",
    "service S {{ rpc M ( }}",
    "package é.ü;\nservice é {\n  rpc ü (é) returns (é);\n}\nimport 'é\\'.proto';",
];

/// Paths that end, start or are split at characters of more than one byte, and `#!`
/// lines of every length around the 256 bytes that are read (`src/syntax/detect.rs`).
fn odd_paths_and_shebangs() -> Vec<(String, Vec<u8>)> {
    let mut cases: Vec<(String, Vec<u8>)> = Vec::new();
    for path in [
        "",
        "/",
        "é",
        "é.é",
        "dir.é/é",
        ".é",
        "é.",
        "a/.b",
        "a/",
        "a/b/",
        "x.RS",
        "日本.rs",
        "a.\u{ff52}\u{ff53}",
        "é/ü.py",
        "é/Gemfile",
        "é/pom.xml",
        "é/é.csproj",
        "é/é.gemspec",
        "é/requirements/é.txt",
        "é.proto",
        "é.yaml",
        "é.json",
        ".",
        "..",
        "a..",
        "a.b.",
        "\u{feff}.rs",
    ] {
        cases.push((path.to_string(), b"fn main() {}\n".to_vec()));
        cases.push((path.to_string(), "é".as_bytes().to_vec()));
    }
    // A `#!` line is cut at 256 bytes. Each length below puts that cut before, on and
    // inside a two-byte character.
    for pad in 240..=260 {
        let mut line = b"#!/usr/bin/env ".to_vec();
        line.extend(std::iter::repeat_n(b'a', pad));
        line.extend("éééééééé python".as_bytes());
        cases.push((format!("bin/pad{pad}"), line.clone()));
        line.push(b'\n');
        line.extend(b"print(1)\n");
        cases.push((format!("bin/padded{pad}"), line));
    }
    for (i, text) in [
        &b"#!"[..],
        b"#!\n",
        b"#! ",
        b"#!/",
        b"#!/usr/bin/env",
        b"#!/usr/bin/env \n",
        b"#!/usr/bin/env -S",
        b"#!/usr/bin/env A=1 -x",
        b"#!/usr/bin/\xff\xfe\n",
        b"\xff\xfe#!python",
        "#!é".as_bytes(),
        "#!/é/python3.12\n".as_bytes(),
        "#!/usr/bin/env é=1 node\n".as_bytes(),
        "#!python...3...\n".as_bytes(),
        "#!ruby\r\nputs 'é'\r\n".as_bytes(),
    ]
    .iter()
    .enumerate()
    {
        cases.push((format!("bin/tool{i}"), text.to_vec()));
    }
    cases
}

/// Source in each grammar aimed at the route, client-call, macro, string-literal and
/// comment handling (`lang_go.rs`, `lang_js.rs`, `lang_rust.rs`, `walk.rs`, and the
/// route vocabulary of `iface.rs`).
fn hostile_sources() -> Vec<(String, Vec<u8>)> {
    let js = "fetch(\"http://é\");\nfetch(\"HTTPS://\");\nfetch(\"http:/é\");\nfetch(\"htt\");\n\
        fetch(\"https:/é/\");\nfetch(\"http://h/é?x#y\");\naxios.get(\"/é?#\");\n\
        client.get(\"?\");\nclient.get(\"#\");\napi.post(\"http://?\");\nget(\"/x\");\n\
        http.get(\"//x\");\napp.get(\"/x\");\napp.get(\"/x\", h);\n\
        router.post(\"/é\", function () {});\napp.get(\"/:é/<int:ü>/${x}/{y}\", a, b, c);\n\
        app.get(`/é/${id}`, h);\n(a ? b : c).get(\"/x\", h);\nx.y.z.w.v.u.get(\"/x\", h);\n\
        app.get(\"/x\", ...h);\nrequire(\"é\");\nrequire();\nimport(\"é\");\n\
        import { a as é } from \"./é\";\nimport * as ü from \"..\";\nexport * from \".\";\n\
        import d from \"@é/ü\";\napp.delete('/\"', h);\napp.put(\"\", h);\napp.all(\"/\", 1, 2);\n\
        client.request(\"/pkg.Service/Method\");\nfetch('/é.É/Ü');\n";
    let go = "package main\n\nimport (\n\t\"net/http\"\n\t. \"é\"\n\t_ \"ü\"\n\té \"x/é\"\n\t\"\"\n)\n\n\
        func main() {\n\tmux.HandleFunc(\"/x\")\n\tmux.HandleFunc(\"/x\", h)\n\
        \tmux.Handle(\"GET /é\", é.h)\n\tr.GET(\"/é\", func() {})\n\tHandleFunc(\"/x\", h)\n\
        \thttp.Get(\"http://é\")\n\tmux.HandleFunc(\"GET \", h)\n\tmux.HandleFunc(\" /x\", h)\n\
        \tmux.HandleFunc(\"é /x\", h, h, h)\n\ta.b.c.HandleFunc(`/é`, h)\n\
        \tf().HandleFunc(\"/x\", h)\n\tr.POST(\"/x\", )\n\tclient.Do(\"/pkg.Service/Method\")\n}\n";
    let rust = "fn main() {\n    r.route(\"/x\");\n    r.route(\"/x\", get(h).post(g));\n\
        \x20   Router::new().route(\"/é\", get(a::h)).route(\"/y\", é);\n    route(\"/x\", 1, 2);\n\
        \x20   m!(f());\n    m!(a::b());\n    m!(::b());\n    m!(.f());\n    m!(self.f());\n\
        \x20   m!(x.f());\n    m!(crate::a::b::c());\n    m!(:: :: f());\n    m!(a :: (x));\n\
        \x20   m!(super::super::é());\n    m!(self::f(g(h(i()))));\n    m!(é!(ü()));\n\
        \x20   m!(()()());\n    m!(f()g()::h());\n    client.get(\"http://é\");\n\
        \x20   reqwest::get(\"https://é/ü?x\");\n    call(r#\"é\"#, b\"x\", 'é', \"\\\"\");\n}\n\
        #[get(\"/é\")]\nstruct S;\n#[post(\"/x\")]\n#[get(\"/y\")]\nfn h() {}\n#[get(\"/z\")]\n";
    let python = "@app.route(\"/é\")\n@app.get(\"/x\")\nclass C:\n    @app.post(\"/y\")\n\
        \x20   def m(self):\n        requests.get(\"http://é\")\n        requests.get(f\"/x/{é}\")\n\
        \x20       f(rb'x', \"\"\"é\"\"\", '''\"''', f\"{a}{b}\", \"\"\"\"\"\", '')\n\
        \x20       session.post('http://é/' + x)\n\n@app.route(\"/z\")\n";
    let java = "package é;\n\nimport é.ü.X;\nimport a.*;\nimport static a.b.C.m;\n\n\
        class A {\n    @GetMapping(\"/é\")\n    void m() {\n        client.get(\"http://é\");\n\
        \x20       http.send(\"/x\");\n        restTemplate.getForObject(\"/é/{ü}\", A.class);\n    }\n\
        \x20   @PostMapping(\"/y\")\n    @RequestMapping(value = \"/z\", method = é)\n}\n";
    let c = "#include <>\n#include \"\"\n#include <é/ü.h>\n#include \"../../../x.h\"\n\n\
        int main(void) {\n    http_get(\"http://é\");\n    curl_easy_setopt(c, URL, \"https://é/ü\");\n\
        \x20   client_get(\"/é\");\n    return f(\"é\", 'é', L\"é\", u8\"é\");\n}\n";
    let csharp = "using System;\nusing é = Ü.É;\nusing static É.Ü;\n\nnamespace É {\n\
        \x20   class A {\n        [HttpGet(\"/é\")]\n        void M() {\n\
        \x20           client.GetAsync(\"http://é\");\n            client.GetAsync($\"/x/{é}\");\n\
        \x20           F($@\"é\", @\"\"\"\", \"\");\n        }\n        [Route(\"/y\")]\n    }\n}\n";
    let ruby = "require \".\"\nrequire_relative \"../..\"\nrequire \"é\"\nrequire \"\"\n\n\
        get \"/é\" do\nend\n\nclass A\n  def m\n    Net::HTTP.get(\"http://é\")\n\
        \x20   client.get(\"/é/#{ü}\")\n    f('é', \"é\", %q(é), :\"é\")\n  end\nend\n";
    let comments = "/// a\n// b\nfn f() {\n    // c\n    /* d */ let x = 1; // e\n    {\n\
        \x20       // f\n        {\n            /// g\n            fn g() {}\n        }\n    }\n}\n\
        //! é\n/*! é */\n// h\r\n/// é\r\n\r\nfn i() {}\n// last";
    let mut cases: Vec<(String, Vec<u8>)> = Vec::new();
    for (path, text) in [
        ("src/hostile.js", js),
        ("src/hostile.ts", js),
        ("src/hostile.tsx", js),
        ("src/hostile.go", go),
        ("src/hostile.rs", rust),
        ("src/hostile.py", python),
        ("src/Hostile.java", java),
        ("src/hostile.c", c),
        ("src/hostile.cpp", c),
        ("src/Hostile.cs", csharp),
        ("src/hostile.rb", ruby),
        ("src/comments.rs", comments),
        ("src/comments.c", comments),
        ("src/comments.go", comments),
        ("src/comments.js", comments),
        ("src/comments.java", comments),
        ("src/comments.cs", comments),
    ] {
        cases.push((path.to_string(), text.as_bytes().to_vec()));
    }
    // Each source once more as the wrong language: a parser that sees nothing it knows.
    for (path, text) in [
        ("wrong/a.rs", js),
        ("wrong/a.py", rust),
        ("wrong/a.go", python),
        ("wrong/a.js", go),
        ("wrong/a.java", ruby),
        ("wrong/a.c", java),
        ("wrong/a.cs", c),
        ("wrong/a.rb", csharp),
    ] {
        cases.push((path.to_string(), text.as_bytes().to_vec()));
    }
    cases
}

/// Every hostile manifest and interface file, each at a path of its own.
fn hostile_manifests_and_interfaces() -> Vec<(String, Vec<u8>)> {
    let mut cases = Vec::new();
    cases.extend(variants("m/pom", "pom.xml", XML));
    cases.extend(variants("m/csproj", "app.csproj", XML));
    cases.extend(variants("m/gemfile", "Gemfile", GEMFILE));
    cases.extend(variants("m/gemspec", "x.gemspec", GEMSPEC));
    cases.extend(variants("m/req", "requirements.txt", REQUIREMENTS));
    cases.extend(variants("m/reqdev", "dev-requirements.txt", REQUIREMENTS));
    cases.extend(variants("i/yaml", "openapi.yaml", YAML));
    cases.extend(variants("i/yml", "api.yml", YAML));
    cases.extend(variants("i/json", "openapi.json", OPENAPI_JSON));
    cases.extend(variants("m/npm", "package.json", PACKAGE_JSON));
    cases.extend(variants("m/npm-as-api", "package.json", OPENAPI_JSON));
    cases.extend(variants("i/json-as-npm", "api.json", PACKAGE_JSON));
    cases.extend(variants("i/proto", "api.proto", PROTO));
    cases.extend(variants(
        "m/toml",
        "Cargo.toml",
        &[
            "[package]\nname = \"é\"\nversion = \"ü\"\n[dependencies]\n\"é\" = \"1\"\nü = { version = \"é\", optional = true }\n",
            "[dependencies\n",
            "[workspace.dependencies]\né = { path = \"../é\" }\n[target.'cfg(é)'.dependencies]\na = \"1\"\n",
        ],
    ));
    cases.extend(variants(
        "m/pyproject",
        "pyproject.toml",
        &[
            "[project]\nname = \"é\"\ndependencies = [\"é\", \"a[é\", \"a ; é\", \"\", \"a[x]>=1\"]\n",
            "[tool.poetry.dependencies]\né = \"1\"\nü = { version = \"é\", optional = true }\n",
            "[project.optional-dependencies]\né = [\"é==1\", \"\u{a0}\"]\n",
        ],
    ));
    cases.extend(variants(
        "m/setupcfg",
        "setup.cfg",
        &[
            "[metadata]\nname = é\n[options]\ninstall_requires =\n  é\n  a[é\n  a ; é\n",
            "[options.extras_require]\né =\n  ü==1\n[",
        ],
    ));
    cases.extend(variants(
        "m/gomod",
        "go.mod",
        &[
            "module é\n\nrequire (\n\té v1\n\tü\n)\nrequire é\nrequire\n",
            "module\nrequire (\n",
            "module \"é\" // é\nrequire é v1 // indirect\nreplace é => ../é\n",
        ],
    ));
    cases
}

// ---------------------------------------------------------------------------
// A small tree in which every import resolver of the link step has work
// ---------------------------------------------------------------------------

/// Files of the service repository: one small project per language family, with
/// imports that resolve, imports that climb out of the tree, imports with non-ASCII
/// names, and the manifests, routes and `.proto` service the client repository uses.
const SERVICE_FILES: &[(&str, &str)] = &[
    (
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    ),
    (
        "src/lib.rs",
        "pub mod a;\npub mod é;\nuse crate::a::f;\nuse self::a::*;\nuse super::x;\n\
         use a::{self, g as h};\nuse pricing_core::a::S;\nuse std::fmt;\nuse crate;\nuse ::*;\n\n\
         /// The top.\npub fn top() {\n    f();\n    a::f();\n    self::a::g();\n    crate::a::f();\n\
         \x20   h();\n    S::new();\n    Missing::new();\n    x.m();\n    println!(\"{}\", a::f());\n\
         \x20   pricing_core::a::f();\n    fmt::format();\n}\n",
    ),
    (
        "src/a.rs",
        "use super::top;\nuse super::super::super::y;\nuse crate::é::ü as ö;\n\npub fn f() {}\n\
         pub fn g() {}\npub struct S;\nimpl S {\n    pub fn new() -> S {\n        S\n    }\n\
         \x20   fn m(&self) {\n        self.m();\n        self.n();\n        Self::new();\n        top();\n\
         \x20       ö();\n    }\n}\n",
    ),
    (
        "src/é.rs",
        "pub fn ü() {\n    crate::a::f();\n    super::a::g();\n}\n",
    ),
    (
        "src/routes.rs",
        "fn routes() {\n    Router::new().route(\"/v1/items/:id\", get(show).post(create));\n}\n\
         fn show() {}\nfn create() {}\n",
    ),
    (
        "proto/pricing.proto",
        "syntax = \"proto3\";\n\npackage pricing;\n\nimport \"proto/é.proto\";\n\n\
         service Pricing {\n  rpc Quote (QuoteRequest) returns (QuoteReply);\n}\n",
    ),
    ("proto/é.proto", "syntax = \"proto3\";\npackage é;\n"),
    (
        "openapi.yaml",
        "openapi: 3.0.3\npaths:\n  /v1/orders/{id}:\n    get:\n      operationId: getOrder\n",
    ),
    (
        "py/pkg/__init__.py",
        "from . import m\nfrom .m import *\nfrom .. import y\nfrom .... import *\n",
    ),
    (
        "py/pkg/m.py",
        "import pkg.m as é\nfrom pkg import m\nfrom pkg.m import helper as h\nimport os\n\
         from é import ü\nfrom . import *\nfrom .é.ü import ö\n\n\ndef helper():\n    return 1\n\n\n\
         class C:\n    def a(self):\n        self.b()\n        helper()\n        h()\n        m.helper()\n\
         \x20       é.helper()\n        os.getcwd()\n\n    def b(self):\n        pass\n",
    ),
    (
        "js/package.json",
        "{\n  \"name\": \"@acme/web\",\n  \"version\": \"0.1.0\",\n  \"dependencies\": {\n    \"left-pad\": \"1\"\n  }\n}\n",
    ),
    (
        "js/src/index.js",
        "import { q as é } from \"./q\";\nimport * as ns from \"./q.js\";\n\
         import d from \"@acme/web/src/q\";\nimport x from \"@acme/web\";\nimport y from \"@acme/webé\";\n\
         export * from \".\";\nexport * from \"..\";\nimport z from \"../../../..\";\n\
         const { q } = require(\"./q\");\né();\nns.q();\nd();\nq();\nx.q();\ny();\nz.q();\n",
    ),
    (
        "js/src/q.ts",
        "export function q() {\n  return 1;\n}\nexport class K {\n  m() {\n    this.m();\n    q();\n  }\n}\n",
    ),
    ("go/go.mod", "module example.test/acme/svc\n\ngo 1.22\n"),
    (
        "go/main.go",
        "package main\n\nimport (\n\t\"example.test/acme/svc/sub\"\n\té \"example.test/acme/svc/sub\"\n\
         \t. \"example.test/acme/svc/sub\"\n\t_ \"example.test/acme/svc/sub\"\n\t\"example.test/acme/svcx\"\n\
         \t\"fmt\"\n\t\"a/b/sub\"\n\t\"\"\n\t\"/\"\n)\n\nfunc main() {\n\tsub.Price()\n\té.Price()\n\tPrice()\n\
         \tfmt.Println()\n}\n",
    ),
    (
        "go/sub/sub.go",
        "package sub\n\nfunc Price() int { return 1 }\n",
    ),
    (
        "java/a/b/C.java",
        "package a.b;\n\nimport a.b.D;\nimport a.b.*;\nimport static a.b.D.make;\nimport é.ü.X;\n\n\
         public class C {\n    void m() {\n        D.make();\n        make();\n        n();\n        this.n();\n\
         \x20       X.y();\n    }\n\n    void n() {}\n}\n",
    ),
    (
        "java/a/b/D.java",
        "package a.b;\n\npublic class D {\n    static D make() {\n        return new D();\n    }\n}\n",
    ),
    ("c/a.h", "int price(int);\n"),
    (
        "c/a.c",
        "#include \"a.h\"\n#include <>\n#include \"../../../x.h\"\n#include <é/ü.h>\n\
         #include \"sub/../a.h\"\n#include <c/a.h>\n\nint price(int x) { return x; }\n\
         int main(void) { return price(1); }\n",
    ),
    (
        "cs/A.cs",
        "using System;\nusing N;\nusing Al = N.T;\nusing static N.T;\nusing É;\n\nnamespace M {\n\
         \x20   class A {\n        void Run() {\n            T.Make();\n            Al.Make();\n\
         \x20           Make();\n            Run();\n        }\n    }\n}\n",
    ),
    (
        "cs/T.cs",
        "namespace N {\n    public class T {\n        public static T Make() {\n            return new T();\n\
         \x20       }\n    }\n}\n",
    ),
    (
        "rb/lib/a.rb",
        "require \".\"\nrequire_relative \"../..\"\nrequire \"é\"\nrequire \".é\"\nrequire \"\"\n\
         require \"b\"\nrequire_relative \"b\"\n\nclass A\n  def run\n    B.new.price\n    helper\n  end\n\n\
         \x20 def helper\n  end\nend\n",
    ),
    ("rb/lib/b.rb", "class B\n  def price\n    1\n  end\nend\n"),
];

/// Files of the client repository: it requires the service's packages, calls its
/// routes and its gRPC method, and imports its `.proto` file.
const CLIENT_FILES: &[(&str, &str)] = &[
    (
        "Cargo.toml",
        "[package]\nname = \"client\"\nversion = \"0.1.0\"\n\n[dependencies]\npricing-core = \"0.1\"\n",
    ),
    (
        "package.json",
        "{\n  \"name\": \"@acme/client\",\n  \"dependencies\": {\n    \"@acme/web\": \"^0.1.0\"\n  }\n}\n",
    ),
    (
        "src/main.rs",
        "fn main() {\n    client.get(\"/v1/items/7\");\n    client.get(\"http://h/v1/orders/9?x#y\");\n\
         \x20   client.call(\"/pricing.Pricing/Quote\");\n    client.get(\"/é/ü\");\n\
         \x20   client.call(\"/é.Pricing/Quote\");\n}\n",
    ),
    (
        "api/gateway.proto",
        "syntax = \"proto3\";\n\nimport \"proto/pricing.proto\";\nimport \"é.proto\";\nimport \"\";\n",
    ),
];

fn as_cases(files: &[(&str, &str)]) -> Vec<(String, Vec<u8>)> {
    files
        .iter()
        .map(|(path, text)| (path.to_string(), text.as_bytes().to_vec()))
        .collect()
}

fn commit_all(repo: &mut TestRepo, files: &[(String, Vec<u8>)], message: &str) {
    for (path, bytes) in files {
        repo.write(path, bytes);
    }
    repo.commit(message);
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

/// One tool call that must answer or refuse, and never report a caught panic or any
/// other fault of the server.
fn answer(ctx: &mut exograph::mcp::Ctx, tool: &str, args: Value) -> Option<Value> {
    match call_tool(ctx, tool, &args) {
        Ok(value) => Some(value),
        Err(e) => {
            assert_ne!(e.code(), "internal", "{tool} {args}: {e}");
            None
        }
    }
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

/// `detect.rs` lines 12, 25 and 63: the directory of a path, the extension of a file
/// name, and the first 256 bytes of a `#!` line.
#[test]
fn odd_paths_and_shebang_lines_are_read_without_a_panic() {
    assert_none_panics("paths and #! lines", &odd_paths_and_shebangs());
    // The cut at 256 bytes is made, and a line that is cut inside a character names no
    // interpreter instead of panicking.
    let mut inside = b"#!".to_vec();
    inside.extend(std::iter::repeat_n(b'a', 255));
    inside.extend("é python\n".as_bytes());
    assert_eq!(syntax::detect_lang("bin/x", &inside), None);
    assert_eq!(
        syntax::detect_lang("é/ü", b"#!/usr/bin/env python3\n"),
        Some("python")
    );
    assert_eq!(syntax::detect_lang("é.é/x.RS", b""), Some("rust"));
}

/// `manifest.rs` (21 hits) and the readers of `iface.rs` (27 of its 30 hits): every
/// hostile manifest and interface file.
#[test]
fn hostile_manifests_and_interface_files_are_read_without_a_panic() {
    let cases = hostile_manifests_and_interfaces();
    assert!(cases.len() > 300, "{} cases", cases.len());
    assert_none_panics("manifests and interface files", &cases);

    // The readers were reached, not skipped: each kind of file gives rows.
    let pom = syntax::extract(
        "pom.xml",
        "<project><dependencies><dependency><groupId>é</groupId><artifactId>ü</artifactId>\
         </dependency></dependencies></project>"
            .as_bytes(),
    );
    assert_eq!(pom.deps.len(), 1, "{:?}", pom.deps);
    let gems = syntax::extract("Gemfile", "gem 'é', \"ü\"\n".as_bytes());
    assert_eq!(gems.deps[0].package, "é");
    assert_eq!(gems.deps[0].version.as_deref(), Some("ü"));
    let spec = syntax::extract("x.gemspec", "s.add_dependency('é', \"ü\")\n".as_bytes());
    assert_eq!(spec.deps[0].package, "é");
    let yaml = syntax::extract(
        "openapi.yaml",
        "openapi: 3\npaths:\n  \"/é\":\n    get:\n".as_bytes(),
    );
    assert_eq!(yaml.apis.len(), 1, "{:?}", yaml.apis);
    let json = syntax::extract(
        "openapi.json",
        "{\"openapi\":\"3\",\"paths\":{\"/é\\\"\":{\"get\":{}}}}".as_bytes(),
    );
    assert_eq!(json.apis.len(), 1, "{:?}", json.apis);
    let proto = syntax::extract(
        "é.proto",
        "package é; service S { rpc M (A) returns (B); } import \"é.proto\";".as_bytes(),
    );
    assert_eq!(proto.apis[0].name, "é.S/M");
    assert_eq!(proto.refs[0].name, "é.proto");
}

/// `lang_go.rs:245`, `lang_js.rs:458`, the six hits of `lang_rust.rs`, the thirteen of
/// `walk.rs` and the route vocabulary of `iface.rs` (lines 27, 41, 46, 210).
#[test]
fn hostile_source_files_are_walked_without_a_panic() {
    let cases = hostile_sources();
    assert_none_panics("source files", &cases);

    // Reached, not skipped: routes, client calls and calls inside macros are found.
    let js = syntax::extract(
        "a.js",
        b"app.get(\"/x\", h);\nfetch(\"HTTPS://h/\xc3\xa9?x#y\");\n",
    );
    assert_eq!(js.apis.len(), 1, "{:?}", js.apis);
    assert!(
        js.refs.iter().any(|r| r.kind == "client_url"),
        "{:?}",
        js.refs
    );
    let go = syntax::extract(
        "a.go",
        b"package main\nfunc main() {\n\tmux.HandleFunc(\"GET /x\", h)\n}\n",
    );
    assert_eq!(go.apis.len(), 1, "{:?}", go.apis);
    let rust = syntax::extract(
        "a.rs",
        b"fn main() {\n    r.route(\"/x\", get(h));\n    m!(a::b(), self.f(), .g());\n}\n",
    );
    assert_eq!(rust.apis.len(), 1, "{:?}", rust.apis);
    let calls: Vec<&str> = rust
        .refs
        .iter()
        .filter(|r| r.kind == "call")
        .map(|r| r.name.as_str())
        .collect();
    assert!(calls.contains(&"a::b"), "{calls:?}");
    assert!(calls.contains(&"self.f"), "{calls:?}");
    assert!(calls.contains(&".g"), "{calls:?}");
}

/// The mutations of one seed file: cut after every character, and a two-byte character
/// put in before every character. With `thorough`, also cut before every character,
/// each character removed, and each of a dozen delimiters put in everywhere.
fn mutations(path: &str, bytes: &[u8], thorough: bool) -> Vec<(String, Vec<u8>)> {
    let Ok(text) = std::str::from_utf8(bytes) else {
        return Vec::new();
    };
    let mut out: Vec<(String, Vec<u8>)> = Vec::new();
    let mut push = |text: String| out.push((path.to_string(), text.into_bytes()));
    let inserts: &[&str] = if thorough {
        &[
            "é", "\"", "'", "<", ">", "\\", "/", ":", "=", "#", ".", "!", "(", "\n", "`",
        ]
    } else {
        &["é"]
    };
    let boundaries: Vec<usize> = text
        .char_indices()
        .map(|(at, _)| at)
        .chain([text.len()])
        .collect();
    for (n, at) in boundaries.iter().copied().enumerate() {
        let (head, tail) = text.split_at(at);
        push(head.to_string());
        for insert in inserts {
            push(format!("{head}{insert}{tail}"));
        }
        if thorough {
            push(tail.to_string());
            if let Some(next) = boundaries.get(n + 1) {
                let (_, after) = text.split_at(*next);
                push(format!("{head}{after}"));
            }
        }
    }
    out
}

/// One well-formed file per reader, for the mutations to start from.
fn seeds() -> Vec<(String, Vec<u8>)> {
    let mut seeds = as_cases(SERVICE_FILES);
    seeds.extend(as_cases(CLIENT_FILES));
    for (path, text) in [
        (
            "pom.xml",
            "<?xml version=\"1.0\"?>\n<!-- c --><project xmlns='x'><groupId>g</groupId>\
             <artifactId>a</artifactId><dependencies><dependency><groupId>h</groupId>\
             <artifactId>b</artifactId><version><![CDATA[1]]></version></dependency>\
             </dependencies></project>\n",
        ),
        (
            "app.csproj",
            "<Project Sdk=\"x\"><PropertyGroup><PackageId>p</PackageId></PropertyGroup><ItemGroup>\
             <PackageReference Include=\"a\" Version='1' /></ItemGroup></Project>\n",
        ),
        (
            "Gemfile",
            "source \"x\"\ngroup :test do\n  gem 'a', \"~> 1\", '< 2' # c\nend\ngem(\"b\")\n",
        ),
        (
            "x.gemspec",
            "Gem::Specification.new do |s|\n  s.name = \"a\"\n  s.version = '1'\n\
             \x20 s.add_dependency \"b\", '>= 1'\n  s.add_development_dependency('c')\nend\n",
        ),
        (
            "requirements.txt",
            "a==1 # c\nb[x,y]>=2 ; python_version < '3'\n-r other.txt\nc @ http://h/c\n",
        ),
        (
            "openapi.json",
            "{\n  \"openapi\": \"3\",\n  \"paths\": {\n    \"/a/{b}\": {\"get\": {}, \"post\": {}},\n    \"/c\\\"\": {}\n  }\n}\n",
        ),
        (
            "api.yaml",
            "openapi: 3\ninfo:\n  title: t\npaths:\n  \"/a/{b}\":\n    get:\n    'post':\n  /c: # d\n",
        ),
        (
            "bin/run",
            "#!/usr/bin/env -S python3.12 -u\nimport os\n\n@app.route(\"/a\")\ndef f():\n    requests.get(f\"http://h/{x}\")\n",
        ),
        (
            "web/app.ts",
            "import { a } from \"./a\";\napp.get(\"/a/:b\", h);\nfetch(`https://h/a/${b}?c#d`);\n\
             // c\nexport class K { m() { return api.post(\"/a\"); } }\n",
        ),
        (
            "cmd/main.go",
            "package main\n\nimport \"net/http\"\n\n// c\nfunc main() {\n\tmux.HandleFunc(\"GET /a/{b}\", h)\n\
             \thttp.Get(\"http://h/a\")\n}\n",
        ),
        (
            "src/macros.rs",
            "/// d\n#[get(\"/a\")]\nfn h() {\n    m!(a::b(c), self.d(), .e(), f());\n\
             \x20   r.route(\"/a/:b\", get(h).post(a::h));\n    client.get(\"http://h/a\");\n}\n",
        ),
    ] {
        seeds.push((path.to_string(), text.as_bytes().to_vec()));
    }
    seeds
}

/// Every seed cut after each of its characters, and with a two-byte character put in
/// before each: the offsets every reader computes are tried at every position.
#[test]
fn every_cut_of_the_seed_files_is_extracted_without_a_panic() {
    let seeds = seeds();
    assert_none_panics("the seed files themselves", &seeds);
    let mut tried = 0;
    for (path, bytes) in &seeds {
        let cases = mutations(path, bytes, false);
        tried += cases.len();
        assert_none_panics("cuts and insertions", &cases);
    }
    assert!(tried > 10_000, "{tried} inputs");
}

#[test]
#[ignore = "audit P0 evidence, slow: every seed file with each of fifteen delimiters put in at every position, cut from both ends, and with each character removed"]
fn every_mutation_of_the_seed_files_is_extracted_without_a_panic() {
    let mut tried = 0;
    for (path, bytes) in &seeds() {
        let cases = mutations(path, bytes, true);
        tried += cases.len();
        assert_none_panics("mutations", &cases);
    }
    assert!(tried > 80_000, "{tried} inputs");
}

/// The surface a file really reaches. The hostile files are committed to a git
/// repository, emptied in a second commit and brought back in a third, with the small
/// projects of [`SERVICE_FILES`] beside them; a second repository uses the first. Both
/// are mirrored and indexed by `sync_all`, which extracts every file (and both sides of
/// every change, for the history stage), links each head and derives the
/// cross-repository edges. Then the tools are asked about them, and every `n`th file is
/// read at the head and at the first commit, where `read` parses the content itself
/// (`src/mcp/tools/read.rs`, `symbols_of`).
///
/// No tool call may fail with `internal`, which is what a caught panic is reported as.
/// Returns the number of `read` calls that answered.
fn index_and_ask(hostile: &[(String, Vec<u8>)], every: usize) -> usize {
    let tmp = tempfile::tempdir().unwrap();
    let mut service = TestRepo::init(tmp.path().join("up/service"));
    commit_all(&mut service, hostile, "Add the hostile files");
    let first = service.head().to_hex();
    let emptied: Vec<(String, Vec<u8>)> = hostile
        .iter()
        .map(|(path, _)| (path.clone(), b"\n".to_vec()))
        .collect();
    commit_all(&mut service, &emptied, "Empty the hostile files");
    commit_all(&mut service, hostile, "Bring the hostile files back");
    commit_all(&mut service, &as_cases(SERVICE_FILES), "Add the projects");

    let mut client = TestRepo::init(tmp.path().join("up/client"));
    commit_all(&mut client, &as_cases(CLIENT_FILES), "Add the client");

    let t = TestRoot::new(
        tmp.path().join("root"),
        &[(SERVICE, &service), (CLIENT, &client)],
    );
    sync(&t);

    // The link step ran and resolved references in the service repository, some of
    // them through imports.
    let view = RepoView::open(&t.root, SERVICE).unwrap();
    let edges: i64 = view
        .conn
        .query_row("SELECT count(*) FROM edge", [], |r| r.get(0))
        .unwrap();
    assert!(edges >= 20, "{edges} edges");
    let resolvers: Vec<String> = view
        .conn
        .prepare("SELECT DISTINCT resolver FROM edge ORDER BY resolver")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    assert!(
        resolvers.contains(&"import".to_string()),
        "the import resolvers ran: {resolvers:?}"
    );
    drop(view);

    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();
    // The cross-repository pass ran: a package edge, a route edge and a gRPC edge.
    let links = answer(&mut ctx, "links", json!({"repo": CLIENT, "limit": 200}))
        .expect("links answers for the client repository");
    let text = links.to_string();
    for kind in ["package", "route", "schema"] {
        assert!(
            text.contains(&format!("\"kind\":\"{kind}\"")),
            "no {kind} edge in {text}"
        );
    }
    assert!(
        text.contains("pricing.Pricing/Quote"),
        "the gRPC literal is an edge: {text}"
    );

    answer(&mut ctx, "status", json!({})).expect("status answers");
    answer(&mut ctx, "map", json!({})).expect("map answers");
    answer(&mut ctx, "map", json!({"node": SERVICE}));
    answer(&mut ctx, "links", json!({"repo": SERVICE, "limit": 200}));
    for query in ["é", "price", "HandleFunc", "<![CDATA[", "gem 'é'"] {
        answer(
            &mut ctx,
            "search",
            json!({"query": query, "mode": "literal"}),
        );
        answer(
            &mut ctx,
            "search",
            json!({"query": query, "mode": "literal", "repo": [SERVICE], "ref": first}),
        );
    }
    for name in [
        "f", "g", "top", "S", "new", "m", "helper", "q", "Price", "make", "price", "Make", "é",
        "ü", "main", "h", "C", "K", "B",
    ] {
        for op in ["definitions", "references", "callers", "callees"] {
            answer(
                &mut ctx,
                "symbol",
                json!({"op": op, "name": name, "depth": 5, "limit": 200}),
            );
        }
    }
    answer(&mut ctx, "history", json!({"op": "log", "repo": [SERVICE]}));
    answer(
        &mut ctx,
        "history",
        json!({"op": "log", "repo": [SERVICE], "symbol": "main"}),
    );

    let mut read = 0;
    for (path, _) in hostile
        .iter()
        .chain(as_cases(SERVICE_FILES).iter())
        .step_by(every)
    {
        for args in [
            json!({"repo": SERVICE, "path": path}),
            json!({"repo": SERVICE, "path": path, "commit": first}),
            json!({"repo": SERVICE, "path": path, "commit": first, "verbosity": "detailed"}),
        ] {
            if answer(&mut ctx, "read", args).is_some() {
                read += 1;
            }
        }
        answer(
            &mut ctx,
            "symbol",
            json!({"op": "outline", "repo": [SERVICE], "path": path}),
        );
    }
    // The session is still usable after all of it.
    answer(&mut ctx, "status", json!({})).expect("status answers at the end");
    read
}

/// The 36 hits of `link.rs` and the 5 of `xedge.rs`, which no single file reaches, and
/// every hostile file of this audit, through the indexer and the tools.
#[test]
#[ignore = "audit P0 evidence, slow: every hostile manifest, interface file, source file and #! script committed to a repository, indexed with its history, linked, and read through the tools"]
fn a_mirror_of_every_hostile_file_is_indexed_linked_and_answered() {
    let mut hostile = hostile_manifests_and_interfaces();
    hostile.extend(hostile_sources());
    // Paths git or the file system would refuse or fold are left to the extract tests.
    hostile.extend(
        odd_paths_and_shebangs()
            .into_iter()
            .filter(|(path, _)| path.starts_with("bin/")),
    );
    assert!(hostile.len() > 400, "{} files", hostile.len());
    let read = index_and_ask(&hostile, 1);
    assert!(read > 800, "{read} reads answered");
}

/// Nesting that no bracket count sees: a call on a chain of 600,000 members, a sum of
/// 600,000 terms, 150,000 `else if` branches, and the like, each just under the 2 MiB
/// the indexer reads. The parser may give up (`failed`); what must not happen is a
/// stack overflow, which ends the process and cannot be caught.
#[test]
#[ignore = "audit P0 evidence, slow: files of about 2 MiB that nest hundreds of thousands deep without brackets"]
fn deep_nesting_without_brackets_does_not_overflow_the_stack() {
    let chain = |head: &str, link: &str, tail: &str| -> Vec<u8> {
        let count = (1_900_000 - head.len() - tail.len()) / link.len();
        let mut text = String::with_capacity(2_000_000);
        text.push_str(head);
        for _ in 0..count {
            text.push_str(link);
        }
        text.push_str(tail);
        text.into_bytes()
    };
    let cases: Vec<(&str, Vec<u8>)> = vec![
        ("members.js", chain("a", "\n.b", "();\n")),
        ("sum.js", chain("x = 1", "\n+1", ";\n")),
        ("ternary.js", chain("x = ", "a ? b :\n", "c;\n")),
        ("arrows.ts", chain("const f = ", "x =>\n", "1;\n")),
        ("assign.js", chain("", "a =\n", "1;\n")),
        ("not.js", chain("x = ", "!\n", "1;\n")),
        ("members.rs", chain("fn f() {\n    a", "\n.b", "();\n}\n")),
        (
            "else_if.rs",
            chain("fn f() {\n    if a {}", "\nelse if a {}", "\n}\n"),
        ),
        ("refs.rs", chain("fn f(x: ", "&\n", "u8) {}\n")),
        ("paths.rs", chain("use a", "\n::b", ";\n")),
        ("members.py", chain("x = (a", "\n.b", ")\n")),
        ("lambdas.py", chain("x = ", "lambda:\\\n", "1\n")),
        ("not.py", chain("x = ", "not \\\n", "1\n")),
        ("members.go", chain("package p\n\nvar x = a", ".\nb", "\n")),
        ("pointers.go", chain("package p\n\nvar x ", "*\n", "int\n")),
        (
            "else_if.go",
            chain(
                "package p\n\nfunc f() {\n\tif a {\n\t}",
                " else if a {\n\t}",
                "\n}\n",
            ),
        ),
        ("sum.c", chain("int x = 1", "\n+1", ";\n")),
        ("pointers.c", chain("int ", "*\n", "x;\n")),
        ("members.cpp", chain("int x = a", "\n.b", ";\n")),
        (
            "Members.java",
            chain("class A {\n    int x = a", "\n.b", ";\n}\n"),
        ),
        (
            "Members.cs",
            chain("class A {\n    int x = a", "\n.b", ";\n}\n"),
        ),
        ("members.rb", chain("x = a", "\n.b", "\n")),
        ("elsif.rb", chain("if a\n", "elsif a\n", "end\n")),
    ];
    for (path, bytes) in &cases {
        let started = std::time::Instant::now();
        let extracted = syntax::extract(path, bytes);
        eprintln!(
            "{path}: {} bytes, parse {:?}, {} symbols, {} references, {:?}",
            bytes.len(),
            extracted.parse,
            extracted.syms.len(),
            extracted.refs.len(),
            started.elapsed()
        );
    }
}

/// Names a reference row never holds when the walker wrote it, put there on disk.
const TAMPERED_NAMES: &[&str] = &[
    "",
    " as ",
    "a as ",
    " as b",
    "::",
    "::*",
    "crate",
    "self",
    "super",
    "super::super::super::super::x",
    "crate::*",
    "a::*",
    ".",
    "..",
    "...",
    ".x",
    "..x as é",
    "é",
    "é.ü",
    "é::ü",
    "./",
    "../",
    "../../..",
    ".#x",
    "./é#*",
    "./q#default as é",
    "./q#q as é",
    "#",
    "##",
    "@acme/web",
    "@acme/web/",
    "@acme/webé",
    "example.test/acme/svc",
    "example.test/acme/svc/",
    "example.test/acme/svcé",
    "<>",
    "<é>",
    "<../../x.h>",
    "a.*",
    "*",
    ".*",
    "a..b",
    "é as é as é",
    "!",
    "a!",
    "->",
    "a->b",
    "?.",
    "self.é",
    "this.é",
    ".é",
    "é.new",
    "S::new",
    "N.T",
    "pkg.m",
    "a.b.D",
    "b.rb",
];

/// Runs the link step over `conn` as it is, then over each of a list of changes to its
/// rows that the indexer never makes: reference names of every shape on every
/// reference, enclosing ids that name nothing, qualified names that do not end with the
/// name, other languages, other paths, gaps in `local_id`. Each change is made inside a
/// savepoint and rolled back, so every change meets the rows as they were. The link
/// step must answer or fail with an error; a panic fails the test.
fn link_over_changed_rows(conn: &Connection, ref_id: i64) {
    conn.execute_batch("BEGIN").unwrap();
    let relink = |what: &str, change: &dyn Fn()| -> Option<u64> {
        conn.execute_batch("SAVEPOINT change; DELETE FROM edge")
            .unwrap();
        change();
        let outcome = catch_unwind(AssertUnwindSafe(|| {
            syntax::link(conn, ref_id).map(|stats| stats.edges)
        }));
        conn.execute_batch("ROLLBACK TO change; RELEASE change")
            .unwrap();
        match outcome {
            Ok(result) => result.ok(),
            Err(_) => panic!("the link step panicked after: {what}"),
        }
    };
    let untouched = relink("nothing", &|| {}).expect("the untouched rows link");
    assert!(untouched >= 20, "{untouched} edges before any change");
    let by_import: i64 = {
        conn.execute_batch("SAVEPOINT look; DELETE FROM edge")
            .unwrap();
        syntax::link(conn, ref_id).unwrap();
        let count = conn
            .query_row(
                "SELECT count(*) FROM edge WHERE resolver = 'import'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        conn.execute_batch("ROLLBACK TO look; RELEASE look")
            .unwrap();
        count
    };
    assert!(by_import >= 5, "{by_import} edges through imports");

    let refs: Vec<(i64, i64)> = conn
        .prepare("SELECT blob_id, local_id FROM ref ORDER BY blob_id, local_id")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    assert!(refs.len() > 100, "{} refs", refs.len());
    let mut linked = 0;
    for shift in 0..TAMPERED_NAMES.len() {
        let rename = || {
            let mut update = conn
                .prepare_cached("UPDATE ref SET name = ?3 WHERE blob_id = ?1 AND local_id = ?2")
                .unwrap();
            for (i, (blob, local)) in refs.iter().enumerate() {
                let name = TAMPERED_NAMES
                    .get((i + shift) % TAMPERED_NAMES.len())
                    .copied()
                    .unwrap_or("");
                update.execute((blob, local, name)).unwrap();
            }
        };
        if relink(&format!("reference names, shift {shift}"), &rename).is_some() {
            linked += 1;
        }
    }
    assert_eq!(
        linked,
        TAMPERED_NAMES.len(),
        "odd names are no error either"
    );

    for change in [
        // Every enclosing id names a symbol that is not there.
        "UPDATE ref SET enclosing = 4000000000",
        "UPDATE ref SET enclosing = 4000000000, kind = 'call', name = 'self.m'",
        "UPDATE ref SET enclosing = 0, kind = 'call', name = 'this.n'",
        "UPDATE ref SET kind = 'import'",
        "UPDATE ref SET kind = 'type', name = 'é.ü'",
        "UPDATE ref SET kind = 'call'",
        // Qualified names that do not end with the name, and names longer than them.
        "UPDATE sym SET qname = 'é'",
        "UPDATE sym SET qname = name",
        "UPDATE sym SET qname = '.' || name",
        "UPDATE sym SET qname = 'é' || name",
        "UPDATE sym SET qname = 'éé.' || name",
        "UPDATE sym SET name = 'é', qname = 'ü.é'",
        "UPDATE sym SET name = qname || 'é'",
        "UPDATE sym SET name = ''",
        "UPDATE sym SET kind = 'module'",
        "UPDATE sym SET kind = 'method'",
        "UPDATE sym SET kind = 'é'",
        // Languages the files are not in, and none.
        "UPDATE blob SET lang = 'go'",
        "UPDATE blob SET lang = 'rust'",
        "UPDATE blob SET lang = 'python'",
        "UPDATE blob SET lang = 'javascript'",
        "UPDATE blob SET lang = 'java'",
        "UPDATE blob SET lang = 'c'",
        "UPDATE blob SET lang = 'c_sharp'",
        "UPDATE blob SET lang = 'ruby'",
        "UPDATE blob SET lang = 'é'",
        "UPDATE blob SET lang = NULL",
        // Packages the manifests never named.
        "UPDATE dep SET package = ''",
        "UPDATE dep SET package = 'é'",
        "UPDATE dep SET ecosystem = 'go', package = 'a'",
        "UPDATE dep SET ecosystem = 'npm', package = '.'",
        "UPDATE dep SET ecosystem = 'cargo', package = 'crate'",
        // Paths the tree never holds.
        "UPDATE tree SET path = 'é' || id",
        "UPDATE tree SET path = '/' || path",
        "UPDATE tree SET path = path || '/'",
        "UPDATE tree SET path = id || '.rs'",
        // Gaps in the symbol lists: at the start, in the middle, and nothing left.
        "DELETE FROM sym WHERE local_id = 0",
        "DELETE FROM sym WHERE local_id = 1",
        "DELETE FROM sym WHERE local_id % 2 = 1",
        "DELETE FROM sym",
        "UPDATE sym SET local_id = local_id + 1000",
        "DELETE FROM ref WHERE local_id % 2 = 0",
        "DELETE FROM tree WHERE id % 2 = 0",
        "DELETE FROM dep",
    ] {
        let _ = relink(change, &|| conn.execute_batch(change).unwrap());
    }
    conn.execute_batch("ROLLBACK").unwrap();
}

/// The 36 hits of `link.rs`, without git: the projects of [`SERVICE_FILES`] and the
/// hostile source files are extracted into a shard in memory by `syntax::index_blob`,
/// the function the indexer calls for every new file content, given the `tree` rows the
/// indexer would write, and linked. Then the rows are changed and linked again
/// ([`link_over_changed_rows`]).
#[test]
fn the_link_step_survives_rows_the_indexer_never_writes() {
    let conn = Connection::open_in_memory().unwrap();
    conn.execute_batch(store::db::SHARD_SQL).unwrap();
    conn.execute(
        "INSERT INTO head VALUES (1, 'refs/heads/main', x'aa', 0)",
        [],
    )
    .unwrap();
    let mut files = as_cases(SERVICE_FILES);
    files.extend(hostile_sources());
    files.sort();
    for (path, bytes) in &files {
        let mut named = path.as_bytes().to_vec();
        named.push(0);
        named.extend(bytes);
        let oid = Oid::from_bytes(sha256(&named).get(..20).unwrap()).unwrap();
        let text = String::from_utf8_lossy(bytes);
        let blob = store::insert_blob(
            &conn,
            &NewBlob {
                oid,
                lang: None,
                bytes: bytes.len() as u64,
                lines: text.lines().count() as u64,
                text: true,
                parse: "none",
            },
        )
        .unwrap();
        syntax::index_blob(&conn, blob, path, bytes).unwrap();
        conn.execute(
            "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (1, ?1, ?2, 33188)",
            (path, blob),
        )
        .unwrap();
    }
    link_over_changed_rows(&conn, 1);
}

/// The same over a shard file the indexer wrote: a shard is filesystem state, and here
/// its rows are changed where it lies on disk.
#[test]
#[ignore = "audit P0 evidence, slow: the link step over a shard file written by sync_all, with its rows changed"]
fn the_link_step_survives_a_shard_whose_rows_were_changed_on_disk() {
    let tmp = tempfile::tempdir().unwrap();
    let mut service = TestRepo::init(tmp.path().join("up/service"));
    commit_all(&mut service, &as_cases(SERVICE_FILES), "Add the projects");
    let t = TestRoot::new(tmp.path().join("root"), &[(SERVICE, &service)]);
    sync(&t);

    let conn = Connection::open(t.root.shard_path(SERVICE)).unwrap();
    let ref_id: i64 = conn
        .query_row("SELECT ref_id FROM head LIMIT 1", [], |r| r.get(0))
        .unwrap();
    link_over_changed_rows(&conn, ref_id);
}
