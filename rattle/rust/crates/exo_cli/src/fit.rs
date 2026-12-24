//! The byte cap of every answer (contract 3.2, "Cuts"): a port of `fit_answer` in the
//! reference's `src/mcp/support.rs`. `exo_mcp` leaves this duty to the binary.
//!
//! The reference works on a `serde_json::Value`, whose objects are sorted by key. The
//! functions here keep an object sorted whenever they add `"cut"` to it, and
//! [`fit_answer`] expects a sorted answer ([`exo_json::Value::sort_all_keys`]), so the
//! walks visit the same members in the same order and pick the same list on a tie.

use exo_json::Value;

/// The most bytes of compact JSON one answer holds.
pub const ANSWER_MAX_BYTES: usize = exo_mcp::error::ANSWER_MAX_BYTES;

/// What a shortened content string keeps at least, in bytes.
const CUT_KEEPS: usize = 256;

/// The keys whose strings are verbatim content, and so may be shortened.
const CONTENT_KEYS: [&str; 4] = ["text", "body", "signature", "subject"];

/// The keys whose strings are locations, ids or cursors: the last guard shortens every
/// string but these, which a client passes back.
const LOCATION_KEYS: [&str; 18] = [
    "repo",
    "path",
    "commit",
    "symbol",
    "note",
    "checksum",
    "line_id",
    "vault",
    "cursor",
    "id",
    "write_id",
    "anchor",
    "head",
    "ref",
    "parents",
    "stopped_at",
    "key",
    "node",
];

/// The bytes `"cut":true,` adds to an object.
const CUT_MARK_BYTES: usize = 11;

/// How many times the last guard cuts a nested list before it gives up.
const LIST_ROUNDS: usize = 64;

/// How deep the walks go. An answer nested deeper than this (no tool builds one) is
/// left as it is below that depth; the caller checks the size of what is left.
pub const MAX_DEPTH: usize = 128;

fn json_len(value: &Value) -> usize {
    exo_json::to_vec(value).len()
}

fn contains(keys: &[&str], key: &str) -> bool {
    for one in keys {
        if *one == key {
            return true;
        }
    }
    false
}

/// Which strings a round of shortening may shorten.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Strings {
    /// Those under [`CONTENT_KEYS`], or in a list under one.
    Content,
    /// Every string but those under [`LOCATION_KEYS`].
    AllButLocations,
}

impl Strings {
    fn under(self, key: &str) -> bool {
        match self {
            Strings::Content => contains(&CONTENT_KEYS, key),
            Strings::AllButLocations => !contains(&LOCATION_KEYS, key),
        }
    }
}

/// Marks an object as cut, keeping its keys sorted.
fn mark_cut(value: &mut Value) {
    if let Value::Object(map) = value {
        map.insert("cut", Value::Bool(true));
        map.sort_keys();
    }
}

/// Keeps a sorted answer within `cap` bytes of compact JSON, and says where it cut.
///
/// First the content strings are shortened, the longest first and all to the same
/// length, never below 256 bytes; each object that held one gets `"cut": true`. If that
/// is not enough, the longest list of the answer's own fields loses items from its end
/// and the answer itself gets `"cut": true`. If the answer is still over, every other
/// string except locations, ids and cursors is shortened the same way, and then the
/// longest list with more than one item anywhere in the answer loses items from its
/// end, until the answer fits or no list can lose more. Returns whether anything was
/// cut; the caller checks the size of what is left.
pub fn fit_answer(answer: &mut Value, cap: usize) -> bool {
    let mut cut = shorten_strings(answer, cap, Strings::Content);
    if json_len(answer) <= cap {
        return cut;
    }
    if cut_top_list(answer, cap) {
        cut = true;
    }
    if json_len(answer) <= cap {
        return cut;
    }
    if shorten_strings(answer, cap, Strings::AllButLocations) {
        cut = true;
    }
    for _ in 0..LIST_ROUNDS {
        if json_len(answer) <= cap || !cut_longest_list(answer, cap) {
            break;
        }
        cut = true;
    }
    cut
}

/// What shortening every string longer than `keep` to `keep` bytes saves.
fn saves(lens: &[usize], keep: usize) -> usize {
    let mut total = 0usize;
    for n in lens {
        if *n > keep {
            total = total.saturating_add((*n - keep).saturating_sub(CUT_MARK_BYTES));
        }
    }
    total
}

fn shorten_strings(answer: &mut Value, cap: usize, which: Strings) -> bool {
    let mut cut = false;
    // Escapes make the JSON longer than the strings, so it may take a few rounds.
    for _ in 0..4 {
        let size = json_len(answer);
        if size <= cap {
            return cut;
        }
        let mut lens = Vec::new();
        string_lens(answer, false, which, &mut lens, 0);
        let mut longest = 0usize;
        for n in &lens {
            if *n > longest {
                longest = *n;
            }
        }
        if lens.is_empty() || longest <= CUT_KEEPS {
            break;
        }
        let over = size - cap;
        // The longest length to keep that saves enough, or the floor.
        let mut lo = CUT_KEEPS;
        let mut hi = longest;
        if saves(&lens, lo) < over {
            hi = lo;
        }
        while lo < hi {
            let mid = lo + (hi - lo).div_ceil(2);
            if saves(&lens, mid) >= over {
                lo = mid;
            } else {
                hi = mid - 1;
            }
        }
        shorten(answer, lo, false, which, 0);
        cut = true;
    }
    cut
}

/// Drops items from the end of `items`, keeping one, until `over` bytes are gone.
fn drop_tail(items: &mut Vec<Value>, over: usize) {
    let mut over = over;
    while over > 0 && items.len() > 1 {
        let gone = match items.pop() {
            Some(item) => json_len(&item).saturating_add(1),
            None => 0,
        };
        over = over.saturating_sub(gone);
    }
}

/// The longest list of the answer's own fields loses items from its end, keeping one,
/// and the answer gets `"cut": true`. False when no such list has two items.
fn cut_top_list(answer: &mut Value, cap: usize) -> bool {
    let size = json_len(answer);
    let fields = match answer.as_object_mut() {
        Some(fields) => fields,
        None => return false,
    };
    let mut longest: Option<(usize, String)> = None;
    for (key, value) in fields.entries() {
        if let Value::Array(items) = value {
            if items.len() > 1 {
                let len = json_len(value);
                // The last of equals, as `max_by_key` picks.
                let better = match &longest {
                    Some((best, _)) => len >= *best,
                    None => true,
                };
                if better {
                    longest = Some((len, key.clone()));
                }
            }
        }
    }
    let key = match longest {
        Some((_, key)) => key,
        None => return false,
    };
    if let Some(Value::Array(items)) = fields.get_mut(&key) {
        drop_tail(
            items,
            size.saturating_add(CUT_MARK_BYTES).saturating_sub(cap),
        );
    }
    mark_cut(answer);
    true
}

/// One step from a value to a child: a key of an object or an index of a list.
#[derive(Clone)]
enum Step {
    Key(String),
    Index(usize),
}

fn child<'a>(value: &'a mut Value, step: &Step) -> Option<&'a mut Value> {
    match step {
        Step::Key(key) => match value {
            Value::Object(map) => map.get_mut(key),
            _ => None,
        },
        Step::Index(i) => match value {
            Value::Array(items) => items.get_mut(*i),
            _ => None,
        },
    }
}

/// The longest list with more than one item anywhere in the answer, by its bytes of
/// JSON, loses items from its end, keeping one; the object that holds it and the answer
/// get `"cut": true`. False when there is no such list.
fn cut_longest_list(answer: &mut Value, cap: usize) -> bool {
    let size = json_len(answer);
    let mut best: Option<(usize, Vec<Step>)> = None;
    let mut at = Vec::new();
    longest_list(answer, &mut at, &mut best, 0);
    let path = match best {
        Some((_, path)) => path,
        None => return false,
    };
    let (last, parents) = match path.split_last() {
        Some(split) => split,
        None => return false,
    };
    {
        let mut holder: &mut Value = &mut *answer;
        for step in parents {
            holder = match child(holder, step) {
                Some(next) => next,
                None => return false,
            };
        }
        if let Some(Value::Array(items)) = child(holder, last) {
            drop_tail(
                items,
                size.saturating_add(2 * CUT_MARK_BYTES).saturating_sub(cap),
            );
        }
        mark_cut(holder);
    }
    mark_cut(answer);
    true
}

/// Walks `value` once and keeps in `best` the biggest list with more than one item,
/// with the path to it. Returns the bytes of `value` as compact JSON, near enough to
/// compare lists.
fn longest_list(
    value: &Value,
    at: &mut Vec<Step>,
    best: &mut Option<(usize, Vec<Step>)>,
    depth: usize,
) -> usize {
    if depth >= MAX_DEPTH {
        return json_len(value);
    }
    match value {
        Value::Object(map) => {
            let mut size = 2usize.saturating_add(map.len().saturating_sub(1));
            for (key, item) in map.entries() {
                at.push(Step::Key(key.clone()));
                let inner = longest_list(item, at, best, depth + 1);
                size = size
                    .saturating_add(key.len())
                    .saturating_add(3)
                    .saturating_add(inner);
                at.pop();
            }
            size
        }
        Value::Array(items) => {
            let mut size = 2usize.saturating_add(items.len().saturating_sub(1));
            for (i, item) in items.iter().enumerate() {
                at.push(Step::Index(i));
                size = size.saturating_add(longest_list(item, at, best, depth + 1));
                at.pop();
            }
            if items.len() > 1 && !at.is_empty() {
                let better = match best {
                    Some((b, _)) => size > *b,
                    None => true,
                };
                if better {
                    *best = Some((size, at.clone()));
                }
            }
            size
        }
        other => json_len(other),
    }
}

/// The byte lengths of the strings `which` names under `value`.
fn string_lens(value: &Value, wanted: bool, which: Strings, out: &mut Vec<usize>, depth: usize) {
    if depth >= MAX_DEPTH {
        return;
    }
    match value {
        Value::Object(map) => {
            for (key, item) in map.entries() {
                string_lens(item, which.under(key), which, out, depth + 1);
            }
        }
        Value::Array(items) => {
            for item in items {
                string_lens(item, wanted, which, out, depth + 1);
            }
        }
        Value::String(s) if wanted => {
            out.push(s.len());
        }
        _ => {}
    }
}

/// Shortens the strings `which` names under `value` to at most `keep` bytes, on a
/// character boundary. Each object that held one gets `"cut": true`; returns whether a
/// string was shortened that no object below has flagged yet.
fn shorten(value: &mut Value, keep: usize, wanted: bool, which: Strings, depth: usize) -> bool {
    if depth >= MAX_DEPTH {
        return false;
    }
    match value {
        Value::Object(map) => {
            let mut keys = Vec::with_capacity(map.len());
            for key in map.keys() {
                keys.push(key.to_string());
            }
            let mut any = false;
            for key in &keys {
                if let Some(item) = map.get_mut(key) {
                    if shorten(item, keep, which.under(key), which, depth + 1) {
                        any = true;
                    }
                }
            }
            if any {
                map.insert("cut", Value::Bool(true));
                map.sort_keys();
            }
            false
        }
        Value::Array(items) => {
            let mut any = false;
            for item in items.iter_mut() {
                if shorten(item, keep, wanted, which, depth + 1) {
                    any = true;
                }
            }
            any
        }
        Value::String(s) if wanted && s.len() > keep => {
            let mut at = keep;
            while at > 0 && !s.is_char_boundary(at) {
                at -= 1;
            }
            s.truncate(at);
            true
        }
        _ => false,
    }
}

/// [`fit_answer`] at the contract's cap, then the check of what is left: an answer that
/// is over even with its text and lists cut is not served. `Err` holds the size.
pub fn fit_or_size(answer: &mut Value) -> Result<(), usize> {
    fit_answer(answer, ANSWER_MAX_BYTES);
    let size = json_len(answer);
    if size > ANSWER_MAX_BYTES {
        Err(size)
    } else {
        Ok(())
    }
}
