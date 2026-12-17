//! Code search against real repositories: the index must find exactly what a brute-force
//! scan of git finds, at every stage of an index's life.
//!
//! The fixture is a small repository built to be awkward (several scripts, CRLF, the
//! same content at two paths, binary and oversize files, trigram near-misses). Queries
//! are generated from its own text with a fixed seed, a few hundred per stage, in all
//! three modes. Each is run through `text::collect` and compared with `text::oracle`,
//! which never touches the index: after the first sync, after an incremental sync, after
//! the index was deleted and rebuilt, and at an older commit through `as_of`.

use std::collections::BTreeMap;

use exograph::git::testkit::TestRepo;
use exograph::mcp::types::{Hit, Loc};
use exograph::store::testkit::TestRoot;
use exograph::store::{Head, RepoView, SyncOptions, sync_all};
use exograph::text::{self, CodeQuery, GroupBy, Pattern, SearchMode, SyntaxHook};
use exograph::util::Oid;

const REPO: &str = "example.test/acme/search";

/// `[index] max_text_bytes` of the fixture roots: small, so that a file can exceed it.
const MAX_TEXT: u64 = 16 * 1024;

fn config(repos: &[(&str, &TestRepo, &str)]) -> String {
    let mut config = format!(
        "schema = 2\norganisation = \"alex\"\n\n[index]\nmax_text_bytes = {MAX_TEXT}\n\n\
         [people.alex]\n\n[agents.test-agent]\nowner = \"person:alex\"\n"
    );
    for (id, repo, refs) in repos {
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = {refs}\n",
            repo.url()
        ));
    }
    config
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

/// xorshift64*: the tests need arbitrary choices, not randomness.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n.max(1) as u64) as usize
    }

    fn pick<'a, T>(&mut self, items: &'a [T]) -> &'a T {
        &items[self.below(items.len())]
    }
}

const IDENTS: &[&str] = &[
    "price",
    "quote",
    "claim",
    "lookup",
    "adjust",
    "total",
    "Price",
    "Quote",
    "PRICE_MAX",
    "ledger",
    "entry",
    "parse",
    "render",
    "config",
    "Config",
    "handler",
    "request",
    "response",
    "tax",
    "id",
    "x",
    "ok",
    "get_price",
    "set_price",
    "price_lookup",
    "quote_total",
    "größe",
    "straße",
    "naïve",
    "σοφός",
    "ΣΟΦΟΣ",
    "данные",
    "名前",
    "abcd",
    "bcde",
];

const TEMPLATES: &[&str] = &[
    "fn {a}({b}: u32) -> u32 {",
    "    let {a} = {b}({c});",
    "    {a}.{b}({c}, {a})?;",
    "pub struct {a} { {b}: u32, {c}: String }",
    "// {a} {b} {c}",
    "    if {a} == {b} { return {c}; }",
    "}",
    "",
    "use crate::{a}::{b};",
    "    \"{a} {b}\" => {c},",
    "\t{a}\t{b}",
    "impl {a} for {b} {",
    "    // TODO({a}): {b} @ {c}.example",
    "const {a}: &str = \"{b}-{c}\";",
];

/// A generated source file: lines from the templates over the identifiers.
fn source(rng: &mut Rng, lines: usize) -> String {
    let mut out = String::new();
    for _ in 0..lines {
        let line = rng
            .pick(TEMPLATES)
            .replace("{a}", rng.pick(IDENTS))
            .replace("{b}", rng.pick(IDENTS))
            .replace("{c}", rng.pick(IDENTS));
        out.push_str(&line);
        out.push('\n');
    }
    out
}

const UNICODE: &str = "\
# Größe und Maße
Die Straße ist naß. DIE STRASSE. die ſtraſſe.
ΣΟΦΟΣ σοφός Σοφός, ὁδός ΟΔΟΣ
300 \u{212A} Kelvin, 5 \u{212B}ngström, \u{2126} ohm
日本語のテキスト、名前は「検索」です。
Данные и ДАННЫЕ и данные
emoji 🙂🙃🙂 and a family 👨‍👩‍👧
İstanbul ısı I i
tab\there and  two  spaces
";

/// The fixture's files, by path. Binary and other unsearchable contents included.
fn corpus(rng: &mut Rng) -> BTreeMap<String, Vec<u8>> {
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    for i in 0..12 {
        let lines = 20 + rng.below(50);
        files.insert(format!("src/mod{i}.rs"), source(rng, lines).into_bytes());
    }
    files.insert(
        "src/deep/nested/leaf.rs".into(),
        source(rng, 30).into_bytes(),
    );
    files.insert("docs/unicode.md".into(), UNICODE.as_bytes().to_vec());
    files.insert(
        "docs/crlf.txt".into(),
        b"first price line\r\nsecond quote line\r\n\r\nlast line with price\r\n".to_vec(),
    );
    files.insert(
        "docs/no_newline.txt".into(),
        b"one\ntwo price\nthree without an end".to_vec(),
    );
    let shared = source(rng, 25).into_bytes();
    files.insert("dup/one.txt".into(), shared.clone());
    files.insert("dup/two.txt".into(), shared);
    files.insert("empty.txt".into(), Vec::new());
    // One spelling per file: a case-insensitive query for the other spelling finds the
    // file only if the index folds as the regex engine does (long s, final sigma, the
    // micro sign, the Kelvin sign).
    files.insert(
        "fold/long_s.txt".into(),
        "die \u{17f}tra\u{17f}\u{17f}e i\u{17f}t lang\n"
            .as_bytes()
            .to_vec(),
    );
    files.insert(
        "fold/final_sigma.txt".into(),
        "\u{3bf} \u{3bb}\u{3bf}\u{3b3}\u{3bf}\u{3c2}\n"
            .as_bytes()
            .to_vec(),
    );
    files.insert("fold/micro.txt".into(), "5 \u{b5}mol\n".as_bytes().to_vec());
    files.insert(
        "fold/kelvin.txt".into(),
        "77 \u{212a}elvin\n".as_bytes().to_vec(),
    );
    // Letters that were given case after the fold table inside SQLite was made: a
    // rounded Cyrillic ve (equal to an ordinary one), Georgian and Cherokee capitals.
    for (path, text) in [
        ("fold/rounded_ve.txt", "\u{1c80}\u{43e}\u{434}\u{430}\n"),
        ("fold/mtavruli.txt", "\u{1c90}\u{1c91}\u{1c92}\u{1c93}\n"),
        ("fold/cherokee.txt", "\u{13a0}\u{13a1}\u{13a2}\u{13a3}\n"),
    ] {
        files.insert(path.into(), text.as_bytes().to_vec());
    }
    // Every trigram of "abcde" and of "price_lookup" without either string.
    files.insert(
        "near/miss.txt".into(),
        b"abcd bcde\nprice_ rice_l ice_lo ce_loo e_look _looku lookup\n".to_vec(),
    );
    files.insert(
        "bin/data.bin".into(),
        b"\x7fELF\x00\x01price\x00quote".to_vec(),
    );
    files.insert(
        "legacy/latin1.txt".into(),
        b"caf\xe9 price quote\n".to_vec(),
    );
    let mut huge = Vec::new();
    while huge.len() as u64 <= MAX_TEXT {
        huge.extend_from_slice(b"price quote oversize filler line\n");
    }
    files.insert("big/huge.txt".into(), huge);
    // Text by the indexer's rule: the NUL is past the first 8000 bytes.
    let mut late_nul = b"start price\n".to_vec();
    late_nul.extend(std::iter::repeat_n(b"filler line of text\n", 420).flatten());
    late_nul.extend_from_slice(b"before\0after quote\nvery last price line\n");
    assert!(late_nul.len() > 8000 && (late_nul.len() as u64) < MAX_TEXT);
    files.insert("odd/late_nul.txt".into(), late_nul);
    files
}

fn write_all(repo: &TestRepo, files: &BTreeMap<String, Vec<u8>>) {
    for (path, bytes) in files {
        repo.write(path, bytes);
    }
}

/// The searchable texts of a corpus.
fn texts(files: &BTreeMap<String, Vec<u8>>) -> Vec<(&str, &str)> {
    files
        .iter()
        .filter(|(_, bytes)| text::classify(bytes, MAX_TEXT).is_none())
        .filter_map(|(path, bytes)| Some((path.as_str(), std::str::from_utf8(bytes).ok()?)))
        .filter(|(_, text)| !text.is_empty())
        .collect()
}

fn pattern(query: impl Into<String>, mode: SearchMode, case_sensitive: bool) -> Pattern {
    Pattern {
        query: query.into(),
        mode,
        case_sensitive,
    }
}

/// A run of `len` characters cut out of a line of the corpus.
fn snippet(rng: &mut Rng, texts: &[(&str, &str)], max_len: usize) -> String {
    for _ in 0..50 {
        let (_, text) = rng.pick(texts);
        let lines: Vec<&str> = text.lines().filter(|l| !l.is_empty()).collect();
        if lines.is_empty() {
            continue;
        }
        let chars: Vec<char> = rng.pick(&lines).chars().collect();
        let start = rng.below(chars.len());
        let len = 1 + rng.below(max_len.min(chars.len() - start));
        return chars[start..start + len].iter().collect();
    }
    "price".to_string()
}

fn word(rng: &mut Rng, texts: &[(&str, &str)]) -> String {
    for _ in 0..50 {
        let (_, text) = rng.pick(texts);
        let words: Vec<&str> = text.split_whitespace().collect();
        if !words.is_empty() {
            return rng.pick(&words).to_string();
        }
    }
    "quote".to_string()
}

fn recase(rng: &mut Rng, s: String) -> String {
    match rng.below(4) {
        0 => s.to_uppercase(),
        1 => s.to_lowercase(),
        _ => s,
    }
}

/// Regular expressions that are always tried, chosen for the planner's edge cases:
/// nothing to require, things it gives up on, classes, anchors, scripts.
const FIXED_REGEXES: &[&str] = &[
    r"fn \w+\(",
    r"^\s*$",
    r"^$",
    r"[0-9]+",
    r"(?i)PRICE",
    r"(?i)strasse",
    r"(?i)σοφοσ",
    "(?i)\u{39b}\u{39f}\u{393}\u{39f}\u{3a3}",
    "(?i)\u{3bc}MOL",
    "(?i)ist lang",
    "(?i)KELVIN",
    "(?i)\u{432}\u{43e}\u{434}\u{430}",
    "(?i)\u{10d0}\u{10d1}\u{10d2}\u{10d3}",
    "(?i)\u{ab70}\u{ab71}\u{ab72}\u{ab73}",
    r"\S+@\S+",
    r"x*",
    r".",
    r".*",
    r"\p{Greek}+",
    r"\p{Han}{2,}",
    r"[[:upper:]]{3,}",
    r"\x66n ",
    r"\u{43}onfig",
    r"(?x) fn \s+ price",
    r"price_(lookup|max)|quote_total",
    r"(get|set)_price",
    r"(?:abcd)+e",
    r"abcde",
    r"abcd bcde",
    r"price_lookup",
    r"\bid\b",
    r"\bprice\b.*\bquote\b",
    r"^use crate::",
    r"\{$",
    r"line$",
    r"\tprice\t",
    r"before.after",
    r"k elvin|\u{212A} kelvin",
    r"(?i)k kelvin",
    r"(?i)ångström",
    r"(?-i)STRASSE",
    r"[^\x00-\x7F]{4,}",
    r"🙂🙃",
    r"名前|данные",
    r"(price){2}",
    r"e{2,}",
    r"\\",
    r"\.example",
    r#""[a-zß-öσ-ω]+ [a-z_]+" =>"#,
];

fn queries(seed: u64, files: &BTreeMap<String, Vec<u8>>) -> Vec<Pattern> {
    let texts = texts(files);
    let mut rng = Rng(seed);
    let mut out = Vec::new();
    // Literals: snippets of the text, some with the case changed.
    for _ in 0..70 {
        let s = snippet(&mut rng, &texts, 12);
        let s = recase(&mut rng, s);
        out.push(pattern(s, SearchMode::Literal, rng.below(2) == 0));
    }
    // Short literals: no trigram, so the whole tree is scanned.
    for _ in 0..20 {
        let s = snippet(&mut rng, &texts, 2);
        out.push(pattern(s, SearchMode::Literal, rng.below(2) == 0));
    }
    // Literals that are in no file.
    for absent in [
        "price_lookup_absent",
        "abcde",
        "zzzzzz",
        "ΣΟΦΟΣΣ",
        "quote\nprice",
    ] {
        out.push(pattern(absent, SearchMode::Literal, false));
    }
    // Regular expressions built from snippets.
    for _ in 0..50 {
        let a = regex::escape(&snippet(&mut rng, &texts, 8));
        let b = regex::escape(&snippet(&mut rng, &texts, 8));
        let w = regex::escape(&word(&mut rng, &texts));
        let source = match rng.below(9) {
            0 => format!("{a}.*{b}"),
            1 => format!("({a}|{b})"),
            2 => format!("{a}|{b}|{w}"),
            3 => format!(r"\b{w}\b"),
            4 => format!("^{a}"),
            5 => format!("{a}$"),
            6 => format!(r"{a}\s+\S*{b}?"),
            7 => format!("(?i){w}.{{0,3}}{a}"),
            _ => format!(r"{a}[^ ]+"),
        };
        out.push(pattern(source, SearchMode::Regex, rng.below(2) == 0));
    }
    for source in FIXED_REGEXES {
        for case_sensitive in [true, false] {
            out.push(pattern(*source, SearchMode::Regex, case_sensitive));
        }
    }
    // Words: one to three, from one file (so that it can match) or from anywhere.
    for _ in 0..40 {
        let n = 1 + rng.below(3);
        let words: Vec<String> = if rng.below(3) > 0 {
            let (_, text) = rng.pick(&texts);
            let all: Vec<&str> = text.split_whitespace().collect();
            (0..n).map(|_| rng.pick(&all).to_string()).collect()
        } else {
            (0..n).map(|_| word(&mut rng, &texts)).collect()
        };
        let joined = words.join(if rng.below(4) == 0 { "\t " } else { " " });
        let query = recase(&mut rng, joined);
        out.push(pattern(query, SearchMode::Words, rng.below(3) == 0));
    }
    for fixed in [
        "price quote",
        "id x",
        "ok",
        "PRICE absent_word",
        "σοφός price",
        "straße",
        "STRASSE LANG",
        "\u{3bb}\u{3bf}\u{3b3}\u{3bf}\u{3c3}",
        "kelvin 77",
        "\u{412}\u{41e}\u{414}\u{410}",
        "\u{10d0}\u{10d1}\u{10d2}\u{10d3}",
    ] {
        out.push(pattern(fixed, SearchMode::Words, false));
        out.push(pattern(fixed, SearchMode::Literal, false));
    }
    out
}

fn pairs(found: &text::CodeSearch) -> Vec<(String, u32)> {
    found
        .files
        .iter()
        .flat_map(|f| f.lines.iter().map(|l| (f.path.clone(), l.line)))
        .collect()
}

fn hit_pair(hit: &Hit) -> (String, u32) {
    match &hit.loc {
        Loc::Code(loc) => (
            loc.path.clone(),
            loc.lines.expect("a code hit has a line")[0],
        ),
        other => panic!("a code search returned {other:?}"),
    }
}

/// What one comparison run saw, so that a test can say the run was not empty.
#[derive(Debug, Default)]
struct Tally {
    queries: usize,
    with_hits: usize,
    hits: usize,
    fallbacks: usize,
    selective: usize,
    unindexed: u64,
}

/// Runs every query through the index and through the oracle at `commit` and compares.
fn compare(view: &RepoView, head: &Head, as_of: Option<Oid>, queries: &[Pattern]) -> Tally {
    let commit = as_of.unwrap_or(head.commit);
    let mut tally = Tally::default();
    for p in queries {
        let query = CodeQuery {
            pattern: p.clone(),
            as_of,
            limit: usize::MAX,
            ..CodeQuery::default()
        };
        let found = match text::collect(view, head, &query) {
            Ok(found) => found,
            Err(e) => {
                // The only refusal is a pattern that does not compile, and then the
                // oracle refuses it too.
                assert_eq!(e.code(), "invalid_argument", "{p:?}");
                assert!(text::oracle(&view.mirror, &commit, p, None, MAX_TEXT).is_err());
                continue;
            }
        };
        let want = text::oracle(&view.mirror, &commit, p, None, MAX_TEXT).unwrap();
        assert_eq!(pairs(&found), want, "index and oracle differ for {p:?}");
        assert_eq!(found.commit, commit);
        assert_eq!(found.stats.matched_lines as usize, want.len());

        // The public entry point returns the same lines, ranked.
        let hits = text::search(view, head, &query).unwrap();
        let mut from_hits: Vec<(String, u32)> = hits.iter().map(hit_pair).collect();
        from_hits.sort();
        assert_eq!(from_hits, want, "search() differs for {p:?}");
        assert!(
            hits.windows(2).all(|w| {
                w[0].score > w[1].score
                    || (w[0].score == w[1].score && hit_pair(&w[0]) < hit_pair(&w[1]))
            }),
            "hits are in contract order for {p:?}"
        );

        tally.queries += 1;
        tally.hits += want.len();
        tally.with_hits += usize::from(!want.is_empty());
        tally.fallbacks += usize::from(found.stats.fallback);
        tally.selective += usize::from(!found.stats.fallback);
        tally.unindexed += found.stats.unindexed;
    }
    tally
}

fn assert_exercised(tally: &Tally) {
    assert!(tally.queries >= 250, "{tally:?}");
    assert!(
        tally.with_hits >= 150,
        "most queries find something: {tally:?}"
    );
    assert!(tally.hits >= 2000, "{tally:?}");
    assert!(tally.fallbacks >= 30, "scans were exercised: {tally:?}");
    assert!(tally.selective >= 150, "the index was exercised: {tally:?}");
}

/// Every hit of a few queries as JSON, the form in which answers are compared between
/// an index that followed pushes and one built from nothing.
fn answers(view: &RepoView, head: &Head, queries: &[Pattern]) -> Vec<String> {
    queries
        .iter()
        .map(|p| {
            let query = CodeQuery {
                pattern: p.clone(),
                limit: 50,
                detailed: true,
                ..CodeQuery::default()
            };
            match text::search(view, head, &query) {
                Ok(hits) => serde_json::to_string(&hits).unwrap(),
                Err(e) => e.to_json().to_string(),
            }
        })
        .collect()
}

#[test]
fn index_search_equals_the_oracle_through_an_index_life() {
    let tmp = tempfile::tempdir().unwrap();
    let mut rng = Rng(0xC0FF_EE00_1234_5678);
    let mut files = corpus(&mut rng);
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    write_all(&repo, &files);
    repo.symlink("link-to-leaf", "src/deep/nested/leaf.rs");
    let first = repo.commit("First tree");

    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &config(&[(REPO, &repo, "[\"HEAD\"]")]),
    );
    sync(&t);

    // 1. A fresh index.
    let first_queries = queries(1, &files);
    {
        let view = RepoView::open(&t.root, REPO).unwrap();
        let head = view.default_head().clone();
        assert_eq!(head.commit, first);
        assert_exercised(&compare(&view, &head, None, &first_queries));
    }

    // 2. A push: files change, appear, vanish and move; the index follows it.
    let changed = source(&mut rng, 40) + "a brand new marker_line_xyz\n";
    files.insert("src/mod0.rs".into(), changed.into_bytes());
    files.insert("src/added.rs".into(), source(&mut rng, 35).into_bytes());
    let moved = files.remove("src/mod1.rs").unwrap();
    repo.remove("src/mod1.rs");
    files.insert("moved/mod1.rs".into(), moved);
    files.remove("dup/two.txt");
    repo.remove("dup/two.txt");
    files.remove("docs/crlf.txt");
    repo.remove("docs/crlf.txt");
    let mut unicode = files["docs/unicode.md"].clone();
    unicode.extend_from_slice("neue Zeile: Ärger mit ÄRGER, ǅungla ǆungla\n".as_bytes());
    files.insert("docs/unicode.md".into(), unicode);
    write_all(&repo, &files);
    let second = repo.commit("Second tree");
    sync(&t);

    let mut second_queries = queries(2, &files);
    second_queries.extend(first_queries.iter().take(120).cloned());
    second_queries.push(pattern("marker_line_xyz", SearchMode::Literal, true));
    let sample: Vec<Pattern> = second_queries.iter().step_by(7).cloned().collect();
    let incremental_answers;
    {
        let view = RepoView::open(&t.root, REPO).unwrap();
        let head = view.default_head().clone();
        assert_eq!(head.commit, second);
        assert_exercised(&compare(&view, &head, None, &second_queries));
        incremental_answers = answers(&view, &head, &sample);

        // 3. The first tree is no longer an indexed head: `as_of` reads it from git,
        //    through the index where the content is still there and directly where not.
        let tally = compare(&view, &head, Some(first), &first_queries);
        assert_exercised(&tally);
        assert!(
            tally.unindexed > 0,
            "some old contents left the index: {tally:?}"
        );
        // `as_of` at the indexed head is the head.
        let same = compare(&view, &head, Some(second), &sample);
        assert_eq!(same.unindexed, 0);
    }

    // 4. Delete the index and rebuild it: the same matches and the same answers.
    std::fs::remove_dir_all(t.root.index_dir()).unwrap();
    sync(&t);
    {
        let view = RepoView::open(&t.root, REPO).unwrap();
        let head = view.default_head().clone();
        assert_exercised(&compare(&view, &head, None, &second_queries));
        assert_eq!(
            answers(&view, &head, &sample),
            incremental_answers,
            "a rebuilt index gives the answers the incremental one gave"
        );
        compare(&view, &head, Some(first), &sample);
    }
}

#[test]
fn unsearchable_contents_are_counted_and_never_hit() {
    let tmp = tempfile::tempdir().unwrap();
    let mut rng = Rng(5);
    let files = corpus(&mut rng);
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    write_all(&repo, &files);
    let first = repo.commit("Tree");
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &config(&[(REPO, &repo, "[\"HEAD\"]")]),
    );
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    let synced = &report.repos[0];
    assert_eq!(
        (
            synced.skipped_binary,
            synced.skipped_oversize,
            synced.skipped_not_utf8
        ),
        (1, 1, 1)
    );

    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let (text_blobs, lines): (i64, i64) = view
        .conn
        .query_row(
            "SELECT count(*), sum(lines) FROM blob WHERE text = 1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    let all_blobs: i64 = view
        .conn
        .query_row("SELECT count(*) FROM blob", [], |r| r.get(0))
        .unwrap();
    assert_eq!(all_blobs - text_blobs, 3);
    let docs: i64 = view
        .conn
        .query_row("SELECT count(*) FROM blob_text_docsize", [], |r| r.get(0))
        .unwrap();
    assert_eq!(docs, text_blobs, "one posting list entry per text content");
    let expected_lines: u64 = texts(&files)
        .iter()
        .filter(|(path, _)| *path != "dup/two.txt")
        .map(|(_, text)| text::count_lines(text.as_bytes()))
        .sum();
    assert_eq!(lines as u64, expected_lines);

    // "price" is in the binary, the Latin-1 and the oversize file too.
    let query = CodeQuery {
        pattern: pattern("price", SearchMode::Literal, true),
        limit: usize::MAX,
        ..CodeQuery::default()
    };
    let found = text::collect(&view, &head, &query).unwrap();
    for skipped in ["bin/data.bin", "legacy/latin1.txt", "big/huge.txt"] {
        assert!(found.files.iter().all(|f| f.path != skipped), "{skipped}");
    }
    assert!(found.files.iter().any(|f| f.path == "odd/late_nul.txt"));
    assert!(!found.stats.fallback);
    assert_eq!(found.stats.unindexed, 0);

    // The same tree read from git (a second commit makes the first an old one): the
    // three are skipped again, and counted by reason.
    repo.write("only-new.txt", "nothing\n");
    repo.remove("src/mod3.rs");
    for path in ["bin/data.bin", "legacy/latin1.txt", "big/huge.txt"] {
        let mut bytes = files[path].clone();
        bytes.extend_from_slice(b" changed\n");
        repo.write(path, bytes);
    }
    repo.commit("Second");
    sync(&t);
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let old = CodeQuery {
        as_of: Some(first),
        ..query.clone()
    };
    let found = text::collect(&view, &head, &old).unwrap();
    assert_eq!(
        (
            found.stats.skipped_binary,
            found.stats.skipped_oversize,
            found.stats.skipped_not_utf8
        ),
        (1, 1, 1)
    );
    assert_eq!(found.stats.unindexed, 1, "src/mod3.rs left the index");
    assert_eq!(
        pairs(&found),
        text::oracle(&view.mirror, &first, &query.pattern, None, MAX_TEXT).unwrap()
    );
    for file in &found.files {
        assert_eq!(file.indexed, file.path != "src/mod3.rs", "{}", file.path);
    }
}

const PRICE_RS: &str = "\
use crate::quote::Quote;

/// Looks a price up.
#[inline]
pub fn price_lookup(q: &Quote) -> u32 {
    q.base + price_adjust(q)
}

fn price_adjust(q: &Quote) -> u32 {
    q.extra
}
";

const MAIN_RS: &str = "\
mod price;
mod quote;

fn main() {
    let q = quote::Quote { base: 1, extra: 2 };
    println!(\"{}\", price::price_lookup(&q));
    println!(\"{}\", price::price_lookup(&q) + 1);
}
";

/// A repository with code, a second branch, and a root that tracks both.
fn code_fixture(tmp: &std::path::Path) -> (TestRepo, TestRoot, Oid) {
    let mut repo = TestRepo::init(tmp.join("upstream"));
    repo.write("src/price.rs", PRICE_RS);
    repo.write("src/main.rs", MAIN_RS);
    repo.write(
        "src/quote.rs",
        "pub struct Quote {\n    pub base: u32,\n    pub extra: u32,\n}\n",
    );
    repo.write(
        "README.md",
        "# Demo\n\nCall `price_lookup` to look a price up.\n",
    );
    repo.write(
        "docs/price_lookup.md",
        "How the lookup works.\nIt is cached.\nprice_lookup is pure.\n",
    );
    repo.write(
        "copy/README.md",
        "# Demo\n\nCall `price_lookup` to look a price up.\n",
    );
    let main = repo.commit("Code");
    repo.branch("dev");
    repo.checkout("dev");
    repo.write("src/dev_only.rs", "fn dev_price_lookup() {}\n");
    repo.commit("Dev work");
    repo.checkout("main");
    let t = TestRoot::with_config(
        tmp.join("root"),
        &config(&[(REPO, &repo, "[\"HEAD\", \"dev\"]")]),
    );
    sync(&t);
    (repo, t, main)
}

fn code_loc(hit: &Hit) -> &exograph::mcp::types::CodeLoc {
    match &hit.loc {
        Loc::Code(loc) => loc,
        other => panic!("not a code location: {other:?}"),
    }
}

fn words(query: &str) -> CodeQuery {
    CodeQuery {
        pattern: pattern(query, SearchMode::Words, false),
        limit: 20,
        ..CodeQuery::default()
    }
}

#[test]
fn hits_carry_locations_text_symbols_and_references() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, t, main) = code_fixture(tmp.path());
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    assert_eq!(head.commit, main);

    let concise = text::search(&view, &head, &words("price_lookup")).unwrap();
    let listed: Vec<(String, u32)> = concise.iter().map(hit_pair).collect();
    assert_eq!(
        listed[0],
        ("src/price.rs".to_string(), 5),
        "the definition leads, on the line that names it and not on its doc comment"
    );
    assert_eq!(
        listed[1],
        ("docs/price_lookup.md".to_string(), 3),
        "then the file named after the query"
    );
    let mut sorted = listed.clone();
    sorted.sort();
    assert_eq!(
        sorted,
        [
            ("README.md".to_string(), 3),
            ("copy/README.md".to_string(), 3),
            ("docs/price_lookup.md".to_string(), 3),
            ("src/main.rs".to_string(), 6),
            ("src/main.rs".to_string(), 7),
            ("src/price.rs".to_string(), 5),
        ],
        "one content at two paths is two hits"
    );
    let top = &concise[0];
    let loc = code_loc(top);
    assert_eq!(loc.repo, REPO);
    assert_eq!(loc.commit, main);
    assert_eq!(loc.lines, Some([5, 5]));
    assert_eq!(loc.symbol.as_deref(), Some("price_lookup"));
    assert_eq!(
        (top.refs, top.tier),
        (Some(2), Some(2)),
        "two edges, best tier 2"
    );
    assert!(top.text.is_none() && top.signature.is_none(), "concise");
    assert!(concise.iter().all(|h| h.scope.as_str() == "code"));
    // A line inside main() names its enclosing symbol; main has no references.
    let in_main = concise
        .iter()
        .find(|h| hit_pair(h).0 == "src/main.rs")
        .unwrap();
    assert_eq!(code_loc(in_main).symbol.as_deref(), Some("main"));
    assert_eq!((in_main.refs, in_main.tier), (None, None));
    let readme = concise
        .iter()
        .find(|h| hit_pair(h).0 == "README.md")
        .unwrap();
    assert_eq!(code_loc(readme).symbol, None);

    let detailed = text::search(
        &view,
        &head,
        &CodeQuery {
            detailed: true,
            ..words("price_lookup")
        },
    )
    .unwrap();
    assert_eq!(detailed.len(), concise.len());
    assert_eq!(
        detailed[0].text.as_deref(),
        Some(&["pub fn price_lookup(q: &Quote) -> u32 {".to_string()][..])
    );
    assert_eq!(
        detailed[0].signature.as_deref(),
        Some("pub fn price_lookup(q: &Quote) -> u32")
    );
    for (d, c) in detailed.iter().zip(&concise) {
        assert_eq!((d.loc.clone(), d.score), (c.loc.clone(), c.score));
        let (path, line) = hit_pair(d);
        let file = std::fs::read_to_string(repo.path().join(&path)).unwrap();
        assert_eq!(
            d.text.as_ref().unwrap()[0],
            file.lines().nth(line as usize - 1).unwrap(),
            "verbatim"
        );
    }

    // No integer id leaves the process.
    let json = serde_json::to_value(&detailed).unwrap();
    let keys: Vec<&String> = json[0].as_object().unwrap().keys().collect();
    assert_eq!(
        keys,
        ["loc", "refs", "scope", "score", "signature", "text", "tier"]
    );

    // limit: the first hits of the same order.
    let two = text::search(
        &view,
        &head,
        &CodeQuery {
            limit: 2,
            ..words("price_lookup")
        },
    )
    .unwrap();
    assert_eq!(two, concise[..2]);
    assert!(
        text::search(
            &view,
            &head,
            &CodeQuery {
                limit: 0,
                ..words("price_lookup")
            }
        )
        .unwrap()
        .is_empty()
    );
}

#[test]
fn filters_narrow_the_hits() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t, main) = code_fixture(tmp.path());
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let run = |query: &CodeQuery| -> Vec<(String, u32)> {
        let mut found: Vec<(String, u32)> = text::search(&view, &head, query)
            .unwrap()
            .iter()
            .map(hit_pair)
            .collect();
        found.sort();
        found
    };
    let at = |rows: &[(&str, u32)]| -> Vec<(String, u32)> {
        rows.iter().map(|(p, l)| (p.to_string(), *l)).collect()
    };

    // path
    let in_src = CodeQuery {
        path: Some("src".into()),
        ..words("price_lookup")
    };
    assert_eq!(
        run(&in_src),
        at(&[("src/main.rs", 6), ("src/main.rs", 7), ("src/price.rs", 5)])
    );
    let md = CodeQuery {
        path: Some("**/*.md".into()),
        ..words("price_lookup")
    };
    assert_eq!(
        run(&md),
        at(&[
            ("README.md", 3),
            ("copy/README.md", 3),
            ("docs/price_lookup.md", 3)
        ])
    );
    let none = CodeQuery {
        path: Some("nowhere/**".into()),
        ..words("price_lookup")
    };
    assert!(run(&none).is_empty());
    // The oracle applies the same filter.
    assert_eq!(
        run(&in_src),
        text::oracle(&view.mirror, &main, &in_src.pattern, Some("src"), MAX_TEXT).unwrap()
    );

    // lang
    let rust = CodeQuery {
        langs: vec!["rust".into()],
        ..words("price_lookup")
    };
    assert_eq!(
        run(&rust),
        at(&[("src/main.rs", 6), ("src/main.rs", 7), ("src/price.rs", 5)])
    );
    let either = CodeQuery {
        langs: vec!["go".into(), "rust".into()],
        ..words("price_lookup")
    };
    assert_eq!(run(&either).len(), 3);
    // Markdown has no parser, so its files have no language to match.
    let markdown = CodeQuery {
        langs: vec!["markdown".into()],
        ..words("price_lookup")
    };
    assert!(run(&markdown).is_empty());
    let go = CodeQuery {
        langs: vec!["go".into()],
        ..words("price_lookup")
    };
    assert!(run(&go).is_empty());

    // kind: only lines that define a symbol of that kind.
    let functions = CodeQuery {
        kinds: vec!["function".into()],
        ..words("price")
    };
    assert_eq!(
        run(&functions),
        at(&[("src/price.rs", 5), ("src/price.rs", 9)])
    );
    let structs = CodeQuery {
        kinds: vec!["struct".into()],
        ..words("price")
    };
    assert!(run(&structs).is_empty());

    // ref: the other tracked branch has one more file.
    let dev = view.head(Some("dev")).unwrap().clone();
    let on_dev = text::search(&view, &dev, &words("dev_price_lookup")).unwrap();
    assert_eq!(
        on_dev.iter().map(hit_pair).collect::<Vec<_>>(),
        at(&[("src/dev_only.rs", 1)])
    );
    assert_eq!(code_loc(&on_dev[0]).commit, dev.commit);
    assert!(
        text::search(&view, &head, &words("dev_price_lookup"))
            .unwrap()
            .is_empty()
    );
    // `as_of` the head of the other tracked ref is answered from that ref's rows.
    let via_as_of = text::collect(
        &view,
        &head,
        &CodeQuery {
            as_of: Some(dev.commit),
            ..words("dev_price_lookup")
        },
    )
    .unwrap();
    assert_eq!(pairs(&via_as_of), at(&[("src/dev_only.rs", 1)]));
    assert_eq!(via_as_of.stats.unindexed, 0);
    assert_eq!(via_as_of.commit, dev.commit);

    // Refusals.
    let bad = CodeQuery {
        pattern: pattern("(unclosed", SearchMode::Regex, false),
        ..CodeQuery::default()
    };
    let err = text::search(&view, &head, &bad).unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
    assert_eq!(err.to_json()["error"]["field"], "query");
    assert_eq!(
        text::search(&view, &head, &CodeQuery::default())
            .unwrap_err()
            .code(),
        "invalid_argument",
        "an empty query"
    );
    let unknown = Oid::from_bytes(&[7; 20]).unwrap();
    let err = text::search(
        &view,
        &head,
        &CodeQuery {
            as_of: Some(unknown),
            ..words("price")
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "not_found", "a commit the mirror does not have");
}

/// A hook that answers from a table, to show the definition boost works for contents
/// the shard holds no symbols for.
struct FakeSyntax;

impl SyntaxHook for FakeSyntax {
    fn symbols(&self, file: &text::HookFile<'_>) -> exograph::Result<Vec<text::SymSpan>> {
        Ok(file
            .text
            .lines()
            .enumerate()
            .filter_map(|(i, line)| {
                let name = line.strip_prefix("fn ")?.split('(').next()?;
                Some(text::SymSpan {
                    local_id: i as u32,
                    kind: "function".into(),
                    name: name.into(),
                    qname: name.into(),
                    start_line: i as u32 + 1,
                    end_line: i as u32 + 1,
                    signature: Some(line.trim_end_matches(" {}").to_string()),
                })
            })
            .collect())
    }

    fn lang(&self, path: &str, _text: &str) -> Option<String> {
        path.ends_with(".rs").then(|| "rust".to_string())
    }
}

#[test]
fn the_syntax_hook_feeds_boost_language_and_kind() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write(
        "a.rs",
        "// calls render twice: render, render\nfn other() {}\n",
    );
    repo.write("b.rs", "fn render() {}\n// unrelated\n");
    repo.write("c.txt", "render\n");
    let old = repo.commit("Old");
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &config(&[(REPO, &repo, "[\"HEAD\"]")]),
    );
    sync(&t);
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();

    let query = words("render");
    let plain = text::collect_with(&view, &head, &query, &text::NoSyntax).unwrap();
    let order = |found: &text::CodeSearch| -> Vec<(String, u32)> {
        let searches = std::slice::from_ref(found);
        text::rank(searches)
            .iter()
            .map(|r| {
                let f = &found.files[r.file];
                (f.path.clone(), f.lines[r.line].line)
            })
            .collect()
    };
    assert_eq!(
        order(&plain),
        [
            ("c.txt".to_string(), 1),
            ("a.rs".to_string(), 1),
            ("b.rs".to_string(), 1)
        ],
        "without symbols: the shortest file first, then by path"
    );
    // The default hook reads the rows the syntax stage wrote for the indexed contents.
    let real = text::collect(&view, &head, &query).unwrap();
    assert_eq!(
        order(&real)[0],
        ("b.rs".to_string(), 1),
        "with the real symbols the definition leads"
    );
    let hooked = text::collect_with(&view, &head, &query, &FakeSyntax).unwrap();
    assert_eq!(
        order(&hooked)[0],
        ("b.rs".to_string(), 1),
        "with the hook the definition leads"
    );
    assert_eq!(
        real.files, hooked.files,
        "the stand-in agrees with the parser"
    );
    let def = &hooked.files.iter().find(|f| f.path == "b.rs").unwrap();
    assert_eq!(def.symbols[0].kind, "function");
    assert_eq!(def.lines[0].def, Some(0));
    assert!(def.lines[0].named);
    let hits = text::hits(
        std::slice::from_ref(&hooked),
        &[&view],
        &text::rank(std::slice::from_ref(&hooked))[..1],
        true,
    )
    .unwrap();
    assert_eq!(code_loc(&hits[0]).symbol.as_deref(), Some("render"));
    assert_eq!(hits[0].signature.as_deref(), Some("fn render()"));
    assert_eq!(
        hits[0].text.as_deref(),
        Some(&["fn render() {}".to_string()][..])
    );

    // Contents outside the index (an `as_of` tree) get their language from the hook.
    repo.write("a.rs", "// rewritten\n");
    repo.write("b.rs", "// rewritten too\n");
    repo.commit("New");
    sync(&t);
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let old_rust = CodeQuery {
        as_of: Some(old),
        langs: vec!["rust".into()],
        ..words("render")
    };
    let found = text::collect_with(&view, &head, &old_rust, &FakeSyntax).unwrap();
    assert_eq!(
        found
            .files
            .iter()
            .map(|f| f.path.as_str())
            .collect::<Vec<_>>(),
        ["a.rs", "b.rs"]
    );
    assert!(
        found
            .files
            .iter()
            .all(|f| !f.indexed && f.lang.as_deref() == Some("rust"))
    );
    assert_eq!(found.stats.unindexed, 2);
    let kinds = CodeQuery {
        kinds: vec!["function".into()],
        ..old_rust.clone()
    };
    let found = text::collect_with(&view, &head, &kinds, &FakeSyntax).unwrap();
    assert_eq!(pairs(&found), [("b.rs".to_string(), 1)]);
    // The default hook asks the syntax module about them, and gives the same answers.
    let real = text::collect(&view, &head, &old_rust).unwrap();
    assert_eq!(
        real.files
            .iter()
            .map(|f| f.path.as_str())
            .collect::<Vec<_>>(),
        ["a.rs", "b.rs"]
    );
    assert!(
        real.files
            .iter()
            .all(|f| !f.indexed && f.lang.as_deref() == Some("rust"))
    );
    let real = text::collect(&view, &head, &kinds).unwrap();
    assert_eq!(pairs(&real), [("b.rs".to_string(), 1)]);
    let def = &real.files[0];
    assert_eq!(
        (def.symbols[0].kind.as_str(), def.symbols[0].name.as_str()),
        ("function", "render")
    );
    assert_eq!(def.lines[0].def, Some(0));
}

#[test]
fn several_repositories_are_ranked_paged_and_grouped_together() {
    let tmp = tempfile::tempdir().unwrap();
    let mut one = TestRepo::init(tmp.path().join("one"));
    one.write(
        "src/ledger.rs",
        "fn ledger() {}\n// ledger entry\n// ledger total\n",
    );
    one.write("notes.txt", "the ledger\n");
    one.commit("One");
    let mut two = TestRepo::init(tmp.path().join("two"));
    two.write(
        "src/ledger.rs",
        "fn ledger() {}\n// ledger entry\n// ledger total\n",
    );
    two.write("lib/books.py", "ledger = []\nledger.append(1)\n");
    two.commit("Two");
    let (id_one, id_two) = ("example.test/acme/one", "example.test/acme/two");
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &config(&[(id_two, &two, "[\"HEAD\"]"), (id_one, &one, "[\"HEAD\"]")]),
    );
    sync(&t);
    let views = [
        RepoView::open(&t.root, id_two).unwrap(),
        RepoView::open(&t.root, id_one).unwrap(),
    ];
    let query = CodeQuery {
        pattern: pattern("ledger", SearchMode::Literal, true),
        ..CodeQuery::default()
    };
    let searches: Vec<text::CodeSearch> = views
        .iter()
        .map(|v| text::collect(v, v.default_head(), &query).unwrap())
        .collect();
    let view_refs: Vec<&RepoView> = views.iter().collect();
    let ranked = text::rank(&searches);
    assert_eq!(ranked.len(), 9);

    let all = text::hits(&searches, &view_refs, &ranked, false).unwrap();
    assert!(all.windows(2).all(|w| {
        let key = |h: &Hit| {
            let loc = code_loc(h);
            (loc.repo.clone(), loc.path.clone(), loc.lines)
        };
        w[0].score > w[1].score || (w[0].score == w[1].score && key(&w[0]) < key(&w[1]))
    }));
    // The same file in two repositories scores the same, and the tie goes by repository.
    let ledgers: Vec<&Hit> = all
        .iter()
        .filter(|h| code_loc(h).path == "src/ledger.rs" && code_loc(h).lines == Some([1, 1]))
        .collect();
    assert_eq!(ledgers.len(), 2);
    assert_eq!(ledgers[0].score, ledgers[1].score);
    assert_eq!(
        (
            code_loc(ledgers[0]).repo.as_str(),
            code_loc(ledgers[1]).repo.as_str()
        ),
        (id_one, id_two)
    );

    // Pages are slices of one order: read in any chunking, they give the same list.
    let mut paged = Vec::new();
    let mut offset = 0;
    loop {
        let (page, more) = text::page(&ranked, offset, 4);
        paged.extend(text::hits(&searches, &view_refs, page, false).unwrap());
        offset += page.len();
        if !more {
            break;
        }
    }
    assert_eq!(paged, all);
    assert_eq!(offset, 9);

    let counts = |by| -> Vec<(String, u64)> {
        text::groups(&searches, by)
            .into_iter()
            .map(|g| (g.key, g.count))
            .collect()
    };
    assert_eq!(
        counts(GroupBy::Repo),
        [(id_two.to_string(), 5), (id_one.to_string(), 4)]
    );
    assert_eq!(
        counts(GroupBy::Path),
        [
            ("src/ledger.rs".to_string(), 6),
            ("lib/books.py".to_string(), 2),
            ("notes.txt".to_string(), 1)
        ]
    );
    assert_eq!(
        counts(GroupBy::Lang),
        [
            ("rust".to_string(), 6),
            ("python".to_string(), 2),
            ("none".to_string(), 1)
        ],
        "the language the syntax stage recognised, and `none` for a plain text file"
    );
}

/// A trigram index that is not FTS5: the folded text of every document in a map, and
/// the definition of a candidate applied to each. It stands for the owned postings file
/// that may replace FTS5 one day.
#[derive(Default)]
struct NaiveIndex {
    docs: std::cell::RefCell<BTreeMap<i64, String>>,
}

impl text::TrigramIndex for NaiveIndex {
    fn add(&self, doc: i64, content: &str) -> exograph::Result<()> {
        self.docs
            .borrow_mut()
            .insert(doc, text::fold::fold_str(content));
        Ok(())
    }

    fn remove(&self, doc: i64) -> exograph::Result<()> {
        self.docs.borrow_mut().remove(&doc);
        Ok(())
    }

    fn candidates(&self, query: &text::TrigramQuery) -> exograph::Result<Option<Vec<i64>>> {
        if query.is_all() {
            return Ok(None);
        }
        Ok(Some(
            self.docs
                .borrow()
                .iter()
                .filter(|(_, folded)| query.accepts_folded(folded))
                .map(|(id, _)| *id)
                .collect(),
        ))
    }
}

#[test]
fn another_trigram_index_gives_the_same_search() {
    let tmp = tempfile::tempdir().unwrap();
    let mut rng = Rng(11);
    let files = corpus(&mut rng);
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    write_all(&repo, &files);
    repo.commit("Tree");
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &config(&[(REPO, &repo, "[\"HEAD\"]")]),
    );
    sync(&t);
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();

    // Fill the other index with what the shard indexed, under the same ids.
    let naive = NaiveIndex::default();
    let indexed: Vec<(i64, Oid)> = view
        .conn
        .prepare("SELECT id, oid FROM blob WHERE text = 1 ORDER BY id")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    use text::TrigramIndex;
    for (id, oid) in &indexed {
        let bytes = view.mirror.blob(oid).unwrap();
        naive
            .add(*id, std::str::from_utf8(&bytes).unwrap())
            .unwrap();
    }
    naive.add(i64::MAX, "removed again").unwrap();
    naive.remove(i64::MAX).unwrap();

    let fts5 = text::Fts5Trigram::new(&view.conn);
    let mut narrowed = 0;
    let mut exact = 0;
    for p in queries(3, &files) {
        let query = CodeQuery {
            pattern: p.clone(),
            ..CodeQuery::default()
        };
        let Ok(with_fts5) = text::collect(&view, &head, &query) else {
            continue;
        };
        let hook = text::IndexSyntax::new(&view.conn);
        let with_naive = text::collect_in(&view, &head, &query, &hook, &naive).unwrap();
        assert_eq!(with_naive.files, with_fts5.files, "{p:?}");
        let searches = [with_naive, with_fts5];
        assert_eq!(
            text::rank(&searches[..1])
                .iter()
                .map(|r| (r.file, r.line, r.score))
                .collect::<Vec<_>>(),
            text::rank(&searches[1..])
                .iter()
                .map(|r| (r.file, r.line, r.score))
                .collect::<Vec<_>>(),
            "the scores do not depend on the index: {p:?}"
        );
        // FTS5 may nominate more than the definition asks for, never less.
        let requirement = text::plan::plan(&p);
        if let (Some(a), Some(b)) = (
            naive.candidates(&requirement).unwrap(),
            fts5.candidates(&requirement).unwrap(),
        ) {
            assert!(a.iter().all(|id| b.contains(id)), "{p:?}");
            narrowed += 1;
            exact += usize::from(a == b);
        }
    }
    assert!(narrowed > 150, "{narrowed}");
    assert!(
        exact * 10 >= narrowed * 9,
        "FTS5 is close to the definition: {exact} of {narrowed} candidate lists are equal"
    );
}

#[test]
fn stats_say_how_a_query_was_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t, _main) = code_fixture(tmp.path());
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let stats = |p: Pattern| {
        text::collect(
            &view,
            &head,
            &CodeQuery {
                pattern: p,
                ..CodeQuery::default()
            },
        )
        .unwrap()
        .stats
    };
    let text_blobs: i64 = view
        .conn
        .query_row(
            "SELECT count(DISTINCT blob_id) FROM tree JOIN blob ON blob.id = blob_id
             WHERE ref_id = ?1 AND text = 1",
            [head.ref_id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(text_blobs, 5, "two of the six paths share a content");

    let selective = stats(pattern("price_adjust", SearchMode::Literal, true));
    assert!(!selective.fallback);
    assert_eq!((selective.candidates, selective.verified), (1, 1));
    assert_eq!((selective.matched_files, selective.matched_lines), (1, 2));

    let absent = stats(pattern("no_such_identifier", SearchMode::Literal, true));
    assert_eq!(
        (absent.candidates, absent.verified, absent.matched_files),
        (0, 0, 0)
    );

    let short = stats(pattern("q", SearchMode::Literal, true));
    assert!(short.fallback, "shorter than a trigram");
    assert_eq!(
        (short.candidates, short.verified),
        (0, 5),
        "every text content was read"
    );

    let loose = stats(pattern(r"\w+_\w+", SearchMode::Regex, true));
    assert!(loose.fallback, "no literal run to require");
    assert_eq!(loose.verified, 5);

    let anchored = stats(pattern(r"^fn price_\w+\(", SearchMode::Regex, true));
    assert!(!anchored.fallback);
    assert_eq!((anchored.candidates, anchored.matched_lines), (1, 1));

    // The dev branch's extra file is in the shard and not in this ref's tree: the index
    // nominates it and the tree drops it.
    let other_ref = stats(pattern("dev_price_lookup", SearchMode::Literal, true));
    assert_eq!((other_ref.candidates, other_ref.matched_files), (0, 0));
}
