#!/usr/bin/env python3
"""Check 0.12, run A: narrow the widened discarded-error grep to the write paths.

    python3 docs/audits/2026-12-p0-evidence/12a-narrow.py <0.12-grep.txt> <0.12-hits-non-test.tsv>

Reads the output of docs/audits/run-p0.sh (0.12-grep.txt, and the clippy lint hits of
0.12-hits-non-test.tsv) and prints one tab-separated row per `code` grep line:

    file  line  subpattern  value_kind  enclosing_fn  fn_writes  narrowed  text

subpattern   the first of the spec's widened alternatives the line matches.
value_kind   "result" when the sub-pattern can only apply to a Result (`.ok()`,
             `Err(_) =>`, `filter_map(Result::ok)`, `if let Ok(`, `.is_ok()`,
             `.is_err()`, `.unwrap_or_else(|_|`, and `let _ =` lines that clippy's
             let_underscore_must_use flagged); "not-result" for `let _ =` lines clippy
             did not flag (a Result is #[must_use], so an unflagged `let _ =` discards
             no Result); "ambiguous" for `.unwrap_or(`, `unwrap_or_default()` and
             `.flatten()`, which apply to Option and Result alike.
enclosing_fn the nearest `fn` above the line whose body (brace matched) contains it.
fn_writes    "yes" when that body names a call that writes, renames, removes, syncs,
             locks, commits, or runs git or a SQLite statement (WRITE below). String
             literals and // comments are blanked before the match, so SQL text is
             found through the call that runs it (.execute, execute_batch, begin_write,
             transaction, .commit()).
             "no+module" or "yes+module" when the file is in WRITE_MODULES.
narrowed     "yes" when value_kind is not "not-result" and fn_writes is not "no": these
             rows are read and classified one by one; the rest are classified in bulk.
"""
import re
import sys

ALTERNATIVES = [
    ("let _ =", r"let _ ="),
    (".ok()", r"\.ok\(\)"),
    ("Err(_) =>", r"Err\(_\)\s*=>"),
    ("filter_map(Result::ok)", r"filter_map\(Result::ok\)"),
    ("if let Ok(", r"if let Ok\("),
    (".is_ok()", r"\.is_ok\(\)"),
    (".is_err()", r"\.is_err\(\)"),
    (".unwrap_or_else(|_|", r"\.unwrap_or_else\(\|_\|"),
    ("unwrap_or_default()", r"unwrap_or_default\(\)"),
    (".unwrap_or(", r"\.unwrap_or\("),
    (".flatten()", r"\.flatten\(\)"),
]
RESULT_ONLY = {
    ".ok()", "Err(_) =>", "filter_map(Result::ok)", "if let Ok(", ".is_ok()",
    ".is_err()", ".unwrap_or_else(|_|",
}
WRITE = re.compile(
    r"fs::write|File::create|OpenOptions|create_new|\.rename\(|fs::rename|remove_file|"
    r"remove_dir|sync_all|sync_data|set_permissions|create_dir|create_private|write_all|"
    r"write_atomically|append_(line|read_line|json|private_file)|try_lock|\.lock\(\)|"
    r"run_git|vault_git|Command::new|\.execute\(|execute_batch|\.commit\(\)|begin_write|"
    r"transaction|remove_index_files|remove_shard|remove_damaged|ensure_record|"
    r"init_working_tree|fetch_tracking|quiet_fetch|Mirror::ensure|sync_vault|"
    r"sync_catalog|sync_repo|sync_all|commit_vault|commit_pending|\bappend\(|"
    r"append_impl|append_and_index|settle_id|\bwrite\(|issue\(|revoke\("
)
# Modules that own a write path (vault write, author record, write log, index write,
# git, credential file, hosted commit): every hit in them is narrowed, whatever the
# enclosing function.
WRITE_MODULES = {
    "src/vault/append.rs", "src/vault/authors.rs", "src/vault/writelog.rs",
    "src/vault/mod.rs", "src/mcp/tools/note_append.rs", "src/mcp/commits.rs",
    "src/store/indexer.rs", "src/store/db.rs", "src/store/mod.rs", "src/git/mod.rs",
    "src/git/mirror.rs", "src/access/credential.rs", "src/history/index.rs",
    "src/vault/index.rs",
}
FN = re.compile(r"^\s*(pub(\([a-z]+\))?\s+)?(const\s+)?(async\s+)?(unsafe\s+)?fn\s+(\w+)")


def strip(line):
    line = re.sub(r'"(\\.|[^"\\])*"', '""', line)
    line = re.sub(r"'(\\.|[^'\\])'", "''", line)
    return re.sub(r"//.*", "", line)


def fn_extent(lines, start):
    """0-based (first, last) of the fn item starting at line `start`."""
    depth = 0
    opened = False
    for k in range(start, len(lines)):
        code = strip(lines[k])
        for ch in code:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
        if not opened and code.rstrip().endswith(";"):
            return start, k
        if opened and depth <= 0:
            return start, k
    return start, len(lines) - 1


def enclosing(lines, idx):
    for j in range(idx, -1, -1):
        m = FN.match(lines[j])
        if m:
            first, last = fn_extent(lines, j)
            if first <= idx <= last:
                return m.group(6), first, last
    return "", 0, len(lines) - 1


def main():
    grep_path, lint_path = sys.argv[1], sys.argv[2]
    flagged = set()
    for row in open(lint_path, encoding="utf-8"):
        parts = row.rstrip("\n").split("\t")
        if parts[0] == "clippy::let_underscore_must_use":
            flagged.add((parts[1], int(parts[2])))
    cache = {}
    print("file\tline\tsubpattern\tvalue_kind\tenclosing_fn\tfn_writes\tnarrowed\ttext")
    for row in open(grep_path, encoding="utf-8"):
        tag, rest = row.rstrip("\n").split("\t", 1)
        if tag != "code":
            continue
        path, line, text = rest.split(":", 2)
        line = int(line)
        sub = next(name for name, rx in ALTERNATIVES if re.search(rx, text))
        if sub == "let _ =":
            kind = "result" if (path, line) in flagged else "not-result"
        elif sub in RESULT_ONLY:
            kind = "result"
        else:
            kind = "ambiguous"
        if path not in cache:
            cache[path] = open(path, encoding="utf-8").read().split("\n")
        lines = cache[path]
        name, first, last = enclosing(lines, line - 1)
        body = "\n".join(strip(x) for x in lines[first:last + 1])
        writes = "yes" if WRITE.search(body) else "no"
        if path in WRITE_MODULES:
            writes = writes + "+module"
        narrowed = "yes" if kind != "not-result" and writes != "no" else "no"
        print("\t".join([path, str(line), sub, kind, name, writes, narrowed, text.replace("\t", " ")]))


if __name__ == "__main__":
    main()
