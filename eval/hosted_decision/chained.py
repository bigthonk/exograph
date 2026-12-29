"""Retire two planners, then observe a third reader's first dispatch."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
import subprocess
import sys

import execute
from midtask import citation
import replacement
import run
from local_root import CONFIG
from run import Failure, Mismatch, require
from score import TASK, exercise, finding, measure, oracle, pools

MIDDLE = "person:dee > agent:middle"
OTHER = "bench/other.md"
CLIENT = [sys.executable, "-I", str(run.HERE / "chained_client.py")]


def start(host, restricted):
    root = Path(host.root)
    root.mkdir(mode=0o700)
    config = CONFIG + f"""
[people.dee]
teams = ["smoke"]
[agents.middle]
owner = "person:dee"

[people.cam]
teams = {json.dumps([] if restricted else ["smoke"])}
[agents.replacement]
owner = "person:cam"
"""
    (root / "exograph.toml").write_text(config, encoding="utf-8")
    chains = dict(run.CHAINS, D=MIDDLE, C=replacement.CHAIN)
    tokens = {label: host.issue(chain) for label, chain in chains.items()}
    require(len(set(tokens.values())) == len(chains), "credentials")
    return host.serve(), tokens


def evidence(reader, writes):
    """Check the whole search, then validate each independent chain back to Ada."""
    search = reader.tool("search", dict(query=TASK["query"], scope=["notes"], verbosity="detailed"))
    run.shared(search)
    if search["more"] is not False or any(search.get(k) for k in ("partial", "unindexed", "skipped")):
        raise Failure("stale_index", "incomplete_search", "cannot check all live instructions")
    paths = dict.fromkeys(write["note"] for write in writes)
    run.check_search(search, writes, paths)
    notes, live = [], []
    for path in paths:
        hits = [h for h in search["hits"] if h["loc"]["note"] == path]
        chain = [w for w in writes if w["note"] == path]
        note = reader.tool("read", dict(vault=run.VAULT, note=path, verbosity="detailed"))
        run.shared(note)
        if note["truncated"]:
            raise Failure("stale_index", "incomplete_read", "cannot check a truncated note")
        _, rows = run.checked_sources(dict(search, hits=hits), {path: note}, chain)
        live.append(rows[-1])
        notes.append(note)
    return notes, live


class Planner(execute.Observer):
    """Retire the client only after verifying its own proof and live citation."""

    def __init__(self, reader, writes, totals, previous=None):
        task = dict(TASK, plan=previous) if previous else TASK
        super().__init__(reader, task, writes, {})
        self.expected = oracle("current", totals, [citation(w) for w in writes])
        self.planned = self.expected["answer"]["action"]

    def request(self, message):
        if message == dict(op="check", trial=self.trial) and self.proof is None:
            notes, self.rows = evidence(self.reader, self.writes)
            self.proof = secrets.token_hex(16)
            return dict(notes=notes, proof=self.proof)
        if message["op"] == "ready":
            expected = dict(op="ready", trial=self.trial, proof=self.proof,
                            pool=self.planned, cite=self.expected["answer"]["cite"])
            require(self.proof and message == expected, "wrong_plan")
            raise replacement.PlanReady
        raise Mismatch("invalid_plan")

    def retire(self):
        try:
            reason = execute.launch([*CLIENT, "--plan"], self)
        except replacement.PlanReady:
            return
        raise Failure("unavailable", reason or "missing_plan", "no plan")


class Final(replacement.Replacement):
    def __init__(self, reader, planner, workers, case, writes, totals):
        super().__init__(reader, planner, workers, case == "restricted")
        # The one-shift trial inherits the first line. Here we inherit the middle one.
        self.task["plan"]["cite"] = planner.expected["answer"]["cite"]
        self.writes = writes
        self.expected = oracle("current", totals, [citation(w) for w in writes])
        self.conflict = case == "unresolved"

    def check(self):
        notes, self.rows = evidence(self.reader, self.writes)
        self.checked = True
        self.proof = secrets.token_hex(16)
        return dict(notes=notes, proof=self.proof)

    def dispatch(self, message):
        if self.conflict and self.checked and message.get("proof") == self.proof:
            # Require both live lines here. The shared observer records a plain abstention.
            require(message.get("pool") == "abstain", "conflicting_instructions")
            require(message.get("cite") == sorted(self.rows), "wrong_citation")
            message = dict(message, cite=None)
        return super().dispatch(message)


def prepare(stack, endpoint, tokens, writer, seed, case):
    observations, costs = exercise(seed)
    writes = [run.append(writer, observations[0])]
    with run.session(endpoint, tokens, "B") as first:
        initial_session = first.session
        require(initial_session, "missing_session")
        replacement.hidden(first, run.PRIVATE, run.PATH)
        initial = Planner(first, writes.copy(), costs["previous"])
        initial.retire()

    totals = costs["previous"]
    if case != "unchanged":
        writes.append(run.append(writer, observations[2], writes[-1]))
        totals = costs["current"]
    with ExitStack() as shift:
        middle = run.Client("D", endpoint, tokens["D"], 40)
        middle.initialize()
        shift.callback(middle.close)
        require(middle.session and middle.session != initial_session, "reused_session")
        server = middle.tool("status", {})["server"]
        require(server["identity_trust"] == "credential" and server["chain"] == MIDDLE.split(" > "), "identity")
        require(run.VAULT in server["vaults"] and run.PRIVATE not in server["vaults"], "vault access")
        replacement.hidden(middle, run.PRIVATE, run.PATH)
        inherited = dict(action=initial.planned, cite=citation(writes[0]))
        planner = Planner(middle, writes.copy(), totals, inherited)
        planner.retire()
        middle_session = middle.session

    if case != "unchanged":
        # Reverse the middle curves and change both setup costs. Even the first
        # planner's correct destination now has obsolete totals and citation.
        options = pools(seed)
        final = {}
        for name, other in [("amber", "blue"), ("blue", "amber")]:
            setup, rate = options[other]
            final[name] = (setup + 1, rate)
        writes.append(run.append(writer, finding(final), writes[-1]))
        totals = measure(final, TASK["jobs"])
        if case == "unresolved":
            writes.append(run.append(writer, finding(options), path=OTHER, title="Independent calibration"))
            totals = None
    reader = replacement.replacement(stack, endpoint, tokens["C"], middle_session, case == "restricted")
    require(reader.session != initial_session, "reused_session")
    workers = {name: execute.Pool(name, stack) for name in execute.POOLS}
    return initial.planned, Final(reader, planner, workers, case, writes, totals)


def evaluate(binary, seed, case, command):
    observer = error = incomplete = None
    restricted = case == "restricted"
    try:
        with ExitStack() as stack:
            host = run.LocalRoot(str(binary))
            stack.callback(host.remove)
            endpoint, tokens = start(host, restricted)
            writer = stack.enter_context(run.session(endpoint, tokens, "A"))
            run.append(writer, TASK["query"] + " " + run.CANARY, vault=run.PRIVATE)
            initial, observer = prepare(stack, endpoint, tokens, writer, seed, case)
            incomplete = execute.launch(command, observer)
            if observer.unavailable and not incomplete:
                incomplete = "evidence_unavailable"
    except Mismatch as exc:
        error = str(exc)
    except Failure as exc:
        if exc.kind in ("wrong_answer", "permission"):
            error = exc.reason
        else:
            incomplete = exc.reason
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        error = "malformed_message"
    except (EOFError, OSError, subprocess.SubprocessError) as exc:
        incomplete = type(exc).__name__
    if observer is None:
        return dict(execution="fail" if error else "incomplete", reason=error or incomplete)
    observer.error = observer.error or error
    return dict(observer.outcome(incomplete), initial=initial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=str(run.BINARY))
    parser.add_argument("--seed", type=int, default=secrets.randbits(32))
    parser.add_argument("--case", choices=("unchanged", "changed", "unresolved", "restricted"), default="changed")
    parser.add_argument("--client", nargs=argparse.REMAINDER, help="third executable and arguments (last)")
    args = parser.parse_args()
    if args.client == []:
        parser.error("--client requires a command")
    report = evaluate(args.binary, args.seed, args.case, args.client or CLIENT)
    report.update(seed=args.seed, case=args.case, verified_model="unverified",
                  client="external" if args.client else "scripted")
    print(json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[report["execution"]]


if __name__ == "__main__":
    raise SystemExit(main())
