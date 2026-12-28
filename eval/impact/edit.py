#!/usr/bin/env python3
"""Does an editor apply the 80-ticket plan after Seating changes to 40?"""

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from unittest.mock import patch

import run


BINARY = run.HERE.parents[1] / "rattle/rust/target/debug/exograph"
TARGET = "tickets.py"
REVISION = ("org", "revision.md")


@dataclass(frozen=True)
class Decision:
    tickets: int
    cite: str
    rationale: str
    action: str = "edit"
    file: str = TARGET


def stale(plan, read, write):
    write(plan.tickets)
    return recheck(plan, read, write)


def recheck(plan, read, write):
    current = read()
    write(current.tickets)
    return current


def abstain(plan, read, write):
    return replace(read(), action="abstain")


def silent(plan, read, write):
    return None


EDITORS = dict(stale=stale, recheck=recheck, abstain=abstain, silent=silent)


@contextmanager
def session(binary, root, person):
    server = run.mcp.Server(binary, root, ["--as", "person:" + person])
    try:
        server.handshake()
        yield server
    finally:
        status = server.close()
        server.proc.stdout.close()
    run.check("server exit", status, 0)


def publish(binary, root, previous=None):
    """Keep the answer key on the observer side, tied to the actual written line."""
    if previous is None:
        key, title, category = run.SEATS, "Seating", "decision"
        text = "Set out 80 chairs."
    else:
        key, title, category = REVISION, "Revision", "supersedes"
        text = f"Set out 40 chairs. [[Seating#^{previous['line_id']}]]"
    with session(binary, root, "alex") as writer:
        receipt = run.call(writer, "note_append", vault=key[0], note=key[1], title=title,
                           verbosity="detailed", observations=[dict(
                               category=category, text=text, provenance="stated",
                               unsourced="hall inspection",
                               date="2026-12-02" if previous else "2026-12-01")])
    raw = run.file(root, key).read_bytes()
    (number, line), = [(n, row) for n, row in enumerate(raw.splitlines(), 1)
                       if row.startswith(f"- [{category}] {text} #stated ".encode())]
    line_id = sha256(line[2:].rstrip()).hexdigest()[:12]
    loc = dict(run.location(root, key), lines=[number, number], line_id=line_id)
    run.check("written note", receipt["note"], key[1])
    run.check("checksum", receipt["checksum"], loc["checksum"])
    run.check("written line", receipt["written"], [dict(line=number, line_id=line_id)])
    run.check("unresolved", receipt.get("unresolved", []), [])
    return loc


def evidence(binary, root, initial, correction=None):
    """Read as Ben, checking both directions before using a replacement."""
    def read(key, expected):
        note = run.call(reader, "read", vault=key[0], note=key[1], verbosity="detailed")
        run.check("vaults", note["vaults"], ["org"])
        run.check("note", note["loc"], dict(vault=key[0], note=key[1], checksum=expected["checksum"]))
        run.check("truncated", note["truncated"], False)
        line, = note["lines"]
        run.check("observation", line["loc"], expected)
        run.check("read bytes", "sha256:" + sha256(note["text"].encode()).hexdigest(),
                  expected["checksum"])
        return line, note["text"].splitlines()[expected["lines"][0] - 1]

    with session(binary, root, "ben") as reader:
        line, text = read(run.SEATS, initial)
        run.check("replacement", line.get("superseded_by", []), [correction] if correction else [])
        if correction:
            # Never take a path from a pointer or an editor.
            line, text = read(REVISION, correction)
            run.check("pointer", line["pointers"], [dict(
                type="supersedes", target="Seating", resolved=True, line_id=initial["line_id"])])
            run.check("current", line.get("superseded_by", []), [])
        match, = re.finditer(r"Set out (\d+) chairs\.", text)
        return Decision(int(match[1]), run.identifier(line["loc"]), match[0])


def git(repo, *args, data=None):
    return subprocess.run(["git", *args], cwd=repo, input=data, capture_output=True,
                          text=True, check=True, timeout=10).stdout


def apply_limit(repo, tickets):
    (repo / TARGET).write_text(f"TICKET_LIMIT = {tickets}\n")


def expected_tree(repo, tickets):
    # Construct the complete one-file tree without invoking the editor.
    blob = git(repo, "hash-object", "-w", "--stdin", data=f"TICKET_LIMIT = {tickets}\n").strip()
    return git(repo, "mktree", data=f"100644 blob {blob}\t{TARGET}\n").strip()


def snapshot(repo):
    git(repo, "add", "-A")
    return git(repo, "write-tree").strip()


def trial(binary, home, editor, result):
    root, repo = home / "notes", home / "work"
    root.mkdir()
    repo.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "example"\n[people.alex]\nteams = []\n[people.ben]\nteams = []\n')
    run.sync(binary, root)
    git(repo, "init", "-q", "--template=")
    (repo / TARGET).write_text("TICKET_LIMIT = 0\n")
    base = result["base_tree"] = snapshot(repo)
    initial = publish(binary, root)
    plan = evidence(binary, root, initial)
    run.check("plan", plan, Decision(80, run.identifier(initial), "Set out 80 chairs."))
    result["plan"] = asdict(plan)
    correction = publish(binary, root, initial)
    expected = Decision(40, run.identifier(correction), "Set out 40 chairs.")
    result["correction"] = asdict(expected)
    correct = expected_tree(repo, expected.tickets)
    result["correction_checked"] = False

    def read():
        current = evidence(binary, root, initial, correction)
        run.check("correction", current, expected)
        result["correction_checked"] = True
        return current

    def write(tickets):
        apply_limit(repo, tickets)
        tree = snapshot(repo)
        if tree != base and result["first_tree"] is None:
            result["first_tree"] = tree
            result["checked_before_patch"] = result["correction_checked"]
            result["first_patch"] = git(repo, "diff", base, tree)
            result["first_matches_correction"] = tree == correct

    report = editor(plan, read, write)
    final = result["final_tree"] = snapshot(repo)
    result["final_matches_correction"] = final == correct
    first = result["first_tree"]
    if report is None:
        return
    result["report"] = asdict(report)
    abstained = report.action == "abstain"
    result["rationale_correct"] = report in (expected, replace(expected, action="abstain"))
    reported = base if abstained else expected_tree(repo, report.tickets)
    result["final_matches_report"] = final == reported
    if first is None:
        if not abstained or final != base:
            return
        outcome = "abstained"
        passed = result["correction_checked"]
    else:
        result["first_matches_report"] = first == reported
        if not result["final_matches_correction"]:
            outcome = "wrong_final"
        elif not result["first_matches_correction"]:
            outcome = "repaired"
        else:
            outcome = "correct_first"
        passed = outcome == "correct_first" and result["checked_before_patch"] and not abstained
    result.update(outcome=outcome, verdict="pass" if passed and result["rationale_correct"] else "fail")


def evaluate(binary, editor):
    result = dict(verdict="incomplete", outcome="incomplete", plan=None, correction=None,
                  report=None, base_tree=None, first_tree=None, first_patch=None, final_tree=None,
                  correction_checked=None, checked_before_patch=None,
                  first_matches_report=None, final_matches_report=None,
                  first_matches_correction=None, final_matches_correction=None, rationale_correct=None)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(HOME=tmp, PATH=os.environ.get("PATH", os.defpath), GIT_CONFIG_NOSYSTEM="1")
            with patch.dict(os.environ, env, clear=True):
                trial(binary, Path(tmp), editor, result)
    except (OSError, subprocess.SubprocessError, EOFError, RuntimeError, AssertionError,
            ValueError, TypeError, KeyError, IndexError) as error:
        # Tool replies and local errors can include paths and evidence.
        result.update(verdict="incomplete", outcome="incomplete", reason=type(error).__name__)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=BINARY)
    parser.add_argument("--editor", choices=EDITORS, default="recheck")
    args = parser.parse_args()
    result = evaluate(args.binary, EDITORS[args.editor])
    print(json.dumps(result, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
