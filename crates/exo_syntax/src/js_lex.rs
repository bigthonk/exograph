//! The lexer of JavaScript and its typed dialects: source bytes to tokens, comments
//! apart.
//!
//! Three things make it more than a byte loop. A `/` starts a regular expression where
//! a value may stand and divides elsewhere. A template string holds code in its `${..}`.
//! And JSX holds text that is not code at all, with code in its `{..}`. The lexer keeps
//! a stack of what it is inside (no recursion), gives the code inside templates and
//! JSX as ordinary tokens between an opener and a closer, and lists those openers in
//! [`JsLexed::containers`] so the scanner reads them as expressions.
//!
//! A template is one [`Kind::Str`] token from quote to quote; the tokens of its `${..}`
//! follow it and lie inside its span. A JSX element gives a [`Kind::Tag`] token for each
//! opening tag (`<Name`, or `<` for a fragment), a string token for each quoted
//! attribute value, and nothing for its text.

use crate::brace::{Kind, Lexed, block_comment, line_comment, pair_brackets};
use crate::text::{at, is_name_byte, is_name_start};

pub(crate) struct JsLexed {
    pub lexed: Lexed,
    /// The `{` tokens, ascending, that open code inside a template or JSX.
    pub containers: Vec<u32>,
    /// Where templates and JSX elements end: the number of tokens lexed by then, and
    /// the byte. The text of a template after its last `${..}` and the closing tag of
    /// an element are no tokens, so a span that ends with one ends here.
    pub ends: Vec<(u32, u32)>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    /// Code inside `${..}` or a JSX `{..}`, with the number of `{` open in it.
    Code(u32),
    /// The text of a template; the token of the template.
    Template(u32),
    /// Between `<name` and `>`.
    Tag,
    /// The text between an opening tag and its closing tag.
    Children,
    /// TSX: the type arguments of a tag, `<List<Row> ..>`, with the number of `<` open.
    Angles(u32),
}

struct Lexer<'a> {
    src: &'a [u8],
    out: Lexed,
    containers: Vec<u32>,
    ends: Vec<(u32, u32)>,
    modes: Vec<Mode>,
    jsx: bool,
    /// TypeScript: `<T,>(x) => x` in a `.tsx` file is no element.
    ts: bool,
    /// A line break was passed since the last token.
    nl: bool,
    /// Nothing but blanks was seen on the current line.
    line_start: bool,
}

pub(crate) fn lex(src: &[u8], jsx: bool, ts: bool) -> JsLexed {
    let mut lexer = Lexer {
        src,
        out: Lexed::new(),
        containers: Vec::new(),
        ends: Vec::new(),
        modes: Vec::new(),
        jsx,
        ts,
        nl: false,
        line_start: true,
    };
    let mut i = 0;
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    if at(src, i) == b'#' && at(src, i + 1) == b'!' {
        // `#!/usr/bin/env node`.
        while i < src.len() && src[i] != b'\n' {
            i += 1;
        }
    }
    while i < src.len() {
        let next = match lexer.modes.last() {
            Some(Mode::Template(tok)) => {
                let tok = *tok;
                lexer.template_text(i, tok)
            }
            Some(Mode::Tag) => lexer.tag(i),
            Some(Mode::Children) => lexer.children(i),
            Some(Mode::Angles(_)) => lexer.angles(i),
            _ => lexer.code(i),
        };
        i = if next > i { next } else { i + 1 };
    }
    if !lexer.modes.is_empty() {
        lexer.out.broken = true;
        // A template that never ends reaches the end of the file.
        for mode in &lexer.modes {
            if let Mode::Template(tok) = mode
                && let Some(tok) = lexer.out.toks.get_mut(*tok as usize)
            {
                tok.end = src.len() as u32;
            }
        }
    }
    let mut out = lexer.out;
    pair_brackets(src, &mut out);
    JsLexed {
        lexed: out,
        containers: lexer.containers,
        ends: lexer.ends,
    }
}

/// Words after which a value is due, so that `/` starts a regular expression and `<` a
/// JSX element.
pub(crate) fn expects_value(word: &[u8]) -> bool {
    matches!(
        word,
        b"return"
            | b"typeof"
            | b"instanceof"
            | b"in"
            | b"of"
            | b"new"
            | b"delete"
            | b"void"
            | b"throw"
            | b"case"
            | b"do"
            | b"else"
            | b"yield"
            | b"await"
            | b"default"
            | b"extends"
    )
}

impl<'a> Lexer<'a> {
    fn push(&mut self, kind: Kind, start: usize, end: usize) {
        let end = if end > self.src.len() {
            self.src.len()
        } else {
            end
        };
        self.out.push(kind, start, end, self.nl);
        self.nl = false;
        self.line_start = false;
    }

    /// True when a value may start here: after nothing, an operator, an opener, a `;`,
    /// a `}`, or a word like `return`.
    fn value_due(&self) -> bool {
        let Some(last) = self.out.toks.last() else {
            return true;
        };
        match last.kind {
            Kind::Punct | Kind::Open | Kind::Semi => true,
            Kind::Close => at(self.src, last.start as usize) == b'}',
            Kind::Ident => {
                let word = match self.src.get(last.start as usize..last.end as usize) {
                    Some(word) => word,
                    None => return false,
                };
                expects_value(word)
            }
            Kind::Num | Kind::Str | Kind::Char | Kind::Tag => false,
        }
    }

    fn code(&mut self, i: usize) -> usize {
        let src = self.src;
        let b = src[i];
        if b == b'\n' {
            self.nl = true;
            self.line_start = true;
            return i + 1;
        }
        if b == b' ' || b == b'\t' || b == b'\r' || b == 0x0b || b == 0x0c {
            return i + 1;
        }
        if b == b'/' && at(src, i + 1) == b'/' {
            let end = line_comment(src, i, self.line_start, &mut self.out);
            self.line_start = false;
            return end;
        }
        if b == b'/' && at(src, i + 1) == b'*' {
            let (end, newline) = block_comment(src, i, self.line_start, &mut self.out);
            if newline {
                self.nl = true;
            }
            self.line_start = false;
            return end;
        }
        if is_name_start(b) || b == b'$' || (b == b'#' && is_word_byte(at(src, i + 1))) {
            let mut end = i + 1;
            while end < src.len() && is_word_byte(src[end]) {
                end += 1;
            }
            self.push(Kind::Ident, i, end);
            return end;
        }
        if b.is_ascii_digit() || (b == b'.' && at(src, i + 1).is_ascii_digit()) {
            let end = number(src, i);
            self.push(Kind::Num, i, end);
            return end;
        }
        if b == b'"' || b == b'\'' {
            let end = self.string(i);
            self.push(Kind::Str, i, end);
            return end;
        }
        if b == b'`' {
            let tok = self.out.toks.len() as u32;
            self.push(Kind::Str, i, i + 1);
            self.modes.push(Mode::Template(tok));
            return i + 1;
        }
        if b == b'/'
            && self.value_due()
            && let Some(end) = regex(src, i)
        {
            self.push(Kind::Char, i, end);
            return end;
        }
        if b == b'<' && self.jsx && self.value_due() && self.starts_element(i) {
            self.modes.push(Mode::Tag);
            return self.tag_name(i + 1);
        }
        if b == b';' {
            self.push(Kind::Semi, i, i + 1);
            return i + 1;
        }
        if b == b'{' {
            if let Some(Mode::Code(depth)) = self.modes.last_mut() {
                *depth = depth.saturating_add(1);
            }
            self.push(Kind::Open, i, i + 1);
            return i + 1;
        }
        if b == b'}' {
            let mut leaves = false;
            if let Some(Mode::Code(depth)) = self.modes.last_mut() {
                if *depth == 0 {
                    leaves = true;
                } else {
                    *depth -= 1;
                }
            }
            if leaves {
                self.modes.pop();
            }
            self.push(Kind::Close, i, i + 1);
            return i + 1;
        }
        let kind = match b {
            b'(' | b'[' => Kind::Open,
            b')' | b']' => Kind::Close,
            _ => Kind::Punct,
        };
        self.push(kind, i, i + 1);
        i + 1
    }

    /// A quoted string from `i`: to its closing quote, over escapes; a line end stops
    /// one that is not closed.
    fn string(&mut self, i: usize) -> usize {
        let src = self.src;
        let quote = src[i];
        let mut end = i + 1;
        while end < src.len() && src[end] != b'\n' {
            if src[end] == b'\\' {
                // An escaped line end continues the string.
                if at(src, end + 1) == b'\r' && at(src, end + 2) == b'\n' {
                    end += 3;
                } else {
                    end += 2;
                }
                continue;
            }
            if src[end] == quote {
                return end + 1;
            }
            end += 1;
        }
        self.out.broken = true;
        if end > src.len() { src.len() } else { end }
    }

    /// Template text from `i`: to the `${` that opens code, or to the closing quote.
    fn template_text(&mut self, i: usize, tok: u32) -> usize {
        let src = self.src;
        let mut p = i;
        while p < src.len() {
            let b = src[p];
            if b == b'\\' {
                p += 2;
                continue;
            }
            if b == b'`' {
                self.modes.pop();
                if let Some(token) = self.out.toks.get_mut(tok as usize) {
                    token.end = p as u32 + 1;
                }
                self.ends.push((self.out.toks.len() as u32, p as u32 + 1));
                return p + 1;
            }
            if b == b'$' && at(src, p + 1) == b'{' {
                self.containers.push(self.out.toks.len() as u32);
                self.out.push(Kind::Open, p + 1, p + 2, false);
                self.modes.push(Mode::Code(0));
                return p + 2;
            }
            if b == b'\n' {
                self.nl = true;
            }
            p += 1;
        }
        src.len()
    }

    /// True when the `<` at `i` opens a JSX element or fragment.
    fn starts_element(&self, i: usize) -> bool {
        let next = at(self.src, i + 1);
        if !(next == b'>' || is_name_start(next) || next == b'$') {
            return false;
        }
        !(self.ts && self.starts_type_parameters(i))
    }

    /// True when the `<` at `i` opens the type parameters of an arrow or of a
    /// function type: `<T,`, `<T extends U`, `<const T`, or `<T>(..) =>`.
    fn starts_type_parameters(&self, i: usize) -> bool {
        let src = self.src;
        let mut p = i + 1;
        let start = p;
        while p < src.len() && is_word_byte(src[p]) {
            p += 1;
        }
        if p == start {
            return false;
        }
        let word_end = p;
        while p < src.len() && matches!(src[p], b' ' | b'\t' | b'\n' | b'\r') {
            p += 1;
        }
        let spaced = p > word_end;
        if at(src, p) == b',' {
            return true;
        }
        let word = match src.get(start..word_end) {
            Some(word) => word,
            None => return false,
        };
        if spaced && word == b"const" && is_name_start(at(src, p)) {
            return true;
        }
        if spaced && at(src, p) == b'e' {
            let extends = match src.get(p..p + 7) {
                Some(next) => next == b"extends",
                None => false,
            };
            // `<T extends U>`, but not an attribute: `<a extends="..">`.
            let after = at(src, p + 7);
            if extends && matches!(after, b' ' | b'\t' | b'\n' | b'\r') {
                return true;
            }
        }
        if at(src, p) != b'>' {
            return false;
        }
        // `<T>(a: T) => ..`: a parameter list and an arrow, near by.
        p += 1;
        if at(src, p) != b'(' {
            return false;
        }
        let stop = if src.len() - p > 400 {
            p + 400
        } else {
            src.len()
        };
        let mut depth = 0u32;
        while p < stop {
            match src[p] {
                b'(' => depth += 1,
                b')' => {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
                b'<' | b'{' | b'}' | b';' if src[p] != b'<' || at(src, p + 1) == b'/' => {
                    return false;
                }
                _ => {}
            }
            p += 1;
        }
        if p >= stop {
            return false;
        }
        p += 1;
        while p < src.len() && matches!(src[p], b' ' | b'\t' | b'\n' | b'\r') {
            p += 1;
        }
        if at(src, p) == b'=' && at(src, p + 1) == b'>' {
            return true;
        }
        // `<T>(a: T): R`, a call signature in an interface, when no `</T>` near by
        // closes an element `<T>(text): more</T>`.
        if at(src, p) != b':' {
            return false;
        }
        let stop = if src.len() - p > 4000 {
            p + 4000
        } else {
            src.len()
        };
        while p + 1 < stop {
            if src[p] == b'<' && src[p + 1] == b'/' {
                let name = match src.get(p + 2..p + 2 + word.len()) {
                    Some(name) => name,
                    None => return true,
                };
                if name == word && at(src, p + 2 + word.len()) == b'>' {
                    return false;
                }
            }
            p += 1;
        }
        true
    }

    /// An opening tag from the `<` before `i`: the token is `<` and the name, and for
    /// a fragment `<` alone.
    fn tag_name(&mut self, i: usize) -> usize {
        let src = self.src;
        let mut end = i;
        while end < src.len() && (is_word_byte(src[end]) || matches!(src[end], b'.' | b':' | b'-'))
        {
            end += 1;
        }
        self.push(Kind::Tag, i.max(1) - 1, end);
        if self.ts && end > i && at(src, end) == b'<' && self.closes_angles(end) {
            self.modes.push(Mode::Angles(0));
        }
        end
    }

    /// True when the `<` at `i` is matched by a `>` near by, with nothing between
    /// them that type arguments cannot hold.
    fn closes_angles(&self, i: usize) -> bool {
        let src = self.src;
        let stop = if src.len() - i > 2000 {
            i + 2000
        } else {
            src.len()
        };
        let mut depth = 0u32;
        let mut p = i;
        while p < stop {
            match src[p] {
                b'<' => depth += 1,
                b'>' => {
                    if p > 0 && src[p - 1] == b'=' {
                        // The arrow of a function type.
                    } else {
                        depth = depth.saturating_sub(1);
                        if depth == 0 {
                            return true;
                        }
                    }
                }
                b';' | b'/' | b'`' => return false,
                b'=' if at(src, p + 1) != b'>' => {
                    return false;
                }
                _ => {}
            }
            p += 1;
        }
        false
    }

    /// Inside the type arguments of a tag: code, to the `>` that closes them.
    fn angles(&mut self, i: usize) -> usize {
        let b = self.src[i];
        if b == b'<' {
            if let Some(Mode::Angles(depth)) = self.modes.last_mut() {
                *depth = depth.saturating_add(1);
            }
            self.push(Kind::Punct, i, i + 1);
            return i + 1;
        }
        if b == b'>' && !(i > 0 && self.src[i - 1] == b'=') {
            let mut leaves = false;
            if let Some(Mode::Angles(depth)) = self.modes.last_mut() {
                *depth = depth.saturating_sub(1);
                leaves = *depth == 0;
            }
            if leaves {
                self.modes.pop();
            }
            self.push(Kind::Punct, i, i + 1);
            return i + 1;
        }
        self.code(i)
    }

    /// Inside an opening tag: attributes, to `>` or `/>`.
    fn tag(&mut self, i: usize) -> usize {
        let src = self.src;
        let b = src[i];
        if b == b'>' {
            self.modes.pop();
            self.modes.push(Mode::Children);
            return i + 1;
        }
        if b == b'/' && at(src, i + 1) == b'>' {
            self.modes.pop();
            self.ends.push((self.out.toks.len() as u32, i as u32 + 2));
            return i + 2;
        }
        if b == b'{' {
            self.containers.push(self.out.toks.len() as u32);
            self.out.push(Kind::Open, i, i + 1, false);
            self.modes.push(Mode::Code(0));
            return i + 1;
        }
        if b == b'"' || b == b'\'' {
            // No escapes, and it may span lines.
            let mut end = i + 1;
            while end < src.len() && src[end] != b {
                end += 1;
            }
            if end < src.len() {
                end += 1;
            } else {
                self.out.broken = true;
            }
            self.out.push(Kind::Str, i, end, false);
            return end;
        }
        if b == b'/' && at(src, i + 1) == b'*' {
            let (end, _) = block_comment(src, i, false, &mut self.out);
            return end;
        }
        if b == b'/' && at(src, i + 1) == b'/' {
            return line_comment(src, i, false, &mut self.out);
        }
        if b == b'<' {
            // A tag inside a tag is damage; start over from it.
            self.out.broken = true;
            return self.tag_name(i + 1);
        }
        if b == b'\n' {
            self.nl = true;
        }
        i + 1
    }

    /// The text of an element from `i`: to a nested tag, a closing tag or code.
    fn children(&mut self, i: usize) -> usize {
        let src = self.src;
        let mut p = i;
        while p < src.len() {
            let b = src[p];
            if b == b'{' {
                self.containers.push(self.out.toks.len() as u32);
                self.out.push(Kind::Open, p, p + 1, false);
                self.modes.push(Mode::Code(0));
                return p + 1;
            }
            if b == b'<' {
                if at(src, p + 1) == b'/' {
                    // The closing tag ends the element.
                    let mut end = p + 2;
                    while end < src.len() && src[end] != b'>' {
                        end += 1;
                    }
                    self.modes.pop();
                    let end = if end < src.len() { end + 1 } else { end };
                    self.ends.push((self.out.toks.len() as u32, end as u32));
                    return end;
                }
                self.modes.push(Mode::Tag);
                return self.tag_name(p + 1);
            }
            if b == b'\n' {
                self.nl = true;
            }
            p += 1;
        }
        src.len()
    }
}

/// A byte of a name: letters, digits, `_`, `$`, and bytes outside ASCII.
pub(crate) fn is_word_byte(byte: u8) -> bool {
    is_name_byte(byte) || byte == b'$'
}

/// The end of the number that starts at `start`: digits, letters, `_` and `.`, and the
/// sign of an exponent.
fn number(src: &[u8], start: usize) -> usize {
    let radix = at(src, start) == b'0' && at(src, start + 1).is_ascii_alphabetic();
    let mut i = start;
    let mut dot = false;
    while i < src.len() {
        let b = src[i];
        if b.is_ascii_alphanumeric() || b == b'_' {
            i += 1;
        } else if b == b'.' && !dot && !radix {
            dot = true;
            i += 1;
        } else if (b == b'+' || b == b'-') && i > start && !radix {
            if src[i - 1] != b'e' && src[i - 1] != b'E' {
                break;
            }
            i += 1;
        } else {
            break;
        }
    }
    i
}

/// The end of the regular expression that starts at `start`, with its flags; `None`
/// when the line ends first.
fn regex(src: &[u8], start: usize) -> Option<usize> {
    let mut i = start + 1;
    let mut class = false;
    while i < src.len() {
        let b = src[i];
        if b == b'\n' {
            return None;
        }
        if b == b'\\' {
            i += 2;
            continue;
        }
        if b == b'[' {
            class = true;
        } else if b == b']' {
            class = false;
        } else if b == b'/' && !class {
            i += 1;
            while i < src.len() && is_word_byte(src[i]) {
                i += 1;
            }
            return Some(i);
        }
        i += 1;
    }
    None
}
