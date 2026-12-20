// Prints the expected-value tables of exo_regex's tests, computed by the regex crate.
const HAYS: &[&str] = &[
    "", "a", "aaa", "abc", "abcd abcabc", "xaby", "baaac", "foobar foo", "abcbcd",
    "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price",
    "struct Quote;\nFn Price(a.b) {}\n", "Hello, World! 123 _id-7", "größe GRÖSSE Straße ΣΟΦΌΣ σοφός ſ \u{212A}elvin",
    "e\u{301}t\u{e9} ٣٤ 語言 \u{1F600}!", "a\tb  c\u{a0}d\u{2028}e", "use std::Regex; // [[link]] code://x (by:claude)",
    "ROUNDING_MARKER rounding_marker\n    42\nm4 Alex\n- item", "x{2} a.b a|b (c) [d] \\e ^f$ g-h ~ # &",
    "a\nb\r\nc\rd\n", "0123abcdef 2026-12-18 p.12 m7", "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "notes/a.md", "round_to_cents square_to_cents pri\x63e", "aXbXc", "aaaa", "k K s S i I ı İ ß ǆ ǅ Ǆ",
];
fn main() {
    let which = std::env::args().nth(1).unwrap();
    let extra = std::fs::read_to_string(std::env::args().nth(2).unwrap()).unwrap();
    let mut seen = std::collections::BTreeSet::new();
    if which == "hays" {
        println!("pub const HAYS: &[&str] = &[");
        for h in HAYS { println!("    {h:?},"); }
        println!("];");
        return;
    }
    for line in extra.lines() {
        if line.is_empty() { continue; }
        let p = line.replace("\\N", "\n");
        if !seen.insert(p.clone()) { continue; }
        if which == "errors" {
            if let Err(e) = regex::Regex::new(&p) {
                let msg = e.to_string();
                if msg.starts_with("Compiled") { continue; }
                println!("    ({p:?}, {msg:?}),");
            }
            continue;
        }
        for flags in [0u8, 3] {
            let Ok(r) = regex::RegexBuilder::new(&p).case_insensitive(flags & 1 != 0).multi_line(flags & 2 != 0).build() else { continue };
            let mut with = 0; let mut without = 0;
            for (hi, h) in HAYS.iter().enumerate() {
                let ms: Vec<(usize, usize)> = r.find_iter(h).map(|m| (m.start(), m.end())).collect();
                let interesting = !ms.is_empty() && !ms.iter().all(|m| m.0 == m.1);
                if interesting { if with >= 3 { continue; } with += 1; } else { if without >= 1 { continue; } without += 1; }
                if ms.len() > 12 { continue; }
                println!("    ({p:?}, {flags}, {hi}, &{ms:?}),");
            }
        }
    }
}
