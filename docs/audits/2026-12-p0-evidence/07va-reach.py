#!/usr/bin/env python3
"""Audit P0, check 0.7, group "v", run A: mark each lint hit of src/vault/ in a COPY of
the sources, so that a test run can report which hits its inputs reached.

This never touches the repository. It edits a throwaway copy of the tree (made by
07va-reach.sh with `git archive`), in two ways:

  - for an indexing or slicing hit `x[i]`, the index becomes `x[(crate::audit_reach(N), i).1]`;
  - for an `expect` hit `e.expect("..")`, the expression becomes
    `({ crate::audit_reach(N); e.expect("..") })`;

and it appends `audit_reach` to the copy's src/lib.rs. `audit_reach(N)` appends N to the
file named by AUDIT_REACH_FILE the first time hit N runs in a process, and panics when
AUDIT_PANIC_AT is N (fault injection, used by 07va-panic-effect.sh). N is the 1-based
row of the hit in the hit list (the chunk file), which is also its row in 07va-hits.tsv.

usage: 07va-reach.py <clippy-non-test.json> <hits.tsv> <copy-of-the-tree>
"""
import json
import os
import sys

LINTS = {
    "clippy::expect_used",
    "clippy::unwrap_used",
    "clippy::indexing_slicing",
    "clippy::string_slice",
    "clippy::panic",
}

REACH_FN = r'''

/// Audit instrumentation (07va-reach.py). Not part of the released code.
#[doc(hidden)]
pub fn audit_reach(n: u32) {
    use std::io::Write as _;
    use std::sync::OnceLock;
    use std::sync::atomic::{AtomicBool, Ordering};
    static SEEN: [AtomicBool; 512] = [const { AtomicBool::new(false) }; 512];
    static PANIC_AT: OnceLock<Option<u32>> = OnceLock::new();
    let first = SEEN
        .get(n as usize)
        .is_some_and(|seen| !seen.swap(true, Ordering::Relaxed));
    if first
        && let Ok(path) = std::env::var("AUDIT_REACH_FILE")
        && let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(path)
    {
        // One write, so that lines from several threads do not run together.
        let _ = file.write_all(format!("{n}\n").as_bytes());
    }
    let panic_at = PANIC_AT.get_or_init(|| {
        std::env::var("AUDIT_PANIC_AT").ok().and_then(|v| v.parse().ok())
    });
    if *panic_at == Some(n) {
        panic!("audit fault injection at hit {n}");
    }
}
'''


def main():
    clippy_json, hits_tsv, copy = sys.argv[1:4]
    numbers = {}
    with open(hits_tsv, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            lint, path, row, col = line.rstrip("\n").split("\t")[:4]
            numbers[(lint, path, int(row), int(col))] = n
    spans = {}
    with open(clippy_json, encoding="utf-8") as f:
        for line in f:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("reason") != "compiler-message":
                continue
            body = message["message"]
            code = (body.get("code") or {}).get("code")
            if code not in LINTS:
                continue
            for span in body["spans"]:
                key = (code, span["file_name"], span["line_start"], span["column_start"])
                if span["is_primary"] and key in numbers:
                    spans[key] = (span["byte_start"], span["byte_end"])
    missing = sorted(set(numbers) - set(spans))
    if missing:
        sys.exit(f"no span for {len(missing)} hits: {missing[:3]}")

    edits = {}
    for key, (start, end) in spans.items():
        lint, path = key[0], key[1]
        n = numbers[key]
        source = open(os.path.join(copy, path), "rb").read()
        call = f"crate::audit_reach({n}); ".encode()
        if lint in ("clippy::indexing_slicing", "clippy::string_slice"):
            if source[end - 1 : end] != b"]":
                sys.exit(f"hit {n} does not end with ]: {source[start:end]!r}")
            depth, at = 0, end - 1
            while True:
                if source[at : at + 1] == b"]":
                    depth += 1
                elif source[at : at + 1] == b"[":
                    depth -= 1
                    if depth == 0:
                        break
                at -= 1
            if at <= start:
                sys.exit(f"hit {n}: no index bracket in {source[start:end]!r}")
            # A tuple, not a block: an index that borrows a temporary (`map[&(a, b)]`)
            # must keep it alive to the end of the statement.
            call = f"(crate::audit_reach({n}), ".encode()
            inserts = [(at + 1, call), (end - 1, b").1")]
        else:
            inserts = [(start, b"({ " + call), (end, b" })")]
        edits.setdefault(path, []).extend(inserts)

    for path, inserts in edits.items():
        full = os.path.join(copy, path)
        source = open(full, "rb").read()
        for at, text in sorted(inserts, reverse=True):
            source = source[:at] + text + source[at:]
        open(full, "wb").write(source)
    with open(os.path.join(copy, "src/lib.rs"), "a", encoding="utf-8") as f:
        f.write(REACH_FN)
    print(f"marked {len(spans)} hits in {len(edits)} files")


if __name__ == "__main__":
    main()
