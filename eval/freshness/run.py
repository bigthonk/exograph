"""Measure note visibility after note_append over independent MCP stdio sessions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from decision import Decision, NOTE, PROBES, STEPS, append_args, seed

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp  # noqa: E402

PACING = 0.1  # seconds between unsuccessful samples
OPERATION_TIMEOUT = 15  # independent of the visibility budget


class Client:
    def __init__(self, run, name, person, deadline):
        self.name = name
        self.run = run
        self.role = None
        self.log = run.report["processes"][name] = dict(person=person, start=run.now(), calls=[])
        self.server = mcp.Server(run.binary, run.root, ["--as", "person:" + person])
        self.log["pid"] = self.server.proc.pid
        try:
            self.call("initialize", {}, deadline)
        except Exception:
            self.close()
            raise

    def close(self):
        if "exit" in self.log:
            return
        # Keep the original probe failure even if its server also fails to exit.
        unwinding = sys.exc_info()[0] is not None
        try:
            self.shutdown()
        except (OSError, subprocess.SubprocessError, RuntimeError) as e:
            self.log["shutdown_error"] = str(e)
            if not unwinding:
                raise

    def shutdown(self):
        proc = self.server.proc
        try:
            proc.stdin.close()
            proc.wait(timeout=OPERATION_TIMEOUT)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
            proc.stdout.close()
            self.log.update(exit=self.run.now(), code=proc.returncode)
        if proc.returncode:
            raise RuntimeError(f"{self.name} exited with {proc.returncode}")

    def call(self, tool, args, deadline):
        event = dict(sent=self.run.now(), deadline=deadline, tool=tool, args=args)
        self.log["calls"].append(event)
        if event["sent"] >= deadline:
            event.update(timeout=True, skipped=True)
            raise TimeoutError(f"{self.name} deadline before {tool}")
        # Bound even a server that never finishes a JSON line.
        timer = threading.Timer(deadline - event["sent"], self.server.proc.kill)
        timer.start()
        try:
            if tool == "initialize":
                ok, body = True, self.server.handshake()
            else:
                ok, body, _ = self.server.call(tool, args)
            event.update(answered=self.run.now(), ok=ok, body=body)
        except Exception as e:
            event["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            timer.cancel()
            if event.get("answered", self.run.now()) > deadline:
                event["timeout"] = True
                raise TimeoutError(f"{self.name} timed out in {tool}")
        check_error(event)
        return event

    def status(self, deadline):
        self.role = self.call("status", {}, deadline)["body"]["server"]["role"]
        if self.role not in ("reader", "indexer"):
            raise ValueError(f"unexpected role {self.role}")
        return self.role

    def warm(self, deadline):
        for tool, args in PROBES.items():
            event = self.call(tool, args, deadline)
            while not event["ok"] and event["body"]["error"]["code"] == "not_indexed":
                time.sleep(min(PACING, max(0, deadline - self.run.now())))
                event = self.call(tool, args, deadline)
            if tool == "search":
                if not event["ok"] or event["body"]["hits"]:
                    raise ValueError("expected empty search before creation")
            elif event["ok"]:
                raise ValueError(f"unexpected {tool} success before creation")


def check_error(event):
    if not event["ok"]:
        error = event["body"]["error"]
        if event["tool"] not in PROBES or error["code"] not in ("not_found", "not_indexed"):
            raise RuntimeError(f"{event['tool']}: {error}")


class Fresh:
    """Each sample of each tool runs in its own one-shot process."""

    name = "fresh"
    role = "call"

    def __init__(self, run):
        self.run = run
        self.calls = run.report["control_calls"] = []

    def call(self, tool, args, deadline):
        event = dict(sent=self.run.now(), deadline=deadline, tool=tool, args=args)
        self.calls.append(event)
        if event["sent"] >= deadline:
            event.update(timeout=True, skipped=True)
            raise TimeoutError(f"fresh deadline before {tool}")
        command = [self.run.binary, "call", "--root", self.run.root, "--as", "person:pat",
                   tool, json.dumps(args)]
        try:
            result = subprocess.run(command, capture_output=True, timeout=deadline - event["sent"])
        except subprocess.TimeoutExpired:
            event["timeout"] = True
            raise TimeoutError(f"fresh timed out in {tool}") from None
        event.update(answered=self.run.now(), code=result.returncode)
        if event["answered"] > deadline:
            event["timeout"] = True
            raise TimeoutError(f"fresh timed out in {tool}")
        if result.returncode not in (0, 1) or not result.stdout:
            raise RuntimeError(f"{tool}: {result.stderr!r}")
        event.update(ok=result.returncode == 0, body=json.loads(result.stdout))
        check_error(event)
        return event


def observe(client, decision, phase):
    """Sample until all three answers are correct in one sweep, under one deadline."""
    start = phase["ack"] if "ack" in phase else phase["start"]
    deadline = phase["deadline"]
    results = {tool: dict(first_ms=None, stale=0) for tool in PROBES}
    row = phase["clients"][client.name] = dict(role=client.role, tools=results, together_ms=None)
    while client.run.now() < deadline:
        together = True
        for tool, args in PROBES.items():
            event = client.call(tool, args, deadline)
            event["correct"] = event["ok"] and decision.correct(tool, event["body"])
            if event["correct"]:
                if results[tool]["first_ms"] is None:
                    results[tool]["first_ms"] = (event["answered"] - start) * 1000
            else:
                results[tool]["stale"] += 1
                together = False
        if together:
            row["together_ms"] = (event["answered"] - start) * 1000
            return
        time.sleep(max(0, min(PACING, deadline - client.run.now())))
    raise TimeoutError(f"{client.name} did not converge in {phase['step']}")


class Run:
    def __init__(self, binary, root, limit):
        self.binary, self.root, self.limit = binary, root, limit
        self.start = time.monotonic()
        self.report = dict(binary=Path(binary).name, deadline_seconds=limit, pacing_seconds=PACING,
                           operation_timeout_seconds=OPERATION_TIMEOUT,
                           processes={}, phases=[])
        self.clients = {}
        self.fresh = Fresh(self)
        self.previous = None

    def now(self):
        return time.monotonic() - self.start

    def roles(self, wait=False):
        deadline = self.now() + OPERATION_TIMEOUT
        while True:
            roles = {name: client.status(deadline) for name, client in self.clients.items()}
            holders = [name for name, role in roles.items() if role == "indexer"]
            if len(holders) == 1:
                return holders[0]
            if holders or not wait:
                raise ValueError(f"expected one indexer, saw {roles}")
            if self.now() >= deadline:
                raise TimeoutError(f"no takeover: {roles}")
            time.sleep(min(PACING, max(0, deadline - self.now())))

    def measure(self, i, writer, holder):
        if self.roles() != holder or writer == holder:
            raise ValueError("expected a stable indexer and a separate writer")
        step = STEPS[i][0]
        args = append_args(i, self.previous)
        event = self.clients[writer].call("note_append", args, self.now() + OPERATION_TIMEOUT)
        ack = event["answered"]
        phase = dict(step=step, writer=writer, ack=ack, deadline=ack + self.limit,
                     checksum=event["body"]["checksum"], clients={})
        self.report["phases"].append(phase)
        data = (self.root / "vaults/org" / NOTE["note"]).read_bytes()
        self.previous = Decision(data, event["body"], self.previous)
        with ThreadPoolExecutor(max_workers=len(self.clients) + 1) as pool:
            futures = [pool.submit(observe, client, self.previous, phase)
                       for client in [*self.clients.values(), self.fresh]]
            for future in futures:
                future.result()

    def exercise(self):
        digest = sha256()
        with open(shutil.which(self.binary) or self.binary, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        self.report["binary_sha256"] = digest.hexdigest()
        seed(self.root)
        with ExitStack() as cleanup:
            for name in ("lee", "ana", "ben", "cy"):
                deadline = self.now() + OPERATION_TIMEOUT
                client = self.clients[name] = Client(self, name, name, deadline)
                cleanup.callback(client.close)
                client.warm(deadline)
            holder = "lee"
            for i, writer in enumerate(("ana", "ben", "ana")):
                self.measure(i, writer, holder)

            self.clients.pop(holder).close()
            successor = self.roles(wait=True)
            self.report.update(successor=successor, takeover_observed=self.now())
            readers = [name for name in self.clients if name != successor]
            self.measure(3, readers[0], successor)

            start = self.now()
            warmup = self.report["restart"] = dict(step="restart", start=start, clients={},
                                                   deadline=start + OPERATION_TIMEOUT,
                                                   checksum=self.previous.digest)
            restarted = Client(self, "lee_restarted", holder, warmup["deadline"])
            cleanup.callback(restarted.close)
            self.clients[restarted.name] = restarted
            if restarted.status(warmup["deadline"]) != "reader":
                raise ValueError("restarted process took the lease")
            observe(restarted, self.previous, warmup)
            self.measure(4, readers[1], successor)
            if self.roles() != successor:
                raise ValueError("lease changed during the final measurement")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="rattle/rust/target/debug/exograph")
    parser.add_argument("--deadline", type=float, default=12, help="seconds after each acknowledgement")
    parser.add_argument("--out", type=Path, help="write the full JSON transcript")
    args = parser.parse_args()
    if not math.isfinite(args.deadline) or not 0 < args.deadline <= 300:
        parser.error("deadline must be in (0, 300] seconds")
    with tempfile.TemporaryDirectory() as root:
        run = Run(args.binary, Path(root), args.deadline)
        try:
            run.exercise()
        except Exception as e:
            run.report["error"] = f"{type(e).__name__}: {e}"
    print("Per tool: first correct answer since acknowledgement / stale answers")
    for phase in run.report["phases"]:
        print(f"{phase['step']} by {phase['writer']} at {phase['ack']:.6f}s, "
              f"deadline {phase['deadline']:.6f}s, {phase['checksum']}")
        for name, row in sorted(phase["clients"].items()):
            times = " ".join(f"{tool}={result['first_ms']:.2f}ms/{result['stale']}"
                             if result["first_ms"] is not None else f"{tool}=miss/{result['stale']}"
                             for tool, result in row["tools"].items())
            print(f"  {name} ({row['role']}) {times}")
    if args.out:
        try:
            args.out.write_text(json.dumps(run.report, indent=2) + "\n")
        except OSError as e:
            run.report["output_error"] = str(e)
            run.report.setdefault("error", "could not write transcript")
    if "error" in run.report:
        if not args.out or "output_error" in run.report:
            print(json.dumps(run.report), file=sys.stderr)
        print("FAIL", run.report["error"])
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
