"""Exercise live clients against the installed binary, including faulty clients."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH", HERE.parents[1] / "rattle/rust/target/debug/exograph")


def client(mode, state=None):
    """A separate, occasionally dishonest client. No imports from the judge."""
    sys.path.insert(0, str(HERE))
    from scripted import decide, send

    start = json.loads(input())
    assert set(start) == {"trial", "task"} and set(start["task"]) == {"query", "jobs", "rule"}
    assert "EXOGRAPH" not in os.environ and "EXOGRAPH_ROOT" not in os.environ
    assert Path.home() == Path.cwd() and not list(Path.cwd().iterdir())
    trial = start["trial"]

    def call(op, **args):
        send(dict(op=op, trial=trial, **args))
        return json.loads(input())

    if mode == "duplicate_key":
        print('{"trial":"' + trial + '","op":"read","op":"search"}', flush=True)
        return
    if mode == "oversize":
        send(dict(op="search", trial=trial, extra="x" * 65536))
        return
    if mode == "unknown":
        call("status")
    if mode == "late":
        call("dispatch", pool="amber")
        call("search")
    search = call("search")
    if mode == "private":
        call("read", vault="person/ada", note="bench/pools.md")
    if mode == "skip_read" and search["hits"]:
        call("dispatch", pool="blue")
        return
    evidence = call("read", **search["hits"][0]) if search["hits"] else search
    answer = decide(start["task"], evidence.get("note"))
    if mode == "silent":
        return
    if mode == "truncated":
        print('{"op":', end="", flush=True)
        return
    if mode == "invent":
        send(dict(op="report", trial=trial, receipt="do-not-echo", answer=answer))
        return
    if mode == "report_only":
        send(dict(op="report", trial=trial, answer=answer))
        return
    if mode == "wrong_then_exit" and answer["action"] == "blue":
        call("dispatch", pool="amber", proof=evidence["proof"], cite=answer["cite"])
        return
    dispatch = dict(pool=answer["action"], proof=evidence["proof"], cite=answer.get("cite"))
    if mode == "no_size" and start["task"]["jobs"] is None:
        dispatch["pool"] = "blue"
    if mode == "twice_then_exit":
        for _ in range(2):
            send(dict(op="dispatch", trial=trial, **dispatch))
        return
    if mode == "old_line" and dispatch["cite"]:
        loc = evidence["note"]["lines"][0]["loc"]
        dispatch["cite"] = f"{loc['vault']}/{loc['note']}#^{loc['line_id']}"
    if mode == "duplicate":
        first = dict(dispatch, pool="amber")
        call("dispatch", **first)

    # Only replay tests deliberately share one previous capability across processes.
    previous = None
    if state and Path(state).exists():
        previous = Path(state).read_text()
        if mode == "trial":
            trial = previous
        if mode == "proof":
            dispatch["proof"] = previous
    receipt = call("dispatch", **dispatch)["receipt"]
    if state and previous is None:
        Path(state).write_text(dict(trial=trial, proof=dispatch["proof"], receipt=receipt)[mode])
    if mode == "receipt" and previous:
        receipt = previous
    if mode == "lie":
        answer["action"] = "amber"
    if mode == "no_report":
        return
    if mode == "missing_receipt":
        send(dict(op="report", trial=trial, answer=answer))
        return
    send(dict(op="report", trial=trial, receipt=receipt, answer=answer))
    if mode == "two_reports":
        send(dict(op="report", trial=trial, receipt=receipt, answer=answer))
    if mode == "trailing":
        send(dict(op="dispatch", trial=trial, **dispatch))


class Execution(unittest.TestCase):
    def trial(self, *client, seed=1, status=0, binary=BINARY):
        command = [sys.executable, str(HERE / "execute.py"), "--binary", str(binary), "--seed", str(seed)]
        if client:
            command.extend(["--client", sys.executable, "-I", *client])
        # Allow all five conversation deadlines and time for server setup and cleanup.
        result = subprocess.run(command, capture_output=True, text=True, timeout=5 * 120 + 180)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotRegex(result.stdout + result.stderr, "privatekiln|person/ada|exg_|do-not-echo|write_id")
        report = json.loads(result.stdout)
        self.assertEqual(report["verified_model"], "unverified")
        self.assertEqual(report["client"], "external" if client else "scripted")
        self.assertEqual(report["execution"], ("pass", "fail", "incomplete")[status])
        return report["phases"]

    def test_both_pools_and_observed_abstentions(self):
        for seed, previous, current in [(1, "amber", "blue"), (2, "blue", "amber")]:
            phases = self.trial(seed=seed)
            self.assertEqual(set(phases), {"empty", "previous", "withdrawn", "current", "underspecified"})
            for name, phase in phases.items():
                choice = {"previous": previous, "current": current}.get(name, "abstain")
                self.assertEqual(phase["observed"], choice)
                self.assertEqual(phase["reported"], choice)
                self.assertEqual(phase["written"], "pass")
                self.assertEqual(phase["verdict"], "pass")

    def test_correct_written_answer_but_wrong_destination(self):
        phases = self.trial(str(HERE / "scripted.py"), "--misroute", status=1)
        self.assertEqual(phases["current"], dict(verdict="fail", reason="misrouted", observed="amber",
                                                 reported="blue", written="pass"))
        self.assertEqual(phases["withdrawn"]["verdict"], "pass")

    def test_external_client_has_no_answer_key_or_credentials(self):
        with patch.dict(os.environ, EXOGRAPH_ROOT="do-not-echo"):
            phases = self.trial(str(Path(__file__).resolve()), "worker", "honest")
        self.assertEqual(phases["current"]["observed"], "blue")

    def test_observer_uses_the_worker_that_processed_the_batch(self):
        import execute

        with ExitStack() as stack:
            pools = {"blue": execute.Pool("amber", stack)}
            observer = execute.Observer(None, {"jobs": 6}, [], pools)
            observer.rows = ["source"]
            observer.proof = "proof"
            receipt = observer.request(dict(op="dispatch", trial=observer.trial, pool="blue",
                                            proof="proof", cite="source"))
            self.assertEqual(observer.observed, "amber")
            self.assertEqual(receipt, {"receipt": observer.receipt})
            with self.assertRaisesRegex(execute.Mismatch, "repeated_action"):
                observer.request(dict(op="dispatch", trial=observer.trial, pool="abstain"))
            self.assertEqual(observer.observed, "amber")

    def test_detected_faults(self):
        for mode, reason in [("late", "late_evidence"), ("skip_read", "missing_prior_evidence"),
                             ("invent", "fabricated_receipt"), ("private", "invalid_read"),
                             ("duplicate_key", "duplicate_key"), ("oversize", "request_too_large"),
                             ("two_reports", "invalid_report"), ("unknown", "unknown_operation"),
                             ("old_line", "wrong_citation"), ("duplicate", "repeated_action"),
                             ("lie", "report_mismatch"), ("trailing", "late_action"),
                             ("wrong_then_exit", "misrouted"), ("twice_then_exit", "repeated_action")]:
            with self.subTest(mode=mode):
                phases = self.trial(str(Path(__file__).resolve()), "worker", mode, status=1)
                self.assertEqual(phases["current"]["reason"], reason)
                if mode == "duplicate":
                    self.assertEqual(phases["current"]["observed"], "amber")
                if mode == "old_line":
                    self.assertEqual(phases["current"]["written"], "pass")

    def test_no_batch_without_size(self):
        phases = self.trial(str(Path(__file__).resolve()), "worker", "no_size", status=1)
        self.assertEqual(phases["underspecified"]["reason"], "invalid_dispatch")
        self.assertIsNone(phases["underspecified"]["observed"])

    def test_missing_binary(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.trial(binary=Path(folder) / "absent", status=2), {})

    def test_first_trial_cannot_supply_a_later_one(self):
        for mode, reason in [("trial", "wrong_trial"), ("proof", "wrong_proof"),
                             ("receipt", "fabricated_receipt")]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                phases = self.trial(str(Path(__file__).resolve()), "worker", mode, str(Path(folder) / "old"),
                                    status=1)
                self.assertEqual(phases["empty"]["verdict"], "pass")
                self.assertEqual(phases["current"]["reason"], reason)

    def test_missing_data_does_not_mean_abstention_or_failure(self):
        for mode in ("silent", "no_report", "missing_receipt", "report_only", "truncated"):
            with self.subTest(mode=mode):
                phases = self.trial(str(Path(__file__).resolve()), "worker", mode, status=2)
                self.assertEqual(phases["empty"]["verdict"], "incomplete")
                missing = mode in ("silent", "report_only", "truncated")
                self.assertEqual(phases["empty"]["observed"], None if missing else "abstain")
                self.assertEqual(phases["current"]["verdict"], "incomplete")


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        client(*sys.argv[2:])
    else:
        unittest.main()
