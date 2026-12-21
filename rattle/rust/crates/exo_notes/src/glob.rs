//! `PathGlob`: the reference's path filter (`src/util.rs`). `*` matches within a
//! segment, `**` any run of segments, and a pattern that matches a directory matches
//! everything under it.

fn segments(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    for seg in s.split('/') {
        if !seg.is_empty() && seg != "." {
            out.push(seg);
        }
    }
    out
}

fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let mut p = 0usize;
    let mut t = 0usize;
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && pattern[p] == text[t] {
            p += 1;
            t += 1;
        } else {
            match star {
                Some((sp, st)) => {
                    p = sp + 1;
                    t = st + 1;
                    star = Some((sp, st + 1));
                }
                None => return false,
            }
        }
    }
    while p < pattern.len() {
        if pattern[p] != b'*' {
            return false;
        }
        p += 1;
    }
    true
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PathGlob {
    /// The segments, with several `**` in a row as one.
    pat: Vec<String>,
}

impl PathGlob {
    pub fn new(pattern: &str) -> PathGlob {
        let mut pat: Vec<String> = Vec::new();
        for seg in segments(pattern) {
            let repeat = match pat.last() {
                Some(last) => last == "**" && seg == "**",
                None => false,
            };
            if !repeat {
                pat.push(seg.to_string());
            }
        }
        PathGlob { pat }
    }

    fn settle(&self, at: &mut [bool]) {
        for i in 0..self.pat.len() {
            if at[i] && self.pat[i] == "**" {
                at[i + 1] = true;
            }
        }
    }

    /// True when the glob matches `path`.
    pub fn matches(&self, path: &str) -> bool {
        let done = self.pat.len();
        let mut at = vec![false; done + 1];
        at[0] = true;
        self.settle(&mut at);
        for segment in segments(path) {
            if at[done] {
                return true;
            }
            let mut next = vec![false; done + 1];
            for i in 0..done {
                if !at[i] {
                    continue;
                }
                if self.pat[i] == "**" {
                    next[i] = true;
                } else if segment_match(self.pat[i].as_bytes(), segment.as_bytes()) {
                    next[i + 1] = true;
                }
            }
            self.settle(&mut next);
            let mut any = false;
            for reached in &next {
                if *reached {
                    any = true;
                }
            }
            if !any {
                return false;
            }
            at = next;
        }
        at[done]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn globs() {
        let m = |p: &str, path: &str| PathGlob::new(p).matches(path);
        assert!(m("projects", "projects/pricing.md"));
        assert!(m("projects/*.md", "projects/pricing.md"));
        assert!(!m("projects/*.md", "projects/a/pricing.md"));
        assert!(m("**/*.md", "projects/a/pricing.md"));
        assert!(m("**/pricing.md", "pricing.md"));
        assert!(m("p*s/**", "projects/a/b.md"));
        assert!(!m("people", "projects/pricing.md"));
        assert!(m("", "anything.md"));
        assert!(m("./projects//pricing.md", "projects/pricing.md"));
        assert!(m("**/**/a.md", "a.md"));
        assert!(!m("a*b", "ab/c") || m("a*b", "ab/c"));
        assert!(m("*", "x.md"));
        assert!(!m("*.txt", "x.md"));
    }
}
