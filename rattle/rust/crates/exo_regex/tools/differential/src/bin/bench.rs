use std::time::Instant;
fn main() {
    let src = include_str!("../../../../../exo_search/src/hits.rs");
    // Give the positive patterns examples even when the source changes.
    let text = format!("{src}\n    let price = self.regex; // xyz alice@example.test\nfn price_in_cents() {{}}\n").repeat(30);
    println!("text {} KiB, {} lines", text.len() / 1024, text.lines().count());
    for p in ["price", r"fn\s+\w+\(", r"(?i)regex", "zzzzqq", r"\bself\b", r"^\s+let", "[a-z]+_[a-z]+_[a-z]+", r"\w+@\w+", ".*x.*y.*z"] {
        for ci in [false, true] {
            let t = regex::RegexBuilder::new(p).case_insensitive(ci).multi_line(true).build().unwrap();
            let o = exo_regex::RegexBuilder::new(p).case_insensitive(ci).multi_line(true).build().unwrap();
            let s = Instant::now(); let a = text.lines().filter(|l| t.is_match(l)).count(); let ta = s.elapsed();
            let mut sc = exo_regex::Scratch::new();
            let s = Instant::now(); let b = text.lines().filter(|l| o.is_match_with(&mut sc, l)).count(); let tb = s.elapsed();
            let s = Instant::now(); let c = o.find_iter(&text).count(); let tc = s.elapsed();
            let s = Instant::now(); let d = t.find_iter(&text).count(); let td = s.elapsed();
            assert_eq!(a, b); assert_eq!(c, d);
            if p == "zzzzqq" {
                assert_eq!((a, c), (0, 0));
            } else {
                assert!(a > 0 && c > 0, "no example for {p}");
            }
            println!("{p:24} ci={ci:5} lines: regex {ta:>10.2?} exo {tb:>10.2?} | whole: regex {td:>10.2?} exo {tc:>10.2?} ({c} matches)");
        }
    }
}
