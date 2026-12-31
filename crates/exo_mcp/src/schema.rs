//! The tool definitions the server announces, and the validator that checks a call's
//! arguments against them. Ported from `src/mcp/schema.rs` of the Rust reference.
//!
//! Both come from the contract file ([`crate::contract::TOOLS_V2_JSON`]). The file
//! shares `$defs`; [`Catalog::from_json`] replaces every `$ref` by the definition it
//! names, so no `$ref`, `oneOf`, `anyOf` or `allOf` reaches a client (contract 3).
//!
//! The validator is written for the part of JSON Schema that file uses and nothing
//! more: `type`, `enum`, `required`, `additionalProperties`, `minLength`, `maxLength`,
//! `pattern`, `minimum`, `maximum`, `minItems`, `maxItems`, `uniqueItems`,
//! `minProperties`, `items`, `properties` and `default`. A keyword outside that list is
//! not skipped: loading the definitions fails. The first violation found is an
//! `invalid_argument` with the path of the offending field, such as `limit` or
//! `observations[2].sources[0].at`.
//!
//! Every recursion here follows the schema, never the value alone, and a loaded schema
//! is at most [`MAX_SCHEMA_DEPTH`] deep.

use exo_json::{Map, ObjectBuilder, Value};
use exo_regex::Regex;

use crate::error::ToolError;

/// The eight tools, in the contract's order. `note_append` is the only write.
pub const TOOL_NAMES: [&str; 8] = [
    "search",
    "read",
    "symbol",
    "map",
    "history",
    "links",
    "note_append",
    "status",
];

/// How deep `$defs` may refer to each other, and so how deep a loaded schema is.
pub const MAX_SCHEMA_DEPTH: usize = 32;

/// One tool as the server announces it.
#[derive(Clone, Debug, PartialEq)]
pub struct ToolDef {
    pub name: String,
    pub description: String,
    /// `readOnlyHint` and the other hints, as the contract file gives them; `null` when
    /// the file gives none.
    pub annotations: Value,
    /// The input schema with every `$ref` replaced by the definition it names, keys
    /// sorted.
    pub input_schema: Value,
}

/// The tool definitions, loaded and checked once, with their patterns compiled.
#[derive(Clone, Debug)]
pub struct Catalog {
    defs: Vec<ToolDef>,
    patterns: Vec<(String, Regex)>,
    listed: Value,
}

fn internal(message: String) -> ToolError {
    ToolError::internal(&message)
}

impl Catalog {
    /// The eight tools of the contract file embedded in this crate.
    pub fn contract() -> Result<Catalog, ToolError> {
        Catalog::from_json(crate::contract::TOOLS_V2_JSON, &TOOL_NAMES)
    }

    /// The tools `names` of a contract file, in that order.
    pub fn from_json(text: &str, names: &[&str]) -> Result<Catalog, ToolError> {
        let file = match exo_json::parse(text) {
            Ok(file) => file,
            Err(e) => return Err(internal(format!("tools-v2.json is not JSON: {e}"))),
        };
        let Some(defs) = file.get("$defs").and_then(Value::as_object) else {
            return Err(internal("tools-v2.json has no $defs".to_string()));
        };
        let Some(tools) = file.get("tools").and_then(Value::as_object) else {
            return Err(internal("tools-v2.json has no tools".to_string()));
        };
        let mut catalog = Catalog {
            defs: Vec::new(),
            patterns: Vec::new(),
            listed: Value::Null,
        };
        for name in names {
            let Some(tool) = tools.get(name) else {
                return Err(internal(format!("tools-v2.json has no tool {name}")));
            };
            let Some(schema) = tool.get("inputSchema") else {
                return Err(internal(format!("tool {name} has no inputSchema")));
            };
            let mut input_schema = inline_refs(schema, defs, 0)?;
            input_schema.sort_all_keys();
            catalog.lint(&input_schema, name)?;
            if !input_schema.is_object() {
                return Err(internal(format!(
                    "the input schema of {name} is not an object"
                )));
            }
            catalog.defs.push(ToolDef {
                name: (*name).to_string(),
                description: tool
                    .get("description")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                annotations: tool.get("annotations").cloned().unwrap_or(Value::Null),
                input_schema,
            });
        }
        let mut listed = Vec::with_capacity(catalog.defs.len());
        for def in &catalog.defs {
            listed.push(announced(def)?);
        }
        catalog.listed = Value::Array(listed);
        Ok(catalog)
    }

    pub fn defs(&self) -> &[ToolDef] {
        &self.defs
    }

    pub fn find(&self, name: &str) -> Option<&ToolDef> {
        self.defs.iter().find(|def| def.name == name)
    }

    /// The `tools` array of a `tools/list` result: each tool's name, description, input
    /// schema as [`served`] and annotations, in rmcp's member order.
    pub fn listed(&self) -> &Value {
        &self.listed
    }

    /// Validates the arguments of a call to `tool` against its input schema and returns
    /// them with every `default` of the schema filled in.
    pub fn validate_arguments(&self, tool: &str, arguments: &Value) -> Result<Value, ToolError> {
        match self.find(tool) {
            Some(def) => self.validate(&def.input_schema, arguments),
            None => Err(internal(format!("no definition for tool {tool}"))),
        }
    }

    /// Validates `value` against an inlined schema.
    ///
    /// Returns the value as a tool should read it: an absent property that has a
    /// `default` is filled in, and a number that must be an integer is a JSON integer
    /// even when the caller wrote `20.0`. The first violation is an `invalid_argument`
    /// whose `field` is the path of the offending value from the root (`arguments` for
    /// the root itself).
    pub fn validate(&self, schema: &Value, value: &Value) -> Result<Value, ToolError> {
        self.walk(schema, value, "", 0)
    }

    /// A compiled `pattern`: from the catalog when the schema was loaded by it,
    /// compiled now otherwise.
    fn compiled(&self, pattern: &str) -> Result<Regex, ToolError> {
        for (known, regex) in &self.patterns {
            if known == pattern {
                return Ok(regex.clone());
            }
        }
        compile(pattern)
    }

    /// Checks that an inlined schema uses only what the validator understands, that its
    /// patterns compile, and that every `default` satisfies the schema it stands in.
    /// `at` names the place for the error message.
    pub fn lint(&mut self, schema: &Value, at: &str) -> Result<(), ToolError> {
        self.lint_at(schema, at, 0)
    }

    fn lint_at(&mut self, schema: &Value, at: &str, depth: usize) -> Result<(), ToolError> {
        let bad = |what: String| internal(format!("tools-v2.json: {at}: {what}"));
        if depth > MAX_SCHEMA_DEPTH {
            return Err(bad("the schema is nested too deeply".to_string()));
        }
        let Some(map) = schema.as_object() else {
            return Err(bad("a schema must be an object".to_string()));
        };
        for key in map.keys() {
            if !CHECKED.contains(&key) && !ANNOTATIONS.contains(&key) {
                return Err(bad(format!(
                    "schema keyword {key:?} is not supported by this server's validator"
                )));
            }
        }
        if let Some(kind) = map.get("type") {
            let known = match kind.as_str() {
                Some(name) => TYPES.contains(&name),
                None => false,
            };
            if !known {
                return Err(bad(format!("unsupported type {kind}")));
            }
        }
        if let Some(pattern) = map.get("pattern") {
            let Some(pattern) = pattern.as_str() else {
                return Err(bad("pattern must be a string".to_string()));
            };
            let known = self.patterns.iter().any(|(text, _)| text == pattern);
            if !known {
                match compile(pattern) {
                    Ok(regex) => self.patterns.push((pattern.to_string(), regex)),
                    Err(e) => return Err(bad(e.message)),
                }
            }
        }
        if let Some(extra) = map.get("additionalProperties")
            && !extra.is_bool()
        {
            return Err(bad("additionalProperties must be true or false".to_string()));
        }
        if let Some(items) = map.get("items") {
            self.lint_at(items, &format!("{at}[]"), depth.saturating_add(1))?;
        }
        if let Some(properties) = map.get("properties") {
            let Some(properties) = properties.as_object() else {
                return Err(bad("properties must be an object".to_string()));
            };
            for (name, child) in properties.entries() {
                self.lint_at(child, &format!("{at}.{name}"), depth.saturating_add(1))?;
            }
        }
        if let Some(default) = map.get("default")
            && let Err(e) = self.validate(schema, default)
        {
            return Err(bad(format!("default does not validate: {}", e.message)));
        }
        Ok(())
    }

    fn walk(
        &self,
        schema: &Value,
        value: &Value,
        path: &str,
        depth: usize,
    ) -> Result<Value, ToolError> {
        if depth > MAX_SCHEMA_DEPTH {
            return Err(internal("the schema is nested too deeply".to_string()));
        }
        let Some(schema) = schema.as_object() else {
            return Err(internal("a schema must be an object".to_string()));
        };
        let field = if path.is_empty() { "arguments" } else { path };
        let fail = |message: &str| ToolError::invalid(field, message);
        let limit = |key: &str| schema.get(key).and_then(Value::as_u64);

        let out = match schema.get("type").and_then(Value::as_str) {
            None => value.clone(),
            Some("string") => {
                let Some(text) = value.as_str() else {
                    return Err(fail("must be a string"));
                };
                // JSON Schema counts characters, not bytes.
                let length = text.chars().count() as u64;
                if let Some(min) = limit("minLength")
                    && length < min
                {
                    if min == 1 {
                        return Err(fail("must not be empty"));
                    }
                    return Err(fail(&format!("must be at least {min} characters long")));
                }
                if let Some(max) = limit("maxLength")
                    && length > max
                {
                    return Err(fail(&format!(
                        "must be at most {max} characters long, and is {length}"
                    )));
                }
                if let Some(pattern) = schema.get("pattern").and_then(Value::as_str)
                    && !self.compiled(pattern)?.is_match(text)
                {
                    return Err(fail(&format!("must match the pattern {pattern}")));
                }
                value.clone()
            }
            Some("integer") => {
                let Some(n) = as_integer(value) else {
                    if value.is_number() {
                        return Err(fail("must be a whole number in range"));
                    }
                    return Err(fail("must be an integer"));
                };
                if let Some(min) = schema.get("minimum").and_then(Value::as_i64)
                    && n < min
                {
                    return Err(fail(&format!("must be at least {min}")));
                }
                if let Some(max) = schema.get("maximum").and_then(Value::as_i64)
                    && n > max
                {
                    return Err(fail(&format!("must be at most {max}")));
                }
                Value::from(n)
            }
            Some("number") => {
                let Some(n) = value.as_f64() else {
                    return Err(fail("must be a number"));
                };
                if let Some(min) = schema.get("minimum").and_then(Value::as_f64)
                    && n < min
                {
                    return Err(fail(&format!("must be at least {min}")));
                }
                if let Some(max) = schema.get("maximum").and_then(Value::as_f64)
                    && n > max
                {
                    return Err(fail(&format!("must be at most {max}")));
                }
                value.clone()
            }
            Some("boolean") => {
                if !value.is_bool() {
                    return Err(fail("must be true or false"));
                }
                value.clone()
            }
            Some("array") => {
                let Some(items) = value.as_array() else {
                    return Err(fail("must be an array"));
                };
                let count = items.len() as u64;
                if let Some(min) = limit("minItems")
                    && count < min
                {
                    return Err(fail(&format!("must have at least {min} item(s)")));
                }
                if let Some(max) = limit("maxItems")
                    && count > max
                {
                    return Err(fail(&format!(
                        "must have at most {max} item(s), and has {count}"
                    )));
                }
                let mut out = Vec::with_capacity(items.len());
                for (i, item) in items.iter().enumerate() {
                    match schema.get("items") {
                        Some(item_schema) => {
                            let at = format!("{field}[{i}]");
                            out.push(self.walk(item_schema, item, &at, depth.saturating_add(1))?);
                        }
                        None => out.push(item.clone()),
                    }
                }
                if schema.get("uniqueItems").and_then(Value::as_bool) == Some(true)
                    && let Some(repeated) = first_repeat(&out)
                {
                    return Err(fail(&format!("must not repeat an item: {repeated}")));
                }
                Value::Array(out)
            }
            Some("object") => {
                let Some(map) = value.as_object() else {
                    return Err(fail("must be an object"));
                };
                let no_properties = Map::new();
                let properties = schema
                    .get("properties")
                    .and_then(Value::as_object)
                    .unwrap_or(&no_properties);
                if let Some(required) = schema.get("required").and_then(Value::as_array) {
                    for name in required {
                        if let Some(name) = name.as_str()
                            && !map.contains_key(name)
                        {
                            return Err(ToolError::invalid(&child_path(path, name), "is required"));
                        }
                    }
                }
                // In key order, so the first violation reported does not depend on the
                // order the caller wrote the keys in.
                let mut keys: Vec<&str> = map.keys().collect();
                keys.sort_unstable();
                let closed =
                    schema.get("additionalProperties").and_then(Value::as_bool) == Some(false);
                let mut out = Map::new();
                for key in keys {
                    let Some(child) = map.get(key) else {
                        continue;
                    };
                    match properties.get(key) {
                        Some(child_schema) => {
                            let at = child_path(path, key);
                            let walked =
                                self.walk(child_schema, child, &at, depth.saturating_add(1))?;
                            out.insert(key, walked);
                        }
                        None => {
                            if closed {
                                let mut known: Vec<&str> = properties.keys().collect();
                                known.sort_unstable();
                                return Err(ToolError::invalid(
                                    &child_path(path, key),
                                    &format!(
                                        "is not a known parameter; the parameters are: {}",
                                        known.join(", ")
                                    ),
                                ));
                            }
                            out.insert(key, child.clone());
                        }
                    }
                }
                if let Some(min) = limit("minProperties")
                    && (map.len() as u64) < min
                {
                    return Err(fail(&format!("must have at least {min} field(s)")));
                }
                for (name, child_schema) in properties.entries() {
                    if !out.contains_key(name)
                        && let Some(default) = child_schema.get("default")
                    {
                        out.insert(name.clone(), default.clone());
                    }
                }
                out.sort_keys();
                Value::Object(out)
            }
            Some(other) => {
                return Err(internal(format!("unsupported schema type {other:?}")));
            }
        };

        if let Some(allowed) = schema.get("enum").and_then(Value::as_array)
            && !allowed.contains(&out)
        {
            let mut listed = String::new();
            for (i, value) in allowed.iter().enumerate() {
                if i > 0 {
                    listed.push_str(", ");
                }
                exo_json::write_compact(&mut listed, value);
            }
            return Err(fail(&format!("must be one of {listed}")));
        }
        Ok(out)
    }
}

fn compile(pattern: &str) -> Result<Regex, ToolError> {
    match Regex::new(pattern) {
        Ok(regex) => Ok(regex),
        Err(e) => Err(internal(format!(
            "schema pattern {pattern:?} does not compile: {e}"
        ))),
    }
}

/// Replaces every `{"$ref": "#/$defs/X", ...}` with a copy of definition `X`. Keys that
/// stand beside the `$ref` (a more specific `description`, for example) win over the
/// definition's.
pub fn inline_refs(value: &Value, defs: &Map, depth: usize) -> Result<Value, ToolError> {
    if depth > MAX_SCHEMA_DEPTH {
        return Err(internal(
            "tools-v2.json: $defs refer to each other in a loop".to_string(),
        ));
    }
    Ok(match value {
        Value::Object(map) => {
            let mut out = Map::new();
            if let Some(reference) = map.get("$ref") {
                let Some(name) = reference.as_str().and_then(|r| r.strip_prefix("#/$defs/")) else {
                    return Err(internal(format!(
                        "tools-v2.json: unsupported $ref {reference}"
                    )));
                };
                let Some(def) = defs.get(name) else {
                    return Err(internal(format!("tools-v2.json: no definition {name}")));
                };
                if let Value::Object(inlined) = inline_refs(def, defs, depth.saturating_add(1))? {
                    out = inlined;
                }
            }
            for (key, child) in map.entries() {
                if key != "$ref" {
                    out.insert(
                        key.clone(),
                        inline_refs(child, defs, depth.saturating_add(1))?,
                    );
                }
            }
            Value::Object(out)
        }
        Value::Array(items) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                out.push(inline_refs(item, defs, depth.saturating_add(1))?);
            }
            Value::Array(out)
        }
        other => other.clone(),
    })
}

/// Keywords the validator enforces that a client does not need in order to make a right
/// call, each with the one value the contract files give it. [`served`] leaves them out
/// of what `tools/list` announces; validation still reads them.
fn validation_only(key: &str, value: &Value) -> bool {
    match key {
        "additionalProperties" => value == &Value::Bool(false),
        "uniqueItems" => value == &Value::Bool(true),
        "minLength" | "minItems" | "minProperties" => value.as_u64() == Some(1),
        _ => false,
    }
}

/// An inlined input schema as `tools/list` announces it: the schema without its
/// validation-only keywords. Every property, type, enum, pattern, bound, `required`
/// list, `default` and description stays, and `maxItems` or a `minLength` other than 1
/// stays too.
pub fn served(schema: &Value) -> Value {
    served_at(schema, 0)
}

fn served_at(schema: &Value, depth: usize) -> Value {
    let Value::Object(map) = schema else {
        return schema.clone();
    };
    if depth > MAX_SCHEMA_DEPTH {
        return schema.clone();
    }
    let mut out = Map::new();
    for (key, value) in map.entries() {
        if validation_only(key, value) {
            continue;
        }
        let value = match (key.as_str(), value) {
            ("items", _) => served_at(value, depth.saturating_add(1)),
            // `properties` maps names, not keywords: a property may be called anything.
            ("properties", Value::Object(properties)) => {
                let mut children = Map::new();
                for (name, child) in properties.entries() {
                    children.insert(name.clone(), served_at(child, depth.saturating_add(1)));
                }
                Value::Object(children)
            }
            _ => value.clone(),
        };
        out.insert(key.clone(), value);
    }
    Value::Object(out)
}

/// One tool as rmcp's `Tool` prints: `name`, `description`, `inputSchema`, then
/// `annotations` with the hints in rmcp's order.
fn announced(def: &ToolDef) -> Result<Value, ToolError> {
    let mut tool = ObjectBuilder::new()
        .field("name", def.name.as_str())
        .field("description", def.description.as_str())
        .field("inputSchema", served(&def.input_schema));
    if !def.annotations.is_null() {
        let Some(given) = def.annotations.as_object() else {
            return Err(internal(format!(
                "the annotations of {} are not an object",
                def.name
            )));
        };
        let mut hints = Map::new();
        if let Some(title) = given.get("title")
            && !title.is_null()
        {
            if !title.is_string() {
                return Err(internal(format!(
                    "the title of {} is not a string",
                    def.name
                )));
            }
            hints.insert("title", title.clone());
        }
        for key in [
            "readOnlyHint",
            "destructiveHint",
            "idempotentHint",
            "openWorldHint",
        ] {
            match given.get(key) {
                None | Some(Value::Null) => {}
                Some(Value::Bool(hint)) => {
                    hints.insert(key, *hint);
                }
                Some(_) => {
                    return Err(internal(format!(
                        "{key} of {} is not true or false",
                        def.name
                    )));
                }
            }
        }
        tool = tool.field("annotations", Value::Object(hints));
    }
    Ok(tool.build())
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

fn child_path(parent: &str, key: &str) -> String {
    if parent.is_empty() {
        return key.to_string();
    }
    let mut path = String::with_capacity(parent.len().saturating_add(key.len()).saturating_add(1));
    path.push_str(parent);
    path.push('.');
    path.push_str(key);
    path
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
    let f = number.as_f64();
    if f.fract() == 0.0 && f.abs() <= EXACT {
        Some(f as i64)
    } else {
        None
    }
}

/// The JSON text of `value` with the keys of every object sorted: equal values give the
/// same text.
pub fn canonical_json(value: &Value) -> String {
    let mut sorted = value.clone();
    sorted.sort_all_keys();
    exo_json::to_string(&sorted)
}

/// The first item of `items` that an earlier item equals.
fn first_repeat(items: &[Value]) -> Option<&Value> {
    let mut seen: Vec<String> = Vec::with_capacity(items.len());
    for item in items {
        seen.push(canonical_json(item));
    }
    let mut order: Vec<usize> = Vec::with_capacity(seen.len());
    for i in 0..seen.len() {
        order.push(i);
    }
    order.sort_by(|a, b| match (seen.get(*a), seen.get(*b)) {
        (Some(x), Some(y)) => match x.cmp(y) {
            std::cmp::Ordering::Equal => a.cmp(b),
            other => other,
        },
        _ => std::cmp::Ordering::Equal,
    });
    // Equal texts are now neighbours, in the order written. The reference reports the
    // first item, in the order written, that an earlier item equals.
    let mut best: Option<usize> = None;
    let mut i = 1usize;
    while i < order.len() {
        if let (Some(prev), Some(this)) = (order.get(i.saturating_sub(1)), order.get(i))
            && seen.get(*prev) == seen.get(*this)
        {
            let earlier = match best {
                Some(found) => found.min(*this),
                None => *this,
            };
            best = Some(earlier);
        }
        i = i.saturating_add(1);
    }
    match best {
        Some(index) => items.get(index),
        None => None,
    }
}
