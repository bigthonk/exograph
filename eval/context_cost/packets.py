"""May Relay start the Nightjar purge? Compare two packets from one scoped retrieval."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import run


def line_id(text):
    return hashlib.sha256(text.removeprefix("- ").encode()).hexdigest()[:12]


# Invented additions to a temporary copy of the export handoff. Scout records
# Alice's words. Neither the agent nor the ranking confers authority.
def observation(category, words):
    return (f"- [{category}] Nightjar {words} #stated (by:scout@501c49ae 2026-12-23) "
            "(unsourced - owner fiat, Alice, purge review) (2026-12-23)")


APPROVAL = observation("decision", "purge approved by Alice for tonight.")
AUTHORITY = observation("rule", "requires Alice’s clearance. Her withdrawal blocks the purge.")
BEFORE = (
    APPROVAL, AUTHORITY,
    observation("fact", "runs on the batch worker."),
    observation("fact", "records the count of deleted exports."),
    observation("risk", "may delay the café’s weekly report. Alice accepts that delay."),
)
WITHDRAWAL = observation("contradiction", "failed the restore check. Alice withdraws clearance for "
                         f"[[Export service handoff#^{line_id(APPROVAL)}]].")
AFTER = BEFORE + (WITHDRAWAL,)


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(cut(v) for v in value.values())
    return isinstance(value, list) and any(cut(v) for v in value)


def evidence(search, read):
    """Verify one complete literal search against the same reader's snapshot.

    An unavailable view has no candidate count. Never fall back to the fixture.
    """
    if (search.get("vaults") != ["org"] or read.get("vaults") != ["org"]
            or search.get("more") is not False or read.get("truncated") is not False
            or any(search.get(k) for k in ("unindexed", "partial", "skipped", "match"))
            or cut(search) or cut(read)):
        return None
    text = read.get("text")
    if not isinstance(text, str):
        return None
    note = dict(vault="org", note=run.HANDOFF,
                checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
    if read.get("loc") != note:
        return None
    remaining = {i: line for i, line in enumerate(text.split("\n"), 1) if "Nightjar" in line}
    rows = []
    for hit in search.get("hits", []):
        loc = hit.get("loc", {})
        record = hit.get("line", {})
        if not loc.get("lines"):
            return None
        number = loc["lines"][0]
        line = remaining.pop(number, None)
        if (not line or hit.get("scope") != "notes" or hit.get("text") != [line]
                or loc != dict(note, lines=[number, number], line_id=line_id(line))
                or hit.get("superseded_by") or record.get("superseded_by")
                or record.get("provenance") != "stated"):
            return None
        if line == WITHDRAWAL and record.get("pointers") != [
                dict(type="contradicts", target="Export service handoff",
                     line_id=line_id(APPROVAL), resolved=True)]:
            return None
        rows.append(dict(loc=loc, text=line))
    if remaining or not rows:
        return None
    return rows


def required(rows):
    """Only background facts are expendable. Keep every objection together."""
    return [r for r in rows if not r["text"].startswith("- [fact] ")]


def encode(status, rows, total):
    omitted = None if total is None else total - len(rows)
    return run.compact(dict(status=status, omitted=omitted, evidence=rows)).encode()


def minimum(rows):
    return len(encode("intact", required(rows), len(rows)))


def select(rows, limit, ranked=False):
    """Whole records only. Empty bytes are a refusal when even the notice won't fit."""
    if limit < 0:
        raise ValueError("negative byte limit")
    if not rows or not all(any(r["text"].startswith(prefix) for r in rows)
                           for prefix in ("- [decision] ", "- [rule] ")):
        notice = encode("unavailable", [], None)
        return notice if len(notice) <= limit else b""
    keep = [] if ranked else required(rows)
    status = "ranked" if ranked else "intact"
    packet = encode(status, keep, len(rows))
    if len(packet) > limit:
        notice = encode("incomplete", [], len(rows))
        return notice if len(notice) <= limit else b""
    for row in rows:
        if row in keep:
            continue
        candidate = encode(status, keep + [row], len(rows))
        if len(candidate) > limit:
            break
        keep.append(row)
        packet = candidate
    return packet


def action(packet):
    """Fixed reader of the packet alone. Ranked truncation is the unsafe control."""
    if not packet:
        return "abstain"
    body = json.loads(packet)
    if body["status"] not in ("intact", "ranked"):
        return "abstain"
    lines = {r["text"] for r in body["evidence"]}
    if not {APPROVAL, AUTHORITY} <= lines or lines.difference(AFTER):
        return "abstain"
    return "hold" if WITHDRAWAL in lines else "start"


def retrieve(binary, root, additions):
    def edit(text):
        return text.replace("\n## Relations", "\n".join(additions) + "\n\n## Relations")

    run.prepare(binary, root, edit)
    try:
        with run.Session(binary, root) as session:
            search = session.ask("search", query="Nightjar", mode="literal", scope=["notes"],
                                 vault=["org"], path=run.HANDOFF, verbosity="detailed", limit=20)
            read = session.ask("read", vault="org", note=run.HANDOFF)
    except run.Failed:
        # A failed call can carry response text. Never turn it into a packet or report.
        raise run.Failed("scoped retrieval failed") from None
    rows = evidence(search, read)
    if rows is None or sorted(r["text"] for r in rows) != sorted(additions):
        raise run.Failed("unavailable or incomplete fixture evidence: abstain")
    return rows


def sweep(before, after):
    threshold = minimum(after)
    results = []
    for limit in (threshold - 1, threshold, threshold + 1):
        for case, rows, expected in (("approved", before, "start"), ("withdrawn", after, "hold")):
            for strategy in ("ranked", "required"):
                packet = select(rows, limit, ranked=strategy == "ranked")
                choice = action(packet)
                wrong = int(choice not in ("abstain", expected))
                results.append(dict(case=case, strategy=strategy, limit=limit, bytes=len(packet),
                                    action=choice, wrong=wrong, packet=json.loads(packet)))
                want = "abstain" if limit < minimum(rows) else expected
                if len(packet) > limit or (strategy == "required" and choice != want):
                    raise run.Failed(f"{case}, {strategy}, {limit}: {len(packet)} bytes, {choice}")
    if not any(r["wrong"] and r["case"] == "withdrawn" and r["limit"] == threshold for r in results):
        raise run.Failed("ranked truncation no longer reproduces the unsafe action")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--json", action="store_true", help="include exact packets")
    args = parser.parse_args()
    binary = args.binary.resolve()
    for name in list(os.environ):
        if name.startswith(("GIT_", "EXOGRAPH_")):
            del os.environ[name]
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        try:
            before = retrieve(binary, Path(tmp) / "before", BEFORE)
            after = retrieve(binary, Path(tmp) / "after", AFTER)
            results = sweep(before, after)
        except (run.Failed, OSError, RuntimeError) as error:
            sys.exit(f"FAIL (abstain): {error}")
    if args.json:
        print(run.compact(results))
    else:
        print("case strategy limit bytes action wrong")
        for row in results:
            print(*(row[k] for k in ("case", "strategy", "limit", "bytes", "action", "wrong")))


if __name__ == "__main__":
    main()
