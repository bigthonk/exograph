//! The histogram diff of imara-diff (`gix-imara-diff` 0.3.4, `src/histogram.rs` and
//! `src/histogram/lcs.rs`), which gix selects with `Algorithm::Histogram`.
//!
//! It finds the longest stretch common to both sides among the lines that are rarest in
//! the old side, keeps it, and repeats on what lies before and after it. A stretch whose
//! every common line occurs more than [`MAX_CHAIN_LEN`] times in the old side is handed
//! to the Myers diff. The reference recurses on the part before the common stretch; here
//! the parts wait on an explicit stack, and each is independent of the others, so the
//! marks are the same.

use crate::budget::{Budget, Stop};
use crate::myers;

/// A line occurring more often than this in the old side of a region cannot anchor it.
const MAX_CHAIN_LEN: u32 = 63;
const NONE: u32 = u32::MAX;

/// A box of the edit graph: lines `b0..b1` of the old side against `a0..a1` of the new.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Region {
    pub(crate) b0: usize,
    pub(crate) b1: usize,
    pub(crate) a0: usize,
    pub(crate) a1: usize,
}

/// Where each token occurs in the old side of the region being searched.
struct Occurrences {
    /// By token: its first position in the region, or [`NONE`].
    first: Vec<u32>,
    /// By token: how many times it occurs in the region, counted no further than
    /// `MAX_CHAIN_LEN + 1`. The reference's lists stop growing there, so a line that
    /// occurs more often counts as that many and only its first occurrences are anchors.
    count: Vec<u32>,
    /// By old position: the next position of the same token, or [`NONE`].
    next: Vec<u32>,
}

impl Occurrences {
    fn populate(&mut self, before: &[u32], b0: usize, b1: usize) {
        let mut i = b1;
        while i > b0 {
            i -= 1;
            let token = before[i] as usize;
            self.next[i] = self.first[token];
            self.first[token] = i as u32;
            if self.count[token] <= MAX_CHAIN_LEN {
                self.count[token] += 1;
            }
        }
    }

    fn clear(&mut self, before: &[u32], b0: usize, b1: usize) {
        for i in b0..b1 {
            let token = before[i] as usize;
            self.first[token] = NONE;
            self.count[token] = 0;
        }
    }
}

/// A common stretch: `len` lines from `before_start` and from `after_start`.
#[derive(Clone, Copy, Debug)]
struct Lcs {
    before_start: usize,
    after_start: usize,
    len: usize,
}

struct LcsSearch {
    lcs: Lcs,
    min_occurrences: u32,
    found_cs: bool,
}

/// Marks the lines of `region` that the histogram diff removes and adds.
///
/// `before` and `after` hold tokens below `num_tokens`; `removed` and `added` are as long
/// as they are, and false throughout `region` on entry.
pub(crate) fn diff(
    before: &[u32],
    after: &[u32],
    region: Region,
    num_tokens: usize,
    removed: &mut [bool],
    added: &mut [bool],
    budget: &mut Budget,
) -> Result<(), Stop> {
    let mut occurrences = Occurrences {
        first: vec![NONE; num_tokens],
        count: vec![0; num_tokens],
        next: vec![NONE; before.len()],
    };
    let mut counts = myers::Counts::new(num_tokens);
    let mut stack: Vec<Region> = vec![region];
    while let Some(start) = stack.pop() {
        let mut r = start;
        loop {
            if r.b0 == r.b1 {
                fill(added, r.a0, r.a1);
                break;
            }
            if r.a0 == r.a1 {
                fill(removed, r.b0, r.b1);
                break;
            }
            budget.spend_len((r.b1 - r.b0) + (r.a1 - r.a0))?;
            occurrences.populate(before, r.b0, r.b1);
            let found = find_lcs(before, after, r, &occurrences, budget);
            occurrences.clear(before, r.b0, r.b1);
            match found? {
                None => {
                    // Every common line is frequent: the histogram's quadratic case.
                    myers::diff(before, after, r, &mut counts, removed, added, false, budget)?;
                    break;
                }
                Some(lcs) => {
                    if lcs.len == 0 {
                        // Nothing in common.
                        fill(added, r.a0, r.a1);
                        fill(removed, r.b0, r.b1);
                        break;
                    }
                    stack.push(Region {
                        b0: r.b0,
                        b1: lcs.before_start,
                        a0: r.a0,
                        a1: lcs.after_start,
                    });
                    r = Region {
                        b0: lcs.before_start + lcs.len,
                        b1: r.b1,
                        a0: lcs.after_start + lcs.len,
                        a1: r.a1,
                    };
                }
            }
        }
    }
    Ok(())
}

pub(crate) fn fill(flags: &mut [bool], from: usize, to: usize) {
    for i in from..to {
        flags[i] = true;
    }
}

/// The common stretch to split `r` at. `Ok(None)` when the sides share lines but all of
/// them are frequent; a stretch of length 0 when they share none.
fn find_lcs(
    before: &[u32],
    after: &[u32],
    r: Region,
    occ: &Occurrences,
    budget: &mut Budget,
) -> Result<Option<Lcs>, Stop> {
    let mut search = LcsSearch {
        lcs: Lcs {
            before_start: r.b0,
            after_start: r.a0,
            len: 0,
        },
        min_occurrences: MAX_CHAIN_LEN + 1,
        found_cs: false,
    };
    let mut pos = r.a0;
    while pos < r.a1 {
        budget.spend(1)?;
        let token = after[pos] as usize;
        let count = occ.count[token];
        if count != 0 {
            search.found_cs = true;
            if count <= search.min_occurrences {
                pos = update_lcs(&mut search, pos, token, before, after, r, occ, budget)?;
                continue;
            }
        }
        pos += 1;
    }
    if !search.found_cs || search.min_occurrences <= MAX_CHAIN_LEN {
        Ok(Some(search.lcs))
    } else {
        Ok(None)
    }
}

/// Tries every old occurrence of the line at `after_pos` as an anchor, widening each to
/// the whole common stretch around it, and keeps the best. Returns the new position to
/// search from: past every stretch seen.
#[allow(clippy::too_many_arguments)]
fn update_lcs(
    search: &mut LcsSearch,
    after_pos: usize,
    token: usize,
    before: &[u32],
    after: &[u32],
    r: Region,
    occ: &Occurrences,
    budget: &mut Budget,
) -> Result<usize, Stop> {
    let mut next_after = after_pos + 1;
    let mut anchor = occ.first[token];
    // Anchors still to take after this one: the occurrences the reference keeps.
    let mut anchors_left = occ.count[token].saturating_sub(1);
    while anchor != NONE {
        budget.spend(1)?;
        let anchor_pos = anchor as usize;
        let mut occurrences = occ.count[token];
        let mut start1 = anchor_pos;
        let mut start2 = after_pos;
        while start1 > r.b0 && start2 > r.a0 && before[start1 - 1] == after[start2 - 1] {
            budget.spend(1)?;
            start1 -= 1;
            start2 -= 1;
            if occurrences > 1 {
                occurrences = occurrences.min(occ.count[before[start1] as usize]);
            }
        }
        let mut end1 = anchor_pos + 1;
        let mut end2 = after_pos + 1;
        while end1 < r.b1 && end2 < r.a1 && before[end1] == after[end2] {
            budget.spend(1)?;
            if occurrences > 1 {
                occurrences = occurrences.min(occ.count[before[end1] as usize]);
            }
            end1 += 1;
            end2 += 1;
        }
        if next_after < end2 {
            next_after = end2;
        }
        let len = end2 - start2;
        if search.lcs.len < len || search.min_occurrences > occurrences {
            search.min_occurrences = occurrences;
            search.lcs = Lcs {
                before_start: start1,
                after_start: start2,
                len,
            };
        }
        // The next anchor is the next occurrence past the stretch. The reference compares
        // the old position with the end of the stretch in the *new* side, both counted
        // from the start of the region; the hunks depend on it, so it is kept.
        let limit = end2 - r.a0;
        loop {
            if anchors_left == 0 {
                anchor = NONE;
                break;
            }
            anchors_left -= 1;
            anchor = occ.next[anchor as usize];
            if anchor == NONE {
                break;
            }
            budget.spend(1)?;
            if (anchor as usize) - r.b0 > limit {
                break;
            }
        }
    }
    Ok(next_after)
}
