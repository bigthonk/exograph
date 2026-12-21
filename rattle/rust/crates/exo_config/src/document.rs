//! Events to tables, as `toml` 1.2 builds them: which headers and dotted keys may add
//! to which tables, and what is a duplicate. Keys and values are decoded here, in the
//! order they are written, and the first error ends the work.

use crate::error::{Span, TomlError};
use crate::events::{DEPTH_LIMIT, Event, EventKind, parse_events};
use crate::lexer::lex;
use crate::scalar::decode_scalar;
use crate::strings::decode_key;
use crate::value::{Array, Entry, Integer, Item, Table, Value};

/// A key with its place.
#[derive(Clone, Debug)]
struct Key {
    text: String,
    span: Span,
}

struct Header {
    path: Vec<Key>,
    key: Option<Key>,
    span: Span,
    is_array: bool,
}

fn duplicate(key: &Key) -> TomlError {
    TomlError::parse("duplicate key", None, key.span)
}

fn cannot_extend(type_str: &str, key: &Key) -> TomlError {
    TomlError::parse(
        &format!("cannot extend value of type {type_str} with a dotted key"),
        None,
        key.span,
    )
}

fn new_implicit(dotted: bool, inline: bool, key: &Key) -> Entry {
    Entry {
        key_span: key.span,
        item: Item {
            span: key.span,
            value: Value::Table(Table {
                entries: Default::default(),
                implicit: true,
                dotted,
                inline,
            }),
        },
    }
}

/// The table `path` leads to from `table`, made on the way where it is missing. For
/// headers and the key-value lines of a document.
fn descend_path<'t>(mut table: &'t mut Table, path: &[Key], dotted: bool) -> Result<&'t mut Table, TomlError> {
    for key in path {
        if !table.entries.contains_key(&key.text) {
            table
                .entries
                .insert(key.text.clone(), new_implicit(dotted, false, key));
        }
        let entry = match table.entries.get_mut(&key.text) {
            Some(entry) => entry,
            None => return Err(duplicate(key)),
        };
        table = match &mut entry.item.value {
            Value::Array(array) => {
                if !array.of_tables {
                    return Err(cannot_extend("array", key));
                }
                match array.items.last_mut() {
                    Some(last) => match &mut last.value {
                        Value::Table(child) => child,
                        other => return Err(cannot_extend(other.type_str(), key)),
                    },
                    None => return Err(cannot_extend("array", key)),
                }
            }
            Value::Table(child) => {
                if child.inline {
                    return Err(cannot_extend("inline table", key));
                }
                if dotted && child.implicit {
                    child.dotted = true;
                }
                if dotted && !child.implicit {
                    return Err(duplicate(key));
                }
                child
            }
            other => return Err(cannot_extend(other.type_str(), key)),
        };
    }
    Ok(table)
}

/// The same inside an inline table.
fn descend_inline<'t>(mut table: &'t mut Table, path: &[Key]) -> Result<&'t mut Table, TomlError> {
    for key in path {
        if !table.entries.contains_key(&key.text) {
            table
                .entries
                .insert(key.text.clone(), new_implicit(true, true, key));
        }
        let entry = match table.entries.get_mut(&key.text) {
            Some(entry) => entry,
            None => return Err(duplicate(key)),
        };
        table = match &mut entry.item.value {
            Value::Table(child) => {
                if !child.implicit {
                    return Err(duplicate(key));
                }
                child
            }
            other => return Err(cannot_extend(other.type_str(), key)),
        };
    }
    Ok(table)
}

struct Builder<'a> {
    input: &'a str,
    events: &'a [Event],
    at: usize,
    root: Table,
    current_table: Table,
    current_header: Option<Header>,
}

impl<'a> Builder<'a> {
    fn next(&mut self) -> Option<Event> {
        match self.events.get(self.at) {
            Some(event) => {
                self.at += 1;
                Some(*event)
            }
            None => None,
        }
    }

    fn kind_ahead(&self, ahead: usize) -> Option<EventKind> {
        match self.events.get(self.at.saturating_add(ahead)) {
            Some(event) => Some(event.kind),
            None => None,
        }
    }

    fn raw(&self, span: Span) -> &'a str {
        match self.input.get(span.start..span.end) {
            Some(text) => text,
            None => "",
        }
    }

    fn more_key(&self) -> bool {
        let first = self.kind_ahead(0);
        first == Some(EventKind::KeySep)
            || (first == Some(EventKind::Whitespace)
                && self.kind_ahead(1) == Some(EventKind::KeySep))
    }

    fn close_key(&self, current: &mut Option<Event>, path: &mut Vec<Key>, last: &mut Option<Key>) -> Result<(), TomlError> {
        let event = match current.take() {
            Some(event) => event,
            None => return Ok(()),
        };
        let text = decode_key(self.raw(event.span), event.encoding, event.span.start)?;
        let key = Key {
            text,
            span: event.span,
        };
        if let Some(previous) = last.replace(key) {
            path.push(previous);
        }
        Ok(())
    }

    /// The key that starts with `first`: the keys before its last dot, and the last.
    fn on_key(&mut self, first: Event) -> Result<(Vec<Key>, Key), TomlError> {
        let mut path = Vec::new();
        let mut last: Option<Key> = None;
        let mut current = Some(first);
        if self.more_key() {
            while let Some(event) = self.next() {
                match event.kind {
                    EventKind::SimpleKey => {
                        current = Some(event);
                        if !self.more_key() {
                            break;
                        }
                    }
                    EventKind::KeySep => self.close_key(&mut current, &mut path, &mut last)?,
                    _ => {}
                }
            }
        }
        self.close_key(&mut current, &mut path, &mut last)?;
        if path.len() >= DEPTH_LIMIT as usize {
            return Err(TomlError::custom("recursion limit".to_string(), None));
        }
        match last {
            Some(key) => Ok((path, key)),
            // `current` held `first`, so one key was closed.
            None => Err(TomlError::custom("recursion limit".to_string(), None)),
        }
    }

    fn on_table(&mut self, open: Event) -> Result<Header, TomlError> {
        let mut path = Vec::new();
        let mut key = None;
        let mut span = open.span;
        while let Some(event) = self.next() {
            match event.kind {
                EventKind::ArrayTableClose | EventKind::StdTableClose => {
                    span = span.append(event.span);
                    break;
                }
                EventKind::SimpleKey => {
                    let (p, k) = self.on_key(event)?;
                    path = p;
                    key = Some(k);
                }
                _ => {}
            }
        }
        Ok(Header {
            path,
            key,
            span,
            is_array: open.kind == EventKind::ArrayTableOpen,
        })
    }

    fn finish_table(&mut self) -> Result<(), TomlError> {
        let previous = std::mem::take(&mut self.current_table);
        let header = match self.current_header.take() {
            Some(header) => header,
            None => {
                self.root = previous;
                return Ok(());
            }
        };
        let key = match header.key {
            Some(key) => key,
            None => return Ok(()),
        };
        let item = Item {
            span: header.span,
            value: Value::Table(previous),
        };
        let parent = descend_path(&mut self.root, &header.path, false)?;
        if header.is_array {
            if !parent.entries.contains_key(&key.text) {
                parent.entries.insert(
                    key.text.clone(),
                    Entry {
                        key_span: key.span,
                        item: Item {
                            span: header.span,
                            value: Value::Array(Array {
                                items: Vec::new(),
                                of_tables: true,
                            }),
                        },
                    },
                );
            }
            match parent.entries.get_mut(&key.text) {
                Some(entry) => match &mut entry.item.value {
                    Value::Array(array) => {
                        if !array.of_tables {
                            return Err(duplicate(&key));
                        }
                        array.items.push(item);
                    }
                    _ => return Err(duplicate(&key)),
                },
                None => return Err(duplicate(&key)),
            }
        } else {
            parent.entries.insert(
                key.text,
                Entry {
                    key_span: key.span,
                    item,
                },
            );
        }
        Ok(())
    }

    fn start_table(&mut self, header: Header) -> Result<(), TomlError> {
        if !header.is_array {
            let parent = descend_path(&mut self.root, &header.path, false)?;
            if let Some(key) = &header.key {
                if let Some(old) = parent.entries.remove(&key.text) {
                    match old.item.value {
                        Value::Table(table) => {
                            if table.implicit && !table.dotted {
                                self.current_table = table;
                            } else {
                                return Err(duplicate(key));
                            }
                        }
                        _ => return Err(duplicate(key)),
                    }
                }
            }
        }
        self.current_table.implicit = false;
        self.current_table.dotted = false;
        self.current_header = Some(header);
        Ok(())
    }

    fn capture_key_value(&mut self, path: &[Key], key: Key, item: Item) -> Result<(), TomlError> {
        let dotted = !path.is_empty();
        let parent = descend_path(&mut self.current_table, path, dotted)?;
        if dotted && !parent.implicit {
            return Err(duplicate(&key));
        }
        if parent.entries.contains_key(&key.text) {
            return Err(duplicate(&key));
        }
        parent.entries.insert(
            key.text,
            Entry {
                key_span: key.span,
                item,
            },
        );
        Ok(())
    }

    fn on_scalar(&self, event: Event) -> Result<Item, TomlError> {
        let value = decode_scalar(self.raw(event.span), event.encoding, event.span.start)?;
        Ok(Item {
            span: event.span,
            value,
        })
    }

    /// The value the next event starts. `depth` counts the arrays and inline tables
    /// it is inside; the grammar has already refused more than [`DEPTH_LIMIT`].
    fn value(&mut self, depth: u32) -> Result<Item, TomlError> {
        if let Some(event) = self.next() {
            match event.kind {
                EventKind::InlineTableOpen => return self.on_inline_table(event, depth),
                EventKind::ArrayOpen => return self.on_array(event, depth),
                EventKind::Scalar => return self.on_scalar(event),
                _ => {}
            }
        }
        Ok(Item {
            span: Span::default(),
            value: Value::Integer(Integer {
                digits: String::new(),
                radix: 10,
            }),
        })
    }

    fn on_array(&mut self, open: Event, depth: u32) -> Result<Item, TomlError> {
        if depth > DEPTH_LIMIT {
            return Err(TomlError::custom("recursion limit".to_string(), None));
        }
        let mut result = Array::default();
        let mut close_span = open.span;
        let mut current: Option<Item> = None;
        while let Some(event) = self.next() {
            close_span = event.span;
            match event.kind {
                EventKind::InlineTableOpen => {
                    current = Some(self.on_inline_table(event, depth + 1)?);
                }
                EventKind::ArrayOpen => current = Some(self.on_array(event, depth + 1)?),
                EventKind::Scalar => current = Some(self.on_scalar(event)?),
                EventKind::ValueSep => {
                    if let Some(item) = current.take() {
                        result.items.push(item);
                    }
                }
                EventKind::Whitespace | EventKind::Comment | EventKind::Newline => {}
                EventKind::ArrayClose => {
                    if let Some(item) = current.take() {
                        result.items.push(item);
                    }
                    break;
                }
                _ => break,
            }
        }
        Ok(Item {
            span: Span::new(open.span.start, close_span.end),
            value: Value::Array(result),
        })
    }

    fn on_inline_table(&mut self, open: Event, depth: u32) -> Result<Item, TomlError> {
        if depth > DEPTH_LIMIT {
            return Err(TomlError::custom("recursion limit".to_string(), None));
        }
        let mut result = Table {
            entries: Default::default(),
            implicit: false,
            dotted: false,
            inline: true,
        };
        let mut close_span = open.span;
        let mut current_key: Option<(Vec<Key>, Key)> = None;
        let mut current_value: Option<Item> = None;
        while let Some(event) = self.next() {
            close_span = event.span;
            match event.kind {
                EventKind::SimpleKey => current_key = Some(self.on_key(event)?),
                EventKind::KeyValSep => {}
                EventKind::InlineTableOpen => {
                    current_value = Some(self.on_inline_table(event, depth + 1)?);
                }
                EventKind::ArrayOpen => current_value = Some(self.on_array(event, depth + 1)?),
                EventKind::Scalar => current_value = Some(self.on_scalar(event)?),
                EventKind::ValueSep | EventKind::InlineTableClose => {
                    let key = current_key.take();
                    let value = current_value.take();
                    if let (Some((path, key)), Some(item)) = (key, value) {
                        let table = descend_inline(&mut result, &path)?;
                        if table.dotted == path.is_empty() {
                            return Err(duplicate(&key));
                        }
                        if table.entries.contains_key(&key.text) {
                            return Err(duplicate(&key));
                        }
                        table.entries.insert(
                            key.text,
                            Entry {
                                key_span: key.span,
                                item,
                            },
                        );
                    }
                    if event.kind == EventKind::InlineTableClose {
                        break;
                    }
                }
                EventKind::Whitespace | EventKind::Comment | EventKind::Newline => {}
                _ => break,
            }
        }
        Ok(Item {
            span: Span::new(open.span.start, close_span.end),
            value: Value::Table(result),
        })
    }

    fn document(&mut self) -> Result<(), TomlError> {
        while let Some(event) = self.next() {
            match event.kind {
                EventKind::StdTableOpen | EventKind::ArrayTableOpen => {
                    self.finish_table()?;
                    let header = self.on_table(event)?;
                    self.start_table(header)?;
                }
                EventKind::SimpleKey => {
                    let (path, key) = self.on_key(event)?;
                    if self.kind_ahead(0) == Some(EventKind::Whitespace) {
                        let _ = self.next();
                    }
                    match self.next() {
                        Some(sep) => {
                            if sep.kind != EventKind::KeyValSep {
                                break;
                            }
                        }
                        None => break,
                    }
                    if self.kind_ahead(0) == Some(EventKind::Whitespace) {
                        let _ = self.next();
                    }
                    let item = self.value(0)?;
                    self.capture_key_value(&path, key, item)?;
                }
                _ => {}
            }
        }
        self.finish_table()
    }
}

/// Reads a TOML document. The result is the root table; the error is the one `toml`
/// 1.2 reports for the same text, with the same place.
pub fn parse(input: &str) -> Result<Table, TomlError> {
    let tokens = lex(input);
    let events = parse_events(input, &tokens)?;
    let mut builder = Builder {
        input,
        events: &events,
        at: 0,
        root: Table::default(),
        current_table: Table::default(),
        current_header: None,
    };
    builder.document()?;
    Ok(builder.root)
}
