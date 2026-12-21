//! The connectivity check `git fetch` makes before it moves refs: every object the new
//! refs reach must be in the mirror. Only the new pack's objects are walked: an object
//! the mirror had before was connected then.

use crate::{Error, Result};
use exo_git::{Kind, MODE_GITLINK, Oid, Repo, parse_commit, parse_tag, parse_tree};
use exo_pack::Indexed;
use std::collections::HashSet;

/// Checks that `wants` and everything they reach through the new pack `indexed` are in
/// the mirror. Submodule commits (gitlinks) are not followed, as git does not.
pub fn check(repo: &mut Repo, indexed: &Indexed, wants: &[Oid]) -> Result<()> {
    let mut seen: HashSet<Oid> = HashSet::new();
    let mut stack: Vec<Oid> = wants.to_vec();
    while let Some(id) = stack.pop() {
        if indexed.find(&id).is_none() {
            // Not new: it must be in the mirror already.
            if !repo.odb().contains(&id).map_err(Error::Git)? {
                return Err(missing(&id));
            }
            continue;
        }
        if !seen.insert(id) {
            continue;
        }
        let (kind, data) = repo.read_object(&id).map_err(Error::Git)?;
        match kind {
            Kind::Commit => {
                let commit = parse_commit(&data).map_err(Error::Git)?;
                stack.push(commit.tree);
                for parent in commit.parents {
                    stack.push(parent);
                }
            }
            Kind::Tree => {
                for entry in parse_tree(&data, exo_git::HashKind::Sha1).map_err(Error::Git)? {
                    if entry.mode == MODE_GITLINK {
                        continue;
                    }
                    if entry.is_tree() {
                        stack.push(entry.oid);
                    } else if indexed.find(&entry.oid).is_none()
                        && !repo.odb().contains(&entry.oid).map_err(Error::Git)?
                    {
                        return Err(missing(&entry.oid));
                    }
                }
            }
            Kind::Tag => {
                let tag = parse_tag(&data).map_err(Error::Git)?;
                stack.push(tag.target);
            }
            Kind::Blob => {}
        }
    }
    Ok(())
}

fn missing(id: &Oid) -> Error {
    Error::Refused(format!(
        "the remote's pack leaves out {}, which its refs reach",
        id.to_hex()
    ))
}
