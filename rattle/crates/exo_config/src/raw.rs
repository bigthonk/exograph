//! The tables of `exograph.toml` before validation: the reference's `RawConfig` and
//! what `serde` and `toml` 1.2 do to fill it, written out by hand. Unknown keys are
//! refused. The keys of a table are visited in the order of their bytes and the first
//! refusal is returned, so the message and its place are the reference's.

use std::collections::BTreeMap;

use crate::error::{Span, TomlError};
use crate::plain::check_item;
use crate::value::{Item, Table, Value, float_value};

/// The key `toml` gives a date or time when a table is wanted where it stands.
const DATETIME_KEY: &str = "$__toml_private_datetime";

#[derive(Debug, Default)]
pub struct RawConfig {
    pub schema: u32,
    pub principal: Option<String>,
    pub organisation: Option<String>,
    /// Whether `vault` is there. What it holds is only checked to be TOML values.
    pub vault: bool,
    pub max_text_bytes: Option<u64>,
    pub poll_seconds: Option<u64>,
    pub commit_seconds: Option<u64>,
    pub repo: Vec<RawRepo>,
    pub people: Option<BTreeMap<String, RawPerson>>,
    pub agents: BTreeMap<String, RawAgent>,
    pub legacy: BTreeMap<String, String>,
}

#[derive(Debug)]
pub struct RawRepo {
    pub url: String,
    pub refs: Option<Vec<String>>,
    pub id: Option<String>,
}

#[derive(Debug, Default)]
pub struct RawPerson {
    pub teams: Vec<String>,
}

#[derive(Debug, Default)]
pub struct RawAgent {
    pub kind: Option<String>,
    pub owner: Option<String>,
    pub teams: Option<Vec<String>>,
    pub ceiling: Option<Vec<String>>,
    pub model: Option<String>,
    pub harness: Option<String>,
}

type Read<T> = Result<T, TomlError>;

fn at(message: String, span: Span) -> TomlError {
    TomlError::custom(message, Some(span))
}

/// A float as `serde` prints it in a message: always with a decimal point.
fn float_text(value: f64) -> String {
    let text = format!("{value}");
    if value.is_finite() && !text.contains('.') {
        return format!("{text}.0");
    }
    text
}

/// What `serde` calls the value in `invalid type: ..., expected ...`, or the refusal
/// of a number no type holds.
fn unexpected(item: &Item) -> Read<String> {
    match &item.value {
        Value::String(text) => Ok(format!("string {text:?}")),
        Value::Integer(integer) => {
            if let Some(v) = integer.to_i64() {
                Ok(format!("integer `{v}`"))
            } else if let Some(v) = integer.to_u64() {
                Ok(format!("integer `{v}`"))
            } else if let Some(v) = integer.to_i128() {
                Ok(format!("integer `{v}` as i128"))
            } else if let Some(v) = integer.to_u128() {
                Ok(format!("integer `{v}` as u128"))
            } else {
                Err(at("integer number overflowed".to_string(), item.span))
            }
        }
        Value::Float(text) => match float_value(text) {
            Some(v) => Ok(format!("floating point `{}`", float_text(v))),
            None => Err(at(
                "floating-point number overflowed".to_string(),
                item.span,
            )),
        },
        Value::Boolean(v) => Ok(format!("boolean `{v}`")),
        Value::Datetime(_) => Ok("map".to_string()),
        Value::Array(_) => Ok("sequence".to_string()),
        Value::Table(_) => Ok("map".to_string()),
    }
}

fn invalid_type(item: &Item, expected: &str) -> TomlError {
    match unexpected(item) {
        Ok(found) => at(
            format!("invalid type: {found}, expected {expected}"),
            item.span,
        ),
        Err(e) => e,
    }
}

fn unknown_field(key: &str, span: Span, fields: &[&str]) -> TomlError {
    let mut message = format!("unknown field `{key}`, ");
    if fields.is_empty() {
        message.push_str("there are no fields");
    } else if fields.len() == 1 {
        message.push_str(&format!("expected `{}`", fields[0]));
    } else if fields.len() == 2 {
        message.push_str(&format!("expected `{}` or `{}`", fields[0], fields[1]));
    } else {
        message.push_str("expected one of ");
        for (i, field) in fields.iter().enumerate() {
            if i != 0 {
                message.push_str(", ");
            }
            message.push_str(&format!("`{field}`"));
        }
    }
    at(message, span)
}

fn read_string(item: &Item) -> Read<String> {
    match &item.value {
        Value::String(text) => Ok(text.clone()),
        _ => Err(invalid_type(item, "a string")),
    }
}

/// An integer for an unsigned type whose largest value is `max`, called `name`.
fn read_unsigned(item: &Item, max: u64, name: &str) -> Read<u64> {
    let integer = match &item.value {
        Value::Integer(integer) => integer,
        _ => return Err(invalid_type(item, name)),
    };
    if let Some(v) = integer.to_i64() {
        return match u64::try_from(v) {
            Ok(u) => {
                if u <= max {
                    Ok(u)
                } else {
                    Err(at(
                        format!("invalid value: integer `{v}`, expected {name}"),
                        item.span,
                    ))
                }
            }
            Err(_) => Err(at(
                format!("invalid value: integer `{v}`, expected {name}"),
                item.span,
            )),
        };
    }
    if let Some(v) = integer.to_u64() {
        if v <= max {
            return Ok(v);
        }
        return Err(at(
            format!("invalid value: integer `{v}`, expected {name}"),
            item.span,
        ));
    }
    Err(invalid_type(item, name))
}

fn read_u64(item: &Item) -> Read<u64> {
    read_unsigned(item, u64::MAX, "u64")
}

fn read_strings(item: &Item) -> Read<Vec<String>> {
    match &item.value {
        Value::Array(array) => {
            let mut out = Vec::with_capacity(array.items.len());
            for element in &array.items {
                out.push(read_string(element)?);
            }
            Ok(out)
        }
        _ => Err(invalid_type(item, "a sequence")),
    }
}

fn invalid_length(found: usize, expected: &str, span: Span) -> TomlError {
    at(
        format!("invalid length {found}, expected {expected}"),
        span,
    )
}

/// A struct of one optional `u64` key: `[index]`, `[fetch]`, `[hosted]`.
fn read_one_u64(item: &Item, name: &str, field: &'static str) -> Read<Option<u64>> {
    match &item.value {
        Value::Table(table) => {
            let mut value = None;
            for (key, entry) in &table.entries {
                if key == field {
                    value = Some(read_u64(&entry.item)?);
                } else {
                    return Err(unknown_field(key, entry.key_span, &[field]));
                }
            }
            Ok(value)
        }
        // A struct may be written as an array of its fields in order.
        Value::Array(array) => match array.items.first() {
            Some(element) => Ok(Some(read_u64(element)?)),
            None => Err(invalid_length(
                0,
                &format!("struct {name} with 1 element"),
                item.span,
            )),
        },
        Value::Datetime(_) => Err(unknown_field(DATETIME_KEY, item.span, &[field])),
        _ => Err(invalid_type(item, &format!("struct {name}"))),
    }
}

const REPO_FIELDS: [&str; 3] = ["url", "refs", "id"];

fn read_repo(item: &Item) -> Read<RawRepo> {
    match &item.value {
        Value::Table(table) => {
            let mut url = None;
            let mut refs = None;
            let mut id = None;
            for (key, entry) in &table.entries {
                match key.as_str() {
                    "url" => url = Some(read_string(&entry.item)?),
                    "refs" => refs = Some(read_strings(&entry.item)?),
                    "id" => id = Some(read_string(&entry.item)?),
                    _ => return Err(unknown_field(key, entry.key_span, &REPO_FIELDS)),
                }
            }
            match url {
                Some(url) => Ok(RawRepo { url, refs, id }),
                None => Err(at("missing field `url`".to_string(), item.span)),
            }
        }
        Value::Array(array) => {
            const EXPECTED: &str = "struct RawRepo with 3 elements";
            let items = &array.items;
            let url = match items.first() {
                Some(element) => read_string(element)?,
                None => return Err(invalid_length(0, EXPECTED, item.span)),
            };
            let refs = match items.get(1) {
                Some(element) => read_strings(element)?,
                None => return Err(invalid_length(1, EXPECTED, item.span)),
            };
            let id = match items.get(2) {
                Some(element) => read_string(element)?,
                None => return Err(invalid_length(2, EXPECTED, item.span)),
            };
            Ok(RawRepo {
                url,
                refs: Some(refs),
                id: Some(id),
            })
        }
        Value::Datetime(_) => Err(unknown_field(DATETIME_KEY, item.span, &REPO_FIELDS)),
        _ => Err(invalid_type(item, "struct RawRepo")),
    }
}

fn read_person(item: &Item) -> Read<RawPerson> {
    match &item.value {
        Value::Table(table) => {
            let mut teams = Vec::new();
            for (key, entry) in &table.entries {
                if key == "teams" {
                    teams = read_strings(&entry.item)?;
                } else {
                    return Err(unknown_field(key, entry.key_span, &["teams"]));
                }
            }
            Ok(RawPerson { teams })
        }
        // `teams` has a default, so the array may be empty.
        Value::Array(array) => match array.items.first() {
            Some(element) => Ok(RawPerson {
                teams: read_strings(element)?,
            }),
            None => Ok(RawPerson::default()),
        },
        Value::Datetime(_) => Err(unknown_field(DATETIME_KEY, item.span, &["teams"])),
        _ => Err(invalid_type(item, "struct RawPerson")),
    }
}

const AGENT_FIELDS: [&str; 6] = ["kind", "owner", "teams", "ceiling", "model", "harness"];

fn read_agent(item: &Item) -> Read<RawAgent> {
    let mut agent = RawAgent::default();
    match &item.value {
        Value::Table(table) => {
            for (key, entry) in &table.entries {
                match key.as_str() {
                    "kind" => agent.kind = Some(read_string(&entry.item)?),
                    "owner" => agent.owner = Some(read_string(&entry.item)?),
                    "teams" => agent.teams = Some(read_strings(&entry.item)?),
                    "ceiling" => agent.ceiling = Some(read_strings(&entry.item)?),
                    "model" => agent.model = Some(read_string(&entry.item)?),
                    "harness" => agent.harness = Some(read_string(&entry.item)?),
                    _ => return Err(unknown_field(key, entry.key_span, &AGENT_FIELDS)),
                }
            }
            Ok(agent)
        }
        Value::Array(array) => {
            const EXPECTED: &str = "struct RawAgent with 6 elements";
            let items = &array.items;
            if items.len() < AGENT_FIELDS.len() {
                // The elements that are there are read first, in order.
                for (i, element) in items.iter().enumerate() {
                    if i == 2 || i == 3 {
                        read_strings(element)?;
                    } else {
                        read_string(element)?;
                    }
                }
                return Err(invalid_length(items.len(), EXPECTED, item.span));
            }
            agent.kind = Some(read_string(&items[0])?);
            agent.owner = Some(read_string(&items[1])?);
            agent.teams = Some(read_strings(&items[2])?);
            agent.ceiling = Some(read_strings(&items[3])?);
            agent.model = Some(read_string(&items[4])?);
            agent.harness = Some(read_string(&items[5])?);
            Ok(agent)
        }
        Value::Datetime(_) => Err(unknown_field(DATETIME_KEY, item.span, &AGENT_FIELDS)),
        _ => Err(invalid_type(item, "struct RawAgent")),
    }
}

/// A date where a map of `what` is wanted is a map of one key whose value is the
/// date as a string, which no struct can be read from.
fn datetime_in_map(item: &Item, text: String, what: &str) -> TomlError {
    at(
        format!("invalid type: string {text:?}, expected struct {what}"),
        item.span,
    )
}

fn read_people(item: &Item) -> Read<BTreeMap<String, RawPerson>> {
    match &item.value {
        Value::Table(table) => {
            let mut out = BTreeMap::new();
            for (key, entry) in &table.entries {
                out.insert(key.clone(), read_person(&entry.item)?);
            }
            Ok(out)
        }
        Value::Datetime(d) => Err(datetime_in_map(item, d.to_string(), "RawPerson")),
        _ => Err(invalid_type(item, "a map")),
    }
}

fn read_agents(item: &Item) -> Read<BTreeMap<String, RawAgent>> {
    match &item.value {
        Value::Table(table) => {
            let mut out = BTreeMap::new();
            for (key, entry) in &table.entries {
                out.insert(key.clone(), read_agent(&entry.item)?);
            }
            Ok(out)
        }
        Value::Datetime(d) => Err(datetime_in_map(item, d.to_string(), "RawAgent")),
        _ => Err(invalid_type(item, "a map")),
    }
}

fn read_legacy(item: &Item) -> Read<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    match &item.value {
        Value::Table(table) => {
            for (key, entry) in &table.entries {
                out.insert(key.clone(), read_string(&entry.item)?);
            }
            Ok(out)
        }
        // The one key and its string are taken; the kind is refused later, by name.
        Value::Datetime(d) => {
            out.insert(DATETIME_KEY.to_string(), d.to_string());
            Ok(out)
        }
        _ => Err(invalid_type(item, "a map")),
    }
}

fn read_repos(item: &Item) -> Read<Vec<RawRepo>> {
    match &item.value {
        Value::Array(array) => {
            let mut out = Vec::with_capacity(array.items.len());
            for element in &array.items {
                out.push(read_repo(element)?);
            }
            Ok(out)
        }
        _ => Err(invalid_type(item, "a sequence")),
    }
}

const ROOT_FIELDS: [&str; 11] = [
    "schema",
    "principal",
    "organisation",
    "vault",
    "index",
    "fetch",
    "hosted",
    "repo",
    "people",
    "agents",
    "legacy",
];

/// Reads the root table of a document.
pub fn read_config(root: &Table) -> Read<RawConfig> {
    let mut raw = RawConfig::default();
    let mut schema = None;
    for (key, entry) in &root.entries {
        let item = &entry.item;
        match key.as_str() {
            "schema" => schema = Some(read_unsigned(item, u64::from(u32::MAX), "u32")?),
            "principal" => raw.principal = Some(read_string(item)?),
            "organisation" => raw.organisation = Some(read_string(item)?),
            "vault" => {
                check_item(item)?;
                raw.vault = true;
            }
            "index" => raw.max_text_bytes = read_one_u64(item, "RawIndex", "max_text_bytes")?,
            "fetch" => raw.poll_seconds = read_one_u64(item, "RawFetch", "poll_seconds")?,
            "hosted" => raw.commit_seconds = read_one_u64(item, "RawHosted", "commit_seconds")?,
            "repo" => raw.repo = read_repos(item)?,
            "people" => raw.people = Some(read_people(item)?),
            "agents" => raw.agents = read_agents(item)?,
            "legacy" => raw.legacy = read_legacy(item)?,
            _ => return Err(unknown_field(key, entry.key_span, &ROOT_FIELDS)),
        }
    }
    match schema {
        Some(schema) => match u32::try_from(schema) {
            Ok(schema) => {
                raw.schema = schema;
                Ok(raw)
            }
            Err(_) => Err(at("missing field `schema`".to_string(), Span::default())),
        },
        None => Err(at("missing field `schema`".to_string(), Span::default())),
    }
}
