//! The words of notes: the tokens the reference's full-text table (`note_text`, FTS5
//! with the `unicode61` tokenizer) is asked about, the bm25 it ranks notes with, and a
//! word index in exo_text's sorted-run format that says which notes may hold a word.
//!
//! Nothing here knows about vaults or rows: a document is a number.

use exo_text::run::{RunBuilder, RunData, encode_run, fnv1a, intersect, parse_run, union};
use exo_vault::text::split_lines;

/// The tokens of a text: runs of letters and digits, in lower case (the reference's
/// `tokens`, its stand-in for `unicode61`).
pub fn tokens(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut current = String::new();
    for c in text.chars() {
        if c.is_alphanumeric() {
            for l in c.to_lowercase() {
                current.push(l);
            }
        } else if !current.is_empty() {
            out.push(current);
            current = String::new();
        }
    }
    if !current.is_empty() {
        out.push(current);
    }
    out
}

/// How often the prefix phrase `phrase` occurs in `toks`: the tokens in order, the
/// last one as a prefix.
pub fn phrase_count(toks: &[String], phrase: &[String]) -> usize {
    if phrase.is_empty() || toks.len() < phrase.len() {
        return 0;
    }
    let head = phrase.len() - 1;
    let mut count = 0;
    for at in 0..=(toks.len() - phrase.len()) {
        let mut same = true;
        for k in 0..head {
            if toks[at + k] != phrase[k] {
                same = false;
                break;
            }
        }
        if same && toks[at + head].starts_with(phrase[head].as_str()) {
            count += 1;
        }
    }
    count
}

/// The full-text terms of a `words` query: each of `words` that holds a letter or a
/// digit, as its tokens (a prefix phrase), once each.
pub fn terms(words: &[&str]) -> Vec<Vec<String>> {
    let mut out: Vec<Vec<String>> = Vec::new();
    for word in words {
        let phrase = tokens(word);
        if phrase.is_empty() {
            continue;
        }
        if !out.contains(&phrase) {
            out.push(phrase);
        }
    }
    out
}

/// The tokens of a note's title and of its body: the lines after the frontmatter.
pub fn note_tokens(title: &str, text: &str, front: usize) -> (Vec<String>, Vec<String>) {
    let lines = split_lines(text);
    let from = if front < lines.len() {
        front
    } else {
        lines.len()
    };
    let mut body: Vec<String> = Vec::new();
    for line in lines.iter().skip(from) {
        for t in tokens(line) {
            body.push(t);
        }
    }
    (tokens(title), body)
}

pub const K1: f64 = 1.2;
pub const B: f64 = 0.75;
pub const TITLE_WEIGHT: f64 = 4.0;

/// What the score of one note is computed from: `f(t)` per term, and `D`.
#[derive(Clone, Debug, PartialEq)]
pub struct NoteTerms {
    pub freq: Vec<f64>,
    pub len: f64,
}

impl NoteTerms {
    pub fn of(title: &[String], body: &[String], terms: &[Vec<String>]) -> NoteTerms {
        let mut freq = Vec::with_capacity(terms.len());
        for phrase in terms {
            freq.push(
                TITLE_WEIGHT * phrase_count(title, phrase) as f64
                    + phrase_count(body, phrase) as f64,
            );
        }
        NoteTerms {
            freq,
            len: (title.len() + body.len()) as f64,
        }
    }
}

/// The bm25 of each note of `notes` (the reference's `note_scores`): `held[t]` is the
/// number of notes that hold term t, `total` the number of notes looked in.
///
/// The sums are taken in the order the reference takes them, so that the scores are
/// the same bit for bit where `ln` is.
pub fn note_scores(notes: &[NoteTerms], held: &[usize], total: usize) -> Vec<f64> {
    let n = total as f64;
    let mut idf: Vec<f64> = Vec::with_capacity(held.len());
    for h in held {
        let h = *h as f64;
        let v = ((n - h + 0.5) / (h + 0.5)).ln();
        idf.push(if v > 0.0 { v } else { 1e-6 });
    }
    let avgdl = if notes.is_empty() {
        1.0
    } else {
        let mut sum = 0.0;
        for t in notes {
            sum += t.len;
        }
        let mean = sum / notes.len() as f64;
        if mean > 1.0 { mean } else { 1.0 }
    };
    let mut out = Vec::with_capacity(notes.len());
    for t in notes {
        let norm = K1 * (1.0 - B + B * t.len / avgdl);
        let mut score = 0.0;
        for k in 0..t.freq.len() {
            let f = t.freq[k];
            let w = match idf.get(k) {
                Some(w) => *w,
                None => 0.0,
            };
            score += w * f * (K1 + 1.0) / (f + norm);
        }
        out.push(if score > 1e-9 { score } else { 1e-9 });
    }
    out
}

/// A score as a share of the best score of its scope, rounded to four decimals (the
/// reference's `score_share`).
pub fn score_share(score: f64, best: f64) -> f64 {
    if best > 0.0 {
        let mut share = score / best;
        if share.is_nan() {
            return 0.0;
        }
        if share < 0.0 {
            share = 0.0;
        }
        if share > 1.0 {
            share = 1.0;
        }
        (share * 1e4).round() / 1e4
    } else {
        1.0
    }
}

// ---------------------------------------------------------------------------
// The word index
// ---------------------------------------------------------------------------

/// The `kind` of a word run: "WORD".
pub const WORD_KIND: u32 = 0x4452_4f57;

/// Which documents hold which tokens: one exo_text run whose keys are the tokens
/// (lower case, UTF-8) of title and body, with the documents posted under them.
///
/// It only narrows: a document it names for a phrase holds every token of the phrase
/// somewhere, the last as a prefix, and whoever asks reads the text to see whether
/// they stand together. A document it does not name does not hold the phrase.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WordIndex {
    /// What the index was built over; see [`documents_key`].
    key: u64,
    run: RunData,
}

/// A key for a set of documents: FNV-1a over the checksum of each, in id order. A word
/// index answers for the documents with its key only.
pub fn documents_key(checksums: &[[u8; 32]]) -> u64 {
    let mut all: Vec<u8> = Vec::with_capacity(checksums.len() * 32);
    for sum in checksums {
        all.extend_from_slice(sum);
    }
    fnv1a(&all)
}

impl WordIndex {
    /// The index of `docs`: `(id, title, text, lines of frontmatter)`.
    pub fn build(key: u64, docs: &[(u64, &str, &str, usize)]) -> WordIndex {
        let mut builder = RunBuilder::new(WORD_KIND);
        for (id, title, text, front) in docs {
            builder.put(*id);
            let (title, body) = note_tokens(title, text, *front);
            for t in &title {
                builder.post(t.as_bytes(), *id);
            }
            for t in &body {
                builder.post(t.as_bytes(), *id);
            }
        }
        WordIndex {
            key,
            run: builder.data(),
        }
    }

    pub fn key(&self) -> u64 {
        self.key
    }

    /// The documents the index covers, ascending.
    pub fn ids(&self) -> &[u64] {
        &self.run.ids
    }

    /// The index as bytes: the key, then the run file.
    pub fn encode(&self) -> Vec<u8> {
        let mut out = self.key.to_le_bytes().to_vec();
        // The run was made by `RunBuilder` or read by `parse_run`: it keeps the rules.
        if let Ok(bytes) = encode_run(&self.run) {
            out.extend_from_slice(&bytes);
        }
        out
    }

    /// Reads an index back; `None` for bytes that are not one.
    pub fn decode(bytes: &[u8]) -> Option<WordIndex> {
        let head = bytes.get(..8)?;
        let mut key: u64 = 0;
        for i in 0..8 {
            key = (key << 8) | *head.get(7 - i)? as u64;
        }
        let run = match parse_run(bytes.get(8..)?) {
            Ok(run) => run,
            Err(_) => return None,
        };
        if run.kind != WORD_KIND || !run.removed.is_empty() {
            return None;
        }
        Some(WordIndex { key, run })
    }

    fn lower_bound(&self, key: &[u8]) -> usize {
        let mut lo = 0;
        let mut hi = self.run.entries.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if self.run.entries[mid].0.as_slice() < key {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        lo
    }

    /// The documents that hold exactly this token.
    pub fn holding(&self, token: &str) -> Vec<u64> {
        let at = self.lower_bound(token.as_bytes());
        match self.run.entries.get(at) {
            Some((key, ids)) => {
                if key.as_slice() == token.as_bytes() {
                    ids.clone()
                } else {
                    Vec::new()
                }
            }
            None => Vec::new(),
        }
    }

    /// The documents that hold a token starting with `prefix`.
    pub fn holding_prefix(&self, prefix: &str) -> Vec<u64> {
        let mut at = self.lower_bound(prefix.as_bytes());
        let mut out: Vec<u64> = Vec::new();
        while at < self.run.entries.len() {
            let (key, ids) = &self.run.entries[at];
            if !key.starts_with(prefix.as_bytes()) {
                break;
            }
            out = union(&out, ids);
            at += 1;
        }
        out
    }

    /// The documents that may hold a prefix phrase: every token but the last, and a
    /// token the last one starts.
    pub fn candidates(&self, phrase: &[String]) -> Vec<u64> {
        let last = match phrase.last() {
            Some(last) => last,
            None => return Vec::new(),
        };
        let mut out = self.holding_prefix(last);
        for k in 0..phrase.len() - 1 {
            if out.is_empty() {
                break;
            }
            out = intersect(&out, &self.holding(&phrase[k]));
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn toks(s: &str) -> Vec<String> {
        tokens(s)
    }

    #[test]
    fn tokens_are_runs_of_letters_and_digits_in_lower_case() {
        assert_eq!(
            toks("Rate-Limit v2, ÉCOLE!"),
            ["rate", "limit", "v2", "école"]
        );
        assert!(toks(" -- ").is_empty());
    }

    // Ported: `prefix_phrases_are_counted_on_tokens`.
    #[test]
    fn prefix_phrases_are_counted_on_tokens() {
        let t = toks("rate limits and the rate-limiter: rate limit");
        assert_eq!(phrase_count(&t, &toks("rate")), 3);
        assert_eq!(phrase_count(&t, &toks("limit")), 3);
        assert_eq!(phrase_count(&t, &toks("rate-limit")), 3);
        assert_eq!(phrase_count(&t, &toks("rate limiter")), 1);
        assert_eq!(phrase_count(&t, &toks("limit rate")), 0);
        assert_eq!(phrase_count(&t, &[]), 0);
        assert_eq!(phrase_count(&toks("a"), &toks("a b")), 0);
    }

    // Ported: `note_scores_are_fts5_bm25_over_the_notes_given`, the arithmetic part.
    #[test]
    fn note_scores_are_bm25() {
        let notes = vec![
            NoteTerms {
                freq: vec![2.0, 0.0],
                len: 10.0,
            },
            NoteTerms {
                freq: vec![1.0, 4.0],
                len: 30.0,
            },
        ];
        let scores = note_scores(&notes, &[2, 1], 10);
        let idf0 = ((10.0 - 2.0 + 0.5) / 2.5f64).ln();
        let idf1 = ((10.0 - 1.0 + 0.5) / 1.5f64).ln();
        let avgdl = 20.0;
        let n0 = K1 * (1.0 - B + B * 10.0 / avgdl);
        let n1 = K1 * (1.0 - B + B * 30.0 / avgdl);
        let s0 = idf0 * 2.0 * 2.2 / (2.0 + n0) + idf1 * 0.0 * 2.2 / (0.0 + n0);
        let s1 = idf0 * 1.0 * 2.2 / (1.0 + n1) + idf1 * 4.0 * 2.2 / (4.0 + n1);
        assert_eq!(scores, vec![s0, s1]);
        // A term every note holds still counts, a little.
        let all = note_scores(&notes[..1], &[10, 10], 10);
        assert!(all[0] > 0.0 && all[0] < 1e-3);
        assert_eq!(
            note_scores(
                &[NoteTerms {
                    freq: vec![0.0],
                    len: 5.0
                }],
                &[1],
                3
            ),
            vec![1e-9]
        );
    }

    #[test]
    fn shares() {
        assert_eq!(score_share(1.0, 3.0), 0.3333);
        assert_eq!(score_share(5.0, 3.0), 1.0);
        assert_eq!(score_share(2.0, 0.0), 1.0);
        assert_eq!(score_share(f64::NAN, 3.0), 0.0);
        assert_eq!(score_share(f64::INFINITY, 3.0), 1.0);
    }

    #[test]
    fn the_word_index_narrows_and_round_trips() {
        let docs: Vec<(u64, &str, &str, usize)> = vec![
            (
                0,
                "Rate limits",
                "---\ntitle: Rate limits\n---\nThe limiter allows bursts.\n",
                3,
            ),
            (1, "Pricing", "Rate cards and limits\n", 0),
            (2, "Other", "nothing here\n", 0),
        ];
        let index = WordIndex::build(7, &docs);
        assert_eq!(index.ids(), &[0, 1, 2]);
        assert_eq!(index.holding("rate"), vec![0, 1]);
        assert_eq!(index.holding("title"), Vec::<u64>::new());
        assert_eq!(index.holding_prefix("limit"), vec![0, 1]);
        assert_eq!(index.candidates(&toks("rate limiter")), vec![0]);
        assert_eq!(index.candidates(&toks("zzz")), Vec::<u64>::new());
        let bytes = index.encode();
        assert_eq!(WordIndex::decode(&bytes), Some(index));
        assert_eq!(WordIndex::decode(&bytes[..bytes.len() - 1]), None);
        assert_eq!(WordIndex::decode(&[1, 2, 3]), None);
    }
}
