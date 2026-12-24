//! A builder for objects, for writing a struct's fields in order.

use crate::map::Map;
use crate::value::Value;

/// Builds an object field by field. Fields print in the order they are added; adding a
/// key again replaces its value in place.
///
/// ```
/// use exo_json::ObjectBuilder;
/// let reply = ObjectBuilder::new()
///     .field("jsonrpc", "2.0")
///     .field("id", 7)
///     .field_opt("error", None::<&str>)
///     .build();
/// assert_eq!(reply.to_string(), r#"{"jsonrpc":"2.0","id":7}"#);
/// ```
#[derive(Clone, Debug, Default)]
pub struct ObjectBuilder {
    map: Map,
}

impl ObjectBuilder {
    pub fn new() -> ObjectBuilder {
        ObjectBuilder { map: Map::new() }
    }

    /// Adds a field.
    pub fn field<V: Into<Value>>(mut self, key: &str, value: V) -> ObjectBuilder {
        self.map.insert(key, value);
        self
    }

    /// Adds a field if there is a value, and leaves it out otherwise. To write a `null`
    /// for `None`, pass the `Option` to [`ObjectBuilder::field`].
    pub fn field_opt<V: Into<Value>>(self, key: &str, value: Option<V>) -> ObjectBuilder {
        match value {
            Some(inner) => self.field(key, inner),
            None => self,
        }
    }

    /// Adds a field if `condition` holds.
    pub fn field_if<V: Into<Value>>(self, condition: bool, key: &str, value: V) -> ObjectBuilder {
        if condition {
            self.field(key, value)
        } else {
            self
        }
    }

    pub fn build(self) -> Value {
        Value::Object(self.map)
    }

    pub fn into_map(self) -> Map {
        self.map
    }
}
