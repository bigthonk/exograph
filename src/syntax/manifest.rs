//! Package manifests into `dep` rows: what a manifest provides and what it requires.
//!
//! A manifest is recognised by its file name. Each format is read for the small subset
//! the index keeps: package name and version, and the list of required packages with
//! the version as written and a scope. Anything unreadable gives no rows rather than an
//! error: a manifest is found by name, so an odd file with that name must not stop an
//! ingest.
//!
//! | File | Ecosystem |
//! |---|---|
//! | `Cargo.toml` | cargo |
//! | `package.json` | npm |
//! | `pyproject.toml`, `requirements*.txt`, `setup.cfg` | pypi |
//! | `go.mod` | go |
//! | `pom.xml` | maven |
//! | `*.csproj` | nuget |
//! | `Gemfile`, `*.gemspec` | gem |

use toml::de::{DeTable, DeValue};

use super::Dep;
use super::detect::{basename, dirname};
use super::iface::JsonKeys;

/// Deeper bracket nesting than this is not a manifest anyone wrote; the file is not
/// handed to a parser.
const MAX_NESTING: usize = 64;
/// At most this many `dep` rows per manifest.
const MAX_DEPS_PER_FILE: usize = 20_000;
const MAX_FIELD_BYTES: usize = 200;

/// Which manifest format a path names.
pub(crate) fn kind(path: &str) -> Option<&'static str> {
    let name = basename(path);
    Some(match name {
        "Cargo.toml" => "cargo",
        "package.json" => "npm",
        "pyproject.toml" => "pyproject",
        "setup.cfg" => "setup.cfg",
        "go.mod" => "go.mod",
        "pom.xml" => "pom",
        "Gemfile" => "gemfile",
        _ if name.ends_with(".csproj") => "csproj",
        _ if name.ends_with(".gemspec") => "gemspec",
        _ if is_requirements(path) => "requirements",
        _ => return None,
    })
}

fn is_requirements(path: &str) -> bool {
    let name = basename(path);
    if !name.ends_with(".txt") {
        return false;
    }
    name.starts_with("requirements")
        || name.ends_with("-requirements.txt")
        || name.ends_with("_requirements.txt")
        || basename(dirname(path)) == "requirements"
}

/// Adds the packages a manifest names, in file order.
pub(crate) fn extract(path: &str, text: &str, deps: &mut Vec<Dep>) {
    let Some(kind) = kind(path) else { return };
    let mut found = Vec::new();
    match kind {
        "cargo" => cargo(text, &mut found),
        "npm" => npm(text, &mut found),
        "pyproject" => pyproject(text, &mut found),
        "requirements" => requirements(text, basename(path), &mut found),
        "setup.cfg" => setup_cfg(text, &mut found),
        "go.mod" => go_mod(text, &mut found),
        "pom" => pom(text, &mut found),
        "csproj" => csproj(text, &mut found),
        "gemfile" => gemfile(text, &mut found),
        "gemspec" => gemspec(text, &mut found),
        _ => {}
    }
    found.retain(|d| {
        !d.package.is_empty()
            && d.package.len() <= MAX_FIELD_BYTES
            && d.version
                .as_ref()
                .is_none_or(|v| v.len() <= MAX_FIELD_BYTES)
    });
    // File order; rows of one line keep the order they were found in.
    found.sort_by_key(|d| d.line.unwrap_or(0));
    found.truncate(MAX_DEPS_PER_FILE);
    deps.extend(found);
}

fn dep(
    ecosystem: &str,
    role: &str,
    package: &str,
    version: Option<&str>,
    scope: Option<&str>,
    line: u32,
) -> Dep {
    Dep {
        ecosystem: ecosystem.to_string(),
        role: role.to_string(),
        package: package.trim().to_string(),
        version: version
            .map(str::trim)
            .filter(|v| !v.is_empty())
            .map(str::to_string),
        scope: scope.map(str::to_string),
        line: Some(line),
    }
}

/// Byte offsets of line starts, for turning a span into a line number.
struct Lines(Vec<usize>);

impl Lines {
    fn new(text: &str) -> Lines {
        let mut starts = vec![0];
        starts.extend(
            text.bytes()
                .enumerate()
                .filter(|(_, b)| *b == b'\n')
                .map(|(i, _)| i + 1),
        );
        Lines(starts)
    }

    /// 1-based line of a byte offset.
    fn at(&self, offset: usize) -> u32 {
        self.0.partition_point(|start| *start <= offset) as u32
    }
}

/// True when brackets nest deeper than [`MAX_NESTING`]. Counts every bracket, also those
/// inside strings, which only makes it stricter.
fn too_nested(text: &str) -> bool {
    let mut depth = 0usize;
    for b in text.bytes() {
        match b {
            b'[' | b'{' => {
                depth += 1;
                if depth > MAX_NESTING {
                    return true;
                }
            }
            b']' | b'}' => depth = depth.saturating_sub(1),
            _ => {}
        }
    }
    false
}

// ---------------------------------------------------------------------------
// TOML: Cargo.toml and pyproject.toml
// ---------------------------------------------------------------------------

fn toml_str<'a>(table: &'a DeTable<'_>, key: &str) -> Option<&'a str> {
    table.get(key)?.get_ref().as_str()
}

fn toml_table<'a, 'i>(table: &'a DeTable<'i>, key: &str) -> Option<&'a DeTable<'i>> {
    table.get(key)?.get_ref().as_table()
}

fn cargo(text: &str, out: &mut Vec<Dep>) {
    if too_nested(text) {
        return;
    }
    let lines = Lines::new(text);
    let (doc, _) = DeTable::parse_recoverable(text);
    let root = doc.get_ref();
    if let Some(package) = toml_table(root, "package")
        && let Some((key, name)) = package.get_key_value("name")
        && let Some(name) = name.get_ref().as_str()
    {
        // `version.workspace = true` is a table, not a version.
        let version = toml_str(package, "version");
        out.push(dep(
            "cargo",
            "provides",
            name,
            version,
            None,
            lines.at(key.span().start),
        ));
    }
    let mut tables: Vec<&DeTable<'_>> = vec![root];
    if let Some(workspace) = toml_table(root, "workspace") {
        tables.push(workspace);
    }
    if let Some(targets) = toml_table(root, "target") {
        for (_, target) in targets.iter() {
            if let Some(target) = target.get_ref().as_table() {
                tables.push(target);
            }
        }
    }
    for table in tables {
        for (key, scope) in [
            ("dependencies", "runtime"),
            ("dev-dependencies", "dev"),
            ("build-dependencies", "build"),
        ] {
            let Some(deps) = toml_table(table, key) else {
                continue;
            };
            for (name, value) in deps.iter() {
                let line = lines.at(name.span().start);
                let name = name.get_ref().as_ref();
                match value.get_ref() {
                    DeValue::String(version) => {
                        out.push(dep(
                            "cargo",
                            "requires",
                            name,
                            Some(version),
                            Some(scope),
                            line,
                        ));
                    }
                    DeValue::Table(spec) => {
                        // `package = "real-name"` renames; `optional = true` is a scope.
                        let package = toml_str(spec, "package").unwrap_or(name);
                        let optional = spec
                            .get("optional")
                            .and_then(|v| v.get_ref().as_bool())
                            .unwrap_or(false);
                        let scope = if optional && scope == "runtime" {
                            "optional"
                        } else {
                            scope
                        };
                        let version = toml_str(spec, "version");
                        out.push(dep(
                            "cargo",
                            "requires",
                            package,
                            version,
                            Some(scope),
                            line,
                        ));
                    }
                    _ => {}
                }
            }
        }
    }
}

/// A PEP 508 requirement: the name, and the version part as written. `None` for an
/// option line, a URL or a path.
fn parse_requirement(raw: &str) -> Option<(String, Option<String>)> {
    let line = raw.split(';').next().unwrap_or("").trim();
    let name_end = line
        .find(|c: char| !(c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-')))
        .unwrap_or(line.len());
    let name = &line[..name_end];
    if name.is_empty() || !name.starts_with(|c: char| c.is_ascii_alphanumeric()) {
        return None;
    }
    let mut rest = line[name_end..].trim_start();
    // Extras: name[extra1,extra2]
    if let Some(after) = rest.strip_prefix('[') {
        rest = after
            .split_once(']')
            .map(|(_, r)| r)
            .unwrap_or("")
            .trim_start();
    }
    if rest.starts_with(['/', ':', '\\']) {
        // A path or a URL that happened to start with letters.
        return None;
    }
    let version = rest
        .trim()
        .trim_start_matches('(')
        .trim_end_matches(')')
        .trim();
    Some((
        name.to_string(),
        (!version.is_empty()).then(|| version.to_string()),
    ))
}

fn pypi_requirements(value: Option<&DeValue<'_>>, scope: &str, lines: &Lines, out: &mut Vec<Dep>) {
    let Some(array) = value.and_then(|v| v.as_array()) else {
        return;
    };
    for item in array.iter() {
        if let Some(text) = item.get_ref().as_str()
            && let Some((name, version)) = parse_requirement(text)
        {
            let line = lines.at(item.span().start);
            out.push(dep(
                "pypi",
                "requires",
                &name,
                version.as_deref(),
                Some(scope),
                line,
            ));
        }
    }
}

fn pyproject(text: &str, out: &mut Vec<Dep>) {
    if too_nested(text) {
        return;
    }
    let lines = Lines::new(text);
    let (doc, _) = DeTable::parse_recoverable(text);
    let root = doc.get_ref();
    let poetry = toml_table(root, "tool").and_then(|tool| toml_table(tool, "poetry"));
    let project = toml_table(root, "project");
    // The package itself: `[project]`, else `[tool.poetry]`.
    for table in [project, poetry].into_iter().flatten() {
        if let Some((key, name)) = table.get_key_value("name")
            && let Some(name) = name.get_ref().as_str()
        {
            let version = toml_str(table, "version");
            out.push(dep(
                "pypi",
                "provides",
                name,
                version,
                None,
                lines.at(key.span().start),
            ));
            break;
        }
    }
    if let Some(project) = project {
        let get = |key: &str| project.get(key).map(|v| v.get_ref());
        pypi_requirements(get("dependencies"), "runtime", &lines, out);
        if let Some(extras) = toml_table(project, "optional-dependencies") {
            for (_, list) in extras.iter() {
                pypi_requirements(Some(list.get_ref()), "optional", &lines, out);
            }
        }
    }
    if let Some(build) = toml_table(root, "build-system") {
        pypi_requirements(
            build.get("requires").map(|v| v.get_ref()),
            "build",
            &lines,
            out,
        );
    }
    if let Some(groups) = toml_table(root, "dependency-groups") {
        for (_, list) in groups.iter() {
            pypi_requirements(Some(list.get_ref()), "dev", &lines, out);
        }
    }
    if let Some(poetry) = poetry {
        let mut tables: Vec<(&DeTable<'_>, &str)> = Vec::new();
        if let Some(table) = toml_table(poetry, "dependencies") {
            tables.push((table, "runtime"));
        }
        if let Some(table) = toml_table(poetry, "dev-dependencies") {
            tables.push((table, "dev"));
        }
        if let Some(groups) = toml_table(poetry, "group") {
            for (_, group) in groups.iter() {
                if let Some(table) = group
                    .get_ref()
                    .as_table()
                    .and_then(|g| toml_table(g, "dependencies"))
                {
                    tables.push((table, "dev"));
                }
            }
        }
        for (table, scope) in tables {
            for (name, value) in table.iter() {
                let line = lines.at(name.span().start);
                let name = name.get_ref().as_ref();
                if name == "python" {
                    continue;
                }
                match value.get_ref() {
                    DeValue::String(version) => {
                        out.push(dep(
                            "pypi",
                            "requires",
                            name,
                            Some(version),
                            Some(scope),
                            line,
                        ));
                    }
                    DeValue::Table(spec) => {
                        let optional = spec
                            .get("optional")
                            .and_then(|v| v.get_ref().as_bool())
                            .unwrap_or(false);
                        let scope = if optional && scope == "runtime" {
                            "optional"
                        } else {
                            scope
                        };
                        out.push(dep(
                            "pypi",
                            "requires",
                            name,
                            toml_str(spec, "version"),
                            Some(scope),
                            line,
                        ));
                    }
                    _ => {}
                }
            }
        }
    }
}

fn requirements(text: &str, file_name: &str, out: &mut Vec<Dep>) {
    let lower = file_name.to_ascii_lowercase();
    let scope = if ["dev", "test", "lint", "doc"]
        .iter()
        .any(|w| lower.contains(w))
    {
        "dev"
    } else {
        "runtime"
    };
    for (number, line) in text.lines().enumerate() {
        // A comment starts the line or follows a blank.
        let line = match line.find(" #") {
            Some(at) => &line[..at],
            None => line,
        };
        let line = line.trim().trim_end_matches('\\').trim();
        if line.is_empty() || line.starts_with('#') || line.starts_with('-') {
            continue;
        }
        if let Some((name, version)) = parse_requirement(line) {
            out.push(dep(
                "pypi",
                "requires",
                &name,
                version.as_deref(),
                Some(scope),
                number as u32 + 1,
            ));
        }
    }
}

/// `setup.cfg`: `[metadata]` name and version, and the requirement lists of `[options]`
/// and `[options.extras_require]`, one requirement per line.
fn setup_cfg(text: &str, out: &mut Vec<Dep>) {
    let mut section = String::new();
    // The list a continuation line belongs to.
    let mut list_scope: Option<&'static str> = None;
    let mut name: Option<(String, u32)> = None;
    let mut version: Option<String> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for (number, raw) in text.lines().enumerate() {
        let line_no = number as u32 + 1;
        let trimmed = raw.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') || trimmed.starts_with(';') {
            continue;
        }
        let continuation = raw.starts_with([' ', '\t']);
        if continuation {
            if let Some(scope) = list_scope
                && let Some((package, version)) = parse_requirement(trimmed)
            {
                requires.push(dep(
                    "pypi",
                    "requires",
                    &package,
                    version.as_deref(),
                    Some(scope),
                    line_no,
                ));
            }
            continue;
        }
        list_scope = None;
        if let Some(header) = trimmed.strip_prefix('[') {
            section = header.trim_end_matches(']').trim().to_string();
            continue;
        }
        let Some((key, value)) = trimmed.split_once(['=', ':']) else {
            continue;
        };
        let (key, value) = (key.trim(), value.trim());
        match (section.as_str(), key) {
            ("metadata", "name") => name = Some((value.to_string(), line_no)),
            ("metadata", "version") => version = Some(value.to_string()),
            ("options", "install_requires") => list_scope = Some("runtime"),
            ("options", "setup_requires") => list_scope = Some("build"),
            ("options", "tests_require") => list_scope = Some("dev"),
            ("options.extras_require", _) => list_scope = Some("optional"),
            _ => {}
        }
        // A list may start on the key's own line.
        if let Some(scope) = list_scope
            && let Some((package, version)) = parse_requirement(value)
        {
            requires.push(dep(
                "pypi",
                "requires",
                &package,
                version.as_deref(),
                Some(scope),
                line_no,
            ));
        }
    }
    if let Some((name, line)) = name {
        // `attr:` and `file:` versions are computed elsewhere.
        let version = version.filter(|v| !v.contains(':'));
        out.push(dep(
            "pypi",
            "provides",
            &name,
            version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}

// ---------------------------------------------------------------------------
// package.json
// ---------------------------------------------------------------------------

fn npm(text: &str, out: &mut Vec<Dep>) {
    let Ok(serde_json::Value::Object(doc)) = serde_json::from_str::<serde_json::Value>(text) else {
        return;
    };
    let keys = JsonKeys::new(text);
    if let Some(name) = doc.get("name").and_then(|v| v.as_str()) {
        let version = doc.get("version").and_then(|v| v.as_str());
        let line = keys.line("name", 0).map(|(l, _)| l).unwrap_or(1);
        out.push(dep("npm", "provides", name, version, None, line));
    }
    for (section, scope) in [
        ("dependencies", "runtime"),
        ("devDependencies", "dev"),
        ("peerDependencies", "runtime"),
        ("optionalDependencies", "optional"),
    ] {
        let Some(serde_json::Value::Object(packages)) = doc.get(section) else {
            continue;
        };
        let (section_line, section_at) = keys.line(section, 0).unwrap_or((1, 0));
        for (package, version) in packages {
            let line = keys
                .line(package, section_at)
                .map(|(l, _)| l)
                .unwrap_or(section_line);
            out.push(dep(
                "npm",
                "requires",
                package,
                version.as_str(),
                Some(scope),
                line,
            ));
        }
    }
}

// ---------------------------------------------------------------------------
// go.mod
// ---------------------------------------------------------------------------

fn go_mod(text: &str, out: &mut Vec<Dep>) {
    let mut in_require = false;
    for (number, raw) in text.lines().enumerate() {
        let line_no = number as u32 + 1;
        let line = raw.split("//").next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        let mut words = line.split_whitespace();
        if in_require {
            if line.starts_with(')') {
                in_require = false;
            } else if let (Some(module), Some(version)) = (words.next(), words.next()) {
                out.push(dep(
                    "go",
                    "requires",
                    module,
                    Some(version),
                    Some("runtime"),
                    line_no,
                ));
            }
            continue;
        }
        match words.next() {
            Some("module") => {
                if let Some(module) = words.next() {
                    out.push(dep(
                        "go",
                        "provides",
                        module.trim_matches('"'),
                        None,
                        None,
                        line_no,
                    ));
                }
            }
            Some("require") => match (words.next(), words.next()) {
                (Some("("), _) => in_require = true,
                (Some(module), Some(version)) => {
                    out.push(dep(
                        "go",
                        "requires",
                        module,
                        Some(version),
                        Some("runtime"),
                        line_no,
                    ));
                }
                _ => {}
            },
            _ => {}
        }
    }
}

// ---------------------------------------------------------------------------
// XML: pom.xml and *.csproj
// ---------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq)]
enum Xml {
    /// An opening tag: name without namespace prefix, attributes, line, and whether it
    /// closes itself.
    Open(String, Vec<(String, String)>, u32, bool),
    Close(String),
    Text(String),
}

fn xml_unescape(text: &str) -> String {
    if !text.contains('&') {
        return text.to_string();
    }
    text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&apos;", "'")
        .replace("&amp;", "&")
}

fn local_name(name: &str) -> &str {
    name.rsplit(':').next().unwrap_or(name)
}

/// A flat list of tags and text. Comments, processing instructions and doctype
/// declarations are dropped. Not a validating parser: it reads what well-formed build
/// files contain and makes no promise about anything else.
fn xml_events(text: &str) -> Vec<Xml> {
    const MAX_EVENTS: usize = 400_000;
    let bytes = text.as_bytes();
    let mut events = Vec::new();
    let mut line = 1u32;
    let mut i = 0usize;
    let count_lines = |from: usize, to: usize| -> u32 {
        bytes[from..to.min(bytes.len())]
            .iter()
            .filter(|b| **b == b'\n')
            .count() as u32
    };
    while i < bytes.len() && events.len() < MAX_EVENTS {
        if bytes[i] != b'<' {
            let end = text[i..].find('<').map(|at| i + at).unwrap_or(bytes.len());
            let content = text[i..end].trim();
            if !content.is_empty() {
                events.push(Xml::Text(xml_unescape(content)));
            }
            line += count_lines(i, end);
            i = end;
            continue;
        }
        let rest = &text[i..];
        let skip_to = |marker: &str| rest.find(marker).map(|at| i + at + marker.len());
        if rest.starts_with("<!--") {
            let end = skip_to("-->").unwrap_or(bytes.len());
            line += count_lines(i, end);
            i = end;
        } else if rest.starts_with("<![CDATA[") {
            let end = skip_to("]]>").unwrap_or(bytes.len());
            let content = text.get(i + 9..end.saturating_sub(3)).unwrap_or("").trim();
            if !content.is_empty() {
                events.push(Xml::Text(content.to_string()));
            }
            line += count_lines(i, end);
            i = end;
        } else if rest.starts_with("<?") || rest.starts_with("<!") {
            let end = skip_to(">").unwrap_or(bytes.len());
            line += count_lines(i, end);
            i = end;
        } else {
            let end = skip_to(">").unwrap_or(bytes.len());
            let inner = text.get(i + 1..end.saturating_sub(1)).unwrap_or("");
            if let Some(name) = inner.strip_prefix('/') {
                events.push(Xml::Close(local_name(name.trim()).to_string()));
            } else {
                let self_closing = inner.ends_with('/');
                let inner = inner.trim_end_matches('/');
                let name_end = inner.find(char::is_whitespace).unwrap_or(inner.len());
                let name = local_name(&inner[..name_end]).to_string();
                if !name.is_empty() {
                    events.push(Xml::Open(
                        name,
                        xml_attributes(&inner[name_end..]),
                        line,
                        self_closing,
                    ));
                }
            }
            line += count_lines(i, end);
            i = end;
        }
    }
    events
}

/// `a="1" b='2'` as pairs.
fn xml_attributes(mut rest: &str) -> Vec<(String, String)> {
    let mut found = Vec::new();
    while found.len() < 64 {
        rest = rest.trim_start();
        let Some(eq) = rest.find('=') else { break };
        let name = rest[..eq].trim();
        let after = rest[eq + 1..].trim_start();
        let Some(quote) = after.chars().next().filter(|c| *c == '"' || *c == '\'') else {
            break;
        };
        let Some(close) = after[1..].find(quote) else {
            break;
        };
        found.push((
            local_name(name).to_string(),
            xml_unescape(&after[1..1 + close]),
        ));
        rest = &after[close + 2..];
    }
    found
}

/// `pom.xml`: the project's own coordinates, and `project/dependencies/dependency`.
/// Dependency management, profiles and plugins are not read.
fn pom(text: &str, out: &mut Vec<Dep>) {
    #[derive(Default)]
    struct Coordinates {
        group: Option<String>,
        artifact: Option<String>,
        version: Option<String>,
        scope: Option<String>,
        optional: bool,
        line: u32,
    }
    let mut stack: Vec<String> = Vec::new();
    let mut project = Coordinates::default();
    let mut parent = Coordinates::default();
    let mut current: Option<Coordinates> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for event in xml_events(text) {
        match event {
            Xml::Open(name, _, line, self_closing) => {
                let path: Vec<&str> = stack.iter().map(String::as_str).collect();
                if path == ["project", "dependencies"] && name == "dependency" {
                    current = Some(Coordinates {
                        line,
                        ..Default::default()
                    });
                }
                if path == ["project"] && name == "artifactId" {
                    project.line = line;
                }
                if !self_closing && stack.len() < 64 {
                    stack.push(name);
                }
            }
            Xml::Close(name) => {
                // Pop back to the matching tag; a stray closing tag is ignored.
                if let Some(at) = stack.iter().rposition(|open| *open == name) {
                    stack.truncate(at);
                }
                if name == "dependency"
                    && stack
                        .iter()
                        .map(String::as_str)
                        .eq(["project", "dependencies"])
                    && let Some(found) = current.take()
                    && let (Some(group), Some(artifact)) = (&found.group, &found.artifact)
                {
                    let scope = if found.optional {
                        "optional"
                    } else {
                        match found.scope.as_deref() {
                            Some("test") => "dev",
                            _ => "runtime",
                        }
                    };
                    requires.push(dep(
                        "maven",
                        "requires",
                        &format!("{group}:{artifact}"),
                        found.version.as_deref(),
                        Some(scope),
                        found.line,
                    ));
                }
            }
            Xml::Text(value) => {
                let path: Vec<&str> = stack.iter().map(String::as_str).collect();
                let target = match path.as_slice() {
                    ["project", field] => Some((&mut project, *field)),
                    ["project", "parent", field] => Some((&mut parent, *field)),
                    ["project", "dependencies", "dependency", field] => {
                        current.as_mut().map(|c| (c, *field))
                    }
                    _ => None,
                };
                if let Some((coordinates, field)) = target {
                    match field {
                        "groupId" => coordinates.group = Some(value),
                        "artifactId" => coordinates.artifact = Some(value),
                        "version" => coordinates.version = Some(value),
                        "scope" => coordinates.scope = Some(value),
                        "optional" => coordinates.optional = value == "true",
                        _ => {}
                    }
                }
            }
        }
    }
    // A module inherits its group and version from its parent.
    let group = project.group.or(parent.group);
    let version = project.version.or(parent.version);
    if let (Some(group), Some(artifact)) = (group, project.artifact) {
        out.push(dep(
            "maven",
            "provides",
            &format!("{group}:{artifact}"),
            version.as_deref(),
            None,
            project.line.max(1),
        ));
    }
    out.extend(requires);
}

/// `*.csproj`: `<PackageReference Include="..." Version="..."/>` (the version may be a
/// child element), and `<PackageId>` with `<Version>` as what the project provides.
fn csproj(text: &str, out: &mut Vec<Dep>) {
    let mut stack: Vec<String> = Vec::new();
    let mut package_id: Option<(String, u32)> = None;
    let mut own_version: Option<String> = None;
    // The reference whose child elements are being read.
    let mut open: Option<(String, Option<String>, u32)> = None;
    let mut requires: Vec<Dep> = Vec::new();
    let mut last_open_line = 1u32;
    for event in xml_events(text) {
        match event {
            Xml::Open(name, attributes, line, self_closing) => {
                last_open_line = line;
                if name == "PackageReference" {
                    let attribute = |key: &str| {
                        attributes
                            .iter()
                            .find(|(k, _)| k == key)
                            .map(|(_, v)| v.clone())
                    };
                    if let Some(include) = attribute("Include") {
                        let version = attribute("Version");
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
                }
                if !self_closing && stack.len() < 64 {
                    stack.push(name);
                }
            }
            Xml::Close(name) => {
                if let Some(at) = stack.iter().rposition(|o| *o == name) {
                    stack.truncate(at);
                }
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
                let path: Vec<&str> = stack.iter().map(String::as_str).collect();
                match path.as_slice() {
                    [.., "PackageReference", "Version"] => {
                        if let Some(reference) = open.as_mut() {
                            reference.1 = Some(value);
                        }
                    }
                    ["Project", "PropertyGroup", "PackageId"] => {
                        package_id = Some((value, last_open_line));
                    }
                    ["Project", "PropertyGroup", "Version"] => own_version = Some(value),
                    _ => {}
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

// ---------------------------------------------------------------------------
// Ruby: Gemfile and *.gemspec
// ---------------------------------------------------------------------------

/// The quoted strings that open a comma-separated argument list: `"a", '~> 1', x: 1`
/// gives `a` and `~> 1`.
fn leading_strings(args: &str) -> Vec<&str> {
    let mut found = Vec::new();
    let mut rest = args.trim_start().trim_start_matches('(').trim_start();
    while found.len() < 8 {
        let Some(quote) = rest.chars().next().filter(|c| *c == '"' || *c == '\'') else {
            break;
        };
        let Some(close) = rest[1..].find(quote) else {
            break;
        };
        found.push(&rest[1..1 + close]);
        rest = rest[close + 2..].trim_start();
        match rest.strip_prefix(',') {
            Some(after) => rest = after.trim_start(),
            None => break,
        }
    }
    found
}

fn gem_version(strings: &[&str]) -> Option<String> {
    (strings.len() > 1).then(|| strings[1..].join(", "))
}

fn gemfile(text: &str, out: &mut Vec<Dep>) {
    // One entry per open block: true when it is a development or test group.
    let mut blocks: Vec<bool> = Vec::new();
    for (number, raw) in text.lines().enumerate() {
        let line = raw.split(" #").next().unwrap_or("").trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line == "end" {
            blocks.pop();
            continue;
        }
        let is_dev = |s: &str| s.contains(":development") || s.contains(":test");
        if let Some(args) = line
            .strip_prefix("gem ")
            .or_else(|| line.strip_prefix("gem("))
        {
            let strings = leading_strings(args);
            if let Some(name) = strings.first() {
                // `group: :test` on the line itself, or an enclosing group block.
                let own_group = args.split("group").nth(1).is_some_and(is_dev);
                let scope = if own_group || blocks.iter().any(|dev| *dev) {
                    "dev"
                } else {
                    "runtime"
                };
                out.push(dep(
                    "gem",
                    "requires",
                    name,
                    gem_version(&strings).as_deref(),
                    Some(scope),
                    number as u32 + 1,
                ));
            }
        } else if line.ends_with(" do") || line.contains(" do |") {
            blocks.push(line.starts_with("group ") && is_dev(line));
            if blocks.len() > 64 {
                return;
            }
        }
    }
}

fn gemspec(text: &str, out: &mut Vec<Dep>) {
    let mut name: Option<(String, u32)> = None;
    let mut version: Option<String> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for (number, raw) in text.lines().enumerate() {
        let line_no = number as u32 + 1;
        let line = raw.trim();
        if line.starts_with('#') {
            continue;
        }
        // `spec.name = "x"`: a literal only; a constant is not a version as written.
        let assigned = |field: &str| -> Option<String> {
            let at = line.find(field)?;
            let rest = line[at + field.len()..].trim_start().strip_prefix('=')?;
            leading_strings(rest).first().map(|s| s.to_string())
        };
        if name.is_none()
            && let Some(value) = assigned(".name")
        {
            name = Some((value, line_no));
        }
        if version.is_none() {
            version = assigned(".version");
        }
        for (marker, scope) in [
            (".add_development_dependency", "dev"),
            (".add_runtime_dependency", "runtime"),
            (".add_dependency", "runtime"),
        ] {
            if let Some(at) = line.find(marker) {
                let strings = leading_strings(&line[at + marker.len()..]);
                if let Some(package) = strings.first() {
                    requires.push(dep(
                        "gem",
                        "requires",
                        package,
                        gem_version(&strings).as_deref(),
                        Some(scope),
                        line_no,
                    ));
                }
                break;
            }
        }
    }
    if let Some((name, line)) = name {
        out.push(dep(
            "gem",
            "provides",
            &name,
            version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The line of every dependency is found in one pass over the file. Looking each
    /// key up from the top made 120,000 dependencies take 57 seconds.
    #[test]
    fn a_package_json_with_very_many_dependencies_is_read_in_linear_time() {
        let count = 100_000;
        let mut text = String::from("{\n  \"name\": \"big\",\n  \"dependencies\": {\n");
        for i in 0..count {
            let comma = if i + 1 < count { "," } else { "" };
            text.push_str(&format!("    \"p{i}\": \"1\"{comma}\n"));
        }
        text.push_str("  }\n}\n");
        let started = std::time::Instant::now();
        let mut found = Vec::new();
        npm(&text, &mut found);
        assert!(
            started.elapsed() < std::time::Duration::from_secs(20),
            "{:?}",
            started.elapsed()
        );
        assert_eq!(found.len(), count + 1);
        let line_of = |package: &str| {
            found
                .iter()
                .find(|d| d.package == package)
                .and_then(|d| d.line)
                .unwrap()
        };
        assert_eq!(line_of("big"), 2);
        assert_eq!(line_of("p0"), 4);
        assert_eq!(line_of("p99999"), 4 + 99_999);
    }

    #[test]
    fn json_keys_are_found_where_a_search_from_the_top_finds_them() {
        // The reading this replaced: search for the quoted key, accept it when a
        // colon follows, count the lines before it.
        fn by_searching(text: &str, key: &str, from: usize) -> Option<(u32, usize)> {
            let quoted = serde_json::to_string(key).ok()?;
            let mut at = from.min(text.len());
            while let Some(found) = text.get(at..)?.find(&quoted) {
                let start = at + found;
                let end = start + quoted.len();
                if text[end..].trim_start().starts_with(':') {
                    let line = text[..start].bytes().filter(|b| *b == b'\n').count() as u32 + 1;
                    return Some((line, end));
                }
                at = end;
            }
            None
        }
        let text = "{\n  \"name\": \"dependencies\",\n  \"dependencies\" : {\n    \"left-pad\": \"1\",\n    \"name\": \"2\",\n    \"caf\u{e9}\": \"name\"\n  },\n  \"devDependencies\": { \"left-pad\": \"3\" }\n}\n";
        let keys = JsonKeys::new(text);
        for key in [
            "name",
            "dependencies",
            "left-pad",
            "caf\u{e9}",
            "devDependencies",
            "absent",
            "1",
        ] {
            for from in [0, 10, 40, 60, 90, 120, text.len()] {
                assert_eq!(
                    keys.line(key, from),
                    by_searching(text, key, from),
                    "{key} from {from}"
                );
            }
        }
    }

    type Row<'a> = (
        &'a str,
        &'a str,
        &'a str,
        Option<&'a str>,
        Option<&'a str>,
        u32,
    );

    fn rows(path: &str, text: &str) -> Vec<Dep> {
        let mut deps = Vec::new();
        extract(path, text, &mut deps);
        deps
    }

    #[track_caller]
    fn check(path: &str, text: &str, want: &[Row<'static>]) {
        let got = rows(path, text);
        let got: Vec<Row<'_>> = got
            .iter()
            .map(|d| {
                (
                    d.ecosystem.as_str(),
                    d.role.as_str(),
                    d.package.as_str(),
                    d.version.as_deref(),
                    d.scope.as_deref(),
                    d.line.unwrap(),
                )
            })
            .collect();
        assert_eq!(got, want, "{path}");
    }

    #[test]
    fn manifests_are_found_by_name() {
        assert_eq!(kind("Cargo.toml"), Some("cargo"));
        assert_eq!(kind("crates/a/Cargo.toml"), Some("cargo"));
        assert_eq!(kind("web/package.json"), Some("npm"));
        assert_eq!(kind("requirements.txt"), Some("requirements"));
        assert_eq!(kind("requirements-dev.txt"), Some("requirements"));
        assert_eq!(kind("requirements/base.txt"), Some("requirements"));
        assert_eq!(kind("test-requirements.txt"), Some("requirements"));
        assert_eq!(kind("src/App/App.csproj"), Some("csproj"));
        assert_eq!(kind("a.gemspec"), Some("gemspec"));
        assert_eq!(kind("notes.txt"), None);
        assert_eq!(kind("Cargo.lock"), None);
        assert_eq!(kind("package-lock.json"), None);
        assert_eq!(kind("cargo.toml"), None);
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

    #[test]
    fn npm_manifest() {
        let text = r#"{
  "name": "@acme/web",
  "version": "1.0.0",
  "scripts": { "name": "not a package" },
  "dependencies": {
    "react": "^18.2.0",
    "@acme/pricing-client": "^0.1.0"
  },
  "devDependencies": { "typescript": "~5.4" },
  "peerDependencies": { "react-dom": "*" },
  "optionalDependencies": { "fsevents": "2.3.3" }
}
"#;
        check(
            "package.json",
            text,
            &[
                ("npm", "provides", "@acme/web", Some("1.0.0"), None, 2),
                (
                    "npm",
                    "requires",
                    "react",
                    Some("^18.2.0"),
                    Some("runtime"),
                    6,
                ),
                (
                    "npm",
                    "requires",
                    "@acme/pricing-client",
                    Some("^0.1.0"),
                    Some("runtime"),
                    7,
                ),
                (
                    "npm",
                    "requires",
                    "typescript",
                    Some("~5.4"),
                    Some("dev"),
                    9,
                ),
                (
                    "npm",
                    "requires",
                    "react-dom",
                    Some("*"),
                    Some("runtime"),
                    10,
                ),
                (
                    "npm",
                    "requires",
                    "fsevents",
                    Some("2.3.3"),
                    Some("optional"),
                    11,
                ),
            ],
        );
        check("package.json", "{ \"private\": true }", &[]);
        check("package.json", "{ \"name\": ", &[]);
        check("package.json", "[1, 2]", &[]);
    }

    #[test]
    fn pyproject_manifest() {
        let text = r#"[build-system]
requires = ["setuptools>=61", "wheel"]

[project]
name = "acme-tools"
version = "0.1.0"
dependencies = [
  "acme-pricing>=0.1",
  "requests[socks] (>=2.0,<3) ; python_version > '3.8'",
  "local-pkg @ file:///tmp/x",
]

[project.optional-dependencies]
docs = ["sphinx"]

[dependency-groups]
dev = ["pytest>=8", {include-group = "docs"}]
"#;
        check(
            "tools/pyproject.toml",
            text,
            &[
                (
                    "pypi",
                    "requires",
                    "setuptools",
                    Some(">=61"),
                    Some("build"),
                    2,
                ),
                ("pypi", "requires", "wheel", None, Some("build"), 2),
                ("pypi", "provides", "acme-tools", Some("0.1.0"), None, 5),
                (
                    "pypi",
                    "requires",
                    "acme-pricing",
                    Some(">=0.1"),
                    Some("runtime"),
                    8,
                ),
                (
                    "pypi",
                    "requires",
                    "requests",
                    Some(">=2.0,<3"),
                    Some("runtime"),
                    9,
                ),
                (
                    "pypi",
                    "requires",
                    "local-pkg",
                    Some("@ file:///tmp/x"),
                    Some("runtime"),
                    10,
                ),
                ("pypi", "requires", "sphinx", None, Some("optional"), 14),
                ("pypi", "requires", "pytest", Some(">=8"), Some("dev"), 17),
            ],
        );
    }

    #[test]
    fn poetry_manifest() {
        let text = r#"[tool.poetry]
name = "svc"
version = "2.0.0"

[tool.poetry.dependencies]
python = "^3.11"
httpx = "^0.27"
orjson = { version = "^3", optional = true }

[tool.poetry.group.dev.dependencies]
pytest = "^8"
"#;
        check(
            "pyproject.toml",
            text,
            &[
                ("pypi", "provides", "svc", Some("2.0.0"), None, 2),
                (
                    "pypi",
                    "requires",
                    "httpx",
                    Some("^0.27"),
                    Some("runtime"),
                    7,
                ),
                (
                    "pypi",
                    "requires",
                    "orjson",
                    Some("^3"),
                    Some("optional"),
                    8,
                ),
                ("pypi", "requires", "pytest", Some("^8"), Some("dev"), 11),
            ],
        );
    }

    #[test]
    fn requirements_files() {
        let text = "# comment\n-r base.txt\n--index-url https://x.test/simple\nflask==3.0.0  # pinned\nRequests>=2 ; python_version > '3'\n\nhttps://x.test/pkg.whl\n./local\nuvicorn[standard]\n";
        check(
            "requirements.txt",
            text,
            &[
                (
                    "pypi",
                    "requires",
                    "flask",
                    Some("==3.0.0"),
                    Some("runtime"),
                    4,
                ),
                (
                    "pypi",
                    "requires",
                    "Requests",
                    Some(">=2"),
                    Some("runtime"),
                    5,
                ),
                ("pypi", "requires", "uvicorn", None, Some("runtime"), 9),
            ],
        );
        check(
            "requirements-dev.txt",
            "pytest\n",
            &[("pypi", "requires", "pytest", None, Some("dev"), 1)],
        );
    }

    #[test]
    fn setup_cfg_manifest() {
        let text = "[metadata]\nname = acme-legacy\nversion = attr: acme.__version__\n\n[options]\npackages = find:\ninstall_requires =\n    requests>=2\n    # a comment\n    click\nsetup_requires = wheel\n\n[options.extras_require]\ntest =\n    pytest\n";
        check(
            "setup.cfg",
            text,
            &[
                ("pypi", "provides", "acme-legacy", None, None, 2),
                (
                    "pypi",
                    "requires",
                    "requests",
                    Some(">=2"),
                    Some("runtime"),
                    8,
                ),
                ("pypi", "requires", "click", None, Some("runtime"), 10),
                ("pypi", "requires", "wheel", None, Some("build"), 11),
                ("pypi", "requires", "pytest", None, Some("optional"), 15),
            ],
        );
    }

    #[test]
    fn go_mod_manifest() {
        let text = "module example.test/acme/payments/svc\n\ngo 1.22\n\nrequire example.test/acme/core v1.2.3\n\nrequire (\n\tgithub.com/x/y v0.1.0 // indirect\n\t// a comment\n\tgithub.com/z/w/v2 v2.0.0+incompatible\n)\n\nreplace github.com/x/y => ../y\n";
        check(
            "svc/go.mod",
            text,
            &[
                (
                    "go",
                    "provides",
                    "example.test/acme/payments/svc",
                    None,
                    None,
                    1,
                ),
                (
                    "go",
                    "requires",
                    "example.test/acme/core",
                    Some("v1.2.3"),
                    Some("runtime"),
                    5,
                ),
                (
                    "go",
                    "requires",
                    "github.com/x/y",
                    Some("v0.1.0"),
                    Some("runtime"),
                    8,
                ),
                (
                    "go",
                    "requires",
                    "github.com/z/w/v2",
                    Some("v2.0.0+incompatible"),
                    Some("runtime"),
                    10,
                ),
            ],
        );
    }

    #[test]
    fn pom_manifest() {
        let text = r#"<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>com.acme</groupId>
    <artifactId>parent</artifactId>
    <version>1.0.0</version>
  </parent>
  <artifactId>pricing</artifactId>
  <!-- <dependency><groupId>no</groupId></dependency> -->
  <dependencyManagement>
    <dependencies>
      <dependency><groupId>managed</groupId><artifactId>skip</artifactId></dependency>
    </dependencies>
  </dependencyManagement>
  <dependencies>
    <dependency>
      <groupId>com.acme</groupId>
      <artifactId>core</artifactId>
      <version>${core.version}</version>
    </dependency>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <scope>test</scope>
    </dependency>
    <dependency>
      <groupId>a &amp; b</groupId><artifactId>opt</artifactId><optional>true</optional>
    </dependency>
  </dependencies>
</project>
"#;
        check(
            "pom.xml",
            text,
            &[
                (
                    "maven",
                    "provides",
                    "com.acme:pricing",
                    Some("1.0.0"),
                    None,
                    9,
                ),
                (
                    "maven",
                    "requires",
                    "com.acme:core",
                    Some("${core.version}"),
                    Some("runtime"),
                    17,
                ),
                (
                    "maven",
                    "requires",
                    "org.junit.jupiter:junit-jupiter",
                    None,
                    Some("dev"),
                    22,
                ),
                ("maven", "requires", "a & b:opt", None, Some("optional"), 27),
            ],
        );
    }

    #[test]
    fn csproj_manifest() {
        let text = r#"<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <PackageId>Acme.Pricing</PackageId>
    <Version>1.2.3</Version>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="Acme.Core">
      <Version>2.0.0</Version>
    </PackageReference>
    <PackageReference Include="NoVersion" />
    <PackageReference Update="Ignored" Version="1" />
    <ProjectReference Include="..\Other\Other.csproj" />
  </ItemGroup>
</Project>
"#;
        check(
            "src/Pricing/Pricing.csproj",
            text,
            &[
                ("nuget", "provides", "Acme.Pricing", Some("1.2.3"), None, 4),
                (
                    "nuget",
                    "requires",
                    "Newtonsoft.Json",
                    Some("13.0.3"),
                    Some("runtime"),
                    8,
                ),
                (
                    "nuget",
                    "requires",
                    "Acme.Core",
                    Some("2.0.0"),
                    Some("runtime"),
                    9,
                ),
                ("nuget", "requires", "NoVersion", None, Some("runtime"), 12),
            ],
        );
    }

    #[test]
    fn gemfile_manifest() {
        let text = "source \"https://rubygems.org\"\n\ngem \"rails\", \"~> 7.1\", \">= 7.1.2\"\ngem 'pg'\ngem \"debug\", group: :development\n\ngroup :development, :test do\n  gem \"rspec-rails\", \"~> 6.0\", require: false\nend\n\ngroup :production do\n  gem \"puma\"\nend\ngemspec\n";
        check(
            "Gemfile",
            text,
            &[
                (
                    "gem",
                    "requires",
                    "rails",
                    Some("~> 7.1, >= 7.1.2"),
                    Some("runtime"),
                    3,
                ),
                ("gem", "requires", "pg", None, Some("runtime"), 4),
                ("gem", "requires", "debug", None, Some("dev"), 5),
                (
                    "gem",
                    "requires",
                    "rspec-rails",
                    Some("~> 6.0"),
                    Some("dev"),
                    8,
                ),
                ("gem", "requires", "puma", None, Some("runtime"), 12),
            ],
        );
    }

    #[test]
    fn gemspec_manifest() {
        let text = "Gem::Specification.new do |spec|\n  spec.name = \"acme-pricing\"\n  spec.version = Acme::VERSION\n  spec.add_dependency \"faraday\", \"~> 2.0\"\n  spec.add_runtime_dependency(\"json\")\n  spec.add_development_dependency 'rspec', '~> 3.0', '>= 3.1'\nend\n";
        check(
            "acme-pricing.gemspec",
            text,
            &[
                ("gem", "provides", "acme-pricing", None, None, 2),
                (
                    "gem",
                    "requires",
                    "faraday",
                    Some("~> 2.0"),
                    Some("runtime"),
                    4,
                ),
                ("gem", "requires", "json", None, Some("runtime"), 5),
                (
                    "gem",
                    "requires",
                    "rspec",
                    Some("~> 3.0, >= 3.1"),
                    Some("dev"),
                    6,
                ),
            ],
        );
        let text = "Gem::Specification.new do |s|\n  s.name = 'x'\n  s.version = '1.0'\nend\n";
        check(
            "x.gemspec",
            text,
            &[("gem", "provides", "x", Some("1.0"), None, 2)],
        );
    }

    #[test]
    fn broken_and_hostile_manifests_give_no_rows_and_no_panic() {
        let deep_toml = format!("x = {}1{}\n", "[".repeat(100_000), "]".repeat(100_000));
        let deep_json = format!("{}1{}", "[".repeat(100_000), "]".repeat(100_000));
        let deep_xml = "<a>".repeat(100_000);
        let cases: Vec<(&str, String)> = vec![
            ("Cargo.toml", deep_toml.clone()),
            ("pyproject.toml", deep_toml),
            ("package.json", deep_json),
            ("pom.xml", deep_xml.clone()),
            ("a.csproj", deep_xml),
            ("Cargo.toml", "[package\nname = ".to_string()),
            (
                "Cargo.toml",
                "[package]\nname = 5\n[dependencies]\nx = 5\n".to_string(),
            ),
            (
                "pyproject.toml",
                "[project]\ndependencies = \"not a list\"\n".to_string(),
            ),
            (
                "pom.xml",
                "<project><dependencies><dependency><groupId>x".to_string(),
            ),
            ("pom.xml", "</project></x><<<>>>".to_string()),
            ("a.csproj", "<PackageReference Include=".to_string()),
            (
                "a.csproj",
                "<PackageReference Include=\"x\" Version='1'".to_string(),
            ),
            ("Gemfile", "gem\ngem \"\nend\nend\nend\n".to_string()),
            ("x.gemspec", ".name = \n.add_dependency(".to_string()),
            ("go.mod", "module\nrequire\nrequire (\n".to_string()),
            ("setup.cfg", "[\n=\n  x\n".to_string()),
            ("requirements.txt", "===\n@@@\n\u{0}\n".to_string()),
        ];
        for (path, text) in cases {
            let found = rows(path, &text);
            assert!(found.len() <= 1, "{path}: {found:?}");
        }
    }

    #[test]
    fn overlong_names_are_dropped() {
        let long = "x".repeat(MAX_FIELD_BYTES + 1);
        let text = format!("{long}==1\nok==1\n");
        check(
            "requirements.txt",
            &text,
            &[("pypi", "requires", "ok", Some("==1"), Some("runtime"), 2)],
        );
    }

    #[test]
    fn requirement_strings() {
        assert_eq!(parse_requirement("a"), Some(("a".to_string(), None)));
        assert_eq!(
            parse_requirement("a-b.c_d >= 1.0, < 2"),
            Some(("a-b.c_d".to_string(), Some(">= 1.0, < 2".to_string())))
        );
        assert_eq!(parse_requirement(""), None);
        assert_eq!(parse_requirement("-e ."), None);
        assert_eq!(parse_requirement("https://x.test/a.whl"), None);
        assert_eq!(parse_requirement("./local"), None);
        assert_eq!(leading_strings("\"a\", '~> 1', x: 1"), vec!["a", "~> 1"]);
        assert_eq!(leading_strings("(\"a\")"), vec!["a"]);
        assert!(leading_strings("a, \"b\"").is_empty());
        assert!(leading_strings("\"unterminated").is_empty());
    }
}
