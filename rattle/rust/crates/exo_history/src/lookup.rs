//! Orders of the index that the queries need and the encoded form does not store: they
//! are sorts of what it stores, made once after an index is built or decoded.
//!
//! These stand for the reference's secondary SQL indexes: `chain_commit`,
//! `commits_time`, `sym_touch_key`, and the scan of `symkey` by `qname`.

use crate::model::Index;

/// See the module text. Built by [`Lookup::new`], and valid for that index only.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lookup {
    /// For every commit, its `ord` on the chain; `u32::MAX` off the chain.
    pub chain_ord: Vec<u32>,
    /// Commit numbers by committer time descending, then id ascending: the order of a
    /// walk that is not along the first-parent chain.
    pub by_time: Vec<u32>,
    /// `(key, commit)` of every touch, ascending: which commits touched a symbol.
    pub touches_by_key: Vec<(u32, u32)>,
    /// Key numbers by qualified name, then number.
    pub keys_by_qname: Vec<u32>,
}

impl Lookup {
    pub fn new(index: &Index) -> Lookup {
        let mut chain_ord = vec![u32::MAX; index.commits.len()];
        for ord in 0..index.chain.len() {
            if let Some(slot) = chain_ord.get_mut(index.chain[ord] as usize) {
                *slot = ord as u32;
            }
        }
        let mut by_time: Vec<u32> = Vec::with_capacity(index.commits.len());
        for seq in 0..index.commits.len() {
            by_time.push(seq as u32);
        }
        by_time.sort_by(|a, b| {
            let (x, y) = (&index.commits[*a as usize], &index.commits[*b as usize]);
            y.commit_time.cmp(&x.commit_time).then(x.oid.cmp(&y.oid))
        });
        let mut touches_by_key: Vec<(u32, u32)> = Vec::with_capacity(index.touches.len());
        for row in &index.touches {
            touches_by_key.push((row.key, row.commit));
        }
        touches_by_key.sort();
        let mut keys_by_qname: Vec<u32> = Vec::with_capacity(index.symkeys.len());
        for id in 0..index.symkeys.len() {
            keys_by_qname.push(id as u32);
        }
        keys_by_qname.sort_by(|a, b| {
            let (x, y) = (&index.symkeys[*a as usize], &index.symkeys[*b as usize]);
            index
                .strings
                .get(x.qname)
                .cmp(index.strings.get(y.qname))
                .then(a.cmp(b))
        });
        Lookup {
            chain_ord,
            by_time,
            touches_by_key,
            keys_by_qname,
        }
    }

    /// The chain position of a commit.
    pub fn ord_of(&self, seq: u32) -> Option<u32> {
        match self.chain_ord.get(seq as usize) {
            Some(ord) => {
                if *ord == u32::MAX {
                    None
                } else {
                    Some(*ord)
                }
            }
            None => None,
        }
    }

    /// The keys whose qualified name is `qname`, in number order.
    pub fn keys_named<'a>(&'a self, index: &Index, qname: &str) -> &'a [u32] {
        let name_of = |id: u32| match index.symkeys.get(id as usize) {
            Some(key) => index.strings.get(key.qname),
            None => "",
        };
        let mut lo = 0;
        let mut hi = self.keys_by_qname.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if name_of(self.keys_by_qname[mid]) < qname {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        let start = lo;
        let mut end = start;
        while end < self.keys_by_qname.len() && name_of(self.keys_by_qname[end]) == qname {
            end += 1;
        }
        &self.keys_by_qname[start..end]
    }

    /// The commits that touched a key, ascending.
    pub fn commits_touching(&self, key: u32) -> &[(u32, u32)] {
        let mut lo = 0;
        let mut hi = self.touches_by_key.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if self.touches_by_key[mid].0 < key {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        let start = lo;
        let mut end = start;
        while end < self.touches_by_key.len() && self.touches_by_key[end].0 == key {
            end += 1;
        }
        &self.touches_by_key[start..end]
    }
}
