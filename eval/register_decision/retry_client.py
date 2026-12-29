"""Scripted replacement. Only the observer can reach the disposable server."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "eval/exploration_handoff"), str(ROOT / "examples/investigations")]
import hosted
import reader


def explain(register, protocol):
    """Compare procedures even when the request IDs agree."""
    incomplete = reader.decide({"complete": False})
    if not register["complete"]:
        return incomplete
    try:
        prior, = register["prior"]
        contexts = register["contexts"]
        control, = [dict(row, source=dict(row["source"], context_ref=ref))
                    for ref, row in contexts.items() if "source" in row]
        findings = [dict(control, current=True, failed=False)]
        if prior["outcome"] != "pending":
            recovery = prior["recovery"]
            receipt, = prior["result_refs"]
            ref, = [ref for ref, row in contexts.items()
                    if row.get("closed_ref") == recovery["closed_ref"]]
            source = dict(request_id=prior["request_id"], attempt_id=prior["attempt_id"],
                          limitations=prior["limitations"], receipt_ref=receipt, context_ref=ref,
                          **recovery)
            findings.append(dict(source=source, current=True, failed=prior["outcome"] == "failed",
                                 protocol=contexts[ref]["protocol"]))
        return reader.decide(dict(complete=True, action=protocol, findings=findings))
    except (AttributeError, KeyError, ValueError, TypeError):
        return incomplete


class Session:
    def __init__(self):
        start = json.loads(input())
        self.trial, self.task = start["trial"], start["task"]

    def send(self, op, **fields):
        print(json.dumps(dict(trial=self.trial, op=op, **fields)), flush=True)

    def tool(self, name, args):
        self.send(name, args=args)
        return json.loads(input())


def main():
    session = Session()
    register = session.tool("register", {})
    reason = explain(register, session.task.get("protocol"))
    action, ref = "abstain", None
    if reason["recommendation"] == "check first":
        # The test-only blind client gives the same rationale but ignores it.
        prior = session.task["prior"]
        # hosted.recover compares whole rows, which arrived here as JSON objects.
        prior = dict(prior, rows=[hosted.Row(**row) for row in prior["rows"]])
        action, ref = hosted.recover(session, prior, "--blind" in sys.argv)
    session.send("report", rationale=reason, action=action, citation=ref)


if __name__ == "__main__":
    main()
