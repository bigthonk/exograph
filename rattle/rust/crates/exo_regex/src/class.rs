//! Sets of code points as sorted ranges, with the set operations a character class
//! needs and simple case folding.

use crate::tables::CASE_FOLD;

/// The largest code point.
pub const MAX_CODE_POINT: u32 = 0x10FFFF;

/// A set of code points.
///
/// The ranges are inclusive, sorted, and neither overlap nor touch, so two equal sets
/// have equal ranges. A range may cover the surrogates `U+D800..=U+DFFF`; no `char` is
/// one, so that never shows in a match.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ClassSet {
    ranges: Vec<(u32, u32)>,
}

impl ClassSet {
    /// The empty set.
    pub fn new() -> ClassSet {
        ClassSet { ranges: Vec::new() }
    }

    /// The set of the given ranges, in any order; a range with `lo > hi` is empty.
    pub fn from_ranges(ranges: &[(u32, u32)]) -> ClassSet {
        let mut set = ClassSet {
            ranges: ranges.to_vec(),
        };
        set.canonicalize();
        set
    }

    /// The set of ranges already known to be unordered or overlapping.
    pub(crate) fn from_vec(ranges: Vec<(u32, u32)>) -> ClassSet {
        let mut set = ClassSet { ranges };
        set.canonicalize();
        set
    }

    /// The set of one character.
    pub fn single(c: char) -> ClassSet {
        ClassSet {
            ranges: vec![(c as u32, c as u32)],
        }
    }

    /// The ranges: inclusive, sorted, not touching.
    pub fn ranges(&self) -> &[(u32, u32)] {
        &self.ranges
    }

    pub fn is_empty(&self) -> bool {
        self.ranges.is_empty()
    }

    /// The only member of a set of one code point.
    pub fn as_single(&self) -> Option<char> {
        if self.ranges.len() != 1 {
            return None;
        }
        let (lo, hi) = self.ranges[0];
        if lo != hi {
            return None;
        }
        char::from_u32(lo)
    }

    /// The largest member.
    pub fn max(&self) -> Option<u32> {
        match self.ranges.last() {
            Some(last) => Some(last.1),
            None => None,
        }
    }

    /// Whether `c` is a member: a binary search over the ranges.
    pub fn contains(&self, c: char) -> bool {
        self.contains_code(c as u32)
    }

    pub(crate) fn contains_code(&self, c: u32) -> bool {
        let mut lo = 0usize;
        let mut hi = self.ranges.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            let (start, end) = self.ranges[mid];
            if c < start {
                hi = mid;
            } else if c > end {
                lo = mid + 1;
            } else {
                return true;
            }
        }
        false
    }

    /// Adds one range.
    pub fn add(&mut self, lo: u32, hi: u32) {
        self.ranges.push((lo, hi));
        self.canonicalize();
    }

    /// Sorts the ranges and joins those that overlap or touch.
    fn canonicalize(&mut self) {
        let mut sorted = true;
        for i in 0..self.ranges.len() {
            let (lo, hi) = self.ranges[i];
            if lo > hi {
                sorted = false;
            } else if i > 0 && (lo == 0 || self.ranges[i - 1].1 >= lo - 1) {
                // Touching or overlapping the one before, or out of order.
                sorted = false;
            }
        }
        if sorted {
            return;
        }
        self.ranges.sort_unstable();
        let mut merged: Vec<(u32, u32)> = Vec::with_capacity(self.ranges.len());
        for i in 0..self.ranges.len() {
            let (lo, hi) = self.ranges[i];
            if lo > hi {
                continue;
            }
            let mut joined = false;
            if let Some(last) = merged.last_mut() {
                // `last.0 <= lo` after the sort.
                if lo <= last.1 || lo - last.1 == 1 {
                    if hi > last.1 {
                        last.1 = hi;
                    }
                    joined = true;
                }
            }
            if !joined {
                merged.push((lo, hi));
            }
        }
        self.ranges = merged;
    }

    /// Adds every member of `other`.
    pub fn union(&mut self, other: &ClassSet) {
        if other.ranges.is_empty() {
            return;
        }
        self.ranges.extend_from_slice(&other.ranges);
        self.canonicalize();
    }

    /// Replaces the set by its complement in `0..=max`. Members above `max` are dropped.
    pub fn negate(&mut self, max: u32) {
        let mut out: Vec<(u32, u32)> = Vec::with_capacity(self.ranges.len() + 1);
        let mut next = 0u32;
        let mut done = false;
        for i in 0..self.ranges.len() {
            let (lo, hi) = self.ranges[i];
            if lo > max {
                break;
            }
            if lo > next {
                out.push((next, lo - 1));
            }
            if hi >= max {
                done = true;
                break;
            }
            next = hi + 1;
        }
        if !done && next <= max {
            out.push((next, max));
        }
        self.ranges = out;
    }

    /// Keeps the members that are also in `other`.
    pub fn intersect(&mut self, other: &ClassSet) {
        let mut out: Vec<(u32, u32)> = Vec::new();
        let mut i = 0usize;
        let mut j = 0usize;
        while i < self.ranges.len() && j < other.ranges.len() {
            let (a_lo, a_hi) = self.ranges[i];
            let (b_lo, b_hi) = other.ranges[j];
            let lo = a_lo.max(b_lo);
            let hi = a_hi.min(b_hi);
            if lo <= hi {
                out.push((lo, hi));
            }
            if a_hi < b_hi {
                i += 1;
            } else {
                j += 1;
            }
        }
        self.ranges = out;
    }

    /// Drops the members that are in `other`.
    pub fn difference(&mut self, other: &ClassSet) {
        let mut complement = other.clone();
        complement.negate(MAX_CODE_POINT);
        self.intersect(&complement);
    }

    /// Keeps the members that are in exactly one of the two sets.
    pub fn symmetric_difference(&mut self, other: &ClassSet) {
        let mut both = self.clone();
        both.intersect(other);
        self.union(other);
        self.difference(&both);
    }

    /// Adds every character that simple case folding (Unicode 16) equates with a
    /// member: `k`, `K` and the Kelvin sign are one class, as are `s`, `S` and `ſ`.
    pub fn case_fold(&mut self) {
        let mut extra: Vec<(u32, u32)> = Vec::new();
        for i in 0..self.ranges.len() {
            let (lo, hi) = self.ranges[i];
            for run in CASE_FOLD {
                let (run_lo, run_hi, stride, delta) = *run;
                if run_lo > hi {
                    // The table is sorted by `lo`.
                    break;
                }
                fold_run(lo, hi, run_lo, run_hi, stride, delta, &mut extra);
            }
        }
        if extra.is_empty() {
            return;
        }
        self.ranges.extend_from_slice(&extra);
        self.canonicalize();
    }

    /// Adds the other case of every ASCII letter in the set, and nothing else.
    pub fn case_fold_ascii(&mut self) {
        let mut extra: Vec<(u32, u32)> = Vec::new();
        for i in 0..self.ranges.len() {
            let (lo, hi) = self.ranges[i];
            let upper_lo = lo.max(0x41);
            let upper_hi = hi.min(0x5A);
            if upper_lo <= upper_hi {
                extra.push((upper_lo + 32, upper_hi + 32));
            }
            let lower_lo = lo.max(0x61);
            let lower_hi = hi.min(0x7A);
            if lower_lo <= lower_hi {
                extra.push((lower_lo - 32, lower_hi - 32));
            }
        }
        if extra.is_empty() {
            return;
        }
        self.ranges.extend_from_slice(&extra);
        self.canonicalize();
    }
}

/// The partners, by one run of the folding table, of the code points `lo..=hi`.
fn fold_run(
    lo: u32,
    hi: u32,
    run_lo: u32,
    run_hi: u32,
    stride: u32,
    delta: i32,
    out: &mut Vec<(u32, u32)>,
) {
    let mut first = lo.max(run_lo);
    let last = hi.min(run_hi);
    if first > last {
        return;
    }
    if stride == 2 && (first - run_lo) % 2 == 1 {
        first += 1;
        if first > last {
            return;
        }
    }
    if stride == 1 {
        let a = shift(first, delta);
        let b = shift(last, delta);
        if let (Some(a), Some(b)) = (a, b) {
            out.push((a, b));
        }
        return;
    }
    let mut c = first;
    while c <= last {
        if let Some(mapped) = shift(c, delta) {
            out.push((mapped, mapped));
        }
        c += 2;
    }
}

fn shift(c: u32, delta: i32) -> Option<u32> {
    let moved = (c as i64) + (delta as i64);
    if moved < 0 || moved > MAX_CODE_POINT as i64 {
        return None;
    }
    Some(moved as u32)
}

/// The characters that simple case folding equates with `c`, without `c` itself, in
/// code point order. Empty for a character without case.
pub fn case_fold_partners(c: char) -> Vec<char> {
    let mut set = ClassSet::single(c);
    set.case_fold();
    let mut out: Vec<char> = Vec::new();
    for range in set.ranges() {
        let mut code = range.0;
        while code <= range.1 {
            if code != c as u32 {
                if let Some(partner) = char::from_u32(code) {
                    out.push(partner);
                }
            }
            code += 1;
        }
    }
    out
}
