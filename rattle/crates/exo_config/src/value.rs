//! What a document holds, each value with its place.

use std::collections::BTreeMap;

use crate::datetime::Datetime;
use crate::error::Span;

/// An integer as written, signs kept and `_` and the radix prefix removed. Whether it
/// fits a type is asked when it is used, as `toml` does: a document with an integer
/// too big for any type is still TOML to the grammar.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Integer {
    pub digits: String,
    pub radix: u32,
}

impl Integer {
    pub fn to_i64(&self) -> Option<i64> {
        match i64::from_str_radix(&self.digits, self.radix) {
            Ok(v) => Some(v),
            Err(_) => None,
        }
    }

    pub fn to_u64(&self) -> Option<u64> {
        match u64::from_str_radix(&self.digits, self.radix) {
            Ok(v) => Some(v),
            Err(_) => None,
        }
    }

    pub fn to_i128(&self) -> Option<i128> {
        match i128::from_str_radix(&self.digits, self.radix) {
            Ok(v) => Some(v),
            Err(_) => None,
        }
    }

    pub fn to_u128(&self) -> Option<u128> {
        match u128::from_str_radix(&self.digits, self.radix) {
            Ok(v) => Some(v),
            Err(_) => None,
        }
    }
}

/// The number a float's text stands for. `None` when it is too big for an `f64`.
pub fn float_value(text: &str) -> Option<f64> {
    let value: f64 = match text.parse() {
        Ok(v) => v,
        Err(_) => return None,
    };
    if value.is_infinite() && !text.contains("inf") {
        return None;
    }
    Some(value)
}

#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    String(String),
    Integer(Integer),
    /// The text, `_` removed.
    Float(String),
    Boolean(bool),
    Datetime(Datetime),
    Array(Array),
    Table(Table),
}

impl Value {
    /// The name `toml` uses for the type in its messages.
    pub fn type_str(&self) -> &'static str {
        match self {
            Value::String(_) => "string",
            Value::Integer(_) => "integer",
            Value::Float(_) => "float",
            Value::Boolean(_) => "boolean",
            Value::Datetime(_) => "datetime",
            Value::Array(_) => "array",
            Value::Table(_) => "table",
        }
    }
}

/// A value and where it is written.
#[derive(Clone, Debug, PartialEq)]
pub struct Item {
    pub span: Span,
    pub value: Value,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Array {
    pub items: Vec<Item>,
    /// Made by `[[name]]` headers.
    pub of_tables: bool,
}

/// One key of a table: where the key is written, and its value.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub key_span: Span,
    pub item: Item,
}

/// A table. The keys are kept in order of their bytes, the order in which `toml`
/// hands them on, so the first error found in a table is the same one.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Table {
    pub entries: BTreeMap<String, Entry>,
    /// Made by a longer header or a dotted key, not written itself.
    pub implicit: bool,
    /// Made by a dotted key.
    pub dotted: bool,
    /// Written as `{ ... }`.
    pub inline: bool,
}

impl Table {
    pub fn get(&self, key: &str) -> Option<&Value> {
        match self.entries.get(key) {
            Some(entry) => Some(&entry.item.value),
            None => None,
        }
    }
}
