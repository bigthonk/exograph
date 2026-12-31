//! From a lowered pattern to a program for the matcher: the Thompson construction.
//!
//! The program is a list of instructions. `Char` and `Class` consume one character and
//! go on to the next instruction; `Split` tries its first target before its second,
//! which is all there is to greediness and to the order of alternatives. The
//! constructions are those of the `regex` crate's own NFA compiler, so that the
//! leftmost-first match is the same one.

use crate::class::ClassSet;
use crate::error::{Error, ErrorKind};
use crate::hir::{Hir, Look, Lowered};
use crate::unicode;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Inst {
    /// Consume this character.
    Char(char),
    /// Consume one character of the class with this index.
    Class(usize),
    /// Go on if the assertion holds here.
    Look(Look),
    /// Go to the first target, and to the second with lower priority.
    Split(usize, usize),
    /// Go to the target.
    Jump(usize),
    /// The pattern has matched.
    Match,
    /// Nothing matches from here.
    Fail,
}

/// A compiled pattern.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Program {
    pub(crate) insts: Vec<Inst>,
    pub(crate) classes: Vec<ClassSet>,
    /// Membership of the ASCII characters in each class: entry `128 * class + c`.
    pub(crate) ascii: Vec<bool>,
    /// For each byte, whether a match can start with a character whose UTF-8 form
    /// starts with it. Empty when the pattern can match the empty string, in which
    /// case every position is a candidate.
    pub(crate) first_bytes: Vec<bool>,
    /// The pattern can only match at the start of the text.
    pub(crate) anchored_start: bool,
}

pub(crate) fn compile(lowered: Lowered, limit: usize) -> Result<Program, Error> {
    let mut compiler = Compiler {
        insts: Vec::new(),
        limit,
    };
    compiler.emit_hir(&lowered.hir)?;
    compiler.emit(Inst::Match)?;
    let insts = compiler.insts;
    let first_bytes = first_bytes(&insts, &lowered.classes);
    let anchored_start = matches!(insts.first(), Some(Inst::Look(Look::Start)));
    let mut ascii: Vec<bool> = Vec::with_capacity(lowered.classes.len() * 128);
    for set in &lowered.classes {
        for code in 0..128u32 {
            ascii.push(set.contains_code(code));
        }
    }
    Ok(Program {
        insts,
        classes: lowered.classes,
        ascii,
        first_bytes,
        anchored_start,
    })
}

struct Compiler {
    insts: Vec<Inst>,
    limit: usize,
}

/// Whether the node can match the empty string. Recursion as deep as the tree.
fn nullable(hir: &Hir) -> bool {
    match hir {
        Hir::Empty => true,
        Hir::Char(_) => false,
        Hir::Class(_) => false,
        Hir::Look(_) => true,
        Hir::Repeat { min, sub, .. } => *min == 0 || nullable(sub),
        Hir::Capture { sub, .. } => nullable(sub),
        Hir::Concat(parts) => {
            for part in parts {
                if !nullable(part) {
                    return false;
                }
            }
            true
        }
        Hir::Alt(branches) => {
            for branch in branches {
                if nullable(branch) {
                    return true;
                }
            }
            false
        }
    }
}

impl Compiler {
    fn emit(&mut self, inst: Inst) -> Result<usize, Error> {
        if self.insts.len() >= self.limit {
            return Err(Error::limit(ErrorKind::ProgramTooBig(self.limit)));
        }
        self.insts.push(inst);
        Ok(self.insts.len() - 1)
    }

    fn here(&self) -> usize {
        self.insts.len()
    }

    fn set(&mut self, at: usize, inst: Inst) {
        if let Some(slot) = self.insts.get_mut(at) {
            *slot = inst;
        }
    }

    /// A split that prefers `first` when greedy and `second` otherwise.
    fn split(greedy: bool, first: usize, second: usize) -> Inst {
        if greedy {
            Inst::Split(first, second)
        } else {
            Inst::Split(second, first)
        }
    }

    /// Emits code for `hir` that falls through to the instruction after it. The
    /// recursion is as deep as the tree, which the parser bounds.
    fn emit_hir(&mut self, hir: &Hir) -> Result<(), Error> {
        match hir {
            Hir::Empty => Ok(()),
            Hir::Char(c) => {
                self.emit(Inst::Char(*c))?;
                Ok(())
            }
            Hir::Class(index) => {
                self.emit(Inst::Class(*index))?;
                Ok(())
            }
            Hir::Look(look) => {
                self.emit(Inst::Look(*look))?;
                Ok(())
            }
            Hir::Capture { sub, .. } => self.emit_hir(sub),
            Hir::Concat(parts) => {
                for part in parts {
                    self.emit_hir(part)?;
                }
                Ok(())
            }
            Hir::Alt(branches) => self.emit_alt(branches),
            Hir::Repeat {
                min,
                max,
                greedy,
                sub,
            } => self.emit_repeat(*min, *max, *greedy, sub),
        }
    }

    fn emit_alt(&mut self, branches: &[Hir]) -> Result<(), Error> {
        let mut jumps: Vec<usize> = Vec::new();
        for i in 0..branches.len() {
            if i + 1 < branches.len() {
                let split = self.emit(Inst::Fail)?;
                self.emit_hir(&branches[i])?;
                jumps.push(self.emit(Inst::Fail)?);
                let next = self.here();
                self.set(split, Inst::Split(split + 1, next));
            } else {
                self.emit_hir(&branches[i])?;
            }
        }
        let end = self.here();
        for jump in jumps {
            self.set(jump, Inst::Jump(end));
        }
        Ok(())
    }

    /// `sub+`: the body, then a split back to it.
    fn emit_plus(&mut self, greedy: bool, sub: &Hir) -> Result<(), Error> {
        let start = self.here();
        self.emit_hir(sub)?;
        if self.here() == start {
            return Ok(());
        }
        let split = self.emit(Inst::Fail)?;
        self.set(split, Compiler::split(greedy, start, split + 1));
        Ok(())
    }

    fn emit_repeat(
        &mut self,
        min: u32,
        max: Option<u32>,
        greedy: bool,
        sub: &Hir,
    ) -> Result<(), Error> {
        let max = match max {
            Some(max) => max,
            None => return self.emit_at_least(min, greedy, sub),
        };
        // `min` copies, then `max - min` optional ones, each of which may leave.
        let mut exits: Vec<usize> = Vec::new();
        for i in 0..max {
            let start = self.here();
            if i >= min {
                exits.push(self.emit(Inst::Fail)?);
            }
            let body = self.here();
            self.emit_hir(sub)?;
            if self.here() == body {
                // The body is no code at all, and so are its copies.
                self.insts.truncate(start);
                exits.clear();
                break;
            }
        }
        let end = self.here();
        for exit in exits {
            self.set(exit, Compiler::split(greedy, exit + 1, end));
        }
        Ok(())
    }

    /// `sub{min,}`.
    fn emit_at_least(&mut self, min: u32, greedy: bool, sub: &Hir) -> Result<(), Error> {
        if min == 0 {
            if nullable(sub) {
                // `(sub+)?`, not a plain loop: a body that matches the empty string
                // would otherwise let a lower-priority way through the body overtake
                // leaving the loop. `(|a)*` on "a" matches the empty string.
                let split = self.emit(Inst::Fail)?;
                self.emit_plus(greedy, sub)?;
                let end = self.here();
                if end == split + 1 {
                    self.insts.truncate(split);
                    return Ok(());
                }
                self.set(split, Compiler::split(greedy, split + 1, end));
                return Ok(());
            }
            let split = self.emit(Inst::Fail)?;
            self.emit_hir(sub)?;
            self.emit(Inst::Jump(split))?;
            let end = self.here();
            self.set(split, Compiler::split(greedy, split + 1, end));
            return Ok(());
        }
        for _ in 1..min {
            let start = self.here();
            self.emit_hir(sub)?;
            if self.here() == start {
                return Ok(());
            }
        }
        self.emit_plus(greedy, sub)
    }
}

fn mark_range(first: &mut [bool], lo: usize, hi: usize) {
    for byte in lo..=hi {
        if let Some(slot) = first.get_mut(byte) {
            *slot = true;
        }
    }
}

/// The first byte of the UTF-8 form of a code point.
fn lead_byte(code: u32) -> usize {
    if code < 0x80 {
        code as usize
    } else if code < 0x800 {
        (0xC0 | (code >> 6)) as usize
    } else if code < 0x10000 {
        (0xE0 | (code >> 12)) as usize
    } else {
        (0xF0 | ((code >> 18) & 0x07)) as usize
    }
}

/// The bytes a match can start with: the first bytes of every character an
/// instruction reachable from the start without consuming can take. Assertions are
/// taken to hold, which only adds candidates. Empty if `Match` is reachable.
fn first_bytes(insts: &[Inst], classes: &[ClassSet]) -> Vec<bool> {
    let mut first = vec![false; 256];
    let mut seen = vec![false; insts.len()];
    let mut stack: Vec<usize> = vec![0];
    while let Some(pc) = stack.pop() {
        if pc >= insts.len() || seen[pc] {
            continue;
        }
        seen[pc] = true;
        match insts[pc] {
            Inst::Char(c) => mark_range(&mut first, lead_byte(c as u32), lead_byte(c as u32)),
            Inst::Class(index) => {
                if let Some(set) = classes.get(index) {
                    for range in set.ranges() {
                        mark_range(&mut first, lead_byte(range.0), lead_byte(range.1));
                    }
                }
            }
            Inst::Look(_) => stack.push(pc + 1),
            Inst::Split(a, b) => {
                stack.push(a);
                stack.push(b);
            }
            Inst::Jump(target) => stack.push(target),
            Inst::Match => return Vec::new(),
            Inst::Fail => {}
        }
    }
    first
}

impl Program {
    /// Whether `c` is in the class with this index.
    pub(crate) fn class_contains(&self, index: usize, c: char) -> bool {
        let code = c as u32;
        if code < 128 {
            return match self.ascii.get(index * 128 + code as usize) {
                Some(member) => *member,
                None => false,
            };
        }
        match self.classes.get(index) {
            Some(set) => set.contains(c),
            None => false,
        }
    }
}

/// Whether the character before or after a position is a word character.
pub(crate) fn is_word(c: Option<char>, unicode: bool) -> bool {
    match c {
        None => false,
        Some(c) => {
            if unicode {
                unicode::is_word(c)
            } else {
                unicode::is_word_ascii(c)
            }
        }
    }
}
