#!/usr/bin/env python3
"""Play a handoff on a real server, and check both reports and that nothing private gets out.

Adapts eval/team_turnover: its organisation, its agents and its session helpers.
"""

import argparse
import contextlib
import hashlib
import io
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval" / "team_turnover"))
import coverage  # noqa: E402
import run  # noqa: E402
from scenario import organisation  # noqa: E402

ALICE, BOB = "person:alice", "person:bob"
CANARIES = ("zebrafish", "quicksilver", "marzipan", "person/alice", "agent/scout")


def overlap():
    """Alice is still here and Bob has joined, which is when the check belongs."""
    org = organisation("before")
    org["people"]["bob"]["teams"] = ["platform"]
    return org


def configure(binary, root, org):
    (root / "exograph.toml").write_text(run.config(org))
    run.sync(binary, root)


def source(root, vault, name, title, text):
    path = root / "vaults" / vault / "sources" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntitle: {title}\n---\n{text}\n")


def append(binary, root, note, text, first=(), chain=("alice", "relay", "scout"), **evidence):
    """A decision by Scout for Alice, whose session may read other notes first."""
    with run.session(binary, root, chain) as server:
        for vault, path in first:
            run.check("reading " + path, server.call("read", {"vault": vault, "note": path})[0], True)
        ok, body, _ = server.call("note_append", {
            "vault": "team/platform", "note": note, "title": note[:-3], "type": "decision",
            "observations": [dict(category="decision", text=text, provenance="stated", **evidence)]})
        run.check(note + " written", ok, True)
        return "team/platform", note, body["written"][0]["line_id"]


def by_hand(root, note, line):
    path = root / "vaults/team/platform" / note
    path.write_text(f"---\ntitle: {note[:-3]}\n---\n## Observations\n- {line}\n")
    return "team/platform", note, hashlib.sha256(line.encode()).hexdigest()[:12]


def plant(binary, root):
    configure(binary, root, overlap())
    source(root, "team/platform", "review.md", "Queue review", "The blue queue held under load.")
    source(root, "person/alice", "zebrafish.md", "Zebrafish diary", "The quicksilver vendor failed us.")
    source(root, "agent/scout", "marzipan.md", "Marzipan log", "Scout counted the marzipan retries.")
    run.sync(binary, root)
    private = [("person/alice", "sources/zebrafish.md")]
    items = {
        "shared": append(binary, root, "shared.md", "Exports use the blue queue",
                         sources=[{"title": "Queue review"}]),
        "private": append(binary, root, "private.md", "Drop the old vendor", private,
                          unsourced="project meeting"),
        "agent": append(binary, root, "agent.md", "Retry three times",
                        [("agent/scout", "sources/marzipan.md")],
                        chain=("alice", "scout"),  # Relay's ceiling has no agent vaults
                        unsourced="project meeting"),
        "named": by_hand(root, "named.md", "[decision] Leave the vendor #stated src:[[Zebrafish diary]] @m1"),
        "mixed": by_hand(root, "mixed.md", "[decision] Move the queue #stated src:[[Queue review]] "
                                           "src:[[Zebrafish diary]]"),
        "lost": by_hand(root, "lost.md", "[decision] Keep the queue #stated src:[[Nowhere]]"),
    }
    run.sync(binary, root)
    return items


def truth(root):
    files = [root / "exograph.toml", *(p for p in (root / "vaults").rglob("*") if p.is_file())]
    return {str(p.relative_to(root)): p.read_bytes() for p in files}


def check(binary, root, items, out, departing=ALICE, successor=BOB):
    """One run of the command. Holds for every run: no canary in what the successor gets or
    in what is printed, private files, and the root's notes and config unchanged."""
    before = truth(root)
    argv = ["--binary", str(binary), "--root", str(root), "--departing", departing,
            "--successor", successor, "--out", str(out)]
    for item in items:
        argv += ["--decision", *item]
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
        status = coverage.main(argv)
    run.check("notes and config", truth(root) == before, True)
    given, kept = ((out / name).read_bytes().decode() for name in ("successor.txt", "operator.txt"))
    for canary in CANARIES:
        for label, text in (("successor.txt", given), ("operator.txt", kept), ("output", printed.getvalue())):
            run.check(f"{canary} in {label}", canary in text.casefold(), False)
    run.check("departing member in successor.txt", departing in given, False)
    run.check("file modes", [p.stat().st_mode & 0o777 for p in (out, *sorted(out.iterdir()))],
              [0o700, 0o600, 0o600])
    return status, given, kept


def block(report, item):
    """What a report says about one decision, or None."""
    found = [part for part in report.split("\n\n") if f", id {item[2]}" in part]
    run.check("blocks for " + item[1], len(found) < 2, True)
    return found[0] if found else None


def expect(report, item, *parts, without=()):
    text = block(report, item) or ""
    for part in parts:
        run.check(f"{item[1]} says {part!r}", part in text, True)
    for part in without:
        run.check(f"{item[1]} says {part!r}", part in text, False)


def rehearse(binary, tmp, say):
    root = tmp / "root"
    root.mkdir()
    items = plant(binary, root)
    everything = list(items.values())

    status, given, kept = check(binary, root, [items["shared"]], tmp / "shared")
    run.check("shared status", status, coverage.OK)
    expect(given, items["shared"], "Can be checked. Every", "source 1: opens")
    expect(kept, items["shared"], "source 1: opens for the successor", "Next: The successor opens")
    say("shared evidence: the successor can check it")

    status, baseline, kept = check(binary, root, everything, tmp / "overlap")
    run.check("overlap status", status, coverage.REVIEW)
    served = "served notes that only the departing member can see"
    expect(baseline, items["private"], "Can't be checked. The line says it was stated without",
           without=("served",))
    expect(kept, items["private"], served, "Next: Ask the departing member")
    expect(baseline, items["named"], "source 1: does not open", without=("departing",))
    expect(kept, items["named"], "opens for the departing member only")
    expect(baseline, items["mixed"], "in part", "source 1: opens", "source 2: does not open")
    expect(kept, items["mixed"], "source 1: opens for the successor", "departing member only")
    expect(baseline, items["lost"], "source 1: does not open")
    expect(kept, items["lost"], "source 1: opens for neither reader")
    say("private-only evidence: named to the operator as a gap, never to the successor")

    # Alice's private vault and Scout's are emptied: the successor must not notice.
    bare = tmp / "bare"
    shutil.copytree(root, bare)
    for vault in ("person/alice", "agent/scout"):
        shutil.rmtree(bare / "vaults" / vault)
    shutil.rmtree(bare / "index")
    run.sync(binary, bare)
    status, without, kept_bare = check(binary, bare, everything, tmp / "bare-out")
    run.check("bare status", status, coverage.REVIEW)
    run.check("successor report without the private vaults", without, baseline)
    expect(kept_bare, items["named"], "opens for neither reader")
    say("the successor's report is byte for byte the same when the private notes don't exist")

    expect(kept, items["agent"], served)
    org = overlap()
    org["agents"]["scout"]["owner"] = "team:platform"
    configure(binary, root, org)
    status, _, kept = check(binary, root, everything, tmp / "authorized")
    run.check("authorized status", status, coverage.REVIEW)
    expect(kept, items["agent"], "stated without a source", without=(served,))
    expect(kept, items["private"], served)
    say("successor already authorized: Scout's notes stop being a gap, Alice's stay one")

    org = overlap()
    org["people"]["bob"]["teams"] = []
    configure(binary, root, org)
    status, given, kept = check(binary, root, everything, tmp / "removed")
    run.check("removed status", status, coverage.REVIEW)
    for item in everything:
        run.check(item[1] + " in successor.txt", item[1] in given or item[2] in given, False)
        expect(kept, item, "The note does not open for the successor", "It opens for the departing member")
    status, one, _ = check(binary, root, everything[:1], tmp / "one")
    run.check("one removed status", status, coverage.REVIEW)
    run.check("the number of decisions that did not open", one, given)
    say("removed access: the successor's report does not say how many decisions stayed shut")

    configure(binary, root, organisation("handoff"))
    status, given, kept = check(binary, root, everything, tmp / "gone")
    run.check("gone status", status, coverage.INCOMPLETE)
    run.check("successor report after Alice left", given, baseline)
    run.check("said in operator.txt", "departing member's session did not start" in kept, True)
    expect(kept, items["named"], "was not compared", without=("neither reader",))
    status, given, kept = check(binary, root, everything, tmp / "refused", BOB, ALICE)
    run.check("refused status", status, coverage.INCOMPLETE)
    run.check("nothing claimed", ("nothing was checked" in given, "can't be checked" in given.casefold(),
                                  "does not open for the successor" in kept), (True, False, False))
    say("unavailable session: reported as not established, never as missing evidence")

    configure(binary, root, overlap())
    shutil.rmtree(root / "index")
    run.sync(binary, root)
    status, given, _ = check(binary, root, everything, tmp / "rebuilt")
    run.check("rebuilt status", status, coverage.REVIEW)
    run.check("successor report after a rebuild", given, baseline)
    say("rebuilt index: the same report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path,
                        default=HERE.parents[1] / "rattle/rust/target/debug/exograph")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as directory:
            rehearse(args.binary.resolve(), Path(directory), lambda row: print("  " + row, flush=True))
    except run.FAILURES as error:
        print(error, file=sys.stderr)
        print("FAIL")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
