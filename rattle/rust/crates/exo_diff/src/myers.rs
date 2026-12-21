//! The Myers diff of imara-diff (`gix-imara-diff` 0.3.4, `src/myers.rs`,
//! `myers/preprocess.rs`, `myers/middle_snake.rs`), which is git's `xdiff`: the linear
//! space variant with git's preprocessing and its two heuristics that cut a long search
//! short. The histogram diff falls back on it for a region of frequent lines.
//!
//! The reference recurses on the lower half of each split and keeps its diagonals behind
//! raw pointers. Here the halves wait on an explicit stack and the diagonals are one
//! vector indexed through checked accessors.

use crate::budget::{Budget, Stop};
use crate::histogram::{Region, fill};

/// Minimum edit cost before the snake heuristic applies.
const HEUR_MIN_COST: u64 = 256;
/// The least value of the cost at which a search settles for the furthest path.
const MAX_COST_MIN: u64 = 256;
/// A run of matches longer than this is a "good" snake.
const SNAKE_CNT: i64 = 20;
const K_HEUR: u64 = 4;
/// A line occurring this often in the other side is "common", whatever the size.
const MAX_EQLIMIT: u64 = 1024;
/// Lines looked at on each side of a common line to decide whether to drop it.
const WINDOW_SIZE: usize = 100;

/// Scratch counts of each token in the two sides of a region, all zero between calls.
pub(crate) struct Counts {
    in_before: Vec<u32>,
    in_after: Vec<u32>,
}

impl Counts {
    pub(crate) fn new(num_tokens: usize) -> Counts {
        Counts {
            in_before: vec![0; num_tokens],
            in_after: vec![0; num_tokens],
        }
    }
}

/// git's `xdl_bogosqrt`: a power of two near the square root, rounded up.
pub(crate) fn bogo_sqrt(val: u64) -> u64 {
    let nbits = (64 - val.leading_zeros()).div_ceil(2);
    1u64 << nbits
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Occ {
    /// Not in the other side.
    None,
    /// In the other side.
    Some,
    /// In the other side very often.
    Common,
}

/// A side after the lines that cannot match were dropped (and marked changed).
struct Pruned {
    tokens: Vec<u32>,
    /// For each kept token, its position in the whole side.
    indices: Vec<u32>,
}

/// Marks the lines of `region` that the Myers diff removes and adds.
#[allow(clippy::too_many_arguments)]
pub(crate) fn diff(
    before: &[u32],
    after: &[u32],
    region: Region,
    counts: &mut Counts,
    removed: &mut [bool],
    added: &mut [bool],
    minimal: bool,
    budget: &mut Budget,
) -> Result<(), Stop> {
    let mut r = region;
    while r.b0 < r.b1 && r.a0 < r.a1 && before[r.b0] == after[r.a0] {
        r.b0 += 1;
        r.a0 += 1;
    }
    while r.b0 < r.b1 && r.a0 < r.a1 && before[r.b1 - 1] == after[r.a1 - 1] {
        r.b1 -= 1;
        r.a1 -= 1;
    }
    if r.b0 == r.b1 {
        fill(added, r.a0, r.a1);
        return Ok(());
    }
    if r.a0 == r.a1 {
        fill(removed, r.b0, r.b1);
        return Ok(());
    }
    // As git does, count over the region before its common ends were trimmed.
    let (len_before, len_after) = (region.b1 - region.b0, region.a1 - region.a0);
    budget.spend_len(len_before + len_after)?;
    for i in region.b0..region.b1 {
        counts.in_before[before[i] as usize] += 1;
    }
    for i in region.a0..region.a1 {
        counts.in_after[after[i] as usize] += 1;
    }
    let file1 = prune(
        before,
        r.b0,
        r.b1,
        &counts.in_after,
        eqlimit(len_before, minimal),
        removed,
    );
    let file2 = prune(
        after,
        r.a0,
        r.a1,
        &counts.in_before,
        eqlimit(len_after, minimal),
        added,
    );
    for i in region.b0..region.b1 {
        counts.in_before[before[i] as usize] = 0;
    }
    for i in region.a0..region.a1 {
        counts.in_after[after[i] as usize] = 0;
    }
    let (len1, len2) = (file1.tokens.len(), file2.tokens.len());
    let ndiags = len1 + len2 + 3;
    let mut myers = Myers {
        t1: &file1.tokens,
        t2: &file2.tokens,
        kvec: vec![0; 2 * ndiags + 2],
        kforward: len2 + 1,
        kbackward: ndiags + len2 + 1,
        max_cost: bogo_sqrt(ndiags as u64).max(MAX_COST_MIN),
    };
    let whole = Slice {
        lo1: 0,
        hi1: len1,
        lo2: 0,
        hi2: len2,
        need_min: minimal,
    };
    myers.run(
        whole,
        &file1.indices,
        &file2.indices,
        removed,
        added,
        budget,
    )
}

fn eqlimit(len: usize, minimal: bool) -> u64 {
    if minimal {
        u64::MAX
    } else {
        bogo_sqrt(len as u64).min(MAX_EQLIMIT)
    }
}

/// Drops from `file[from..to]` the lines that do not occur in the other side, and the
/// common lines that sit among such lines, marking each dropped line changed.
fn prune(
    file: &[u32],
    from: usize,
    to: usize,
    other_counts: &[u32],
    eqlimit: u64,
    changed: &mut [bool],
) -> Pruned {
    let mut status: Vec<Occ> = Vec::with_capacity(to - from);
    for i in from..to {
        let occurrences = u64::from(other_counts[file[i] as usize]);
        status.push(if occurrences == 0 {
            Occ::None
        } else if occurrences >= eqlimit {
            Occ::Common
        } else {
            Occ::Some
        });
    }
    let mut out = Pruned {
        tokens: Vec::new(),
        indices: Vec::new(),
    };
    for i in from..to {
        let drop = match status[i - from] {
            Occ::None => true,
            Occ::Some => false,
            Occ::Common => should_prune_common_line(&status, i - from),
        };
        if drop {
            changed[i] = true;
        } else {
            out.tokens.push(file[i]);
            out.indices.push(i as u32);
        }
    }
    out
}

/// git's `xdl_clean_mmatch`: a common line is dropped when, in the runs of unmatched and
/// common lines around it (up to [`WINDOW_SIZE`] each way), the unmatched lines number
/// more than three times the common ones. The line itself counts twice, as in git.
pub(crate) fn should_prune_common_line(status: &[Occ], pos: usize) -> bool {
    let mut unmatched_before = 0usize;
    let mut common_before = 1usize;
    let start = pos.saturating_sub(WINDOW_SIZE);
    let mut i = pos;
    while i > start {
        i -= 1;
        match status[i] {
            Occ::None => unmatched_before += 1,
            Occ::Common => common_before += 1,
            Occ::Some => break,
        }
    }
    if unmatched_before == 0 {
        return false;
    }
    let end = status.len().min(pos + WINDOW_SIZE + 1);
    let mut unmatched_after = 0usize;
    let mut common_after = 0usize;
    for j in pos..end {
        match status[j] {
            Occ::None => unmatched_after += 1,
            Occ::Common => common_after += 1,
            Occ::Some => break,
        }
    }
    if unmatched_after == 0 {
        return false;
    }
    unmatched_before + unmatched_after > 3 * (common_before + common_after)
}

/// A box of the pruned sides still to diff.
#[derive(Clone, Copy)]
struct Slice {
    lo1: usize,
    hi1: usize,
    lo2: usize,
    hi2: usize,
    /// Search this box without the heuristics.
    need_min: bool,
}

impl Slice {
    fn len1(&self) -> i64 {
        (self.hi1 - self.lo1) as i64
    }
    fn len2(&self) -> i64 {
        (self.hi2 - self.lo2) as i64
    }
}

struct Split {
    idx1: usize,
    idx2: usize,
    minimized_lo: bool,
    minimized_hi: bool,
}

struct Myers<'t> {
    t1: &'t [u32],
    t2: &'t [u32],
    /// Furthest positions by diagonal, for the forward and then the backward search.
    kvec: Vec<i32>,
    /// Where diagonal 0 of the forward search is in `kvec`.
    kforward: usize,
    /// Where diagonal 0 of the backward search is in `kvec`.
    kbackward: usize,
    max_cost: u64,
}

/// One direction of the search for a middle snake: its diagonals in use.
#[derive(Clone, Copy)]
struct Search {
    back: bool,
    base: usize,
    kmin: i64,
    kmax: i64,
    dmin: i64,
    dmax: i64,
}

enum Step {
    /// Nothing of note.
    Nothing,
    /// A good snake was seen.
    Snake,
    /// The two searches met here.
    Found(i64, i64),
}

impl Myers<'_> {
    fn read(&self, s: &Search, k: i64) -> Result<i64, Stop> {
        let at = (s.base as i64) + k;
        let at = usize::try_from(at).map_err(|_| Stop::Internal)?;
        match self.kvec.get(at) {
            Some(x) => Ok(i64::from(*x)),
            None => Err(Stop::Internal),
        }
    }

    fn write(&mut self, s: &Search, k: i64, x: i64) -> Result<(), Stop> {
        let at = (s.base as i64) + k;
        let at = usize::try_from(at).map_err(|_| Stop::Internal)?;
        let x = i32::try_from(x).map_err(|_| Stop::Internal)?;
        match self.kvec.get_mut(at) {
            Some(cell) => {
                *cell = x;
                Ok(())
            }
            None => Err(Stop::Internal),
        }
    }

    fn run(
        &mut self,
        whole: Slice,
        indices1: &[u32],
        indices2: &[u32],
        removed: &mut [bool],
        added: &mut [bool],
        budget: &mut Budget,
    ) -> Result<(), Stop> {
        let mut stack: Vec<Slice> = vec![whole];
        while let Some(start) = stack.pop() {
            let mut s = start;
            loop {
                budget.spend(1)?;
                while s.lo1 < s.hi1 && s.lo2 < s.hi2 && self.t1[s.lo1] == self.t2[s.lo2] {
                    s.lo1 += 1;
                    s.lo2 += 1;
                }
                while s.lo1 < s.hi1 && s.lo2 < s.hi2 && self.t1[s.hi1 - 1] == self.t2[s.hi2 - 1] {
                    s.hi1 -= 1;
                    s.hi2 -= 1;
                }
                if s.lo1 == s.hi1 {
                    for i in s.lo2..s.hi2 {
                        added[indices2[i] as usize] = true;
                    }
                    break;
                }
                if s.lo2 == s.hi2 {
                    for i in s.lo1..s.hi1 {
                        removed[indices1[i] as usize] = true;
                    }
                    break;
                }
                let split = self.split(&s, budget)?;
                if split.idx1 > s.hi1 - s.lo1 || split.idx2 > s.hi2 - s.lo2 {
                    return Err(Stop::Internal);
                }
                let (mid1, mid2) = (s.lo1 + split.idx1, s.lo2 + split.idx2);
                stack.push(Slice {
                    lo1: s.lo1,
                    hi1: mid1,
                    lo2: s.lo2,
                    hi2: mid2,
                    need_min: split.minimized_lo,
                });
                s = Slice {
                    lo1: mid1,
                    hi1: s.hi1,
                    lo2: mid2,
                    hi2: s.hi2,
                    need_min: split.minimized_hi,
                };
            }
        }
        Ok(())
    }

    fn new_search(&mut self, s: &Slice, back: bool) -> Result<Search, Stop> {
        let dmin = -s.len2();
        let dmax = s.len1();
        let kmid = if back { dmin + dmax } else { 0 };
        let search = Search {
            back,
            base: if back { self.kbackward } else { self.kforward },
            kmin: kmid,
            kmax: kmid,
            dmin,
            dmax,
        };
        self.write(&search, kmid, if back { s.len1() } else { 0 })?;
        Ok(search)
    }

    /// Widens the diagonals in use by one each way, turning back at the box's edge.
    fn next_d(&mut self, search: &mut Search) -> Result<(), Stop> {
        let init = if search.back {
            i64::from(i32::MAX)
        } else {
            i64::from(i32::MIN)
        };
        if search.kmin > search.dmin {
            search.kmin -= 1;
            self.write(search, search.kmin - 1, init)?;
        } else {
            search.kmin += 1;
        }
        if search.kmax < search.dmax {
            search.kmax += 1;
            self.write(search, search.kmax + 1, init)?;
        } else {
            search.kmax -= 1;
        }
        Ok(())
    }

    /// Extends every diagonal of `search` by one edit and the snake after it. With
    /// `other`, stops where the two searches overlap.
    fn step(
        &mut self,
        s: &Slice,
        search: &Search,
        other: Option<&Search>,
        budget: &mut Budget,
    ) -> Result<Step, Stop> {
        let (len1, len2) = (s.len1(), s.len2());
        let mut res = Step::Nothing;
        let mut k = search.kmax;
        while k >= search.kmin {
            let below = self.read(search, k - 1)?;
            let above = self.read(search, k + 1)?;
            let mut idx1 = if search.back {
                if below < above { below } else { above - 1 }
            } else if below >= above {
                below + 1
            } else {
                above
            };
            let mut idx2 = idx1 - k;
            let mut off = 0i64;
            if search.back {
                if idx1 > 0 && idx2 > 0 && idx1 <= len1 && idx2 <= len2 {
                    let (mut i, mut j) = (s.lo1 + idx1 as usize, s.lo2 + idx2 as usize);
                    while i > s.lo1 && j > s.lo2 && self.t1[i - 1] == self.t2[j - 1] {
                        i -= 1;
                        j -= 1;
                        off += 1;
                    }
                }
            } else if idx1 >= 0 && idx2 >= 0 && idx1 < len1 && idx2 < len2 {
                let (mut i, mut j) = (s.lo1 + idx1 as usize, s.lo2 + idx2 as usize);
                while i < s.hi1 && j < s.hi2 && self.t1[i] == self.t2[j] {
                    i += 1;
                    j += 1;
                    off += 1;
                }
            }
            budget.spend(1 + off as u64)?;
            if off > SNAKE_CNT {
                res = Step::Snake;
            }
            if search.back {
                idx1 -= off;
                idx2 -= off;
            } else {
                idx1 += off;
                idx2 += off;
            }
            self.write(search, k, idx1)?;
            if let Some(other) = other {
                if k >= other.kmin && k <= other.kmax {
                    let theirs = self.read(other, k)?;
                    let met = if search.back {
                        idx1 <= theirs
                    } else {
                        theirs <= idx1
                    };
                    if met {
                        return Ok(Step::Found(idx1, idx2));
                    }
                }
            }
            k -= 2;
        }
        Ok(res)
    }

    /// The furthest point any diagonal of `search` reached: its distance from the corner
    /// the search started at (as a sum of positions) and its position in the first side.
    fn best_position(&self, s: &Slice, search: &Search) -> Result<(i64, i64), Stop> {
        let (len1, len2) = (s.len1(), s.len2());
        let mut best_distance = if search.back { i64::MAX } else { -1 };
        let mut best_idx1 = if search.back { i64::from(i32::MAX) } else { -1 };
        let mut k = search.kmax;
        while k >= search.kmin {
            let mut idx1 = self.read(search, k)?;
            if search.back {
                idx1 = idx1.max(0);
            } else {
                idx1 = idx1.min(len1);
            }
            let mut idx2 = idx1 - k;
            if search.back {
                if idx2 < 0 {
                    idx1 = k;
                    idx2 = 0;
                }
            } else if idx2 > len2 {
                idx1 = len2 + k;
                idx2 = len2;
            }
            let distance = idx1 + idx2;
            let better = if search.back {
                distance < best_distance
            } else {
                distance > best_distance
            };
            if better {
                best_distance = distance;
                best_idx1 = idx1;
            }
            k -= 2;
        }
        Ok((best_distance, best_idx1))
    }

    /// git's snake heuristic: among the diagonals of `search`, the point furthest along
    /// (penalised by its distance from the main diagonal) that ends a run of
    /// [`SNAKE_CNT`] matches, when it is far enough for the edit cost `ec`.
    fn found_snake(&self, s: &Slice, search: &Search, ec: u64) -> Result<Option<(i64, i64)>, Stop> {
        let (len1, len2) = (s.len1(), s.len2());
        let mut best_score = 0u64;
        let mut best = (0i64, 0i64);
        let mut k = search.kmax;
        while k >= search.kmin {
            let idx1 = self.read(search, k)?;
            let idx2 = idx1 - k;
            let inside = if search.back {
                idx1 >= 0 && idx1 < len1 - SNAKE_CNT && idx2 >= 0 && idx2 < len2 - SNAKE_CNT
            } else {
                idx1 >= SNAKE_CNT && idx1 < len1 && idx2 >= SNAKE_CNT && idx2 < len2
            };
            if inside {
                let distance = if search.back {
                    (len1 - idx1) + (len2 - idx2)
                } else {
                    idx1 + idx2
                };
                let score = (distance as u64) + k.unsigned_abs();
                if score > K_HEUR * ec && score > best_score && self.is_snake(s, search, idx1, idx2)
                {
                    best = (idx1, idx2);
                    best_score = score;
                }
            }
            k -= 2;
        }
        if best_score > 0 {
            Ok(Some(best))
        } else {
            Ok(None)
        }
    }

    /// Whether [`SNAKE_CNT`] matches lie at `(idx1, idx2)` in the direction the search
    /// came from. The caller has checked that many lines exist.
    ///
    /// For the forward search the reference zips the two prefixes and reverses the zip,
    /// which pairs lines by their distance from the *start* of the shorter prefix, not
    /// from `(idx1, idx2)`: it compares the same positions of both sides. That decides
    /// where a long search is cut, so it is kept.
    fn is_snake(&self, s: &Slice, search: &Search, idx1: i64, idx2: i64) -> bool {
        let count = SNAKE_CNT as usize;
        if search.back {
            let (i, j) = (s.lo1 + idx1 as usize, s.lo2 + idx2 as usize);
            for n in 0..count {
                if i + n >= s.hi1 || j + n >= s.hi2 {
                    break;
                }
                if self.t1[i + n] != self.t2[j + n] {
                    return false;
                }
            }
            true
        } else {
            let shorter = idx1.min(idx2) as usize;
            for n in 0..count {
                if n >= shorter {
                    break;
                }
                let at = shorter - 1 - n;
                if self.t1[s.lo1 + at] != self.t2[s.lo2 + at] {
                    return false;
                }
            }
            true
        }
    }

    /// Where to cut the box in two: the middle snake, or a point a heuristic settles for.
    fn split(&mut self, s: &Slice, budget: &mut Budget) -> Result<Split, Stop> {
        let mut forward = self.new_search(s, false)?;
        let mut backward = self.new_search(s, true)?;
        let is_odd = (s.len2() - s.len1()) & 1 != 0;
        let mut ec = 0u64;
        loop {
            ec += 1;
            let mut found_snake = false;
            self.next_d(&mut forward)?;
            let meet = if is_odd { Some(&backward) } else { None };
            match self.step(s, &forward, meet, budget)? {
                Step::Nothing => {}
                Step::Snake => found_snake = true,
                Step::Found(idx1, idx2) => return exact_split(idx1, idx2),
            }
            self.next_d(&mut backward)?;
            let meet = if is_odd { None } else { Some(&forward) };
            match self.step(s, &backward, meet, budget)? {
                Step::Nothing => {}
                Step::Snake => found_snake = true,
                Step::Found(idx1, idx2) => return exact_split(idx1, idx2),
            }
            if s.need_min {
                continue;
            }
            if found_snake && ec > HEUR_MIN_COST {
                if let Some((idx1, idx2)) = self.found_snake(s, &forward, ec)? {
                    return make_split(idx1, idx2, true, false);
                }
                if let Some((idx1, idx2)) = self.found_snake(s, &backward, ec)? {
                    return make_split(idx1, idx2, false, true);
                }
            }
            if ec >= self.max_cost {
                break;
            }
        }
        let (distance_forward, idx1_forward) = self.best_position(s, &forward)?;
        let (distance_backward, idx1_backward) = self.best_position(s, &backward)?;
        if distance_forward > s.len1() + s.len2() - distance_backward {
            make_split(idx1_forward, distance_forward - idx1_forward, true, false)
        } else {
            make_split(
                idx1_backward,
                distance_backward - idx1_backward,
                false,
                true,
            )
        }
    }
}

fn exact_split(idx1: i64, idx2: i64) -> Result<Split, Stop> {
    make_split(idx1, idx2, true, true)
}

fn make_split(idx1: i64, idx2: i64, minimized_lo: bool, minimized_hi: bool) -> Result<Split, Stop> {
    Ok(Split {
        idx1: usize::try_from(idx1).map_err(|_| Stop::Internal)?,
        idx2: usize::try_from(idx2).map_err(|_| Stop::Internal)?,
        minimized_lo,
        minimized_hi,
    })
}
