//! `api` rows: the routes the scanners declare (the reference's `extract_tests.rs`
//! cases over its own fixtures), OpenAPI documents and `.proto` files (its `iface.rs`
//! cases), the route helpers, and text meant to break the readers.

use super::odd::{Rng, damage};
use crate::{Api, Extracted, MAX_NAME_BYTES, Ref, extract, iface, route_is_specific, routes_match};

/// `kind method name source @line by handler-qname`, `-` for none.
fn apis(x: &Extracted) -> Vec<String> {
    let mut out = Vec::new();
    for (i, a) in x.apis.iter().enumerate() {
        assert_eq!(a.local_id as usize, i);
        let handler = match a.sym {
            Some(p) => x.syms[p as usize].qname.as_str(),
            None => "-",
        };
        out.push(format!(
            "{} {} {} {} @{} by {handler}",
            a.kind,
            a.method.unwrap_or("-"),
            a.name,
            a.source,
            a.line.unwrap_or(0)
        ));
    }
    out
}

fn of(language: &str, source: &str) -> Extracted {
    match extract(language, source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("{language}: {error:?}"),
    }
}

fn rows(apis: &[Api]) -> Vec<(String, Option<&'static str>, u32)> {
    let mut out = Vec::new();
    for a in apis {
        out.push((a.name.clone(), a.method, a.line.unwrap_or(0)));
    }
    out
}

fn file(path: &str, text: &str) -> (Vec<Api>, Vec<Ref>) {
    iface(path, text.as_bytes())
}

#[test]
fn rust_routes() {
    let x = of("rust", include_str!("fixtures/sample.rs"));
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @51 by PricingClient.quote",
            "route GET /v1/claims/{} annotation @87 by show_claim",
            "route POST /v1/claims/{} annotation @87 by -",
            "route GET /v1/health annotation @88 by health",
        ]
    );
}

#[test]
fn python_routes() {
    let x = of("python", include_str!("fixtures/sample.py"));
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @15 by quote",
            "route POST /v1/quotes/{} annotation @15 by quote",
            "route GET /v1/health annotation @25 by health",
        ]
    );
}

#[test]
fn javascript_routes() {
    let x = of("javascript", include_str!("fixtures/sample.js"));
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @42 by showQuote",
            "route POST /v1/quotes annotation @43 by createQuote",
        ]
    );
}

#[test]
fn go_routes() {
    let x = of("go", include_str!("fixtures/sample.go"));
    assert_eq!(
        apis(&x),
        [
            "route - /v1/quotes annotation @62 by handleQuotes",
            "route GET /v1/quotes/{} annotation @63 by handleQuotes",
            "route POST /v1/claims/{} annotation @64 by -",
        ]
    );
}

#[test]
fn java_routes() {
    let x = of("java", include_str!("fixtures/Sample.java"));
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @22 by QuoteController.get",
            "route POST /v1/quotes/create annotation @27 by QuoteController.create",
            "route GET /v1/quotes/all annotation @37 by QuoteController.all",
        ]
    );
}

#[test]
fn ruby_routes() {
    let x = of("ruby", include_str!("fixtures/sample.rb"));
    assert_eq!(apis(&x), ["route GET /v1/quotes/{} annotation @55 by -"]);
}

#[test]
fn languages_without_routes_have_no_apis() {
    for (language, name) in [
        ("typescript", "sample.ts"),
        ("c", "sample.c"),
        ("cpp", "sample.cpp"),
        ("c_sharp", "Sample.cs"),
    ] {
        let text = match name {
            "sample.ts" => include_str!("fixtures/sample.ts"),
            "sample.c" => include_str!("fixtures/sample.c"),
            "sample.cpp" => include_str!("fixtures/sample.cpp"),
            _ => include_str!("fixtures/Sample.cs"),
        };
        assert!(of(language, text).apis.is_empty(), "{name}");
    }
}

#[test]
fn handlers_are_found_the_reference_way() {
    // A decorator above a class handles nothing; one above the next function does not
    // reach it across the class.
    let x = of(
        "python",
        "@app.get(\"/a\")\nclass A:\n    pass\n\ndef f():\n    pass\n",
    );
    assert_eq!(apis(&x), ["route GET /a annotation @1 by -"]);
    // Flask's methods, and its default.
    let x = of(
        "python",
        "@app.route(\"/a\", methods=[\"POST\", 'put', \"nope\"])\ndef f():\n    pass\n@bp.route('/b')\ndef g(): pass\n",
    );
    assert_eq!(
        apis(&x),
        [
            "route POST /a annotation @1 by f",
            "route PUT /a annotation @1 by f",
            "route GET /b annotation @4 by g",
        ]
    );
    // axum: one row per method, each with its own handler; a handler that is no
    // function of the file is none.
    let x = of(
        "rust",
        "fn app() -> Router {\n    Router::new()\n        .route(\"/a/:id\", get(show).post(handlers::create).put(|| async {}))\n        .route(\"/b\", any_service(x))\n}\nfn show() {}\n",
    );
    assert_eq!(
        apis(&x),
        [
            "route GET /a/{} annotation @3 by show",
            "route POST /a/{} annotation @3 by -",
            "route PUT /a/{} annotation @3 by -",
            "route - /b annotation @4 by -",
        ]
    );
    // actix: the attribute stands on the method that follows.
    let x = of(
        "rust",
        "impl S {\n    #[post(\"/x\")]\n    #[allow(dead_code)]\n    async fn make(&self) {}\n}\n",
    );
    assert_eq!(apis(&x), ["route POST /x annotation @2 by S.make"]);
    // Go 1.22 patterns, and a handler written as a selector.
    let x = of(
        "go",
        "package m\n\nfunc routes(mux *http.ServeMux, h *H) {\n\tmux.HandleFunc(\"DELETE /v1/x/{id}\", h.Remove)\n\tr.GET(\"/y\", func(c *Ctx) {})\n}\n\nfunc (h *H) Remove() {}\n",
    );
    assert_eq!(
        apis(&x),
        [
            "route DELETE /v1/x/{} annotation @4 by H.Remove",
            "route GET /y annotation @5 by -",
        ]
    );
    // Express: the last argument names the handler; a receiver that is no router
    // declares nothing.
    let x = of(
        "javascript",
        "router.delete('/q/:id', auth, remove);\naxios.get('/q/1', cb);\nfunction remove() {}\n",
    );
    assert_eq!(apis(&x), ["route DELETE /q/{} annotation @1 by remove"]);
    // Spring: the class prefix, and `method =` on a request mapping.
    let x = of(
        "java",
        "@RequestMapping(\"/v1/\")\nclass C {\n  @RequestMapping(value = \"/a\", method = RequestMethod.PUT)\n  void a() {}\n  @RequestMapping(\"b\")\n  void b() {}\n}\n",
    );
    assert_eq!(
        apis(&x),
        [
            "route PUT /v1/a annotation @3 by C.a",
            "route - /v1/b annotation @5 by C.b",
        ]
    );
    // Sinatra.
    let x = of("ruby", "post '/a/:id' do\nend\nget \"x\"\n");
    assert_eq!(apis(&x), ["route POST /a/{} annotation @1 by -"]);
}

#[test]
fn routes_match_through_parameters() {
    assert!(routes_match("/v1/users/{}", "/v1/users/42"));
    assert!(routes_match("/v1/users/42", "/v1/users/{}"));
    assert!(routes_match("/v1/users", "/v1/users"));
    assert!(!routes_match("/v1/users", "/v1/users/42"));
    assert!(!routes_match("/v1/users/{}", "/v1/orders/{}"));
    assert!(route_is_specific("/v1/{}"));
    assert!(!route_is_specific("/"));
    assert!(!route_is_specific("/{}/{}"));
    assert!(!route_is_specific(""));
    assert_eq!(
        crate::normalized_route("/v1/users/:id").as_deref(),
        Some("/v1/users/{}")
    );
    assert!(crate::grpc_method("/pricing.Pricing/Quote"));
}

#[test]
fn openapi_yaml_gives_one_row_per_operation() {
    let text = r#"openapi: 3.0.3
info:
  title: Payments
  version: 0.3.0
paths:
  /v1/payments:
    post:
      operationId: createPayment
      responses:
        "201":
          description: Created
  # A comment.
  "/v1/payments/{id}":
    parameters:
      - name: id
    get:
      operationId: getPayment
    delete:
      operationId: deletePayment
  /v1/health: {}
components:
  schemas:
    /not/a/path:
      get: 1
"#;
    let (apis, refs) = file("openapi.yaml", text);
    assert!(refs.is_empty());
    assert_eq!(
        rows(&apis),
        vec![
            ("/v1/payments".to_string(), Some("POST"), 7),
            ("/v1/payments/{}".to_string(), Some("GET"), 16),
            ("/v1/payments/{}".to_string(), Some("DELETE"), 18),
            ("/v1/health".to_string(), None, 20),
        ]
    );
    for (i, a) in apis.iter().enumerate() {
        assert_eq!(a.local_id as usize, i);
        assert!(
            a.kind == "route" && a.role == "provides" && a.source == "openapi" && a.sym.is_none()
        );
    }
}

#[test]
fn yaml_that_is_not_openapi_gives_nothing() {
    assert!(
        file("config.yaml", "paths:\n  /v1/x:\n    get: {}\n")
            .0
            .is_empty()
    );
    assert!(file("api.yml", "openapi: 3.1.0\npaths: {}\n").0.is_empty());
    assert_eq!(
        file(
            "api.yml",
            "swagger: \"2.0\"\npaths:\n  /a:\n    get:\n      x: 1\n"
        )
        .0
        .len(),
        1
    );
    // Tabs, odd indentation and a file that stops in the middle.
    assert_eq!(
        rows(&file("a.yaml", "openapi: 3.0.0\npaths:\n      /a:\n        put:").0),
        vec![("/a".to_string(), Some("PUT"), 4)]
    );
    // The extension decides, in any case.
    assert_eq!(
        file("A.YML", "openapi: 3\npaths:\n  /a:\n    get: 1\n")
            .0
            .len(),
        1
    );
    assert!(
        file("a.yaml.txt", "openapi: 3\npaths:\n  /a:\n    get: 1\n")
            .0
            .is_empty()
    );
}

#[test]
fn openapi_json_gives_one_row_per_operation() {
    let text = r#"{
  "openapi": "3.0.0",
  "paths": {
    "/v1/b/{id}": {
      "get": {},
      "parameters": []
    },
    "/v1/a": {
      "post": {},
      "get": {}
    }
  }
}"#;
    assert_eq!(
        rows(&file("api.json", text).0),
        vec![
            ("/v1/b/{}".to_string(), Some("GET"), 5),
            ("/v1/a".to_string(), Some("POST"), 9),
            ("/v1/a".to_string(), Some("GET"), 10),
        ]
    );
    assert!(
        file("data.json", r#"{"paths": {"/a": {"get": {}}}}"#)
            .0
            .is_empty()
    );
    assert!(
        file("bad.json", r#"{"openapi": "3", "paths": {"#)
            .0
            .is_empty()
    );
    assert!(file("package.json", text).0.is_empty());
    // A path with no operation is one row; a duplicate key keeps its last value and
    // the line of its operation found after its first use.
    let text =
        "{\"swagger\":\"2\",\"paths\":{\n\"/x\":1,\n\"/y\":{\"get\":1},\n\"/y\":{\"put\":1}}}";
    assert_eq!(
        rows(&file("s.json", text).0),
        vec![
            ("/x".to_string(), None, 2),
            ("/y".to_string(), Some("PUT"), 4)
        ]
    );
}

#[test]
fn proto_services_and_imports() {
    let text = r#"syntax = "proto3";

package pricing.v1;

import "google/protobuf/empty.proto";
import public "common/money.proto";

// rpc Fake (A) returns (B);
service Pricing {
  option deprecated = false;
  rpc Quote (QuoteRequest) returns (QuoteReply);
  rpc Watch (stream QuoteRequest) returns (stream QuoteReply) {
    option (google.api.http) = { get: "/v1/watch" };
  }
  /* rpc Hidden (A) returns (B); */
  rpc Last(A) returns (B) {}
}

message QuoteRequest {
  string rpc = 1;
  string service = 2;
}

service Admin { rpc Reset (A) returns (B); }
"#;
    let (apis, refs) = file("proto/pricing.proto", text);
    assert_eq!(
        rows(&apis),
        vec![
            ("pricing.v1.Pricing/Quote".to_string(), None, 11),
            ("pricing.v1.Pricing/Watch".to_string(), None, 12),
            ("pricing.v1.Pricing/Last".to_string(), None, 16),
            ("pricing.v1.Admin/Reset".to_string(), None, 24),
        ]
    );
    for a in &apis {
        assert!(a.kind == "rpc" && a.source == "proto" && a.role == "provides");
    }
    let mut imports = Vec::new();
    for r in &refs {
        imports.push((r.name.as_str(), r.line, r.local_id, r.enclosing));
    }
    assert_eq!(
        imports,
        vec![
            ("google/protobuf/empty.proto", 5, 0, None),
            ("common/money.proto", 6, 1, None)
        ]
    );
    assert_eq!(
        &text[refs[0].start_byte as usize..refs[0].end_byte as usize],
        "\"google/protobuf/empty.proto\""
    );
}

#[test]
fn proto_without_a_package_and_broken_proto() {
    assert_eq!(
        rows(&file("a.proto", "service S { rpc M (A) returns (B); }").0),
        vec![("S/M".to_string(), None, 1)]
    );
    for text in [
        "service S { rpc",
        "}}}} rpc X (",
        "import \"x",
        "/* open",
        "service { rpc M (A) }",
    ] {
        assert!(file("a.proto", text).0.is_empty(), "{text}");
    }
    // Not UTF-8: nothing.
    assert!(
        iface("a.proto", b"service S { rpc M\xff (A) }")
            .0
            .is_empty()
    );
}

#[test]
fn long_names_are_dropped() {
    let long = "x".repeat(MAX_NAME_BYTES);
    let text = format!("package {long};\nservice S {{ rpc M (A) returns (B); }}\n");
    assert!(file("a.proto", &text).0.is_empty());
    let text = format!("openapi: 3\npaths:\n  /{long}:\n    get: 1\n  /ok:\n    get: 1\n");
    assert_eq!(
        rows(&file("a.yaml", &text).0),
        vec![("/ok".to_string(), Some("GET"), 6)]
    );
    let text = format!("@app.get(\"/{long}\")\ndef f(): pass\n");
    assert!(of("python", &text).apis.is_empty());
}

/// Damaged copies of every document above: no panic, and every row well formed.
#[test]
fn damaged_documents_never_panic() {
    let seeds: [(&str, &str); 4] = [
        (
            "a.yaml",
            "openapi: 3\npaths:\n  \"/a/{id}\":\n    get: 1\n    post:\n  /b: {}\n",
        ),
        (
            "a.json",
            "{\"openapi\":\"3\",\"paths\":{\"/a\":{\"get\":{},\"x\":[1,{\"y\":2}]},\"/b\":null}}",
        ),
        (
            "a.proto",
            "package p;\nimport public \"x.proto\";\nservice S {\n rpc M (A) returns (B) {}\n}\n",
        ),
        ("b.yml", "swagger: '2'\npaths:\n\t/a:\n\t\tget:\n"),
    ];
    let mut rng = Rng(0x0001_face_2026);
    for (path, text) in seeds {
        for _ in 0..400 {
            let damaged = damage(text, &mut rng);
            let (apis, refs) = iface(path, damaged.as_bytes());
            for (i, a) in apis.iter().enumerate() {
                assert_eq!(a.local_id as usize, i);
                assert!(
                    !a.name.is_empty() && a.name.len() <= MAX_NAME_BYTES,
                    "{path}"
                );
            }
            for r in refs {
                assert!(r.start_byte <= r.end_byte && r.end_byte as usize <= damaged.len());
            }
        }
    }
    // Deep JSON and long lines.
    let deep = format!(
        "{{\"openapi\":1,\"paths\":{}1{}}}",
        "[".repeat(100_000),
        "]".repeat(100_000)
    );
    assert!(iface("deep.json", deep.as_bytes()).0.is_empty());
    let wide = format!(
        "openapi: 3\npaths:\n{}",
        "  /a:\n    get: 1\n".repeat(20_000)
    );
    assert_eq!(iface("wide.yaml", wide.as_bytes()).0.len(), 20_000);
}
