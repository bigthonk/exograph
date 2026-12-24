//! Cross-repository edges: the reference's `src/syntax/xedge.rs`, as a pure function
//! of the rows at the default head of every repository instead of a catalog table.
//!
//! | Kind | Resolver, tier | Rule |
//! |---|---|---|
//! | `package` | `manifest`, 1 | A manifest in one repository requires a package that a manifest in another provides |
//! | `schema` | `proto`, 2 | A `.proto` file imports a `.proto` file that only another repository holds, or code names a full gRPC method (`/pkg.Service/Method`) that another repository's proto declares |
//! | `route` | `route-literal`, 4 | A client URL literal in one repository matches a route another repository provides |
//!
//! An edge never points at the repository it starts in. A consumer that itself provides
//! what it uses (the same route, the same rpc, the imported file) is taken to be using
//! its own, and gets no edge.
//!
//! The reference keys its rows by catalog row ids and keeps, for each key, the first
//! value found; repository names stand in for the ids here, which changes no row (one
//! name, one id) and no value (the first found does not depend on the key's order).

use std::collections::{BTreeMap, BTreeSet};

use crate::index::Inputs;

/// A client URL that matches routes in more repositories than this gets edges to the
/// first ones only, in repository-id order.
pub const ROUTE_PROVIDER_CAP: usize = 8;

/// What one repository's default head contributes: the reference's `RepoFacts::load`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoFacts {
    /// The repository id, which orders providers.
    pub name: String,
    /// (ecosystem, package as written, role, path, line or 0), by path and `local_id`.
    deps: Vec<(String, String, String, String, u32)>,
    /// Provided interfaces: (kind, name, path, line or 0), by path and `local_id`.
    apis: Vec<(String, String, String, u32)>,
    /// (literal, path, line), by path and `local_id`.
    client_urls: Vec<(String, String, u32)>,
    /// Imports written in `.proto` files: (imported path, path, line).
    proto_imports: Vec<(String, String, u32)>,
    /// Every `.proto` path in the tree.
    proto_files: Vec<String>,
}

/// SQL's `path LIKE '%.proto'`: the comparison is ASCII-case-insensitive.
fn is_proto_path(path: &str) -> bool {
    let bytes = path.as_bytes();
    if bytes.len() < 6 {
        return false;
    }
    let want = b".proto";
    let start = bytes.len() - 6;
    let mut i = 0;
    while i < 6 {
        if bytes[start + i].to_ascii_lowercase() != want[i] {
            return false;
        }
        i += 1;
    }
    true
}

impl RepoFacts {
    /// The rows of the files of `inputs`, the tree of one commit.
    pub fn from_inputs(name: &str, inputs: &Inputs) -> RepoFacts {
        let mut facts = RepoFacts {
            name: name.to_string(),
            ..RepoFacts::default()
        };
        // By path, bytewise, as SQLite orders text.
        let mut order: Vec<usize> = Vec::with_capacity(inputs.files.len());
        let mut i = 0;
        while i < inputs.files.len() {
            order.push(i);
            i += 1;
        }
        order.sort_by(|a, b| {
            inputs.files[*a]
                .path
                .as_bytes()
                .cmp(inputs.files[*b].path.as_bytes())
        });
        for at in order {
            let file = &inputs.files[at];
            let path = file.path.as_str();
            let proto = is_proto_path(path);
            if proto {
                facts.proto_files.push(path.to_string());
            }
            let Some(index) = inputs.blob_index(&file.oid) else {
                continue;
            };
            let Some(blob) = inputs.facts.get(index) else {
                continue;
            };
            let mut deps: Vec<&exo_graph::DepFact> = blob.deps.iter().collect();
            deps.sort_by_key(|d| d.local_id);
            for dep in deps {
                facts.deps.push((
                    dep.ecosystem.clone(),
                    dep.package.clone(),
                    dep.role.clone(),
                    path.to_string(),
                    dep.line.unwrap_or(0),
                ));
            }
            let mut apis: Vec<&exo_graph::ApiFact> = blob.apis.iter().collect();
            apis.sort_by_key(|a| a.local_id);
            for api in apis {
                if api.role == "provides" {
                    facts.apis.push((
                        api.kind.clone(),
                        api.name.clone(),
                        path.to_string(),
                        api.line.unwrap_or(0),
                    ));
                }
            }
            let mut refs: Vec<&exo_graph::RefFact> = blob.refs.iter().collect();
            refs.sort_by_key(|r| r.local_id);
            for reference in refs {
                if reference.kind == "client_url" {
                    facts.client_urls.push((
                        reference.name.clone(),
                        path.to_string(),
                        reference.line,
                    ));
                } else if proto && reference.kind == "import" {
                    facts.proto_imports.push((
                        reference.name.clone(),
                        path.to_string(),
                        reference.line,
                    ));
                }
            }
        }
        facts
    }
}

/// One edge: the reference's `xedge` row, with repository ids for row ids.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct XEdge {
    pub src: String,
    pub dst: String,
    /// `package`, `schema` or `route`.
    pub kind: &'static str,
    pub name: String,
    pub src_path: String,
    pub src_line: u32,
    pub dst_path: String,
    /// 0 when the far end names no line.
    pub dst_line: u32,
    /// `manifest`, `proto` or `route-literal`.
    pub resolver: &'static str,
    pub tier: u8,
}

/// The spelling under which two manifests name the same package.
pub fn package_key(ecosystem: &str, package: &str) -> String {
    let bytes = package.as_bytes();
    let mut key: Vec<u8> = Vec::with_capacity(bytes.len());
    if ecosystem == "pypi" {
        // PEP 503: case-insensitive, and runs of `-`, `_` and `.` are one separator.
        let mut separator = false;
        for byte in bytes {
            let byte = *byte;
            if byte == b'-' || byte == b'_' || byte == b'.' {
                separator = true;
            } else {
                if separator && !key.is_empty() {
                    key.push(b'-');
                }
                separator = false;
                key.push(byte.to_ascii_lowercase());
            }
        }
    } else if ecosystem == "cargo" {
        // Cargo treats `-` and `_` as the same character.
        for byte in bytes {
            key.push(if *byte == b'_' { b'-' } else { *byte });
        }
    } else if ecosystem == "nuget" {
        // NuGet ids are case-insensitive.
        for byte in bytes {
            key.push(byte.to_ascii_lowercase());
        }
    } else {
        key.extend_from_slice(bytes);
    }
    // Only ASCII bytes changed, so the text is still UTF-8.
    match String::from_utf8(key) {
        Ok(key) => key,
        Err(_) => package.to_string(),
    }
}

type Key = (String, String, &'static str, String, String, u32);
type Value = (String, u32, &'static str, u8);

/// Keeps the first value found for a key.
fn put(rows: &mut BTreeMap<Key, Value>, key: Key, value: Value) {
    rows.entry(key).or_insert(value);
}

/// The segments of a normalised route, as `str::split('/')` gives them.
fn segments(route: &str) -> Vec<&str> {
    let mut out: Vec<&str> = Vec::new();
    let mut rest = route;
    loop {
        match rest.split_once('/') {
            Some((part, after)) => {
                out.push(part);
                rest = after;
            }
            None => {
                out.push(rest);
                return out;
            }
        }
    }
}

/// A provided route: (repository index, name, path, line).
type Provider<'a> = (usize, &'a str, &'a str, u32);

/// The edges between `repos`, in the order the reference's `links` reads them: by
/// source and destination repository, kind, name, source path and line.
pub fn derive(repos: &[RepoFacts]) -> Vec<XEdge> {
    // Repository-id order, whatever order the caller found them in: it decides which
    // providers a capped route keeps.
    let mut sorted: Vec<&RepoFacts> = Vec::with_capacity(repos.len());
    for repo in repos {
        sorted.push(repo);
    }
    sorted.sort_by(|a, b| a.name.cmp(&b.name));
    let repos = sorted;
    let mut rows: BTreeMap<Key, Value> = BTreeMap::new();

    // ---- package ----
    let mut provided: BTreeMap<(String, String), Vec<Provider<'_>>> = BTreeMap::new();
    for (index, repo) in repos.iter().enumerate() {
        for (ecosystem, package, role, path, line) in &repo.deps {
            if role == "provides" {
                let key = (ecosystem.clone(), package_key(ecosystem, package));
                match provided.get_mut(&key) {
                    Some(list) => list.push((index, package.as_str(), path.as_str(), *line)),
                    None => {
                        provided.insert(key, vec![(index, package.as_str(), path.as_str(), *line)]);
                    }
                }
            }
        }
    }
    for (index, repo) in repos.iter().enumerate() {
        for (ecosystem, package, role, path, line) in &repo.deps {
            if role != "requires" {
                continue;
            }
            let Some(providers) =
                provided.get(&(ecosystem.clone(), package_key(ecosystem, package)))
            else {
                continue;
            };
            // A workspace that provides the package itself depends on its own copy.
            let mut own = false;
            for (provider, ..) in providers {
                if *provider == index {
                    own = true;
                }
            }
            if own {
                continue;
            }
            for (provider, name, dst_path, dst_line) in providers {
                put(
                    &mut rows,
                    (
                        repo.name.clone(),
                        repos[*provider].name.clone(),
                        "package",
                        name.to_string(),
                        path.clone(),
                        *line,
                    ),
                    (dst_path.to_string(), *dst_line, "manifest", 1),
                );
            }
        }
    }

    // ---- schema: gRPC method literals, and routes ----
    let mut rpcs: BTreeMap<&str, Vec<(usize, &str, u32)>> = BTreeMap::new();
    // Provided routes by number of segments, then by first segment (`{}` for a parameter).
    let mut routes: BTreeMap<(usize, &str), Vec<Provider<'_>>> = BTreeMap::new();
    for (index, repo) in repos.iter().enumerate() {
        for (kind, name, path, line) in &repo.apis {
            if kind == "rpc" {
                match rpcs.get_mut(name.as_str()) {
                    Some(list) => list.push((index, path.as_str(), *line)),
                    None => {
                        rpcs.insert(name.as_str(), vec![(index, path.as_str(), *line)]);
                    }
                }
            } else if kind == "route" {
                let parts = segments(name);
                let first = match parts.get(1) {
                    Some(first) => *first,
                    None => "",
                };
                let key = (parts.len(), first);
                let entry = (index, name.as_str(), path.as_str(), *line);
                match routes.get_mut(&key) {
                    Some(list) => list.push(entry),
                    None => {
                        routes.insert(key, vec![entry]);
                    }
                }
            }
        }
    }
    for (index, repo) in repos.iter().enumerate() {
        for (literal, path, line) in &repo.client_urls {
            if exo_syntax::grpc_method(literal) {
                let method = match literal.strip_prefix('/') {
                    Some(method) => method,
                    None => continue,
                };
                let Some(providers) = rpcs.get(method) else {
                    continue;
                };
                let mut own = false;
                for (provider, ..) in providers {
                    if *provider == index {
                        own = true;
                    }
                }
                if own {
                    continue;
                }
                for (provider, dst_path, dst_line) in providers {
                    put(
                        &mut rows,
                        (
                            repo.name.clone(),
                            repos[*provider].name.clone(),
                            "schema",
                            method.to_string(),
                            path.clone(),
                            *line,
                        ),
                        (dst_path.to_string(), *dst_line, "proto", 2),
                    );
                }
                continue;
            }
            let Some(route) = exo_syntax::normalized_route(literal) else {
                continue;
            };
            if !exo_syntax::route_is_specific(&route) {
                continue;
            }
            let parts = segments(&route);
            let count = parts.len();
            let first = match parts.get(1) {
                Some(first) => *first,
                None => "",
            };
            // Routes whose first segment is the same, or a parameter on either side.
            let mut matches: Vec<Provider<'_>> = Vec::new();
            if first == "{}" {
                for ((segments_of, _), list) in &routes {
                    if *segments_of == count {
                        for provider in list {
                            if exo_syntax::routes_match(provider.1, &route) {
                                matches.push(*provider);
                            }
                        }
                    }
                }
            } else {
                for key in [(count, first), (count, "{}")] {
                    if let Some(list) = routes.get(&key) {
                        for provider in list {
                            if exo_syntax::routes_match(provider.1, &route) {
                                matches.push(*provider);
                            }
                        }
                    }
                }
            }
            let mut own = false;
            for provider in &matches {
                if provider.0 == index {
                    own = true;
                }
            }
            if own {
                continue;
            }
            // Providers in repository-id order (the order of `repos`), then file order.
            matches.sort_unstable();
            let mut allowed: BTreeSet<usize> = BTreeSet::new();
            for provider in &matches {
                if allowed.len() >= ROUTE_PROVIDER_CAP && !allowed.contains(&provider.0) {
                    break;
                }
                allowed.insert(provider.0);
            }
            for (provider, name, dst_path, dst_line) in matches {
                if allowed.contains(&provider) {
                    put(
                        &mut rows,
                        (
                            repo.name.clone(),
                            repos[provider].name.clone(),
                            "route",
                            name.to_string(),
                            path.clone(),
                            *line,
                        ),
                        (dst_path.to_string(), dst_line, "route-literal", 4),
                    );
                }
            }
        }
    }

    // ---- schema: proto imports ----
    for (index, repo) in repos.iter().enumerate() {
        for (import, path, line) in &repo.proto_imports {
            let mut suffix = String::with_capacity(import.len() + 1);
            suffix.push('/');
            suffix.push_str(import);
            let names = |file: &str| file == import.as_str() || file.ends_with(suffix.as_str());
            // The repository has the imported file itself: a local import.
            let mut local = false;
            for file in &repo.proto_files {
                if names(file) {
                    local = true;
                }
            }
            if local {
                continue;
            }
            for (provider, other) in repos.iter().enumerate() {
                if provider == index {
                    continue;
                }
                for file in &other.proto_files {
                    if !names(file) {
                        continue;
                    }
                    // One edge per service the file declares; the file itself when it
                    // declares none (messages only).
                    let mut services: Vec<(&str, u32)> = Vec::new();
                    for (kind, name, api_path, api_line) in &other.apis {
                        if kind == "rpc" && api_path == file {
                            if let Some((service, _)) = name.split_once('/') {
                                let mut known = false;
                                for (seen, _) in &services {
                                    if *seen == service {
                                        known = true;
                                    }
                                }
                                if !known {
                                    services.push((service, *api_line));
                                }
                            }
                        }
                    }
                    if services.is_empty() {
                        services.push((import.as_str(), 0));
                    }
                    for (service, dst_line) in services {
                        put(
                            &mut rows,
                            (
                                repo.name.clone(),
                                other.name.clone(),
                                "schema",
                                service.to_string(),
                                path.clone(),
                                *line,
                            ),
                            (file.clone(), dst_line, "proto", 2),
                        );
                    }
                }
            }
        }
    }

    let mut out: Vec<XEdge> = Vec::with_capacity(rows.len());
    for ((src, dst, kind, name, src_path, src_line), (dst_path, dst_line, resolver, tier)) in rows {
        out.push(XEdge {
            src,
            dst,
            kind,
            name,
            src_path,
            src_line,
            dst_path,
            dst_line,
            resolver,
            tier,
        });
    }
    out
}
