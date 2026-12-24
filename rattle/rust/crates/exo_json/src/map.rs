//! An object: keys in insertion order, each at most once.

use crate::value::Value;

/// A JSON object. Keys keep the order they were first inserted in, and that is the order
/// they print in. Lookup is a linear scan, which suits protocol-sized objects.
///
/// Two maps are equal if they hold the same keys with equal values, in any order.
#[derive(Clone, Debug, Default)]
pub struct Map {
    /// Invariant: no two entries have the same key.
    entries: Vec<(String, Value)>,
}

impl Map {
    pub fn new() -> Map {
        Map {
            entries: Vec::new(),
        }
    }

    /// Builds a map from entries that may repeat a key. A repeated key keeps its first
    /// position and its last value. Takes O(n log n) for n entries.
    pub fn from_entries(entries: Vec<(String, Value)>) -> Map {
        let mut order: Vec<usize> = Vec::with_capacity(entries.len());
        for index in 0..entries.len() {
            order.push(index);
        }
        order.sort_by(|a, b| compare_entries(&entries, *a, *b));
        if !has_repeat(&entries, &order) {
            return Map { entries };
        }
        Map {
            entries: without_repeats(entries, &order),
        }
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    fn position(&self, key: &str) -> Option<usize> {
        for (index, (name, _)) in self.entries.iter().enumerate() {
            if name == key {
                return Some(index);
            }
        }
        None
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        match self.position(key) {
            Some(index) => self.entries.get(index).map(entry_value),
            None => None,
        }
    }

    pub fn get_mut(&mut self, key: &str) -> Option<&mut Value> {
        match self.position(key) {
            Some(index) => self.entries.get_mut(index).map(entry_value_mut),
            None => None,
        }
    }

    pub fn contains_key(&self, key: &str) -> bool {
        self.position(key).is_some()
    }

    /// Sets `key` to `value`. A new key goes last; an existing key keeps its place, and
    /// its old value is returned.
    pub fn insert<K: Into<String>, V: Into<Value>>(&mut self, key: K, value: V) -> Option<Value> {
        let key: String = key.into();
        match self.get_mut(&key) {
            Some(slot) => Some(std::mem::replace(slot, value.into())),
            None => {
                self.entries.push((key, value.into()));
                None
            }
        }
    }

    /// Removes `key`, keeping the order of the rest.
    pub fn remove(&mut self, key: &str) -> Option<Value> {
        match self.position(key) {
            Some(index) => Some(self.entries.remove(index).1),
            None => None,
        }
    }

    /// The entries in order.
    pub fn entries(&self) -> &[(String, Value)] {
        &self.entries
    }

    /// The entries in order, as `(key, value)` pairs.
    pub fn iter(&self) -> MapIter<'_> {
        MapIter {
            inner: self.entries.iter(),
        }
    }

    /// The values in order, for editing in place. Keys can't be changed this way.
    pub fn values_mut(&mut self) -> impl Iterator<Item = &mut Value> {
        self.entries.iter_mut().map(entry_value_mut)
    }

    /// The keys in order.
    pub fn keys(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().map(entry_key)
    }

    /// Sorts the entries by key, in byte order. This is the order `serde_json` prints a
    /// `Value` in when its `preserve_order` feature is off.
    pub fn sort_keys(&mut self) {
        self.entries.sort_by(|a, b| a.0.cmp(&b.0));
    }

    /// The first key that isn't in `known`, for refusing unknown fields.
    pub fn unknown_key(&self, known: &[&str]) -> Option<&str> {
        for (key, _) in &self.entries {
            if !known.contains(&key.as_str()) {
                return Some(key.as_str());
            }
        }
        None
    }
}

fn entry_key(entry: &(String, Value)) -> &str {
    entry.0.as_str()
}

fn entry_value(entry: &(String, Value)) -> &Value {
    &entry.1
}

fn entry_value_mut(entry: &mut (String, Value)) -> &mut Value {
    &mut entry.1
}

/// Orders two positions by their keys, then by position.
fn compare_entries(entries: &[(String, Value)], a: usize, b: usize) -> std::cmp::Ordering {
    match (entries.get(a), entries.get(b)) {
        (Some(left), Some(right)) => match left.0.cmp(&right.0) {
            std::cmp::Ordering::Equal => a.cmp(&b),
            unequal => unequal,
        },
        _ => a.cmp(&b),
    }
}

/// Whether two neighbours in `order`, which is sorted by key, have the same key.
fn has_repeat(entries: &[(String, Value)], order: &[usize]) -> bool {
    let mut previous: Option<usize> = None;
    for at in order {
        if let Some(before) = previous
            && same_key(entries, before, *at)
        {
            return true;
        }
        previous = Some(*at);
    }
    false
}

fn same_key(entries: &[(String, Value)], a: usize, b: usize) -> bool {
    match (entries.get(a), entries.get(b)) {
        (Some(left), Some(right)) => left.0 == right.0,
        _ => false,
    }
}

/// Drops repeated keys: each key stays at its first position with its last value.
/// `order` lists the positions sorted by key and then by position.
fn without_repeats(entries: Vec<(String, Value)>, order: &[usize]) -> Vec<(String, Value)> {
    // For each position: the position whose value it ends with, or None to drop it.
    let mut source: Vec<Option<usize>> = Vec::with_capacity(entries.len());
    for index in 0..entries.len() {
        source.push(Some(index));
    }
    let mut first: Option<usize> = None;
    for at in order {
        let repeats = match first {
            Some(head) => same_key(&entries, head, *at),
            None => false,
        };
        if !repeats {
            first = Some(*at);
            continue;
        }
        if let Some(head) = first {
            set(&mut source, head, Some(*at));
        }
        set(&mut source, *at, None);
    }
    let mut values: Vec<Option<Value>> = Vec::with_capacity(entries.len());
    let mut keys: Vec<String> = Vec::with_capacity(entries.len());
    for (key, value) in entries {
        keys.push(key);
        values.push(Some(value));
    }
    let mut out: Vec<(String, Value)> = Vec::new();
    for (index, key) in keys.into_iter().enumerate() {
        let from = match source.get(index) {
            Some(from) => *from,
            None => None,
        };
        let value = match from {
            Some(from) => values.get_mut(from).and_then(Option::take),
            None => None,
        };
        if let Some(value) = value {
            out.push((key, value));
        }
    }
    out
}

fn set(slots: &mut [Option<usize>], index: usize, value: Option<usize>) {
    if let Some(slot) = slots.get_mut(index) {
        *slot = value;
    }
}

impl PartialEq for Map {
    fn eq(&self, other: &Map) -> bool {
        if self.entries.len() != other.entries.len() {
            return false;
        }
        if self.entries == other.entries {
            return true;
        }
        // Keys are unique and the lengths agree, so this is equality of the two sets.
        for (key, value) in &self.entries {
            match other.get(key) {
                Some(theirs) => {
                    if value != theirs {
                        return false;
                    }
                }
                None => return false,
            }
        }
        true
    }
}

/// An iterator over a map's entries in order.
#[derive(Clone, Debug)]
pub struct MapIter<'a> {
    inner: std::slice::Iter<'a, (String, Value)>,
}

impl<'a> Iterator for MapIter<'a> {
    type Item = (&'a str, &'a Value);

    fn next(&mut self) -> Option<(&'a str, &'a Value)> {
        match self.inner.next() {
            Some((key, value)) => Some((key.as_str(), value)),
            None => None,
        }
    }
}

impl<'a> IntoIterator for &'a Map {
    type Item = (&'a str, &'a Value);
    type IntoIter = MapIter<'a>;

    fn into_iter(self) -> MapIter<'a> {
        self.iter()
    }
}

impl IntoIterator for Map {
    type Item = (String, Value);
    type IntoIter = std::vec::IntoIter<(String, Value)>;

    fn into_iter(self) -> std::vec::IntoIter<(String, Value)> {
        self.entries.into_iter()
    }
}
