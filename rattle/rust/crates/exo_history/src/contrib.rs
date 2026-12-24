//! Attribution signals: the rows of `contrib` before they have a commit, and the rules
//! that label a name or an address human, ai or unknown.
//!
//! Ported from the reference's `src/history/trailers.rs` (the part that is not about
//! the trailer block) and `AuthorKind` of `src/mcp/types.rs`. Everything is a pure
//! function of text. The labels are conservative (contract rule 6): a signal says what
//! it says and nothing more, and a commit without one gets no row at all.

/// Who wrote something. `Unknown` means no signal; it is never read as `Human`.
///
/// The order of the variants is the reference's, and [`Signal`]'s order (which decides
/// the `ord` of note rows) starts with it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum AuthorKind {
    Human,
    Ai,
    Mixed,
    Unknown,
}

impl AuthorKind {
    /// The string used in JSON and in the reference's `contrib.kind`.
    pub fn as_str(self) -> &'static str {
        match self {
            AuthorKind::Human => "human",
            AuthorKind::Ai => "ai",
            AuthorKind::Mixed => "mixed",
            AuthorKind::Unknown => "unknown",
        }
    }

    pub fn parse(text: &str) -> Option<AuthorKind> {
        match text {
            "human" => Some(AuthorKind::Human),
            "ai" => Some(AuthorKind::Ai),
            "mixed" => Some(AuthorKind::Mixed),
            "unknown" => Some(AuthorKind::Unknown),
            _ => None,
        }
    }

    /// The byte the codec stores.
    pub fn code(self) -> u8 {
        match self {
            AuthorKind::Human => 0,
            AuthorKind::Ai => 1,
            AuthorKind::Mixed => 2,
            AuthorKind::Unknown => 3,
        }
    }

    pub fn from_code(code: u8) -> Option<AuthorKind> {
        match code {
            0 => Some(AuthorKind::Human),
            1 => Some(AuthorKind::Ai),
            2 => Some(AuthorKind::Mixed),
            3 => Some(AuthorKind::Unknown),
            _ => None,
        }
    }
}

/// `contrib.signal` values.
pub const SIGNAL_CO_AUTHORED: &str = "co-authored-by";
pub const SIGNAL_ASSISTED: &str = "assisted-by";
pub const SIGNAL_AI_ASSISTED: &str = "ai-assisted-by";
pub const SIGNAL_GIT_AI_NOTE: &str = "git-ai-note";

/// The four signals, in the order of their codec bytes.
pub const SIGNALS: [&str; 4] = [
    SIGNAL_CO_AUTHORED,
    SIGNAL_ASSISTED,
    SIGNAL_AI_ASSISTED,
    SIGNAL_GIT_AI_NOTE,
];

/// The codec byte of a signal name; `None` for a name this crate does not write.
pub fn signal_code(signal: &str) -> Option<u8> {
    let mut i = 0;
    while i < SIGNALS.len() {
        if SIGNALS[i] == signal {
            return Some(i as u8);
        }
        i += 1;
    }
    None
}

pub fn signal_from_code(code: u8) -> Option<&'static str> {
    match SIGNALS.get(code as usize) {
        Some(name) => Some(name),
        None => None,
    }
}

/// One `contrib` row before it has a commit and an `ord`.
///
/// The derived order (kind, name, email, tool, model, signal, tier) is the reference's:
/// the contributors of a note are stored in it.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Signal {
    pub kind: AuthorKind,
    pub name: Option<String>,
    pub email: Option<String>,
    /// Agent or tool name as written.
    pub tool: Option<String>,
    /// `provider/model` when the signal states one.
    pub model: Option<String>,
    /// One of [`SIGNALS`].
    pub signal: &'static str,
    /// 1 line-level record, 2 trailer naming agent and model, 3 free-text trailer.
    pub tier: u8,
}

/// Names that only ever mean an AI coding tool.
const AI_TOKENS: [&str; 15] = [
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
const AI_TOKENS_ALSO_NAMES: [&str; 3] = ["claude", "devin", "jules"];

/// Words that turn "Claude" the person into "Claude Code" the tool.
const AI_COMPANIONS: [&str; 11] = [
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
const AI_EMAILS: [&str; 7] = [
    "amp@ampcode.com",
    "codex@openai.com",
    "cursoragent@cursor.com",
    "noreply@aider.chat",
    "noreply@anthropic.com",
    "noreply@openai.com",
    "noreply@opencode.ai",
];

fn listed(list: &[&str], word: &str) -> bool {
    for entry in list {
        if *entry == word {
            return true;
        }
    }
    false
}

/// Lowercase runs of ASCII letters and of ASCII digits.
pub fn tokens(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut current = String::new();
    let mut digits = false;
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() {
            if !current.is_empty() && digits != b.is_ascii_digit() {
                out.push(core::mem::take(&mut current));
            }
            digits = b.is_ascii_digit();
            current.push(b.to_ascii_lowercase() as char);
        } else if !current.is_empty() {
            out.push(core::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        out.push(current);
    }
    out
}

fn all_digits(text: &str) -> bool {
    for b in text.bytes() {
        if !b.is_ascii_digit() {
            return false;
        }
    }
    true
}

fn any_listed(tokens: &[String], list: &[&str]) -> bool {
    for token in tokens {
        if listed(list, token) {
            return true;
        }
    }
    false
}

fn tokens_name_an_ai(tokens: &[String]) -> bool {
    if any_listed(tokens, &AI_TOKENS) {
        return true;
    }
    if !any_listed(tokens, &AI_TOKENS_ALSO_NAMES) {
        return false;
    }
    if tokens.len() == 1 {
        return true;
    }
    for token in tokens {
        if listed(&AI_COMPANIONS, token) || all_digits(token) {
            return true;
        }
    }
    false
}

/// The part of `text` before its first `sep`, or all of it.
fn before(text: &str, sep: char) -> &str {
    match text.find(sep) {
        Some(at) => text.get(..at).unwrap_or(text),
        None => text,
    }
}

/// The part of `text` after its last `sep`, or all of it.
fn after_last(text: &str, sep: char) -> &str {
    match text.rfind(sep) {
        Some(at) => text.get(at + sep.len_utf8()..).unwrap_or(text),
        None => text,
    }
}

/// True when a name or an email is that of a known AI coding tool.
pub fn names_an_ai(name: Option<&str>, email: Option<&str>) -> bool {
    if let Some(name) = name {
        if tokens_name_an_ai(&tokens(name)) {
            return true;
        }
    }
    let email = match email {
        Some(email) => email.trim().to_ascii_lowercase(),
        None => return false,
    };
    if listed(&AI_EMAILS, &email) {
        return true;
    }
    // Only the part before the `@`: a person who works at a vendor is not its tool.
    let local = before(&email, '@');
    // GitHub's noreply form is `<digits>+<login>@users.noreply.github.com`.
    let login = after_last(local, '+');
    let login_tokens = tokens(login);
    // A lone ambiguous word in an address (`claude@example.test`) is a person.
    (login_tokens.len() > 1 && tokens_name_an_ai(&login_tokens))
        || any_listed(&login_tokens, &AI_TOKENS)
}

fn has_bot(text: &str) -> bool {
    if text.to_ascii_lowercase().contains("[bot]") {
        return true;
    }
    for token in tokens(text) {
        if token == "bot" {
            return true;
        }
    }
    false
}

/// True for an automation account that is not known to be an AI tool: `dependabot[bot]`,
/// `Example Bot`.
fn names_a_bot(name: Option<&str>, email: Option<&str>) -> bool {
    if let Some(name) = name {
        if has_bot(name) {
            return true;
        }
    }
    match email {
        Some(email) => has_bot(before(email, '@')),
        None => false,
    }
}

/// The trimmed text, or `None` when nothing is left.
pub fn non_empty(text: &str) -> Option<String> {
    let text = text.trim();
    if text.is_empty() {
        None
    } else {
        Some(String::from(text))
    }
}

/// Splits `Name <email>` into its parts. `None` when the value has no `<...>`.
pub fn parse_person(value: &str) -> Option<(Option<String>, Option<String>)> {
    let open = value.rfind('<')?;
    let rest = value.get(open..)?;
    let close = open + rest.find('>')?;
    let name = value.get(..open)?.trim().trim_matches('"');
    let email = value.get(open + 1..close)?;
    Some((non_empty(name), non_empty(email)))
}

/// The kind of a person-shaped value: a known AI tool, an automation account, or a
/// person.
pub fn person_kind(name: Option<&str>, email: Option<&str>) -> AuthorKind {
    if names_an_ai(name, email) {
        AuthorKind::Ai
    } else if names_a_bot(name, email) {
        AuthorKind::Unknown
    } else {
        AuthorKind::Human
    }
}

/// The kind of a whole commit, from the kinds of its `contrib` rows: `mixed` when a row
/// says so or when both a human and an AI are named, else `ai`, else `human`, else
/// `unknown` (which is also the answer for no rows at all).
pub fn combine_kinds(kinds: &[AuthorKind]) -> AuthorKind {
    let mut ai = false;
    let mut human = false;
    let mut mixed = false;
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
pub fn tool_matches(wanted: &str, tool: &str) -> bool {
    if wanted.trim().eq_ignore_ascii_case(tool.trim()) {
        return true;
    }
    let wanted_tokens = tokens(wanted);
    let tool_tokens = tokens(tool);
    if wanted_tokens.is_empty() || wanted_tokens.len() > tool_tokens.len() {
        return false;
    }
    let mut start = 0;
    while start + wanted_tokens.len() <= tool_tokens.len() {
        let mut same = true;
        for i in 0..wanted_tokens.len() {
            if tool_tokens[start + i] != wanted_tokens[i] {
                same = false;
                break;
            }
        }
        if same {
            return true;
        }
        start += 1;
    }
    false
}

fn model_test(wanted: &str, model: &str, prefix: bool) -> bool {
    if prefix {
        model.starts_with(wanted)
    } else {
        model == wanted
    }
}

/// `AuthorFilter.model` against `contrib.model`. A trailing `*` matches a prefix. Models
/// are compared without regard to case; when only one side names a provider
/// (`anthropic/claude-3-opus` against `claude-3-opus`), the provider is ignored.
pub fn model_matches(wanted: &str, model: &str) -> bool {
    let lowered = wanted.trim().to_ascii_lowercase();
    let model = model.trim().to_ascii_lowercase();
    let (wanted, prefix) = match lowered.strip_suffix('*') {
        Some(stem) => (stem, true),
        None => (lowered.as_str(), false),
    };
    if model_test(wanted, &model, prefix) {
        return true;
    }
    match (wanted.split_once('/'), model.split_once('/')) {
        (Some((_, bare)), None) => model_test(bare, &model, prefix),
        (None, Some((_, bare))) => model_test(wanted, bare, prefix),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commit_kinds_combine_conservatively() {
        use AuthorKind::*;
        assert_eq!(combine_kinds(&[]), Unknown);
        assert_eq!(combine_kinds(&[Unknown]), Unknown);
        assert_eq!(combine_kinds(&[Ai, Unknown]), Ai);
        assert_eq!(combine_kinds(&[Human]), Human);
        assert_eq!(combine_kinds(&[Human, Ai]), Mixed);
        assert_eq!(combine_kinds(&[Mixed, Unknown]), Mixed);
    }

    #[test]
    fn agent_and_model_filters() {
        assert!(tool_matches("claude", "Claude"));
        assert!(tool_matches("claude", "Claude Code"));
        assert!(tool_matches("Claude Code", "claude-code"));
        assert!(!tool_matches("claude", "Claudette"));
        assert!(!tool_matches("code claude", "Claude Code"));
        assert!(!tool_matches("", "Claude"));
        assert!(!tool_matches("a b c", "a b"));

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

    #[test]
    fn kinds_and_signals_have_stable_codes() {
        for kind in [
            AuthorKind::Human,
            AuthorKind::Ai,
            AuthorKind::Mixed,
            AuthorKind::Unknown,
        ] {
            assert_eq!(AuthorKind::from_code(kind.code()), Some(kind));
            assert_eq!(AuthorKind::parse(kind.as_str()), Some(kind));
        }
        assert_eq!(AuthorKind::from_code(4), None);
        assert!(AuthorKind::Human < AuthorKind::Ai && AuthorKind::Mixed < AuthorKind::Unknown);
        for (i, name) in SIGNALS.iter().enumerate() {
            assert_eq!(signal_code(name), Some(i as u8));
            assert_eq!(signal_from_code(i as u8), Some(*name));
        }
        assert_eq!(signal_code("signed-off-by"), None);
        assert_eq!(signal_from_code(9), None);
    }

    #[test]
    fn tokens_split_letters_from_digits() {
        assert_eq!(tokens("GPT-4o mini"), ["gpt", "4", "o", "mini"]);
        assert_eq!(tokens("claude3"), ["claude", "3"]);
        assert_eq!(tokens("  \u{e9}\u{e9} "), Vec::<String>::new());
        assert_eq!(
            parse_person("Ada <ada@example.test>"),
            Some((Some("Ada".into()), Some("ada@example.test".into())))
        );
        assert_eq!(parse_person("\"Ada\" <>"), Some((Some("Ada".into()), None)));
        assert_eq!(parse_person(">x<"), None);
        assert_eq!(parse_person("no brackets"), None);
    }
}
