//! A checker for the part of JSON Schema that `docs/contract/api-v1.json` uses, for the
//! tests of the web UI's API. It is strict where the contract is: an object property
//! the schema does not name fails (`additionalProperties: false`), except `cut: true`,
//! which contract 3.2 lets any object of an answer carry (the file's
//! `x-every-object-may-carry`).
//!
//! Keywords: `$ref` (to `#/$defs/...`), `anyOf`, `type` (one or a list), `enum`,
//! `const`, `required`, `properties`, `additionalProperties` (false or a schema),
//! `items`, `prefixItems`, `minItems`, `maxItems`, `minimum`, `maximum`, `pattern`,
//! `description`. Any other keyword fails the check, so the checker never passes a
//! schema it does not understand.

use std::collections::BTreeSet;

use serde_json::{Map, Value};

const KNOWN: &[&str] = &[
    "$ref",
    "anyOf",
    "type",
    "enum",
    "const",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "prefixItems",
    "minItems",
    "maxItems",
    "minimum",
    "maximum",
    "pattern",
    "description",
];

/// The contract file and what a check has visited.
pub struct Contract {
    pub doc: Value,
    /// The `$defs` a check has gone through, for coverage.
    pub visited: BTreeSet<String>,
}

impl Contract {
    pub fn load() -> Contract {
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/docs/contract/api-v1.json"
        ))
        .expect("read docs/contract/api-v1.json");
        Contract {
            doc: serde_json::from_str(&text).expect("api-v1.json is JSON"),
            visited: BTreeSet::new(),
        }
    }

    pub fn def(&self, name: &str) -> &Value {
        self.doc["$defs"]
            .get(name)
            .unwrap_or_else(|| panic!("api-v1.json has no $defs/{name}"))
    }

    /// The `$defs` name a route's response refers to.
    pub fn response_of(&self, route: &str) -> String {
        let reference = self.doc["routes"][route]["response"]["$ref"]
            .as_str()
            .unwrap_or_else(|| panic!("route {route} has no response $ref"));
        reference
            .strip_prefix("#/$defs/")
            .unwrap_or_else(|| panic!("{reference} is not a local $defs reference"))
            .to_string()
    }

    /// Checks `value` against `$defs/name`; every violation, with its path.
    pub fn check(&mut self, name: &str, value: &Value) -> Vec<String> {
        let schema = Value::Object(
            [("$ref".to_string(), Value::String(format!("#/$defs/{name}")))]
                .into_iter()
                .collect(),
        );
        let mut errors = Vec::new();
        self.walk(&schema, value, "$", &mut errors);
        errors
    }

    /// Panics with every violation when `value` is not a `$defs/name`.
    pub fn assert_valid(&mut self, name: &str, value: &Value, what: &str) {
        let errors = self.check(name, value);
        assert!(
            errors.is_empty(),
            "{what}: the answer is not a {name} of api-v1.json:\n  {}\nanswer: {value}",
            errors.join("\n  ")
        );
    }

    fn walk(&mut self, schema: &Value, value: &Value, path: &str, errors: &mut Vec<String>) {
        let Some(schema) = schema.as_object() else {
            errors.push(format!("{path}: the schema is not an object: {schema}"));
            return;
        };
        for key in schema.keys() {
            if !KNOWN.contains(&key.as_str()) {
                errors.push(format!("{path}: the checker does not know keyword {key}"));
            }
        }
        if let Some(reference) = schema.get("$ref").and_then(Value::as_str) {
            let Some(name) = reference.strip_prefix("#/$defs/") else {
                errors.push(format!("{path}: $ref {reference} is not local"));
                return;
            };
            self.visited.insert(name.to_string());
            let target = self.doc["$defs"].get(name).cloned();
            match target {
                Some(target) => self.walk(&target, value, path, errors),
                None => errors.push(format!("{path}: $ref {reference} names nothing")),
            }
            return;
        }
        if let Some(options) = schema.get("anyOf").and_then(Value::as_array) {
            let mut best: Option<Vec<String>> = None;
            for option in options {
                let before = self.visited.clone();
                let mut tried = Vec::new();
                self.walk(option, value, path, &mut tried);
                if tried.is_empty() {
                    return;
                }
                // Only the option that matched counts as covered.
                self.visited = before;
                if best.as_ref().is_none_or(|b| tried.len() < b.len()) {
                    best = Some(tried);
                }
            }
            errors.push(format!("{path}: matches no option of anyOf"));
            errors.extend(best.unwrap_or_default());
            return;
        }
        if let Some(expected) = schema.get("const")
            && value != expected
        {
            errors.push(format!("{path}: {value} is not {expected}"));
        }
        if let Some(allowed) = schema.get("enum").and_then(Value::as_array)
            && !allowed.contains(value)
        {
            errors.push(format!("{path}: {value} is not one of {allowed:?}"));
        }
        if let Some(types) = schema.get("type") {
            let types: Vec<&str> = match types {
                Value::String(one) => vec![one.as_str()],
                Value::Array(many) => many.iter().filter_map(Value::as_str).collect(),
                _ => vec![],
            };
            if !types.iter().any(|t| is_type(value, t)) {
                errors.push(format!("{path}: {value} is not of type {types:?}"));
                return;
            }
        }
        if let Some(minimum) = schema.get("minimum").and_then(Value::as_f64)
            && value.as_f64().is_some_and(|n| n < minimum)
        {
            errors.push(format!("{path}: {value} is below {minimum}"));
        }
        if let Some(maximum) = schema.get("maximum").and_then(Value::as_f64)
            && value.as_f64().is_some_and(|n| n > maximum)
        {
            errors.push(format!("{path}: {value} is above {maximum}"));
        }
        if let (Some(pattern), Some(text)) = (
            schema.get("pattern").and_then(Value::as_str),
            value.as_str(),
        ) {
            let re = regex::Regex::new(pattern).expect("a valid pattern");
            if !re.is_match(text) {
                errors.push(format!("{path}: {text:?} does not match {pattern}"));
            }
        }
        if let Value::Array(items) = value {
            self.walk_array(schema, items, path, errors);
        }
        if let Value::Object(map) = value {
            self.walk_object(schema, map, path, errors);
        }
    }

    fn walk_array(
        &mut self,
        schema: &Map<String, Value>,
        items: &[Value],
        path: &str,
        errors: &mut Vec<String>,
    ) {
        let count = items.len() as u64;
        if let Some(min) = schema.get("minItems").and_then(Value::as_u64)
            && count < min
        {
            errors.push(format!("{path}: {count} items, fewer than {min}"));
        }
        if let Some(max) = schema.get("maxItems").and_then(Value::as_u64)
            && count > max
        {
            errors.push(format!("{path}: {count} items, more than {max}"));
        }
        let prefix = schema
            .get("prefixItems")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        for (i, item) in items.iter().enumerate() {
            let at = format!("{path}[{i}]");
            if let Some(first) = prefix.get(i) {
                self.walk(first, item, &at, errors);
            } else if let Some(each) = schema.get("items").cloned() {
                self.walk(&each, item, &at, errors);
            }
        }
    }

    fn walk_object(
        &mut self,
        schema: &Map<String, Value>,
        map: &Map<String, Value>,
        path: &str,
        errors: &mut Vec<String>,
    ) {
        for required in schema
            .get("required")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
        {
            if !map.contains_key(required) {
                errors.push(format!("{path}: lacks required {required}"));
            }
        }
        let properties = schema.get("properties").and_then(Value::as_object);
        let additional = schema.get("additionalProperties");
        for (key, inner) in map {
            let at = format!("{path}.{key}");
            if let Some(property) = properties.and_then(|p| p.get(key)) {
                self.walk(&property.clone(), inner, &at, errors);
                continue;
            }
            if key == "cut" && properties.is_some() {
                // Contract 3.2: any object of an answer may say it was cut.
                if inner != &Value::Bool(true) {
                    errors.push(format!("{at}: cut is {inner}, not true"));
                }
                continue;
            }
            match additional {
                Some(Value::Bool(false)) => {
                    errors.push(format!("{at}: not in the contract"));
                }
                Some(each @ Value::Object(_)) => self.walk(&each.clone(), inner, &at, errors),
                _ => {}
            }
        }
    }
}

fn is_type(value: &Value, name: &str) -> bool {
    match name {
        "string" => value.is_string(),
        "integer" => value.is_u64() || value.is_i64(),
        "number" => value.is_number(),
        "boolean" => value.is_boolean(),
        "array" => value.is_array(),
        "object" => value.is_object(),
        "null" => value.is_null(),
        _ => false,
    }
}

/// Every `$ref` in `value`, anywhere.
pub fn refs(value: &Value, out: &mut Vec<String>) {
    match value {
        Value::Object(map) => {
            for (key, inner) in map {
                if key == "$ref"
                    && let Some(reference) = inner.as_str()
                {
                    out.push(reference.to_string());
                }
                refs(inner, out);
            }
        }
        Value::Array(items) => items.iter().for_each(|item| refs(item, out)),
        _ => {}
    }
}
