//! Lines, and lines as integer tokens.
//!
//! A line ends after its `\n` and holds it, so the last line of a content that does not
//! end with `\n` differs from the same text followed by one (imara-diff's `ByteLines`).
//! Equal lines get equal tokens, numbered from 0 in order of first appearance, the old
//! content first.

/// The lines of `data`, each with its `\n` when it has one. Empty content has none.
pub fn split_lines(data: &[u8]) -> Vec<&[u8]> {
    let mut out: Vec<&[u8]> = Vec::new();
    let mut start = 0usize;
    for i in 0..data.len() {
        if data[i] == b'\n' {
            out.push(&data[start..i + 1]);
            start = i + 1;
        }
    }
    if start < data.len() {
        out.push(&data[start..]);
    }
    out
}

/// Two contents as tokens.
#[derive(Clone, Debug)]
pub struct Interned<'a> {
    /// One token per line of the old content.
    pub before: Vec<u32>,
    /// One token per line of the new content.
    pub after: Vec<u32>,
    /// The line each token stands for, indexed by token.
    pub lines: Vec<&'a [u8]>,
}

/// Slots tried per line, on average, before the table is given up for the sort.
const PROBES_PER_LINE: usize = 8;

/// Interns the lines of both contents. `None` when there are 2^31 lines or more in all,
/// which no token can number (the reference's limit).
pub fn intern<'a>(old: &'a [u8], new: &'a [u8]) -> Option<Interned<'a>> {
    let old_lines = split_lines(old);
    let new_lines = split_lines(new);
    let split = old_lines.len();
    let mut all = old_lines;
    all.extend_from_slice(&new_lines);
    if all.len() >= (i32::MAX as usize) {
        return None;
    }
    let max_probes = all.len().saturating_mul(PROBES_PER_LINE).saturating_add(64);
    let tokens = match intern_hashed(&all, max_probes) {
        Some(tokens) => tokens,
        None => intern_sorted(&all),
    };
    let mut lines: Vec<&'a [u8]> = Vec::new();
    for i in 0..all.len() {
        if tokens[i] as usize == lines.len() {
            lines.push(all[i]);
        }
    }
    let mut before = tokens;
    let after = before.split_off(split);
    Some(Interned {
        before,
        after,
        lines,
    })
}

/// FNV-1a over the bytes, then a multiply-shift mix so the low bits depend on all of it.
fn hash_line(line: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for i in 0..line.len() {
        h ^= u64::from(line[i]);
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    }
    h ^= h >> 32;
    h = h.wrapping_mul(0x9e37_79b9_7f4a_7c15);
    h ^ (h >> 29)
}

/// Tokens by an open-addressing table with linear probing. The table never grows: it is
/// sized for every line being distinct. `None` when more than `max_probes` slots were
/// tried in all, which at [`PROBES_PER_LINE`] a line only lines built to collide can
/// cause; the caller then sorts instead, so the time stays bounded.
pub(crate) fn intern_hashed(all: &[&[u8]], max_probes: usize) -> Option<Vec<u32>> {
    let mut capacity = 16usize;
    while capacity < all.len().saturating_mul(2) {
        capacity = capacity.checked_mul(2)?;
    }
    let mask = capacity - 1;
    // A slot holds the index in `all` of a token's first line, plus one; 0 is empty.
    let mut slots: Vec<u32> = vec![0; capacity];
    let mut hashes: Vec<u64> = Vec::with_capacity(all.len());
    let mut tokens: Vec<u32> = Vec::with_capacity(all.len());
    let mut next_token = 0u32;
    let mut probes_left = max_probes;
    for i in 0..all.len() {
        let hash = hash_line(all[i]);
        hashes.push(hash);
        let mut slot = (hash as usize) & mask;
        loop {
            if probes_left == 0 {
                return None;
            }
            probes_left -= 1;
            let held = slots[slot];
            if held == 0 {
                slots[slot] = (i as u32) + 1;
                tokens.push(next_token);
                next_token += 1;
                break;
            }
            let first = (held - 1) as usize;
            if hashes[first] == hash && all[first] == all[i] {
                tokens.push(tokens[first]);
                break;
            }
            slot = (slot + 1) & mask;
        }
    }
    Some(tokens)
}

/// The same tokens by sorting the lines: no hashing, `O(n log n)` comparisons.
pub(crate) fn intern_sorted(all: &[&[u8]]) -> Vec<u32> {
    let mut order: Vec<u32> = Vec::with_capacity(all.len());
    for i in 0..all.len() {
        order.push(i as u32);
    }
    order.sort_unstable_by(|x, y| {
        let (i, j) = (*x as usize, *y as usize);
        all[i].cmp(all[j]).then(i.cmp(&j))
    });
    // `first[i]`: the first line equal to line `i`.
    let mut first: Vec<u32> = vec![0; all.len()];
    let mut leader = 0u32;
    for n in 0..order.len() {
        let i = order[n] as usize;
        if n == 0 || all[i] != all[leader as usize] {
            leader = order[n];
        }
        first[i] = leader;
    }
    let mut tokens: Vec<u32> = vec![0; all.len()];
    let mut next_token = 0u32;
    for i in 0..all.len() {
        let lead = first[i] as usize;
        if lead == i {
            tokens[i] = next_token;
            next_token += 1;
        } else {
            tokens[i] = tokens[lead];
        }
    }
    tokens
}
