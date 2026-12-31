//! Typed reads of an object's fields, for decoding protocol structs by hand.
//!
//! `req_*` wants the field present with the right type. `opt_*` also accepts a missing
//! field or a `null` as `None`, as serde does for an `Option`.

use std::fmt;

use crate::map::Map;
use crate::value::Value;

/// A field that is missing or has the wrong type.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FieldError {
    /// The field's key.
    pub field: String,
    /// What was wanted, such as `"string"`.
    pub expected: &'static str,
    /// The type that was found, or `None` if the field is missing.
    pub found: Option<&'static str>,
}

impl fmt::Display for FieldError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.found {
            Some(found) => write!(
                f,
                "field `{}`: expected {}, found {}",
                self.field, self.expected, found
            ),
            None => write!(f, "missing field `{}`", self.field),
        }
    }
}

impl std::error::Error for FieldError {}

fn array_of(value: &Value) -> Option<&[Value]> {
    value.as_array()
}

fn object_of(value: &Value) -> Option<&Map> {
    value.as_object()
}

impl Map {
    /// The field read by `pick`, or `None` if it is missing or `null`.
    fn typed<'a, T>(
        &'a self,
        key: &str,
        expected: &'static str,
        pick: fn(&'a Value) -> Option<T>,
    ) -> Result<Option<T>, FieldError> {
        let value = match self.get(key) {
            Some(value) => value,
            None => return Ok(None),
        };
        if value.is_null() {
            return Ok(None);
        }
        match pick(value) {
            Some(picked) => Ok(Some(picked)),
            None => Err(FieldError {
                field: key.to_string(),
                expected,
                found: Some(value.type_name()),
            }),
        }
    }

    /// Turns a missing field into an error. A `null` counts as found, with type `null`.
    fn required<T>(
        &self,
        key: &str,
        expected: &'static str,
        read: Option<T>,
    ) -> Result<T, FieldError> {
        match read {
            Some(value) => Ok(value),
            None => Err(FieldError {
                field: key.to_string(),
                expected,
                found: self.get(key).map(Value::type_name),
            }),
        }
    }

    pub fn opt_str(&self, key: &str) -> Result<Option<&str>, FieldError> {
        self.typed(key, "string", Value::as_str)
    }

    pub fn opt_bool(&self, key: &str) -> Result<Option<bool>, FieldError> {
        self.typed(key, "boolean", Value::as_bool)
    }

    pub fn opt_i64(&self, key: &str) -> Result<Option<i64>, FieldError> {
        self.typed(key, "integer", Value::as_i64)
    }

    pub fn opt_u64(&self, key: &str) -> Result<Option<u64>, FieldError> {
        self.typed(key, "non-negative integer", Value::as_u64)
    }

    pub fn opt_f64(&self, key: &str) -> Result<Option<f64>, FieldError> {
        self.typed(key, "number", Value::as_f64)
    }

    pub fn opt_array(&self, key: &str) -> Result<Option<&[Value]>, FieldError> {
        self.typed(key, "array", array_of)
    }

    pub fn opt_object(&self, key: &str) -> Result<Option<&Map>, FieldError> {
        self.typed(key, "object", object_of)
    }

    pub fn req_str(&self, key: &str) -> Result<&str, FieldError> {
        let read = self.opt_str(key)?;
        self.required(key, "string", read)
    }

    pub fn req_bool(&self, key: &str) -> Result<bool, FieldError> {
        let read = self.opt_bool(key)?;
        self.required(key, "boolean", read)
    }

    pub fn req_i64(&self, key: &str) -> Result<i64, FieldError> {
        let read = self.opt_i64(key)?;
        self.required(key, "integer", read)
    }

    pub fn req_u64(&self, key: &str) -> Result<u64, FieldError> {
        let read = self.opt_u64(key)?;
        self.required(key, "non-negative integer", read)
    }

    pub fn req_f64(&self, key: &str) -> Result<f64, FieldError> {
        let read = self.opt_f64(key)?;
        self.required(key, "number", read)
    }

    pub fn req_array(&self, key: &str) -> Result<&[Value], FieldError> {
        let read = self.opt_array(key)?;
        self.required(key, "array", read)
    }

    pub fn req_object(&self, key: &str) -> Result<&Map, FieldError> {
        let read = self.opt_object(key)?;
        self.required(key, "object", read)
    }

    /// The field, whatever its type. A `null` is returned as it is.
    pub fn req(&self, key: &str) -> Result<&Value, FieldError> {
        match self.get(key) {
            Some(value) => Ok(value),
            None => Err(FieldError {
                field: key.to_string(),
                expected: "a value",
                found: None,
            }),
        }
    }
}
