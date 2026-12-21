//! What imara-diff does to a diff after computing it (`gix-imara-diff` 0.3.4,
//! `src/postprocess.rs`, `src/slider_heuristic.rs`, `src/util.rs`), which gix runs as
//! `Diff::postprocess_lines`: a run of changed lines that could sit a line higher or
//! lower without changing the diff's size (a "slider") is merged with its neighbours
//! where possible, aligned with a change on the other side where there is one, and
//! otherwise placed by git's indent heuristic.

use crate::budget::{Budget, Stop};

/// The most lines the indent heuristic slides a run up from its lowest place.
const MAX_SLIDING: usize = 100;
/// Blank lines counted around a split.
const MAX_BLANKS: usize = 20;

const BLANK: u8 = u8::MAX;
const MAX_INDENT: u8 = 200;
const UNKNOWN: u8 = 254;

const START_OF_FILE_PENALTY: i32 = 1;
const END_OF_FILE_PENALTY: i32 = 21;
const TOTAL_BLANK_LINE_WEIGHT: i32 = -30;
const TRAILING_BLANK_LINES_WEIGHT: i32 = 6;
const RELATIVE_INDENT_PENALTY: i32 = -4;
const RELATIVE_INDENT_WITH_BLANK_PENALTY: i32 = 10;
const RELATIVE_OUTDENT_PENALTY: i32 = 24;
const RELATIVE_OUTDENT_WITH_BLANK_PENALTY: i32 = 17;
const RELATIVE_DEDENT_PENALTY: i32 = 23;
const RELATIVE_DEDENT_WITH_BLANK_PENALTY: i32 = 17;
const INDENT_WEIGHT: i32 = 60;

/// The indent of each token's line, worked out when first asked for.
pub(crate) struct Indents<'a> {
    lines: &'a [&'a [u8]],
    cache: Vec<u8>,
}

impl<'a> Indents<'a> {
    pub(crate) fn new(lines: &'a [&'a [u8]]) -> Indents<'a> {
        Indents {
            lines,
            cache: vec![UNKNOWN; lines.len()],
        }
    }

    fn of(&mut self, token: u32) -> u8 {
        let token = token as usize;
        if token >= self.lines.len() {
            return BLANK;
        }
        if self.cache[token] == UNKNOWN {
            self.cache[token] = indent_of_line(self.lines[token]);
        }
        self.cache[token]
    }
}

/// The width of a line's leading white space with tabs to every eighth column, at most
/// [`MAX_INDENT`]; [`BLANK`] for a line of white space only.
pub(crate) fn indent_of_line(line: &[u8]) -> u8 {
    let mut indent: u8 = 0;
    for i in 0..line.len() {
        match line[i] {
            b' ' => indent = indent.saturating_add(1).min(MAX_INDENT),
            b'\t' => indent = indent.saturating_add(8 - indent % 8).min(MAX_INDENT),
            b'\r' | b'\n' | 0x0c => {}
            _ => return indent,
        }
        if indent >= MAX_INDENT {
            return MAX_INDENT;
        }
    }
    BLANK
}

#[derive(Clone, Copy)]
pub(crate) struct Score {
    pub(crate) indent: i32,
    pub(crate) penalty: i32,
}

/// git's `measure_split` and `score_add_split` for a split before `tokens[at]`.
pub(crate) fn split_score(tokens: &[u32], at: usize, indents: &mut Indents<'_>) -> Score {
    let mut leading_blanks = at.min(tokens.len());
    let mut prev_indent = BLANK;
    let mut i = 0usize;
    while i < at && i < tokens.len() {
        if i == MAX_BLANKS {
            leading_blanks = i;
            prev_indent = 0;
            break;
        }
        let level = indents.of(tokens[at - 1 - i]);
        if level != BLANK {
            leading_blanks = i;
            prev_indent = level;
            break;
        }
        i += 1;
    }
    let at_eof = at >= tokens.len();
    let mut trailing_blanks = 0usize;
    let mut next_indent = BLANK;
    if !at_eof {
        trailing_blanks = tokens.len() - at - 1;
        let mut i = 0usize;
        while at + 1 + i < tokens.len() {
            if i == MAX_BLANKS {
                trailing_blanks = i;
                next_indent = 0;
                break;
            }
            let level = indents.of(tokens[at + 1 + i]);
            if level != BLANK {
                trailing_blanks = i;
                next_indent = level;
                break;
            }
            i += 1;
        }
    }
    let indent = if at_eof {
        BLANK
    } else {
        indents.of(tokens[at])
    };
    // The reference keeps both counts in a `u8`; they are at most MAX_BLANKS.
    let leading_blanks = leading_blanks.min(MAX_BLANKS) as i32;
    let trailing_blanks = trailing_blanks.min(MAX_BLANKS) as i32;

    let mut penalty = 0i32;
    if prev_indent == BLANK && leading_blanks == 0 {
        penalty += START_OF_FILE_PENALTY;
    }
    if at_eof {
        penalty += END_OF_FILE_PENALTY;
    }
    let trailing_blank_lines = if indent == BLANK {
        trailing_blanks + 1
    } else {
        0
    };
    let total_blank_lines = trailing_blank_lines + leading_blanks;
    penalty += TOTAL_BLANK_LINE_WEIGHT * total_blank_lines
        + trailing_blank_lines * TRAILING_BLANK_LINES_WEIGHT;
    let indent = if indent == BLANK { next_indent } else { indent };
    if indent != BLANK && prev_indent != BLANK {
        let blanks = total_blank_lines != 0;
        if indent > prev_indent {
            penalty += if blanks {
                RELATIVE_INDENT_WITH_BLANK_PENALTY
            } else {
                RELATIVE_INDENT_PENALTY
            };
        } else if indent < prev_indent {
            if next_indent <= indent {
                penalty += if blanks {
                    RELATIVE_DEDENT_WITH_BLANK_PENALTY
                } else {
                    RELATIVE_DEDENT_PENALTY
                };
            } else {
                penalty += if blanks {
                    RELATIVE_OUTDENT_WITH_BLANK_PENALTY
                } else {
                    RELATIVE_OUTDENT_PENALTY
                };
            }
        }
    }
    Score {
        indent: if indent == BLANK {
            -1
        } else {
            i32::from(indent)
        },
        penalty,
    }
}

/// The score of a run of changed lines occupying `start..end`: both of its edges.
fn range_score(tokens: &[u32], start: usize, end: usize, indents: &mut Indents<'_>) -> Score {
    let top = split_score(tokens, start, indents);
    let bottom = split_score(tokens, end, indents);
    Score {
        indent: top.indent + bottom.indent,
        penalty: top.penalty + bottom.penalty,
    }
}

fn is_improvement(score: Score, prev: Score) -> bool {
    let indent_score = if prev.indent < score.indent {
        INDENT_WEIGHT
    } else if prev.indent > score.indent {
        -INDENT_WEIGHT
    } else {
        0
    };
    indent_score + score.penalty - prev.penalty <= 0
}

/// Where a run now at `start..end`, which may end as high as `earliest_end`, should end.
fn best_slider_end(
    tokens: &[u32],
    start: usize,
    end: usize,
    earliest_end: usize,
    indents: &mut Indents<'_>,
    budget: &mut Budget,
) -> Result<usize, Stop> {
    let mut top_end = earliest_end;
    let floor = start.checked_sub(1).ok_or(Stop::Internal)?;
    if top_end < floor {
        top_end = floor;
    }
    if end > top_end + MAX_SLIDING {
        top_end = end - MAX_SLIDING;
    }
    let group = end - start;
    let first = top_end.checked_sub(group).ok_or(Stop::Internal)?;
    let mut best_score = range_score(tokens, first, top_end, indents);
    let mut best_end = top_end;
    let mut slider_end = top_end + 1;
    while slider_end <= end {
        budget.spend(2 * (MAX_BLANKS as u64) + 2)?;
        let score = range_score(tokens, slider_end - group, slider_end, indents);
        if is_improvement(score, best_score) {
            best_score = score;
            best_end = slider_end;
        }
        slider_end += 1;
    }
    Ok(best_end)
}

/// The run of changed lines being placed, in the side being compacted (`a*`), and the
/// run of changes at the matching place of the other side (`b*`).
#[derive(Clone, Copy)]
struct Hunk {
    b_start: usize,
    b_end: usize,
    a_start: usize,
    a_end: usize,
}

struct Post<'a> {
    /// Changed marks of the side being compacted.
    added: &'a mut [bool],
    /// Changed marks of the other side.
    removed: &'a [bool],
    /// Tokens of the side being compacted.
    tokens: &'a [u32],
    hunk: Hunk,
}

fn find_next_change(changes: &[bool], pos: usize) -> Result<Option<usize>, Stop> {
    if pos > changes.len() {
        return Err(Stop::Internal);
    }
    for i in pos..changes.len() {
        if changes[i] {
            return Ok(Some(i - pos));
        }
    }
    Ok(None)
}

fn find_hunk_end(changes: &[bool], pos: usize) -> Result<usize, Stop> {
    if pos > changes.len() {
        return Err(Stop::Internal);
    }
    let mut end = pos;
    while end < changes.len() && changes[end] {
        end += 1;
    }
    Ok(end)
}

fn find_hunk_start(changes: &[bool], pos: usize) -> Result<usize, Stop> {
    if pos > changes.len() {
        return Err(Stop::Internal);
    }
    let mut start = pos;
    while start > 0 && changes[start - 1] {
        start -= 1;
    }
    Ok(start)
}

impl Post<'_> {
    /// Moves to the next run of changes in the compacted side. False when there is none.
    fn next_hunk(&mut self) -> Result<bool, Stop> {
        let off = match find_next_change(self.added, self.hunk.a_end)? {
            Some(off) => off,
            None => return Ok(false),
        };
        let mut off_before = 0usize;
        loop {
            let unchanged = match find_next_change(self.removed, self.hunk.b_end)? {
                Some(n) => n,
                None => self.removed.len() - self.hunk.b_end,
            };
            if off_before + unchanged > off {
                self.hunk.b_start = self.hunk.b_end + (off - off_before);
                self.hunk.b_end = self.hunk.b_start;
                break;
            }
            off_before += unchanged;
            self.hunk.b_start = self.hunk.b_end + unchanged;
            self.hunk.b_end = find_hunk_end(self.removed, self.hunk.b_end + unchanged)?;
            if off_before == off {
                break;
            }
        }
        self.hunk.a_start = self.hunk.a_end + off;
        self.hunk.a_end = find_hunk_end(self.added, self.hunk.a_start)?;
        Ok(true)
    }

    /// Moves the run one line down, joining a run it then touches.
    fn slide_down(&mut self) -> Result<bool, Stop> {
        let (start, end) = (self.hunk.a_start, self.hunk.a_end);
        if end >= self.tokens.len() || start >= end {
            return Ok(false);
        }
        if self.tokens[start] != self.tokens[end] {
            return Ok(false);
        }
        self.added[start] = false;
        self.added[end] = true;
        self.hunk.a_start = start + 1;
        self.hunk.a_end = find_hunk_end(self.added, end)?;
        self.hunk.b_start = self.hunk.b_end + 1;
        self.hunk.b_end = find_hunk_end(self.removed, self.hunk.b_start)?;
        Ok(true)
    }

    /// Moves the run one line up, joining a run it then touches.
    fn slide_up(&mut self) -> Result<bool, Stop> {
        let (start, end) = (self.hunk.a_start, self.hunk.a_end);
        if start == 0 || end > self.tokens.len() || start >= end {
            return Ok(false);
        }
        if self.tokens[start - 1] != self.tokens[end - 1] {
            return Ok(false);
        }
        self.added[start - 1] = true;
        self.added[end - 1] = false;
        self.hunk.a_end = end - 1;
        self.hunk.a_start = find_hunk_start(self.added, start - 1)?;
        let b = self.hunk.b_start.checked_sub(1).ok_or(Stop::Internal)?;
        self.hunk.b_end = b;
        self.hunk.b_start = find_hunk_start(self.removed, b)?;
        Ok(true)
    }

    fn run(&mut self, indents: Option<&mut Indents<'_>>, budget: &mut Budget) -> Result<(), Stop> {
        let mut indents = indents;
        loop {
            if !self.next_hunk()? {
                return Ok(());
            }
            budget.spend(1)?;
            let mut earliest_end;
            let mut is_modification;
            loop {
                while self.slide_up()? {
                    budget.spend(1)?;
                }
                earliest_end = self.hunk.a_end;
                is_modification = self.hunk.b_start != self.hunk.b_end;
                let size_unexpanded = self.hunk.a_end - self.hunk.a_start;
                while self.slide_down()? {
                    budget.spend(1)?;
                    is_modification |= self.hunk.b_start != self.hunk.b_end;
                }
                // Joined with a run below: it may now slide further up.
                if size_unexpanded == self.hunk.a_end - self.hunk.a_start {
                    break;
                }
            }
            if self.hunk.a_end == earliest_end {
                continue;
            }
            if is_modification {
                // Align with the change on the other side, to give one replacement
                // instead of an insertion and a removal apart.
                while self.hunk.b_start == self.hunk.b_end {
                    budget.spend(1)?;
                    if !self.slide_up()? {
                        return Err(Stop::Internal);
                    }
                }
            } else {
                let slider_end = match indents.as_mut() {
                    Some(indents) => best_slider_end(
                        self.tokens,
                        self.hunk.a_start,
                        self.hunk.a_end,
                        earliest_end,
                        indents,
                        budget,
                    )?,
                    None => self.hunk.a_end,
                };
                let mut steps = self.hunk.a_end.saturating_sub(slider_end);
                while steps > 0 {
                    budget.spend(1)?;
                    if !self.slide_up()? {
                        return Err(Stop::Internal);
                    }
                    steps -= 1;
                }
            }
        }
    }
}

/// Post-processes the marks of a diff in place: the old side first, as git does, so that
/// a movable insertion can then align with a removal.
pub(crate) fn postprocess(
    before: &[u32],
    after: &[u32],
    removed: &mut [bool],
    added: &mut [bool],
    lines: &[&[u8]],
    budget: &mut Budget,
) -> Result<(), Stop> {
    if removed.len() != before.len() || added.len() != after.len() {
        return Err(Stop::Internal);
    }
    let mut indents = Indents::new(lines);
    let none = Hunk {
        b_start: 0,
        b_end: 0,
        a_start: 0,
        a_end: 0,
    };
    let mut first = Post {
        added: removed,
        removed: added,
        tokens: before,
        hunk: none,
    };
    first.run(Some(&mut indents), budget)?;
    let mut second = Post {
        added,
        removed,
        tokens: after,
        hunk: none,
    };
    second.run(Some(&mut indents), budget)
}
