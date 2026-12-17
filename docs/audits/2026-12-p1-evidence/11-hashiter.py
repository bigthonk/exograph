#!/usr/bin/env python3
"""Iterations of hash-typed bindings that clippy::iter_over_hash_type does not see
(iterator chains, retain, extend). Run from the repository root."""
import re, subprocess
files = subprocess.run(['git','ls-files','src/*.rs'],capture_output=True,text=True).stdout.split()
decl = re.compile(r'\b(?:let\s+(?:mut\s+)?|(?:pub(?:\([^)]*\))?\s+)?)([a-z_][a-z0-9_]*|[A-Z_]+)\s*:\s*(?:Option<|RefCell<|Mutex<\(?(?:usize,\s*)?|OnceLock<Mutex<)?(?:std::collections::)?Hash(?:Map|Set)<')
alias = re.compile(r'^type\s+(\w+)\s*=\s*Hash(?:Map|Set)<', re.M)
for f in files:
    if f.endswith('tests.rs') or '/tests/' in f: continue
    text = open(f).read()
    m = re.search(r'^#\[cfg\(test\)\]\s*\nmod tests', text, re.M)
    body = text[:m.start()] if m else text
    names = set(decl.findall(body))
    for a in alias.findall(body):
        names |= set(re.findall(r'\b(\w+)\s*:\s*(?:RefCell<)?%s\b' % a, body))
    if 'HashSet::from' in body or 'HashSet::new' in body or 'HashMap::new' in body:
        names |= set(re.findall(r'let\s+(?:mut\s+)?(\w+)\s*=\s*Hash(?:Map|Set)::', body))
    for n in sorted(names):
        pat = re.compile(r'(?:\b(?:self\.)?%s\b(?:\(\))?(?:\.borrow(?:_mut)?\(\)|\.(?:lock|guard)\(\)[^;]*?)?\s*\.\s*(?:iter|into_iter|keys|values|values_mut|iter_mut|drain|into_keys|into_values|retain)\()|(?:for\s+[^{]*?\bin\s+&?(?:mut\s+)?(?:self\.)?%s\b)|(?:extend\(&?(?:self\.)?%s\b)' % (n, n, n), re.S)
        for mm in pat.finditer(body):
            line = body.count('\n', 0, mm.start()) + 1
            print(f"{f}:{line}\t{n}\t{body.split(chr(10))[line-1].strip()[:100]}")
    for n in sorted(names):
        print(f"#binding\t{f}\t{n}")
