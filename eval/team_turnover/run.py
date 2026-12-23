#!/usr/bin/env python3
"""Can the next assignee find the decision and tell who made it, even after rebuild?"""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from scenario import CLIENT, STAGES, callers, identities, organisation, visible, writes
import mcp
from compare import reach


def check(label, got, expected):
    if got != expected:
        raise AssertionError(f"{label}: got {got!r}, expected {expected!r}")


def config(org):
    lines = ['schema = 2', 'organisation = "example"']
    for group, members in org.items():
        for name, fields in members.items():
            lines.append(f"[{group}.{name}]")
            for key, value in fields.items():
                lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL, timeout=60)


def flags(chain):
    names = identities(chain)
    return ["--as", names[-1]] + [arg for name in names[:-1] for arg in ("--for", name)]


@contextmanager
def session(binary, root, chain):
    server = mcp.Server(binary, root, flags(chain))
    try:
        server.handshake(*CLIENT)
        yield server
    finally:
        status = server.close()
        server.proc.stdout.close()
    check(f"{chain} exit", status, 0)


def refusal_reason(chain, org):
    first = chain[0]
    if first not in org["people"] and first not in org["agents"]:
        return f"person:{first} is not under [people]"
    for agent in chain:
        if agent in org["agents"] and reach.suspended(org, agent):
            return f"agent:{agent} is suspended"
        if agent != first and not reach.may_act_for(org, agent, first):
            return f"agent:{agent} may not act for {identities(chain)[0]}"
    raise AssertionError(f"no reason for refusing {chain}")


def refused(binary, root, chain, org):
    """A crash, bad config or an admitted session is not the expected refusal."""
    reason = refusal_reason(chain, org)
    result = subprocess.run([binary, "serve", "--root", root, *flags(chain)],
                            input="", text=True, capture_output=True, timeout=30)
    if result.returncode <= 0 or result.stdout or reason not in result.stderr:
        raise AssertionError(f"{chain}: expected refusal ({reason}), got {result}")
    return reason


def check_author(note, got):
    check(note.path + " author", got, note.author)


def write(binary, root, note):
    args = {"note": note.path, "title": note.path[:-3], "type": "decision",
            "observations": [{"category": "decision", "text": note.text,
                              "provenance": "stated", "unsourced": "project meeting"}]}
    if note.shared:
        args["vault"] = note.vault
    with session(binary, root, note.chain) as server:
        ok, body, _ = server.call("note_append", args)
        if not ok:
            raise AssertionError(f"{note.path}: write failed: {body}")
        check_author(note, body["author"])
        # The extra vault field is a known difference (eval/session.py). Check
        # it if present, but judge the destination from the files themselves.
        if "vault" in body:
            check(note.path + " vault", body["vault"], note.vault)
    files = list((root / "vaults").rglob(note.path))
    check(note.path + " destination", files, [root / "vaults" / note.vault / note.path])


def read(server, note, allowed):
    args = {"vault": note.vault, "note": note.path, "verbosity": "detailed"}
    ok, body, _ = server.call("read", args)
    check(note.path + " readable", ok, allowed)
    if not allowed:
        check(note.path + " error", body["error"]["code"], "not_found")
        return body
    check(note.path + " vaults", body["vaults"], [note.vault])
    check(note.path + " truncated", body["truncated"], False)
    line, = body["lines"]
    for loc in (body["loc"], line["loc"]):
        check(note.path + " location", (loc["vault"], loc["note"]), (note.vault, note.path))
    number = line["loc"]["lines"][0]
    prefix = f"- [decision] {note.text} #stated (by:{note.chain[-1]}@{note.author['id']} "
    if number < 1 or not body["text"].splitlines()[number - 1].startswith(prefix):
        raise AssertionError(f"{note.path}: missing observation {note.text!r}")
    check_author(note, line["author"])
    return body


def answers(server, org, chain, notes):
    server.check_shapes = True
    vaults = reach.reach(org, chain)
    ok, status, _ = server.call("status", {})
    if not ok:
        raise AssertionError(f"status: {status}")
    caller = status["server"]
    check("caller", caller["chain"], identities(chain))
    check("read vaults", caller["vaults"], sorted(vaults))
    check("write vaults", sorted(caller["write_vaults"]),
          sorted(v for v, mode in vaults.items() if mode == "rw"))
    check("default", caller["write_vaults"][0], reach.default_vault(org, chain))

    expected = visible(org, chain, notes)
    # A single page fits every planted observation, including the hidden ones.
    ok, page, _ = server.call("search", {"query": "Peregrine", "scope": ["notes"],
                                         "mode": "literal", "limit": len(notes)})
    if not ok or any(page.get(k) for k in ("more", "partial", "unindexed", "skipped", "cut")):
        raise AssertionError(f"incomplete search: {page}")
    check("searched vaults", page["vaults"], sorted(vaults))
    check("search", sorted((h["loc"]["vault"], h["loc"]["note"], h["by"]["actor"],
                            h["by"]["kind"]) for h in page["hits"]),
          sorted((n.vault, n.path, n.author["actor"], n.author["kind"]) for n in expected.values()))
    reads = {n.path: read(server, n, n.path in expected) for n in notes}
    check("response shapes", server.violations, [])
    return caller, page, reads


def inspect(binary, root, org, notes, previous=None):
    results = {}
    for chain in callers():
        try:
            if not reach.reach(org, chain):
                result = refused(binary, root, chain, org)
            else:
                with session(binary, root, chain) as server:
                    result = answers(server, org, chain, notes)
            if previous is not None and result != previous[chain]:
                raise AssertionError("answers changed after rebuilding")
            results[chain] = result
        except (AssertionError, RuntimeError) as error:
            raise AssertionError(f"{' > '.join(chain)}: {error}") from error
    return results


def evaluate(binary, root):
    notes = []
    for stage in STAGES:
        print(stage, flush=True)
        org = organisation(stage)
        (root / "exograph.toml").write_text(config(org))
        sync(binary, root)
        for note in writes(stage):
            write(binary, root, note)
            notes.append(note)
        first = inspect(binary, root, org, notes)
        shutil.rmtree(root / "index")
        sync(binary, root)
        inspect(binary, root, org, notes, first)
        print(f"  {len(notes)} notes, {len(first)} callers, identical after rebuild")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=Path(__file__).resolve().parents[2] / "target/release/exograph")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as directory:
            evaluate(args.binary, Path(directory))
    except (AssertionError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        print("FAIL")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
