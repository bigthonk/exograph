//! The tool definitions the server announces, and the validator that checks a call's
//! arguments against them.
//!
//! Both come from `docs/contract/tools-v2.json`, loaded as it is. The file shares `$defs`
//! for brevity; [`tool_defs`] replaces every `$ref` by the definition it names, so no
//! `$ref`, `oneOf`, `anyOf` or `allOf` reaches a client (contract section 3).
//!
//! The validator is written for the part of JSON Schema that file uses and nothing more:
//! `type`, `enum`, `required`, `additionalProperties`, `minLength`, `maxLength`,
//! `pattern`, `minimum`, `maximum`, `minItems`, `maxItems`, `uniqueItems`,
//! `minProperties`, `items`, `properties` and `default`. A keyword outside that list is
//! not skipped: loading the definitions fails, and a test loads them. The first
//! violation found is reported as `invalid_argument` with the path of the offending
//! field, such as `limit` or `observations[2].sources[0].at`.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Mutex, OnceLock};

use regex::Regex;
use serde_json::{Map, Value};

use super::support::canonical_json;
use super::{TOOL_NAMES, TOOLS_V2_JSON, ToolName};
use crate::error::{Error, Result};

/// One tool as the server announces it.
#[derive(Clone, Debug, PartialEq)]
pub struct ToolDef {
    pub name: &'static str,
    pub description: String,
    /// `readOnlyHint` and the other hints, as the contract file gives them.
    pub annotations: Value,
    /// The input schema with every `$ref` replaced by the definition it names, so no
    /// `$ref`, `oneOf`, `anyOf` or `allOf` reaches a client (contract section 3).
    pub input_schema: Value,
}

/// The eight tool definitions, in [`TOOL_NAMES`] order, read from [`TOOLS_V2_JSON`].
pub fn tool_defs() -> Result<Vec<ToolDef>> {
    Ok(cached_defs()?.to_vec())
}

/// The definitions, parsed, inlined and checked once per process.
fn cached_defs() -> Result<&'static [ToolDef]> {
    static DEFS: OnceLock<std::result::Result<Vec<ToolDef>, String>> = OnceLock::new();
    DEFS.get_or_init(|| {
        load_defs(TOOLS_V2_JSON).map_err(|e| match e {
            Error::Internal(message) => message,
            other => other.to_string(),
        })
    })
    .as_deref()
    .map_err(|message| Error::internal(message.clone()))
}

fn load_defs(text: &str) -> Result<Vec<ToolDef>> {
    let file: Value = serde_json::from_str(text)?;
    let defs = file
        .get("$defs")
        .and_then(Value::as_object)
        .ok_or_else(|| Error::internal("tools-v2.json has no $defs"))?;
    let tools = file
        .get("tools")
        .and_then(Value::as_object)
        .ok_or_else(|| Error::internal("tools-v2.json has no tools"))?;
    TOOL_NAMES
        .iter()
        .map(|name| {
            let tool = tools
                .get(*name)
                .ok_or_else(|| Error::internal(format!("tools-v2.json has no tool {name}")))?;
            let schema = tool
                .get("inputSchema")
                .ok_or_else(|| Error::internal(format!("tool {name} has no inputSchema")))?;
            let input_schema = inline_refs(schema, defs, 0)?;
            lint(&input_schema, name)?;
            Ok(ToolDef {
                name,
                description: tool
                    .get("description")
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_string(),
                annotations: tool.get("annotations").cloned().unwrap_or(Value::Null),
                input_schema,
            })
        })
        .collect()
}

/// Replaces every `{"$ref": "#/$defs/X", ...}` with a copy of definition `X`. Keys that
/// stand beside the `$ref` (a more specific `description`, for example) win over the
/// definition's.
pub(crate) fn inline_refs(value: &Value, defs: &Map<String, Value>, depth: usize) -> Result<Value> {
    if depth > 32 {
        return Err(Error::internal(
            "tools-v2.json: $defs refer to each other in a loop",
        ));
    }
    Ok(match value {
        Value::Object(map) => {
            let mut out = Map::new();
            if let Some(reference) = map.get("$ref") {
                let name = reference
                    .as_str()
                    .and_then(|r| r.strip_prefix("#/$defs/"))
                    .ok_or_else(|| {
                        Error::internal(format!("tools-v2.json: unsupported $ref {reference}"))
                    })?;
                let def = defs.get(name).ok_or_else(|| {
                    Error::internal(format!("tools-v2.json: no definition {name}"))
                })?;
                if let Value::Object(inlined) = inline_refs(def, defs, depth + 1)? {
                    out = inlined;
                }
            }
            for (key, child) in map {
                if key != "$ref" {
                    out.insert(key.clone(), inline_refs(child, defs, depth + 1)?);
                }
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(
            items
                .iter()
                .map(|item| inline_refs(item, defs, depth + 1))
                .collect::<Result<_>>()?,
        ),
        other => other.clone(),
    })
}

/// Keywords the validator enforces that a client does not need in order to make a right
/// call, each with the one value the contract files give it: the server refuses an
/// unknown argument, an empty string, an empty or repeated list and an empty `author`
/// with an `invalid_argument` that names the field. [`served`] leaves them out of what
/// `tools/list` announces; validation still reads them.
fn validation_only(key: &str, value: &Value) -> bool {
    match key {
        "additionalProperties" => value == &Value::Bool(false),
        "uniqueItems" => value == &Value::Bool(true),
        "minLength" | "minItems" | "minProperties" => value.as_u64() == Some(1),
        _ => false,
    }
}

/// An inlined input schema as `tools/list` announces it: the schema without its
/// [`validation_only`] keywords, since the announced text is re-sent to the model on
/// every turn. Every property, type, enum, pattern, bound, `required`
/// list, `default` and description stays, and `maxItems` or a `minLength` other than 1
/// stays too.
pub fn served(schema: &Value) -> Value {
    let Value::Object(map) = schema else {
        return schema.clone();
    };
    let mut out = Map::new();
    for (key, value) in map {
        if validation_only(key, value) {
            continue;
        }
        let value = match (key.as_str(), value) {
            ("items", _) => served(value),
            // `properties` maps names, not keywords: a property may be called anything.
            ("properties", Value::Object(properties)) => Value::Object(
                properties
                    .iter()
                    .map(|(name, child)| (name.clone(), served(child)))
                    .collect(),
            ),
            _ => value.clone(),
        };
        out.insert(key.clone(), value);
    }
    Value::Object(out)
}

/// The schema keywords the validator enforces.
const CHECKED: [&str; 15] = [
    "type",
    "enum",
    "required",
    "additionalProperties",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "items",
    "properties",
];

/// Keywords that say something to a reader and constrain nothing, plus `default`, which
/// the validator applies.
const ANNOTATIONS: [&str; 4] = ["description", "default", "title", "$comment"];

const TYPES: [&str; 6] = ["string", "integer", "number", "boolean", "array", "object"];

/// Checks that an inlined schema uses only what the validator understands, that its
/// patterns compile, and that every `default` satisfies the schema it stands in. `at`
/// names the place for the error message.
pub(crate) fn lint(schema: &Value, at: &str) -> Result<()> {
    let bad = |what: String| Error::internal(format!("tools-v2.json: {at}: {what}"));
    let map = schema
        .as_object()
        .ok_or_else(|| bad("a schema must be an object".into()))?;
    for key in map.keys() {
        if !CHECKED.contains(&key.as_str()) && !ANNOTATIONS.contains(&key.as_str()) {
            return Err(bad(format!(
                "schema keyword {key:?} is not supported by this server's validator"
            )));
        }
    }
    match map.get("type") {
        None => {}
        Some(Value::String(t)) if TYPES.contains(&t.as_str()) => {}
        Some(other) => return Err(bad(format!("unsupported type {other}"))),
    }
    if let Some(pattern) = map.get("pattern") {
        let pattern = pattern
            .as_str()
            .ok_or_else(|| bad("pattern must be a string".into()))?;
        compiled(pattern).map_err(|e| bad(e.to_string()))?;
    }
    if let Some(extra) = map.get("additionalProperties")
        && !extra.is_boolean()
    {
        return Err(bad("additionalProperties must be true or false".into()));
    }
    if let Some(items) = map.get("items") {
        lint(items, &format!("{at}[]"))?;
    }
    if let Some(properties) = map.get("properties") {
        let properties = properties
            .as_object()
            .ok_or_else(|| bad("properties must be an object".into()))?;
        for (name, child) in properties {
            lint(child, &format!("{at}.{name}"))?;
        }
    }
    if let Some(default) = map.get("default") {
        validate(schema, default).map_err(|e| bad(format!("default does not validate: {e}")))?;
    }
    Ok(())
}

/// A compiled `pattern`. Each distinct pattern is compiled once per process.
fn compiled(pattern: &str) -> Result<Regex> {
    static CACHE: OnceLock<Mutex<BTreeMap<String, Regex>>> = OnceLock::new();
    let cache = CACHE.get_or_init(|| Mutex::new(BTreeMap::new()));
    let mut cache = cache
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some(regex) = cache.get(pattern) {
        return Ok(regex.clone());
    }
    let regex = Regex::new(pattern).map_err(|e| {
        Error::internal(format!("schema pattern {pattern:?} does not compile: {e}"))
    })?;
    cache.insert(pattern.to_string(), regex.clone());
    Ok(regex)
}

/// Validates the arguments of a call to `tool` against its input schema and returns
/// them with every `default` of the schema filled in.
pub fn validate_arguments(tool: ToolName, arguments: &Value) -> Result<Value> {
    let def = cached_defs()?
        .iter()
        .find(|def| def.name == tool.name())
        .ok_or_else(|| Error::internal(format!("no definition for tool {tool}")))?;
    validate(&def.input_schema, arguments)
}

/// Validates `value` against an inlined schema.
///
/// Returns the value as a tool should read it: an absent property that has a `default`
/// is filled in, and a number that must be an integer is a JSON integer even when the
/// caller wrote `20.0`. The first violation is an `invalid_argument` whose `field` is the
/// path of the offending value from the root (`arguments` for the root itself).
pub fn validate(schema: &Value, value: &Value) -> Result<Value> {
    walk(schema, value, "")
}

fn child_path(parent: &str, key: &str) -> String {
    if parent.is_empty() {
        key.to_string()
    } else {
        format!("{parent}.{key}")
    }
}

/// A JSON number as an integer: an integer literal, or a float with no fraction that a
/// double holds exactly.
fn as_integer(value: &Value) -> Option<i64> {
    const EXACT: f64 = 9_007_199_254_740_992.0; // 2^53
    let number = value.as_number()?;
    if let Some(i) = number.as_i64() {
        return Some(i);
    }
    if number.is_u64() {
        return None; // over i64::MAX
    }
    let f = number.as_f64()?;
    (f.fract() == 0.0 && f.abs() <= EXACT).then_some(f as i64)
}

fn walk(schema: &Value, value: &Value, path: &str) -> Result<Value> {
    let schema = schema
        .as_object()
        .ok_or_else(|| Error::internal("a schema must be an object"))?;
    let field = || {
        if path.is_empty() {
            "arguments".to_string()
        } else {
            path.to_string()
        }
    };
    let fail = |message: String| Error::invalid(field(), message);
    let limit = |key: &str| schema.get(key).and_then(Value::as_u64);

    let out = match schema.get("type").and_then(Value::as_str) {
        None => value.clone(),
        Some("string") => {
            let text = value
                .as_str()
                .ok_or_else(|| fail("must be a string".into()))?;
            // JSON Schema counts characters, not bytes.
            let length = text.chars().count() as u64;
            if let Some(min) = limit("minLength")
                && length < min
            {
                return Err(fail(if min == 1 {
                    "must not be empty".into()
                } else {
                    format!("must be at least {min} characters long")
                }));
            }
            if let Some(max) = limit("maxLength")
                && length > max
            {
                return Err(fail(format!(
                    "must be at most {max} characters long, and is {length}"
                )));
            }
            if let Some(pattern) = schema.get("pattern").and_then(Value::as_str)
                && !compiled(pattern)?.is_match(text)
            {
                return Err(fail(format!("must match the pattern {pattern}")));
            }
            value.clone()
        }
        Some("integer") => {
            let Some(n) = as_integer(value) else {
                return Err(fail(if value.is_number() {
                    "must be a whole number in range".into()
                } else {
                    "must be an integer".into()
                }));
            };
            if let Some(min) = schema.get("minimum").and_then(Value::as_i64)
                && n < min
            {
                return Err(fail(format!("must be at least {min}")));
            }
            if let Some(max) = schema.get("maximum").and_then(Value::as_i64)
                && n > max
            {
                return Err(fail(format!("must be at most {max}")));
            }
            Value::from(n)
        }
        Some("number") => {
            let n = value
                .as_f64()
                .ok_or_else(|| fail("must be a number".into()))?;
            if let Some(min) = schema.get("minimum").and_then(Value::as_f64)
                && n < min
            {
                return Err(fail(format!("must be at least {min}")));
            }
            if let Some(max) = schema.get("maximum").and_then(Value::as_f64)
                && n > max
            {
                return Err(fail(format!("must be at most {max}")));
            }
            value.clone()
        }
        Some("boolean") => {
            if !value.is_boolean() {
                return Err(fail("must be true or false".into()));
            }
            value.clone()
        }
        Some("array") => {
            let items = value
                .as_array()
                .ok_or_else(|| fail("must be an array".into()))?;
            let count = items.len() as u64;
            if let Some(min) = limit("minItems")
                && count < min
            {
                return Err(fail(format!("must have at least {min} item(s)")));
            }
            if let Some(max) = limit("maxItems")
                && count > max
            {
                return Err(fail(format!(
                    "must have at most {max} item(s), and has {count}"
                )));
            }
            let mut out = Vec::with_capacity(items.len());
            for (i, item) in items.iter().enumerate() {
                out.push(match schema.get("items") {
                    Some(item_schema) => walk(item_schema, item, &format!("{}[{i}]", field()))?,
                    None => item.clone(),
                });
            }
            if schema.get("uniqueItems").and_then(Value::as_bool) == Some(true) {
                let mut seen = BTreeSet::new();
                for item in &out {
                    if !seen.insert(canonical_json(item)) {
                        return Err(fail(format!("must not repeat an item: {item}")));
                    }
                }
            }
            Value::Array(out)
        }
        Some("object") => {
            let map = value
                .as_object()
                .ok_or_else(|| fail("must be an object".into()))?;
            let no_properties = Map::new();
            let properties = schema
                .get("properties")
                .and_then(Value::as_object)
                .unwrap_or(&no_properties);
            if let Some(required) = schema.get("required").and_then(Value::as_array) {
                for name in required.iter().filter_map(Value::as_str) {
                    if !map.contains_key(name) {
                        return Err(Error::invalid(child_path(path, name), "is required"));
                    }
                }
            }
            // In key order, so the first violation reported does not depend on the order
            // the caller wrote the keys in.
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort_unstable();
            let closed = schema.get("additionalProperties").and_then(Value::as_bool) == Some(false);
            let mut out = Map::new();
            for key in keys {
                let child = &map[key];
                match properties.get(key) {
                    Some(child_schema) => {
                        out.insert(
                            key.clone(),
                            walk(child_schema, child, &child_path(path, key))?,
                        );
                    }
                    None if closed => {
                        let mut known: Vec<&str> = properties.keys().map(String::as_str).collect();
                        known.sort_unstable();
                        return Err(Error::invalid(
                            child_path(path, key),
                            format!(
                                "is not a known parameter; the parameters are: {}",
                                known.join(", ")
                            ),
                        ));
                    }
                    None => {
                        out.insert(key.clone(), child.clone());
                    }
                }
            }
            if let Some(min) = limit("minProperties")
                && (map.len() as u64) < min
            {
                return Err(fail(format!("must have at least {min} field(s)")));
            }
            for (name, child_schema) in properties {
                if !out.contains_key(name)
                    && let Some(default) = child_schema.get("default")
                {
                    out.insert(name.clone(), default.clone());
                }
            }
            Value::Object(out)
        }
        Some(other) => {
            return Err(Error::internal(format!(
                "unsupported schema type {other:?}"
            )));
        }
    };

    if let Some(allowed) = schema.get("enum").and_then(Value::as_array)
        && !allowed.contains(&out)
    {
        let listed: Vec<String> = allowed.iter().map(Value::to_string).collect();
        return Err(fail(format!("must be one of {}", listed.join(", "))));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn err(schema: &Value, value: Value) -> (String, String) {
        let e = validate(schema, &value).unwrap_err();
        assert_eq!(e.code(), "invalid_argument", "{e}");
        let field = e.to_json()["error"]["field"].as_str().unwrap().to_string();
        (field, e.to_string())
    }

    fn find_key(value: &Value, wanted: &[&str]) -> Option<String> {
        match value {
            Value::Object(map) => map.iter().find_map(|(k, v)| {
                if wanted.contains(&k.as_str()) {
                    Some(k.clone())
                } else {
                    find_key(v, wanted)
                }
            }),
            Value::Array(items) => items.iter().find_map(|v| find_key(v, wanted)),
            _ => None,
        }
    }

    #[test]
    fn served_schemas_hold_no_reference_or_combinator() {
        let defs = tool_defs().unwrap();
        let names: Vec<&str> = defs.iter().map(|d| d.name).collect();
        assert_eq!(names, TOOL_NAMES);
        for def in &defs {
            assert!(!def.description.is_empty(), "{}", def.name);
            assert_eq!(def.input_schema["type"], "object", "{}", def.name);
            assert_eq!(
                def.input_schema["additionalProperties"], false,
                "{}",
                def.name
            );
            assert_eq!(
                find_key(
                    &def.input_schema,
                    &[
                        "$ref",
                        "oneOf",
                        "anyOf",
                        "allOf",
                        "not",
                        "$defs",
                        "definitions"
                    ]
                ),
                None,
                "{}: no reference or combinator reaches a client",
                def.name
            );
            assert_eq!(
                def.input_schema["properties"]["verbosity"]["enum"],
                json!(["concise", "detailed"]),
                "{}: every tool takes verbosity",
                def.name
            );
            let read_only = def.annotations["readOnlyHint"].as_bool().unwrap();
            assert_eq!(read_only, def.name != "note_append", "{}", def.name);
            assert_eq!(def.annotations["openWorldHint"], false, "{}", def.name);
        }
        let search = &defs[0].input_schema;
        assert_eq!(search["required"], json!(["query"]));
        assert_eq!(search["properties"]["limit"]["maximum"], 200);
        assert_eq!(
            search["properties"]["author"]["properties"]["kind"]["enum"][1],
            "ai"
        );
        // A definition used inside another place is inlined there too.
        assert_eq!(search["properties"]["repo"]["items"]["minLength"], 1);
        // A key beside a $ref wins over the definition's.
        let lines = &defs[4].input_schema["properties"]["lines"];
        assert_eq!(lines["type"], "array");
        assert!(
            lines["description"]
                .as_str()
                .unwrap()
                .starts_with("blame only")
        );
        // Nested objects of note_append survive whole.
        let at = &defs[6].input_schema["properties"]["observations"]["items"]["properties"]["sources"]
            ["items"]["properties"]["at"];
        assert!(at["pattern"].as_str().unwrap().starts_with("^(m[0-9]+"));
    }

    #[test]
    fn served_schemas_drop_only_validation_keywords() {
        // Every key of a served schema is a key of the validated one, and what is gone
        // is a validation-only keyword with its contract value.
        fn same_but_validation(full: &Value, served: &Value, at: &str) {
            let (Value::Object(full), Value::Object(served)) = (full, served) else {
                assert_eq!(full, served, "{at}");
                return;
            };
            for (key, value) in full {
                match served.get(key) {
                    None => assert!(validation_only(key, value), "{at}.{key} was dropped"),
                    Some(kept) if key == "properties" => {
                        let names: Vec<_> = value.as_object().unwrap().keys().collect();
                        let kept_names: Vec<_> = kept.as_object().unwrap().keys().collect();
                        assert_eq!(names, kept_names, "{at}: every property is announced");
                        for name in names {
                            same_but_validation(&value[name], &kept[name], &format!("{at}.{name}"));
                        }
                    }
                    Some(kept) => same_but_validation(value, kept, &format!("{at}.{key}")),
                }
            }
            assert!(served.keys().all(|k| full.contains_key(k)), "{at}");
        }
        for def in tool_defs().unwrap() {
            let announced = served(&def.input_schema);
            same_but_validation(&def.input_schema, &announced, def.name);
            assert_eq!(announced.get("additionalProperties"), None, "{}", def.name);
        }
        // A bound that says something to the caller stays.
        let lines = json!({"type": "array", "minItems": 2, "maxItems": 2, "uniqueItems": true,
                           "items": {"type": "string", "minLength": 3}});
        assert_eq!(
            served(&lines),
            json!({"type": "array", "minItems": 2, "maxItems": 2,
                   "items": {"type": "string", "minLength": 3}})
        );
        // A property is a name, not a keyword, even when it is called like one.
        let named = json!({"type": "object", "additionalProperties": false,
                           "properties": {"minLength": {"type": "integer"}}});
        assert_eq!(
            served(&named),
            json!({"type": "object", "properties": {"minLength": {"type": "integer"}}})
        );
    }

    #[test]
    fn inlining_rejects_what_it_cannot_resolve() {
        let defs = json!({"A": {"$ref": "#/$defs/B"}, "B": {"$ref": "#/$defs/A"}});
        let defs = defs.as_object().unwrap();
        assert!(inline_refs(&json!({"$ref": "#/$defs/A"}), defs, 0).is_err());
        assert!(inline_refs(&json!({"$ref": "#/$defs/Missing"}), defs, 0).is_err());
        assert!(inline_refs(&json!({"$ref": "other.json#/x"}), defs, 0).is_err());
        assert!(inline_refs(&json!({"$ref": 7}), defs, 0).is_err());
    }

    #[test]
    fn the_contract_file_uses_only_supported_keywords() {
        // `load_defs` lints every schema; this test states what the lint refuses.
        assert!(lint(&json!({"type": "string", "format": "date"}), "x").is_err());
        assert!(lint(&json!({"oneOf": []}), "x").is_err());
        assert!(lint(&json!({"type": ["string", "null"]}), "x").is_err());
        assert!(lint(&json!({"type": "string", "pattern": "("}), "x").is_err());
        assert!(lint(&json!({"type": "integer", "default": "three"}), "x").is_err());
        assert!(
            lint(
                &json!({"type": "object", "properties": {"a": {"const": 1}}}),
                "x"
            )
            .is_err()
        );
        assert!(lint(&json!({"type": "array", "items": {"if": {}}}), "x").is_err());
        assert!(lint(&json!({"type": "object", "additionalProperties": {}}), "x").is_err());
        assert!(lint(&json!([]), "x").is_err());
        assert!(
            lint(
                &json!({"type": "integer", "minimum": 1, "default": 3, "description": "d"}),
                "x"
            )
            .is_ok()
        );
    }

    #[test]
    fn types() {
        let s = json!({"type": "string"});
        assert_eq!(validate(&s, &json!("a")).unwrap(), json!("a"));
        assert_eq!(err(&s, json!(1)).1, "arguments: must be a string");
        assert!(validate(&s, &Value::Null).is_err());

        let b = json!({"type": "boolean"});
        assert_eq!(validate(&b, &json!(false)).unwrap(), json!(false));
        assert!(validate(&b, &json!("false")).is_err());
        assert!(validate(&b, &json!(0)).is_err());

        let n = json!({"type": "number", "minimum": 0.5, "maximum": 2});
        assert_eq!(validate(&n, &json!(1.5)).unwrap(), json!(1.5));
        assert!(validate(&n, &json!(0.25)).is_err());
        assert!(validate(&n, &json!(3)).is_err());
        assert!(validate(&n, &json!("1")).is_err());

        let a = json!({"type": "array"});
        assert_eq!(validate(&a, &json!([1, "x"])).unwrap(), json!([1, "x"]));
        assert!(validate(&a, &json!({})).is_err());

        let o = json!({"type": "object"});
        assert_eq!(validate(&o, &json!({"k": 1})).unwrap(), json!({"k": 1}));
        assert!(validate(&o, &json!([])).is_err());

        assert!(validate(&json!({"type": "tuple"}), &json!(1)).is_err());
        assert!(validate(&json!("string"), &json!(1)).is_err());
        // No type: only the other keywords apply.
        assert_eq!(validate(&json!({}), &json!([1])).unwrap(), json!([1]));
    }

    #[test]
    fn integers() {
        let s = json!({"type": "integer", "minimum": 1, "maximum": 200});
        assert_eq!(validate(&s, &json!(20)).unwrap(), json!(20));
        // A float with no fraction is the integer, and comes back as one.
        let whole = validate(&s, &json!(20.0)).unwrap();
        assert_eq!(whole, json!(20));
        assert!(whole.is_u64());
        assert_eq!(err(&s, json!(0)).1, "arguments: must be at least 1");
        assert_eq!(err(&s, json!(201)).1, "arguments: must be at most 200");
        assert_eq!(err(&s, json!(-5)).1, "arguments: must be at least 1");
        assert!(validate(&s, &json!(1.5)).is_err());
        assert!(validate(&s, &json!("3")).is_err());
        assert!(validate(&s, &json!(true)).is_err());
        assert!(validate(&s, &Value::Null).is_err());

        let open = json!({"type": "integer", "minimum": 1});
        assert_eq!(
            validate(&open, &json!(9_007_199_254_740_992u64)).unwrap(),
            json!(9_007_199_254_740_992u64)
        );
        assert!(validate(&open, &json!(u64::MAX)).is_err());
        assert!(validate(&open, &json!(1e300)).is_err());
        assert!(validate(&json!({"type": "integer"}), &json!(-3)).is_ok());
    }

    #[test]
    fn strings() {
        let s = json!({"type": "string", "minLength": 1, "maxLength": 3});
        assert!(validate(&s, &json!("abc")).is_ok());
        assert_eq!(err(&s, json!("")).1, "arguments: must not be empty");
        assert!(validate(&s, &json!("abcd")).is_err());
        // Characters, not bytes: three two-byte letters fit, a fourth does not.
        assert!(validate(&s, &json!("ééé")).is_ok());
        assert!(validate(&s, &json!("éééé")).is_err());
        let two = json!({"type": "string", "minLength": 2});
        assert!(err(&two, json!("a")).1.contains("at least 2 characters"));

        let p = json!({"type": "string", "pattern": "^[0-9a-f]{8}$"});
        assert!(validate(&p, &json!("015ee0e9")).is_ok());
        assert!(validate(&p, &json!("015EE0E9")).is_err());
        assert!(validate(&p, &json!("015ee0e9\n")).is_err(), "$ is the end");
        assert!(validate(&p, &json!("015ee0e")).is_err());
        // A pattern is a search unless it is anchored, as in JSON Schema.
        let md = json!({"type": "string", "pattern": "\\.md$"});
        assert!(validate(&md, &json!("projects/pricing.md")).is_ok());
        assert!(validate(&md, &json!("projects/pricing.md.bak")).is_err());

        let e = json!({"type": "string", "enum": ["concise", "detailed"]});
        assert!(validate(&e, &json!("detailed")).is_ok());
        assert_eq!(
            err(&e, json!("verbose")).1,
            "arguments: must be one of \"concise\", \"detailed\""
        );
    }

    #[test]
    fn arrays() {
        let s = json!({"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": true,
                       "items": {"type": "string", "minLength": 1}});
        assert_eq!(validate(&s, &json!(["a", "b"])).unwrap(), json!(["a", "b"]));
        assert!(err(&s, json!([])).1.contains("at least 1 item"));
        assert!(err(&s, json!(["a", "b", "c", "d"])).1.contains("at most 3"));
        assert!(
            err(&s, json!(["a", "b", "a"]))
                .1
                .contains("must not repeat")
        );
        let (field, message) = err(
            &json!({"type": "object", "properties": {"repo": s}}),
            json!({"repo": ["a", ""]}),
        );
        assert_eq!(field, "repo[1]");
        assert_eq!(message, "repo[1]: must not be empty");

        // Uniqueness is by value, whatever the key order of an object item.
        let objects = json!({"type": "array", "uniqueItems": true, "items": {"type": "object"}});
        let twice: Value = serde_json::from_str(r#"[{"a":1,"b":2},{"b":2,"a":1}]"#).unwrap();
        assert!(validate(&objects, &twice).is_err());
        // Items are normalised like any value.
        let ints = json!({"type": "array", "items": {"type": "integer", "minimum": 1}});
        assert_eq!(validate(&ints, &json!([1.0, 2])).unwrap(), json!([1, 2]));
        assert_eq!(
            err(
                &json!({"type": "object", "properties": {"lines": ints}}),
                json!({"lines": [3, 0]})
            )
            .0,
            "lines[1]"
        );
    }

    #[test]
    fn objects() {
        let s = json!({
            "type": "object", "additionalProperties": false, "required": ["query"], "minProperties": 1,
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "default": 20},
                "scope": {"type": "array", "items": {"type": "string"}, "default": ["code", "notes"]},
                "author": {"type": "object", "additionalProperties": false, "minProperties": 1,
                           "properties": {"kind": {"type": "string", "enum": ["human", "ai"]},
                                          "exact": {"type": "boolean", "default": false}}}
            }
        });
        // Defaults fill in what is absent, at every level that is present.
        assert_eq!(
            validate(&s, &json!({"query": "x", "author": {"kind": "ai"}})).unwrap(),
            json!({"query": "x", "limit": 20, "scope": ["code", "notes"],
                   "author": {"kind": "ai", "exact": false}})
        );
        // A given value is kept.
        assert_eq!(
            validate(&s, &json!({"query": "x", "limit": 5})).unwrap()["limit"],
            5
        );
        assert_eq!(
            err(&s, json!({})),
            ("query".into(), "query: is required".into())
        );
        let (field, message) = err(&s, json!({"query": "x", "limt": 5}));
        assert_eq!(field, "limt");
        assert!(message.contains("author, limit, query, scope"), "{message}");
        assert_eq!(err(&s, json!({"query": "x", "author": {}})).0, "author");
        assert_eq!(
            err(&s, json!({"query": "x", "author": {"kind": "robot"}})).0,
            "author.kind"
        );
        assert_eq!(
            err(&s, json!({"query": "x", "author": {"name": "x"}})).0,
            "author.name"
        );
        assert_eq!(err(&s, json!("x")).0, "arguments");
        assert_eq!(err(&s, json!({"query": 5})).0, "query");
        // null is a value of the wrong type, not an absent argument.
        assert_eq!(err(&s, json!({"query": "x", "limit": null})).0, "limit");

        // The first violation does not depend on the order the caller wrote the keys in.
        let ab: Value = serde_json::from_str(r#"{"query":"x","zz":1,"aa":2}"#).unwrap();
        let ba: Value = serde_json::from_str(r#"{"aa":2,"zz":1,"query":"x"}"#).unwrap();
        assert_eq!(err(&s, ab).0, "aa");
        assert_eq!(err(&s, ba).0, "aa");

        // Without additionalProperties: false an unknown key passes through.
        let open = json!({"type": "object", "properties": {"a": {"type": "integer"}}});
        assert_eq!(
            validate(&open, &json!({"a": 1, "b": "kept"})).unwrap(),
            json!({"a": 1, "b": "kept"})
        );
    }

    #[test]
    fn every_tool_accepts_a_plain_call_and_gets_its_defaults() {
        let call = |tool: ToolName, args: Value| validate_arguments(tool, &args);
        let search = call(ToolName::Search, json!({"query": "price"})).unwrap();
        assert_eq!(
            search,
            json!({"query": "price", "mode": "words", "scope": ["code", "notes"],
                   "case_sensitive": false, "limit": 20, "verbosity": "concise"})
        );
        let read = call(ToolName::Read, json!({"note": "projects/pricing.md"})).unwrap();
        assert_eq!(read["max_lines"], 400);
        let symbol = call(ToolName::Symbol, json!({"op": "callers", "name": "price"})).unwrap();
        assert_eq!(symbol["depth"], 1);
        let map = call(ToolName::Map, json!({})).unwrap();
        assert_eq!(
            map,
            json!({"node": "", "budget_tokens": 2000, "verbosity": "concise"})
        );
        let history = call(ToolName::History, json!({"op": "log"})).unwrap();
        assert!(
            history.get("first_parent").is_none(),
            "its default depends on op and path, so the tool sets it"
        );
        assert_eq!(history["mode"], "literal");
        let links = call(ToolName::Links, json!({"repo": "a/b/c"})).unwrap();
        assert_eq!(links["direction"], "both");
        assert_eq!(links["depth"], 1);
        let append = call(
            ToolName::NoteAppend,
            json!({"note": "a.md", "relations": [{"type": "depends_on", "target": "B"}]}),
        )
        .unwrap();
        assert_eq!(append["verbosity"], "concise");
        assert!(append.get("observations").is_none(), "no default, no key");
        let status = call(ToolName::Status, json!({})).unwrap();
        assert_eq!(status, json!({"verbosity": "concise"}));
    }

    #[test]
    fn the_real_schemas_name_the_offending_field() {
        let field = |tool: ToolName, args: Value| {
            let e = validate_arguments(tool, &args).unwrap_err();
            assert_eq!(e.code(), "invalid_argument");
            e.to_json()["error"]["field"].as_str().unwrap().to_string()
        };
        assert_eq!(field(ToolName::Search, json!({})), "query");
        assert_eq!(field(ToolName::Search, json!({"query": ""})), "query");
        assert_eq!(
            field(ToolName::Search, json!({"query": "x", "limit": 0})),
            "limit"
        );
        assert_eq!(
            field(ToolName::Search, json!({"query": "x", "limit": 201})),
            "limit"
        );
        assert_eq!(
            field(
                ToolName::Search,
                json!({"query": "x", "scope": ["code", "prs"]})
            ),
            "scope[1]"
        );
        assert_eq!(
            field(
                ToolName::Search,
                json!({"query": "x", "scope": ["code", "code"]})
            ),
            "scope"
        );
        assert_eq!(
            field(ToolName::Search, json!({"query": "x", "repo": []})),
            "repo"
        );
        assert_eq!(
            field(
                ToolName::Search,
                json!({"query": "x", "author": {"id": "xyz"}})
            ),
            "author.id"
        );
        assert_eq!(
            field(ToolName::Search, json!({"query": "x", "verbosity": "full"})),
            "verbosity"
        );
        assert_eq!(
            field(ToolName::Search, json!({"query": "x", "agent": "me"})),
            "agent"
        );
        assert_eq!(
            field(ToolName::Read, json!({"anchor": "github.com/a/b"})),
            "anchor"
        );
        assert_eq!(
            field(ToolName::Read, json!({"note": "a", "lines": [1]})),
            "lines"
        );
        assert_eq!(
            field(ToolName::Read, json!({"note": "a", "lines": [1, 2, 3]})),
            "lines"
        );
        assert_eq!(
            field(ToolName::Read, json!({"note": "a", "lines": [0, 2]})),
            "lines[0]"
        );
        assert_eq!(
            field(ToolName::Read, json!({"note": "a", "max_lines": 2001})),
            "max_lines"
        );
        assert_eq!(field(ToolName::Symbol, json!({})), "op");
        assert_eq!(
            field(ToolName::Symbol, json!({"op": "implementations"})),
            "op"
        );
        assert_eq!(
            field(
                ToolName::Symbol,
                json!({"op": "callers", "name": "x", "depth": 6})
            ),
            "depth"
        );
        assert_eq!(
            field(ToolName::Map, json!({"budget_tokens": 199})),
            "budget_tokens"
        );
        assert_eq!(field(ToolName::Map, json!({"node": 3})), "node");
        assert_eq!(
            field(
                ToolName::History,
                json!({"op": "log", "first_parent": "yes"})
            ),
            "first_parent"
        );
        assert_eq!(
            field(
                ToolName::Links,
                json!({"note": "a", "line_id": "7EB7BAE91F7A"})
            ),
            "line_id"
        );
        assert_eq!(
            field(ToolName::Links, json!({"repo": "a", "kind": ["calls"]})),
            "kind[0]"
        );
        assert_eq!(
            field(ToolName::NoteAppend, json!({"note": "a.txt"})),
            "note"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "observations": [
                    {"category": "decision", "text": "t", "provenance": "stated"},
                    {"category": "Decision", "text": "t", "provenance": "stated"}]})
            ),
            "observations[1].category"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "observations": [
                    {"category": "decision", "text": "t", "provenance": "extracted"}]})
            ),
            "observations[0].provenance"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "observations": [{"category": "decision", "text": "t"}]})
            ),
            "observations[0].provenance"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "observations": [
                    {"category": "c", "text": "t", "provenance": "stated",
                     "sources": [{"title": "S"}, {"title": "S", "at": "page 4"}]}]})
            ),
            "observations[0].sources[1].at"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "observations": [
                    {"category": "c", "text": "x".repeat(2001), "provenance": "stated"}]})
            ),
            "observations[0].text"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "model": "claude"})
            ),
            "model"
        );
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "expected_checksum": "sha256:00"})
            ),
            "expected_checksum"
        );
        let many: Vec<Value> = (0..51)
            .map(|i| json!({"type": "mentions", "target": format!("N{i}")}))
            .collect();
        assert_eq!(
            field(
                ToolName::NoteAppend,
                json!({"note": "a.md", "relations": many})
            ),
            "relations"
        );
        assert_eq!(field(ToolName::Status, json!({"repo": "a/b/c"})), "repo");
        assert_eq!(field(ToolName::Status, json!([])), "arguments");
    }
}
