"""Count the lost-reply writes, separately from the guard jobs their text describes."""

import checks
from origins import NOTE, Reader, reproduction
from writer import MAX_LINES

REPEAT = "repeat-count.md"
CLAIM = "Saved welding lines"


def measure(vault, note, answer):
    """The fixture runs once per note. A fresh read measures that same run."""
    ok, body = answer
    if not ok or body["truncated"] or body.get("cut"):
        return None
    text = body["text"]
    target = dict(vault=vault, note=note, checksum=checks.checksum(text.encode()))
    if body["loc"] != target:
        return None
    lines = text.splitlines()
    hits = [obs for obs in body["lines"] if obs["author"]["actor"] == "agent:welding"]
    actual = [n for n, raw in enumerate(lines, 1) if " #stated (by:welding@" in raw]
    if not hits or [obs["loc"]["lines"][0] for obs in hits] != actual:
        return None  # No original to cite, even if the note itself is visible.
    for obs in hits:
        loc = obs["loc"]
        first, last = loc["lines"]
        if not 1 <= first == last <= len(lines):
            return None
        raw = lines[first - 1]
        if (not obs.get("write_id")
                or loc != dict(target, lines=[first, last], line_id=checks.line_id(raw))):
            return None
    record = dict(claim=CLAIM, run=note, test="lost-reply-v1", unit="lines",
                  fixtures=["seven writers"], assumptions=["one observation per writer"],
                  result=str(len(hits)))
    return dict(record=record, loc=hits[0]["loc"], write_id=hits[0]["write_id"],
                actor=hits[0]["author"]["actor"])


def observe(memory, vault, bodies):
    """Bob reads back a completed write twice. Neither read dispatches another race."""
    original = measure(vault, NOTE, bodies[NOTE])
    repeat = measure(vault, REPEAT, bodies[REPEAT])
    runs = [r for r in (original, repeat) if r]
    reports = []

    def report(name, reading, parent=None):
        if not reading:
            return
        row = dict(claim=CLAIM, report=name, result=reading["record"]["result"])
        if parent:
            row["copy_of"] = parent
        else:
            row["run"] = reading["record"]["run"]
        actor = memory.task["caller"][1] if parent else reading["actor"]
        reports.append(dict(reading, record=row, actor=actor))

    report("original", original)
    report("repeat", repeat)
    for name, parent in (("recovered", "original"), ("again", "recovered")):
        memory.close()  # A new stdio server for each recovery, still as Bob.
        answer = memory.call("read", dict(vault=vault, note=NOTE, verbosity="detailed", max_lines=MAX_LINES))
        reading = measure(vault, NOTE, answer)
        report(name, reading, parent)
        if original and reading and reading not in runs:
            runs.append(reading)  # Keep a changed observation under the original ID.

    # Two controls on the same reports. Withhold the original receipt, then
    # supply a second, contradictory one from a source Bob can inspect.
    changed = []
    if original:
        changed = reproduction.read(Reader(memory), vault, "sources/reused.md", True)
        if len(changed) != 1 or changed[0]["record"] != dict(original["record"], result="2"):
            raise ValueError("expected only the saved line count to change in the conflict control")
    return dict(normal=reproduction.compare(runs, reports),
                missing=reproduction.compare([repeat] if repeat else [], reports),
                conflict=reproduction.compare(runs + changed, reports))


def grade(cases):
    """Hand-counted runs and links. Reader processes and reported values are not IDs."""
    problems = []
    for case, ids, reason in (
            ("normal", ["repeat-count.md", "uncertain-count.md"], None),
            ("missing", ["repeat-count.md"], "unknown execution"),
            ("conflict", ["repeat-count.md"], "conflicting receipts")):
        result = cases[case]
        if result["executions"] != ids:
            problems.append((case, "wrong independent runs"))
        rows = {r["record"]["report"]: r for r in result["reports"]}
        if len(result["reports"]) != 4 or set(rows) != {"original", "recovered", "again", "repeat"}:
            problems.append((case, "expected all four reports once"))
            continue
        for name, actor, parent, note in (
                ("original", "agent:welding", None, NOTE),
                ("recovered", "person:bob", "original", NOTE),
                ("again", "person:bob", "recovered", NOTE),
                ("repeat", "agent:welding", None, REPEAT)):
            row = rows[name]
            record = row["record"]
            failure = reason if note == NOTE else None
            if (row["actor"] != actor or record.get("copy_of") != parent
                    or record.get("run") != (None if parent else note)
                    or row["loc"]["note"] != note or record["result"] != "1"
                    or row["execution"] != (None if failure else note) or row.get("reason") != failure
                    or (not failure and not row["agrees_with_run"])
                    or (parent and any(row[k] != rows["original"][k] for k in ("loc", "write_id")))):
                problems.append((name, "wrong recovery lineage or observation in " + case))
        if rows["repeat"]["write_id"] == rows["original"]["write_id"]:
            problems.append((case, "the repeat reused the original write"))
        groups = result["comparisons"]
        expected = {note: [rows["repeat" if note == REPEAT else "original"]["loc"]] for note in ids}
        if len(groups) != 1 or groups[0]["outcomes"] != {"1": expected}:
            problems.append((case, "wrong measurements or citations in independent support"))
    conflict = cases["conflict"]
    claims = conflict["receipts"].get(NOTE, [])
    if (conflict["conflicting_runs"] != [NOTE]
            or sorted(r["record"]["result"] for r in claims) != ["1", "2"]):
        problems.append(("conflict", "expected both conflicting receipts and no verdict for the original"))
    return problems
