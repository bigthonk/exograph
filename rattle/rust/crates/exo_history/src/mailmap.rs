//! `.mailmap`: who a commit identity is.
//!
//! Ported from the reference's `src/history/mailmap.rs`. A pure function of the file's
//! text; reading the file from a commit is [`crate::source::load_mailmap`].

/// What a mailmap line maps a commit identity to. `None` leaves that part as the commit
/// wrote it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Target {
    name: Option<String>,
    email: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Entry {
    /// The commit email, lowercased: the key.
    email: String,
    /// The commit email as the file wrote it.
    written: String,
    /// For any commit name: forms 1 to 3.
    general: Option<Target>,
    /// For one commit name, lowercased: form 4. Sorted by name.
    by_name: Vec<(String, Target)>,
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
pub struct Mailmap {
    /// Sorted by `email`.
    entries: Vec<Entry>,
}

/// One `identity` row of the catalog.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Identity {
    /// As written in commits, lowercased.
    pub email: String,
    /// Empty when the file gives no name: the commit's own name stands.
    pub canonical_name: String,
    pub canonical_email: String,
}

/// The first `<...>` of `text`: what is before it, what is inside it, and what follows.
fn split_angle(text: &str) -> Option<(&str, &str, &str)> {
    let open = text.find('<')?;
    let close = open + text.get(open..)?.find('>')?;
    Some((
        text.get(..open)?,
        text.get(open + 1..close)?,
        text.get(close + 1..)?,
    ))
}

fn some(text: &str) -> Option<String> {
    let text = text.trim();
    if text.is_empty() {
        None
    } else {
        Some(String::from(text))
    }
}

fn find_entry(entries: &[Entry], email: &str) -> Result<usize, usize> {
    let mut lo = 0;
    let mut hi = entries.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        match entries[mid].email.as_str().cmp(email) {
            core::cmp::Ordering::Less => lo = mid + 1,
            core::cmp::Ordering::Greater => hi = mid,
            core::cmp::Ordering::Equal => return Ok(mid),
        }
    }
    Err(lo)
}

fn find_name(names: &[(String, Target)], name: &str) -> Result<usize, usize> {
    let mut lo = 0;
    let mut hi = names.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        match names[mid].0.as_str().cmp(name) {
            core::cmp::Ordering::Less => lo = mid + 1,
            core::cmp::Ordering::Greater => hi = mid,
            core::cmp::Ordering::Equal => return Ok(mid),
        }
    }
    Err(lo)
}

fn fill(slot: &mut Target, target: Target) {
    if target.name.is_some() {
        slot.name = target.name;
    }
    if target.email.is_some() {
        slot.email = target.email;
    }
}

impl Mailmap {
    pub fn parse(text: &str) -> Mailmap {
        let mut map = Mailmap::default();
        for line in text.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let (name1, email1, rest) = match split_angle(line) {
                Some(parts) => parts,
                None => continue,
            };
            let name1 = some(name1);
            let email1 = email1.trim();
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
            let key = commit_email.to_lowercase();
            let at = match find_entry(&map.entries, &key) {
                Ok(at) => at,
                Err(at) => {
                    map.entries.insert(
                        at,
                        Entry {
                            email: key,
                            ..Entry::default()
                        },
                    );
                    at
                }
            };
            let entry = &mut map.entries[at];
            entry.written = String::from(commit_email);
            match commit_name {
                Some(name) => {
                    let name = name.to_lowercase();
                    let slot = match find_name(&entry.by_name, &name) {
                        Ok(slot) => slot,
                        Err(slot) => {
                            entry.by_name.insert(slot, (name, Target::default()));
                            slot
                        }
                    };
                    fill(&mut entry.by_name[slot].1, target);
                }
                None => {
                    let mut slot = entry.general.take().unwrap_or_default();
                    fill(&mut slot, target);
                    entry.general = Some(slot);
                }
            }
        }
        map
    }

    /// True when the file maps nothing.
    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// The person a commit's author or committer is: a line for this name and email
    /// first, then a line for the email alone, else the identity as the commit wrote it.
    pub fn resolve(&self, name: &str, email: &str) -> (String, String) {
        let entry = match find_entry(&self.entries, &email.to_lowercase()) {
            Ok(at) => &self.entries[at],
            Err(_) => return (String::from(name), String::from(email)),
        };
        let target = match find_name(&entry.by_name, &name.to_lowercase()) {
            Ok(at) => Some(&entry.by_name[at].1),
            Err(_) => entry.general.as_ref(),
        };
        match target {
            Some(target) => (
                match &target.name {
                    Some(n) => n.clone(),
                    None => String::from(name),
                },
                match &target.email {
                    Some(e) => e.clone(),
                    None => String::from(email),
                },
            ),
            None => (String::from(name), String::from(email)),
        }
    }

    /// The `identity` rows, sorted by email, which is lowercased.
    ///
    /// The table is keyed by email alone, so it holds less than the file can say:
    /// - a line that gives no name (form 2) has canonical name `''`: the commit's own
    ///   name stands;
    /// - a line that gives no email (form 1) has the commit email as canonical email;
    /// - lines for one name and email (form 4) give a row only when the email has no
    ///   line of its own and every such line agrees. An email two people share has no
    ///   row: the table cannot say which of them a commit is.
    pub fn identities(&self) -> Vec<Identity> {
        let mut rows = Vec::new();
        for entry in &self.entries {
            let target = match &entry.general {
                Some(general) => general,
                None => {
                    let first = match entry.by_name.first() {
                        Some((_, first)) => first,
                        None => continue,
                    };
                    let mut agree = true;
                    for (_, other) in &entry.by_name {
                        if other != first {
                            agree = false;
                        }
                    }
                    if !agree {
                        continue;
                    }
                    first
                }
            };
            rows.push(Identity {
                email: entry.email.clone(),
                canonical_name: target.name.clone().unwrap_or_default(),
                canonical_email: match &target.email {
                    Some(e) => e.clone(),
                    None => entry.written.clone(),
                },
            });
        }
        rows
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pair(a: &str, b: &str) -> (String, String) {
        (a.to_string(), b.to_string())
    }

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
            pair("Proper One", "one@example.test")
        );
        // 2: the email changes, the name stays.
        assert_eq!(
            map.resolve("Two", "two.old@example.test"),
            pair("Two", "two.new@example.test")
        );
        // 3: both change, whatever the commit name was.
        assert_eq!(
            map.resolve("x", "THREE.OLD@example.test"),
            pair("Proper Three", "three.new@example.test")
        );
        // 4: both change, only for that commit name.
        assert_eq!(
            map.resolve("commit four", "shared@example.test"),
            pair("Proper Four", "four.new@example.test")
        );
        assert_eq!(
            map.resolve("Commit Five", "shared@example.test"),
            pair("Proper Five", "five.new@example.test")
        );
        assert_eq!(
            map.resolve("Someone Else", "shared@example.test"),
            pair("Someone Else", "shared@example.test")
        );
        // Not in the file at all.
        assert_eq!(
            map.resolve("Ada", "ada@example.test"),
            pair("Ada", "ada@example.test")
        );
        assert_eq!(Mailmap::parse(""), Mailmap::default());
        assert!(Mailmap::parse("").is_empty());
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
        let rows: Vec<(String, String, String)> = map
            .identities()
            .into_iter()
            .map(|r| (r.email, r.canonical_name, r.canonical_email))
            .collect();
        assert_eq!(
            rows,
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
            pair("Second Name", "canonical@example.test")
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
    fn hostile_mailmap_text_does_not_panic() {
        for text in [
            "<",
            ">",
            "<<>>",
            "a <b> c <d> e <f>",
            "\u{e9}<\u{e9}>\u{e9}<\u{e9}>",
            "<a><b",
            "<<a>",
        ] {
            let map = Mailmap::parse(text);
            let _ = map.identities();
            let _ = map.resolve("\u{130}", "\u{130}");
        }
    }
}
