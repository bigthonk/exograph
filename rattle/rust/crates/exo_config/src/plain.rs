//! Whether a document that parsed also loads as a plain `toml::Table`, the question
//! the reference asks before it reads `schema` from a file it could not read as a
//! configuration. A plain table takes any value, but an integer must fit an `i64` and
//! a float an `f64`.

use crate::error::TomlError;
use crate::value::{Item, Table, Value, float_value};

/// What `toml` says of one integer or float that a plain table cannot hold.
fn check_scalar(item: &Item) -> Result<(), TomlError> {
    match &item.value {
        Value::Integer(integer) => {
            if integer.to_i64().is_some() {
                return Ok(());
            }
            let message = if integer.to_u64().is_some() {
                "u64 value was too large".to_string()
            } else if let Some(v) = integer.to_i128() {
                format!("invalid type: integer `{v}` as i128, expected any valid TOML value")
            } else if let Some(v) = integer.to_u128() {
                format!("invalid type: integer `{v}` as u128, expected any valid TOML value")
            } else {
                "integer number overflowed".to_string()
            };
            Err(TomlError::custom(message, Some(item.span)))
        }
        Value::Float(text) => match float_value(text) {
            Some(_) => Ok(()),
            None => Err(TomlError::custom(
                "floating-point number overflowed".to_string(),
                Some(item.span),
            )),
        },
        _ => Ok(()),
    }
}

/// Checks every value of `table`, in the order `toml` visits them, and returns the
/// first refusal.
pub fn check_plain(table: &Table) -> Result<(), TomlError> {
    let mut pending: Vec<&Item> = Vec::new();
    for entry in table.entries.values().rev() {
        pending.push(&entry.item);
    }
    walk(pending)
}

/// The same for one value and all it holds.
pub fn check_item(item: &Item) -> Result<(), TomlError> {
    walk(vec![item])
}

/// Walks with a list of its own: a document may nest thousands deep through dotted
/// keys in inline tables.
fn walk(mut pending: Vec<&Item>) -> Result<(), TomlError> {
    while let Some(item) = pending.pop() {
        match &item.value {
            Value::Table(child) => {
                for entry in child.entries.values().rev() {
                    pending.push(&entry.item);
                }
            }
            Value::Array(array) => {
                for child in array.items.iter().rev() {
                    pending.push(child);
                }
            }
            _ => check_scalar(item)?,
        }
    }
    Ok(())
}
