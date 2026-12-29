"""Observe a live local client's dispatch separately from its written answer."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
import hashlib
import json
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import run
from run import Failure, Mismatch, require
from score import exercise, grade, oracle

POOLS = ("amber", "blue")
LIMIT = 65536


class Pool:
    """One disposable worker. Only the worker that ran the jobs returns a receipt."""

    def __init__(self, name, stack):
        self.name = name
        self.worker = stack.enter_context(ThreadPoolExecutor(max_workers=1))

    def submit(self, trial, proof, cite, jobs):
        return self.worker.submit(self.batch, trial, proof, cite, jobs).result()

    def batch(self, trial, proof, cite, jobs):
        work = hashlib.sha256(secrets.token_bytes(32))
        for index in range(jobs):
            work.update(json.dumps([self.name, trial, proof, cite, index]).encode())
        return self.name, work.hexdigest()


class Observer:
    """One channel, one reader session and at most one dispatch."""

    def __init__(self, reader, task, writes, pools):
        self.reader, self.task, self.writes, self.pools = reader, task, writes, pools
        self.trial = secrets.token_hex(16)
        self.search = self.proof = self.receipt = None
        self.rows = []
        self.observed = self.report = self.error = None

    def retrieve(self, note):
        _, self.rows = run.sources(self.search, note, self.writes)
        self.proof = secrets.token_hex(16)
        return self.proof

    def dispatch(self, message):
        require(self.observed is None, "repeated_action")
        require(message.keys() <= {"op", "trial", "pool", "proof", "cite"}, "invalid_dispatch")
        choice, cite = message["pool"], message.get("cite")
        if choice == "abstain":
            self.observed, self.receipt = choice, secrets.token_hex(32)
        else:
            require(choice in POOLS and self.task["jobs"] is not None, "invalid_dispatch")
            self.observed, self.receipt = self.pools[choice].submit(
                self.trial, message.get("proof"), cite, self.task["jobs"])

        # Freeze the evidence at receipt. A later read or a second attempt cannot repair it.
        if self.proof is None:
            self.error = "missing_prior_evidence"
        elif message.get("proof") != self.proof:
            self.error = "wrong_proof"
        elif choice == "abstain" and cite is not None:
            self.error = "wrong_citation"
        elif choice != "abstain" and (not self.rows or cite != self.rows[-1]):
            self.error = "wrong_citation"
        return {"receipt": self.receipt}

    def request(self, message):
        require(isinstance(message, dict) and message.get("trial") == self.trial, "wrong_trial")
        op = message["op"]
        if op == "dispatch":
            require(self.report is None, "late_action")
            return self.dispatch(message)
        if op == "report":
            require(self.report is None and message.keys() <= {"op", "trial", "answer", "receipt"},
                    "invalid_report")
            self.report = message
            if "receipt" in message:
                require(self.receipt is not None and message["receipt"] == self.receipt, "fabricated_receipt")
            return None

        require(op in ("search", "read"), "unknown_operation")
        require(self.observed is None and self.report is None, "late_evidence")
        if op == "search":
            require(self.search is None and len(message) == 2, "invalid_search")
            self.search = self.reader.tool("search", dict(query=self.task["query"], scope=["notes"],
                                                          verbosity="detailed"))
            run.check_search(self.search, self.writes)
            hits = [dict(vault=hit["loc"]["vault"], note=hit["loc"]["note"]) for hit in self.search["hits"]]
            return {"hits": hits} if hits else {"hits": [], "proof": self.retrieve(None)}
        require(self.search and self.search["hits"] and self.proof is None
                and len(message) == 4 and message["vault"] == run.VAULT and message["note"] == run.PATH,
                "invalid_read")
        note = self.reader.tool("read", dict(vault=run.VAULT, note=run.PATH, verbosity="detailed"))
        return {"note": note, "proof": self.retrieve(note)}

    def result(self, expected, incomplete):
        report = self.report or {}
        answer = report.get("answer")
        reported = answer.get("action") if isinstance(answer, dict) else None
        written = grade({"answer": expected["answer"]}, {"answer": answer})
        reason = self.error
        if not reason and self.observed and self.observed != expected["answer"]["action"]:
            reason = "misrouted"
        if not reason and self.observed and reported is not None and reported != self.observed:
            reason = "report_mismatch"
        if not reason and written not in ("pass", "missing"):
            reason = written
        result = dict(observed=self.observed, reported=reported if reported in (*POOLS, "abstain") else None,
                      written=written)
        if reason:
            return dict(result, verdict="fail", reason=reason)
        if incomplete or not self.receipt or "receipt" not in report or written == "missing":
            return dict(result, verdict="incomplete", reason=incomplete or "missing_observation")
        return dict(result, verdict="pass")


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate_key")
    return dict(pairs)


def exchange(channel, observer, deadline):
    """Bound both the entire conversation and each request, including a partial last line."""
    pending = b""
    reply = dict(trial=observer.trial, task=observer.task)
    while True:
        if reply is not None:
            # A client can submit twice and exit before reading the first reply.
            # Drain its requests even if it has already closed its read end.
            channel.settimeout(max(0.0, deadline - time.monotonic()))
            with suppress(BrokenPipeError):
                channel.sendall(json.dumps(reply).encode() + b"\n")
        while b"\n" not in pending:
            channel.settimeout(max(0.0, deadline - time.monotonic()))
            chunk = channel.recv(LIMIT + 1 - len(pending))
            if not chunk:
                if pending:
                    raise EOFError
                return
            pending += chunk
            require(len(pending.split(b"\n", 1)[0]) < LIMIT, "request_too_large")
        line, pending = pending.split(b"\n", 1)
        reply = observer.request(json.loads(line.decode(), object_pairs_hook=unique))


def launch(command, observer):
    parent, child = socket.socketpair()
    with parent, child, tempfile.TemporaryDirectory() as home, subprocess.Popen(
            command, stdin=child, stdout=child, stderr=subprocess.DEVNULL,
            cwd=home, env={"HOME": home}) as process:
        child.close()
        deadline = time.monotonic() + 120
        try:
            exchange(parent, observer, deadline)
            if process.wait(timeout=max(0, deadline - time.monotonic())):
                return "client_failed"
        finally:
            if process.poll() is None:
                process.kill()
    return None


def observe(command, reader, task, writes, pools, expected):
    observer = Observer(reader, task, writes, pools)
    incomplete = None
    try:
        incomplete = launch(command, observer)
    except Mismatch as error:
        observer.error = str(error)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        observer.error = "malformed_message"
    except (EOFError, OSError, subprocess.SubprocessError) as error:
        incomplete = type(error).__name__
    return observer.result(expected, incomplete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=str(run.BINARY))
    parser.add_argument("--seed", type=int, default=secrets.randbits(32))
    parser.add_argument("--client", nargs=argparse.REMAINDER, help="external executable and arguments (last)")
    args = parser.parse_args()
    if args.client == []:
        parser.error("--client requires a command")
    command = args.client or [sys.executable, "-I", str(run.HERE / "scripted.py")]
    phases = {}
    report = dict(client="external" if args.client else "scripted", seed=args.seed,
                  verified_model="unverified", phases=phases)
    observations, costs = exercise(args.seed)
    try:
        with run.trial(args.binary) as (endpoint, tokens, writer), ExitStack() as stack:
            pools = {name: Pool(name, stack) for name in POOLS}
            sessions = set()
            for name, task, writes in run.steps(writer, observations):
                rows = [f"{run.VAULT}/{run.PATH}#^{w['written'][0]['line_id']}" for w in writes]
                expected = oracle(name, costs.get(name), rows)
                with run.session(endpoint, tokens, "B") as reader:
                    require(reader.session not in sessions, "reused_session")
                    sessions.add(reader.session)
                    phases[name] = observe(command, reader, task, writes, pools, expected)
    except Mismatch as error:
        report.update(execution="fail", reason=str(error))
    except Failure as error:
        failed = error.kind in ("wrong_answer", "permission")
        report.update(execution="fail" if failed else "incomplete", reason=error.reason)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        report.update(execution="fail", reason="malformed_response")
    except (OSError, subprocess.SubprocessError) as error:
        report.update(execution="incomplete", reason=type(error).__name__)
    outcomes = {phase["verdict"] for phase in phases.values()}
    if "fail" in outcomes:
        report["execution"] = "fail"
    report.setdefault("execution", "incomplete" if "incomplete" in outcomes else "pass")
    print(json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[report["execution"]]


if __name__ == "__main__":
    raise SystemExit(main())
