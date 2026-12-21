// Writes src/tables.rs of exo_regex to standard output, from the Unicode tables of
// regex-syntax. Argument: the path of regex-syntax's src/unicode_tables directory.
use regex_syntax::hir::{Class, ClassUnicode, ClassUnicodeRange, HirKind};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

type R = Vec<(u32, u32)>;

fn try_cls(p: &str) -> Option<R> {
    let h = regex_syntax::Parser::new().parse(p).ok()?;
    match h.kind() {
        HirKind::Class(Class::Unicode(c)) => Some(
            c.ranges().iter().map(|r| (r.start() as u32, r.end() as u32)).collect(),
        ),
        // an empty class or a single char prints differently
        HirKind::Literal(l) => {
            let s = std::str::from_utf8(&l.0).unwrap();
            let c = s.chars().next().unwrap() as u32;
            Some(vec![(c, c)])
        }
        _ => Some(vec![]),
    }
}
fn cls(p: &str) -> R {
    try_cls(p).unwrap_or_else(|| panic!("{p}"))
}
fn members(r: &R) -> BTreeSet<u32> {
    r.iter().flat_map(|(a, b)| *a..=*b).filter(|c| !(0xD800..=0xDFFF).contains(c)).collect()
}
fn ranges(s: &BTreeSet<u32>) -> R {
    let mut out: R = vec![];
    for &c in s {
        // do not join across the surrogate gap by accident: fine either way
        match out.last_mut() {
            Some(last) if last.1 + 1 == c => last.1 = c,
            _ => out.push((c, c)),
        }
    }
    out
}
fn emit<T: AsRef<str>>(out: &mut String, items: &[T]) {
    let mut line = String::from("   ");
    for it in items {
        let it = it.as_ref();
        if line.len() + 1 + it.len() + 1 > 99 {
            out.push_str(&line);
            out.push('\n');
            line = String::from("   ");
        }
        line.push(' ');
        line.push_str(it);
        line.push(',');
    }
    if line.len() > 3 {
        out.push_str(&line);
        out.push('\n');
    }
}
fn emit_ranges(out: &mut String, name: &str, doc: &str, r: &R) {
    writeln!(out, "/// {doc}").unwrap();
    writeln!(out, "pub const {name}: &[(u32, u32)] = &[").unwrap();
    let items: Vec<String> = r.iter().map(|(a, b)| format!("({a:#X}, {b:#X})")).collect();
    emit(out, &items);
    writeln!(out, "];\n").unwrap();
}
/// (normalized alias, canonical) pairs of one property in property_values.rs
fn values(src: &str, prop: &str) -> Vec<(String, String)> {
    let start = src.find(&format!("\"{prop}\",\n")).unwrap();
    let rest = &src[start..];
    let end = rest.find("\n        ],").unwrap();
    let mut out = vec![];
    for line in rest[..end].lines().skip(2) {
        let parts: Vec<&str> = line.split('"').collect();
        assert_eq!(parts.len(), 5, "{line}");
        out.push((parts[1].to_string(), parts[3].to_string()));
    }
    out
}

fn main() {
    let dir = std::env::args().nth(1).unwrap();
    let pv = std::fs::read_to_string(format!("{dir}/property_values.rs")).unwrap();
    let pn = std::fs::read_to_string(format!("{dir}/property_names.rs")).unwrap();
    let mut out = String::new();
    out.push_str("//! Unicode data for the classes and the case folding of the engine.\n//!\n//! GENERATED, do not edit: written by the generator described in NOTES.md from the tables\n//! of regex-syntax 0.8.12 (Unicode 16.0.0), the version the Rust reference links. Every\n//! table is sorted by code point.\n\n");
    out.push_str("/// The Unicode version of every table in this file.\npub const UNICODE_VERSION: (u8, u8, u8) = (16, 0, 0);\n\n");

    // ---- general category
    let leaves = [
        "Lu", "Ll", "Lt", "Lm", "Lo", "Mn", "Mc", "Me", "Nd", "Nl", "No", "Pc", "Pd", "Ps", "Pe",
        "Pi", "Pf", "Po", "Sm", "Sc", "Sk", "So", "Zs", "Zl", "Zp", "Cc", "Cf", "Co", "Cn",
    ];
    // Cs has no scalar values. Give surrogates the id of Cn's neighbour: their own id.
    let cs_id = leaves.len() as u8;
    let mut cat = vec![255u8; 0x110000];
    let mut leaf_sets: Vec<BTreeSet<u32>> = vec![];
    for (i, l) in leaves.iter().enumerate() {
        let m = members(&cls(&format!(r"\p{{gc={l}}}")));
        for &c in &m {
            assert_eq!(cat[c as usize], 255, "{l} overlaps at {c:X}");
            cat[c as usize] = i as u8;
        }
        leaf_sets.push(m);
    }
    for c in 0xD800..=0xDFFF {
        assert_eq!(cat[c], 255);
        cat[c] = cs_id;
    }
    assert!(cat.iter().all(|c| *c != 255), "the categories cover every code point");
    let mut part: Vec<String> = vec![];
    let mut n = 0;
    for c in 0..0x110000usize {
        if c == 0 || cat[c] != cat[c - 1] {
            part.push(format!("({c:#X}, {})", cat[c]));
            n += 1;
        }
    }
    writeln!(out, "/// The short names of the general categories, by id.").unwrap();
    writeln!(out, "pub const GC_SHORT: &[&str] = &[").unwrap();
    let mut names: Vec<String> = leaves.iter().map(|l| format!("\"{l}\"")).collect();
    names.push("\"Cs\"".into());
    emit(&mut out, &names);
    writeln!(out, "];\n").unwrap();
    writeln!(out, "/// The general category of every code point: entry `(start, id)` gives category `id`\n/// to the code points from `start` up to the next entry's start ({n} entries).").unwrap();
    writeln!(out, "pub const GENERAL_CATEGORY: &[(u32, u8)] = &[").unwrap();
    emit(&mut out, &part);
    writeln!(out, "];\n").unwrap();
    // values
    let mut gcv: BTreeMap<String, u32> = BTreeMap::new();
    for (alias, canon) in values(&pv, "General_Category") {
        let Some(r) = try_cls(&format!(r"\p{{gc={canon}}}")) else {
            eprintln!("gc value without a table: {canon}");
            continue;
        };
        let m = members(&r);
        let mut mask = 0u32;
        let mut covered = BTreeSet::new();
        for (i, s) in leaf_sets.iter().enumerate() {
            if !s.is_empty() && s.is_subset(&m) {
                mask |= 1 << i;
                covered.extend(s.iter().copied());
            }
        }
        if covered != m { let d: Vec<_> = m.symmetric_difference(&covered).take(5).collect(); panic!("{canon} {:X?} {} {}", d, covered.len(), m.len()); }
        if canon == "Surrogate" { mask = 1 << cs_id; }
        if canon == "Other" { mask |= 1 << cs_id; }
        assert!(mask != 0, "{canon}");
        gcv.insert(alias, mask);
    }
    writeln!(out, "/// The values of General_Category by normalized name: bit `id` of the mask is set for\n/// each category the value covers.").unwrap();
    writeln!(out, "pub const GC_VALUES: &[(&str, u32)] = &[").unwrap();
    let items: Vec<String> = gcv.iter().map(|(a, m)| format!("(\"{a}\", {m:#X})")).collect();
    emit(&mut out, &items);
    writeln!(out, "];\n").unwrap();

    // ---- scripts
    let mut canon_ids: BTreeMap<String, u8> = BTreeMap::new();
    let mut script = vec![0u8; 0x110000];
    let mut sv: BTreeMap<String, u8> = BTreeMap::new();
    for (alias, canon) in values(&pv, "Script") {
        let id = match canon_ids.get(&canon) {
            Some(id) => *id,
            None => {
                let Some(r) = try_cls(&format!(r"\p{{sc={canon}}}")) else {
                    eprintln!("script without a table: {canon}");
                    continue;
                };
                let id = canon_ids.len() as u8 + 1;
                for c in members(&r) {
                    assert_eq!(script[c as usize], 0);
                    script[c as usize] = id;
                }
                canon_ids.insert(canon.clone(), id);
                id
            }
        };
        sv.insert(alias, id);
    }
    let mut part: Vec<String> = vec![];
    for c in 0..0x110000usize {
        if c == 0 || script[c] != script[c - 1] {
            part.push(format!("({c:#X}, {})", script[c]));
        }
    }
    writeln!(out, "/// The script of every code point, in the form of [`GENERAL_CATEGORY`]. Id 0 is \"no\n/// script known to the tables\" ({} entries, {} scripts).", part.len(), canon_ids.len()).unwrap();
    writeln!(out, "pub const SCRIPT: &[(u32, u8)] = &[").unwrap();
    emit(&mut out, &part);
    writeln!(out, "];\n").unwrap();
    writeln!(out, "/// The values of Script by normalized name, with their id in [`SCRIPT`].").unwrap();
    writeln!(out, "pub const SCRIPT_VALUES: &[(&str, u8)] = &[").unwrap();
    let items: Vec<String> = sv.iter().map(|(a, m)| format!("(\"{a}\", {m})")).collect();
    emit(&mut out, &items);
    writeln!(out, "];\n").unwrap();

    // ---- boolean properties
    emit_ranges(&mut out, "WHITE_SPACE", "White_Space, which is also `\\s`.", &cls(r"\p{White_Space}"));
    assert_eq!(cls(r"\s"), cls(r"\p{White_Space}"));
    assert_eq!(cls(r"\d"), cls(r"\p{Nd}"));
    let alpha = members(&cls(r"\p{Alphabetic}"));
    let base = members(&cls(r"[\p{L}\p{Nl}]"));
    assert!(base.is_subset(&alpha));
    let other: BTreeSet<u32> = alpha.difference(&base).copied().collect();
    emit_ranges(&mut out, "OTHER_ALPHABETIC", "Alphabetic without the letters (L) and the letter numbers (Nl).", &ranges(&other));
    let lower = members(&cls(r"\p{Lowercase}"));
    let base = members(&cls(r"\p{Ll}"));
    assert!(base.is_subset(&lower));
    let other: BTreeSet<u32> = lower.difference(&base).copied().collect();
    emit_ranges(&mut out, "OTHER_LOWERCASE", "Lowercase without the lowercase letters (Ll).", &ranges(&other));
    let upper = members(&cls(r"\p{Uppercase}"));
    let base = members(&cls(r"\p{Lu}"));
    assert!(base.is_subset(&upper));
    let other: BTreeSet<u32> = upper.difference(&base).copied().collect();
    emit_ranges(&mut out, "OTHER_UPPERCASE", "Uppercase without the uppercase letters (Lu).", &ranges(&other));
    // \w
    let word = members(&cls(r"\w"));
    let derived = members(&cls(r"[\p{Alphabetic}\p{M}\p{Nd}\p{Pc}\x{200C}\x{200D}]"));
    assert_eq!(word, derived, "\\w is Alphabetic, M, Nd, Pc and Join_Control");

    // ---- case folding
    let mut pairs: Vec<(u32, u32)> = vec![];
    for c in 0..=0x10FFFFu32 {
        if let Some(ch) = char::from_u32(c) {
            let mut k = ClassUnicode::new([ClassUnicodeRange::new(ch, ch)]);
            k.case_fold_simple();
            for r in k.ranges() {
                for d in r.start() as u32..=r.end() as u32 {
                    if d != c {
                        pairs.push((c, d));
                    }
                }
            }
        }
    }
    // runs: (lo, hi, stride, delta)
    let mut runs: Vec<(u32, u32, u32, i64)> = vec![];
    let mut used = vec![false; pairs.len()];
    for i in 0..pairs.len() {
        if used[i] { continue; }
        used[i] = true;
        let (c0, d0) = pairs[i];
        let delta = d0 as i64 - c0 as i64;
        // try stride 1 then 2: pick the longer
        let mut best: (u32, Vec<usize>) = (1, vec![]);
        for stride in [1u32, 2] {
            let mut taken = vec![];
            let mut want = c0 + stride;
            let mut j = i + 1;
            while j < pairs.len() && pairs[j].0 <= want {
                if !used[j] && pairs[j].0 == want && pairs[j].1 as i64 - pairs[j].0 as i64 == delta {
                    taken.push(j);
                    want += stride;
                }
                j += 1;
            }
            if taken.len() > best.1.len() { best = (stride, taken); }
        }
        let hi = c0 + best.0 * best.1.len() as u32;
        for j in &best.1 { used[*j] = true; }
        let stride = if best.1.is_empty() { 1 } else { best.0 };
        runs.push((c0, hi, stride, delta));
    }
    // check: expanding the runs gives the pairs
    let mut back: Vec<(u32, u32)> = vec![];
    for &(lo, hi, stride, delta) in &runs {
        let mut c = lo;
        while c <= hi { back.push((c, (c as i64 + delta) as u32)); c += stride; }
    }
    back.sort();
    assert_eq!(back, pairs);
    writeln!(out, "/// Simple case folding as pairs of equivalent characters: for a run `(lo, hi, stride,\n/// delta)`, each `c` of `lo, lo + stride, ..= hi` is equivalent to `c + delta`. Both directions\n/// of every pair are present, and each class of equivalent characters is complete: a character\n/// is listed with every other member of its class ({} pairs in {} runs, sorted by `lo`).", pairs.len(), runs.len()).unwrap();
    writeln!(out, "pub const CASE_FOLD: &[(u32, u32, u32, i32)] = &[").unwrap();
    let items: Vec<String> = runs.iter().map(|(a, b, s, d)| format!("({a:#X}, {b:#X}, {s}, {d})")).collect();
    emit(&mut out, &items);
    writeln!(out, "];").unwrap();

    // overlap check between property names and gc / script values
    let mut propnames = BTreeSet::new();
    for line in pn.lines() {
        let parts: Vec<&str> = line.split('"').collect();
        if parts.len() == 5 { propnames.insert(parts[1].to_string()); }
    }
    for n in &propnames {
        if gcv.contains_key(n) || sv.contains_key(n) { eprintln!("OVERLAP {n}"); }
    }
    eprintln!("props {}", propnames.len());
    print!("{out}");
}
