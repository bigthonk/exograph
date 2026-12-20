//! Revisions: what a person types to name a commit.
//!
//! ```text
//! rev    := base suffix*
//! base   := "@" | full id | ref name | <anything>-g<abbreviation> | abbreviation
//! suffix := "~" [n] | "^" [n] | "^{}" | "^{commit}" | "^{tree}" | "^{tag}"
//!         | "^{blob}" | "^{object}"
//! ```
//!
//! A base is tried in that order: a full-length id names that object; otherwise a ref
//! by git's lookup rules; otherwise `git describe` output; otherwise an abbreviated id
//! of 4 or more hex digits. Reflog forms (`@{1}`, `@{upstream}`), searches (`:/text`,
//! `^{/text}`), paths (`rev:path`) and ranges are `Unsupported`.

use crate::error::{Error, Result};
use crate::id::{Kind, Oid, Prefix};
use crate::repo::Repo;

fn is_hex(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit())
}

/// The number at the start of `s` (0 digits read as `default`) and what follows it.
fn leading_number(s: &str, default: u64) -> Option<(u64, &str)> {
    let mut n: u64 = 0;
    let mut digits = 0usize;
    for b in s.bytes() {
        if !b.is_ascii_digit() {
            break;
        }
        n = n.checked_mul(10)?.checked_add(u64::from(b - b'0'))?;
        digits += 1;
    }
    let rest = s.get(digits..)?;
    if digits == 0 {
        Some((default, rest))
    } else {
        Some((n, rest))
    }
}

impl Repo {
    /// Resolves the base of a revision to an object.
    fn rev_base(&mut self, base: &str) -> Result<Oid> {
        if base == "@" {
            return match self.ref_target("HEAD")? {
                Some(id) => Ok(id),
                None => Err(Error::NotFound("HEAD names no commit yet".to_string())),
            };
        }
        if base.is_empty() {
            return Err(Error::NotFound(
                "an empty revision names nothing".to_string(),
            ));
        }
        if base.len() == self.hash_kind().hex_len() && is_hex(base) {
            let lower = base.to_ascii_lowercase();
            if let Some(id) = Oid::from_hex(&lower) {
                return match self.odb.contains(&id)? {
                    true => Ok(id),
                    false => Err(Error::NotFound(format!("no object {id}"))),
                };
            }
        }
        if let Some((_, id)) = self.find_ref(base)? {
            return Ok(id);
        }
        // `git describe` output: <tag>-<count>-g<abbreviation>.
        if let Some(at) = base.rfind("-g") {
            if let Some(prefix) = base.get(at + 2..).and_then(Prefix::from_hex) {
                return self.find_prefix(&prefix);
            }
        }
        if is_hex(base) {
            if let Some(prefix) = Prefix::from_hex(base) {
                return self.find_prefix(&prefix);
            }
        }
        Err(Error::NotFound(format!("no ref or object named {base}")))
    }

    /// The `n`th parent of the commit `id` leads to; `n == 0` is that commit itself.
    fn nth_parent(&mut self, id: &Oid, n: u64) -> Result<Oid> {
        let commit = self.peel_to_commit(id)?;
        if n == 0 {
            return Ok(commit);
        }
        let parents = self.commit(&commit)?.parents;
        let at = usize::try_from(n - 1).unwrap_or(usize::MAX);
        match parents.get(at) {
            Some(p) => Ok(*p),
            None => Err(Error::NotFound(format!(
                "commit {commit} has no parent {n}"
            ))),
        }
    }

    /// Applies `^{...}`: `what` is the text between the braces.
    fn peel_as(&mut self, id: &Oid, what: &str) -> Result<Oid> {
        match what {
            "" => Ok(self.peel_tags(id)?.0),
            "commit" => self.peel_to_commit(id),
            "tree" => self.peel_to_tree(id),
            "object" => match self.odb.contains(id)? {
                true => Ok(*id),
                false => Err(Error::NotFound(format!("no object {id}"))),
            },
            "tag" | "blob" => {
                let want = if what == "tag" { Kind::Tag } else { Kind::Blob };
                // A tag is taken as it is; a blob may be reached through tags.
                let (end, kind) = if want == Kind::Tag {
                    match self.object_header(id)? {
                        Some((kind, _)) => (*id, kind),
                        None => return Err(Error::NotFound(format!("no object {id}"))),
                    }
                } else {
                    self.peel_tags(id)?
                };
                if kind == want {
                    Ok(end)
                } else {
                    Err(Error::NotFound(format!(
                        "{id} is a {}, not a {what}",
                        kind.name()
                    )))
                }
            }
            _ => Err(Error::Unsupported(format!("revision suffix ^{{{what}}}"))),
        }
    }

    /// Resolves a revision to an object id, by the grammar at the top of this file.
    pub fn rev_parse(&mut self, rev: &str) -> Result<Oid> {
        if rev.contains("@{") || rev.contains("..") || rev.starts_with(':') {
            return Err(Error::Unsupported(format!(
                "revision {rev}: reflog, range and index forms are not read"
            )));
        }
        let base_end = rev
            .bytes()
            .position(|b| b == b'^' || b == b'~')
            .unwrap_or(rev.len());
        let base = rev.get(..base_end).unwrap_or("");
        let mut rest = rev.get(base_end..).unwrap_or("");
        if base.contains(':') {
            return Err(Error::Unsupported(format!(
                "revision {rev}: `rev:path` is not read"
            )));
        }
        let mut id = self.rev_base(base)?;
        let mut steps: u64 = 0;
        while !rest.is_empty() {
            if let Some(after) = rest.strip_prefix("^{") {
                let Some(close) = after.find('}') else {
                    return Err(Error::NotFound(format!(
                        "revision {rev}: `^{{` without `}}`"
                    )));
                };
                id = self.peel_as(&id, after.get(..close).unwrap_or(""))?;
                rest = after.get(close + 1..).unwrap_or("");
            } else if let Some(after) = rest.strip_prefix('^') {
                let Some((n, after)) = leading_number(after, 1) else {
                    return Err(Error::NotFound(format!(
                        "revision {rev}: bad parent number"
                    )));
                };
                id = self.nth_parent(&id, n)?;
                rest = after;
            } else if let Some(after) = rest.strip_prefix('~') {
                let Some((n, after)) = leading_number(after, 1) else {
                    return Err(Error::NotFound(format!(
                        "revision {rev}: bad ancestor number"
                    )));
                };
                steps = steps.saturating_add(n);
                if steps > self.limits.max_rev_steps {
                    return Err(Error::Limit(format!(
                        "revision {rev}: more than {} steps",
                        self.limits.max_rev_steps
                    )));
                }
                id = self.peel_to_commit(&id)?;
                let mut i = 0;
                while i < n {
                    id = self.nth_parent(&id, 1)?;
                    i += 1;
                }
                rest = after;
            } else {
                return Err(Error::NotFound(format!(
                    "revision {rev}: cannot read `{rest}`"
                )));
            }
        }
        Ok(id)
    }

    /// Resolves what a caller typed to a commit, as the reference's `resolve_rev`
    /// does: a full id (of a commit, or of a tag that leads to one), an abbreviated
    /// id of 7 or more hex digits, a ref name, or any other form [`Repo::rev_parse`]
    /// reads; tags are peeled. Fewer than 7 hex digits name a commit only when a ref
    /// has that name.
    pub fn resolve_rev(&mut self, rev: &str) -> Result<Oid> {
        let rev = rev.trim();
        if rev.is_empty() {
            return Err(Error::NotFound(
                "an empty revision names nothing".to_string(),
            ));
        }
        if let Some(id) = Oid::from_hex(rev) {
            return match self.peel_to_commit(&id) {
                Ok(commit) => Ok(commit),
                Err(Error::NotFound(_)) => Err(Error::NotFound(format!("no commit {rev}"))),
                Err(e) => Err(e),
            };
        }
        if rev.len() < 7 && exo_hash::is_lower_hex(rev) && self.resolve_ref(rev).is_err() {
            return Err(Error::NotFound(format!(
                "{rev} is too short for a commit id (7 hex digits or more) and is not a ref"
            )));
        }
        let id = self.rev_parse(rev)?;
        match self.peel_to_commit(&id) {
            Ok(commit) => Ok(commit),
            Err(Error::NotFound(m)) => Err(Error::NotFound(format!(
                "{rev} does not name a commit: {m}"
            ))),
            Err(e) => Err(e),
        }
    }
}
