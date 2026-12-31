//! Search over commits held in memory: the reference's `tests/text.rs` (the corpus and
//! the queries of its oracle test, the code fixture), its `annotate` tests, and the
//! tool layer's order, pages, groups and refusals.

use std::collections::BTreeMap;

use exo_code::{BlobSource, TextClass, blob_id};
use exo_regex::{Regex, escape};
use exo_text::index::TrigramIndex;
use exo_text::plan::{Pattern, SearchMode};
use exo_text::rank::{GroupBy, SymSpan};
use exo_text::store::MemSource;
use exo_text::verify::LineMatch;

use crate::collect::{CodeQuery, annotate, collect, definition_line};
use crate::glob::PathGlob;
use crate::hits::{Hit, Request, group_counts, hits, order, page, score_share, search};
use crate::index::{CodeIndex, text_batch};
use crate::matcher::{Matcher, engine_config};
use crate::repo::sync_text_dir;
use crate::testkit::{MemBlobs, REPO, Rng, commit_of, files_of, opened, opened_with, pattern};

// ---- the corpus of the reference's oracle test ---------------------------------------

const MAX_TEXT: u64 = 16 * 1024;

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
    // file only if the index folds as the regex engine does.
    for (path, text) in [
        (
            "fold/long_s.txt",
            "die \u{17f}tra\u{17f}\u{17f}e i\u{17f}t lang\n",
        ),
        (
            "fold/final_sigma.txt",
            "\u{3bf} \u{3bb}\u{3bf}\u{3b3}\u{3bf}\u{3c2}\n",
        ),
        ("fold/micro.txt", "5 \u{b5}mol\n"),
        ("fold/kelvin.txt", "77 \u{212a}elvin\n"),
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
    for _ in 0..420 {
        late_nul.extend_from_slice(b"filler line of text\n");
    }
    late_nul.extend_from_slice(b"before\0after quote\nvery last price line\n");
    assert!(late_nul.len() > 8000 && (late_nul.len() as u64) < MAX_TEXT);
    files.insert("odd/late_nul.txt".into(), late_nul);
    files
}

/// The searchable texts of a corpus, by the rule written out: small enough, no NUL in
/// the first 8000 bytes, UTF-8.
fn texts(files: &BTreeMap<String, Vec<u8>>) -> Vec<(&str, &str)> {
    let mut out = Vec::new();
    for (path, bytes) in files {
        let head = &bytes[..bytes.len().min(8000)];
        if bytes.len() as u64 > MAX_TEXT || head.contains(&0) {
            continue;
        }
        if let Ok(text) = std::str::from_utf8(bytes) {
            out.push((path.as_str(), text));
        }
    }
    out
}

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

/// Regular expressions that are always tried, chosen for the planner's edge cases.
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
    let texts: Vec<(&str, &str)> = texts(files)
        .into_iter()
        .filter(|(_, t)| !t.is_empty())
        .collect();
    let mut rng = Rng(seed);
    let mut out = Vec::new();
    for _ in 0..70 {
        let s = snippet(&mut rng, &texts, 12);
        let s = recase(&mut rng, s);
        out.push(pattern(&s, SearchMode::Literal, rng.below(2) == 0));
    }
    // Short literals: no trigram, so the whole tree is scanned.
    for _ in 0..20 {
        let s = snippet(&mut rng, &texts, 2);
        out.push(pattern(&s, SearchMode::Literal, rng.below(2) == 0));
    }
    for absent in [
        "price_lookup_absent",
        "abcde",
        "zzzzzz",
        "ΣΟΦΟΣΣ",
        "quote\nprice",
    ] {
        out.push(pattern(absent, SearchMode::Literal, false));
    }
    for _ in 0..50 {
        let a = escape(&snippet(&mut rng, &texts, 8));
        let b = escape(&snippet(&mut rng, &texts, 8));
        let w = escape(&word(&mut rng, &texts));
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
        out.push(pattern(&source, SearchMode::Regex, rng.below(2) == 0));
    }
    // Plain literals written as regular expressions: the fast path's third way in.
    for _ in 0..20 {
        let a = escape(&snippet(&mut rng, &texts, 8));
        out.push(pattern(&a, SearchMode::Regex, rng.below(2) == 0));
    }
    for source in FIXED_REGEXES {
        for case_sensitive in [true, false] {
            out.push(pattern(source, SearchMode::Regex, case_sensitive));
        }
    }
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
        out.push(pattern(&query, SearchMode::Words, rng.below(3) == 0));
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

/// The reference's oracle (`src/text/oracle.rs`): every text file of the commit, every
/// line, every expression through the regex engine. No index, no planner, no fast
/// path, no line-safe shortcut.
fn oracle(
    files: &BTreeMap<String, Vec<u8>>,
    p: &Pattern,
    path: Option<&str>,
) -> Result<Vec<(String, u32)>, String> {
    let expressions = p.expressions().map_err(|e| e.message())?;
    let mut regexes = Vec::new();
    for e in &expressions {
        let source = if e.literal {
            escape(&e.text)
        } else {
            e.text.clone()
        };
        regexes.push(
            Regex::with_config(&source, &engine_config(p.case_sensitive))
                .map_err(|e| e.to_string())?,
        );
    }
    let glob = path.map(PathGlob::new);
    let mut out = Vec::new();
    for (path, text) in texts(files) {
        if glob.as_ref().is_some_and(|glob| !glob.matches(path)) {
            continue;
        }
        let mut seen = vec![false; regexes.len()];
        let mut lines = Vec::new();
        for (index, line) in text.lines().enumerate() {
            let mut any = false;
            for (i, re) in regexes.iter().enumerate() {
                if re.is_match(line) {
                    seen[i] = true;
                    any = true;
                }
            }
            if any {
                lines.push(index as u32 + 1);
            }
        }
        if seen.iter().all(|s| *s) {
            out.extend(lines.into_iter().map(|line| (path.to_string(), line)));
        }
    }
    out.sort();
    Ok(out)
}

fn pairs(found: &crate::collect::Found) -> Vec<(String, u32)> {
    found
        .search
        .files
        .iter()
        .flat_map(|f| f.lines.iter().map(|l| (f.path.clone(), l.line)))
        .collect()
}

fn hit_pair(hit: &Hit) -> (String, u32) {
    (hit.path.clone(), hit.line)
}

#[derive(Debug, Default)]
struct Tally {
    queries: usize,
    with_hits: usize,
    hits: usize,
    fallbacks: usize,
    selective: usize,
    literal: usize,
}

/// Every hit of a query, through real pages of `limit`.
fn all_hits(
    index: &mut CodeIndex<MemSource>,
    blobs: &mut MemBlobs,
    request: &Request,
) -> Result<Vec<Hit>, crate::matcher::SearchError> {
    let mut request = request.clone();
    let mut out = Vec::new();
    loop {
        let answer = search(index, blobs, &request)?;
        let served = answer.hits.unwrap();
        assert!(served.len() <= request.limit);
        assert_eq!(answer.more, request.offset + served.len() < answer.total);
        out.extend(served);
        match answer.next_offset {
            Some(next) => {
                assert!(answer.more && next == out.len());
                request.offset = next;
            }
            None => {
                assert!(!answer.more);
                return Ok(out);
            }
        }
    }
}

/// Runs every query through the index and through the oracle and compares.
fn compare(
    files: &BTreeMap<String, Vec<u8>>,
    index: &mut CodeIndex<MemSource>,
    blobs: &mut MemBlobs,
    queries: &[Pattern],
) -> Tally {
    let mut tally = Tally::default();
    for p in queries {
        let query = CodeQuery {
            pattern: p.clone(),
            ..CodeQuery::default()
        };
        let matcher = match Matcher::new(p) {
            Ok(matcher) => matcher,
            Err(e) => {
                // The only refusal is a pattern that does not compile, and then the
                // oracle refuses it too.
                assert_eq!(e.code, "invalid_argument", "{p:?}");
                assert!(oracle(files, p, None).is_err());
                continue;
            }
        };
        let want = oracle(files, p, None).unwrap();
        let found = collect(index, blobs, &query, &matcher).unwrap();
        assert_eq!(pairs(&found), want, "index and oracle differ for {p:?}");
        assert_eq!(found.stats.matched_lines as usize, want.len());
        assert_eq!(found.search.files.len(), found.blobs.len());
        // The same through the VM alone.
        let slow = collect(
            index,
            blobs,
            &query,
            &Matcher::with_options(p, false).unwrap(),
        )
        .unwrap();
        assert_eq!(
            slow.search, found.search,
            "the fast path changes nothing for {p:?}"
        );

        // The public entry point returns the same lines, ranked, page by page.
        let mut request = Request::new(p.clone());
        request.limit = 37;
        let served = all_hits(index, blobs, &request).unwrap();
        let mut from_hits: Vec<(String, u32)> = served.iter().map(hit_pair).collect();
        from_hits.sort();
        assert_eq!(from_hits, want, "search() differs for {p:?}");
        assert!(
            served.windows(2).all(|w| {
                w[0].score > w[1].score
                    || (w[0].score == w[1].score && hit_pair(&w[0]) < hit_pair(&w[1]))
            }),
            "hits are in contract order for {p:?}"
        );
        if let Some(first) = served.first() {
            assert_eq!(first.score, 1.0, "the best hit is the unit");
        }

        tally.queries += 1;
        tally.hits += want.len();
        tally.with_hits += usize::from(!want.is_empty());
        tally.fallbacks += usize::from(found.stats.fallback);
        tally.selective += usize::from(!found.stats.fallback);
        tally.literal += usize::from(matcher.literal_terms() > 0);
    }
    tally
}

/// The index-equals-brute-force property through the full path: plan, candidates from
/// the trigram index, verification, annotation, order and pages, against the oracle.
#[test]
fn index_search_equals_the_oracle() {
    let mut rng = Rng(0x5EED);
    let files = corpus(&mut rng);
    let (mut blobs, mut index) = opened_with(&files, MAX_TEXT);
    let queries = queries(11, &files);
    let tally = compare(&files, &mut index, &mut blobs, &queries);
    assert!(tally.queries >= 250, "{tally:?}");
    assert!(
        tally.with_hits >= 150,
        "most queries find something: {tally:?}"
    );
    assert!(tally.hits >= 2000, "{tally:?}");
    assert!(tally.fallbacks >= 30, "scans were exercised: {tally:?}");
    assert!(tally.selective >= 150, "the index was exercised: {tally:?}");
    assert!(
        tally.literal >= 120,
        "the fast path was exercised: {tally:?}"
    );

    // The index nominates, and only nominated contents are read.
    let p = pattern("price_lookup", SearchMode::Literal, true);
    let before = blobs.reads;
    let found = collect(
        &mut index,
        &mut blobs,
        &CodeQuery {
            pattern: p.clone(),
            ..CodeQuery::default()
        },
        &Matcher::new(&p).unwrap(),
    )
    .unwrap();
    assert!(!found.stats.fallback);
    assert_eq!(blobs.reads - before, found.stats.verified);
    assert_eq!(found.stats.candidates, found.stats.verified);
    assert!(found.stats.verified < 20, "{:?}", found.stats);
    assert!(
        found.stats.verified > found.stats.matched_files - 1,
        "near/miss.txt is nominated and refused: {:?}",
        found.stats
    );
    assert!(found.search.files.iter().all(|f| f.path != "near/miss.txt"));
    // Two letters: every text content is read.
    let p = pattern("ok", SearchMode::Literal, true);
    let found = collect(
        &mut index,
        &mut blobs,
        &CodeQuery {
            pattern: p.clone(),
            ..CodeQuery::default()
        },
        &Matcher::new(&p).unwrap(),
    )
    .unwrap();
    assert!(found.stats.fallback);
    assert_eq!(found.stats.candidates, 0);
    let text_contents = index
        .inputs
        .metas
        .iter()
        .filter(|m| m.class == TextClass::Text)
        .count() as u64;
    assert_eq!(found.stats.verified, text_contents);
}

/// Binary, oversize and non-UTF-8 contents are in no index and in no answer, and an
/// index brought from one commit to the next is the index of the next.
#[test]
fn unsearchable_contents_never_hit_and_the_index_follows_the_commit() {
    let mut rng = Rng(0x5EED);
    let mut files = corpus(&mut rng);
    let (mut blobs, mut index) = opened_with(&files, MAX_TEXT);
    for (query, mode) in [
        ("price", SearchMode::Literal),
        ("quote", SearchMode::Words),
        ("ELF", SearchMode::Literal),
        ("p", SearchMode::Literal),
        (".", SearchMode::Regex),
    ] {
        let p = pattern(query, mode, false);
        let found = collect(
            &mut index,
            &mut blobs,
            &CodeQuery {
                pattern: p.clone(),
                ..CodeQuery::default()
            },
            &Matcher::new(&p).unwrap(),
        )
        .unwrap();
        for file in &found.search.files {
            assert!(
                !["bin/data.bin", "legacy/latin1.txt", "big/huge.txt"]
                    .contains(&file.path.as_str()),
                "{}",
                file.path
            );
        }
        assert_eq!(found.stats.skipped_not_utf8, 0);
    }
    let docs_before: Vec<u64> = index.text.docs().to_vec();
    assert_eq!(
        docs_before.len() as u64,
        index
            .inputs
            .metas
            .iter()
            .filter(|m| m.class == TextClass::Text)
            .count() as u64
    );

    // The next commit: a file changed, one removed, one added, one made binary.
    let first_run = text_batch(&[], &index.inputs, &mut blobs)
        .0
        .encode()
        .unwrap();
    files.insert("src/mod3.rs".into(), b"fn changed_price() {}\n".to_vec());
    files.remove("src/mod4.rs");
    files.insert("src/new.rs".into(), b"fn brand_new_quote() {}\n".to_vec());
    files.insert("docs/crlf.txt".into(), b"\0now binary".to_vec());
    let (mut next_blobs, next_inputs) = commit_of(&files, MAX_TEXT);
    let reads = next_blobs.reads;
    let (batch, stats) = text_batch(&docs_before, &next_inputs, &mut next_blobs);
    assert_eq!((stats.added, stats.removed), (2, 3), "{stats:?}");
    assert_eq!(
        next_blobs.reads - reads,
        2,
        "only the new contents are read"
    );
    let mut followed = TrigramIndex::from_files(&[first_run, batch.encode().unwrap()]).unwrap();
    let (fresh_batch, fresh_stats) = text_batch(&[], &next_inputs, &mut next_blobs);
    assert_eq!(fresh_stats.removed, 0);
    let mut fresh = TrigramIndex::from_files(&[fresh_batch.encode().unwrap()]).unwrap();
    assert_eq!(followed.docs(), fresh.docs());
    assert_eq!(
        followed.merged().unwrap(),
        fresh.merged().unwrap(),
        "byte for byte"
    );
    // Nothing to do the second time.
    let (again, stats) = text_batch(fresh.docs(), &next_inputs, &mut next_blobs);
    assert!(again.is_empty());
    assert_eq!(
        (stats.added, stats.removed, stats.not_text),
        (0, 0, fresh_stats.not_text)
    );

    // And the followed index answers as the oracle of the new commit.
    let mut next_index = CodeIndex {
        repo: REPO.into(),
        commit: index.commit,
        inputs: next_inputs,
        graph: None,
        text: followed,
    };
    let tally = compare(
        &files,
        &mut next_index,
        &mut next_blobs,
        &queries(12, &files)[..120],
    );
    assert!(tally.hits > 500, "{tally:?}");
}

/// A content that cannot be read when the index is built is left out and reported; one
/// that cannot be read when searched fails the search, as in the reference.
#[test]
fn contents_that_cannot_be_read() {
    let files = files_of(&[
        ("a.rs", "fn price() {}\n"),
        ("b.rs", "fn quote() { price() }\n"),
    ]);
    let (mut blobs, inputs) = commit_of(&files, MAX_TEXT);
    let gone = inputs.files[0].oid;
    let kept = blobs.blobs.remove(&gone).unwrap();
    let (batch, stats) = text_batch(&[], &inputs, &mut blobs);
    assert_eq!(stats.added, 1);
    assert_eq!(stats.failed.len(), 1);
    assert_eq!(stats.failed[0].0, gone);
    let text = TrigramIndex::from_files(&[batch.encode().unwrap()]).unwrap();
    assert_eq!(text.docs().len(), 1);
    assert!(!text.docs().contains(&blob_id(&gone)));

    blobs.blobs.insert(gone, kept);
    let (mut blobs, mut index) = opened(&files);
    blobs.blobs.remove(&gone);
    let err = search(
        &mut index,
        &mut blobs,
        &Request::new(pattern("price", SearchMode::Literal, true)),
    )
    .unwrap_err();
    assert_eq!(err.code, "internal");
    assert!(err.message.contains("a.rs"), "{err}");
    // A query that does not nominate the missing content is answered.
    let ok = search(
        &mut index,
        &mut blobs,
        &Request::new(pattern("quote", SearchMode::Literal, true)),
    )
    .unwrap();
    assert_eq!(ok.total, 1);
    assert!(blobs.size(&gone).is_err());
}

// ---- the code fixture of the reference's tests ----------------------------------------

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

fn code_fixture() -> BTreeMap<String, Vec<u8>> {
    files_of(&[
        ("src/price.rs", PRICE_RS),
        ("src/main.rs", MAIN_RS),
        (
            "src/quote.rs",
            "pub struct Quote {\n    pub base: u32,\n    pub extra: u32,\n}\n",
        ),
        (
            "README.md",
            "# Demo\n\nCall `price_lookup` to look a price up.\n",
        ),
        (
            "docs/price_lookup.md",
            "How the lookup works.\nIt is cached.\nprice_lookup is pure.\n",
        ),
        (
            "copy/README.md",
            "# Demo\n\nCall `price_lookup` to look a price up.\n",
        ),
    ])
}

fn words(query: &str) -> Request {
    Request::new(pattern(query, SearchMode::Words, false))
}

#[test]
fn hits_carry_locations_text_symbols_and_references() {
    let files = code_fixture();
    let (mut blobs, mut index) = opened(&files);
    let concise = search(&mut index, &mut blobs, &words("price_lookup"))
        .unwrap()
        .hits
        .unwrap();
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
    let at = |rows: &[(&str, u32)]| -> Vec<(String, u32)> {
        rows.iter().map(|(p, l)| (p.to_string(), *l)).collect()
    };
    assert_eq!(
        sorted,
        at(&[
            ("README.md", 3),
            ("copy/README.md", 3),
            ("docs/price_lookup.md", 3),
            ("src/main.rs", 6),
            ("src/main.rs", 7),
            ("src/price.rs", 5),
        ]),
        "one content at two paths is two hits"
    );
    let top = &concise[0];
    assert_eq!(top.repo, REPO);
    assert_eq!(top.commit, index.commit);
    assert_eq!(top.symbol.as_deref(), Some("price_lookup"));
    assert_eq!(
        (top.refs, top.tier),
        (Some(2), Some(2)),
        "two edges, best tier 2"
    );
    assert_eq!(top.score, 1.0);
    assert!(top.text.is_none() && top.signature.is_none(), "concise");
    // A line inside main() names its enclosing symbol; main has no references.
    let in_main = concise.iter().find(|h| h.path == "src/main.rs").unwrap();
    assert_eq!(in_main.symbol.as_deref(), Some("main"));
    assert_eq!((in_main.refs, in_main.tier), (None, None));
    let readme = concise.iter().find(|h| h.path == "README.md").unwrap();
    assert_eq!(readme.symbol, None);

    let mut request = words("price_lookup");
    request.detailed = true;
    let detailed = search(&mut index, &mut blobs, &request)
        .unwrap()
        .hits
        .unwrap();
    assert_eq!(detailed.len(), concise.len());
    assert_eq!(
        detailed[0].text.as_deref(),
        Some("pub fn price_lookup(q: &Quote) -> u32 {")
    );
    assert_eq!(
        detailed[0].signature.as_deref(),
        Some("pub fn price_lookup(q: &Quote) -> u32")
    );
    for (d, c) in detailed.iter().zip(&concise) {
        assert_eq!(
            (&d.path, d.line, d.score, &d.symbol),
            (&c.path, c.line, c.score, &c.symbol)
        );
        let file = std::str::from_utf8(&files[&d.path]).unwrap();
        assert_eq!(
            d.text.as_deref().unwrap(),
            file.lines().nth(d.line as usize - 1).unwrap(),
            "verbatim"
        );
    }
    // limit: the first hits of the same order.
    let mut two = words("price_lookup");
    two.limit = 2;
    let answer = search(&mut index, &mut blobs, &two).unwrap();
    assert_eq!(answer.hits.as_deref().unwrap(), &concise[..2]);
    assert_eq!(
        (answer.more, answer.next_offset, answer.total),
        (true, Some(2), 6)
    );
    // Without a graph a hit has its symbol and no reference count.
    index.graph = None;
    let bare = search(&mut index, &mut blobs, &words("price_lookup"))
        .unwrap()
        .hits
        .unwrap();
    assert_eq!(bare[0].symbol.as_deref(), Some("price_lookup"));
    assert_eq!((bare[0].refs, bare[0].tier), (None, None));
}

#[test]
fn filters_narrow_the_hits() {
    let files = code_fixture();
    let (mut blobs, mut index) = opened(&files);
    let mut run = |request: &Request| -> Vec<(String, u32)> {
        let mut found: Vec<(String, u32)> = search(&mut index, &mut blobs, request)
            .unwrap()
            .hits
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
    let with = |query: &str, change: &dyn Fn(&mut Request)| {
        let mut request = words(query);
        change(&mut request);
        request
    };

    // path
    let in_src = with("price_lookup", &|r| r.query.path = Some("src".into()));
    assert_eq!(
        run(&in_src),
        at(&[("src/main.rs", 6), ("src/main.rs", 7), ("src/price.rs", 5)])
    );
    assert_eq!(
        run(&in_src),
        oracle(&files, &in_src.query.pattern, Some("src")).unwrap()
    );
    let md = with("price_lookup", &|r| r.query.path = Some("**/*.md".into()));
    assert_eq!(
        run(&md),
        at(&[
            ("README.md", 3),
            ("copy/README.md", 3),
            ("docs/price_lookup.md", 3)
        ])
    );
    assert!(
        run(&with("price_lookup", &|r| r.query.path =
            Some("nowhere/**".into())))
        .is_empty()
    );
    // One of the two paths of a content.
    assert_eq!(
        run(&with("price_lookup", &|r| r.query.path = Some("copy".into()))),
        at(&[("copy/README.md", 3)])
    );

    // lang
    let rust = with("price_lookup", &|r| r.query.langs = vec!["rust".into()]);
    assert_eq!(
        run(&rust),
        at(&[("src/main.rs", 6), ("src/main.rs", 7), ("src/price.rs", 5)])
    );
    assert_eq!(
        run(&with("price_lookup", &|r| r.query.langs =
            vec!["go".into(), "rust".into()]))
        .len(),
        3
    );
    // Markdown has no parser, so its files have no language to match.
    assert!(run(&with("price_lookup", &|r| r.query.langs = vec!["markdown".into()])).is_empty());
    assert!(run(&with("price_lookup", &|r| r.query.langs = vec!["go".into()])).is_empty());

    // kind: only lines that define a symbol of that kind.
    let functions = with("price", &|r| r.query.kinds = vec!["function".into()]);
    assert_eq!(
        run(&functions),
        at(&[("src/price.rs", 5), ("src/price.rs", 9)])
    );
    assert!(run(&with("price", &|r| r.query.kinds = vec!["struct".into()])).is_empty());

    // Refusals, with the reference's words.
    let mut refused = |request: &Request| search(&mut index, &mut blobs, request).unwrap_err();
    let bad = Request::new(pattern("(unclosed", SearchMode::Regex, false));
    let err = refused(&bad);
    assert_eq!((err.code, err.field), ("invalid_argument", Some("query")));
    let err = refused(&Request::new(Pattern::default()));
    assert_eq!(err.message, "query: must not be empty");
    let err = refused(&words("   "));
    assert_eq!(err.message, "query: the query is empty");
    let err = refused(&with("price", &|r| r.limit = 0));
    assert_eq!(
        (err.field, err.message.as_str()),
        (Some("limit"), "limit: must be at least 1")
    );
    let err = refused(&with("price", &|r| r.limit = 201));
    assert_eq!(err.message, "limit: must be at most 200");
    let err = refused(&with("price", &|r| r.query.path = Some("a/".repeat(65))));
    assert_eq!(
        err.message,
        "path: a path glob has at most 64 segments, and this one has 65"
    );
    let err = refused(&with("price", &|r| r.query.path = Some("é".repeat(1025))));
    assert_eq!(
        err.message,
        "path: must be at most 1024 characters long, and is 1025"
    );
    assert!(
        search(
            &mut index,
            &mut blobs,
            &with("price", &|r| r.query.path = Some("é".repeat(1024)))
        )
        .is_ok()
    );
    assert!(search(&mut index, &mut blobs, &with("price", &|r| r.limit = 200)).is_ok());
}

#[test]
fn the_definition_leads_and_groups_count_every_hit() {
    let files = files_of(&[
        (
            "a.rs",
            "// calls render twice: render, render\nfn other() {}\n",
        ),
        ("b.rs", "fn render() {}\n// unrelated\n"),
        ("c.txt", "render\n"),
        (
            "tool.py",
            "def render(x):\n    return x\n\nclass Page:\n    def render(self):\n        return render(self)\n",
        ),
    ]);
    let (mut blobs, mut index) = opened(&files);
    let p = pattern("render", SearchMode::Words, false);
    let query = CodeQuery {
        pattern: p.clone(),
        ..CodeQuery::default()
    };
    let matcher = Matcher::new(&p).unwrap();
    let found = collect(&mut index, &mut blobs, &query, &matcher).unwrap();
    let searches = std::slice::from_ref(&found.search);
    let ordered = order(searches);
    let first = &found.search.files[ordered[0].file];
    assert!(
        first.lines[ordered[0].line].named,
        "a definition of what was searched for leads"
    );
    let def = found
        .search
        .files
        .iter()
        .find(|f| f.path == "b.rs")
        .unwrap();
    assert_eq!(def.symbols[0].kind, "function");
    assert_eq!(def.lines[0].def, Some(0));
    assert!(def.lines[0].named);
    assert_eq!(def.lang.as_deref(), Some("rust"));
    let top = hits(&found, &index, &mut blobs, &ordered, true).unwrap();
    let b = top.iter().find(|h| h.path == "b.rs").unwrap();
    assert_eq!(b.symbol.as_deref(), Some("render"));
    assert_eq!(b.signature.as_deref(), Some("fn render()"));
    assert_eq!(b.text.as_deref(), Some("fn render() {}"));
    let method = top
        .iter()
        .find(|h| h.path == "tool.py" && h.line == 5)
        .unwrap();
    assert_eq!(method.symbol.as_deref(), Some("Page.render"));
    let call = top
        .iter()
        .find(|h| h.path == "tool.py" && h.line == 6)
        .unwrap();
    assert_eq!(
        call.symbol.as_deref(),
        Some("Page.render"),
        "the innermost symbol around the line"
    );
    assert_eq!(call.signature, method.signature);
    // A page that is not of this search is refused, not served.
    let mut stale = ordered[0];
    stale.file = 99;
    assert_eq!(
        hits(&found, &index, &mut blobs, &[stale], false)
            .unwrap_err()
            .code,
        "internal"
    );

    let counts = |by| -> Vec<(String, u64)> {
        group_counts(searches, by)
            .into_iter()
            .map(|g| (g.key, g.count))
            .collect()
    };
    let want = |rows: &[(&str, u64)]| -> Vec<(String, u64)> {
        rows.iter().map(|(k, c)| (k.to_string(), *c)).collect()
    };
    assert_eq!(
        counts(GroupBy::Path),
        want(&[("tool.py", 3), ("a.rs", 1), ("b.rs", 1), ("c.txt", 1)])
    );
    assert_eq!(
        counts(GroupBy::Lang),
        want(&[("python", 3), ("rust", 2), ("", 1)]),
        "no language: the empty key"
    );
    assert_eq!(
        counts(GroupBy::Kind),
        want(&[("", 3), ("function", 2), ("method", 1)])
    );
    assert_eq!(counts(GroupBy::Repo), want(&[(REPO, 6)]));
    // Through the call, paged.
    let mut request = Request::new(p.clone());
    request.group_by = Some(GroupBy::Path);
    request.limit = 3;
    let answer = search(&mut index, &mut blobs, &request).unwrap();
    assert!(answer.hits.is_none());
    assert_eq!(answer.groups.as_ref().unwrap().len(), 3);
    assert_eq!(
        (answer.more, answer.next_offset, answer.total),
        (true, Some(3), 4)
    );
    request.offset = 3;
    let answer = search(&mut index, &mut blobs, &request).unwrap();
    assert_eq!(answer.groups.unwrap()[0].key, "c.txt");
    assert_eq!((answer.more, answer.next_offset), (false, None));
    // Nothing found is no group.
    let mut none = Request::new(pattern("absent_word", SearchMode::Words, false));
    none.group_by = Some(GroupBy::Lang);
    let answer = search(&mut index, &mut blobs, &none).unwrap();
    assert_eq!(
        (answer.groups.unwrap().len(), answer.more, answer.total),
        (0, false, 0)
    );
}

/// The order of the answer is by the share served, then by place: two hits whose
/// shares round to the same four decimals are in path order whatever their raw scores.
#[test]
fn the_order_is_by_served_score_then_place_and_pages_are_slices() {
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    let mut rng = Rng(3);
    for i in 0..40 {
        let lines = 5 + rng.below(400);
        let mut text = String::new();
        for n in 0..lines {
            text.push_str(if rng.below(7) == 0 {
                "let price = 1;\n"
            } else {
                "let other = 2;\n"
            });
            if n == 0 {
                text.push_str("// price\n");
            }
        }
        files.insert(format!("f{i:02}/m.rs"), text.into_bytes());
    }
    let (mut blobs, mut index) = opened(&files);
    let p = pattern("price", SearchMode::Literal, true);
    let matcher = Matcher::new(&p).unwrap();
    let found = collect(
        &mut index,
        &mut blobs,
        &CodeQuery {
            pattern: p.clone(),
            ..CodeQuery::default()
        },
        &matcher,
    )
    .unwrap();
    let searches = std::slice::from_ref(&found.search);
    let ordered = order(searches);
    assert!(ordered.len() > 1000);
    let raw = exo_text::rank::rank(searches);
    assert_eq!(raw.len(), ordered.len());
    let best = raw[0].score;
    let place = |r: &exo_text::rank::Ranked| {
        (
            found.search.files[r.file].path.clone(),
            found.search.files[r.file].lines[r.line].line,
        )
    };
    let mut ties = 0;
    for w in ordered.windows(2) {
        assert!(
            w[0].score > w[1].score || (w[0].score == w[1].score && place(&w[0]) < place(&w[1]))
        );
        ties += usize::from(w[0].score == w[1].score);
    }
    assert!(ties > 50, "{ties}");
    assert_eq!(ordered[0].score, 1.0);
    // Each served score is the share of the best raw score.
    let mut raw_of: BTreeMap<(usize, usize), f64> = BTreeMap::new();
    for r in &raw {
        raw_of.insert((r.file, r.line), r.score);
    }
    let mut reordered = 0;
    for (i, r) in ordered.iter().enumerate() {
        assert_eq!(r.score, score_share(raw_of[&(r.file, r.line)], best));
        if i > 0 && raw_of[&(ordered[i - 1].file, ordered[i - 1].line)] < raw_of[&(r.file, r.line)]
        {
            reordered += 1;
        }
    }
    assert!(
        reordered > 0,
        "rounding to a share put some pair in path order against the raw order"
    );

    // Pages are slices of that order, whatever the limit.
    let all = hits(&found, &index, &mut blobs, &ordered, false).unwrap();
    for limit in [1, 7, 200] {
        let mut request = Request::new(p.clone());
        request.limit = limit;
        if limit == 1 {
            // One by one would take a search per hit; the first hundred do.
            let mut at = 0;
            while at < 100 {
                request.offset = at;
                let answer = search(&mut index, &mut blobs, &request).unwrap();
                assert_eq!(answer.hits.unwrap(), all[at..at + 1]);
                assert_eq!(answer.next_offset, Some(at + 1));
                at += 1;
            }
        } else {
            assert_eq!(
                all_hits(&mut index, &mut blobs, &request).unwrap(),
                all,
                "limit {limit}"
            );
        }
    }
    let mut past = Request::new(p.clone());
    past.offset = all.len() + 5;
    let answer = search(&mut index, &mut blobs, &past).unwrap();
    assert_eq!(
        (answer.hits.unwrap().len(), answer.more, answer.next_offset),
        (0, false, None)
    );
    past.offset = usize::MAX;
    assert_eq!(
        search(&mut index, &mut blobs, &past)
            .unwrap()
            .hits
            .unwrap()
            .len(),
        0
    );

    let items: Vec<u32> = (0..10).collect();
    assert_eq!(page(&items, 0, 3), (&items[0..3], true));
    assert_eq!(page(&items, 7, 3), (&items[7..10], false));
    assert_eq!(page(&items, 8, 3), (&items[8..10], false));
    assert_eq!(page(&items, 20, 3), (&items[0..0], false));
    assert_eq!(page(&items, 0, usize::MAX).0.len(), 10);
    assert_eq!(page(&items, 3, usize::MAX), (&items[3..], false));
    assert_eq!(page(&items[..0], 0, 5), (&items[0..0], false));
}

/// `score_share` of the reference's `util.rs`, through its test.
#[test]
fn scores_become_a_share_of_the_best() {
    let scores = |raw: &[f64]| -> Vec<f64> {
        let best = raw
            .iter()
            .copied()
            .filter(|s| s.is_finite())
            .fold(0.0_f64, f64::max);
        raw.iter().map(|s| score_share(*s, best)).collect()
    };
    assert_eq!(scores(&[8.0, 4.0, 1.0]), [1.0, 0.5, 0.125]);
    assert_eq!(scores(&[3.0, 1.0]), [1.0, 0.3333]);
    assert_eq!(scores(&[2e-6, 1e-6]), [1.0, 0.5]);
    assert_eq!(scores(&[7.0]), [1.0]);
    assert_eq!(scores(&[0.0, 0.0]), [1.0, 1.0]);
    assert_eq!(scores(&[-1.0, f64::NAN]), [1.0, 1.0]);
    assert_eq!(scores(&[2.0, -1.0, f64::NAN]), [1.0, 0.0, 0.0]);
    assert_eq!(score_share(5.0, 2.0), 1.0);
}

// ---- annotate: the reference's tests of `src/text/search.rs` -------------------------

fn sym(local_id: u32, kind: &str, name: &str, qname: &str, lines: (u32, u32)) -> SymSpan {
    SymSpan {
        local_id,
        kind: kind.to_string(),
        name: name.to_string(),
        qname: qname.to_string(),
        start_line: lines.0,
        end_line: lines.1,
        signature: Some(format!("sig {qname}")),
    }
}

fn found(lines: &[u32]) -> Vec<LineMatch> {
    lines
        .iter()
        .map(|line| LineMatch {
            line: *line,
            terms: 1,
        })
        .collect()
}

fn price() -> Matcher {
    Matcher::new(&pattern("price", SearchMode::Literal, true)).unwrap()
}

const SOURCE: &str = "\
use price;
#[derive(Debug)]
pub struct Quote {
    price: u32,
}
impl Quote {
    fn price(&self) -> u32 {
        self.price
    }
}
// price
";

fn symbols() -> Vec<SymSpan> {
    vec![
        sym(0, "struct", "Quote", "Quote", (2, 5)),
        sym(1, "field", "price", "Quote.price", (4, 4)),
        sym(2, "method", "price", "Quote.price", (7, 9)),
    ]
}

#[test]
fn the_defining_line_holds_the_name() {
    let lines: Vec<&str> = SOURCE.lines().collect();
    let syms = symbols();
    assert_eq!(
        definition_line(&syms[0], &lines),
        3,
        "past the attribute on the symbol's first line"
    );
    assert_eq!(definition_line(&syms[1], &lines), 4);
    assert_eq!(definition_line(&syms[2], &lines), 7);
    let absent = sym(0, "function", "nowhere", "nowhere", (2, 5));
    assert_eq!(
        definition_line(&absent, &lines),
        2,
        "the first line when the name is not found"
    );
    assert_eq!(
        definition_line(&sym(0, "function", "price", "price", (1, 400)), &lines),
        1
    );
    assert_eq!(
        definition_line(&sym(0, "function", "x", "x", (900, 901)), &lines),
        900
    );
    assert_eq!(
        definition_line(&sym(0, "function", "x", "x", (0, 0)), &lines),
        0
    );
    assert_eq!(
        definition_line(&sym(0, "function", "", "", (3, 4)), &lines),
        3
    );
    // Hostile spans: the end of the number line, and an end before the start.
    assert_eq!(
        definition_line(&sym(0, "function", "x", "x", (u32::MAX, u32::MAX)), &lines),
        u32::MAX
    );
    assert_eq!(
        definition_line(
            &sym(0, "function", "x", "x", (u32::MAX - 2, u32::MAX)),
            &lines
        ),
        u32::MAX - 2
    );
    assert_eq!(
        definition_line(&sym(0, "function", "price", "price", (9, 1)), &lines),
        9
    );
}

#[test]
fn lines_are_tied_to_definitions_and_enclosing_symbols() {
    let (lines, kept) = annotate(
        &found(&[1, 3, 4, 7, 8, 11]),
        symbols(),
        SOURCE,
        &[],
        &price(),
    );
    let view: Vec<(u32, Option<&str>, Option<&str>)> = lines
        .iter()
        .map(|l| {
            (
                l.line,
                l.def.map(|i| kept[i as usize].kind.as_str()),
                l.symbol.map(|i| kept[i as usize].qname.as_str()),
            )
        })
        .collect();
    assert_eq!(
        view,
        [
            (1, None, None),
            (3, Some("struct"), Some("Quote")),
            (4, Some("field"), Some("Quote.price")),
            (7, Some("method"), Some("Quote.price")),
            (8, None, Some("Quote.price")),
            (11, None, None),
        ]
    );
    assert_eq!(kept.len(), 3);
    assert_eq!(kept[2].local_id, 2);
    assert_eq!(
        lines.iter().map(|l| l.named).collect::<Vec<_>>(),
        [false, false, true, true, false, false],
        "the struct is defined on a matching line, and is not what was searched for"
    );
}

#[test]
fn unused_symbols_are_dropped_and_indices_follow() {
    let (lines, kept) = annotate(&found(&[8]), symbols(), SOURCE, &[], &price());
    assert_eq!(kept.len(), 1);
    assert_eq!(kept[0].kind, "method");
    assert_eq!(kept[0].local_id, 2, "the position in the file is kept");
    assert_eq!(lines[0].symbol, Some(0));
    assert_eq!(lines[0].def, None);
}

#[test]
fn the_kind_filter_keeps_only_definitions_of_those_kinds() {
    let kinds = vec!["method".to_string(), "field".to_string()];
    let (lines, kept) = annotate(
        &found(&[1, 3, 4, 7, 8, 11]),
        symbols(),
        SOURCE,
        &kinds,
        &price(),
    );
    assert_eq!(lines.iter().map(|l| l.line).collect::<Vec<_>>(), [4, 7]);
    assert_eq!(kept.len(), 2);
    let (lines, _) = annotate(&found(&[1, 8]), symbols(), SOURCE, &kinds, &price());
    assert!(lines.is_empty());
    let (lines, _) = annotate(&found(&[1, 8]), Vec::new(), SOURCE, &kinds, &price());
    assert!(lines.is_empty(), "no symbols, so no definitions");
    let (lines, _) = annotate(&found(&[1, 8]), Vec::new(), SOURCE, &[], &price());
    assert_eq!(lines.len(), 2);
}

// ---- the index on disk ---------------------------------------------------------------

/// The index directory is made, filled, reopened, brought to another commit and
/// merged; a search through it answers as the one in memory.
#[test]
fn the_index_directory_follows_commits() {
    let dir = std::env::temp_dir().join(format!("exo_search_test_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let text_dir = dir.join("deep").join("text");
    let mut files = code_fixture();
    let (mut blobs, inputs) = commit_of(&files, MAX_TEXT);
    let (opened_dir, stats) = sync_text_dir(&text_dir, &inputs, &mut blobs, 8).unwrap();
    assert_eq!(
        (stats.added, stats.removed, stats.failed.len()),
        (5, 0, 0),
        "six files, five contents"
    );
    assert_eq!(opened_dir.run_count(), 1);
    // The directories made on the way are their owner's alone (0700), however open the umask.
    #[cfg(unix)]
    for made in [&text_dir, &dir.join("deep"), &dir] {
        use std::os::unix::fs::PermissionsExt as _;
        assert_eq!(
            std::fs::metadata(made).unwrap().permissions().mode() & 0o777,
            0o700,
            "{}",
            made.display()
        );
    }
    // Again: nothing to read, nothing written.
    let reads = blobs.reads;
    let (opened_dir, stats) = sync_text_dir(&text_dir, &inputs, &mut blobs, 8).unwrap();
    assert_eq!(
        (
            stats.added,
            stats.removed,
            blobs.reads - reads,
            opened_dir.run_count()
        ),
        (0, 0, 0, 1)
    );

    let request = words("price_lookup");
    let on_disk =
        |inputs: &exo_code::Inputs, blobs: &mut MemBlobs, dir: &exo_text::index::TrigramDir| {
            let mut index = CodeIndex {
                repo: REPO.to_string(),
                commit: exo_git::Oid::from_hex("0123456789abcdef0123456789abcdef01234567").unwrap(),
                inputs: inputs.clone(),
                graph: Some(exo_code::build(inputs).unwrap()),
                text: dir.index().unwrap(),
            };
            search(&mut index, blobs, &request).unwrap()
        };
    let (mut mem_blobs, mut mem_index) = opened(&files);
    assert_eq!(
        on_disk(&inputs, &mut blobs, &opened_dir),
        search(&mut mem_index, &mut mem_blobs, &request).unwrap()
    );

    // Three more commits, each a run; a third run passes the limit of two and all are
    // merged into one.
    let mut last = (inputs, blobs, opened_dir);
    for round in 0..3 {
        files.insert(
            format!("src/extra{round}.rs"),
            format!("fn price_lookup_{round}() {{}}\n").into_bytes(),
        );
        files.remove("copy/README.md");
        if round == 1 {
            files.remove("README.md");
        }
        let (mut blobs, inputs) = commit_of(&files, MAX_TEXT);
        let (opened_dir, stats) = sync_text_dir(&text_dir, &inputs, &mut blobs, 2).unwrap();
        assert_eq!(stats.added, 1, "round {round}");
        assert_eq!(
            stats.removed,
            u64::from(round == 1),
            "the content of both READMEs goes with the second"
        );
        assert_eq!(opened_dir.run_count(), [2, 1, 2][round], "round {round}");
        last = (inputs, blobs, opened_dir);
    }
    let (inputs, mut blobs, opened_dir) = last;
    let (mut mem_blobs, mut mem_index) = opened(&files);
    let answer = on_disk(&inputs, &mut blobs, &opened_dir);
    assert_eq!(
        answer,
        search(&mut mem_index, &mut mem_blobs, &request).unwrap()
    );
    assert_eq!(answer.total, 7);
    // A path that cannot be a directory is an error, not a panic.
    let file = dir.join("file");
    std::fs::write(&file, b"x").unwrap();
    assert!(sync_text_dir(&file.join("under"), &inputs, &mut blobs, 8).is_err());
    let _ = std::fs::remove_dir_all(&dir);
}
