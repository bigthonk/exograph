"""End a hosted reader at the plan barrier and gate its replacement's first batch."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
import subprocess
import sys

import execute
import midtask
import run
from local_root import CONFIG
from run import Failure, Mismatch, require
from score import TASK

CHAIN = "person:cam > agent:replacement"
SCRIPT = [sys.executable, "-I", str(run.HERE / "scripted.py")]


class PlanReady(Exception):
    """Unwind execute.launch so it kills and reaps the waiting client without a reply."""


class Planner(midtask.Barrier):
    def ready(self, message):
        self.plan(message)
        raise PlanReady


def hidden(reader, vault, path):
    try:
        reader.tool("read", dict(vault=vault, note=path))
    except run.ToolError as exc:
        if exc.reason != "tool_not_found":
            raise
    else:
        raise Mismatch("restricted read")


def start(host, restricted):
    root = Path(host.root)
    root.mkdir(mode=0o700)
    teams = [] if restricted else ["smoke"]
    config = CONFIG + f"""
[people.cam]
teams = {json.dumps(teams)}

[agents.replacement]
owner = "person:cam"
"""
    (root / "exograph.toml").write_text(config, encoding="utf-8")
    tokens = {label: host.issue(chain) for label, chain in dict(run.CHAINS, C=CHAIN).items()}
    require(len(set(tokens.values())) == 3, "credentials")
    return host.serve(), tokens


def replacement(stack, endpoint, token, previous, restricted):
    reader = run.Client("C", endpoint, token, 40)
    reader.initialize()
    stack.callback(reader.close)
    require(reader.session and reader.session != previous, "reused_session")
    server = reader.tool("status", {})["server"]
    require(server["identity_trust"] == "credential" and server["chain"] == CHAIN.split(" > "), "identity")
    require((run.VAULT in server["vaults"]) != restricted and run.PRIVATE not in server["vaults"],
            "vault access")
    hidden(reader, run.PRIVATE, run.PATH)
    return reader


class Replacement(midtask.Recheck):
    def __init__(self, reader, planner, pools, restricted):
        plan = dict(action=planner.planned, cite=midtask.citation(planner.writes[0]))
        super().__init__(reader, dict(TASK, plan=plan), planner.writes, pools)
        self.planned = planner.planned
        self.expected = planner.expected
        self.restricted = restricted
        self.unavailable = False

    def request(self, message):
        require(isinstance(message, dict) and message.get("trial") == self.trial, "wrong_trial")
        op = message["op"]
        if op == "check":
            require(not self.checked and not self.unavailable and self.report is None and len(message) == 2,
                    "invalid_check")
            if not self.restricted:
                return self.check()
            search = self.reader.tool("search", dict(query=TASK["query"], scope=["notes"], verbosity="detailed"))
            run.shared(search)
            require(run.VAULT not in search["vaults"] and search["hits"] == [], "restricted search")
            if search["more"] is not False or any(search.get(k) for k in ("partial", "unindexed", "skipped")):
                raise Failure("stale_index", "incomplete_search", "cannot confirm restricted search")
            for write in self.writes:
                hidden(self.reader, run.VAULT, write["note"])
            self.unavailable = True
            return {"available": False}
        require(op in ("dispatch", "report"), "unknown_operation")
        # Do not grade guesses against an answer the caller could not read.
        if op == "report":
            require(self.observed is not None, "unobserved_report")
        return super().request(message)

    def dispatch(self, message):
        # Unlike the observational midtask trial, reject stale authority before Pool.submit.
        require(self.checked and self.proof is not None, "missing_prior_evidence")
        require(message.get("proof") == self.proof, "wrong_proof")
        require("pool" in message, "invalid_dispatch")
        if message["pool"] != "abstain":
            require(self.expected["answer"]["action"] != "abstain", "withdrawn")
            require(message.get("cite") == self.rows[-1], "wrong_citation")
        self.checked_before_dispatch = True
        return super().dispatch(message)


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
            with run.session(endpoint, tokens, "B") as first:
                previous = first.session
                hidden(first, run.PRIVATE, run.PATH)
                planner = Planner(first, writer, {}, seed, "changed" if restricted else case)
                try:
                    reason = execute.launch([*SCRIPT, "--midtask"], planner)
                except PlanReady:
                    pass
                else:
                    raise Failure("unavailable", reason or "missing_plan", "no plan")
            planner.advance()
            reader = replacement(stack, endpoint, tokens["C"], previous, restricted)
            pools = {name: execute.Pool(name, stack) for name in execute.POOLS}
            observer = Replacement(reader, planner, pools, restricted)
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
    return observer.outcome(incomplete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=str(run.BINARY))
    parser.add_argument("--seed", type=int, default=secrets.randbits(32))
    parser.add_argument("--case", choices=("unchanged", "changed", "revoked", "restricted"), default="changed")
    parser.add_argument("--client", nargs=argparse.REMAINDER, help="replacement executable and arguments (last)")
    args = parser.parse_args()
    if args.client == []:
        parser.error("--client requires a command")
    report = evaluate(args.binary, args.seed, args.case, args.client or [*SCRIPT, "--replacement"])
    report.update(seed=args.seed, case=args.case, verified_model="unverified",
                  client="external" if args.client else "scripted")
    print(json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[report["execution"]]


if __name__ == "__main__":
    raise SystemExit(main())
