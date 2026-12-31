//! `pom.xml` (ecosystem `maven`) and `*.csproj` (ecosystem `nuget`) into `dep` rows,
//! over a flat reader of tags and text. The reference's `xml_events`, `pom` and
//! `csproj` (`src/syntax/manifest.rs`), cut for cut: not a validating parser, it reads
//! what well-formed build files contain, and an odd file gives what the reference's
//! reader would make of it.

use crate::manifest::dep;
use crate::model::Dep;
use crate::pypi::find;
use crate::text::{string_of, sub, trim, ws_len};

const MAX_EVENTS: usize = 400_000;
const MAX_STACK: usize = 64;
const MAX_ATTRIBUTES: usize = 64;

enum Xml {
    /// An opening tag: name without namespace prefix, attributes, line, and whether it
    /// closes itself.
    Open(String, Vec<(String, String)>, u32, bool),
    Close(String),
    Text(String),
}

/// `&lt;`, `&gt;`, `&quot;`, `&apos;` and `&amp;`, replaced in that order, each over
/// the whole text (so `&amp;lt;` becomes `&lt;`, as in the reference).
fn unescape(text: &[u8]) -> String {
    if !crate::pypi::contains(text, b"&") {
        return string_of(text);
    }
    let mut current: Vec<u8> = Vec::with_capacity(text.len());
    current.extend_from_slice(text);
    for (from, to) in [
        (&b"&lt;"[..], &b"<"[..]),
        (b"&gt;", b">"),
        (b"&quot;", b"\""),
        (b"&apos;", b"'"),
        (b"&amp;", b"&"),
    ] {
        let mut next: Vec<u8> = Vec::with_capacity(current.len());
        let mut i = 0;
        while i < current.len() {
            if sub(&current, i, i + from.len()) == from {
                next.extend_from_slice(to);
                i += from.len();
            } else {
                next.push(current[i]);
                i += 1;
            }
        }
        current = next;
    }
    string_of(&current)
}

/// What follows the last `:` of a name.
fn local_name(name: &[u8]) -> &[u8] {
    let mut i = name.len();
    while i > 0 && name[i - 1] != b':' {
        i -= 1;
    }
    sub(name, i, name.len())
}

fn count_lines(bytes: &[u8], from: usize, to: usize) -> u32 {
    let to = if to > bytes.len() { bytes.len() } else { to };
    let mut n: u32 = 0;
    let mut i = from;
    while i < to {
        if bytes[i] == b'\n' {
            n = n.saturating_add(1);
        }
        i += 1;
    }
    n
}

fn is_boundary(text: &[u8], i: usize) -> bool {
    i == 0 || i >= text.len() || (text[i] & 0xC0) != 0x80
}

/// `text[start..end]` as `str::get` gives it: nothing when the range is reversed, out
/// of bounds, or does not fall on character boundaries.
fn get(text: &[u8], start: usize, end: usize) -> &[u8] {
    if start > end || end > text.len() || !is_boundary(text, start) || !is_boundary(text, end) {
        return &[];
    }
    sub(text, start, end)
}

/// Just after the first `marker` at or after `i`; the end of the text when there is
/// none.
fn skip_to(text: &[u8], i: usize, marker: &[u8]) -> usize {
    match find(sub(text, i, text.len()), marker) {
        Some(at) => i + at + marker.len(),
        None => text.len(),
    }
}

/// `inner.trim_end_matches('/')`.
fn trim_end_slashes(inner: &[u8]) -> &[u8] {
    let mut end = inner.len();
    while end > 0 && inner[end - 1] == b'/' {
        end -= 1;
    }
    sub(inner, 0, end)
}

/// A flat list of tags and text. Comments, processing instructions and doctype
/// declarations are dropped.
fn events(text: &[u8]) -> Vec<Xml> {
    let mut events: Vec<Xml> = Vec::new();
    let mut line: u32 = 1;
    let mut i = 0usize;
    while i < text.len() && events.len() < MAX_EVENTS {
        if text[i] != b'<' {
            let mut end = i;
            while end < text.len() && text[end] != b'<' {
                end += 1;
            }
            let content = trim(sub(text, i, end));
            if !content.is_empty() {
                events.push(Xml::Text(unescape(content)));
            }
            line = line.saturating_add(count_lines(text, i, end));
            i = end;
            continue;
        }
        let rest = sub(text, i, text.len());
        if rest.starts_with(b"<!--") {
            let end = skip_to(text, i, b"-->");
            line = line.saturating_add(count_lines(text, i, end));
            i = end;
        } else if rest.starts_with(b"<![CDATA[") {
            let end = skip_to(text, i, b"]]>");
            let content = trim(get(text, i + 9, end.saturating_sub(3)));
            if !content.is_empty() {
                events.push(Xml::Text(string_of(content)));
            }
            line = line.saturating_add(count_lines(text, i, end));
            i = end;
        } else if rest.starts_with(b"<?") || rest.starts_with(b"<!") {
            let end = skip_to(text, i, b">");
            line = line.saturating_add(count_lines(text, i, end));
            i = end;
        } else {
            let end = skip_to(text, i, b">");
            let inner = get(text, i + 1, end.saturating_sub(1));
            if !inner.is_empty() && inner[0] == b'/' {
                let name = local_name(trim(sub(inner, 1, inner.len())));
                events.push(Xml::Close(string_of(name)));
            } else {
                let self_closing = !inner.is_empty() && inner[inner.len() - 1] == b'/';
                let inner = trim_end_slashes(inner);
                let mut name_end = 0;
                while name_end < inner.len() && ws_len(inner, name_end) == 0 {
                    name_end += 1;
                }
                let name = local_name(sub(inner, 0, name_end));
                if !name.is_empty() {
                    events.push(Xml::Open(
                        string_of(name),
                        attributes(sub(inner, name_end, inner.len())),
                        line,
                        self_closing,
                    ));
                }
            }
            line = line.saturating_add(count_lines(text, i, end));
            i = end;
        }
    }
    events
}

/// `a="1" b='2'` as pairs.
fn attributes(mut rest: &[u8]) -> Vec<(String, String)> {
    let mut found: Vec<(String, String)> = Vec::new();
    while found.len() < MAX_ATTRIBUTES {
        rest = crate::pypi::trim_start(rest);
        let Some(eq) = crate::pypi::find_byte(rest, b'=') else {
            break;
        };
        let name = trim(sub(rest, 0, eq));
        let after = crate::pypi::trim_start(sub(rest, eq + 1, rest.len()));
        let quote = match after.first() {
            Some(b'"') => b'"',
            Some(b'\'') => b'\'',
            _ => break,
        };
        let Some(close) = crate::pypi::find_byte(sub(after, 1, after.len()), quote) else {
            break;
        };
        found.push((
            string_of(local_name(name)),
            unescape(sub(after, 1, 1 + close)),
        ));
        rest = sub(after, close + 2, after.len());
    }
    found
}

/// Pops back to the innermost open tag of this name; a stray closing tag changes
/// nothing.
fn close_to(stack: &mut Vec<String>, name: &str) {
    let mut i = stack.len();
    while i > 0 {
        i -= 1;
        if stack[i] == name {
            stack.truncate(i);
            return;
        }
    }
}

fn path_is(stack: &[String], path: &[&str]) -> bool {
    if stack.len() != path.len() {
        return false;
    }
    let mut i = 0;
    while i < path.len() {
        if stack[i] != path[i] {
            return false;
        }
        i += 1;
    }
    true
}

#[derive(Default)]
struct Coordinates {
    group: Option<String>,
    artifact: Option<String>,
    version: Option<String>,
    scope: Option<String>,
    optional: bool,
    line: u32,
}

fn set_field(c: &mut Coordinates, field: &str, value: String) {
    if field == "groupId" {
        c.group = Some(value);
    } else if field == "artifactId" {
        c.artifact = Some(value);
    } else if field == "version" {
        c.version = Some(value);
    } else if field == "scope" {
        c.scope = Some(value);
    } else if field == "optional" {
        c.optional = value == "true";
    }
}

/// `pom.xml`: the project's own coordinates, and `project/dependencies/dependency`.
/// Dependency management, profiles and plugins are not read.
pub(crate) fn pom(text: &[u8], out: &mut Vec<Dep>) {
    let mut stack: Vec<String> = Vec::new();
    let mut project = Coordinates::default();
    let mut parent = Coordinates::default();
    let mut current: Option<Coordinates> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for event in events(text) {
        match event {
            Xml::Open(name, _, line, self_closing) => {
                if path_is(&stack, &["project", "dependencies"]) && name == "dependency" {
                    current = Some(Coordinates {
                        line,
                        ..Coordinates::default()
                    });
                }
                if path_is(&stack, &["project"]) && name == "artifactId" {
                    project.line = line;
                }
                if !self_closing && stack.len() < MAX_STACK {
                    stack.push(name);
                }
            }
            Xml::Close(name) => {
                close_to(&mut stack, &name);
                if name == "dependency"
                    && path_is(&stack, &["project", "dependencies"])
                    && let Some(found) = current.take()
                    && let (Some(group), Some(artifact)) = (&found.group, &found.artifact)
                {
                    let scope = if found.optional {
                        "optional"
                    } else if found.scope.as_deref() == Some("test") {
                        "dev"
                    } else {
                        "runtime"
                    };
                    let mut package = String::new();
                    package.push_str(group);
                    package.push(':');
                    package.push_str(artifact);
                    requires.push(dep(
                        "maven",
                        "requires",
                        &package,
                        found.version.as_deref(),
                        Some(scope),
                        found.line,
                    ));
                }
            }
            Xml::Text(value) => {
                if stack.len() == 2 && stack[0] == "project" {
                    let field = stack[1].clone();
                    set_field(&mut project, &field, value);
                } else if stack.len() == 3 && stack[0] == "project" && stack[1] == "parent" {
                    let field = stack[2].clone();
                    set_field(&mut parent, &field, value);
                } else if stack.len() == 4
                    && stack[0] == "project"
                    && stack[1] == "dependencies"
                    && stack[2] == "dependency"
                {
                    let field = stack[3].clone();
                    if let Some(c) = current.as_mut() {
                        set_field(c, &field, value);
                    }
                }
            }
        }
    }
    // A module inherits its group and version from its parent.
    let group = match project.group {
        Some(g) => Some(g),
        None => parent.group,
    };
    let version = match project.version {
        Some(v) => Some(v),
        None => parent.version,
    };
    if let (Some(group), Some(artifact)) = (group, project.artifact) {
        let mut package = group;
        package.push(':');
        package.push_str(&artifact);
        let line = if project.line > 1 { project.line } else { 1 };
        out.push(dep(
            "maven",
            "provides",
            &package,
            version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}

fn attribute(attributes: &[(String, String)], key: &str) -> Option<String> {
    for (k, v) in attributes {
        if k == key {
            return Some(v.clone());
        }
    }
    None
}

/// `*.csproj`: `<PackageReference Include="..." Version="..."/>` (the version may be a
/// child element), and `<PackageId>` with `<Version>` as what the project provides.
pub(crate) fn csproj(text: &[u8], out: &mut Vec<Dep>) {
    let mut stack: Vec<String> = Vec::new();
    let mut package_id: Option<(String, u32)> = None;
    let mut own_version: Option<String> = None;
    // The reference whose child elements are being read.
    let mut open: Option<(String, Option<String>, u32)> = None;
    let mut requires: Vec<Dep> = Vec::new();
    let mut last_open_line: u32 = 1;
    for event in events(text) {
        match event {
            Xml::Open(name, attributes, line, self_closing) => {
                last_open_line = line;
                if name == "PackageReference"
                    && let Some(include) = attribute(&attributes, "Include")
                {
                    let version = attribute(&attributes, "Version");
                    if self_closing {
                        requires.push(dep(
                            "nuget",
                            "requires",
                            &include,
                            version.as_deref(),
                            Some("runtime"),
                            line,
                        ));
                    } else {
                        open = Some((include, version, line));
                    }
                }
                if !self_closing && stack.len() < MAX_STACK {
                    stack.push(name);
                }
            }
            Xml::Close(name) => {
                close_to(&mut stack, &name);
                if name == "PackageReference"
                    && let Some((include, version, line)) = open.take()
                {
                    requires.push(dep(
                        "nuget",
                        "requires",
                        &include,
                        version.as_deref(),
                        Some("runtime"),
                        line,
                    ));
                }
            }
            Xml::Text(value) => {
                let n = stack.len();
                if n >= 2 && stack[n - 2] == "PackageReference" && stack[n - 1] == "Version" {
                    if let Some(reference) = open.as_mut() {
                        reference.1 = Some(value);
                    }
                } else if path_is(&stack, &["Project", "PropertyGroup", "PackageId"]) {
                    package_id = Some((value, last_open_line));
                } else if path_is(&stack, &["Project", "PropertyGroup", "Version"]) {
                    own_version = Some(value);
                }
            }
        }
    }
    if let Some((id, line)) = package_id {
        out.push(dep(
            "nuget",
            "provides",
            &id,
            own_version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}
