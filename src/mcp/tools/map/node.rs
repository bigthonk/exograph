//! What a `node` string names, and the children of a node that is not inside a
//! repository.
//!
//! The nodes above the repositories are not stored anywhere: they are the leading runs
//! of segments of the configured repository ids. `github.com` and `github.com/acme` are
//! nodes because `github.com/acme/payments` is configured.

use std::collections::BTreeMap;

use crate::error::{Error, Result};
use crate::mcp::types::{MapChild, NodeKind};
use crate::store::Config;

/// What a `node` argument names.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) enum Node {
    /// `''`: the whole root.
    Root,
    /// A host or an organisation: a leading run of segments that at least one
    /// configured repository id continues, and that is not a repository id itself.
    Group(String),
    /// A repository (`dir` empty) or a directory inside one. Whether the directory
    /// exists is for the tree to say.
    Repo { repo: String, dir: String },
}

impl Node {
    /// Reads a `node` argument against the configured repository ids.
    ///
    /// Slashes at either end are dropped. The repository is the longest configured id
    /// that is the node or that the node continues after a `/` (the rule contract 4.3
    /// gives for anchors), and the rest is the directory. `not_found` when no id
    /// starts the node and the node starts no id.
    pub(super) fn parse(config: &Config, raw: &str) -> Result<Node> {
        let node = raw.trim_matches('/');
        if node.is_empty() {
            return Ok(Node::Root);
        }
        let repo = config
            .repos
            .iter()
            .map(|r| r.id.as_str())
            .filter(|id| below(node, id).is_some())
            .max_by_key(|id| id.len());
        if let Some(repo) = repo {
            return Ok(Node::Repo {
                repo: repo.to_string(),
                dir: below(node, repo).unwrap_or_default().to_string(),
            });
        }
        if config
            .repos
            .iter()
            .any(|r| below(&r.id, node).is_some_and(|rest| !rest.is_empty()))
        {
            return Ok(Node::Group(node.to_string()));
        }
        Err(Error::not_found(format!(
            "no such node: {:?} is not a host, an organisation, a configured repository \
             or a path inside one",
            shown(node)
        )))
    }

    /// The node as the response names it: without slashes at either end.
    pub(super) fn name(&self) -> String {
        match self {
            Node::Root => String::new(),
            Node::Group(prefix) => prefix.clone(),
            Node::Repo { repo, dir } => join(repo, dir),
        }
    }
}

/// What follows `prefix` in `path` when `path` is `prefix` (the empty string) or
/// continues it after a `/`; `None` otherwise. An empty prefix is above everything.
fn below<'a>(path: &'a str, prefix: &str) -> Option<&'a str> {
    if prefix.is_empty() {
        return Some(path);
    }
    let rest = path.strip_prefix(prefix)?;
    if rest.is_empty() {
        Some(rest)
    } else {
        rest.strip_prefix('/')
    }
}

/// A caller's text as an error message repeats it: whole when short, else its start.
pub(super) fn shown(text: &str) -> &str {
    const MOST: usize = 200;
    if text.len() <= MOST {
        return text;
    }
    let mut end = MOST;
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

/// `a/b`, or the one that is not empty.
pub(super) fn join(a: &str, b: &str) -> String {
    match (a.is_empty(), b.is_empty()) {
        (_, true) => a.to_string(),
        (true, false) => b.to_string(),
        (false, false) => format!("{a}/{b}"),
    }
}

/// The configured repository ids strictly below `prefix` (all of them for the root),
/// in ascending order.
pub(super) fn repos_under(config: &Config, prefix: &str) -> Vec<String> {
    let mut ids: Vec<String> = config
        .repos
        .iter()
        .filter(|r| below(&r.id, prefix).is_some_and(|rest| !rest.is_empty()))
        .map(|r| r.id.clone())
        .collect();
    ids.sort_unstable();
    ids.dedup();
    ids
}

/// The children of the root (`prefix` empty) or of a group, in node order.
///
/// `totals` holds the files and bytes of every repository below `prefix`. Each
/// repository is counted once: under the node one segment below `prefix` that leads to
/// it, which is a `group` child, or as a `repo` child of its own when that node is
/// itself a repository id. The second case covers a repository whose id continues
/// another's (`acme/tools` beside `acme/tools/lint`): the node `acme/tools` names the
/// repository, so the one below it could not be reached through it and is listed here.
pub(super) fn group_children(
    config: &Config,
    prefix: &str,
    totals: &BTreeMap<String, (u64, u64)>,
) -> Vec<MapChild> {
    let mut children: BTreeMap<String, MapChild> = BTreeMap::new();
    for (id, (files, bytes)) in totals {
        let Some(rest) = below(id, prefix).filter(|rest| !rest.is_empty()) else {
            continue;
        };
        let segment = rest.split('/').next().unwrap_or(rest);
        let step = join(prefix, segment);
        let (node, kind) = if config.repo(&step).is_some() {
            (id.clone(), NodeKind::Repo)
        } else {
            (step, NodeKind::Group)
        };
        let child = children.entry(node.clone()).or_insert(MapChild {
            node,
            kind,
            files: 0,
            bytes: 0,
        });
        child.files += files;
        child.bytes += bytes;
    }
    children.into_values().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(ids: &[&str]) -> Config {
        let mut text = String::from("schema = 2\norganisation = \"alex\"\n");
        for id in ids {
            text.push_str(&format!(
                "[[repo]]\nurl = \"https://{id}.git\"\nid = \"{id}\"\n"
            ));
        }
        Config::parse(&text).unwrap()
    }

    fn repo(repo: &str, dir: &str) -> Node {
        Node::Repo {
            repo: repo.into(),
            dir: dir.into(),
        }
    }

    #[test]
    fn a_node_is_the_root_a_group_a_repository_or_a_path_in_one() {
        let cfg = config(&[
            "github.com/acme/payments",
            "github.com/acme/web",
            "gitlab.example/team/sub/tool",
            "local",
        ]);
        let parse = |raw: &str| Node::parse(&cfg, raw);
        for root in ["", "/", "//"] {
            assert_eq!(parse(root).unwrap(), Node::Root, "{root:?}");
        }
        assert_eq!(
            parse("github.com").unwrap(),
            Node::Group("github.com".into())
        );
        assert_eq!(
            parse("/github.com/acme/").unwrap(),
            Node::Group("github.com/acme".into())
        );
        assert_eq!(
            parse("gitlab.example/team/sub").unwrap(),
            Node::Group("gitlab.example/team/sub".into())
        );
        assert_eq!(
            parse("github.com/acme/payments").unwrap(),
            repo("github.com/acme/payments", "")
        );
        assert_eq!(
            parse("github.com/acme/payments/").unwrap(),
            repo("github.com/acme/payments", "")
        );
        assert_eq!(
            parse("github.com/acme/payments/src/api").unwrap(),
            repo("github.com/acme/payments", "src/api")
        );
        // An id of one segment is a repository at the top.
        assert_eq!(parse("local").unwrap(), repo("local", ""));
        assert_eq!(parse("local/docs").unwrap(), repo("local", "docs"));
        // Segments are whole: a prefix of a segment names nothing.
        for unknown in [
            "github.com/ac",
            "github",
            "github.com/acme/pay",
            "github.com/other",
            "loc",
            "payments",
            "acme/payments",
        ] {
            let err = parse(unknown).unwrap_err();
            assert_eq!(err.code(), "not_found", "{unknown:?}");
            assert!(err.to_string().contains(unknown), "{err}");
        }
        // The name of a node has no slash at either end.
        assert_eq!(parse("/").unwrap().name(), "");
        assert_eq!(parse("/github.com/").unwrap().name(), "github.com");
        assert_eq!(
            parse("github.com/acme/web/src/").unwrap().name(),
            "github.com/acme/web/src"
        );
    }

    #[test]
    fn the_longest_repository_id_wins() {
        let cfg = config(&["example.test/acme/tools", "example.test/acme/tools/lint"]);
        let parse = |raw: &str| Node::parse(&cfg, raw).unwrap();
        assert_eq!(
            parse("example.test/acme/tools"),
            repo("example.test/acme/tools", "")
        );
        assert_eq!(
            parse("example.test/acme/tools/src"),
            repo("example.test/acme/tools", "src")
        );
        assert_eq!(
            parse("example.test/acme/tools/lint"),
            repo("example.test/acme/tools/lint", "")
        );
        assert_eq!(
            parse("example.test/acme/tools/lint/src/rules"),
            repo("example.test/acme/tools/lint", "src/rules")
        );
        // `lint-rules` only shares characters with `lint`.
        assert_eq!(
            parse("example.test/acme/tools/lint-rules"),
            repo("example.test/acme/tools", "lint-rules")
        );
        assert_eq!(
            parse("example.test/acme"),
            Node::Group("example.test/acme".into())
        );
    }

    fn listed(cfg: &Config, prefix: &str) -> Vec<(String, &'static str, u64, u64)> {
        let totals: BTreeMap<String, (u64, u64)> = repos_under(cfg, prefix)
            .into_iter()
            .enumerate()
            .map(|(i, id)| (id, (1 + i as u64, 100 * (1 + i as u64))))
            .collect();
        group_children(cfg, prefix, &totals)
            .into_iter()
            .map(|c| (c.node, c.kind.as_str(), c.files, c.bytes))
            .collect()
    }

    #[test]
    fn groups_add_up_the_repositories_below_them() {
        let cfg = config(&[
            "local",
            "github.com/acme/web",
            "github.com/acme/payments",
            "github.com/zeta/tool",
            "gitlab.example/team/sub/tool",
        ]);
        assert_eq!(
            repos_under(&cfg, ""),
            [
                "github.com/acme/payments",
                "github.com/acme/web",
                "github.com/zeta/tool",
                "gitlab.example/team/sub/tool",
                "local"
            ]
        );
        assert_eq!(
            repos_under(&cfg, "github.com/acme"),
            ["github.com/acme/payments", "github.com/acme/web"]
        );
        assert!(repos_under(&cfg, "github.com/acme/web").is_empty());
        assert!(repos_under(&cfg, "github.com/ac").is_empty());

        let at = |node: &str, kind: &'static str, files: u64, bytes: u64| {
            (node.to_string(), kind, files, bytes)
        };
        // Totals are 1, 2, 3, 4, 5 files in id order.
        assert_eq!(
            listed(&cfg, ""),
            [
                at("github.com", "group", 6, 600),
                at("gitlab.example", "group", 4, 400),
                at("local", "repo", 5, 500)
            ]
        );
        assert_eq!(
            listed(&cfg, "github.com"),
            [
                at("github.com/acme", "group", 3, 300),
                at("github.com/zeta", "group", 3, 300)
            ]
        );
        assert_eq!(
            listed(&cfg, "github.com/acme"),
            [
                at("github.com/acme/payments", "repo", 1, 100),
                at("github.com/acme/web", "repo", 2, 200)
            ]
        );
        assert_eq!(
            listed(&cfg, "gitlab.example/team"),
            [at("gitlab.example/team/sub", "group", 1, 100)]
        );
    }

    #[test]
    fn a_repository_below_another_is_listed_beside_it() {
        let cfg = config(&[
            "example.test/acme/tools/lint/extra",
            "example.test/acme/tools",
            "example.test/acme/tools/lint",
            "example.test/acme/web",
        ]);
        let at = |node: &str, kind: &'static str, files: u64| {
            (node.to_string(), kind, files, files * 100)
        };
        assert_eq!(
            listed(&cfg, "example.test/acme"),
            [
                at("example.test/acme/tools", "repo", 1),
                at("example.test/acme/tools/lint", "repo", 2),
                at("example.test/acme/tools/lint/extra", "repo", 3),
                at("example.test/acme/web", "repo", 4)
            ]
        );
        assert_eq!(listed(&cfg, ""), [at("example.test", "group", 10)]);
    }

    #[test]
    fn an_error_repeats_at_most_the_start_of_a_long_node() {
        let cfg = config(&["github.com/acme/payments"]);
        let long = "é".repeat(5000);
        let err = Node::parse(&cfg, &long).unwrap_err();
        assert_eq!(err.code(), "not_found");
        assert!(err.to_string().len() < 500, "{}", err.to_string().len());
        assert_eq!(shown("short"), "short");
        assert_eq!(shown(&"x".repeat(200)).len(), 200);
        assert_eq!(shown(&"x".repeat(201)).len(), 200);
        // Cut at a character, never inside one.
        assert_eq!(shown(&format!("x{long}")).len(), 199);
    }

    #[test]
    fn joining() {
        assert_eq!(join("", ""), "");
        assert_eq!(join("a", ""), "a");
        assert_eq!(join("", "b"), "b");
        assert_eq!(join("a/b", "c"), "a/b/c");
        assert_eq!(below("a/b", "a"), Some("b"));
        assert_eq!(below("a", "a"), Some(""));
        assert_eq!(below("ab", "a"), None);
        assert_eq!(below("a/b", ""), Some("a/b"));
    }
}
