//! The same generated manifest and representations as the original binary.
//! Incoming paths are only ever compared with the manifest, never read from disk.
use exo_http::{Head, Response};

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
static FILES: &[File] = include!(concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../../ui/dist/embed.rs"
));

#[cfg(not(feature = "ui"))]
static FILES: &[File] = &[];

// A requested UI build must hold a UI. Without this, a list with no index would compile
// into a binary whose every page says that the UI is not built in.
#[cfg(feature = "ui")]
const _: () = assert!(
    has_index(FILES),
    "ui/dist/embed.rs lists no /index.html: build the UI again (packaging/build-ui.sh)"
);

/// Whether `files` holds the UI's index. `const`, so that the build can check it; `str`
/// equality is not, so the bytes are compared.
const fn has_index(files: &[File]) -> bool {
    let index = b"/index.html";
    let mut i = 0;
    while i < files.len() {
        let path = files[i].path.as_bytes();
        let mut same = 0;
        while same < index.len() && same < path.len() && path[same] == index[same] {
            same += 1;
        }
        if same == index.len() && same == path.len() {
            return true;
        }
        i += 1;
    }
    false
}

/// Whether the UI is built into this binary.
pub fn embedded() -> bool {
    has_index(FILES)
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
  <p>This server answers the UI's API, but its pages were not built in: the binary was built without the <code>ui</code> feature.</p>
  <p>To build it from a checkout, build the UI (Node 22.12 or later), then the binary with the feature:</p>
  <pre>cd ui &amp;&amp; npm ci &amp;&amp; npm run build &amp;&amp; cd ..
cargo build --manifest-path rattle/rust/Cargo.toml -p exograph --release --features ui</pre>
  <p>To work on the UI itself, run <code>npm run dev</code> in <code>ui/</code>; it serves the pages and passes <code>/api</code> to this server.</p>
</main>
</body>
</html>
"#;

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

fn header_items<'a>(head: &'a Head, name: &'a str) -> impl Iterator<Item = &'a str> {
    head.headers
        .entries()
        .iter()
        .filter(move |(k, _)| k.eq_ignore_ascii_case(name))
        .filter_map(|(_, v)| exo_http::parse::ascii_text(v))
        .flat_map(|v| v.split(','))
        .map(str::trim)
}

fn accepts_gzip(head: &Head) -> bool {
    header_items(head, "accept-encoding").any(|item| {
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

fn page<S>(status: u16, media: &str, policy: &str) -> Response<S> {
    Response::new(status)
        .header("content-type", media)
        .header("content-security-policy", policy)
        .header("x-content-type-options", "nosniff")
        .header("x-frame-options", "DENY")
        .header("referrer-policy", "no-referrer")
        .header("cross-origin-opener-policy", "same-origin")
        .header("cross-origin-resource-policy", "same-origin")
        .header(
            "permissions-policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
}

/// Answers a request for a page of the UI from the files built in.
pub(super) fn serve<S>(head: &Head) -> Response<S> {
    serve_from(FILES, head)
}

fn serve_from<S>(files: &[File], head: &Head) -> Response<S> {
    if !matches!(head.method.as_str(), "GET" | "HEAD") {
        return Response::text(405, "method not allowed\n").header("allow", "GET, HEAD");
    }
    let path = head.path();
    let route = !path.rsplit('/').next().unwrap_or("").contains('.');
    let built = has_index(files);
    if !built && (route || path == "/index.html") {
        return page(200, content_type("index.html"), NOT_BUILT_POLICY)
            .header("cache-control", "no-cache")
            .body(NOT_BUILT.as_bytes().to_vec());
    }
    // With no index there is no UI, so none of its files is served either.
    let files = if built { files } else { &[] };
    let file = files
        .iter()
        .find(|f| f.path == path)
        .or_else(|| files.iter().find(|f| route && f.path == "/index.html"));
    let Some(file) = file else {
        return Response::text(404, "not found\n").header("x-content-type-options", "nosniff");
    };
    let gzip = file.gzip.filter(|_| accepts_gzip(head));
    let etag = if gzip.is_some() {
        format!("{}-gz\"", file.etag.trim_end_matches('"'))
    } else {
        file.etag.to_string()
    };
    let fresh = header_items(head, "if-none-match")
        .any(|tag| tag == "*" || tag.trim_start_matches("W/") == etag);
    let cache = if file.path.starts_with("/assets/") {
        "public, max-age=31536000, immutable"
    } else {
        "no-cache"
    };
    let mut response = page(
        if fresh { 304 } else { 200 },
        content_type(file.path),
        CONTENT_SECURITY_POLICY,
    )
    .header("etag", &etag)
    .header("cache-control", cache);
    if file.gzip.is_some() {
        response = response.header("vary", "Accept-Encoding");
    }
    if fresh {
        return response;
    }
    if gzip.is_some() {
        response = response.header("content-encoding", "gzip");
    }
    response.body(gzip.unwrap_or(file.body).to_vec())
}

#[cfg(test)]
mod tests;
