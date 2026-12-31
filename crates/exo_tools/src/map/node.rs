//! What a `node` argument names, and the children of the nodes above the repositories.

use std::collections::BTreeMap;

use exo_config::Config;

use crate::err::{Result, not_found};

/// What a `node` names.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Node {
    Root,
    /// A leading run of whole segments of at least one repository id.
    Group(String),
    /// A repository, and a directory inside it (`""` for the repository itself).
    Repo {
        repo: String,
        dir: String,
    },
}

impl Node {
    /// Reads a `node` argument. Slashes at either end are ignored.
    pub fn parse(config: &Config, raw: &str) -> Result<Node> {
        let node = raw.trim_matches('/');
        if node.is_empty() {
            return Ok(Node::Root);
        }
        // The longest repository id the node is or continues; the last of equals, as
        // `max_by_key` picks.
        let mut repo: Option<&str> = None;
        for r in &config.repos {
            if below(node, &r.id).is_none() {
                continue;
            }
            let longer = match repo {
                Some(best) => r.id.len() >= best.len(),
                None => true,
            };
            if longer {
                repo = Some(r.id.as_str());
            }
        }
        if let Some(repo) = repo {
            let dir = below(node, repo).unwrap_or_default();
            return Ok(Node::Repo {
                repo: repo.to_string(),
                dir: dir.to_string(),
            });
        }
        for r in &config.repos {
            if let Some(rest) = below(&r.id, node) {
                if !rest.is_empty() {
                    return Ok(Node::Group(node.to_string()));
                }
            }
        }
        Err(not_found(&format!(
            "no such node: {:?} is not a host, an organisation, a configured repository or a path inside one",
            shown(node)
        )))
    }

    /// The node as the response writes it.
    pub fn name(&self) -> String {
        match self {
            Node::Root => String::new(),
            Node::Group(prefix) => prefix.clone(),
            Node::Repo { repo, dir } => join(repo, dir),
        }
    }
}

/// What follows `prefix` in `path` when `path` is `prefix` or continues it after a `/`:
/// `""` when they are equal. An empty prefix is above everything.
fn below<'a>(path: &'a str, prefix: &str) -> Option<&'a str> {
    if prefix.is_empty() {
        return Some(path);
    }
    let rest = match path.strip_prefix(prefix) {
        Some(rest) => rest,
        None => return None,
    };
    if rest.is_empty() {
        Some(rest)
    } else {
        rest.strip_prefix('/')
    }
}

/// A caller's text as an error message quotes it: at most 200 bytes of it.
pub fn shown(text: &str) -> &str {
    const MOST: usize = 200;
    if text.len() <= MOST {
        return text;
    }
    let mut end = MOST;
    while end > 0 && !text.is_char_boundary(end) {
        end -= 1;
    }
    match text.get(..end) {
        Some(head) => head,
        None => text,
    }
}

/// `a/b`, or the one that is not empty.
pub fn join(a: &str, b: &str) -> String {
    match (a.is_empty(), b.is_empty()) {
        (_, true) => a.to_string(),
        (true, false) => b.to_string(),
        (false, false) => format!("{a}/{b}"),
    }
}

/// The configured repositories strictly below `prefix` (`""` for all), by id.
pub fn repos_under(config: &Config, prefix: &str) -> Vec<String> {
    let mut ids: Vec<String> = Vec::new();
    for r in &config.repos {
        if let Some(rest) = below(&r.id, prefix) {
            if !rest.is_empty() {
                ids.push(r.id.clone());
            }
        }
    }
    ids.sort_unstable();
    ids.dedup();
    ids
}

/// The children of the root or of a group, by node: (node, kind, files, bytes).
/// `totals` gives the files and bytes of each repository under `prefix`.
pub fn group_children(
    config: &Config,
    prefix: &str,
    totals: &BTreeMap<String, (u64, u64)>,
) -> Vec<(String, &'static str, u64, u64)> {
    let mut children: BTreeMap<String, (&'static str, u64, u64)> = BTreeMap::new();
    for (id, (files, bytes)) in totals {
        let rest = match below(id, prefix) {
            Some(rest) => rest,
            None => continue,
        };
        if rest.is_empty() {
            continue;
        }
        let segment = match rest.split('/').next() {
            Some(segment) => segment,
            None => rest,
        };
        let step = join(prefix, segment);
        let (node, kind) = if config.repo(&step).is_some() {
            (id.clone(), "repo")
        } else {
            (step, "group")
        };
        let child = children.entry(node).or_insert((kind, 0, 0));
        child.1 = child.1.saturating_add(*files);
        child.2 = child.2.saturating_add(*bytes);
    }
    let mut out = Vec::with_capacity(children.len());
    for (node, (kind, files, bytes)) in children {
        out.push((node, kind, files, bytes));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_prefix_ends_at_a_segment() {
        assert_eq!(below("a/b/c", "a/b"), Some("c"));
        assert_eq!(below("a/b", "a/b"), Some(""));
        assert_eq!(below("a/bc", "a/b"), None);
        assert_eq!(below("a", ""), Some("a"));
        assert_eq!(join("a", ""), "a");
        assert_eq!(join("", "b"), "b");
        assert_eq!(join("a", "b"), "a/b");
    }

    #[test]
    fn a_long_text_is_shown_cut_at_a_character() {
        let long = "é".repeat(150);
        assert_eq!(shown(&long).len(), 200);
        assert_eq!(shown("short"), "short");
        let odd = format!("x{long}");
        assert_eq!(shown(&odd).len(), 199);
    }
}
