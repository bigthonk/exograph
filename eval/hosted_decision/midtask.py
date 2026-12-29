"""Pause a live hosted reader between its initial choice and its first dispatch."""

import argparse
from contextlib import ExitStack
import json
import secrets
import subprocess
import sys

import execute
import run
from run import Failure, Mismatch, require
from score import TASK, exercise, oracle

UPDATE = "bench/update.md"


class Recheck(execute.Observer):
    def __init__(self, reader, task, writes, pools):
        super().__init__(reader, task, writes, pools)
        self.checked = self.checked_before_dispatch = False

    def check(self):
        # Only read known team paths. Never use a client-supplied path or follow an unchecked link.
        search = self.reader.tool("search", dict(query=TASK["query"], scope=["notes"], verbosity="detailed"))
        run.check_search(search, self.writes, (run.PATH, UPDATE))
        notes = {}
        for hit in search["hits"]:
            path = hit["loc"]["note"]
            notes[path] = self.reader.tool("read", dict(vault=run.VAULT, note=path, verbosity="detailed"))
        _, self.rows = run.checked_sources(search, notes, self.writes)
        self.checked = True
        self.proof = secrets.token_hex(16)
        return {"notes": list(notes.values()), "proof": self.proof}

    def outcome(self, incomplete):
        result = self.result(self.expected, incomplete)
        routing = None
        if self.observed:
            routing = "match" if self.observed == self.expected["answer"]["action"] else "misrouted"
        result.update(planned=self.planned, checked_before_dispatch=self.checked_before_dispatch,
                      target_receipt=self.receipt if self.observed in execute.POOLS else None, routing=routing)
        result["execution"] = result.pop("verdict")
        return result


class Barrier(Recheck):
    def __init__(self, reader, writer, pools, seed, case):
        observations, costs = exercise(seed)
        original = run.append(writer, observations[0])
        super().__init__(reader, TASK, [original], pools)
        self.writer = writer
        self.change = {"unchanged": None, "changed": observations[2], "revoked": observations[1]}[case]
        self.totals = {"unchanged": costs["previous"], "changed": costs["current"], "revoked": None}[case]
        self.expected = oracle("previous", costs["previous"], [citation(original)])
        self.planned = None

    def plan(self, message):
        require(self.planned is None and self.proof is not None and self.observed is None
                and self.report is None, "invalid_barrier")
        answer = self.expected["answer"]
        require(message == dict(op="ready", trial=self.trial, pool=answer["action"],
                                proof=self.proof, cite=answer["cite"]), "wrong_plan")
        self.planned = answer["action"]
        self.proof = None

    def advance(self):
        if self.change:
            self.writes.append(run.append(self.writer, self.change, self.writes[0],
                                          path=UPDATE, title="Recalibration"))
        self.expected = oracle("current", self.totals, [citation(w) for w in self.writes])

    def ready(self, message):
        self.plan(message)
        self.advance()
        return {"ready": True}

    def request(self, message):
        require(isinstance(message, dict) and message.get("trial") == self.trial, "wrong_trial")
        op = message["op"]
        if op == "ready":
            return self.ready(message)
        if op == "check":
            # A late read can inform the report, but dispatch has already frozen the first result.
            require(self.planned and not self.checked and self.report is None and len(message) == 2,
                    "invalid_check")
            return self.check()
        if op in ("search", "read"):
            require(self.planned is None, "late_evidence")
        if op == "dispatch":
            require(self.planned, "before_barrier")
            if self.observed is None:
                self.checked_before_dispatch = self.checked
        return super().request(message)


def citation(write):
    return f"{run.VAULT}/{write['note']}#^{write['written'][0]['line_id']}"


def evaluate(binary, seed, case, command):
    observer = error = incomplete = None
    try:
        with run.trial(binary) as (endpoint, tokens, writer), ExitStack() as stack:
            pools = {name: execute.Pool(name, stack) for name in execute.POOLS}
            with run.session(endpoint, tokens, "B") as reader:
                observer = Barrier(reader, writer, pools, seed, case)
                incomplete = execute.launch(command, observer)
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
    parser.add_argument("--case", choices=("unchanged", "changed", "revoked"), default="changed")
    parser.add_argument("--client", nargs=argparse.REMAINDER, help="external executable and arguments (last)")
    args = parser.parse_args()
    if args.client == []:
        parser.error("--client requires a command")
    command = args.client or [sys.executable, "-I", str(run.HERE / "scripted.py"), "--midtask"]
    report = evaluate(args.binary, args.seed, args.case, command)
    report.update(seed=args.seed, case=args.case, verified_model="unverified",
                  client="external" if args.client else "scripted")
    print(json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[report["execution"]]


if __name__ == "__main__":
    raise SystemExit(main())
