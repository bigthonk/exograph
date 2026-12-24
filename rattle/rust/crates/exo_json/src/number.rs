//! A JSON number: an exact integer where one fits, else a finite `f64`.

use std::fmt;

/// Invariants: `Neg` holds only values below zero, and `Float` only finite ones.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Repr {
    Pos(u64),
    Neg(i64),
    Float(f64),
}

/// A JSON number. Integers from `i64::MIN` to `u64::MAX` are kept exactly; anything else
/// is a finite `f64`. As in `serde_json`, an integer and a float never compare equal, so
/// `1` and `1.0` are different numbers.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Number {
    repr: Repr,
}

impl Number {
    /// A float as a number, or `None` for a NaN or an infinity, which JSON can't write.
    pub fn from_f64(value: f64) -> Option<Number> {
        if value.is_finite() {
            Some(Number {
                repr: Repr::Float(value),
            })
        } else {
            None
        }
    }

    /// The parser's integer: a magnitude and a sign. `None` if it doesn't fit an `i64` or
    /// a `u64`. `-0` is the float `-0.0`, as in `serde_json`.
    pub(crate) fn from_parts(negative: bool, magnitude: u64) -> Option<Number> {
        if !negative {
            return Some(Number {
                repr: Repr::Pos(magnitude),
            });
        }
        if magnitude == 0 {
            return Some(Number {
                repr: Repr::Float(-0.0),
            });
        }
        0i64.checked_sub_unsigned(magnitude).map(|value| Number {
            repr: Repr::Neg(value),
        })
    }

    /// Whether this is an integer that fits an `i64`.
    pub fn is_i64(&self) -> bool {
        self.as_i64().is_some()
    }

    /// Whether this is an integer that fits a `u64`.
    pub fn is_u64(&self) -> bool {
        self.as_u64().is_some()
    }

    /// Whether this is a float, which is any number written with a fraction or an
    /// exponent, or too large for the integer types.
    pub fn is_f64(&self) -> bool {
        match self.repr {
            Repr::Float(_) => true,
            Repr::Pos(_) | Repr::Neg(_) => false,
        }
    }

    /// The integer, if it is one and fits. A float is never converted, not even `2.0`.
    pub fn as_i64(&self) -> Option<i64> {
        match self.repr {
            Repr::Pos(value) => i64::try_from(value).ok(),
            Repr::Neg(value) => Some(value),
            Repr::Float(_) => None,
        }
    }

    /// The integer, if it is one and isn't negative.
    pub fn as_u64(&self) -> Option<u64> {
        match self.repr {
            Repr::Pos(value) => Some(value),
            Repr::Neg(_) | Repr::Float(_) => None,
        }
    }

    /// The number as a float. An integer above 2^53 is rounded to the nearest one.
    pub fn as_f64(&self) -> f64 {
        match self.repr {
            Repr::Pos(value) => value as f64,
            Repr::Neg(value) => value as f64,
            Repr::Float(value) => value,
        }
    }

    /// Appends the number as JSON text.
    pub(crate) fn write(&self, out: &mut String) {
        match self.repr {
            Repr::Pos(value) => crate::print::write_u64(out, value),
            Repr::Neg(value) => {
                out.push('-');
                crate::print::write_u64(out, value.unsigned_abs());
            }
            Repr::Float(value) => crate::print::write_f64(out, value),
        }
    }
}

impl fmt::Display for Number {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut text = String::new();
        self.write(&mut text);
        f.write_str(&text)
    }
}

impl From<u64> for Number {
    fn from(value: u64) -> Number {
        Number {
            repr: Repr::Pos(value),
        }
    }
}

impl From<i64> for Number {
    fn from(value: i64) -> Number {
        match u64::try_from(value) {
            Ok(positive) => Number {
                repr: Repr::Pos(positive),
            },
            Err(_) => Number {
                repr: Repr::Neg(value),
            },
        }
    }
}

impl From<u32> for Number {
    fn from(value: u32) -> Number {
        Number::from(u64::from(value))
    }
}

impl From<i32> for Number {
    fn from(value: i32) -> Number {
        Number::from(i64::from(value))
    }
}

impl From<usize> for Number {
    fn from(value: usize) -> Number {
        // A usize is at most 64 bits on every target Rattle has.
        Number {
            repr: Repr::Pos(value as u64),
        }
    }
}
