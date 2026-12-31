//! `CODEOWNERS`: the rule lines of the file, the rows of the catalog's `owner` table,
//! and which rule owns a path.
//!
//! The parser and the rows are ported from the reference's `src/history/mailmap.rs`.
//! The reference stores and returns the rules and never matches a path against them;
//! [`owners_of`] is this crate's reading of the table's comment ("the last matching
//! pattern wins") with GitHub's pattern rules, and has no reference to compare with.

/// Where `CODEOWNERS` is looked for, in the order GitHub uses. The first one found wins.
pub const CODEOWNERS_PATHS: [&str; 3] = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"];

/// One rule line of a `CODEOWNERS` file.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OwnerLine {
    /// 1-based line number in the file.
    pub line: u32,
    /// As written, including a backslash before an escaped space.
    pub pattern: String,
    /// As written, without repeats. Empty when the line names none, which in
    /// `CODEOWNERS` takes the owners away from what the pattern matches.
    pub owners: Vec<String>,
}

/// One row of the catalog's `owner` table.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct OwnerRow {
    /// The rule's line number in the file.
    pub ord: u32,
    pub pattern: String,
    /// `@org/team`, `@user` or an email; `''` records a line that names none.
    pub owner: String,
}

/// Splits a line at whitespace, keeping `\ ` inside a word.
fn codeowners_words(line: &str) -> Vec<String> {
    let chars: Vec<char> = line.chars().collect();
    let mut words = Vec::new();
    let mut current = String::new();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        let next_is_blank = match chars.get(i + 1) {
            Some(next) => next.is_whitespace(),
            None => false,
        };
        if c == '\\' && next_is_blank {
            current.push(c);
            current.push(chars[i + 1]);
            i += 2;
            continue;
        }
        if c.is_whitespace() {
            if !current.is_empty() {
                words.push(core::mem::take(&mut current));
            }
        } else {
            current.push(c);
        }
        i += 1;
    }
    if !current.is_empty() {
        words.push(current);
    }
    words
}

/// The rule lines of a `CODEOWNERS` file, in file order. Comments (a `#` at the start
/// of a line or of a word) and blank lines are skipped, and so are GitLab's section
/// headers (`[Section]`, `^[Section]`), which are not patterns.
pub fn parse_codeowners(text: &str) -> Vec<OwnerLine> {
    let mut out = Vec::new();
    let mut number: u32 = 0;
    for line in text.lines() {
        number = number.saturating_add(1);
        let mut words = codeowners_words(line);
        let mut comment = words.len();
        for i in 0..words.len() {
            if words[i].starts_with('#') {
                comment = i;
                break;
            }
        }
        words.truncate(comment);
        let pattern = match words.first() {
            Some(pattern) => pattern.clone(),
            None => continue,
        };
        if (pattern.starts_with('[') || pattern.starts_with("^[")) && line.contains(']') {
            continue;
        }
        let mut owners: Vec<String> = Vec::new();
        for owner in words.iter().skip(1) {
            if !owners.contains(owner) {
                owners.push(owner.clone());
            }
        }
        out.push(OwnerLine {
            line: number,
            pattern,
            owners,
        });
    }
    out
}

/// The `owner` rows of a file's rules: one per owner, and one with `''` for a line
/// that names none (the table has no row without an owner).
pub fn owner_rows(rules: &[OwnerLine]) -> Vec<OwnerRow> {
    let mut rows = Vec::new();
    for rule in rules {
        if rule.owners.is_empty() {
            rows.push(OwnerRow {
                ord: rule.line,
                pattern: rule.pattern.clone(),
                owner: String::new(),
            });
        }
        for owner in &rule.owners {
            rows.push(OwnerRow {
                ord: rule.line,
                pattern: rule.pattern.clone(),
                owner: owner.clone(),
            });
        }
    }
    rows
}

/// A `CODEOWNERS` pattern, split once.
#[derive(Clone, Debug, PartialEq, Eq)]
struct OwnerGlob {
    /// Segments; `**` stands for any run of directories.
    segments: Vec<String>,
    /// The pattern ended with `/`: it names a directory, never a file.
    dir_only: bool,
}

fn compile(pattern: &str) -> OwnerGlob {
    // `\ ` is a space and `\#` a hash; any other backslash escapes the next character.
    let mut plain = String::new();
    let mut escaped = false;
    for c in pattern.chars() {
        if escaped {
            plain.push(c);
            escaped = false;
        } else if c == '\\' {
            escaped = true;
        } else {
            plain.push(c);
        }
    }
    let dir_only = plain.ends_with('/');
    let body = plain.trim_end_matches('/');
    // As in gitignore: a `/` at the start or in the middle ties the pattern to the root;
    // without one it matches at any depth.
    let anchored = body.contains('/');
    let mut segments: Vec<String> = Vec::new();
    if !anchored {
        segments.push(String::from("**"));
    }
    for part in body.split('/') {
        if part.is_empty() {
            continue;
        }
        let doubled = part == "**" && segments.last().map(String::as_str) == Some("**");
        if !doubled {
            segments.push(String::from(part));
        }
    }
    OwnerGlob { segments, dir_only }
}

/// `*` is any run of characters inside a segment and `?` any one character.
fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let mut p = 0;
    let mut t = 0;
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && (pattern[p] == text[t] || pattern[p] == b'?') {
            p += 1;
            t += 1;
        } else {
            match star {
                Some((sp, st)) => {
                    p = sp + 1;
                    t = st + 1;
                    star = Some((sp, st + 1));
                }
                None => return false,
            }
        }
    }
    while p < pattern.len() {
        if pattern[p] != b'*' {
            return false;
        }
        p += 1;
    }
    true
}

fn settle(pat: &[String], at: &mut [bool]) {
    for i in 0..pat.len() {
        if at[i] && pat[i] == "**" {
            at[i + 1] = true;
        }
    }
}

impl OwnerGlob {
    /// True when the pattern matches the file at `path`: the whole path (unless the
    /// pattern names a directory) or one of the directories above it. A pattern that
    /// ends in `/*` matches files directly inside only, as GitHub documents.
    fn matches(&self, path: &str) -> bool {
        let pat = &self.segments;
        let done = pat.len();
        if done == 0 {
            return false;
        }
        let direct_children = pat[done - 1] == "*";
        let mut parts: Vec<&str> = Vec::new();
        for part in path.split('/') {
            if !part.is_empty() {
                parts.push(part);
            }
        }
        let mut at = vec![false; done + 1];
        at[0] = true;
        settle(pat, &mut at);
        let mut next = vec![false; done + 1];
        for i in 0..parts.len() {
            for reached in next.iter_mut() {
                *reached = false;
            }
            for j in 0..done {
                if !at[j] {
                    continue;
                }
                if pat[j] == "**" {
                    next[j] = true;
                } else if segment_match(pat[j].as_bytes(), parts[i].as_bytes()) {
                    next[j + 1] = true;
                }
            }
            settle(pat, &mut next);
            core::mem::swap(&mut at, &mut next);
            if at[done] {
                let whole = i + 1 == parts.len();
                if whole && !self.dir_only {
                    return true;
                }
                // A directory above the file.
                if !whole && !direct_children {
                    return true;
                }
            }
        }
        false
    }
}

/// The rule that owns `path`: the last one in the file whose pattern matches it.
/// `None` when no rule matches; a rule with no owners means the path has none.
pub fn owning_rule<'a>(rules: &'a [OwnerLine], path: &str) -> Option<&'a OwnerLine> {
    let mut i = rules.len();
    while i > 0 {
        i -= 1;
        if compile(&rules[i].pattern).matches(path) {
            return Some(&rules[i]);
        }
    }
    None
}

/// The owners of `path`: those of the last matching rule, empty when none matches or
/// the rule names none.
pub fn owners_of(rules: &[OwnerLine], path: &str) -> Vec<String> {
    match owning_rule(rules, path) {
        Some(rule) => rule.owners.clone(),
        None => Vec::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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

    #[test]
    fn owner_rows_are_one_per_owner_and_one_for_none() {
        let rules = parse_codeowners("*  @a @b\n/vendor/\n");
        let rows: Vec<(u32, String, String)> = owner_rows(&rules)
            .into_iter()
            .map(|r| (r.ord, r.pattern, r.owner))
            .collect();
        assert_eq!(
            rows,
            [
                (1, "*".to_string(), "@a".to_string()),
                (1, "*".into(), "@b".into()),
                (2, "/vendor/".into(), String::new()),
            ]
        );
    }

    #[test]
    fn the_last_matching_pattern_wins() {
        let rules = parse_codeowners(
            "*            @everyone\n\
             *.rs         @rust\n\
             /docs/       @writers\n\
             docs/*       @docs-top\n\
             apps/        @apps\n\
             /src/gen/**  @gen\n\
             **/logs      @logs\n\
             /vendor/\n\
             a\\ b.md     @spaces\n",
        );
        let owner = |path: &str| owners_of(&rules, path).join(",");
        assert_eq!(owner("README.md"), "@everyone");
        assert_eq!(owner("src/lib.rs"), "@rust");
        assert_eq!(
            owner("docs/guide/a.md"),
            "@writers",
            "docs/* is direct children only"
        );
        assert_eq!(owner("docs/a.md"), "@docs-top");
        assert_eq!(
            owner("x/apps/y/z.txt"),
            "@apps",
            "a bare directory name matches at any depth"
        );
        assert_eq!(
            owner("apps"),
            "@everyone",
            "apps/ names a directory, not a file"
        );
        assert_eq!(owner("src/gen/a/b.rs"), "@gen");
        assert_eq!(owner("build/logs/x.txt"), "@logs");
        assert_eq!(owner("build/logs"), "@logs");
        assert_eq!(
            owner("vendor/x.rs"),
            "",
            "a rule without owners takes them away"
        );
        assert_eq!(owning_rule(&rules, "vendor/x.rs").map(|r| r.line), Some(8));
        assert_eq!(owner("deep/a b.md"), "@spaces");
        assert_eq!(owning_rule(&[], "a").map(|r| r.line), None);
        assert_eq!(
            owners_of(&parse_codeowners("/only/ @x\n"), "other/file"),
            Vec::<String>::new()
        );
    }
}
