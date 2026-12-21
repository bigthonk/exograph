//! The web UI's files, and how they are served.
//!
//! With the `ui` feature, every file of `ui/dist/` is built into the binary: `npm run
//! build` writes `ui/dist/embed.rs`, which lists each file with its bytes taken by
//! `include_bytes!`, and this module includes that list. So `exograph ui` needs nothing at
//! run time: no Node, no files beside the binary. Building with the feature before the UI
//! is built fails, naming `ui/dist/embed.rs`. Without the feature the list is empty and
//! every page is [`NOT_BUILT`], which says how to build the UI. (No build script: the
//! repository has none, and audit P0-10 checks that it stays so.)
//!
//! - A file is found by its exact path, never on disk: no path a request names can
//!   reach a file that is not in the list.
//! - A path without a file that has no extension in its last segment (`/atlas`,
//!   `/notes/org/x`) is one of the UI's own routes, and gets `index.html`.
//! - `index.html` is checked again on every load (`no-cache`); the files under
//!   `/assets/`, whose names hold a hash of their content, are kept for a year.
//! - Every page carries a content security policy that lets it load only this server's
//!   own scripts and styles and talk only to this server, and may not be framed.

use http::{HeaderValue, Method, Request, Response, StatusCode, header};
use http_body_util::{BodyExt, Full};
use hyper::body::Bytes;

use super::super::http::{Body, text};

/// One file of the built UI.
#[derive(Debug)]
pub(crate) struct File {
    /// Its path in a URL: `/index.html`, `/assets/index-1a2b3c.js`.
    pub(crate) path: &'static str,
    /// A quoted entity tag that changes with `body`.
    pub(crate) etag: &'static str,
    pub(crate) body: &'static [u8],
    /// The same bytes, gzip-compressed, when the build made a smaller copy.
    pub(crate) gzip: Option<&'static [u8]>,
}

#[cfg(feature = "ui")]
static FILES: &[File] = include!(concat!(env!("CARGO_MANIFEST_DIR"), "/ui/dist/embed.rs"));

#[cfg(not(feature = "ui"))]
static FILES: &[File] = &[];

/// Whether the UI is built into this binary.
pub fn embedded() -> bool {
    has_index(FILES)
}

/// The paths of the files built in, for a test or a log line.
pub fn paths() -> Vec<&'static str> {
    FILES.iter().map(|f| f.path).collect()
}

fn has_index(files: &[File]) -> bool {
    files.iter().any(|f| f.path == "/index.html")
}

/// The policy of every page of the built UI, as the design spec (docs/ui/DESIGN.md,
/// section 14) sets it: its own scripts, styles and images only, requests to this server
/// only, never in a frame.
pub const CONTENT_SECURITY_POLICY: &str = "default-src 'self'; script-src 'self'; \
     style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; \
     base-uri 'none'";

/// The policy of [`NOT_BUILT`]: no script at all, its one inline style sheet.
const NOT_BUILT_POLICY: &str = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; \
     form-action 'none'; frame-ancestors 'none'";

/// The page served for every route when the UI is not built into the binary.
pub const NOT_BUILT: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Exograph</title>
<style>
  :root { color-scheme: light dark; --fg: #16181d; --muted: #5b6170; --bg: #f7f7f8; --card: #fff; --line: #e3e4e8; --accent: #4f46e5; }
  @media (prefers-color-scheme: dark) { :root { --fg: #eceef3; --muted: #9aa1b2; --bg: #0d0f14; --card: #151821; --line: #262b38; --accent: #8b87ff; } }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: var(--bg); color: var(--fg);
         font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { max-width: 34rem; margin: 2rem; padding: 2rem 2.25rem; background: var(--card); border: 1px solid var(--line); border-radius: 14px; }
  h1 { font-size: 1.15rem; margin: 0 0 .75rem; letter-spacing: -0.01em; }
  p { margin: .6rem 0; color: var(--muted); }
  code, pre { font: 13px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  pre { background: var(--bg); border: 1px solid var(--line); border-radius: 8px; padding: .75rem 1rem; overflow-x: auto; color: var(--fg); }
  b { color: var(--accent); font-weight: 600; }
</style>
</head>
<body>
<main>
  <h1><b>Exograph</b> &middot; the web UI is not built into this binary</h1>
  <p>This server answers the UI's API, but its pages were not built in: the binary was built without the <code>ui</code> feature. Release builds have it.</p>
  <p>To build it from a checkout, build the UI (Node 22.12 or later), then the binary with the feature:</p>
  <pre>cd ui &amp;&amp; npm ci &amp;&amp; npm run build &amp;&amp; cd ..
cargo build --release --features ui</pre>
  <p>To work on the UI itself, run <code>npm run dev</code> in <code>ui/</code>; it serves the pages and passes <code>/api</code> to this server.</p>
</main>
</body>
</html>
"#;

/// Answers a request for a page of the UI from the files built in.
pub(super) fn serve<B>(request: &Request<B>) -> Response<Body> {
    serve_from(FILES, request)
}

/// Answers a request for a page from `files`.
fn serve_from<B>(files: &[File], request: &Request<B>) -> Response<Body> {
    let head = match *request.method() {
        Method::GET => false,
        Method::HEAD => true,
        _ => {
            let mut response = text(StatusCode::METHOD_NOT_ALLOWED, "method not allowed\n");
            response
                .headers_mut()
                .insert(header::ALLOW, HeaderValue::from_static("GET, HEAD"));
            return response;
        }
    };
    let path = match request.uri().path() {
        "/" => "/index.html",
        path => path,
    };
    let last = path.rsplit('/').next().unwrap_or("");
    let route = !last.contains('.');
    if !has_index(files) {
        if route || path == "/index.html" {
            return page(
                StatusCode::OK,
                "text/html; charset=utf-8",
                NOT_BUILT.as_bytes(),
                None,
                head,
                NOT_BUILT_POLICY,
            );
        }
        return not_found();
    }
    let file = files.iter().find(|f| f.path == path).or_else(|| {
        route
            .then(|| files.iter().find(|f| f.path == "/index.html"))
            .flatten()
    });
    let Some(file) = file else {
        return not_found();
    };
    let gzip = file.gzip.filter(|_| accepts_gzip(request));
    let etag = match gzip {
        // The compressed bytes are another representation, with a tag of their own.
        Some(_) => format!("{}-gz\"", file.etag.trim_end_matches('"')),
        None => file.etag.to_string(),
    };
    let fresh = request
        .headers()
        .get_all(header::IF_NONE_MATCH)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .any(|tag| {
            let tag = tag.trim();
            tag == "*" || tag.trim_start_matches("W/") == etag
        });
    let mut response = if fresh {
        let mut response = page(
            StatusCode::NOT_MODIFIED,
            content_type(file.path),
            b"",
            None,
            true,
            CONTENT_SECURITY_POLICY,
        );
        response.headers_mut().remove(header::CONTENT_LENGTH);
        response
    } else {
        page(
            StatusCode::OK,
            content_type(file.path),
            gzip.unwrap_or(file.body),
            gzip.map(|_| "gzip"),
            head,
            CONTENT_SECURITY_POLICY,
        )
    };
    let headers = response.headers_mut();
    if let Ok(etag) = HeaderValue::from_str(&etag) {
        headers.insert(header::ETAG, etag);
    }
    headers.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static(if file.path.starts_with("/assets/") {
            "public, max-age=31536000, immutable"
        } else {
            "no-cache"
        }),
    );
    if file.gzip.is_some() {
        headers.insert(header::VARY, HeaderValue::from_static("Accept-Encoding"));
    }
    response
}

/// A page's answer, with the headers every page carries.
fn page(
    status: StatusCode,
    content_type: &'static str,
    body: &'static [u8],
    encoding: Option<&'static str>,
    head: bool,
    policy: &'static str,
) -> Response<Body> {
    let mut builder = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, content_type)
        .header(header::CONTENT_LENGTH, body.len())
        .header(header::CONTENT_SECURITY_POLICY, policy)
        .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
        .header(header::X_FRAME_OPTIONS, "DENY")
        .header(header::REFERRER_POLICY, "no-referrer")
        .header("cross-origin-opener-policy", "same-origin")
        .header("cross-origin-resource-policy", "same-origin")
        .header(
            "permissions-policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        );
    if let Some(encoding) = encoding {
        builder = builder.header(header::CONTENT_ENCODING, encoding);
    }
    if status == StatusCode::OK && content_type.starts_with("text/html") {
        builder = builder.header(header::CACHE_CONTROL, "no-cache");
    }
    let body = if head { &b""[..] } else { body };
    builder
        .body(Full::new(Bytes::from_static(body)).boxed())
        .expect("a valid response")
}

fn not_found() -> Response<Body> {
    let mut response = text(StatusCode::NOT_FOUND, "not found\n");
    response.headers_mut().insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    response
}

/// Whether the request's `Accept-Encoding` takes gzip at a weight above zero.
fn accepts_gzip<B>(request: &Request<B>) -> bool {
    request
        .headers()
        .get_all(header::ACCEPT_ENCODING)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .any(|item| {
            let mut parts = item.split(';');
            let coding = parts.next().unwrap_or("").trim();
            let zero = parts.any(|p| {
                p.trim()
                    .strip_prefix("q=")
                    .and_then(|q| q.trim().parse::<f32>().ok())
                    .is_some_and(|q| q <= 0.0)
            });
            (coding.eq_ignore_ascii_case("gzip") || coding == "*") && !zero
        })
}

/// The media type of a file of the UI, by its extension.
fn content_type(path: &str) -> &'static str {
    let extension = path
        .rsplit('/')
        .next()
        .and_then(|name| name.rsplit_once('.'))
        .map(|(_, ext)| ext.to_ascii_lowercase());
    match extension.as_deref() {
        Some("html") => "text/html; charset=utf-8",
        Some("js" | "mjs") => "text/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("json" | "map") => "application/json",
        Some("webmanifest") => "application/manifest+json",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg" | "jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("ico") => "image/x-icon",
        Some("woff2") => "font/woff2",
        Some("woff") => "font/woff",
        Some("txt") => "text/plain; charset=utf-8",
        Some("wasm") => "application/wasm",
        _ => "application/octet-stream",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FAKE: &[File] = &[
        File {
            path: "/index.html",
            etag: "\"00000000000000aa\"",
            body: b"<!doctype html><title>ui</title>",
            gzip: Some(b"\x1f\x8bindex"),
        },
        File {
            path: "/assets/index-1a2b.js",
            etag: "\"00000000000000bb\"",
            body: b"console.log(1)",
            gzip: None,
        },
        File {
            path: "/favicon.svg",
            etag: "\"00000000000000cc\"",
            body: b"<svg/>",
            gzip: None,
        },
    ];

    fn get(files: &[File], path: &str, headers: &[(&str, &str)]) -> Response<Body> {
        let mut builder = Request::builder().uri(path);
        for (name, value) in headers {
            builder = builder.header(*name, *value);
        }
        serve_from(files, &builder.body(()).unwrap())
    }

    fn body(response: Response<Body>) -> Vec<u8> {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .build()
            .unwrap();
        runtime
            .block_on(response.into_body().collect())
            .unwrap()
            .to_bytes()
            .to_vec()
    }

    fn header_of<'a>(response: &'a Response<Body>, name: &str) -> Option<&'a str> {
        response.headers().get(name).and_then(|v| v.to_str().ok())
    }

    #[test]
    fn a_file_is_served_by_its_exact_path_with_its_type_and_cache_rule() {
        let response = get(FAKE, "/assets/index-1a2b.js", &[]);
        assert_eq!(response.status(), 200);
        assert_eq!(
            header_of(&response, "content-type"),
            Some("text/javascript; charset=utf-8")
        );
        assert_eq!(
            header_of(&response, "cache-control"),
            Some("public, max-age=31536000, immutable")
        );
        assert_eq!(body(response), b"console.log(1)");

        let response = get(FAKE, "/", &[]);
        assert_eq!(header_of(&response, "cache-control"), Some("no-cache"));
        assert_eq!(body(response), FAKE[0].body);
    }

    #[test]
    fn a_route_of_the_ui_gets_the_index_and_a_missing_file_is_not_found() {
        for route in ["/atlas", "/notes/org/handbook", "/search/"] {
            let response = get(FAKE, route, &[]);
            assert_eq!(response.status(), 200, "{route}");
            assert_eq!(body(response), FAKE[0].body, "{route}");
        }
        for missing in [
            "/assets/missing.js",
            "/../Cargo.toml",
            "/assets/../../build.rs",
            "/%2e%2e/Cargo.toml",
            "/index.html.bak",
        ] {
            assert_eq!(get(FAKE, missing, &[]).status(), 404, "{missing}");
        }
    }

    #[test]
    fn every_page_carries_the_security_headers() {
        for path in ["/", "/atlas", "/favicon.svg"] {
            let response = get(FAKE, path, &[]);
            assert_eq!(
                header_of(&response, "content-security-policy"),
                Some(CONTENT_SECURITY_POLICY),
                "{path}"
            );
            assert_eq!(header_of(&response, "x-frame-options"), Some("DENY"));
            assert_eq!(
                header_of(&response, "x-content-type-options"),
                Some("nosniff")
            );
            assert_eq!(header_of(&response, "referrer-policy"), Some("no-referrer"));
        }
        assert!(!CONTENT_SECURITY_POLICY.contains("unsafe"));
    }

    #[test]
    fn the_content_security_policy_is_the_one_the_design_spec_sets() {
        let spec = include_str!("../../../docs/ui/DESIGN.md");
        let words = |text: &str| text.split_whitespace().collect::<Vec<_>>().join(" ");
        let stated = format!(
            "Content security policy: `{}`.",
            words(CONTENT_SECURITY_POLICY)
        );
        assert!(words(spec).contains(&stated), "{stated}");
    }

    #[test]
    fn gzip_is_served_only_to_a_client_that_takes_it() {
        let plain = get(FAKE, "/", &[]);
        assert_eq!(header_of(&plain, "content-encoding"), None);
        assert_eq!(header_of(&plain, "vary"), Some("Accept-Encoding"));

        let zipped = get(FAKE, "/", &[("accept-encoding", "br, gzip;q=0.8")]);
        assert_eq!(header_of(&zipped, "content-encoding"), Some("gzip"));
        assert_eq!(header_of(&zipped, "etag"), Some("\"00000000000000aa-gz\""));
        assert_eq!(body(zipped), b"\x1f\x8bindex");

        let refused = get(FAKE, "/", &[("accept-encoding", "gzip;q=0, identity")]);
        assert_eq!(header_of(&refused, "content-encoding"), None);
    }

    #[test]
    fn a_fresh_copy_is_answered_not_modified() {
        let response = get(
            FAKE,
            "/favicon.svg",
            &[("if-none-match", "\"00000000000000cc\"")],
        );
        assert_eq!(response.status(), 304);
        assert!(body(response).is_empty());
        let stale = get(
            FAKE,
            "/favicon.svg",
            &[("if-none-match", "\"0000000000000000\"")],
        );
        assert_eq!(stale.status(), 200);
    }

    #[test]
    fn head_has_no_body_and_other_methods_are_not_allowed() {
        let mut request = Request::builder().method("HEAD").uri("/").body(()).unwrap();
        let response = serve_from(FAKE, &request);
        assert_eq!(response.status(), 200);
        assert_eq!(
            header_of(&response, "content-length"),
            Some(FAKE[0].body.len().to_string().as_str())
        );
        assert!(body(response).is_empty());
        *request.method_mut() = Method::POST;
        let response = serve_from(FAKE, &request);
        assert_eq!(response.status(), 405);
        assert_eq!(header_of(&response, "allow"), Some("GET, HEAD"));
    }

    #[test]
    fn without_a_built_ui_every_route_says_how_to_build_it() {
        for route in ["/", "/atlas", "/index.html"] {
            let response = get(&[], route, &[]);
            assert_eq!(response.status(), 200, "{route}");
            assert_eq!(
                header_of(&response, "content-security-policy"),
                Some(NOT_BUILT_POLICY)
            );
            let page = String::from_utf8(body(response)).unwrap();
            assert!(page.contains("npm run build"), "{route}");
            assert!(!page.contains("<script"), "{route}");
        }
        assert_eq!(get(&[], "/assets/index.js", &[]).status(), 404);
    }

    #[test]
    fn the_built_in_files_hold_an_index_when_any() {
        // With the feature the list holds index.html and its assets; without it the list
        // is empty. Either way `embedded` says which.
        let paths = paths();
        assert_eq!(embedded(), paths.contains(&"/index.html"));
        assert_eq!(embedded(), cfg!(feature = "ui"), "{paths:?}");
        for path in paths {
            assert!(path.starts_with('/') && !path.contains(".."), "{path}");
        }
    }

    /// With the feature, the real build: the index under the strict policy, loading its
    /// hashed assets, each kept for a year and sent gzipped to a client that takes it.
    #[cfg(feature = "ui")]
    #[test]
    fn the_built_ui_is_served_from_the_binary() {
        let response = serve(&Request::builder().uri("/atlas").body(()).unwrap());
        assert_eq!(response.status(), 200);
        assert_eq!(
            header_of(&response, "content-security-policy"),
            Some(CONTENT_SECURITY_POLICY)
        );
        let index = String::from_utf8(body(response)).unwrap();
        assert!(index.contains(r#"<div id="root">"#), "{index}");
        assert!(!index.contains("<script>"), "no inline script: {index}");
        let script = index
            .split('"')
            .find(|part| part.starts_with("/assets/") && part.ends_with(".js"))
            .expect("the index loads a script from /assets/");
        let asset = serve(
            &Request::builder()
                .uri(script)
                .header("accept-encoding", "gzip")
                .body(())
                .unwrap(),
        );
        assert_eq!(asset.status(), 200, "{script}");
        assert_eq!(header_of(&asset, "content-encoding"), Some("gzip"));
        assert!(
            header_of(&asset, "cache-control").is_some_and(|v| v.contains("immutable")),
            "{script}"
        );
        assert!(paths().contains(&"/licenses.txt"));
        assert!(
            !paths()
                .iter()
                .any(|p| p.ends_with(".gz") || p.ends_with(".rs"))
        );
    }
}
