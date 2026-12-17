//! `.mailmap` and `CODEOWNERS`: who a commit email is, and who owns a path.
//!
//! Both parsers are written here by hand (gix's `mailmap` feature is off) and are pure
//! functions of the file's text. [`derive_identity_and_owners`] stores what they find in
//! the catalog; the history queries read `.mailmap` straight from the mirror with the
//! same parser, because they have no catalog handle.

use std::collections::BTreeMap;

use rusqlite::Connection;

use crate::error::Result;
use crate::git::Mirror;
use crate::mcp::types::OwnerRule;
use crate::store::{Head, RepoView};
use crate::util::Oid;

/// A `.mailmap` or `CODEOWNERS` file larger than this is not read.
const SMALL_FILE_MAX_BYTES: u64 = 4 * 1024 * 1024;

/// Where `CODEOWNERS` is looked for, in the order GitHub uses. The first one found wins.
const CODEOWNERS_PATHS: [&str; 3] = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"];

/// What a mailmap line maps a commit identity to. `None` leaves that part as the commit
/// wrote it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Target {
    name: Option<String>,
    email: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Entry {
    /// The commit email as the file wrote it.
    written: String,
    /// For any commit name: forms 1 to 3.
    general: Option<Target>,
    /// For one commit name, lowercased: form 4.
    by_name: BTreeMap<String, Target>,
}

/// A parsed `.mailmap`. The four line forms are git's:
///
/// ```text
/// Proper Name <commit@email>                                 1: name for an email
/// <proper@email> <commit@email>                              2: email for an email
/// Proper Name <proper@email> <commit@email>                  3: both, for an email
/// Proper Name <proper@email> Commit Name <commit@email>      4: both, for a name and an email
/// ```
///
/// Names and emails are matched without regard to case. A later line for the same
/// commit identity replaces the parts it states and keeps the others, as in git.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Mailmap {
    by_email: BTreeMap<String, Entry>,
}

/// The first `<...>` of `text`: what is before it, what is inside it, and what follows.
fn split_angle(text: &str) -> Option<(&str, &str, &str)> {
    let open = text.find('<')?;
    let close = open + text[open..].find('>')?;
    Some((&text[..open], &text[open + 1..close], &text[close + 1..]))
}

fn some(text: &str) -> Option<String> {
    let text = text.trim();
    (!text.is_empty()).then(|| text.to_string())
}

impl Mailmap {
    pub(crate) fn parse(text: &str) -> Mailmap {
        let mut map = Mailmap::default();
        for line in text.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let Some((name1, email1, rest)) = split_angle(line) else {
                continue;
            };
            let (name1, email1) = (some(name1), email1.trim());
            let (target, commit_name, commit_email) = match split_angle(rest) {
                // Forms 2, 3 and 4.
                Some((name2, email2, _)) => (
                    Target {
                        name: name1,
                        email: some(email1),
                    },
                    some(name2),
                    email2.trim(),
                ),
                // Form 1.
                None => (
                    Target {
                        name: name1,
                        email: None,
                    },
                    None,
                    email1,
                ),
            };
            if commit_email.is_empty() || (target.name.is_none() && target.email.is_none()) {
                continue;
            }
            let entry = map.by_email.entry(commit_email.to_lowercase()).or_default();
            entry.written = commit_email.to_string();
            let slot = match commit_name {
                Some(name) => entry.by_name.entry(name.to_lowercase()).or_default(),
                None => entry.general.get_or_insert_with(Target::default),
            };
            if target.name.is_some() {
                slot.name = target.name;
            }
            if target.email.is_some() {
                slot.email = target.email;
            }
        }
        map
    }

    /// The person a commit's author or committer is: a line for this name and email
    /// first, then a line for the email alone, else the identity as the commit wrote it.
    pub(crate) fn resolve(&self, name: &str, email: &str) -> (String, String) {
        let target = self.by_email.get(&email.to_lowercase()).and_then(|entry| {
            entry
                .by_name
                .get(&name.to_lowercase())
                .or(entry.general.as_ref())
        });
        match target {
            Some(target) => (
                target.name.clone().unwrap_or_else(|| name.to_string()),
                target.email.clone().unwrap_or_else(|| email.to_string()),
            ),
            None => (name.to_string(), email.to_string()),
        }
    }

    /// The `identity` rows: `(email, canonical_name, canonical_email)`, sorted by email,
    /// which is lowercased.
    ///
    /// The table is keyed by email alone, so it holds less than the file can say:
    /// - a line that gives no name (form 2) has canonical name `''`: the commit's own
    ///   name stands;
    /// - a line that gives no email (form 1) has the commit email as canonical email;
    /// - lines for one name and email (form 4) give a row only when the email has no
    ///   line of its own and every such line agrees. An email two people share has no
    ///   row: the table cannot say which of them a commit is.
    pub(crate) fn identities(&self) -> Vec<(String, String, String)> {
        let mut rows = Vec::new();
        for (email, entry) in &self.by_email {
            let target = match &entry.general {
                Some(general) => general,
                None => {
                    let mut targets = entry.by_name.values();
                    match targets.next() {
                        Some(first) if targets.all(|t| t == first) => first,
                        _ => continue,
                    }
                }
            };
            rows.push((
                email.clone(),
                target.name.clone().unwrap_or_default(),
                target
                    .email
                    .clone()
                    .unwrap_or_else(|| entry.written.clone()),
            ));
        }
        rows
    }
}

/// One rule line of a `CODEOWNERS` file.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct OwnerLine {
    /// 1-based line number in the file.
    pub line: u32,
    /// As written, including a backslash before an escaped space.
    pub pattern: String,
    /// As written, without repeats. Empty when the line names none, which in
    /// `CODEOWNERS` takes the owners away from what the pattern matches.
    pub owners: Vec<String>,
}

/// Splits a line at whitespace, keeping `\ ` inside a word.
fn codeowners_words(line: &str) -> Vec<String> {
    let mut words = Vec::new();
    let mut current = String::new();
    let mut chars = line.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '\\' && chars.peek().is_some_and(|next| next.is_whitespace()) {
            current.push(c);
            current.extend(chars.next());
        } else if c.is_whitespace() {
            if !current.is_empty() {
                words.push(std::mem::take(&mut current));
            }
        } else {
            current.push(c);
        }
    }
    if !current.is_empty() {
        words.push(current);
    }
    words
}

/// The rule lines of a `CODEOWNERS` file, in file order. Comments (a `#` at the start
/// of a line or of a word) and blank lines are skipped, and so are GitLab's section
/// headers (`[Section]`, `^[Section]`), which are not patterns.
pub(crate) fn parse_codeowners(text: &str) -> Vec<OwnerLine> {
    let mut out = Vec::new();
    for (index, line) in text.lines().enumerate() {
        let mut words = codeowners_words(line);
        if let Some(comment) = words.iter().position(|w| w.starts_with('#')) {
            words.truncate(comment);
        }
        let Some(pattern) = words.first().cloned() else {
            continue;
        };
        if (pattern.starts_with('[') || pattern.starts_with("^[")) && line.contains(']') {
            continue;
        }
        let mut owners: Vec<String> = Vec::new();
        for owner in &words[1..] {
            if !owners.contains(owner) {
                owners.push(owner.clone());
            }
        }
        out.push(OwnerLine {
            line: index as u32 + 1,
            pattern,
            owners,
        });
    }
    out
}

/// The text of a small regular file at `commit`, or `None` when it is absent, a
/// symbolic link, too large or unreadable.
fn small_file(mirror: &Mirror, commit: &Oid, path: &str) -> Result<Option<String>> {
    let Some(entry) = mirror.entry_at(commit, path)? else {
        return Ok(None);
    };
    // 0120000: the blob of a symbolic link holds its target, not a file.
    if entry.mode & 0o170000 == 0o120000 {
        return Ok(None);
    }
    match mirror.blob_size(&entry.oid) {
        Ok(size) if size <= SMALL_FILE_MAX_BYTES => {}
        _ => return Ok(None),
    }
    Ok(mirror
        .blob(&entry.oid)
        .ok()
        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned()))
}

/// The `.mailmap` at the root of `commit`'s tree; empty when there is none.
pub(crate) fn load_mailmap(mirror: &Mirror, commit: &Oid) -> Result<Mailmap> {
    Ok(small_file(mirror, commit, ".mailmap")?
        .map(|text| Mailmap::parse(&text))
        .unwrap_or_default())
}

/// The rule lines of the repository's `CODEOWNERS` at `commit`; empty when there is none.
pub(crate) fn load_codeowners(mirror: &Mirror, commit: &Oid) -> Result<Vec<OwnerLine>> {
    for path in CODEOWNERS_PATHS {
        if let Some(text) = small_file(mirror, commit, path)? {
            return Ok(parse_codeowners(&text));
        }
    }
    Ok(Vec::new())
}

/// See [`crate::history::owners`].
pub(crate) fn owners(view: &RepoView, head: &Head) -> Result<Vec<OwnerRule>> {
    Ok(load_codeowners(&view.mirror, &head.commit)?
        .into_iter()
        .map(|rule| OwnerRule {
            pattern: rule.pattern,
            owners: rule.owners,
        })
        .collect())
}

/// See [`crate::history::derive_identity_and_owners`].
pub(crate) fn derive_identity_and_owners(
    catalog: &Connection,
    repo_row: i64,
    view: &RepoView,
) -> Result<()> {
    catalog.execute("DELETE FROM identity WHERE repo_id = ?1", [repo_row])?;
    catalog.execute("DELETE FROM owner WHERE repo_id = ?1", [repo_row])?;
    let head = view.default_head().commit;

    let mailmap = load_mailmap(&view.mirror, &head)?;
    let mut insert = catalog.prepare(
        "INSERT INTO identity (repo_id, email, canonical_name, canonical_email)
         VALUES (?1, ?2, ?3, ?4)",
    )?;
    for (email, name, canonical_email) in mailmap.identities() {
        insert.execute((repo_row, email, name, canonical_email))?;
    }

    let mut insert = catalog
        .prepare("INSERT INTO owner (repo_id, ord, pattern, owner) VALUES (?1, ?2, ?3, ?4)")?;
    for rule in load_codeowners(&view.mirror, &head)? {
        if rule.owners.is_empty() {
            // The table has no row without an owner; `''` records a line that names none.
            insert.execute((repo_row, rule.line, &rule.pattern, ""))?;
        }
        for owner in &rule.owners {
            insert.execute((repo_row, rule.line, &rule.pattern, owner))?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_four_mailmap_forms() {
        let map = Mailmap::parse(
            "# comment\n\
             \n\
             Proper One <one@example.test>\n\
             <two.new@example.test> <two.old@example.test>\n\
             Proper Three <three.new@example.test> <three.old@example.test>\n\
             Proper Four <four.new@example.test> Commit Four <shared@example.test>\n\
             Proper Five <five.new@example.test> Commit Five <shared@example.test>\n",
        );
        // 1: the name changes, the email stays.
        assert_eq!(
            map.resolve("whatever", "one@example.test"),
            ("Proper One".into(), "one@example.test".into())
        );
        // 2: the email changes, the name stays.
        assert_eq!(
            map.resolve("Two", "two.old@example.test"),
            ("Two".into(), "two.new@example.test".into())
        );
        // 3: both change, whatever the commit name was.
        assert_eq!(
            map.resolve("x", "THREE.OLD@example.test"),
            ("Proper Three".into(), "three.new@example.test".into())
        );
        // 4: both change, only for that commit name.
        assert_eq!(
            map.resolve("commit four", "shared@example.test"),
            ("Proper Four".into(), "four.new@example.test".into())
        );
        assert_eq!(
            map.resolve("Commit Five", "shared@example.test"),
            ("Proper Five".into(), "five.new@example.test".into())
        );
        assert_eq!(
            map.resolve("Someone Else", "shared@example.test"),
            ("Someone Else".into(), "shared@example.test".into())
        );
        // Not in the file at all.
        assert_eq!(
            map.resolve("Ada", "ada@example.test"),
            ("Ada".into(), "ada@example.test".into())
        );
        assert_eq!(Mailmap::parse(""), Mailmap::default());
    }

    #[test]
    fn identity_rows_say_what_the_table_can_hold() {
        let map = Mailmap::parse(
            "Proper One <One@Example.test>\n\
             <two.new@example.test> <two.old@example.test>\n\
             Proper Three <three.new@example.test> <three.old@example.test>\n\
             Proper Four <four.new@example.test> Commit Four <shared@example.test>\n\
             Proper Five <five.new@example.test> Commit Five <shared@example.test>\n\
             Proper Six <six.new@example.test> Six A <six.old@example.test>\n\
             Proper Six <six.new@example.test> Six B <six.old@example.test>\n",
        );
        assert_eq!(
            map.identities(),
            [
                (
                    "one@example.test".to_string(),
                    "Proper One".to_string(),
                    "One@Example.test".to_string()
                ),
                (
                    "six.old@example.test".into(),
                    "Proper Six".into(),
                    "six.new@example.test".into()
                ),
                (
                    "three.old@example.test".into(),
                    "Proper Three".into(),
                    "three.new@example.test".into()
                ),
                (
                    "two.old@example.test".into(),
                    String::new(),
                    "two.new@example.test".into()
                ),
            ],
            "the email two people share has no row"
        );
    }

    #[test]
    fn later_mailmap_lines_replace_what_they_state() {
        let map = Mailmap::parse(
            "First Name <a@example.test>\n\
             <canonical@example.test> <a@example.test>\n\
             Second Name <a@example.test>\n",
        );
        assert_eq!(
            map.resolve("x", "a@example.test"),
            ("Second Name".into(), "canonical@example.test".into())
        );
    }

    #[test]
    fn malformed_mailmap_lines_are_skipped() {
        let map = Mailmap::parse(
            "no brackets at all\n<>\n<only@example.test>\nName <>\n<a@example.test> <>\n>< <\n\
             Good <good@example.test>\r\n   # indented comment\n",
        );
        assert_eq!(map.identities().len(), 1);
        assert_eq!(
            map.resolve("g", "good@example.test").0,
            "Good",
            "a CRLF line still parses"
        );
    }

    #[test]
    fn codeowners_lines() {
        let rules = parse_codeowners(
            "# Owners\n\
             *       @acme/pricing\n\
             \n\
             /proto/ @acme/platform grace@example.test @acme/platform # inline comment\n\
             docs/a\\ file.md @ada\n\
             /vendor/\n\
             [Section name] @default\n\
             ^[Optional]\n\
             \t#indented comment\n\
             *.rs @rustaceans#not-a-comment\n",
        );
        let got: Vec<(u32, &str, Vec<&str>)> = rules
            .iter()
            .map(|r| {
                (
                    r.line,
                    r.pattern.as_str(),
                    r.owners.iter().map(String::as_str).collect(),
                )
            })
            .collect();
        assert_eq!(
            got,
            [
                (2, "*", vec!["@acme/pricing"]),
                (4, "/proto/", vec!["@acme/platform", "grace@example.test"]),
                (5, "docs/a\\ file.md", vec!["@ada"]),
                (6, "/vendor/", vec![]),
                (10, "*.rs", vec!["@rustaceans#not-a-comment"]),
            ]
        );
        assert!(parse_codeowners("").is_empty());
        assert!(
            parse_codeowners("\\\n\\ \n").len() <= 2,
            "a lone backslash does not panic"
        );
    }

    /// `owners` reads the file at the head it is asked about, which the catalog's
    /// `owner` table (the default head only) cannot answer for a second ref.
    #[test]
    fn owners_of_a_head_come_from_its_own_tree() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{Catalog, SyncOptions, sync_all};

        const ID: &str = "example.test/acme/payments";
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("src/a.rs", "fn a() {}\n");
        repo.write(
            ".github/CODEOWNERS",
            "# Owners\n*       @acme/payments\n/docs/  @acme/writers ada@example.test\n/vendor/\n",
        );
        repo.commit("Add the owners");
        repo.branch("release");
        repo.checkout("release");
        repo.remove(".github/CODEOWNERS");
        // The second place the file is looked for.
        repo.write("CODEOWNERS", "*.rs @acme/release\n");
        repo.commit("Owners of the release branch");
        repo.branch("bare");
        repo.checkout("bare");
        repo.remove("CODEOWNERS");
        repo.commit("No owners at all");
        repo.checkout("main");
        let config = format!(
            "schema = 2\norganisation = \"alex\"\n[[repo]]\nurl = {:?}\nid = {ID:?}\nrefs = [\"HEAD\", \"release\", \"bare\"]\n",
            repo.url()
        );
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let view = RepoView::open(&t.root, ID).unwrap();
        let rules = |name: &str| -> Vec<(String, Vec<String>)> {
            owners(&view, view.head(Some(name)).unwrap())
                .unwrap()
                .into_iter()
                .map(|rule| (rule.pattern, rule.owners))
                .collect()
        };
        let rule = |pattern: &str, owners: &[&str]| {
            (
                pattern.to_string(),
                owners.iter().map(|o| o.to_string()).collect::<Vec<_>>(),
            )
        };
        // File order; a rule without owners keeps its place, with none.
        assert_eq!(
            rules("main"),
            [
                rule("*", &["@acme/payments"]),
                rule("/docs/", &["@acme/writers", "ada@example.test"]),
                rule("/vendor/", &[]),
            ]
        );
        assert_eq!(rules("release"), [rule("*.rs", &["@acme/release"])]);
        assert!(rules("bare").is_empty());

        // For the default head it is what the catalog's table holds.
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let mut stmt = catalog
            .conn
            .prepare("SELECT pattern, owner FROM owner ORDER BY ord, owner")
            .unwrap();
        let stored: Vec<(String, String)> = stmt
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        let flat: Vec<(String, String)> = rules("main")
            .into_iter()
            .flat_map(|(pattern, owners)| {
                if owners.is_empty() {
                    vec![(pattern, String::new())]
                } else {
                    owners
                        .into_iter()
                        .map(|owner| (pattern.clone(), owner))
                        .collect()
                }
            })
            .collect();
        // The table is keyed by line and owner; the order of owners on a line is the
        // file's only in the answer of `owners`.
        let sorted = |mut rows: Vec<(String, String)>| {
            rows.sort();
            rows
        };
        assert_eq!(sorted(stored), sorted(flat));
    }
}
