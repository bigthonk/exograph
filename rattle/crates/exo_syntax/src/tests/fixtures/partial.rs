//! Code that is Rust, or once was, which the reference's grammar reads with an error:
//! the parse is `partial`, and the rows are what the grammar recovered.

use std::fs;
use std::io;

pub struct Rustc;

impl Rustc {
    pub fn version(&self) -> io::Result<u32> {
        Ok(1)
    }
}

/// `try!` from before the `?` operator.
pub fn probe(rustc: &Rustc, dir: &str, bytes: &[u8]) -> io::Result<u32> {
    let version = try!(rustc.version());
    let meta = try!(fs::metadata(&dir));
    let text = try!(std::str::from_utf8(bytes).map_err(convert));
    try!(check(dir, version));
    if try!(size(&meta)) < 3 {
        return Ok(try!(text.parse()));
    }
    Ok(wrap(try!(rustc.version()), try!(fs::read(dir))))
}

unsafe extern "C" {
    /// A safe function of an unsafe block.
    #[link_name = "get-random-u64"]
    safe fn get_random_u64() -> u64;
    pub safe fn other(x: u32) -> u32;
    safe static COUNTER: u32;
    unsafe fn raw(p: *const u8);
}

macro_rules! spaced {
    ($ name : ident , $ ty : ty) => {
        handle!($name, $ty);
    };
}

macro_rules! dollar {
    ($($tokens:tt)*) => {
        $crate::inner!(@with [$] $($tokens)*)
    };
}

pub struct Ranged<const MIN: i8, const MAX: i8>;

pub type Hours = Ranged<-25, 25>;

pub fn mapping(width: usize) -> Vec::<usize> {
    let result = Vec::new();
    grow(result, width)
}

pub fn escapes() -> &'static str {
    describe("\u{4_e}")
}
