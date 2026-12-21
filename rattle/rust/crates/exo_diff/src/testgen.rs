// Deterministic test inputs. This file is a module of the crate's tests and is also
// included, as it is, by the comparison harness that produced the expected values in
// `tests.rs` from gix 0.91.0, so both build the same bytes from the same seeds.

pub struct Rng(pub u64);

impl Rng {
    pub fn new(seed: u64) -> Rng {
        Rng(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) ^ 0x2545_f491_4f6c_dd1d)
    }

    pub fn next(&mut self) -> u64 {
        // xorshift64*
        let mut x = self.0;
        if x == 0 {
            x = 0x9e37_79b9_7f4a_7c15;
        }
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_f491_4f6c_dd1d)
    }

    /// A number below `n` (0 when `n` is 0).
    pub fn below(&mut self, n: usize) -> usize {
        if n == 0 {
            return 0;
        }
        ((self.next() >> 11) % (n as u64)) as usize
    }

    pub fn range(&mut self, lo: usize, hi: usize) -> usize {
        lo + self.below(hi.saturating_sub(lo) + 1)
    }

    pub fn chance(&mut self, percent: usize) -> bool {
        self.below(100) < percent
    }
}

pub type Lines = Vec<Vec<u8>>;

pub fn join(lines: &Lines, final_newline: bool) -> Vec<u8> {
    let mut out = Vec::new();
    for (i, line) in lines.iter().enumerate() {
        out.extend_from_slice(line);
        if i + 1 < lines.len() || final_newline {
            out.push(b'\n');
        }
    }
    out
}

fn symbol(n: usize) -> Vec<u8> {
    format!("s{n}").into_bytes()
}

fn symbols(rng: &mut Rng, n: usize, alphabet: usize) -> Lines {
    (0..n).map(|_| symbol(rng.below(alphabet.max(1)))).collect()
}

const WORDS: [&str; 12] = [
    "let x = y;",
    "return;",
    "}",
    "{",
    "",
    "if a {",
    "} else {",
    "call(a, b);",
    "// note",
    "while i < n {",
    "i += 1;",
    "break;",
];

fn code_line(rng: &mut Rng, depth: usize) -> Vec<u8> {
    let mut line = Vec::new();
    let word = WORDS[rng.below(WORDS.len())];
    if word.is_empty() {
        match rng.below(6) {
            0 => line.extend_from_slice(b"  "),
            1 => line.push(b'\t'),
            2 => line.push(b'\r'),
            3 => line.push(0x0c),
            _ => {}
        }
        return line;
    }
    if rng.chance(15) {
        for _ in 0..depth {
            line.push(b'\t');
        }
    } else {
        for _ in 0..depth * 4 {
            line.push(b' ');
        }
    }
    line.extend_from_slice(word.as_bytes());
    if rng.chance(40) {
        line.extend_from_slice(format!(" // {}", rng.below(50)).as_bytes());
    }
    line
}

fn code(rng: &mut Rng, n: usize) -> Lines {
    let mut depth = 0usize;
    let mut out = Lines::new();
    for _ in 0..n {
        match rng.below(8) {
            0 => depth = (depth + 1).min(60),
            1 => depth = depth.saturating_sub(1),
            _ => {}
        }
        out.push(code_line(rng, depth));
    }
    out
}

/// Random edits of `base`: deletions, insertions, replacements, copied, moved and
/// reversed blocks.
pub fn edit(
    rng: &mut Rng,
    base: &Lines,
    edits: usize,
    fresh: &mut dyn FnMut(&mut Rng) -> Vec<u8>,
) -> Lines {
    let mut lines = base.clone();
    for _ in 0..edits {
        let len = lines.len();
        let at = rng.below(len + 1);
        let most = 1 + rng.below(12);
        let span = rng.range(1, most).min(len - at.min(len));
        match rng.below(8) {
            0 | 1 => {
                lines.drain(at..at + span);
            }
            2 | 3 => {
                let n = rng.range(1, 6);
                let new: Lines = (0..n).map(|_| fresh(rng)).collect();
                lines.splice(at..at, new);
            }
            4 => {
                let new: Lines = (0..span.max(1)).map(|_| fresh(rng)).collect();
                lines.splice(at..at + span, new);
            }
            5 => {
                let block: Lines = lines[at..at + span].to_vec();
                let to = rng.below(lines.len() + 1);
                lines.splice(to..to, block);
            }
            6 => {
                let block: Lines = lines.drain(at..at + span).collect();
                let to = rng.below(lines.len() + 1);
                lines.splice(to..to, block);
            }
            _ => lines[at..at + span].reverse(),
        }
    }
    lines
}

/// The number of kinds [`case`] knows.
pub const KINDS: u32 = 13;

/// One pair of contents. `scale` multiplies the sizes; the embedded tests use 1.
pub fn case(kind: u32, seed: u64, scale: usize) -> (Vec<u8>, Vec<u8>) {
    let mut rng = Rng::new(seed ^ (u64::from(kind) << 40));
    let rng = &mut rng;
    let nl = |rng: &mut Rng| !rng.chance(20);
    match kind {
        // Independent sides over a few symbols.
        0 => {
            let alphabet = rng.range(1, 4);
            let (n, m) = (rng.below(400 * scale), rng.below(400 * scale));
            let (a, b) = (symbols(rng, n, alphabet), symbols(rng, m, alphabet));
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // An edited file over a few symbols.
        1 => {
            let alphabet = rng.range(1, 8);
            let n = rng.below(1500 * scale);
            let a = symbols(rng, n, alphabet);
            let edits = rng.range(1, 30);
            let b = edit(rng, &a, edits, &mut |r| symbol(r.below(alphabet + 2)));
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // The same line throughout.
        2 => {
            let (n, m) = (rng.below(300 * scale), rng.below(300 * scale));
            let mut a: Lines = vec![b"same".to_vec(); n];
            let mut b: Lines = vec![b"same".to_vec(); m];
            if rng.chance(30) {
                a.push(b"last".to_vec());
            }
            if rng.chance(30) {
                let at = rng.below(b.len() + 1);
                b.insert(at, b"odd".to_vec());
            }
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // A file reversed.
        3 => {
            let n = rng.below(600 * scale);
            let alphabet = if rng.chance(50) {
                n.max(1)
            } else {
                rng.range(2, 40)
            };
            let a: Lines = if alphabet >= n {
                (0..n).map(symbol).collect()
            } else {
                symbols(rng, n, alphabet)
            };
            let mut b = a.clone();
            b.reverse();
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // One very long line changed.
        4 => {
            let n = rng.below(20);
            let mut a = symbols(rng, n, 50);
            let width = rng.range(1000, 30_000 * scale);
            let long: Vec<u8> = (0..width).map(|i| b'a' + (i % 23) as u8).collect();
            let at = rng.below(a.len() + 1);
            a.insert(at, long.clone());
            let mut b = a.clone();
            let mut changed = long;
            let i = rng.below(changed.len());
            changed[i] = b'#';
            b[at] = changed;
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Line endings: some lines gain or lose a carriage return.
        5 => {
            let n = rng.below(200 * scale);
            let a = code(rng, n);
            let percent = [0, 5, 50, 100][rng.below(4)];
            let mut b = a.clone();
            for line in b.iter_mut() {
                if rng.chance(percent) {
                    line.push(b'\r');
                }
            }
            let edits = rng.below(4);
            let b = edit(rng, &b, edits, &mut |r| {
                let d = r.below(4);
                code_line(r, d)
            });
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Empty contents and the final line feed.
        6 => {
            let n = rng.below(4);
            let a = symbols(rng, n, 3);
            let b = if rng.chance(50) {
                a.clone()
            } else {
                let m = rng.below(4);
                symbols(rng, m, 3)
            };
            (join(&a, rng.chance(50)), join(&b, rng.chance(50)))
        }
        // Indented code, edited: the indent heuristic.
        7 => {
            let n = rng.range(5, 300 * scale);
            let a = code(rng, n);
            let edits = rng.range(1, 12);
            let b = edit(rng, &a, edits, &mut |r| {
                let d = r.below(5);
                code_line(r, d)
            });
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Lines that each occur about as often as the histogram's chain limit.
        8 => {
            let n = rng.range(200, 4000 * scale);
            let per = rng.range(20, 120);
            let alphabet = (n / per).max(2);
            let a = symbols(rng, n, alphabet);
            let edits = rng.range(1, 60);
            let b = edit(rng, &a, edits, &mut |r| symbol(r.below(alphabet + 5)));
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Long sides over two or three symbols: the Myers fallback and its heuristics.
        9 => {
            let alphabet = rng.range(2, 3);
            let n = rng.range(600, 2500 * scale);
            let a = symbols(rng, n, alphabet);
            let b = if rng.chance(50) {
                let m = rng.range(600, 2500 * scale);
                symbols(rng, m, alphabet)
            } else {
                let edits = rng.range(20, 400);
                edit(rng, &a, edits, &mut |r| symbol(r.below(alphabet)))
            };
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Long runs of matches between changes, over few symbols: good snakes.
        10 => {
            let alphabet = rng.range(2, 5);
            let mut a = Lines::new();
            let mut b = Lines::new();
            let runs = rng.range(5, 60 * scale);
            for _ in 0..runs {
                let run = rng.range(0, 90);
                let common = symbols(rng, run, alphabet);
                a.extend(common.iter().cloned());
                b.extend(common);
                let (x, y) = (rng.below(40), rng.below(40));
                a.extend(symbols(rng, x, alphabet));
                b.extend(symbols(rng, y, alphabet));
            }
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Blank lines of several spellings among a little text.
        11 => {
            let n = rng.below(200 * scale);
            let blanks: [&[u8]; 6] = [b"", b" ", b"\t", b"\r", b"    ", b"x"];
            let a: Lines = (0..n).map(|_| blanks[rng.below(6)].to_vec()).collect();
            let edits = rng.range(1, 10);
            let b = edit(rng, &a, edits, &mut |r| blanks[r.below(6)].to_vec());
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
        // Distinct lines between very frequent separators, edited.
        _ => {
            let n = rng.range(100, 1500 * scale);
            let mut a = Lines::new();
            for i in 0..n {
                match rng.below(5) {
                    0 => a.push(b"}".to_vec()),
                    1 => a.push(Vec::new()),
                    2 => a.push(b"    }".to_vec()),
                    _ => a.push(
                        format!(
                            "    stmt{}();",
                            if rng.chance(70) { i } else { rng.below(30) }
                        )
                        .into_bytes(),
                    ),
                }
            }
            let edits = rng.range(1, 80);
            let mut fresh = 0usize;
            let b = edit(rng, &a, edits, &mut |r| {
                fresh += 1;
                match r.below(4) {
                    0 => b"}".to_vec(),
                    1 => Vec::new(),
                    _ => format!("    new{fresh}();").into_bytes(),
                }
            });
            (join(&a, nl(rng)), join(&b, nl(rng)))
        }
    }
}

/// A digest of a list of hunks, for expected values too long to write out.
pub fn digest(hunks: &[(u32, u32, u32, u32)]) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for hunk in hunks {
        for v in [hunk.0, hunk.1, hunk.2, hunk.3] {
            for byte in v.to_le_bytes() {
                h ^= u64::from(byte);
                h = h.wrapping_mul(0x0000_0100_0000_01b3);
            }
        }
    }
    h
}

/// One commit of a test history of a single file.
pub struct TestCommit {
    /// Indices of earlier commits.
    pub parents: Vec<usize>,
    /// Committer time in seconds.
    pub time: i64,
    /// The file's content; `None` when the commit does not have the file.
    pub content: Option<Vec<u8>>,
}

fn commit(parents: &[usize], time: i64, content: Option<&str>) -> TestCommit {
    TestCommit {
        parents: parents.to_vec(),
        time,
        content: content.map(|s| s.as_bytes().to_vec()),
    }
}

/// Small histories written by hand; each is blamed at every commit that has the file.
pub fn fixed_histories() -> Vec<(&'static str, Vec<TestCommit>)> {
    vec![
        (
            "linear: the second commit changes the middle line",
            vec![
                commit(&[], 100, Some("one\ntwo\nthree\n")),
                commit(&[0], 200, Some("one\nTWO\nthree\n")),
                commit(&[1], 300, Some("one\nTWO\nthree\n")),
            ],
        ),
        (
            "a last line without a line feed changes when a line follows it",
            vec![
                commit(&[], 100, Some("one\ntwo")),
                commit(&[0], 200, Some("one\ntwo\nthree")),
            ],
        ),
        (
            "added, removed and added again",
            vec![
                commit(&[], 100, Some("a\nb\n")),
                commit(&[0], 200, None),
                commit(&[1], 300, Some("a\nb\nc\n")),
                commit(&[2], 400, Some("a\nB\nc\n")),
            ],
        ),
        (
            "a merge takes lines from both sides",
            vec![
                commit(&[], 100, Some("a\nb\nc\nd\ne\nf\n")),
                commit(&[0], 200, Some("a\nB1\nc\nd\ne\nf\n")),
                commit(&[0], 300, Some("a\nb\nc\nd\nE2\nf\n")),
                commit(&[1, 2], 400, Some("a\nB1\nc\nd\nE2\nf\n")),
                commit(&[3], 500, Some("a\nB1\nc\nnew\nd\nE2\nf\n")),
            ],
        ),
        (
            "a merge with its own change",
            vec![
                commit(&[], 100, Some("a\nb\nc\nd\n")),
                commit(&[0], 200, Some("a\nb\nc\nd\nleft\n")),
                commit(&[0], 200, Some("right\na\nb\nc\nd\n")),
                commit(&[1, 2], 300, Some("right\na\nmerge\nc\nd\nleft\n")),
            ],
        ),
        (
            "a merge equal to its second parent passes everything to it",
            vec![
                commit(&[], 100, Some("x\ny\n")),
                commit(&[0], 200, Some("x\ny\nfirst\n")),
                commit(&[0], 150, Some("x\nY\n")),
                commit(&[1, 2], 300, Some("x\nY\n")),
            ],
        ),
        (
            "two roots with different files, merged: the newer root's lines are left out",
            vec![
                commit(&[], 200, Some("a\nb\nc\n")),
                commit(&[], 100, Some("x\ny\nz\n")),
                commit(&[0, 1], 300, Some("a\nb\nx\ny\nm\n")),
            ],
        ),
        (
            "commits with the same time",
            vec![
                commit(&[], 100, Some("1\n2\n3\n4\n")),
                commit(&[0], 100, Some("1\n2a\n3\n4\n")),
                commit(&[0], 100, Some("1\n2\n3b\n4\n")),
                commit(&[1, 2], 100, Some("1\n2a\n3b\n4\n")),
                commit(&[3], 100, Some("0\n1\n2a\n3b\n4\n")),
            ],
        ),
        (
            "the file is new in a merge against one parent",
            vec![
                commit(&[], 100, None),
                commit(&[0], 200, Some("p\nq\n")),
                commit(&[0], 250, None),
                commit(&[2, 1], 300, Some("p\nq\nr\n")),
            ],
        ),
        (
            "repeated lines move",
            vec![
                commit(&[], 100, Some("}\n\n}\n\nfn a() {\n}\n")),
                commit(&[0], 200, Some("}\n\nfn b() {\n}\n\n}\n\nfn a() {\n}\n")),
                commit(&[1], 300, Some("fn b() {\n}\n\n}\n\nfn a() {\n}\n}\n")),
            ],
        ),
    ]
}

/// A random history of one file: merges, several roots, equal and skewed times, the
/// file deleted and added again.
pub fn history(seed: u64) -> Vec<TestCommit> {
    let mut rng = Rng::new(seed ^ 0x5eed_0000);
    let rng = &mut rng;
    let n = rng.range(4, 28);
    let mut unique = 0usize;
    let mut fresh = |r: &mut Rng| -> Vec<u8> {
        if r.chance(35) {
            return [&b"}"[..], b"", b"    }", b"x"][r.below(4)].to_vec();
        }
        unique += 1;
        format!("{}line {unique}", ["", "    ", "\t"][r.below(3)]).into_bytes()
    };
    let lines_of = |c: &Option<Vec<u8>>| -> Option<Lines> {
        c.as_ref().map(|b| {
            let mut v: Lines = b.split(|c| *c == b'\n').map(<[u8]>::to_vec).collect();
            if b.is_empty() || b.ends_with(b"\n") {
                v.pop();
            }
            v
        })
    };
    let mut out: Vec<TestCommit> = Vec::new();
    for i in 0..n {
        let roll = rng.below(100);
        let recent = |r: &mut Rng, len: usize| len - 1 - r.below(len.min(6));
        let parents: Vec<usize> = if i == 0 || roll < 4 {
            Vec::new()
        } else if roll < 70 || i < 2 {
            vec![recent(rng, i)]
        } else {
            let a = recent(rng, i);
            let mut b = recent(rng, i);
            if b == a {
                b = if a == 0 { 1 } else { a - 1 };
            }
            vec![a, b]
        };
        let time = match parents.iter().map(|p| out[*p].time).max() {
            Some(t) => t + [0, 0, 0, 1, 1, 2, 7, -3][rng.below(8)],
            None => 1000 + rng.below(4) as i64 + if i == 0 { 0 } else { out[i - 1].time - 1000 },
        };
        let first = parents
            .first()
            .map(|p| lines_of(&out[*p].content))
            .unwrap_or(None);
        let content: Option<Lines> = if parents.len() > 1 {
            let other = lines_of(&out[parents[1]].content);
            match (rng.below(10), first, other) {
                (0..=2, first, _) => first,
                (3..=5, _, other) => other,
                (6..=7, Some(a), Some(b)) => {
                    let (x, y) = (rng.below(a.len() + 1), rng.below(b.len() + 1));
                    Some([&a[..x], &b[y..]].concat())
                }
                (_, Some(a), _) => {
                    let edits = rng.range(1, 3);
                    Some(edit(rng, &a, edits, &mut fresh))
                }
                (_, None, other) => other,
            }
        } else {
            match (first, rng.below(100)) {
                (None, roll) => {
                    if roll < 40 || parents.is_empty() {
                        let len = rng.below(20);
                        Some((0..len).map(|_| fresh(rng)).collect())
                    } else {
                        None
                    }
                }
                (Some(_), 0..=4) => None,
                (Some(a), 5..=59) => {
                    let edits = rng.range(1, 4);
                    Some(edit(rng, &a, edits, &mut fresh))
                }
                (Some(a), _) => Some(a),
            }
        };
        let final_newline = !rng.chance(10);
        out.push(TestCommit {
            parents,
            time,
            content: content.map(|c| join(&c, final_newline)),
        });
    }
    out
}
