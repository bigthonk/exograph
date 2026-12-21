//! Shapes the reference's grammar reads in its own way, without an error.

pub struct Config;

impl Config {
    pub const DEFAULT: Config = Config;

    pub const fn encode(&self) -> u8 {
        0
    }
}

/// A block as the default of a constant parameter: its calls are calls.
pub struct Iso<const CONFIG: u8 = { Config::DEFAULT.encode() }>;

pub struct Sized2<const N: usize = { make(helper::size(), 2) }, const M: usize = 3>;

pub struct Header {
    pub signature: u32,
}

pub mod types {
    pub struct Local;
    impl Local {
        pub const SIGNATURE: u32 = 7;
    }
}

/// A block where the operand of a condition is due is that operand.
pub fn check(header: &Header, flags: u32) -> Option<u32> {
    if { header.signature } != types::Local::SIGNATURE {
        return None;
    }
    if flags != 0 && { flags } == types::Local::SIGNATURE {
        return Some(read(flags));
    }
    while { flags } > limit() {
        break;
    }
    match { flags } {
        0 => None,
        _ => Some(types::Local::SIGNATURE),
    }
}
