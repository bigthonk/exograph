#!/usr/bin/env python3
"""Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: writes the per-hit tables.

Runs the three searches of this check through docs/audits/tools/src_grep.py and writes one
row per hit to docs/audits/2026-12-p0-evidence/05b-<name>.tsv. A hit tagged "test" is
placed in its #[cfg(test)] module (found by reading the file), in a tests.rs file, or in a
testkit.rs file (compiled into the library, called only by tests). A hit tagged "code" must
have a row in CODE below, or the script stops: no hit is left unclassified.

usage (from the repository root):  python3 docs/audits/2026-12-p0-evidence/05b-gen-tables.py
"""
import os
import re
import subprocess
import sys

OUT = "docs/audits/2026-12-p0-evidence"
SEARCHES = {
    "write-sites": r"fs::write\(|File::create\(|\.persist\(",
    "durability-lines": r"sync_all|sync_data|fsync|F_FULLFSYNC|rename\(|OpenOptions|create_new|\.write_all\(|core\.fsync",
    "deletions": r"remove_file|remove_dir",
}

CRED = ("not applicable", "not a vault write: the credential store under <root>/credentials, outside every vault "
        "(temporary file, write_all, sync_all, rename; no flush of the directory). Check 0.11's concern", "")
INDEXER = ("not applicable", "false match: store::indexer::sync_all is the function that brings the index up to date, "
           "not File::sync_all", "")
HELPERS = ("internal invariant", "new_private_file (O_CREAT|O_EXCL, mode 0600, src/util.rs:609) and append_private_file "
           "(O_APPEND|O_CREAT, mode 0600, src/util.rs:619): the two helpers every vault file is opened through. "
           "O_EXCL means a planted file or link at the temporary name is never opened (it is retried under a new random name)", "")

CODE = {
    # durability-lines
    ("src/access/credential.rs", 262): CRED,
    ("src/access/credential.rs", 263): CRED,
    ("src/access/credential.rs", 265): CRED,
    ("src/access/credential.rs", 268): CRED,
    ("src/access/credential.rs", 269): CRED,
    ("src/access/credential.rs", 272): CRED,
    ("src/git/mirror.rs", 268): ("not applicable", "not a vault write: a finished bare clone renamed into <root>/mirrors; "
                                 "a mirror is derived data and is cloned again when missing", ""),
    ("src/git/mod.rs", 455): ("not applicable", "not a file write: bytes fed to a git child's standard input; "
                              "the discarded error is check 0.12's concern", ""),
    ("src/main.rs", 23): INDEXER,
    ("src/main.rs", 454): INDEXER,
    ("src/store/indexer.rs", 160): INDEXER,
    ("src/store/mod.rs", 21): INDEXER,
    ("src/store/mod.rs", 11): ("not applicable", "an import line; the OpenOptions it imports is the lease open at src/store/mod.rs:277", ""),
    ("src/store/mod.rs", 277): ("internal invariant", "opens <root>/index/lease.lock only to take a kernel lock (try_lock, "
                                "src/store/mod.rs:282); nothing is written to it and no code deletes it, so a killed holder "
                                "leaves no stale lock. 05b-1.sh scenario D: the next sync after every kill of a lease-holding "
                                "server succeeded", ""),
    ("src/util.rs", 610): HELPERS,
    ("src/util.rs", 611): HELPERS,
    ("src/util.rs", 613): HELPERS,
    ("src/util.rs", 620): HELPERS,
    ("src/util.rs", 623): HELPERS,
    ("src/vault/append.rs", 105): ("internal invariant", "write_atomically, the one function that puts a note or an author "
                                   "record in place (callers src/vault/append.rs:1250 and src/vault/authors.rs:667): the bytes "
                                   "go to a new temporary file in the same directory, never to the note. 05b-1.sh: no kill left "
                                   "a partial note", ""),
    ("src/vault/append.rs", 106): ("internal invariant", "write_atomically: the temporary file is flushed (File::sync_all, "
                                   "F_FULLFSYNC on macOS) before the rename; an error fails the call and removes the temporary "
                                   "file (src/vault/append.rs:111-114); no retry", ""),
    ("src/vault/append.rs", 108): ("internal invariant", "write_atomically: the rename onto the note, the single step at which "
                                   "the note changes. 05b-1.sh: every kill left the old bytes or the complete new bytes", ""),
    ("src/vault/append.rs", 129): ("input-reachable defect", "sync_dir, the flush of the note's directory, runs after the "
                                   "rename; when it fails the call answers internal though the note is already replaced, and "
                                   "the message does not say so. Reached with a note directory of mode 0300", "P0-05b-2"),
    ("src/vault/append.rs", 157): ("internal invariant", "opens <root>/.lock only to take a kernel lock (try_lock, "
                                   "src/vault/append.rs:165, waiting at most 30 s); nothing is written to it and no code "
                                   "deletes it, so no stale-lock deletion exists. 05b-1.sh: the next write after every kill "
                                   "succeeded without waiting for a lock", ""),
    ("src/vault/writelog.rs", 479): ("internal invariant", "append_json, the second function that writes a vault file: one "
                                     "write_all of one whole JSON line to a file opened O_APPEND (no temporary file). 05b-1.sh: "
                                     "no kill left a partial log line. A short write (full disk, power cut) is hypothesis H2", ""),
    ("src/vault/writelog.rs", 480): ("internal invariant", "append_json: the log file is flushed before the note is touched; "
                                     "a flush error fails the call before the note changes (05b-2.sh cases 07, 16). The "
                                     "directory entry of a new log file is not flushed (hypothesis H1)", ""),
    # deletions
    ("src/access/credential.rs", 261): ("not applicable", "not a vault file: removes the credential store's own temporary "
                                        "name .<id>.json.tmp under <root>/credentials before creating it", ""),
    ("src/access/credential.rs", 511): ("not applicable", "not a vault file: prunes expired exchanged credentials under "
                                        "<root>/credentials", ""),
    ("src/git/mirror.rs", 243): ("not applicable", "not a vault file: removes a leftover <mirror>.cloning-<pid> directory "
                                 "under <root>/mirrors before cloning", ""),
    ("src/git/mirror.rs", 265): ("not applicable", "not a vault file: removes the partial clone after git clone failed", ""),
    ("src/store/db.rs", 329): ("not applicable", "not a vault file: deletes a damaged index database and its -wal and -shm "
                               "files; the index is derived and rebuilt", ""),
    ("src/store/db.rs", 386): ("not applicable", "not a vault file: removes empty directories under <root>/index/shards", ""),
    ("src/vault/append.rs", 79): ("input-reachable defect", "before each write, deletes every regular file or link beside the "
                                  "note whose name starts with .<file>. and ends with .tmp; the name is the only test and the "
                                  "result is discarded. A file the server did not make (.p.md.draft.tmp, .p.md.tmp) is deleted "
                                  "and the caller is not told; in hosted mode the next commit records the deletion", "P0-05b-3"),
    ("src/vault/append.rs", 112): ("internal invariant", "removes the temporary file this call created itself (path built at "
                                   "src/vault/append.rs:87, opened O_EXCL) after its write, flush or rename failed. 05b-2.sh "
                                   "cases 01, 03, 17: no temporary file left after a failed call", ""),
    ("src/vault/append.rs", 891): ("internal invariant", "removes the vault directory this call created a moment before "
                                   "(create_vault returns at src/vault/append.rs:878 when anything already exists at the path; "
                                   "the write lock is held) when git init failed. 05b-2.sh case 18. A writer killed between the "
                                   "mkdir and git init never reaches this line; the next write then takes the empty directory for a "
                                   "vault (src/vault/append.rs:878): finding P0-05b-1, which no grep hit names", ""),
}


def test_reason(path, line):
    name = os.path.basename(path)
    if name == "testkit.rs":
        return ("test support: a testkit.rs file is compiled into the library (src_grep.py tags it test by its "
                "name), but only tests call it; no tool handler or the binary calls it")
    if name == "tests.rs":
        return "test code: a tests.rs file, compiled only under cfg(test)"
    with open(path) as f:
        lines = f.read().split("\n")
    start = None
    for i in range(line - 1, -1, -1):
        if lines[i].strip() == "#[cfg(test)]" and i + 1 < len(lines) and re.match(r"\s*mod \w+ \{", lines[i + 1]):
            start = i + 1
            break
    if start is None:
        sys.exit("no #[cfg(test)] module before %s:%d" % (path, line))
    # src_grep.py already tagged the line test; this names the module it is in.
    return "test code: inside the #[cfg(test)] module that starts at line %d of the file" % start


def main():
    for name, regex in SEARCHES.items():
        out = subprocess.run([sys.executable, "docs/audits/tools/src_grep.py", regex],
                             capture_output=True, text=True, check=True).stdout
        rows = []
        for hit in out.splitlines():
            tag, rest = hit.split("\t", 1)
            path, line, _ = rest.split(":", 2)
            line = int(line)
            if tag == "test":
                cls, reason, fid = "not applicable", test_reason(path, line), ""
            else:
                if (path, line) not in CODE:
                    sys.exit("unclassified code hit: %s:%d" % (path, line))
                cls, reason, fid = CODE[(path, line)]
            rows.append("\t".join([path, str(line), regex, cls, reason, fid]))
        with open(os.path.join(OUT, "05b-%s.tsv" % name), "w") as f:
            f.write("file\tline\tpattern_or_lint\tclass\treason\tfinding_id\n")
            f.write("\n".join(rows) + "\n")
        print("05b-%s.tsv: %d rows (%d code, %d test)" % (
            name, len(rows), sum(1 for h in out.splitlines() if h.startswith("code")),
            sum(1 for h in out.splitlines() if h.startswith("test"))))


main()
