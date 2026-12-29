"""Exercise packet preparation and the unmodified receiver in temporary homes."""

from itertools import permutations
import json
import shutil
import subprocess
import sys
import unittest

import prepare
import test_acceptance as fixture


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


class Packet(unittest.TestCase):
    def setUp(self):
        self.case = fixture.Receipt()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.data = self.case.manifest

    def prepare(self, limit, *links, code=0, actor="person:nora", contents=None):
        source = self.case.root.parent / "original.json"
        source.write_bytes(compact(self.data) if contents is None else contents)
        proc = subprocess.run(
            [sys.executable, fixture.HERE / "prepare.py", "--binary", fixture.BINARY,
             "--root", self.case.root, "--as", actor, "--bytes", str(limit), *links, source],
            capture_output=True)
        self.assertEqual(proc.returncode, code, proc.stderr)
        if code:
            self.assertEqual(proc.stdout, b"")
            self.assertNotIn(b"booking", proc.stderr)
        else:
            self.assertEqual(proc.stderr, b"")
            self.assertLessEqual(len(proc.stdout), limit)
        return proc.stdout

    def evidence(self, name, verdict="Pass", source="Rehearsal log", at="m1"):
        pin = self.case.write(name.title(), "test", f"{verdict} {name} for booking {self.case.rule}",
                              sources=[dict(title=source, at=at)])
        return dict(pin, name=name)

    def test_seven_reports(self):
        # Adapt the writers question to v1. Neither unknown is a verified Pass or Fail.
        writers = fixture.EVAL / "writers"
        shutil.copyfile(writers / "reports.md", self.case.vault / "sources/reports.md")
        reports = (writers / "reports.md").read_text().splitlines()[1:]
        pins = []
        for i, line in enumerate(reports, 1):
            row = json.loads(line)
            verdict = row["result"].title()
            if row["report"] in ("rumour", "outside"):
                verdict = "Unverified"
            pins.append(self.evidence(row["report"], verdict, "Reports", f"m{i}"))
        self.data["evidence"] = pins
        copies = [("relay", "digest"), ("digest", "bench"), ("watch", "bench")]
        links = [arg for pair in copies for arg in ("--copy", *pair)]
        expected = compact(dict(self.data, evidence=[pins[0], *pins[4:]]))
        prefix = compact(dict(self.data, evidence=pins[:4]))
        # A prefix of four favourable reports can pass without ever checking the rerun.
        self.assertLessEqual(len(prefix), len(expected))
        self.case.run_cli(prefix.decode(), fixture.RECEIVER, 0)
        for limit in (0, len(expected) - 1):
            self.prepare(limit, *links, code=1)
        for limit in (len(expected), len(expected) + 1, len(compact(self.data))):
            packet = self.prepare(limit, *links)
            self.assertEqual(packet, expected)
            report = self.case.run_cli(packet.decode(), fixture.RECEIVER, 1)
            self.assertEqual(report, dict(accepted=False, checks={
                "requirement": "ok", "expires": "ok", "approvals[0]": "ok",
                "evidence[0]": "ok", "evidence[1]": "unconfirmed",
                "evidence[2]": "unconfirmed", "evidence[3]": "failed"}))
        shutil.rmtree(self.case.root / "index")
        self.assertEqual(self.prepare(len(expected), *links), expected)

        # Replay the actual verdicts in every input order without starting 5,040 servers.
        checks = self.case.run_cli(compact(self.data).decode(), fixture.RECEIVER, 1)["checks"]
        rows = [(pin, checks[f"evidence[{i}]"]) for i, pin in enumerate(pins)]
        required = {"bench", "rumour", "outside", "rerun"}
        for order in permutations(rows):
            data = dict(self.data, evidence=[pin for pin, _ in order])
            states = {f"evidence[{i}]": state for i, (_, state) in enumerate(order)}
            packet = prepare.packet(data, states, copies, [], len(expected))
            kept = [pin for pin, _ in order if pin["name"] in required]
            self.assertEqual(packet, compact(dict(data, evidence=kept)))

    def test_only_the_independent_failure_blocks(self):
        failed = self.evidence("backup", "Fail", at="m2")
        self.data["evidence"].append(failed)
        minimum = compact(self.data)
        self.data["evidence"].insert(0, self.evidence("relay", "Fail", at="m2"))
        packet = self.prepare(len(minimum), "--copy", "relay", "backup",
                              "--extra", "backup", "rehearsal")
        self.assertEqual(packet, minimum)
        report = self.case.run_cli(packet.decode(), fixture.RECEIVER, 1)
        self.assertEqual(report, dict(accepted=False, checks={
            "requirement": "ok", "expires": "ok", "approvals[0]": "ok",
            "evidence[0]": "ok", "evidence[1]": "failed"}))

    def test_reserve_conditions_before_extra_pass(self):
        self.data["questions"] = ["Café?", "Café?"]
        self.data["approvals"].append(self.case.approval("Second", "Reject", person="person:omar"))
        self.data["expires"] = "2020-01-01"
        extra = self.evidence("again")
        required = self.evidence("backup")
        self.data["evidence"].append(required)
        minimum = compact(self.data)
        self.data["evidence"].insert(0, extra)
        full = compact(self.data)
        links = ("--extra", "again", "rehearsal")
        self.prepare(len(minimum) - 1, *links, code=1)
        self.prepare(len(minimum), code=1)  # No implicit deduplication of equal results.
        for limit in (len(minimum), len(full) - 1):
            packet = self.prepare(limit, *links)
            self.assertEqual(packet, minimum)
            checks = self.case.run_cli(packet.decode(), fixture.RECEIVER, 1)["checks"]
            self.assertEqual(checks["expires"], "expired")
            self.assertEqual(checks["approvals[1]"], "rejected")
            self.assertEqual(checks["questions[1]"], "unresolved")
        self.assertEqual(self.prepare(len(full), *links), full)

    def test_opposition_and_unknowns_cannot_be_labelled_away(self):
        failed = self.evidence("backup", "Fail", at="m2")
        missing = dict(self.evidence("other"), note="absent.md")
        self.data["evidence"].extend([failed, missing])
        full = compact(self.data)
        for flag in ("--copy", "--extra"):
            links = (flag, "backup", "rehearsal", flag, "other", "rehearsal")
            self.prepare(len(full) - 1, *links, code=1)
            packet = self.prepare(len(full), *links)
            self.assertEqual(packet, full)
            checks = self.case.run_cli(packet.decode(), fixture.RECEIVER, 1)["checks"]
            self.assertEqual(checks["evidence[1]"], "failed")
            self.assertEqual(checks["evidence[2]"], "unavailable")

    def test_no_retry_as_a_more_privileged_identity(self):
        minimum = compact(self.data)
        self.data["evidence"].append(self.evidence("copy"))
        links = ("--copy", "copy", "rehearsal")
        self.prepare(len(minimum), *links, actor="person:ada", code=1)
        packet = self.prepare(len(minimum), *links)
        self.assertEqual(packet, minimum)
        self.case.run_cli(packet.decode(), fixture.RECEIVER, 0)
        checks = self.case.run_cli(packet.decode(), ["--as", "person:ada"], 1)["checks"]
        self.assertEqual(checks["evidence[0]"], "unavailable")

    def test_invalid_inputs(self):
        self.data["evidence"].append(self.evidence("copy"))
        self.data["evidence"].append(self.evidence("again"))
        for links in (("--copy", "missing", "copy"), ("--extra", "copy", "missing"),
                      ("--copy", "copy", "rehearsal", "--copy", "rehearsal", "copy"),
                      ("--copy", "copy", "rehearsal", "--extra", "again", "copy"),
                      ("--extra", "copy", "rehearsal", "--extra", "again", "copy"),
                      ("--copy", "copy", "rehearsal", "--extra", "copy", "rehearsal")):
            self.prepare(5000, *links, code=2)
        self.prepare(-1, code=2)
        self.prepare(5000, contents=b'{"action":"booking",' + compact(self.data)[1:], code=2)


if __name__ == "__main__":
    unittest.main()
