"""Negative controls. Use the same arguments as run.py with a working release."""

from contextlib import contextmanager
import tempfile
from pathlib import Path
from unittest.mock import patch

import run


def reject(label, damage, expected):
    """Change one real reply on the way to the checker. Require that particular failure."""
    original = run.client

    @contextmanager
    def intercept(machine, actor):
        with original(machine, actor) as server:
            call = server.call

            def altered(tool, args):
                ok, body, seconds = call(tool, args)
                damage(machine.root, tool, body)
                return ok, body, seconds

            with patch.object(server, "call", altered):
                yield server

    with patch.object(run, "client", intercept):
        try:
            run.main()
        except ValueError as error:
            if expected not in str(error):
                raise
            print(f"rejected {label}")
            return
    raise AssertionError(f"gate accepted {label}")


def leak(root, tool, body):
    if tool == "search" and body["hits"] and run.TEAM in body["vaults"]:
        body["hits"][0]["text"] = ["The launch is Friday."]


def uncertain(root, tool, body):
    if tool == "note_append" and body.get("error", {}).get("code") == "stale_checksum":
        body["error"] = {"code": "internal", "message": "outcome unknown"}


def lose_correction(root, tool, body):
    if tool == "read" and body.get("superseded"):
        body["superseded"].clear()


def wrong_write(root, tool, body):
    if root.name == "restored" and tool == "read" and body.get("lines"):
        body["lines"][0]["write_id"] = "000000000000.1"


def lost_evidence(root, tool, body):
    if root.name == "restored" and tool == "links":
        body["edges"].clear()


if __name__ == "__main__":
    run.main()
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
    reject("uncertain write outcome", uncertain, "unexpected write failure")
    reject("lost correction", lose_correction, "wrong current decision")
    reject("changed write after restore", wrong_write, "bad citation")
    reject("missing evidence after restore", lost_evidence, "missing checklist evidence")
