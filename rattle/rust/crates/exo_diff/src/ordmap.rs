//! A small ordered map for keys known only to be `Copy + Ord`: sorted runs whose lengths
//! are distinct powers of two, merged as they pair up. A lookup is a binary search in
//! each run (`O(log^2 n)`), an insertion is `O(log n)` amortised. It stands in for
//! `BTreeMap`, whose lookups in Rattle's library ask more of a generic key than `Ord`.

pub(crate) struct OrdMap<K, V> {
    /// Each run is sorted by key with no key twice; no key is in two runs.
    runs: Vec<Vec<(K, V)>>,
}

impl<K: Copy + Ord, V: Copy> OrdMap<K, V> {
    pub(crate) fn new() -> OrdMap<K, V> {
        OrdMap { runs: Vec::new() }
    }

    pub(crate) fn get(&self, key: K) -> Option<V> {
        for run in &self.runs {
            let (mut lo, mut hi) = (0usize, run.len());
            while lo < hi {
                let mid = lo + (hi - lo) / 2;
                if run[mid].0 < key {
                    lo = mid + 1;
                } else {
                    hi = mid;
                }
            }
            if lo < run.len() && run[lo].0 == key {
                return Some(run[lo].1);
            }
        }
        None
    }

    /// Adds `key` when it is absent. True when it was added.
    pub(crate) fn insert(&mut self, key: K, value: V) -> bool {
        if self.get(key).is_some() {
            return false;
        }
        let mut run = vec![(key, value)];
        while let Some(last) = self.runs.last() {
            if last.len() > run.len() {
                break;
            }
            let other = match self.runs.pop() {
                Some(other) => other,
                None => break,
            };
            run = merge(&other, &run);
        }
        self.runs.push(run);
        true
    }
}

fn merge<K: Copy + Ord, V: Copy>(a: &[(K, V)], b: &[(K, V)]) -> Vec<(K, V)> {
    let mut out = Vec::with_capacity(a.len() + b.len());
    let (mut i, mut j) = (0usize, 0usize);
    while i < a.len() && j < b.len() {
        if a[i].0 <= b[j].0 {
            out.push(a[i]);
            i += 1;
        } else {
            out.push(b[j]);
            j += 1;
        }
    }
    while i < a.len() {
        out.push(a[i]);
        i += 1;
    }
    while j < b.len() {
        out.push(b[j]);
        j += 1;
    }
    out
}
