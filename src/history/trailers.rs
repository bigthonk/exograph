//! Attribution signals in commit messages: the `Co-authored-by`, `Assisted-by` and
//! `ai-assisted-by` trailers, and the rules that label each one human, ai or unknown.
//!
//! Everything here is a pure function of the message text. The labels are deliberately
//! conservative (contract rule 6): a signal says what it says and nothing more, and a
//! commit without one gets no row at all.

use std::collections::HashSet;

use crate::mcp::types::AuthorKind;

/// `contrib.signal` values this module writes.
pub(crate) const SIGNAL_CO_AUTHORED: &str = "co-authored-by";
pub(crate) const SIGNAL_ASSISTED: &str = "assisted-by";
pub(crate) const SIGNAL_AI_ASSISTED: &str = "ai-assisted-by";
pub(crate) const SIGNAL_GIT_AI_NOTE: &str = "git-ai-note";

/// Distinct attribution trailers read from one commit message. A message is unbounded,
/// so one that names more is read up to this many and the rest are dropped: a real
/// commit has a handful, and a block of thousands is noise or an attack (GC-4).
pub(crate) const MAX_TRAILERS: usize = 1_000;

/// One `contrib` row before it has a commit and an `ord`.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub(crate) struct Signal {
    pub kind: AuthorKind,
    pub name: Option<String>,
    pub email: Option<String>,
    pub tool: Option<String>,
    pub model: Option<String>,
    pub signal: &'static str,
    pub tier: u8,
}

/// Names that only ever mean an AI coding tool.
const AI_TOKENS: &[&str] = &[
    "aider",
    "anthropic",
    "chatgpt",
    "cline",
    "codeium",
    "codewhisperer",
    "codex",
    "copilot",
    "cursor",
    "gemini",
    "gpt",
    "openai",
    "opencode",
    "tabnine",
    "windsurf",
];

/// Names of AI tools that are also given names of people. One of these counts only when
/// it stands alone or beside a word from [`AI_COMPANIONS`] or a number (a model version).
const AI_TOKENS_ALSO_NAMES: &[&str] = &["claude", "devin", "jules"];

/// Words that turn "Claude" the person into "Claude Code" the tool.
const AI_COMPANIONS: &[&str] = &[
    "agent",
    "ai",
    "assistant",
    "bot",
    "code",
    "fable",
    "haiku",
    "integration",
    "labs",
    "opus",
    "sonnet",
];

/// Whole addresses that AI tools sign commits with.
const AI_EMAILS: &[&str] = &[
    "amp@ampcode.com",
    "codex@openai.com",
    "cursoragent@cursor.com",
    "noreply@aider.chat",
    "noreply@anthropic.com",
    "noreply@openai.com",
    "noreply@opencode.ai",
];

/// Lowercase runs of ASCII letters and of ASCII digits.
fn tokens(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut current = String::new();
    let mut digits = false;
    for c in text.chars() {
        if c.is_ascii_alphanumeric() {
            if !current.is_empty() && digits != c.is_ascii_digit() {
                out.push(std::mem::take(&mut current));
            }
            digits = c.is_ascii_digit();
            current.push(c.to_ascii_lowercase());
        } else if !current.is_empty() {
            out.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        out.push(current);
    }
    out
}

fn tokens_name_an_ai(tokens: &[String]) -> bool {
    if tokens.iter().any(|t| AI_TOKENS.contains(&t.as_str())) {
        return true;
    }
    let ambiguous = tokens
        .iter()
        .any(|t| AI_TOKENS_ALSO_NAMES.contains(&t.as_str()));
    ambiguous
        && (tokens.len() == 1
            || tokens.iter().any(|t| {
                AI_COMPANIONS.contains(&t.as_str()) || t.chars().all(|c| c.is_ascii_digit())
            }))
}

/// True when a name or an email is that of a known AI coding tool.
pub(crate) fn names_an_ai(name: Option<&str>, email: Option<&str>) -> bool {
    if name.is_some_and(|n| tokens_name_an_ai(&tokens(n))) {
        return true;
    }
    let Some(email) = email else {
        return false;
    };
    let email = email.trim().to_ascii_lowercase();
    if AI_EMAILS.contains(&email.as_str()) {
        return true;
    }
    // Only the part before the `@`: a person who works at a vendor is not its tool.
    let local = email.split('@').next().unwrap_or("");
    // GitHub's noreply form is `<digits>+<login>@users.noreply.github.com`.
    let login = local.rsplit('+').next().unwrap_or(local);
    let login_tokens = tokens(login);
    // A lone ambiguous word in an address (`claude@example.test`) is a person.
    (login_tokens.len() > 1 && tokens_name_an_ai(&login_tokens))
        || login_tokens.iter().any(|t| AI_TOKENS.contains(&t.as_str()))
}

/// True for an automation account that is not known to be an AI tool: `dependabot[bot]`,
/// `Example Bot`.
fn names_a_bot(name: Option<&str>, email: Option<&str>) -> bool {
    let has_bot = |text: &str| {
        text.to_ascii_lowercase().contains("[bot]") || tokens(text).iter().any(|t| t == "bot")
    };
    name.is_some_and(has_bot) || email.is_some_and(|e| has_bot(e.split('@').next().unwrap_or("")))
}

fn non_empty(text: &str) -> Option<String> {
    let text = text.trim();
    (!text.is_empty()).then(|| text.to_string())
}

/// Splits `Name <email>` into its parts. `None` when the value has no `<...>`.
pub(crate) fn parse_person(value: &str) -> Option<(Option<String>, Option<String>)> {
    let open = value.rfind('<')?;
    let close = open + value[open..].find('>')?;
    let name = value[..open].trim().trim_matches('"');
    Some((non_empty(name), non_empty(&value[open + 1..close])))
}

/// The kind of a person-shaped value: a known AI tool, an automation account, or a
/// person.
fn person_kind(name: Option<&str>, email: Option<&str>) -> AuthorKind {
    if names_an_ai(name, email) {
        AuthorKind::Ai
    } else if names_a_bot(name, email) {
        AuthorKind::Unknown
    } else {
        AuthorKind::Human
    }
}

fn co_authored(value: &str) -> Signal {
    let (name, email) = parse_person(value).unwrap_or((non_empty(value), None));
    let kind = person_kind(name.as_deref(), email.as_deref());
    Signal {
        kind,
        // The tool is "as written": for a tool that signs as a co-author, its name.
        tool: if kind == AuthorKind::Ai {
            name.clone()
        } else {
            None
        },
        name,
        email,
        model: None,
        signal: SIGNAL_CO_AUTHORED,
        tier: 3,
    }
}

/// `AGENT_NAME:MODEL_VERSION [TOOL1] [TOOL2]`, the form the Linux kernel documentation
/// gave for `Assisted-by`. The analysis tools after the model have no column and are
/// left out.
fn agent_and_model(value: &str) -> Option<(String, String)> {
    let (agent, rest) = value.split_once(':')?;
    let agent = agent.trim();
    let model = rest.split_whitespace().next()?;
    // `https://...` is a link, not an agent and a model.
    if agent.is_empty() || model.starts_with("//") || rest.starts_with(char::is_whitespace) {
        return None;
    }
    Some((agent.to_string(), model.to_string()))
}

fn assisted(value: &str, signal: &'static str) -> Signal {
    let always_ai = signal == SIGNAL_AI_ASSISTED;
    if let Some((name, email)) = parse_person(value) {
        let kind = match person_kind(name.as_deref(), email.as_deref()) {
            _ if always_ai => AuthorKind::Ai,
            kind => kind,
        };
        return Signal {
            kind,
            tool: if kind == AuthorKind::Ai {
                name.clone()
            } else {
                None
            },
            name,
            email,
            model: None,
            signal,
            tier: 3,
        };
    }
    if let Some((agent, model)) = agent_and_model(value) {
        return Signal {
            kind: AuthorKind::Ai,
            name: None,
            email: None,
            tool: Some(agent),
            model: Some(model),
            signal,
            tier: 2,
        };
    }
    // Free text. The trailer itself is the convention for AI assistance.
    Signal {
        kind: AuthorKind::Ai,
        name: None,
        email: None,
        tool: non_empty(value),
        model: None,
        signal,
        tier: 3,
    }
}

/// Every attribution trailer of a commit message, in the order written, without exact
/// repeats, and at most [`MAX_TRAILERS`] of them. The subject line is never a trailer.
///
/// Only the trailer block is read: the paragraphs at the end of the message every line
/// of which is shaped like a trailer (see [`trailer_block`]). A `Co-authored-by` line in
/// the body, such as one quoted from another commit, is prose and not a statement. A
/// `Co-authored-by` paragraph followed by a blank line and a sign-off paragraph is still
/// one block.
pub(crate) fn parse_trailers(message: &str) -> Vec<Signal> {
    let mut out: Vec<Signal> = Vec::new();
    let mut seen: HashSet<Signal> = HashSet::new();
    for line in trailer_block(message) {
        if out.len() >= MAX_TRAILERS {
            break;
        }
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        let value = value.trim();
        if value.is_empty() {
            continue;
        }
        let signal = match key.to_ascii_lowercase().as_str() {
            "co-authored-by" => co_authored(value),
            "assisted-by" => assisted(value, SIGNAL_ASSISTED),
            "ai-assisted-by" => assisted(value, SIGNAL_AI_ASSISTED),
            _ => continue,
        };
        if seen.insert(signal.clone()) {
            out.push(signal);
        }
    }
    out
}

/// True for a line shaped like a trailer: a token of letters, digits and `-`, then `:`.
fn is_trailer_line(line: &str) -> bool {
    let Some((key, _)) = line.split_once(':') else {
        return false;
    };
    !key.is_empty() && key.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
}

/// The lines of the trailer block of `message`, in order: after the subject line, the
/// last run of paragraphs (separated by blank lines) in which every line is shaped like
/// a trailer, continues the trailer above it (starts with white space) or is git's
/// `(cherry picked from commit ...)`. Empty when the last paragraph is prose.
fn trailer_block(message: &str) -> Vec<&str> {
    let lines: Vec<&str> = message.lines().skip(1).map(str::trim_end).collect();
    let mut start = lines.len();
    let mut end = lines.len();
    loop {
        while end > 0 && lines[end - 1].is_empty() {
            end -= 1;
        }
        let mut first = end;
        while first > 0 && !lines[first - 1].is_empty() {
            first -= 1;
        }
        if first == end {
            break;
        }
        let paragraph = &lines[first..end];
        let all_trailers = paragraph.iter().enumerate().all(|(i, line)| {
            is_trailer_line(line)
                || line.starts_with("(cherry picked from commit ")
                || (i > 0 && line.starts_with([' ', '\t']))
        });
        if !all_trailers {
            break;
        }
        start = first;
        end = first;
    }
    lines[start..]
        .iter()
        .copied()
        .filter(|l| !l.is_empty())
        .collect()
}

/// The kind of a whole commit, from the kinds of its `contrib` rows: `mixed` when a row
/// says so or when both a human and an AI are named, else `ai`, else `human`, else
/// `unknown` (which is also the answer for no rows at all).
pub(crate) fn combine_kinds(kinds: impl IntoIterator<Item = AuthorKind>) -> AuthorKind {
    let (mut ai, mut human, mut mixed) = (false, false, false);
    for kind in kinds {
        match kind {
            AuthorKind::Ai => ai = true,
            AuthorKind::Human => human = true,
            AuthorKind::Mixed => mixed = true,
            AuthorKind::Unknown => {}
        }
    }
    if mixed || (ai && human) {
        AuthorKind::Mixed
    } else if ai {
        AuthorKind::Ai
    } else if human {
        AuthorKind::Human
    } else {
        AuthorKind::Unknown
    }
}

/// `AuthorFilter.agent` against `contrib.tool`: equal without regard to case, or the
/// wanted name is a whole-word run inside the tool as written (`claude` matches
/// `Claude Code`, not `Claudette`).
pub(crate) fn tool_matches(wanted: &str, tool: &str) -> bool {
    let (wanted_tokens, tool_tokens) = (tokens(wanted), tokens(tool));
    if wanted.trim().eq_ignore_ascii_case(tool.trim()) {
        return true;
    }
    !wanted_tokens.is_empty()
        && tool_tokens
            .windows(wanted_tokens.len())
            .any(|w| w == wanted_tokens.as_slice())
}

/// `AuthorFilter.model` against `contrib.model`. A trailing `*` matches a prefix. Models
/// are compared without regard to case; when only one side names a provider
/// (`anthropic/claude-3-opus` against `claude-3-opus`), the provider is ignored.
pub(crate) fn model_matches(wanted: &str, model: &str) -> bool {
    let wanted = wanted.trim().to_ascii_lowercase();
    let model = model.trim().to_ascii_lowercase();
    let (wanted, prefix) = match wanted.strip_suffix('*') {
        Some(stem) => (stem.to_string(), true),
        None => (wanted, false),
    };
    let test = |w: &str, m: &str| if prefix { m.starts_with(w) } else { m == w };
    if test(&wanted, &model) {
        return true;
    }
    match (wanted.split_once('/'), model.split_once('/')) {
        (Some((_, bare)), None) => test(bare, &model),
        (None, Some((_, bare))) => test(&wanted, bare),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn one(message: &str) -> Signal {
        let mut all = parse_trailers(message);
        assert_eq!(all.len(), 1, "{all:#?}");
        all.remove(0)
    }

    #[test]
    fn a_message_without_trailers_gives_no_signal() {
        assert!(parse_trailers("").is_empty());
        assert!(parse_trailers("Fix the cache").is_empty());
        assert!(parse_trailers("Fix the cache\n\nIt went stale.\n").is_empty());
        assert!(
            parse_trailers("Fix\n\nSigned-off-by: Ada <ada@example.test>\n").is_empty(),
            "a sign-off is not an attribution signal"
        );
        assert!(
            parse_trailers("Co-authored-by: Bot <bot@example.test>").is_empty(),
            "the subject line is never a trailer"
        );
        assert!(parse_trailers("Fix\n\nCo-authored-by:\nAssisted-by:   \n").is_empty());
    }

    #[test]
    fn a_human_co_author_is_human_tier_three() {
        let s = one("Fix\n\nCo-authored-by: Grace Fixture <grace@example.test>\n");
        assert_eq!(
            s,
            Signal {
                kind: AuthorKind::Human,
                name: Some("Grace Fixture".into()),
                email: Some("grace@example.test".into()),
                tool: None,
                model: None,
                signal: "co-authored-by",
                tier: 3,
            }
        );
        // Without an email the name is kept as written.
        let s = one("Fix\n\nCO-AUTHORED-BY: Grace\n");
        assert_eq!(s.name.as_deref(), Some("Grace"));
        assert_eq!(s.email, None);
        assert_eq!(s.kind, AuthorKind::Human);
    }

    #[test]
    fn known_ai_co_authors_are_ai_tier_three() {
        for value in [
            "Claude <noreply@anthropic.com>",
            "Claude Fable 5.2 <noreply@anthropic.com>",
            "Claude Code <claude-code@example.test>",
            "Someone <noreply@anthropic.com>",
            "Copilot <198982749+Copilot@users.noreply.github.com>",
            "GitHub Copilot <copilot@github.com>",
            "Cursor Agent <cursoragent@cursor.com>",
            "Codex <codex@openai.com>",
            "Gemini <gemini@example.test>",
            "devin-ai-integration[bot] <158243242+devin-ai-integration[bot]@users.noreply.github.com>",
            "Devin AI <devin@example.test>",
            "aider (gpt-4o) <noreply@aider.chat>",
            "google-labs-jules[bot] <161369871+google-labs-jules[bot]@users.noreply.github.com>",
            "Claude",
        ] {
            let s = one(&format!("Fix\n\nCo-Authored-By: {value}\n"));
            assert_eq!(s.kind, AuthorKind::Ai, "{value}");
            assert_eq!(s.tier, 3, "{value}");
            assert_eq!(s.signal, "co-authored-by");
            assert_eq!(s.tool, s.name, "the tool is the name as written: {value}");
            assert_eq!(s.model, None);
        }
    }

    #[test]
    fn people_who_share_a_name_or_an_employer_with_a_tool_stay_human() {
        for value in [
            "Claude Monet <claude@example.test>",
            "Devin Smith <devin.smith@example.test>",
            "Jules Verne <jules@example.test>",
            "Jane Doe <jane@anthropic.example>",
            "Curtis Sor <curtis@example.test>",
        ] {
            let s = one(&format!("Fix\n\nCo-authored-by: {value}\n"));
            assert_eq!(s.kind, AuthorKind::Human, "{value}");
            assert_eq!(s.tool, None);
        }
    }

    #[test]
    fn an_automation_account_that_is_not_a_known_ai_is_unknown() {
        for value in [
            "Example Bot <bot@example.test>",
            "dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>",
        ] {
            let s = one(&format!("Fix\n\nCo-authored-by: {value}\n"));
            assert_eq!(s.kind, AuthorKind::Unknown, "{value}");
            assert_eq!(s.tier, 3);
            assert!(s.name.is_some() && s.email.is_some());
        }
    }

    #[test]
    fn assisted_by_with_agent_and_model_is_ai_tier_two() {
        let s = one("Fix\n\nAssisted-by: Claude:claude-3-opus coccinelle sparse\n");
        assert_eq!(
            s,
            Signal {
                kind: AuthorKind::Ai,
                name: None,
                email: None,
                tool: Some("Claude".into()),
                model: Some("claude-3-opus".into()),
                signal: "assisted-by",
                tier: 2,
            }
        );
        let s = one("Fix\n\nassisted-by: Claude Code:anthropic/claude-fable-5-2 [sparse]\n");
        assert_eq!(s.tool.as_deref(), Some("Claude Code"));
        assert_eq!(s.model.as_deref(), Some("anthropic/claude-fable-5-2"));
        assert_eq!(s.tier, 2);
    }

    #[test]
    fn assisted_by_free_text_is_tier_three() {
        let s = one("Fix\n\nAssisted-by: Example Bot\n");
        assert_eq!(s.kind, AuthorKind::Ai);
        assert_eq!(s.tier, 3);
        assert_eq!(s.tool.as_deref(), Some("Example Bot"));
        assert_eq!(s.model, None);
        // A person who helped is a person.
        let s = one("Fix\n\nAssisted-by: Grace Fixture <grace@example.test>\n");
        assert_eq!(s.kind, AuthorKind::Human);
        assert_eq!(s.name.as_deref(), Some("Grace Fixture"));
        assert_eq!(s.tool, None);
        // A link is not an agent and a model, and neither is "agent: model".
        let s = one("Fix\n\nAssisted-by: https://example.test/tool\n");
        assert_eq!((s.tier, s.model), (3, None));
        let s = one("Fix\n\nAssisted-by: note: see the thread\n");
        assert_eq!((s.tier, s.model), (3, None));
    }

    #[test]
    fn ai_assisted_by_is_always_ai() {
        let s = one("Fix\n\nai-assisted-by: Example Assistant\n");
        assert_eq!(s.kind, AuthorKind::Ai);
        assert_eq!((s.signal, s.tier), ("ai-assisted-by", 3));
        assert_eq!(s.tool.as_deref(), Some("Example Assistant"));
        let s = one("Fix\n\nAI-Assisted-By: codex:gpt-5\n");
        assert_eq!((s.tier, s.model.as_deref()), (2, Some("gpt-5")));
        let s = one("Fix\n\nai-assisted-by: Helper <helper@example.test>\n");
        assert_eq!(s.kind, AuthorKind::Ai);
        assert_eq!(s.tool.as_deref(), Some("Helper"));
    }

    #[test]
    fn several_trailers_keep_their_order_and_lose_exact_repeats() {
        let all = parse_trailers(
            "Fix\n\nBody text.\n\nCo-authored-by: Grace <grace@example.test>\n\
             Assisted-by: Claude:claude-3-opus\n\
             Co-authored-by: Grace <grace@example.test>\n\n\
             Signed-off-by: Ada <ada@example.test>\r\n\
             Co-authored-by: Claude <noreply@anthropic.com>\r\n",
        );
        let kinds: Vec<(AuthorKind, &str)> = all.iter().map(|s| (s.kind, s.signal)).collect();
        assert_eq!(
            kinds,
            [
                (AuthorKind::Human, "co-authored-by"),
                (AuthorKind::Ai, "assisted-by"),
                (AuthorKind::Ai, "co-authored-by"),
            ]
        );
        assert_eq!(all[2].email.as_deref(), Some("noreply@anthropic.com"));
    }

    #[test]
    fn only_the_trailer_block_at_the_end_is_read() {
        // A trailer line inside the body is prose: here a quoted line of another commit.
        assert!(
            parse_trailers(
                "Revert the import\n\nThis drops the line\n\
                 Co-authored-by: Copilot <copilot@github.com>\n\
                 that the import added by mistake.\n"
            )
            .is_empty()
        );
        // A squash: the trailer of the first commit is followed by more body.
        assert!(
            parse_trailers(
                "Squash\n\n* first\n\nCo-authored-by: Claude <noreply@anthropic.com>\n\n\
                 * second\n\nDone.\n"
            )
            .is_empty()
        );
        // The block is the trailer-only paragraphs at the end, continuation lines and a
        // cherry-pick note included; a trailer paragraph above prose is not.
        let all = parse_trailers(
            "Fix\n\nAssisted-by: Copilot\n\nBody text.\n\n\
             Co-authored-by: Grace <grace@example.test>\n\
             Reviewed-by: Ada\n  <ada@example.test>\n\
             (cherry picked from commit 0123456789abcdef)\n\n\
             Signed-off-by: Ada <ada@example.test>\n\n",
        );
        let kinds: Vec<(AuthorKind, &str)> = all.iter().map(|s| (s.kind, s.signal)).collect();
        assert_eq!(kinds, [(AuthorKind::Human, "co-authored-by")]);
    }

    #[test]
    fn commit_kinds_combine_conservatively() {
        use AuthorKind::*;
        assert_eq!(combine_kinds([]), Unknown);
        assert_eq!(combine_kinds([Unknown]), Unknown);
        assert_eq!(combine_kinds([Ai, Unknown]), Ai);
        assert_eq!(combine_kinds([Human]), Human);
        assert_eq!(combine_kinds([Human, Ai]), Mixed);
        assert_eq!(combine_kinds([Mixed, Unknown]), Mixed);
    }

    #[test]
    fn agent_and_model_filters() {
        assert!(tool_matches("claude", "Claude"));
        assert!(tool_matches("claude", "Claude Code"));
        assert!(tool_matches("Claude Code", "claude-code"));
        assert!(!tool_matches("claude", "Claudette"));
        assert!(!tool_matches("code claude", "Claude Code"));
        assert!(!tool_matches("", "Claude"));

        assert!(model_matches("claude-3-opus", "Claude-3-Opus"));
        assert!(model_matches("anthropic/claude-3-opus", "claude-3-opus"));
        assert!(model_matches("claude-3-opus", "anthropic/claude-3-opus"));
        assert!(model_matches(
            "anthropic/claude*",
            "anthropic/claude-fable-5-2"
        ));
        assert!(model_matches("anthropic/claude*", "claude-fable-5-2"));
        assert!(model_matches("claude*", "anthropic/claude-fable-5-2"));
        assert!(!model_matches("openai/gpt*", "anthropic/claude-fable-5-2"));
        assert!(!model_matches("claude-3", "claude-3-opus"));
        assert!(!model_matches(
            "openai/claude-3-opus",
            "anthropic/claude-3-opus"
        ));
    }

    /// GC-4: dedup used to be `Vec::contains`, quadratic in the trailers of a message,
    /// and nothing capped them (40 k trailers took 1.5 s, 300 k about 90 s).
    #[test]
    fn a_huge_trailer_block_is_capped_and_linear() {
        let mut message = String::from("subject\n\n");
        for i in 0..50_000 {
            message.push_str(&format!("Co-authored-by: n{i} <e{i}@x.test>\n"));
        }
        let started = std::time::Instant::now();
        let all = parse_trailers(&message);
        assert_eq!(all.len(), MAX_TRAILERS);
        assert_eq!(all[0].email.as_deref(), Some("e0@x.test"));
        assert_eq!(all[MAX_TRAILERS - 1].email.as_deref(), Some("e999@x.test"));
        // Repeats never reach the cap, so they are all read: linearly.
        let mut message = String::from("subject\n\n");
        for i in 0..200_000 {
            message.push_str(&format!("Co-authored-by: n{} <e@x.test>\n", i % 500));
        }
        assert_eq!(parse_trailers(&message).len(), 500);
        // The cap is pinned by the counts above. The time is a backstop against a
        // quadratic read of the 250 k lines (minutes); both reads take well under a
        // second. Generous, so that a loaded machine cannot fail it (audit P1, T-2).
        assert!(started.elapsed() < std::time::Duration::from_secs(60));
    }

    #[test]
    fn odd_input_does_not_panic() {
        for message in [
            "\n\n\n",
            "a\n:\n::\n<>\n",
            "a\nCo-authored-by: <\n",
            "a\nCo-authored-by: >x<\n",
            "a\nCo-authored-by: <>\n",
            "a\nAssisted-by: :\n",
            "a\nAssisted-by: :model\n",
            "a\nAssisted-by: agent:\n",
            "a\nCo-authored-by: \u{fffd}\u{fffd} <\u{e9}@\u{e9}>\n",
        ] {
            let _ = parse_trailers(message);
        }
        let s = one("a\nCo-authored-by: <>\n");
        assert_eq!((s.name, s.email), (None, None));
    }
}
