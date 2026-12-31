//! Printing, byte for byte as `serde_json` does: compact, or pretty with two spaces.
//! The printer keeps its own stack, so a deep value never uses the call stack.

use crate::value::Value;

/// Compact JSON, with no whitespace.
pub fn to_string(value: &Value) -> String {
    let mut out = String::new();
    write_value(&mut out, value, false);
    out
}

/// Compact JSON as bytes.
pub fn to_vec(value: &Value) -> Vec<u8> {
    to_string(value).into_bytes()
}

/// Pretty JSON: two spaces a level, `": "` after a key, no newline at the end. Empty
/// arrays and objects print as `[]` and `{}`.
pub fn to_string_pretty(value: &Value) -> String {
    let mut out = String::new();
    write_value(&mut out, value, true);
    out
}

/// Appends compact JSON to `out`.
pub fn write_compact(out: &mut String, value: &Value) {
    write_value(out, value, false);
}

/// Appends pretty JSON to `out`.
pub fn write_pretty(out: &mut String, value: &Value) {
    write_value(out, value, true);
}

/// A container being printed, and how many of its elements have been.
enum Frame<'a> {
    Array(&'a [Value], usize),
    Object(&'a [(String, Value)], usize),
}

/// The next thing to print in a container.
struct Step<'a> {
    first: bool,
    key: Option<&'a str>,
    value: &'a Value,
}

impl<'a> Frame<'a> {
    fn next(&mut self) -> Option<Step<'a>> {
        match self {
            Frame::Array(items, done) => {
                let all: &'a [Value] = items;
                let value = all.get(*done)?;
                let first = *done == 0;
                *done += 1;
                Some(Step {
                    first,
                    key: None,
                    value,
                })
            }
            Frame::Object(entries, done) => {
                let all: &'a [(String, Value)] = entries;
                let (key, value) = all.get(*done)?;
                let first = *done == 0;
                *done += 1;
                Some(Step {
                    first,
                    key: Some(key.as_str()),
                    value,
                })
            }
        }
    }

    fn closer(&self) -> char {
        match self {
            Frame::Array(_, _) => ']',
            Frame::Object(_, _) => '}',
        }
    }
}

fn write_value(out: &mut String, root: &Value, pretty: bool) {
    let mut stack: Vec<Frame> = Vec::new();
    let mut pending: Option<&Value> = Some(root);
    loop {
        if let Some(value) = pending.take()
            && let Some(frame) = write_start(out, value)
        {
            stack.push(frame);
        }
        let depth = stack.len();
        let step = match stack.last_mut() {
            Some(frame) => frame.next(),
            None => return,
        };
        match step {
            Some(step) => {
                if !step.first {
                    out.push(',');
                }
                write_break(out, pretty, depth);
                if let Some(key) = step.key {
                    write_escaped(out, key);
                    out.push(':');
                    if pretty {
                        out.push(' ');
                    }
                }
                pending = Some(step.value);
            }
            None => {
                if let Some(frame) = stack.pop() {
                    write_break(out, pretty, stack.len());
                    out.push(frame.closer());
                }
            }
        }
    }
}

/// Prints a scalar or an empty container whole. For any other container prints its
/// opening bracket and returns the frame to walk.
fn write_start<'a>(out: &mut String, value: &'a Value) -> Option<Frame<'a>> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Number(number) => number.write(out),
        Value::String(text) => write_escaped(out, text),
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
            } else {
                out.push('[');
                return Some(Frame::Array(items.as_slice(), 0));
            }
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
            } else {
                out.push('{');
                return Some(Frame::Object(map.entries(), 0));
            }
        }
    }
    None
}

/// In pretty output, a newline and `depth` levels of indentation.
fn write_break(out: &mut String, pretty: bool, depth: usize) {
    if !pretty {
        return;
    }
    out.push('\n');
    for _ in 0..depth {
        out.push_str("  ");
    }
}

/// Appends `text` as a JSON string, quotes included. Escapes `"`, `\` and the bytes below
/// 0x20 (as `\b`, `\t`, `\n`, `\f`, `\r` or `\u00xx` in lower case) and nothing else.
pub fn write_escaped(out: &mut String, text: &str) {
    out.push('"');
    for character in text.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\u{c}' => out.push_str("\\f"),
            '\r' => out.push_str("\\r"),
            '\u{0}'..='\u{1f}' => {
                let code = character as u32;
                out.push_str("\\u00");
                out.push(hex_digit(code >> 4));
                out.push(hex_digit(code & 0xF));
            }
            _ => out.push(character),
        }
    }
    out.push('"');
}

fn hex_digit(nibble: u32) -> char {
    char::from_digit(nibble & 0xF, 16).unwrap_or('0')
}

/// Appends an integer in decimal.
pub(crate) fn write_u64(out: &mut String, value: u64) {
    let mut digits = [0u8; 20];
    let mut count = 0;
    let mut rest = value;
    for slot in digits.iter_mut() {
        *slot = b'0' + (rest % 10) as u8;
        count += 1;
        rest /= 10;
        if rest == 0 {
            break;
        }
    }
    for digit in digits.iter().take(count).rev() {
        out.push(char::from(*digit));
    }
}

/// Appends a finite float as `serde_json` prints it: the shortest digits that read back
/// as the same float, laid out as Ryu does. A value from 1e-5 up to but not including
/// 1e16 is written in full with at least one digit after the point (`1.0`, `0.00001`,
/// `1234567890123456.0`), and any other with a signed exponent (`1e+16`, `1.5e-7`).
pub(crate) fn write_f64(out: &mut String, value: f64) {
    if !value.is_finite() {
        // A `Number` never holds one; this is what serde_json prints for them.
        out.push_str("null");
        return;
    }
    // `{:e}` gives the shortest digits that round-trip, as `d.ddde-x`.
    let text = format!("{:e}", value);
    let (mantissa, exponent_text) = match text.split_once('e') {
        Some(parts) => parts,
        None => (text.as_str(), "0"),
    };
    let exponent: i64 = exponent_text.parse::<i64>().unwrap_or_default();
    let mut digits = String::new();
    for character in mantissa.chars() {
        if character.is_ascii_digit() {
            digits.push(character);
        }
    }
    if value.is_sign_negative() {
        out.push('-');
    }
    match even_neighbour(value, &digits, exponent) {
        Some(even) => write_decimal(out, &even, exponent),
        None => write_decimal(out, &digits, exponent),
    }
}

/// Ryu's choice where it differs from the formatter's. When `value` lies exactly half way
/// between two digit strings of the shortest length, Ryu takes the one whose last digit
/// is even, and Rust's formatter the upper one (`0.3` for 0.25 at one digit, say). This
/// returns the even one if `digits` is the odd one of such a pair, and both read back as
/// `value`.
fn even_neighbour(value: f64, digits: &str, exponent: i64) -> Option<String> {
    let shown = digits.parse::<u64>().ok()?;
    if shown % 2 == 0 {
        return None;
    }
    // `value` is about `shown` × 10^scale.
    let scale = exponent.checked_sub(digits.len() as i64)?.checked_add(1)?;
    let twice = shown.checked_mul(2)?;
    let even = if is_half(value, twice.checked_sub(1)?, scale) {
        shown.checked_sub(1)?
    } else if is_half(value, twice.checked_add(1)?, scale) {
        shown.checked_add(1)?
    } else {
        return None;
    };
    let mut text = String::new();
    write_u64(&mut text, even);
    if text.len() != digits.len() || even % 10 == 0 {
        return None;
    }
    let reads_back = format!("{}e{}", text, scale).parse::<f64>().ok()?;
    if reads_back == value.abs() {
        Some(text)
    } else {
        None
    }
}

/// Whether |`value`| is exactly `odd` × 10^`scale` / 2, for an odd `odd`.
fn is_half(value: f64, odd: u64, scale: i64) -> bool {
    // |value| = mantissa × 2^power, exactly.
    let bits = value.to_bits();
    let fraction = bits & ((1u64 << 52) - 1);
    let biased = ((bits >> 52) & 0x7FF) as i64;
    let (mantissa, power) = if biased == 0 {
        (fraction, -1074)
    } else {
        (fraction | (1u64 << 52), biased - 1075)
    };
    if mantissa == 0 {
        return false;
    }
    let zeros = mantissa.trailing_zeros();
    let odd_mantissa = mantissa >> zeros;
    // odd_mantissa × 2^(power + zeros + 1) = odd × 5^scale × 2^scale, both sides odd
    // times a power of two, so the powers of two agree and so do the odd parts.
    if power + i64::from(zeros) + 1 != scale {
        return false;
    }
    let (mut small, large) = if scale >= 0 {
        (odd, odd_mantissa)
    } else {
        (odd_mantissa, odd)
    };
    let mut fives = scale.unsigned_abs();
    while fives > 0 {
        small = match small.checked_mul(5) {
            Some(product) => product,
            None => return false,
        };
        if small > large {
            return false;
        }
        fives -= 1;
    }
    small == large
}

/// Lays out `digits` (d1 d2 .. dn, standing for d1.d2..dn × 10^exponent) as Ryu does.
fn write_decimal(out: &mut String, digits: &str, exponent: i64) {
    let count = digits.len() as i64;
    // The decimal point sits after the first `point` digits.
    let point = match exponent.checked_add(1) {
        Some(point) => point,
        None => exponent,
    };
    if point >= count && point <= 16 {
        // 1234e7 -> 12340000000.0
        out.push_str(digits);
        for _ in count..point {
            out.push('0');
        }
        out.push_str(".0");
    } else if point > 0 && point <= 16 {
        // 1234e-2 -> 12.34
        write_with_point(out, digits, point);
    } else if point > -5 && point <= 0 {
        // 1234e-6 -> 0.001234
        out.push_str("0.");
        for _ in point..0 {
            out.push('0');
        }
        out.push_str(digits);
    } else {
        // 1e+30, 1.234e+33, 1.5e-7
        write_with_point(out, digits, 1);
        out.push('e');
        out.push(if exponent < 0 { '-' } else { '+' });
        write_u64(out, exponent.unsigned_abs());
    }
}

/// Appends `digits` with a point after the first `point` of them, if any follow it.
fn write_with_point(out: &mut String, digits: &str, point: i64) {
    for (index, character) in digits.chars().enumerate() {
        if index as i64 == point {
            out.push('.');
        }
        out.push(character);
    }
}
