use std::fmt::Write;
struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0 }
    fn below(&mut self, n: usize) -> usize { (self.next() % n as u64) as usize }
    fn pick<'a, T>(&mut self, v: &'a [T]) -> &'a T { &v[self.below(v.len())] }
}
#[derive(Clone, Copy, Debug)]
struct Fl { i: bool, m: bool }
fn theirs(p: &str, f: Fl) -> Result<regex::Regex, regex::Error> {
    regex::RegexBuilder::new(p).case_insensitive(f.i).multi_line(f.m).build()
}
fn ours(p: &str, f: Fl) -> Result<exo_regex::Regex, exo_regex::Error> {
    exo_regex::RegexBuilder::new(p).case_insensitive(f.i).multi_line(f.m).program_limit(2_000_000).build()
}
struct Stats { compiled: usize, both_err: usize, checks: usize, bad: usize, unsupported: usize, msg_same: usize, msg_diff: usize, out: String }
fn check(p: &str, f: Fl, hays: &[&str], st: &mut Stats) {
    let t = theirs(p, f);
    let o = ours(p, f);
    match (&t, &o) {
        (Err(te), Err(oe)) => {
            st.both_err += 1;
            if te.to_string() == oe.to_string() { st.msg_same += 1 } else {
                st.msg_diff += 1;
                if st.msg_diff <= 40 { writeln!(st.out, "MSG {p:?}\n--theirs:\n{te}\n--ours:\n{oe}").unwrap(); }
            }
            return;
        }
        (Ok(_), Err(e)) => {
            if matches!(e.kind(), exo_regex::ErrorKind::UnicodePropertyNotFound) { st.unsupported += 1; return; }
            st.bad += 1; writeln!(st.out, "OURS-ERR {p:?} {f:?}: {e}").unwrap(); return;
        }
        (Err(e), Ok(_)) => { st.bad += 1; writeln!(st.out, "THEIRS-ERR {p:?} {f:?}: {e}").unwrap(); return; }
        _ => {}
    }
    st.compiled += 1;
    let (t, o) = (t.unwrap(), o.unwrap());
    for h in hays {
        st.checks += 1;
        let a: Vec<(usize, usize)> = t.find_iter(h).map(|m| (m.start(), m.end())).collect();
        let b: Vec<(usize, usize)> = o.find_iter(h).map(|m| (m.start(), m.end())).collect();
        if a != b { st.bad += 1; if st.bad < 60 { writeln!(st.out, "DIFF {p:?} {f:?} on {h:?}: theirs {a:?} ours {b:?}").unwrap(); } continue; }
        if t.is_match(h) != o.is_match(h) { st.bad += 1; writeln!(st.out, "ISMATCH {p:?} {f:?} on {h:?}").unwrap(); }
        for (at, _) in h.char_indices().chain([(h.len(), ' ')]) {
            let a = t.find_at(h, at).map(|m| (m.start(), m.end()));
            let b = o.find_at(h, at).map(|m| (m.start(), m.end()));
            if a != b { st.bad += 1; if st.bad < 60 { writeln!(st.out, "FINDAT {p:?} {f:?} on {h:?} at {at}: theirs {a:?} ours {b:?}").unwrap(); } break; }
        }
    }
}
const PIECES: &[&str] = &["abc","abcd","price","Quote","x","ab","_id","é","größe","σοφός","k","s",r"\.",r"\(",r"\)",r"\[",r"\\",r"\{",r"\}",r"\t"," ","::","->",r"\+",".",r"\w",r"\d",r"\s",r"\S",r"\W",r"\D","[a-c]","[^x]",r"[\]a]","[]x]",r"\pL",r"\p{Lu}",r"\P{Ll}",r"\p{Greek}","^","$",r"\b",r"\B",r"\A",r"\z",r"\<",r"\>",r"\b{start}",r"\b{end}",r"\b{start-half}",r"\b{end-half}","(?i)","(?s)","(?m)","(?U)","(?-i)","(?R)","(?x)","(?-u:a)","[[:alpha:]]","[a-z&&[^aeiou]]","[\\w--\\d]","[a-c~~b-d]","a|b","","\n","\r",r"\n",r"\x41",r"\u{3c3}","[α-ω]","[^\\n]","K","S","ſ","\u{212A}","ß","ǆ","ǅ","İ","ı","[k]","[^k]","[s-t]", r"[[:^digit:]]", r"[\d\s]", r"[\W]", r"\PL"];
const REPS: &[&str] = &["","","","","","*","+","?","{2}","{0,2}","{1,}","*?","+?","??","{1}","{0}","{2,3}?","{,2}","{ 1 }"];
fn gen_concat(rng: &mut Rng, depth: usize) -> String {
    let mut out = String::new();
    for _ in 0..1 + rng.below(4) {
        if depth < 3 && rng.below(5) == 0 {
            let open = *rng.pick(&["(", "(?:", "(?i:", "(?-i:", "(?s:", "(?m:", "(?U:", "(?x: ", "(?R:", "(?-u:"]);
            out.push_str(open); out.push_str(&gen_alt(rng, depth + 1)); out.push(')'); out.push_str(rng.pick(REPS));
        } else {
            out.push_str(rng.pick(PIECES)); out.push_str(rng.pick(REPS));
        }
    }
    out
}
fn gen_alt(rng: &mut Rng, depth: usize) -> String {
    let mut out = gen_concat(rng, depth);
    while rng.below(4) == 0 { out.push('|'); out.push_str(&gen_concat(rng, depth)); }
    out
}
const WORDS: &[&str] = &["abc","abcd","ABC","price","PRICE","quote","Quote","x","ab","_id","é","É","GRÖSSE","größe","Größe","σοφός","ΣΟΦΌΣ","σοφόσ","k","\u{212A}","s","ſ",".","(",")","[","\\","{","}","\t"," ","::","->","+","7","abcabc","xx","\n","\r\n","\r","a","b","c","d","A","K","S","ß","ǆ","ǅ","Ǆ","İ","ı","e\u{301}","٣","語","\u{1F600}","_","-","aa","bb"];
fn main() {
    let mut st = Stats { compiled: 0, both_err: 0, checks: 0, bad: 0, unsupported: 0, msg_same: 0, msg_diff: 0, out: String::new() };
    let mut rng = Rng(0x1234_5678_9ABC_DEF1);
    let lines: Vec<String> = (0..150).map(|_| (0..rng.below(8)).map(|_| *rng.pick(WORDS)).collect::<String>()).collect();
    let hays: Vec<&str> = lines.iter().map(|s| s.as_str()).collect();
    let extra = std::fs::read_to_string(std::env::args().nth(1).unwrap()).unwrap();
    for line in extra.lines() {
        if line.is_empty() { continue; }
        let p = line.replace("\\N", "\n");
        for f in [Fl{i:false,m:false}, Fl{i:true,m:false}, Fl{i:false,m:true}, Fl{i:true,m:true}] { check(&p, f, &hays, &mut st); }
    }
    let n: usize = std::env::args().nth(2).unwrap().parse().unwrap();
    for _ in 0..n {
        let p = gen_alt(&mut rng, 0);
        let f = Fl { i: rng.below(2) == 0, m: rng.below(2) == 0 };
        let pick: Vec<&str> = (0..25).map(|_| *rng.pick(&hays)).collect();
        check(&p, f, &pick, &mut st);
    }
    let alphabet: Vec<char> = r"aabbc(|)[]{}*+?\.^$-,:<>!=#&~ 0123PpxiUusmdwSbBAzté".chars().collect();
    let nl = ["", "a", "ab", "abc", "aabb", "abab", "a.b", "a(b)c", "[ab]", "a{2}", "a\\b", "ab c", "aab bc", "abcabc", "xabcx", "é", "abé", "tab\tc", "a-b,c", "<a>", "a|b", "a*b+c?", "0123", "p{L}", "P"];
    for _ in 0..n * 4 {
        let p: String = (0..1 + rng.below(10)).map(|_| *rng.pick(&alphabet)).collect();
        let f = Fl { i: rng.below(2) == 0, m: rng.below(2) == 0 };
        check(&p, f, &nl, &mut st);
    }
    println!("{}", st.out);
    println!("compiled {} both_err {} (msg same {} diff {}) unsupported {} checks {} BAD {}", st.compiled, st.both_err, st.msg_same, st.msg_diff, st.unsupported, st.checks, st.bad);
}
