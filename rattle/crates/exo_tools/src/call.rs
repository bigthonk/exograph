//! One validated call, as a tool reads it: the reference's `support::Call`.

use exo_json::{Map, Value};

/// The arguments already passed the tool's schema and the cross-field rules
/// (`exo_mcp`), so a getter that finds nothing means "not given".
#[derive(Clone, Copy, Debug)]
pub struct Call<'a> {
    pub tool: &'a str,
    /// With every schema default filled in.
    pub args: &'a Map,
    /// As the caller wrote them.
    pub given: &'a Map,
}

impl<'a> Call<'a> {
    pub fn detailed(&self) -> bool {
        self.str("verbosity") == Some("detailed")
    }

    pub fn has(&self, key: &str) -> bool {
        self.args.contains_key(key)
    }

    pub fn was_given(&self, key: &str) -> bool {
        self.given.contains_key(key)
    }

    pub fn str(&self, key: &str) -> Option<&'a str> {
        match self.args.get(key) {
            Some(value) => value.as_str(),
            None => None,
        }
    }

    pub fn bool(&self, key: &str) -> Option<bool> {
        match self.args.get(key) {
            Some(value) => value.as_bool(),
            None => None,
        }
    }

    pub fn u64(&self, key: &str) -> Option<u64> {
        match self.args.get(key) {
            Some(value) => value.as_u64(),
            None => None,
        }
    }

    pub fn u32(&self, key: &str) -> Option<u32> {
        match self.u64(key) {
            Some(n) => u32::try_from(n).ok(),
            None => None,
        }
    }

    /// `limit`: 1 to 200, 20 when the caller gave none.
    pub fn limit(&self) -> usize {
        match self.u64("limit") {
            Some(n) => usize::try_from(n).unwrap_or(usize::MAX),
            None => 20,
        }
    }

    pub fn cursor(&self) -> Option<&'a str> {
        self.str("cursor")
    }

    /// An array-of-strings argument, in the caller's order.
    pub fn strings(&self, key: &str) -> Option<Vec<String>> {
        let items = match self.args.get(key) {
            Some(Value::Array(items)) => items,
            _ => return None,
        };
        let mut out = Vec::with_capacity(items.len());
        for item in items {
            if let Some(text) = item.as_str() {
                out.push(text.to_string());
            }
        }
        Some(out)
    }

    /// A `Lines` argument: two line numbers that fit `u32`.
    pub fn lines(&self, key: &str) -> Option<[u32; 2]> {
        let items = match self.args.get(key) {
            Some(Value::Array(items)) => items,
            _ => return None,
        };
        let first = match items.first() {
            Some(v) => u32::try_from(v.as_u64()?).ok()?,
            None => return None,
        };
        let last = match items.get(1) {
            Some(v) => u32::try_from(v.as_u64()?).ok()?,
            None => return None,
        };
        Some([first, last])
    }

    pub fn object(&self, key: &str) -> Option<&'a Map> {
        match self.args.get(key) {
            Some(Value::Object(map)) => Some(map),
            _ => None,
        }
    }
}
