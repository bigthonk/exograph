"""Propose reviews of current decisions citing an accepted retry investigation."""

import argparse
from collections import deque
from datetime import date
import fcntl
import json
from pathlib import Path
import re
import sys

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / name) for name in ("investigations", "decision-sensitivity")]
import investigate  # noqa: E402
from what_if import Reader, lineage, why  # noqa: E402

ORIGIN = investigate.VAULT
MAX_PROJECTS = 8
MAX_EDGES = 128
UNAVAILABLE = (why.CannotInspect, OSError, ValueError, KeyError, TypeError, IndexError,
               AttributeError, RecursionError)


def require(condition):
    if not condition:
        raise why.CannotInspect("incomplete evidence")


def accepted(args):
    """Resolve the opaque reference against the same locked ledger as investigate read."""
    with (args.state / ".lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        view = investigate.cycle(args, None)
    require(view["status"] == "human review")
    history = view["observations"]
    last = history[-1]
    receipt = last["result"]
    require(re.fullmatch("[0-9a-f]{32}", args.result)
            and receipt["result_refs"] == [args.result]
            and receipt["attempt_id"] == f"{view['proposal']}:{len(history)}"
            and receipt["outcome"] in investigate.ASSESSMENTS)
    return last


def source(server, vault, finding):
    result = finding["result"]
    ref, = result["result_refs"]
    target = dict(vault=vault, note=f"sources/retry-{ref}.md")
    body = why.page(server, "read", dict(target, max_lines=10))
    counts = ", ".join(map(str, finding["counts"]))
    expected = f"# Retry {ref}\n\nInvestigation {result['attempt_id']} counted {counts}.\n"
    loc = body["loc"]
    require(not body["truncated"] and body["text"] == expected
            and loc == dict(target, checksum=loc["checksum"]))
    return loc


def incoming(server, target):
    """A whole-note query can also return reviews of individual lines."""
    args = dict(vault=target["vault"], note=target["note"], direction="in",
                depth=1, kind=["relation"], limit=50)
    for _ in range(lineage.MAX_PAGES):
        page = why.page(server, "links", args)
        for edge in page["edges"]:
            require(edge["depth"] == 1 and edge["kind"] == "relation"
                    and all(edge["to"][k] == v for k, v in target.items())
                    and edge["from"]["vault"] == target["vault"])
            if edge["name"] == "src" and edge["to"] == target:
                yield edge["from"]
        if not page["more"]:
            return
        args["cursor"] = page["cursor"]
    raise why.CannotInspect("page limit")


def observation(server, loc):
    obs, text = why.observation(server, dict(vault=loc["vault"], note=loc["note"]),
                                loc["line_id"])
    require(obs["loc"] == loc)
    return obs, text


def control(obs, text, counts):
    match = re.match(r"^\s*- \[control\] Counted (\d+), (\d+), (\d+)\. ", text)
    require(match and obs["provenance"] == "stated" and len(obs["sources"]) == 1
            and obs["sources"][0]["resolved"] and "at" not in obs["sources"][0])
    measured = list(map(int, match.groups()))
    require(investigate.interpret(measured))
    return dict(loc=obs["loc"], counts=measured, conflicts=measured != counts)


def premise(server, obs, today):
    """Follow historical premises too. A correction does not retire their consumers."""
    loc = obs["loc"]
    note = {k: loc[k] for k in ("vault", "note", "checksum")}
    # A citation to a whole derived note must identify just this observation.
    require(lineage.read(server, note) == obs)
    changes = []
    if not lineage.current(obs, today):
        for replacement in obs.get("superseded_by", []):
            require(replacement["vault"] == loc["vault"])
            new, text = observation(server, replacement)
            if lineage.current(new, today):
                changes.append(dict(premise=loc, by=replacement, correction=text))
        if not changes:
            changes.append(dict(premise=loc, by=None))
    return note, changes


def add_review(decisions, reviews, loc, text, path, changes):
    key = lineage.key(loc)
    if key not in decisions:
        review = dict(project=loc["vault"], decision=text, path=path + [loc],
                      other_paths=[], changes=list(changes), status="open",
                      dependency="direct" if len(path) == 1 else "indirect")
        decisions[key] = review
        reviews.append(review)
        return
    review = decisions[key]
    review["other_paths"].append(path + [loc])
    for change in changes:
        if change not in review["changes"]:
            review["changes"].append(change)


def dependencies(server, root, report, today):
    """Walk simple paths breadth first, counting repeats and cycle closures too."""
    vault = root["vault"]
    todo = deque([(root, [root], [])])
    decisions = {}
    visits = 0
    while todo:
        target, path, changes = todo.popleft()
        for loc in incoming(server, target):
            visits += 1
            require(visits <= MAX_EDGES)
            if loc in path:
                continue
            try:
                obs, text = observation(server, loc)
                kind = obs["category"]
                require(any(s["resolved"] for s in obs["sources"]))
                if any(not s["resolved"] for s in obs["sources"]):
                    report["status"] = "incomplete"
                if target == root and kind == "withdrawal":
                    if lineage.withdrawal(server, obs, root, today):
                        report["withdrawals"].append(loc)
                elif target == root and kind == "control":
                    if lineage.current(obs, today):
                        report["controls"].append(control(obs, text, report["finding"]["counts"]))
                elif vault != ORIGIN and kind == "premise":
                    note, updates = premise(server, obs, today)
                    todo.append((note, path + [loc], changes + updates))
                elif (vault != ORIGIN and kind == "decision" and obs["provenance"] == "stated"
                      and lineage.current(obs, today)):
                    add_review(decisions, report["reviews"], loc, text, path, changes)
            except UNAVAILABLE:
                report["status"] = "incomplete"


def scope(server, args):
    ok, body, _ = server.call("status", {})
    info = body["server"]
    require(ok and not why.was_cut(body) and not info.get("config_error")
            and info["chain"] == [*args.parents, args.actor] and ORIGIN in info["vaults"])
    return set(info["vaults"]), any(body["vault"]["skipped"].values())


def trace(server, args):
    unavailable = dict(status="incomplete", finding=None, origin=None, reviews=None, revoked=None,
                       disputed=None, controls=None, withdrawals=None)
    try:
        allowed, skipped = scope(server, args)
        finding = accepted(args)
        today = date.today().isoformat()
        report = dict(finding=finding, reviews=[], controls=[], withdrawals=[],
                      status="incomplete" if skipped else "complete")
        report["origin"] = source(server, ORIGIN, finding)
        for vault in [ORIGIN, *sorted(set(args.project))]:
            try:
                require(vault in allowed)
                root = report["origin"] if vault == ORIGIN else source(server, vault, finding)
                dependencies(server, root, report, today)
            except UNAVAILABLE:
                report["status"] = "incomplete"
        require(scope(server, args) == (allowed, skipped))
    except UNAVAILABLE:
        return unavailable

    incomplete = report["status"] == "incomplete"
    if not incomplete:
        report["status"] = "review proposed" if report["reviews"] else "none recorded"
    # Positive evidence survives incomplete coverage. Absence then says nothing.
    withdrawals = {loc["vault"] for loc in report["withdrawals"]}
    report["revoked"] = ORIGIN in withdrawals or (None if incomplete else False)
    report["disputed"] = any(c["conflicts"] for c in report["controls"]) or (
        None if incomplete else False)
    for review in report["reviews"]:
        steps = ["Ask the owner to recheck the cited assumptions before relying on this policy."]
        if incomplete:
            steps.append("Resolve missing evidence before drawing a conclusion.")
        if report["revoked"] or review["project"] in withdrawals:
            steps.append("Seek independent support for the withdrawn finding.")
        if report["disputed"]:
            steps.append("Compare the conflicting control with the original retry conditions.")
        if review["changes"]:
            steps.append("Check whether the changed premise still applies.")
        review["proposed"] = steps
    return report


def investigation_args(parser):
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--records", type=Path, default=EXAMPLES / "investigations/records.json")
    parser.add_argument("--result", required=True)
    parser.set_defaults(command="read")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    investigation_args(parser)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--project", action="append", required=True, metavar="VAULT")
    args = parser.parse_args()
    args.binary = args.binary.absolute()
    if ORIGIN in args.project or len(args.project) > MAX_PROJECTS:
        parser.error("choose up to eight consumer vaults outside team/dock")
    report = trace(Reader(args), args)
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(report["status"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
