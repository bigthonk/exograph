//! The one string table of an index: every distinct text of every row, in byte order.
//!
//! A string is named by its place in that order, so comparing two ids compares the
//! strings, and the strings that start with a prefix are a range of ids.

/// The place of a string in the table.
pub type StrId = u32;

/// "No string" in a column that may be empty, and "no row" in a column that points at
/// a row.
pub const NONE: u32 = u32::MAX;

/// Distinct strings in ascending byte order, stored as one text and where each ends.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Strings {
    text: String,
    ends: Vec<u32>,
}

impl Strings {
    /// The table of `sorted`. `None` unless the strings are strictly ascending and
    /// fit: fewer than `u32::MAX` of them, under 4 GiB together.
    pub fn from_sorted(sorted: &[String]) -> Option<Strings> {
        if sorted.len() >= NONE as usize {
            return None;
        }
        let mut total: usize = 0;
        for i in 0..sorted.len() {
            if i > 0 && sorted[i - 1] >= sorted[i] {
                return None;
            }
            total = total.checked_add(sorted[i].len())?;
        }
        if total > u32::MAX as usize {
            return None;
        }
        let mut text = String::with_capacity(total);
        let mut ends = Vec::with_capacity(sorted.len());
        for s in sorted {
            text.push_str(s);
            ends.push(text.len() as u32);
        }
        Some(Strings { text, ends })
    }

    /// The table read back from its two parts. `None` unless `ends` never decreases,
    /// ends at the end of `text`, cuts it between characters, and the strings are
    /// strictly ascending.
    pub fn from_parts(text: String, ends: Vec<u32>) -> Option<Strings> {
        if ends.len() >= NONE as usize || text.len() > u32::MAX as usize {
            return None;
        }
        let last = match ends.last() {
            Some(last) => *last as usize,
            None => 0,
        };
        if last != text.len() {
            return None;
        }
        let table = Strings { text, ends };
        let mut start = 0usize;
        let mut before: Option<&str> = None;
        for i in 0..table.ends.len() {
            let end = table.ends[i] as usize;
            if end < start {
                return None;
            }
            let s = table.text.get(start..end)?;
            if let Some(b) = before {
                if b >= s {
                    return None;
                }
            }
            before = Some(s);
            start = end;
        }
        Some(table)
    }

    pub fn len(&self) -> usize {
        self.ends.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ends.is_empty()
    }

    /// The whole text, for the codec.
    pub fn text(&self) -> &str {
        &self.text
    }

    /// Where each string ends in [`Strings::text`], for the codec.
    pub fn ends(&self) -> &[u32] {
        &self.ends
    }

    /// The string with this id; the empty string for an id that names none.
    pub fn get(&self, id: StrId) -> &str {
        let i = id as usize;
        let end = match self.ends.get(i) {
            Some(end) => *end as usize,
            None => return "",
        };
        let start = if i == 0 {
            0
        } else {
            match self.ends.get(i - 1) {
                Some(s) => *s as usize,
                None => return "",
            }
        };
        match self.text.get(start..end) {
            Some(s) => s,
            None => "",
        }
    }

    /// The string of a column that may be empty.
    pub fn opt(&self, id: StrId) -> Option<&str> {
        if id == NONE {
            None
        } else {
            Some(self.get(id))
        }
    }

    /// The number of strings below `s`: the id of `s` when it is in the table, and
    /// where it would be otherwise.
    pub fn lower_bound(&self, s: &str) -> u32 {
        let mut lo = 0usize;
        let mut hi = self.ends.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if self.get(mid as u32) < s {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        lo as u32
    }

    /// The id of `s`, when the table holds it.
    pub fn find(&self, s: &str) -> Option<StrId> {
        let at = self.lower_bound(s);
        if (at as usize) < self.ends.len() && self.get(at) == s {
            Some(at)
        } else {
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn table(list: &[&str]) -> Option<Strings> {
        let owned: Vec<String> = list.iter().map(|s| s.to_string()).collect();
        Strings::from_sorted(&owned)
    }

    #[test]
    fn strings_are_found_by_id_and_by_text() {
        let t = table(&["", "a", "ab", "b", "é"]).unwrap();
        assert_eq!(t.len(), 5);
        for (i, s) in ["", "a", "ab", "b", "é"].iter().enumerate() {
            assert_eq!(t.get(i as u32), *s);
            assert_eq!(t.find(s), Some(i as u32));
        }
        assert_eq!(t.find("aa"), None);
        assert_eq!(t.lower_bound("aa"), 2);
        assert_eq!(t.lower_bound("zz"), 4);
        assert_eq!(t.lower_bound("\u{10ffff}"), 5);
        assert_eq!(t.get(5), "");
        assert_eq!(t.get(NONE), "");
        assert_eq!(t.opt(NONE), None);
        assert_eq!(t.opt(1), Some("a"));
    }

    #[test]
    fn a_table_out_of_order_is_refused() {
        assert!(table(&["b", "a"]).is_none());
        assert!(table(&["a", "a"]).is_none());
        assert!(table(&[]).unwrap().is_empty());
    }

    #[test]
    fn parts_are_checked() {
        let t = table(&["a", "é", "z"]);
        assert!(t.is_none(), "é sorts after z");
        let t = table(&["a", "z", "é"]).unwrap();
        let back = Strings::from_parts(t.text().to_string(), t.ends().to_vec()).unwrap();
        assert_eq!(back, t);
        // An end inside a character, a short table, ends that go back, a repeat.
        assert!(Strings::from_parts("aé".into(), vec![1, 2]).is_none());
        assert!(Strings::from_parts("ab".into(), vec![1]).is_none());
        assert!(Strings::from_parts("ab".into(), vec![2, 1]).is_none());
        assert!(Strings::from_parts("aa".into(), vec![1, 2]).is_none());
        assert!(Strings::from_parts("ba".into(), vec![1, 2]).is_none());
        assert!(Strings::from_parts(String::new(), vec![]).is_some());
        assert!(Strings::from_parts(String::new(), vec![0]).is_some());
        assert!(Strings::from_parts(String::new(), vec![0, 0]).is_none());
    }
}
