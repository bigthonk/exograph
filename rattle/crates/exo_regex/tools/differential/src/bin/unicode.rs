fn all() -> String { (0..=0x10FFFFu32).filter_map(char::from_u32).collect() }
fn set_theirs(p: &str, hay: &str) -> Option<Vec<(usize,usize)>> {
    let r = regex::Regex::new(p).ok()?;
    Some(r.find_iter(hay).map(|m| (m.start(), m.end())).collect())
}
fn set_ours(p: &str, hay: &str) -> Option<Vec<(usize,usize)>> {
    let r = exo_regex::Regex::new(p).ok()?;
    Some(r.find_iter(hay).map(|m| (m.start(), m.end())).collect())
}
fn main() {
    let hay = all();
    let dir = std::env::args().nth(1).unwrap();
    let pv = std::fs::read_to_string(format!("{dir}/property_values.rs")).unwrap();
    let pn = std::fs::read_to_string(format!("{dir}/property_names.rs")).unwrap();
    let mut pats: Vec<String> = vec![r"\w+".into(), r"\d+".into(), r"\s+".into(), r"\W+".into(), r"\D+".into(), r"\S+".into(), r"(?i)[a-z]+".into(), r"(?i)\p{Lu}+".into(), r"(?i)\p{Greek}+".into(), r"(?i)[^\pL]+".into(), r"\b".into(), r"\B".into(), r"[[:alpha:]]+".into(), ".+".into(), r"(?i)\w+".into(), r"(?i)\W+".into(), r"\p{Any}+".into(), r"\p{Assigned}+".into()];
    let mut names = std::collections::BTreeSet::new();
    for line in pv.lines().chain(pn.lines()) {
        let parts: Vec<&str> = line.split('"').collect();
        if parts.len() == 5 { names.insert(parts[1].to_string()); names.insert(parts[3].to_string()); }
    }
    for n in &names {
        pats.push(format!(r"\p{{{n}}}+"));
        pats.push(format!(r"\p{{gc={n}}}+"));
        pats.push(format!(r"\p{{sc={n}}}+"));
        pats.push(format!(r"\p{{scx={n}}}+"));
    }
    let (mut same, mut unsupported, mut botherr, mut bad) = (0, 0, 0, 0);
    let mut unsup = vec![];
    for p in &pats {
        let t = set_theirs(p, &hay);
        let o = set_ours(p, &hay);
        match (t, o) {
            (None, None) => botherr += 1,
            (Some(_), None) => { unsupported += 1; unsup.push(p.clone()); }
            (None, Some(_)) => { bad += 1; println!("OURS ACCEPTS {p}"); }
            (Some(a), Some(b)) => if a == b { same += 1 } else { bad += 1; println!("DIFF {p}: {} vs {}", a.len(), b.len()); }
        }
    }
    println!("same {same} unsupported {unsupported} botherr {botherr} bad {bad}");
    println!("unsupported sample: {:?}", &unsup.iter().filter(|p| !p.contains('=')).take(400).collect::<Vec<_>>());
    // case folding, every character
    let mut foldbad = 0; let mut stdbad = 0;
    for c in hay.chars() {
        let mut k = reference_fold(c);
        k.retain(|d| *d != c);
        let o = exo_regex::case_fold_partners(c);
        if k != o { foldbad += 1; if foldbad < 5 { println!("FOLD {c:?} {k:?} {o:?}"); } }
        if c.is_alphabetic() != exo_regex::is_alphabetic(c) || c.is_alphanumeric() != exo_regex::is_alphanumeric(c) || c.is_whitespace() != exo_regex::is_whitespace(c) { stdbad += 1; if stdbad < 5 { println!("STD {c:?} {:X}", c as u32); } }
    }
    println!("fold mismatches {foldbad}, std (other Unicode version) mismatches {stdbad}");
    // nesting
    for n in [1usize, 100, 249, 250, 251, 300, 2045] {
        for (open, close, mid) in [("(", ")", "a"), ("(?:", ")", "a"), ("[", "]", "a"), ("[a", "]", "b"), ("", "*", "a"), ("(a|", ")", "b"), ("(a", ")", "b"), ("[a&&", "]", "b"), ("", "{1}", "a")] {
            let p = format!("{}{}{}", open.repeat(n), mid, close.repeat(n));
            let t = regex::Regex::new(&p).is_ok();
            let o = exo_regex::Regex::new(&p).is_ok();
            if t != o { println!("NEST {n} {open:?}: theirs {t} ours {o}"); }
        }
        let p = format!("[a{}]", "--b".repeat(n));
        let (t, o) = (regex::Regex::new(&p).is_ok(), exo_regex::Regex::new(&p).is_ok());
        if t != o { println!("NEST ops {n}: theirs {t} ours {o}"); }
        let p = format!("a{}", "|a".repeat(n));
        let (t, o) = (regex::Regex::new(&p).is_ok(), exo_regex::Regex::new(&p).is_ok());
        if t != o { println!("ALT {n}: theirs {t} ours {o}"); }
    }
    // escape
    let s: String = (0u8..128).map(|b| b as char).chain("é語".chars()).collect();
    assert_eq!(regex::escape(&s), exo_regex::escape(&s));
    println!("done");
}
fn reference_fold(c: char) -> Vec<char> {
    use regex_syntax::hir::{ClassUnicode, ClassUnicodeRange};
    let mut k = ClassUnicode::new([ClassUnicodeRange::new(c, c)]);
    k.case_fold_simple();
    let mut out = vec![];
    for r in k.ranges() { for d in r.start()..=r.end() { out.push(d); } }
    out
}
