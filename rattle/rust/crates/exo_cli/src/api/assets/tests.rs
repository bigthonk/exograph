//! How the UI's files are served, over a small list. The built UI itself, from a binary
//! with nothing beside it, is checked by `exograph/tests/ui_package.rs`.
use super::*;
use exo_http::{Body, Framing, Headers, Version};

const INDEX: &[u8] = b"<!doctype html><title>ui</title>";
const INDEX_GZ: &[u8] = b"\x1f\x8bindex";

const FAKE: &[File] = &[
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
    File {
        path: "/index.html",
        etag: "\"00000000000000aa\"",
        body: INDEX,
        gzip: Some(INDEX_GZ),
    },
];

fn ask(files: &[File], method: &str, target: &str, headers: &[(&str, &str)]) -> Response {
    let mut lines = Headers::new();
    for (name, value) in headers {
        lines.push(name, value.as_bytes());
    }
    serve_from(
        files,
        &Head {
            method: method.to_string(),
            target: target.to_string(),
            version: Version::Http11,
            headers: lines,
            framing: Framing::None,
        },
    )
}

fn get(target: &str, headers: &[(&str, &str)]) -> Response {
    ask(FAKE, "GET", target, headers)
}

fn header<'a>(response: &'a Response, name: &str) -> Option<&'a str> {
    for (key, value) in &response.headers {
        if key == name {
            return Some(value.as_str());
        }
    }
    None
}

fn body(response: &Response) -> &[u8] {
    match &response.body {
        Body::Full(bytes) => bytes.as_slice(),
        Body::Events(_) => panic!("a page is not a stream"),
    }
}

#[test]
fn a_file_is_served_by_its_exact_path_with_its_type_and_cache_rule() {
    let script = get("/assets/index-1a2b.js", &[]);
    assert_eq!(script.status, 200);
    assert_eq!(
        header(&script, "content-type"),
        Some("text/javascript; charset=utf-8")
    );
    assert_eq!(
        header(&script, "cache-control"),
        Some("public, max-age=31536000, immutable")
    );
    assert_eq!(header(&script, "etag"), Some("\"00000000000000bb\""));
    assert_eq!(header(&script, "vary"), None);
    assert_eq!(body(&script), b"console.log(1)");
    for index in ["/", "/index.html", "/?from=mail", "http://localhost/"] {
        let page = get(index, &[]);
        assert_eq!(
            header(&page, "content-type"),
            Some("text/html; charset=utf-8"),
            "{index}"
        );
        assert_eq!(header(&page, "cache-control"), Some("no-cache"), "{index}");
        assert_eq!(body(&page), INDEX, "{index}");
    }
}

#[test]
fn a_deep_link_gets_the_index_and_a_missing_file_is_not_found() {
    for route in [
        "/atlas",
        "/search/",
        "/notes/org/handbook",
        "/assets/",
        "/search?q=index.html",
    ] {
        let page = get(route, &[]);
        assert_eq!(page.status, 200, "{route}");
        assert_eq!(body(&page), INDEX, "{route}");
    }
    for missing in [
        "/assets/missing.js",
        "/../Cargo.toml",
        "/%2e%2e/Cargo.toml",
        "/index.html.gz",
        "/embed.rs",
        "/INDEX.HTML",
    ] {
        let refused = get(missing, &[]);
        assert_eq!(refused.status, 404, "{missing}");
        assert_eq!(
            header(&refused, "content-type"),
            Some("text/plain; charset=utf-8")
        );
        assert_eq!(header(&refused, "x-content-type-options"), Some("nosniff"));
        assert_eq!(body(&refused), b"not found\n");
    }
}

#[test]
fn every_kind_of_file_has_its_media_type() {
    for (path, media) in [
        ("/a.html", "text/html; charset=utf-8"),
        ("/a.JS", "text/javascript; charset=utf-8"),
        ("/a.b.css", "text/css; charset=utf-8"),
        ("/a.json", "application/json"),
        ("/a.webmanifest", "application/manifest+json"),
        ("/a.svg", "image/svg+xml"),
        ("/a.png", "image/png"),
        ("/a.ico", "image/x-icon"),
        ("/a.woff2", "font/woff2"),
        ("/licenses.txt", "text/plain; charset=utf-8"),
        ("/a.wasm", "application/wasm"),
        ("/a.bin", "application/octet-stream"),
        ("/dir.js/file", "application/octet-stream"),
    ] {
        assert_eq!(content_type(path), media, "{path}");
    }
}

#[test]
fn the_compressed_copy_goes_only_to_a_client_that_takes_it() {
    for takes in ["gzip", "br, GZIP;q=0.8", "*", "gzip; q=1"] {
        let zipped = get("/", &[("accept-encoding", takes)]);
        assert_eq!(header(&zipped, "content-encoding"), Some("gzip"), "{takes}");
        assert_eq!(
            header(&zipped, "etag"),
            Some("\"00000000000000aa-gz\""),
            "{takes}"
        );
        assert_eq!(header(&zipped, "vary"), Some("Accept-Encoding"), "{takes}");
        assert_eq!(
            header(&zipped, "content-type"),
            Some("text/html; charset=utf-8")
        );
        assert_eq!(body(&zipped), INDEX_GZ, "{takes}");
    }
    for refuses in ["identity", "gzip;q=0, identity", "x-gzip", ""] {
        let plain = get("/", &[("accept-encoding", refuses)]);
        assert_eq!(header(&plain, "content-encoding"), None, "{refuses}");
        assert_eq!(header(&plain, "vary"), Some("Accept-Encoding"), "{refuses}");
        assert_eq!(body(&plain), INDEX, "{refuses}");
    }
    // Two lines of the header count as one, and a file with no smaller copy goes as it is.
    let split = get(
        "/",
        &[("accept-encoding", "br"), ("accept-encoding", "gzip")],
    );
    assert_eq!(header(&split, "content-encoding"), Some("gzip"));
    let icon = get("/favicon.svg", &[("accept-encoding", "gzip")]);
    assert_eq!(header(&icon, "content-encoding"), None);
}

#[test]
fn a_fresh_copy_is_answered_not_modified() {
    let plain = "\"00000000000000aa\"";
    for tag in [
        plain,
        "W/\"00000000000000aa\"",
        "\"x\", \"00000000000000aa\"",
        "*",
    ] {
        let fresh = get("/", &[("if-none-match", tag)]);
        assert_eq!(fresh.status, 304, "{tag}");
        assert!(body(&fresh).is_empty(), "{tag}");
        assert_eq!(header(&fresh, "etag"), Some(plain), "{tag}");
    }
    // The compressed copy is another representation: the plain tag is stale for it.
    let gzip = ("accept-encoding", "gzip");
    assert_eq!(get("/", &[("if-none-match", plain), gzip]).status, 200);
    let tag = ("if-none-match", "\"00000000000000aa-gz\"");
    assert_eq!(get("/", &[tag, gzip]).status, 304);
    assert_eq!(get("/", &[tag]).status, 200);
}

#[test]
fn every_page_carries_the_security_headers() {
    // As docs/ui/DESIGN.md, section 14, states it.
    let policy = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; \
                  connect-src 'self'; frame-ancestors 'none'; base-uri 'none'";
    assert_eq!(CONTENT_SECURITY_POLICY, policy);
    for path in ["/", "/atlas", "/favicon.svg"] {
        let page = get(path, &[]);
        assert_eq!(
            header(&page, "content-security-policy"),
            Some(policy),
            "{path}"
        );
        assert_eq!(header(&page, "x-frame-options"), Some("DENY"), "{path}");
        assert_eq!(
            header(&page, "x-content-type-options"),
            Some("nosniff"),
            "{path}"
        );
        assert_eq!(
            header(&page, "referrer-policy"),
            Some("no-referrer"),
            "{path}"
        );
    }
}

#[test]
fn only_get_and_head_are_served() {
    // The transport leaves out the body of an answer to HEAD and keeps its length.
    assert_eq!(body(&ask(FAKE, "HEAD", "/", &[])), INDEX);
    for method in ["POST", "PUT", "DELETE", "OPTIONS", "get"] {
        let refused = ask(FAKE, method, "/", &[]);
        assert_eq!(refused.status, 405, "{method}");
        assert_eq!(header(&refused, "allow"), Some("GET, HEAD"), "{method}");
    }
}

#[test]
fn without_a_built_ui_every_route_says_how_to_build_it() {
    // A list with files but no index is no UI either.
    for files in [&[][..], &FAKE[..2]] {
        assert!(!has_index(files));
        for route in ["/", "/atlas", "/index.html"] {
            let page = ask(files, "GET", route, &[]);
            assert_eq!(page.status, 200, "{route}");
            assert_eq!(
                header(&page, "content-security-policy"),
                Some(NOT_BUILT_POLICY)
            );
            assert_eq!(body(&page), NOT_BUILT.as_bytes(), "{route}");
        }
        for file in ["/assets/index.js", "/favicon.svg"] {
            assert_eq!(ask(files, "GET", file, &[]).status, 404, "{file}");
        }
    }
    assert!(NOT_BUILT.contains("npm run build") && !NOT_BUILT.contains("<script"));
}

#[test]
fn the_index_is_found_by_its_whole_path() {
    assert!(has_index(FAKE));
    for path in ["/index.htm", "/index.html.gz", "/a/index.html", ""] {
        let file = File {
            path,
            etag: "\"0\"",
            body: b"",
            gzip: None,
        };
        assert!(!has_index(&[file]), "{path}");
    }
}

#[test]
fn the_binary_holds_a_ui_exactly_when_it_was_asked_for() {
    assert_eq!(embedded(), cfg!(feature = "ui"));
    for file in FILES {
        assert!(
            file.path.starts_with('/') && !file.path.contains(".."),
            "{}",
            file.path
        );
        assert!(
            !file.path.ends_with(".gz") && !file.path.ends_with(".rs"),
            "{}",
            file.path
        );
    }
}
