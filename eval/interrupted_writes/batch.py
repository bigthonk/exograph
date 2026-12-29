#!/usr/bin/env python3
"""Which members of a recovered batch still hold? Run with the portable Cargo binary."""

import argparse
import datetime
import functools
import json
import os
import subprocess
import tempfile

import durable
import run
from run import BOB, LOG, NEW, PILOT, VAULT

TITLES = {LOG: "Log", NEW: "Night"}
MAX_HOPS = 4
AS_OF = "2026-12-10"  # after every change in the fixture


def citation(row):
    return dict(row["loc"], write_id=row["write_id"])


def effective(day):
    return isinstance(day, str) and datetime.date.fromisoformat(day).isoformat() == day and day <= AS_OF


def review_key(kind, loc):
    # A later append can change the checksum without changing this occurrence.
    return kind, loc["note"], loc["line_id"], loc["lines"][0]


class Batch:
    """One trusted reconcile-append check result. Never retain a note between reports."""

    def __init__(self, result):
        self.result = result
        # A fresh index can omit even the incoming edge when access narrows.
        # Remember which reviews we have seen, never serve a cached citation.
        self.reviews = {}

    def report(self, read, incoming):
        """Both callbacks run as the current reader. Only the judge can see vault files."""
        if self.result["status"] != "matched":
            return {"delivery": "unknown", "members": []}
        written = self.result["written"]
        ident = self.result["write_id"]
        report = {"delivery": "delivered", "members": [{"state": "unavailable"} for _ in written]}

        @functools.cache
        def note(path):
            if path in TITLES:
                body = read(path)
                if run.complete(body, path):
                    return body
            return None

        try:
            body = note(LOG)
        except (run.NotIndexed, RuntimeError):
            return report
        if not body:
            return report
        rows = [row for row in body["lines"] if row.get("write_id") == ident]
        if [{"line": r["loc"]["lines"][0], "line_id": r["loc"]["line_id"]} for r in rows] != written:
            return report

        relations = functools.cache(incoming)
        for member, row in zip(report["members"], rows):
            member["original"] = citation(row)
            try:
                self.follow(member, row, note, relations)
            except (run.NotIndexed, RuntimeError, ValueError, KeyError, TypeError, IndexError):
                # An unavailable tool, missing field or invalid date cannot establish currency.
                continue
        return report

    def reviews_at(self, body, row, incoming):
        """Require the detailed read and incoming relations to agree. Contradictions
        appear only in links. A pointer addresses every copy of a line ID (§4.4)."""
        loc = row["loc"]
        key = (loc["note"], loc["line_id"])
        number = loc["lines"][0]
        by = row.get("superseded_by", [])
        known = self.reviews.setdefault(key, set())
        for ref in by:
            if ref["vault"] != VAULT:
                return None
            known.add(review_key("supersedes", ref))
        summary = [s["by"] for s in body.get("superseded", []) if s["line"] == number]
        if summary != ([by] if by else []):
            return None

        links = incoming(*key)
        if not links or links["more"] is not False or VAULT not in links["vaults"]:
            return None
        occurrences = [r["loc"] for r in body["lines"] if r["loc"]["line_id"] == loc["line_id"]]
        reviews = set()
        supersedes = []
        for edge in links["edges"]:
            src = edge["from"]
            if (edge.get("cut") or edge["kind"] != "relation" or src["vault"] != VAULT
                    or edge["to"] not in occurrences):
                return None
            if edge["name"] in ("supersedes", "contradicts"):
                reviews.add(review_key(edge["name"], src))
            if edge["name"] == "supersedes":
                supersedes.append(src)
        known.update(reviews)
        if known != reviews or supersedes != by:
            return None
        return reviews

    def follow(self, member, row, note, incoming):
        visited = set()
        for depth in range(MAX_HOPS + 1):
            loc = row["loc"]
            path, ident = loc["note"], loc["line_id"]
            key = (path, ident)
            if key in visited or not effective(row["valid"]["from"]):
                return
            visited.add(key)
            reviews = self.reviews_at(note(path), row, incoming)
            if reviews is None:
                return
            by = row.get("superseded_by", [])
            if len(by) > 1 or any(kind == "contradicts" for kind, *_ in reviews):
                member["state"] = "contested"
                return
            if not by:
                if "to" not in row["valid"]:
                    member.update(state="replaced" if depth else "current", current=citation(row))
                return
            if depth == MAX_HOPS:
                return
            ref, = by
            target = note(ref["note"])
            if not target:
                return
            new, = [r for r in target["lines"] if r["loc"] == ref]
            pointer = dict(type="supersedes", target=TITLES[path], line_id=ident, resolved=True)
            if (new["category"] != "supersedes" or new["pointers"] != [pointer]
                    or not run.mcp.WRITE_ID.fullmatch(new["write_id"])
                    or row["valid"]["to"] != new["valid"]["from"]
                    or row["valid"]["from"] > new["valid"]["from"]):
                return
            row = new


def trial(e):
    """Lose one reply. Only the fixture sends writes and checks the files."""
    e.make_base()
    root = e.base
    request = e.request(root, LOG, run.WANTED)
    repeat = run.observation("The harbour is open")
    request["observations"] = [repeat, run.observation(run.WANTED), repeat]

    def reconcile(action):
        command = [e.binary, "reconcile-append", action, os.path.join(e.work, "before"),
                   "--harness", "harbour-app 1", "--root", root, *PILOT["flags"]]
        proc = subprocess.run(command, input=json.dumps(request), capture_output=True,
                              text=True, timeout=e.deadline, check=True)
        return json.loads(proc.stdout)

    if reconcile("capture") != {"status": "captured"}:
        raise RuntimeError("no baseline")
    with e.client(root, PILOT) as writer:
        writer.send("note_append", request)
        writer.leave()
        writer.server.proc.wait(timeout=e.deadline)
    e.synced(root)

    def citations(path):
        expected = durable.expected(root, VAULT, path, PILOT["reach"], run.WORDS)
        return [dict(vault=VAULT, note=path, checksum=expected["checksum"], lines=[n, n],
                     line_id=line_id, write_id=ident) for n, line_id, ident, _ in expected["lines"]]

    def review(path, category, target, day):
        claim = "Use berth five" if category == "supersedes" else "Berth five is closed"
        text = "%s [[%s#^%s]]" % (claim, TITLES[target["note"]], target["line_id"])
        call = e.request(root, path, text)
        call["observations"][0].update(category=category, date=day)
        with e.client(root, BOB) as editor:
            ok, answer = editor.call("note_append", call)
            if not ok or answer.get("unresolved"):
                raise RuntimeError("fixture review did not resolve")
        e.synced(root)

    originals = citations(LOG)[1:]
    if len(originals) != 3 or len({r["write_id"] for r in originals}) != 1:
        raise RuntimeError("expected three observations in one write")
    reports = {}
    before = durable.files(root)
    reader = Batch(reconcile("check"))

    def check(stage, state, replacement=None):
        with e.client(root, PILOT) as client:
            def incoming(note, ident):
                ok, answer = client.call("links", dict(vault=VAULT, note=note, line_id=ident,
                                                       kind=["relation"], direction="in", limit=100))
                return answer if ok else None

            got = reader.report(client.read, incoming)
        want = [dict(state="current", original=r, current=r) for r in originals]
        want[1] = dict(state=state, original=originals[1])
        if replacement:
            want[1]["current"] = replacement
        if got != {"delivery": "delivered", "members": want}:
            raise RuntimeError("%s: wrong delivery, member state or citation" % stage)
        reports[stage] = got

    check("lost reply", "current", originals[1])
    if durable.files(root) != before:
        raise RuntimeError("batch recovery changed the vault")
    review(NEW, "supersedes", originals[1], "2026-12-02")
    replacement, = citations(NEW)
    before = durable.files(root)
    if reconcile("check") != reader.result:
        raise RuntimeError("the correction changed the delivery verdict")
    check("corrected", "replaced", replacement)
    e.rebuild(root)
    check("rebuilt", "replaced", replacement)

    # Access is vault-wide. Deny just the replacement file in this disposable
    # root so the original is still readable. A new server may omit the edge.
    path = os.path.join(root, "vaults", VAULT, NEW)
    mode = os.stat(path).st_mode
    try:
        os.chmod(path, 0)
        with e.client(root, PILOT) as restricted:
            if restricted.read(NEW) is not None:
                raise RuntimeError("the replacement is still readable; run as an unprivileged user")
        check("restricted", "unavailable")
    finally:
        os.chmod(path, mode)
    if durable.files(root) != before:
        raise RuntimeError("reading the correction changed the vault")

    review(LOG, "contradiction", replacement, "2026-12-03")
    originals = citations(LOG)[1:4]  # the review changed Log's checksum
    before = durable.files(root)
    check("challenged correction", "contested")
    if durable.files(root) != before:
        raise RuntimeError("reading the challenge changed the vault")
    entries, _ = durable.log(before)
    # The seed, the batch, one replacement and one challenge.
    if len(entries) != 4:
        raise RuntimeError("wrong number of writes")
    return {"reports": reports, "extra_writes": len(entries) - 4}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="exograph-batch-") as work:
        evaluation = run.Evaluation(os.path.abspath(args.binary), work, deadline=60, kills=0)
        print(json.dumps(trial(evaluation), indent=2))


if __name__ == "__main__":
    main()
