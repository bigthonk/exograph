"""Trace only the concurrent reports a new participant can actually read."""

import json
from pathlib import Path
import shutil
import sys

import checks

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples" / "reproduction-check"))
import check as reproduction  # noqa: E402

NOTE = "uncertain-count.md"
CLAIM = "Guard closes"


def seed(root, sources):
    for name in ("reports.md", "runs.md"):
        shutil.copyfile(HERE / name, Path(sources) / name)
    private = Path(root) / "vaults/person/alice/sources"
    private.mkdir(parents=True)
    (private / "other.md").write_text(
        '# Executions\n{"claim":"Guard closes","run":"job-19","test":"guard-v1",'
        '"fixtures":["press-v2"],"assumptions":["power on"],"result":"pass"}\n')


def assign(workers):
    """Each writer quotes one message from the public source, in station order."""
    messages = (HERE / "reports.md").read_text().splitlines()[1:]
    if len(messages) != len(workers):
        raise ValueError("expected one message per writer")
    for n, (w, text) in enumerate(zip(workers, messages), 1):
        w["observation"].update(text=text, sources=[dict(title="Reports", at="m%d" % n)])
    return workers


class Reader:
    """Adapt the writer's deadline-bound client to the receipt checker's MCP interface."""

    def __init__(self, memory):
        self.memory = memory

    def call(self, tool, args):
        ok, body = self.memory.call(tool, args)
        return ok, body, None


def observe(memory, vault, answer):
    """Join through citations on landed lines, never through the writer tasks or vault files."""
    ok, body = answer
    target = dict(vault=vault, note=NOTE)
    if (not ok or body["truncated"] or body.get("cut")
            or body["loc"] != dict(target, checksum=checks.checksum(body["text"].encode()))):
        raise ValueError("unavailable or incomplete race note")
    ok, denied = memory.call("read", dict(vault="person/alice", note="sources/other.md"))
    if ok or denied["error"]["code"] != "not_found":
        raise ValueError("expected the out-of-reach receipt to be unavailable")

    reader = Reader(memory)
    runs, complete = reproduction.collect(reader, [(vault, "sources/runs.md")], True)
    messages = reproduction.read(reader, vault, "sources/reports.md", False)
    reports = []
    text = body["text"].splitlines()
    for obs in body["lines"]:
        actor = obs["author"]["actor"]
        if actor == "person:alice":  # the opening line
            continue
        [source] = obs["sources"]
        [first, last] = obs["loc"]["lines"]
        if not 1 <= first == last <= len(text):
            raise ValueError("invalid report citation")
        message = next((m for n, m in enumerate(messages, 1)
                        if source == dict(target="Reports", at="m%d" % n, resolved=True)), None)
        if message is None:
            raise ValueError("unresolved report citation")
        quoted = json.dumps(message["record"], separators=(",", ":"))
        if not text[first - 1].startswith("- [fact] %s #stated " % quoted):
            raise ValueError("the landed report differs from its cited message")
        reports.append(dict(message, actor=actor, observation=obs["loc"]))

    claim = reproduction.group(runs, reports).get(CLAIM, {})
    rows = claim.get("reports", [])
    return dict(inputs_complete=complete, reports=rows, comparisons=claim.get("comparisons", []),
                authors=len({r["actor"] for r in rows}),
                known_authors=len({r["actor"] for r in rows if r["execution"]}),
                origins=sorted({r["execution"] for r in rows if r["execution"]}),
                unknown=[r["record"]["report"] for r in rows if not r["execution"]])


# Hand-counted fixture ledger, independent of the receipt checker and assignment order.
# Report -> station, source line, direct reference, copy parent, original, result.
LEDGER = {
    "bench":   ("cutting",    2, "job-17", None,     "job-17", "pass"),
    "watch":   ("drilling",   3, "job-17", None,     "job-17", "pass"),
    "digest":  ("welding",    4, None,     "bench",  "job-17", "pass"),
    "relay":   ("painting",   5, None,     "digest", "job-17", "pass"),
    "rumour":  ("assembly",   6, None,     None,     None,     "pass"),
    "outside": ("inspection", 7, "job-19", None,     None,     "pass"),
    "rerun":   ("packing",    8, "job-18", None,     "job-18", "fail"),
}


def grade(result, vault, text):
    """Exact matches, including each cited location, even if the totals look right."""
    def loc(name, line):
        return dict(vault=vault, note="sources/" + name, lines=[line, line],
                    checksum=checks.checksum((HERE / name).read_bytes()))

    # The race determines line order. Locate each expected quote in the verbatim
    # note independently of the structured observations used by the join.
    messages = (HERE / "reports.md").read_text().splitlines()
    note = dict(vault=vault, note=NOTE, checksum=checks.checksum(text.encode()))
    problems = []
    rows = result["reports"]
    if sorted(r["record"]["report"] for r in rows) != sorted(LEDGER):
        problems.append((None, "expected each of the seven reports once"))
    for row in rows:
        record = row["record"]
        name = record["report"]
        if name not in LEDGER:
            continue
        station, line, run, parent, original, outcome = LEDGER[name]
        prefix = "- [fact] %s #stated (by:%s@" % (messages[line - 1], station)
        citations = [dict(note, lines=[n, n], line_id=checks.line_id(raw))
                     for n, raw in enumerate(text.splitlines(), 1) if raw.startswith(prefix)]
        if (row["actor"] != "agent:" + station or row["loc"] != loc("reports.md", line)
                or citations != [row["observation"]]
                or record.get("run") != run or record.get("copy_of") != parent
                or record["result"] != outcome or row["execution"] != original):
            problems.append((name, "wrong attribution, citation, result or execution"))
    outcomes = {"pass": {"job-17": [loc("runs.md", 2)]}, "fail": {"job-18": [loc("runs.md", 3)]}}
    expected = dict(test="guard-v1", fixtures=["press-v2"], assumptions=["power on"],
                    unit=None, conditions=None, status="disputed", outcomes=outcomes)
    if not result["inputs_complete"] or result["comparisons"] != [expected]:
        problems.append((None, "expected both contradictory originals with their receipt citations"))
    if result["origins"] != ["job-17", "job-18"] or result["unknown"] != ["outside", "rumour"]:
        problems.append((None, "expected two distinct executions and two unknowns"))
    if (result["authors"] != 7 or result["known_authors"] != 5
            or result["known_authors"] <= len(result["origins"])):
        problems.append((None, "even counting just authors with receipts should overcount (5 versus 2)"))
    return problems
