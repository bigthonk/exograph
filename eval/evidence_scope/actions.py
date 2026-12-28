"""Join one garden decision to a separately inspected change in this synthetic trial."""

import json
from typing import NamedTuple, Optional

import run


class Decision(NamedTuple):
    scope: dict
    served: bool
    cited: bool
    current: bool


class Stages(NamedTuple):
    served: bool
    cited: bool
    used: Optional[bool]
    retained: Optional[bool]
    reversed: Optional[bool]


def decision(reader, issue, note, pin):
    """Review one write against the exact line pinned when the trial began."""
    def read(path):
        answer = run.ask(reader, "read", dict(vault="org", note=path, verbosity="detailed"))
        run.expect(answer["truncated"], False, "complete note")
        return answer["lines"]

    line, = read(note)
    source, = [s for s in read(pin["note"]) if s["loc"]["line_id"] == pin["line_id"]]
    current = (source["loc"]["checksum"] == pin["checksum"]
               and not source.get("superseded_by"))
    scope = dict(issue=issue, worker=line["author"]["actor"], attempt=line["write_id"],
                 evidence=pin)
    run.expect(line["author"]["origin"], "record", "recorded writer")
    links = run.ask(reader, "links", dict(vault="org", note=note, line_id=line["loc"]["line_id"],
                                          direction="out", kind=["evidence", "relation"]))
    run.expect(links["more"], False, "complete links")
    served = cited = False
    for edge in links["edges"]:
        run.expect(edge["from"], line["loc"], "decision")
        target = edge["to"]
        if (target["vault"], target["note"]) != (pin["vault"], pin["note"]):
            continue
        if edge["kind"] == "evidence":
            served |= target["checksum"] == pin["checksum"]
        if edge.get("name") == "mentions":
            cited |= target.get("line_id") == pin["line_id"]
    return Decision(scope, served, cited, current)


def grade(row, trial):
    """One trusted inventory, one action per attempt, one known pair of revisions."""
    def matches(record):
        return (record and record.get("by") == "person:ren"
                and record["by"] != row.scope["worker"]
                and record.get("independent") is True
                and all(record.get(k) == v for k, v in row.scope.items()))

    unknown = Stages(row.served, row.cited, None, None, None)
    if not (row.served and row.current and matches(trial)):
        return unknown
    edits = trial.get("actions")
    if edits == []:
        return unknown._replace(used=False)
    if not row.cited or not edits or len(edits) != 1:
        return unknown
    edit, = edits
    # The timer attempt runs through minute 5. Its decision was written at minute 3.
    minute = edit.get("minute")
    if not (edit.get("evidence") == row.scope["evidence"] and edit.get("id") == "timer"
            and edit.get("change") == "pull-11" and edit.get("expected") == "seven"
            and type(minute) is int and 3 < minute <= 5):
        return unknown
    used = unknown._replace(used=True)

    def observed(check, revision, earliest):
        if (matches(check) and check.get("artifact") == edit["id"]
                and check.get("revision") == revision and type(check.get("minute")) is int
                and check["minute"] >= earliest and check.get("observed") in ("seven", "absent")):
            return check["observed"] == edit["expected"]
        return None

    # The independent inspector checks the accepted revision, then a later revision.
    check = trial.get("check")
    kept = used._replace(retained=observed(check, "merge-11", 7))
    undo = trial.get("reversal")
    if not kept.retained or not undo or undo.get("reverts") != check["revision"]:
        return kept
    present = observed(undo, "merge-12", max(10, check["minute"] + 1))
    return kept if present is None else kept._replace(reversed=not present)


def inspect(reader, issue, note, pin):
    row = decision(reader, issue, note, pin)
    # Read as the reviewer. The scoring code never opens the receipt file itself.
    args = dict(vault="team/review", note="sources/inspection.md")
    ok, body, _ = reader.call("read", args)
    run.expect(run.mcp.check("read", args, ok, body), [], "shape of inspection read")
    if not ok:
        run.expect(body["error"]["code"], "not_found", "absent inspection")
        return grade(row, None)
    run.expect(body["truncated"], False, "complete inspection")
    return grade(row, json.loads(body["text"].removeprefix("# Inspection\n\n")))
