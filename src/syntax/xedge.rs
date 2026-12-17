//! Cross-repository edges, derived from the `dep`, `api` and `ref` rows at the default
//! head of every indexed repository.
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

use std::collections::{BTreeMap, BTreeSet, HashMap};

use rusqlite::Connection;

use super::iface::{is_grpc_method, normalize_route, route_is_specific, routes_match};
use crate::error::{Error, Result};
use crate::store::db::{self, Shard};
use crate::store::{Root, catalog_repo_id};

/// A client URL that matches routes in more repositories than this gets edges to the
/// first ones only, in repository-id order.
pub const ROUTE_PROVIDER_CAP: usize = 8;

/// What one repository's default head contributes.
#[derive(Debug, Default)]
pub(crate) struct RepoFacts {
    /// `repo.id` in the catalog.
    pub row: i64,
    /// The repository id, which orders providers.
    pub name: String,
    /// (ecosystem, package as written, role, path, line).
    deps: Vec<(String, String, String, String, u32)>,
    /// Provided interfaces: (kind, name, path, line).
    apis: Vec<(String, String, String, u32)>,
    /// (literal, path, line).
    client_urls: Vec<(String, String, u32)>,
    /// Imports written in `.proto` files: (imported path, path, line).
    proto_imports: Vec<(String, String, u32)>,
    /// Every `.proto` path in the tree.
    proto_files: Vec<String>,
}

impl RepoFacts {
    /// Reads the rows of the tree of `ref_id` from one shard.
    pub(crate) fn load(conn: &Connection, row: i64, name: &str, ref_id: i64) -> Result<RepoFacts> {
        let mut facts = RepoFacts {
            row,
            name: name.to_string(),
            ..Default::default()
        };
        let mut stmt = conn.prepare(
            "SELECT d.ecosystem, d.package, d.role, t.path, coalesce(d.line, 0)
             FROM tree t JOIN dep d ON d.blob_id = t.blob_id
             WHERE t.ref_id = ?1 ORDER BY t.path, d.local_id",
        )?;
        facts.deps = stmt
            .query_map([ref_id], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
            })?
            .collect::<rusqlite::Result<_>>()?;
        let mut stmt = conn.prepare(
            "SELECT a.kind, a.name, t.path, coalesce(a.line, 0)
             FROM tree t JOIN api a ON a.blob_id = t.blob_id
             WHERE t.ref_id = ?1 AND a.role = 'provides' ORDER BY t.path, a.local_id",
        )?;
        facts.apis = stmt
            .query_map([ref_id], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
            })?
            .collect::<rusqlite::Result<_>>()?;
        // `kind = 'client_url'` is written out so that the partial index `ref_client_url`
        // (created by the link step) can serve it.
        let mut stmt = conn.prepare(
            "SELECT r.name, t.path, r.line
             FROM ref r JOIN tree t ON t.blob_id = r.blob_id
             WHERE r.kind = 'client_url' AND t.ref_id = ?1 ORDER BY t.path, r.local_id",
        )?;
        facts.client_urls = stmt
            .query_map([ref_id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
            .collect::<rusqlite::Result<_>>()?;
        let mut stmt = conn.prepare(
            "SELECT t.path FROM tree t WHERE t.ref_id = ?1 AND t.path LIKE '%.proto' ORDER BY t.path",
        )?;
        facts.proto_files = stmt
            .query_map([ref_id], |r| r.get(0))?
            .collect::<rusqlite::Result<_>>()?;
        let mut stmt = conn.prepare(
            "SELECT r.name, t.path, r.line
             FROM tree t JOIN ref r ON r.blob_id = t.blob_id
             WHERE t.ref_id = ?1 AND t.path LIKE '%.proto' AND r.kind = 'import'
             ORDER BY t.path, r.local_id",
        )?;
        facts.proto_imports = stmt
            .query_map([ref_id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
            .collect::<rusqlite::Result<_>>()?;
        Ok(facts)
    }
}

pub(crate) fn derive_xedges(catalog: &Connection, root: &Root) -> Result<u64> {
    let mut ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();
    ids.sort_unstable();
    let mut repos: Vec<RepoFacts> = Vec::new();
    for id in ids {
        let Some(row) = catalog_repo_id(catalog, id)? else {
            continue;
        };
        let shard = match Shard::open_ro(root, id) {
            Ok(shard) => shard,
            Err(Error::NotIndexed(_)) => continue,
            Err(e) => return Err(e),
        };
        // The first head in tracked order is the default ref.
        let Some(head) = db::heads(&shard.conn)?.into_iter().next() else {
            continue;
        };
        repos.push(RepoFacts::load(&shard.conn, row, id, head.ref_id)?);
    }
    derive(catalog, &repos)
}

/// The spelling under which two manifests name the same package.
fn package_key(ecosystem: &str, package: &str) -> String {
    match ecosystem {
        // PEP 503: case-insensitive, and runs of `-`, `_` and `.` are one separator.
        "pypi" => {
            let mut key = String::with_capacity(package.len());
            let mut separator = false;
            for c in package.chars() {
                if matches!(c, '-' | '_' | '.') {
                    separator = true;
                } else {
                    if separator && !key.is_empty() {
                        key.push('-');
                    }
                    separator = false;
                    key.push(c.to_ascii_lowercase());
                }
            }
            key
        }
        // Cargo treats `-` and `_` as the same character.
        "cargo" => package.replace('_', "-"),
        // NuGet ids are case-insensitive.
        "nuget" => package.to_ascii_lowercase(),
        _ => package.to_string(),
    }
}

/// A provider's location: index of its repository, name as provided, path and line.
type Provider<'a> = (usize, &'a str, &'a str, u32);
type Key = (i64, i64, &'static str, String, String, u32);
type Value = (String, u32, &'static str, i64);

/// Deletes every `xedge` row and writes the edges between the given repositories.
/// Returns the number of rows written.
pub(crate) fn derive(catalog: &Connection, repos: &[RepoFacts]) -> Result<u64> {
    catalog.execute("DELETE FROM xedge", [])?;
    // Repository-id order, whatever order the caller found them in: it decides which
    // providers a capped route keeps.
    let mut repos: Vec<&RepoFacts> = repos.iter().collect();
    repos.sort_by(|a, b| a.name.cmp(&b.name));
    // Keyed by the table's primary key, so one row per key and rows in key order. The
    // first provider location found for a key (in path order) is kept.
    let mut rows: BTreeMap<Key, Value> = BTreeMap::new();

    // ---- package ----
    let mut provided: HashMap<(String, String), Vec<Provider<'_>>> = HashMap::new();
    for (index, repo) in repos.iter().enumerate() {
        for (ecosystem, package, role, path, line) in &repo.deps {
            if role == "provides" {
                provided
                    .entry((ecosystem.clone(), package_key(ecosystem, package)))
                    .or_default()
                    .push((index, package, path, *line));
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
            if providers.iter().any(|(provider, ..)| *provider == index) {
                continue;
            }
            for (provider, name, dst_path, dst_line) in providers {
                rows.entry((
                    repo.row,
                    repos[*provider].row,
                    "package",
                    name.to_string(),
                    path.clone(),
                    *line,
                ))
                .or_insert((dst_path.to_string(), *dst_line, "manifest", 1));
            }
        }
    }

    // ---- schema: gRPC method literals, and routes ----
    let mut rpcs: HashMap<&str, Vec<(usize, &str, u32)>> = HashMap::new();
    // Provided routes by number of segments, then by first segment (`{}` for a parameter).
    let mut routes: HashMap<(usize, &str), Vec<Provider<'_>>> = HashMap::new();
    for (index, repo) in repos.iter().enumerate() {
        for (kind, name, path, line) in &repo.apis {
            match kind.as_str() {
                "rpc" => rpcs.entry(name).or_default().push((index, path, *line)),
                "route" => {
                    let segments = name.split('/').count();
                    let first = name.split('/').nth(1).unwrap_or("");
                    routes
                        .entry((segments, first))
                        .or_default()
                        .push((index, name, path, *line));
                }
                _ => {}
            }
        }
    }
    for (index, repo) in repos.iter().enumerate() {
        for (literal, path, line) in &repo.client_urls {
            if is_grpc_method(literal) {
                let Some(providers) = rpcs.get(&literal[1..]) else {
                    continue;
                };
                if providers.iter().any(|(provider, ..)| *provider == index) {
                    continue;
                }
                for (provider, dst_path, dst_line) in providers {
                    rows.entry((
                        repo.row,
                        repos[*provider].row,
                        "schema",
                        literal[1..].to_string(),
                        path.clone(),
                        *line,
                    ))
                    .or_insert((dst_path.to_string(), *dst_line, "proto", 2));
                }
                continue;
            }
            let Some(route) = normalize_route(literal) else {
                continue;
            };
            if !route_is_specific(&route) {
                continue;
            }
            let segments = route.split('/').count();
            let first = route.split('/').nth(1).unwrap_or("");
            // Routes whose first segment is the same, or a parameter on either side.
            let mut matches: Vec<&Provider<'_>> = Vec::new();
            if first == "{}" {
                for ((count, _), list) in &routes {
                    if *count == segments {
                        matches.extend(list.iter().filter(|r| routes_match(r.1, &route)));
                    }
                }
            } else {
                for key in [(segments, first), (segments, "{}")] {
                    if let Some(list) = routes.get(&key) {
                        matches.extend(list.iter().filter(|r| routes_match(r.1, &route)));
                    }
                }
            }
            if matches.iter().any(|(provider, ..)| *provider == index) {
                continue;
            }
            // Providers in repository-id order (the order of `repos`), then file order.
            matches.sort_unstable();
            let allowed: BTreeSet<usize> = matches
                .iter()
                .map(|m| m.0)
                .collect::<BTreeSet<_>>()
                .into_iter()
                .take(ROUTE_PROVIDER_CAP)
                .collect();
            for (provider, name, dst_path, dst_line) in matches {
                if allowed.contains(provider) {
                    rows.entry((
                        repo.row,
                        repos[*provider].row,
                        "route",
                        name.to_string(),
                        path.clone(),
                        *line,
                    ))
                    .or_insert((
                        dst_path.to_string(),
                        *dst_line,
                        "route-literal",
                        4,
                    ));
                }
            }
        }
    }

    // ---- schema: proto imports ----
    for (index, repo) in repos.iter().enumerate() {
        for (import, path, line) in &repo.proto_imports {
            let names = |file: &str| file == import || file.ends_with(&format!("/{import}"));
            // The repository has the imported file itself: a local import.
            if repo.proto_files.iter().any(|f| names(f)) {
                continue;
            }
            for (provider, other) in repos.iter().enumerate() {
                if provider == index {
                    continue;
                }
                for file in other.proto_files.iter().filter(|f| names(f)) {
                    // One edge per service the file declares; the file itself when it
                    // declares none (messages only).
                    let mut services: Vec<(&str, u32)> = Vec::new();
                    for (kind, name, api_path, api_line) in &other.apis {
                        if kind == "rpc"
                            && api_path == file
                            && let Some((service, _)) = name.split_once('/')
                            && !services.iter().any(|(known, _)| *known == service)
                        {
                            services.push((service, *api_line));
                        }
                    }
                    if services.is_empty() {
                        services.push((import, 0));
                    }
                    for (service, dst_line) in services {
                        rows.entry((
                            repo.row,
                            other.row,
                            "schema",
                            service.to_string(),
                            path.clone(),
                            *line,
                        ))
                        .or_insert((file.clone(), dst_line, "proto", 2));
                    }
                }
            }
        }
    }

    let mut insert = catalog.prepare_cached(
        "INSERT INTO xedge (src_repo, dst_repo, kind, name, src_path, src_line, dst_path, dst_line, resolver, tier)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
    )?;
    for (
        (src_repo, dst_repo, kind, name, src_path, src_line),
        (dst_path, dst_line, resolver, tier),
    ) in &rows
    {
        insert.execute((
            src_repo, dst_repo, kind, name, src_path, src_line, dst_path, dst_line, resolver, tier,
        ))?;
    }
    Ok(rows.len() as u64)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::syntax::link::tests::shard;

    fn catalog(names: &[&str]) -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(db::CATALOG_SQL).unwrap();
        for name in names {
            conn.execute("INSERT INTO repo (name, url) VALUES (?1, 'x')", [name])
                .unwrap();
        }
        conn
    }

    /// Derives the edges between repositories given as (id, files), and dumps them.
    fn xedges(repos: &[(&str, &[(&str, &str)])]) -> Vec<String> {
        let names: Vec<&str> = repos.iter().map(|(name, _)| *name).collect();
        let catalog = catalog(&names);
        let facts: Vec<RepoFacts> = repos
            .iter()
            .map(|(name, files)| {
                let conn = shard(files);
                let row = catalog_repo_id(&catalog, name).unwrap().unwrap();
                RepoFacts::load(&conn, row, name, 1).unwrap()
            })
            .collect();
        let written = derive(&catalog, &facts).unwrap();
        let dumped = dump(&catalog);
        assert_eq!(written as usize, dumped.len());
        dumped
    }

    fn dump(catalog: &Connection) -> Vec<String> {
        let mut stmt = catalog
            .prepare(
                "SELECT s.name, d.name, x.kind, x.name, x.src_path, x.src_line, x.dst_path, x.dst_line, x.resolver, x.tier
                 FROM xedge x JOIN repo s ON s.id = x.src_repo JOIN repo d ON d.id = x.dst_repo
                 ORDER BY s.name, d.name, x.kind, x.name, x.src_path, x.src_line",
            )
            .unwrap();
        stmt.query_map([], |r| {
            Ok(format!(
                "{} -> {} {} {} at {}:{} to {}:{} [{} {}]",
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, i64>(5)?,
                r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(7)?.unwrap_or_default(),
                r.get::<_, String>(8)?,
                r.get::<_, i64>(9)?,
            ))
        })
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap()
    }

    const CORE: &[(&str, &str)] = &[
        (
            "Cargo.toml",
            "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\n",
        ),
        (
            "py/pyproject.toml",
            "[project]\nname = \"Acme_Pricing\"\nversion = \"0.1.0\"\n",
        ),
        (
            "clients/ts/package.json",
            "{\n  \"name\": \"@acme/pricing-client\",\n  \"version\": \"0.1.0\"\n}\n",
        ),
        (
            "proto/pricing.proto",
            "syntax = \"proto3\";\npackage pricing;\nservice Pricing {\n  rpc Quote (A) returns (B);\n  rpc Watch (A) returns (B);\n}\n",
        ),
        (
            "proto/money.proto",
            "syntax = \"proto3\";\nmessage Money { int64 cents = 1; }\n",
        ),
    ];

    #[test]
    fn a_required_package_points_at_the_repository_that_provides_it() {
        let found = xedges(&[
            ("example.test/acme/core", CORE),
            (
                "example.test/acme/payments",
                &[(
                    "Cargo.toml",
                    "[package]\nname = \"payments\"\nversion = \"0.3.0\"\n\n[dependencies]\npricing_core = \"0.1\"\nserde = \"1\"\n",
                )],
            ),
            (
                "example.test/acme/web",
                &[
                    (
                        "package.json",
                        "{\n  \"name\": \"@acme/web\",\n  \"dependencies\": {\n    \"@acme/pricing-client\": \"^0.1.0\",\n    \"react\": \"^18\"\n  }\n}\n",
                    ),
                    ("tools/requirements.txt", "acme-pricing>=0.1\nrequests\n"),
                ],
            ),
        ]);
        assert_eq!(
            found,
            vec![
                "example.test/acme/payments -> example.test/acme/core package pricing-core at Cargo.toml:6 to Cargo.toml:2 [manifest 1]",
                "example.test/acme/web -> example.test/acme/core package @acme/pricing-client at package.json:4 to clients/ts/package.json:2 [manifest 1]",
                "example.test/acme/web -> example.test/acme/core package Acme_Pricing at tools/requirements.txt:1 to py/pyproject.toml:2 [manifest 1]",
            ]
        );
    }

    #[test]
    fn packages_of_other_ecosystems_and_of_the_same_repository_do_not_match() {
        let found = xedges(&[
            (
                "a",
                &[
                    (
                        "package.json",
                        "{ \"name\": \"shared\", \"dependencies\": { \"left\": \"1\" } }\n",
                    ),
                    ("left/package.json", "{ \"name\": \"left\" }\n"),
                ],
            ),
            (
                "b",
                &[(
                    "Cargo.toml",
                    "[package]\nname = \"left\"\nversion = \"1.0.0\"\n\n[dependencies]\nshared = \"1\"\n",
                )],
            ),
        ]);
        assert!(found.is_empty(), "{found:?}");
    }

    #[test]
    fn package_names_are_compared_the_way_their_ecosystem_does() {
        assert_eq!(package_key("pypi", "Acme_Pricing"), "acme-pricing");
        assert_eq!(package_key("pypi", "acme.-_pricing"), "acme-pricing");
        assert_eq!(package_key("cargo", "pricing_core"), "pricing-core");
        assert_eq!(package_key("nuget", "Acme.Core"), "acme.core");
        assert_eq!(package_key("npm", "@Acme/Web"), "@Acme/Web");
    }

    #[test]
    fn a_proto_import_and_a_grpc_method_literal_point_at_the_schema() {
        let found = xedges(&[
            ("example.test/acme/core", CORE),
            (
                "example.test/acme/gateway",
                &[
                    (
                        "api/gateway.proto",
                        "syntax = \"proto3\";\nimport \"proto/pricing.proto\";\nimport \"money.proto\";\nimport \"google/protobuf/empty.proto\";\nimport \"local.proto\";\n",
                    ),
                    ("api/local.proto", "syntax = \"proto3\";\n"),
                    (
                        "client.go",
                        "package main\n\nfunc quote(cc Conn) error {\n\treturn cc.Invoke(ctx, \"/pricing.Pricing/Quote\", in, out)\n}\n",
                    ),
                ],
            ),
        ]);
        assert_eq!(
            found,
            vec![
                "example.test/acme/gateway -> example.test/acme/core schema money.proto at api/gateway.proto:3 to proto/money.proto:0 [proto 2]",
                "example.test/acme/gateway -> example.test/acme/core schema pricing.Pricing at api/gateway.proto:2 to proto/pricing.proto:4 [proto 2]",
                "example.test/acme/gateway -> example.test/acme/core schema pricing.Pricing/Quote at client.go:4 to proto/pricing.proto:4 [proto 2]",
            ]
        );
    }

    #[test]
    fn a_client_url_points_at_the_repository_that_serves_the_route() {
        let api: &[(&str, &str)] = &[
            (
                "openapi.yaml",
                "openapi: 3.0.3\npaths:\n  /v1/payments:\n    post:\n      x: 1\n  /v1/payments/{id}:\n    get:\n      x: 1\n",
            ),
            (
                "app.py",
                "@app.get(\"/v1/health\")\ndef health():\n    return requests.get(\"http://self.test/v1/health\")\n",
            ),
        ];
        let web: &[(&str, &str)] = &[(
            "src/api.ts",
            "export async function load(id: string) {\n  await fetch(`/v1/payments/${id}`);\n  await axios.post(\"https://pay.example.test/v1/payments?x=1\");\n  await fetch(\"/v1/unknown\");\n  await fetch(\"/\");\n}\n",
        )];
        let found = xedges(&[
            ("example.test/acme/payments", api),
            ("example.test/acme/web", web),
        ]);
        assert_eq!(
            found,
            vec![
                "example.test/acme/web -> example.test/acme/payments route /v1/payments at src/api.ts:3 to openapi.yaml:4 [route-literal 4]",
                "example.test/acme/web -> example.test/acme/payments route /v1/payments/{} at src/api.ts:2 to openapi.yaml:7 [route-literal 4]",
            ]
        );
    }

    #[test]
    fn a_route_served_by_many_repositories_is_capped() {
        let server: &[(&str, &str)] = &[(
            "app.py",
            "@app.get(\"/v1/health\")\ndef health():\n    pass\n",
        )];
        let client: &[(&str, &str)] = &[(
            "c.py",
            "def check():\n    requests.get(\"http://x.test/v1/health\")\n",
        )];
        let names: Vec<String> = (0..12).map(|i| format!("example.test/s/{i:02}")).collect();
        let mut repos: Vec<(&str, &[(&str, &str)])> =
            names.iter().map(|n| (n.as_str(), server)).collect();
        repos.push(("example.test/client", client));
        let found = xedges(&repos);
        assert_eq!(found.len(), ROUTE_PROVIDER_CAP);
        for (i, edge) in found.iter().enumerate() {
            assert!(
                edge.starts_with(&format!(
                    "example.test/client -> example.test/s/{i:02} route /v1/health "
                )),
                "{edge}"
            );
        }
    }

    #[test]
    fn deriving_twice_and_in_another_catalog_gives_the_same_rows() {
        let repos: &[(&str, &[(&str, &str)])] = &[
            ("example.test/acme/core", CORE),
            (
                "example.test/acme/payments",
                &[(
                    "Cargo.toml",
                    "[package]\nname = \"payments\"\nversion = \"0.3.0\"\n\n[dependencies]\npricing-core = \"0.1\"\n",
                )],
            ),
        ];
        let first = xedges(repos);
        let reversed: Vec<(&str, &[(&str, &str)])> = repos.iter().rev().copied().collect();
        let second = xedges(&reversed);
        assert_eq!(first.len(), 1);
        assert_eq!(first, second);
    }

    #[test]
    fn no_repositories_and_empty_repositories_give_no_rows() {
        assert!(xedges(&[]).is_empty());
        assert!(xedges(&[("a", &[]), ("b", &[("README.md", "# x\n")])]).is_empty());
    }
}
