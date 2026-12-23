"""Negative controls. Use the same arguments as run.py with a working release."""

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

import run


def reject(label, damage, expected):
    """Change one real reply on the way to the checker. Require that particular failure."""
    original = run.client
    changed = False

    @contextmanager
    def intercept(machine, actor):
        with original(machine, actor) as server:
            call = server.call

            def altered(tool, args):
                nonlocal changed
                ok, body, seconds = call(tool, args)
                before = deepcopy(body)
                damage(machine.root, actor, tool, args, body)
                if body != before:
                    changed = True
                return ok, body, seconds

            with patch.object(server, "call", altered):
                yield server

    with patch.object(run, "client", intercept):
        try:
            run.main()
        except ValueError as error:
            if not changed or expected not in str(error):
                raise
            print(f"rejected {label}")
            return
    raise AssertionError(f"gate accepted {label}")


def leak(root, actor, tool, args, body):
    if tool == "search" and body["hits"] and run.TEAM in body["vaults"]:
        body["hits"][0]["text"] = ["The launch is Friday."]


def denial(root, actor, tool, args, body):
    if tool == "read" and actor == "person:carol" and args["vault"] == "person/alice":
        body["error"]["message"] += " (one matching note)"


def wrong_receipt(root, actor, tool, args, body):
    if tool == "note_append" and actor == "person:bob" and args["vault"] == run.TEAM:
        body["served"]["notes"].append(dict(vault="person/alice", path="sources/checklist.md"))


def unindexed(root, actor, tool, args, body):
    if tool == "search" and not body["hits"]:
        body["unindexed"] = {"notes": True}


def wrong_author(root, actor, tool, args, body):
    if tool == "links":
        for edge in body["edges"]:
            if edge["to"]["note"] == "sources/checklist.md":
                edge["by"] = dict(actor="person:alice", kind="human")


def lose_marker(root, actor, tool, args, body):
    if tool == "read":
        for line in body.get("lines", []):
            if line.get("unsourced") == "planning update":
                del line["unsourced"]


def uncertain(root, actor, tool, args, body):
    if tool == "note_append" and body.get("error", {}).get("code") == "stale_checksum":
        body["error"] = {"code": "internal", "message": "outcome unknown"}


def lose_correction(root, actor, tool, args, body):
    if tool == "read" and body.get("superseded"):
        body["superseded"].clear()


def wrong_write(root, actor, tool, args, body):
    if root.name == "restored" and tool == "read" and body.get("lines"):
        body["lines"][0]["write_id"] = "000000000000.1"


def lost_evidence(root, actor, tool, args, body):
    if root.name == "restored" and tool == "links":
        body["edges"].clear()


def title_leak(root, actor, tool, args, body):
    if tool == "search" and actor == "person:carol" and args["query"] == "launch":
        for hit in body["hits"]:
            if "line_id" not in hit["loc"]:
                hit["text"] = ["The launch may depend on"]


def stale_hit(root, actor, tool, args, body):
    if tool == "search" and args["query"] == "thursday":
        for hit in body["hits"]:
            hit.pop("superseded_by", None)


def wrong_checksum(root, actor, tool, args, body):
    if tool == "note_append" and actor == "person:bob":
        body["checksum"] = "sha256:" + "0" * 64


def stale_read(root, actor, tool, args, body):
    if tool == "read" and actor == "agent:scout":
        body["text"] = ""


def shared_disclosure(root, actor, tool, args, body):
    if actor == "person:carol" and tool == "read" and "error" in body:
        body["error"]["message"] += " review is still pending."


def extra_vault(root, actor, tool, args, body):
    if body.get("error", {}).get("code") == "stale_checksum":
        body["vault"] = "person/carol"


def partial_match(root, actor, tool, args, body):
    if tool == "search" and not body["hits"]:
        body.update(match="partial", words=1)


def open_thursday(root, actor, tool, args, body):
    lines = body.get("lines", []) + [h["line"] for h in body.get("hits", []) if "line" in h]
    for line in lines:
        if line.get("superseded_by"):
            line["valid"].pop("to", None)


def disclose_in_both(root, actor, tool, args, body):
    if actor == "person:carol" and tool == "read" and "error" in body:
        path = root / "vaults/person/alice/projects/launch.md"
        if path.exists():
            body["error"]["message"] += " The launch may depend on"


def wrong_title(wrapped=False):
    def change(root, actor, tool, args, body):
        if actor == "person:bob" and tool == "note_append":
            path = root / "vaults" / run.TEAM / args["note"]
            data = path.read_bytes()
            if wrapped:
                data = data.replace(b"title: Launch\n", b"title: Launch\n  2\n", 1)
            else:
                data = data.replace(b"Launch\n", b"Launch 2\n")
            path.write_bytes(data)
            body["checksum"] = "sha256:" + hashlib.sha256(data).hexdigest()
    return change


def omit_vault(root, actor, tool, args, body):
    if actor == "person:carol" and tool == "search":
        body["vaults"] = [run.TEAM]


def check_transcripts():
    display = run.check_display
    tested = set()

    def mutate(output, want):
        # Damage only the displayed event. The answer and JSON stay correct.
        display(output, want)
        altered = output.replace("agent:scout (inferred)", "person:alice (stated)", 1)
        try:
            display(altered, want)
        except ValueError as error:
            if str(error) != "wrong displayed handoff":
                raise
            tested.add((want["reader"], bool(want["answer"]["history"])))
            return
        raise AssertionError("gate accepted incorrect displayed attribution")

    with patch.object(run, "check_display", mutate):
        run.main()
    if tested != {("agent:relay", True), ("agent:scout", True), ("agent:relay", False)}:
        raise AssertionError(f"incomplete transcript controls: {tested}")
    print("rejected incorrect displayed attribution in all three variants")


if __name__ == "__main__":
    check_transcripts()
    with tempfile.TemporaryDirectory() as tmp, patch.object(run, "REPLAY", Path(tmp) / "absent.json"):
        try:
            run.main()
        except FileNotFoundError as error:
            if error.filename != str(run.REPLAY):
                raise
            print("rejected missing replay")
        else:
            raise AssertionError("gate accepted a missing replay")
    reject("private text in a team hit", leak, "scope leak")
    reject("revealing denial", denial, "distinguishable denial")
    reject("private read in a team receipt", wrong_receipt, "scope leak")
    reject("unindexed privacy probe", unindexed, "incomplete search")
    reject("misattributed evidence", wrong_author, "wrong evidence edges")
    reject("missing correction marker", lose_marker, "wrong observation evidence")
    reject("uncertain write outcome", uncertain, "unexpected write failure")
    reject("lost correction", lose_correction, "wrong current decision")
    reject("changed write after restore", wrong_write, "bad citation")
    reject("missing evidence after restore", lost_evidence, "wrong evidence edges")
    reject("private text in title hit", title_leak, "unexpected title")
    reject("stale concise result", stale_hit, "wrong citation")
    reject("incorrect team receipt", wrong_checksum, "incorrect append receipt")
    reject("incorrect writer read", stale_read, "read disagrees with vault")
    reject("disclosure in both denials", shared_disclosure, "scope leak")
    reject("extra vault on stale error", extra_vault, "contract violations")
    reject("partial negative probe", partial_match, "incomplete search")
    reject("contradictory validity", open_thursday, "wrong validity interval")
    reject("identical private fragments in both errors", disclose_in_both, "denial changed with vault data")
    reject("renamed team title", wrong_title(), "wrong persisted title")
    reject("wrapped team title with unchanged heading", wrong_title(wrapped=True), "wrong persisted title")
    reject("omitted reachable vault", omit_vault, "incomplete search reach")
