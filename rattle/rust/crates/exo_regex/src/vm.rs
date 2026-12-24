//! The matcher: a simulation of the program on all its threads at once (a Pike VM).
//!
//! The text is read once, left to right. At each position the matcher holds a list of
//! threads, at most one per instruction, in order of priority. A step moves every
//! thread over one character. Since a list never holds more threads than the program
//! has instructions, a search takes at most (length of the text + 1) steps of
//! (number of instructions) work each: time is linear in the text whatever the
//! pattern, and nothing backtracks.
//!
//! The match reported is the leftmost one and, among those, the one a backtracking
//! engine would find first: threads are kept in the order such an engine would try
//! them, and when a thread matches, the threads after it are dropped.

use crate::compile::{Inst, Program, is_word};
use crate::hir::Look;

/// Working memory of a search, reusable from one search to the next with the same
/// or another pattern.
#[derive(Clone, Debug, Default)]
pub struct Scratch {
    current: Threads,
    next: Threads,
    stack: Vec<usize>,
}

impl Scratch {
    pub fn new() -> Scratch {
        Scratch::default()
    }
}

/// A set of threads in priority order: a sparse set over instruction indices.
#[derive(Clone, Debug, Default)]
struct Threads {
    /// The instruction of each thread.
    pcs: Vec<usize>,
    /// Where each thread's match attempt started.
    starts: Vec<usize>,
    /// For an instruction in the set, its index in `pcs`.
    slots: Vec<usize>,
}

impl Threads {
    fn reset(&mut self, size: usize) {
        self.pcs.clear();
        self.starts.clear();
        if self.slots.len() < size {
            self.slots.resize(size, 0);
        }
    }

    fn clear(&mut self) {
        self.pcs.clear();
        self.starts.clear();
    }

    fn contains(&self, pc: usize) -> bool {
        match self.slots.get(pc) {
            Some(slot) => match self.pcs.get(*slot) {
                Some(found) => *found == pc,
                None => false,
            },
            None => false,
        }
    }

    fn insert(&mut self, pc: usize, start: usize) {
        if let Some(slot) = self.slots.get_mut(pc) {
            *slot = self.pcs.len();
            self.pcs.push(pc);
            self.starts.push(start);
        }
    }
}

/// The character that starts at byte `at` of valid UTF-8, with its length.
fn decode(bytes: &[u8], at: usize) -> Option<(char, usize)> {
    let b0 = *bytes.get(at)? as u32;
    if b0 < 0x80 {
        return Some((char::from_u32(b0)?, 1));
    }
    let b1 = (*bytes.get(at + 1)? as u32) & 0x3F;
    if b0 < 0xE0 {
        return Some((char::from_u32(((b0 & 0x1F) << 6) | b1)?, 2));
    }
    let b2 = (*bytes.get(at + 2)? as u32) & 0x3F;
    if b0 < 0xF0 {
        return Some((char::from_u32(((b0 & 0x0F) << 12) | (b1 << 6) | b2)?, 3));
    }
    let b3 = (*bytes.get(at + 3)? as u32) & 0x3F;
    Some((
        char::from_u32(((b0 & 0x07) << 18) | (b1 << 12) | (b2 << 6) | b3)?,
        4,
    ))
}

fn is_continuation(byte: u8) -> bool {
    byte & 0xC0 == 0x80
}

/// The character that ends just before byte `at`.
fn decode_before(bytes: &[u8], at: usize) -> Option<char> {
    let mut start = at.checked_sub(1)?;
    let mut steps = 0usize;
    while steps < 3 && start > 0 {
        match bytes.get(start) {
            Some(b) => {
                if !is_continuation(*b) {
                    break;
                }
            }
            None => return None,
        }
        start -= 1;
        steps += 1;
    }
    match decode(bytes, start) {
        Some((c, _)) => Some(c),
        None => None,
    }
}

/// What the assertions look at around one position.
#[derive(Clone, Copy)]
struct Context {
    at: usize,
    len: usize,
    before: Option<char>,
    after: Option<char>,
}

fn look_holds(look: Look, context: &Context) -> bool {
    let before = context.before;
    let after = context.after;
    match look {
        Look::Start => context.at == 0,
        Look::End => context.at == context.len,
        Look::StartLf => context.at == 0 || before == Some('\n'),
        Look::EndLf => context.at == context.len || after == Some('\n'),
        Look::StartCrlf => {
            context.at == 0 || before == Some('\n') || (before == Some('\r') && after != Some('\n'))
        }
        Look::EndCrlf => {
            context.at == context.len
                || after == Some('\r')
                || (after == Some('\n') && before != Some('\r'))
        }
        Look::Word { unicode } => is_word(before, unicode) != is_word(after, unicode),
        Look::NotWord { unicode } => is_word(before, unicode) == is_word(after, unicode),
        Look::WordStart { unicode } => !is_word(before, unicode) && is_word(after, unicode),
        Look::WordEnd { unicode } => is_word(before, unicode) && !is_word(after, unicode),
        Look::WordStartHalf { unicode } => !is_word(before, unicode),
        Look::WordEndHalf { unicode } => !is_word(after, unicode),
    }
}

/// Adds the thread at `pc` and every thread reachable from it without consuming a
/// character, in priority order. `stack` is empty on entry and on return.
fn add_thread(
    program: &Program,
    threads: &mut Threads,
    stack: &mut Vec<usize>,
    pc: usize,
    start: usize,
    context: &Context,
) {
    stack.push(pc);
    while let Some(pc) = stack.pop() {
        if threads.contains(pc) {
            continue;
        }
        let inst = match program.insts.get(pc) {
            Some(inst) => *inst,
            None => continue,
        };
        threads.insert(pc, start);
        match inst {
            Inst::Jump(target) => stack.push(target),
            Inst::Split(first, second) => {
                // Popped in the opposite order: `first` and all it reaches come first.
                stack.push(second);
                stack.push(first);
            }
            Inst::Look(look) => {
                if look_holds(look, context) {
                    stack.push(pc + 1);
                }
            }
            Inst::Char(_) => {}
            Inst::Class(_) => {}
            Inst::Match => {}
            Inst::Fail => {}
        }
    }
}

fn context_at(bytes: &[u8], at: usize) -> Context {
    let after = match decode(bytes, at) {
        Some((c, _)) => Some(c),
        None => None,
    };
    Context {
        at,
        len: bytes.len(),
        before: decode_before(bytes, at),
        after,
    }
}

/// The leftmost-first match of `program` in `text` that starts at or after byte
/// `start`, as `(start, end)`. With `earliest`, the search stops as soon as any match
/// is known, and only the fact that there is one is meaningful.
///
/// `None` also when `start` is past the end of the text or inside a character.
pub(crate) fn search(
    program: &Program,
    scratch: &mut Scratch,
    text: &str,
    start: usize,
    earliest: bool,
) -> Option<(usize, usize)> {
    let bytes = text.as_bytes();
    if start > bytes.len() {
        return None;
    }
    if let Some(b) = bytes.get(start) {
        if is_continuation(*b) {
            return None;
        }
    }
    let size = program.insts.len();
    scratch.current.reset(size);
    scratch.next.reset(size);
    scratch.stack.clear();
    let mut matched: Option<(usize, usize)> = None;
    let mut at = start;
    let mut context = context_at(bytes, at);
    loop {
        if scratch.current.pcs.is_empty() {
            if matched.is_some() {
                break;
            }
            if program.anchored_start && at > 0 {
                break;
            }
            if !program.first_bytes.is_empty() {
                // No thread is alive: go to the next place a match can start.
                let from = at;
                while let Some(b) = bytes.get(at) {
                    let candidate = match program.first_bytes.get(*b as usize) {
                        Some(flag) => *flag,
                        None => true,
                    };
                    if candidate && !is_continuation(*b) {
                        break;
                    }
                    at += 1;
                }
                if at >= bytes.len() {
                    break;
                }
                if at != from {
                    context = context_at(bytes, at);
                }
            }
        }
        if matched.is_none() {
            // A new attempt starting here, after every attempt that started earlier.
            add_thread(
                program,
                &mut scratch.current,
                &mut scratch.stack,
                0,
                at,
                &context,
            );
        }
        let (c, width) = match decode(bytes, at) {
            Some((c, width)) => (Some(c), width),
            None => (None, 0),
        };
        let next_at = at + width;
        let next_context = if width == 0 {
            context
        } else {
            let after = match decode(bytes, next_at) {
                Some((c, _)) => Some(c),
                None => None,
            };
            Context {
                at: next_at,
                len: bytes.len(),
                before: c,
                after,
            }
        };
        for i in 0..scratch.current.pcs.len() {
            let pc = scratch.current.pcs[i];
            let thread_start = scratch.current.starts[i];
            let inst = match program.insts.get(pc) {
                Some(inst) => *inst,
                None => continue,
            };
            let consumed = match inst {
                Inst::Match => {
                    matched = Some((thread_start, at));
                    if earliest {
                        return matched;
                    }
                    // Threads after this one are of lower priority.
                    break;
                }
                Inst::Char(expected) => c == Some(expected),
                Inst::Class(index) => match c {
                    Some(c) => program.class_contains(index, c),
                    None => false,
                },
                _ => false,
            };
            if consumed {
                add_thread(
                    program,
                    &mut scratch.next,
                    &mut scratch.stack,
                    pc + 1,
                    thread_start,
                    &next_context,
                );
            }
        }
        if width == 0 {
            break;
        }
        at = next_at;
        context = next_context;
        std::mem::swap(&mut scratch.current, &mut scratch.next);
        scratch.next.clear();
    }
    matched
}
