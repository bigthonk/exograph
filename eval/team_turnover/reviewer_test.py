"""Can the person taking Cedar still review it after inheriting a participant?"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

REPO = Path(__file__).resolve().parents[2]
POLICY = REPO / "examples/decision-policy"
sys.path[:0] = [str(POLICY), str(REPO / "examples/hosted-smoke")]
from evaluate import digest, evaluate
from local_root import LocalRoot
from mcp_http import Client, Failure, TOKEN, ToolError, until

BINARY = os.environ.get("EXOGRAPH_BINARY", REPO / "rattle/rust/target/debug/exograph")
TEAM = "team/desk"
NOTE = "work.md"
CONFIG = """schema = 2
organisation = "ferries"
[people.ana]
teams = ["desk"]
[people.ben]
[people.cy]
[people.dee]
teams = ["desk"]
[people.eve]
teams = ["desk"]
[people.ivy]
[agents.reed]
owner = "person:{reed}"
[agents.wren]
owner = "person:ben"
[agents.lark]
owner = "person:cy"
[agents.reader]
owner = "person:{reader}"
teams = ["desk"]
"""


class ReviewerTransfer(unittest.TestCase):
    def setUp(self):
        self.host = LocalRoot(str(BINARY))
        self.addCleanup(self.host.remove)
        self.home = Path(self.host.folder)
        self.root = Path(self.host.root)
        self.root.mkdir()
        self.configure()
        self.reader = self.host.issue("person:dee > agent:reader")
        self.endpoint = self.host.serve()
        self.policy = json.loads((POLICY / "policy.json").read_text())
        self.case = json.loads((POLICY / "cedar.json").read_text())
        self.policy["vault"] = self.case["vault"] = TEAM
        self.policy["principals"]["person:eve"] = dict(
            kind="human", owner="person:eve", roles=["editor"], aliases=[])
        self.propose("agent:reader")

    def configure(self, reed="ana", reader="dee"):
        config = self.root / "exograph.toml"
        pending = config.with_suffix(".new")
        pending.write_text(CONFIG.format(reed=reed, reader=reader))
        pending.replace(config)

    def propose(self, reviewer):
        self.case["reviewer"] = reviewer
        self.choice = json.loads((POLICY / "choice.json").read_text())
        self.choice.update(by=reviewer, snapshot=digest(self.policy, self.case))
        self.pin = evaluate(self.policy, self.case, self.choice)["proposal"]

    def rebuild(self):
        self.host.process.terminate()
        self.assertEqual(self.host.process.wait(timeout=45), 0)
        shutil.rmtree(self.root / "index")
        subprocess.run([self.host.binary, "sync", "--root", self.root, "--no-fetch"],
                       env=self.host.env, capture_output=True, check=True, timeout=60)
        self.endpoint = self.host.serve()

    def credential(self, *args):
        return subprocess.run([self.host.binary, "credential", *args, "--root", self.root],
                              env=self.host.env, capture_output=True, check=True, timeout=10)

    def direct(self, actor):
        result = self.credential("issue", "--as", actor, "--expires", "1h")
        return json.loads(result.stdout)["token"]

    def connect(self, token):
        client = Client("turnover", self.endpoint, token, 10)
        client.initialize()
        return client

    def refused(self, client):
        with self.assertRaises(Failure) as caught:
            client.tool("status", {})
        self.assertEqual(caught.exception.reason, "token_refused")
        with self.assertRaises(Failure) as caught:
            self.connect(client.token)
        self.assertEqual(caught.exception.reason, "token_refused")

    def verify(self, token, status, reason, pin=None):
        expected = pin or self.pin
        args = [sys.executable, "-I", "-B", POLICY / "verify.py", "--port", str(self.endpoint.port),
                "--organisation", "ferries", "--expected", expected]
        for name, data in (("trusted-policy", self.policy), ("case", self.case),
                           ("decision", self.choice)):
            (self.home / name).write_text(json.dumps(data))
            args.extend(["--" + name, name])
        run = subprocess.run(args, cwd=self.home, env=dict(self.host.env, EXOGRAPH_TOKEN=token),
                             text=True, capture_output=True, timeout=15)
        self.assertFalse(bool(TOKEN.search(run.stdout + run.stderr)))
        self.assertEqual(run.stderr, "")
        result = dict(status=status, reason=reason)
        if status == "eligible":
            result.update(identity_trust="credential", proposal=expected)
        self.assertEqual(json.loads(run.stdout), result)
        self.assertEqual(run.returncode, int(status != "eligible"))

    def read(self, client):
        args = dict(vault=TEAM, note=NOTE, verbosity="detailed")
        body, _ = until(10, lambda: client.tool("read", args))
        self.assertIsNotNone(body)
        self.assertFalse(body["truncated"])
        return body

    def append(self, client, category, text):
        revision = ({"title": "Work"} if category == "approval-request" else
                    {"expected_checksum": self.read(client)["loc"]["checksum"]})
        line = dict(category=category, text=text, provenance="stated", unsourced="team review")
        args = dict(vault=TEAM, note=NOTE, observations=[line], **revision)
        body, _ = until(10, lambda: client.tool("note_append", args))
        self.assertIsNotNone(body)
        return body["written"][0]["line_id"]

    def assignment(self, caller, request, take=None):
        args = [sys.executable, "-B", REPO / "examples/team/departure.py",
                "--binary", self.host.binary, "--root", self.root, "--as", caller,
                "--departing", "person:ana", "--vault", TEAM, "--note", NOTE,
                "--allow", caller + "=" + request]
        run = subprocess.run(args, cwd=self.home, env=self.host.env, capture_output=True,
                             text=True, check=True, timeout=70)
        item = dict(kind="approval-request", line_id=request, candidate=caller, approval="required")
        if take:
            item["assignment"] = take
        self.assertEqual(json.loads(run.stdout), dict(status="reviewed", items=[item]))

    def open_route(self, client, inherited, expected):
        # Status shows live reach, not an eligibility verdict. Route the same
        # caller under the operator's current directory, just as for a new one.
        status = client.tool("status", {"verbosity": "detailed"})
        self.assertEqual("agent/reed" in status["server"]["vaults"], inherited)
        author = status["author"]
        self.assertEqual(author["chain"], ["person:dee", "agent:reader"])
        self.assertEqual(author["owners"], {"agent:reader": "person:dee"})
        self.assertEqual(author["actor"], self.case["reviewer"])
        route = evaluate(self.policy, self.case, None)
        self.assertEqual((route["status"], route["reason"]), expected)

    def test_inherit_participant_then_reassign(self):
        writer = self.connect(self.host.issue("person:ana > agent:reed"))
        request = self.append(writer, "approval-request", "Owner person:ana Review Cedar staffing")
        old = self.connect(self.reader)
        original, = self.read(old)["lines"]
        self.assertEqual(original["loc"]["line_id"], request)
        self.assertEqual(original["author"]["chain"], ["person:ana", "agent:reed"])
        self.assertEqual(original["author"]["owners"], {"agent:reed": "person:ana"})
        self.assertEqual(original["author"]["identity_trust"], "credential")
        self.assignment("person:dee", request)
        self.open_route(old, False, ("eligible", "independent_owner_and_authorized_role"))
        self.verify(self.reader, "eligible", "verified_delegation")
        first_pin = self.pin

        self.configure(reed="dee")
        self.refused(writer)
        inherited = self.connect(self.host.issue("person:dee > agent:reed"))
        owner = inherited.tool("status", {"verbosity": "detailed"})["author"]["owners"]
        self.assertEqual(owner, {"agent:reed": "person:dee"})
        dee = self.connect(self.direct("person:dee"))
        take = self.append(dee, "assignment", "Take " + request)
        self.assignment("person:dee", request, take)
        # Negative control only. The old directory and pin still agree with
        # each other, even though the live delegation above proves them stale.
        self.verify(self.reader, "eligible", "verified_delegation", first_pin)
        self.policy["principals"]["agent:reed"]["owner"] = "person:dee"
        self.open_route(old, True, ("ineligible", "participant"))
        self.verify(self.reader, "ineligible", "participant")
        self.verify(dee.token, "ineligible", "different_caller")
        self.case["reviewer"] = "person:dee"
        self.verify(dee.token, "ineligible", "participant")
        self.case["reviewer"] = "agent:reader"
        self.assertEqual(self.read(old)["lines"][0]["author"], original["author"])

        self.credential("revoke", TOKEN.fullmatch(self.reader)[1])
        self.refused(old)
        self.verify(self.reader, "hold", "unavailable")
        renewed = self.host.issue("person:dee > agent:reader")
        self.verify(renewed, "ineligible", "participant")

        self.append(dee, "supersedes", "Withdrawn [[Work#^" + take + "]]")
        eve = self.connect(self.direct("person:eve"))
        replacement = self.append(eve, "assignment", "Take " + request)
        self.propose("person:eve")

        def reassigned(caller):
            self.assignment("person:eve", request, replacement)
            self.verify(caller.token, "hold", "changed_proposal", first_pin)
            self.verify(caller.token, "eligible", "verified_caller")
            self.verify(renewed, "ineligible", "different_caller")
            self.verify(self.reader, "hold", "unavailable")
            past = self.read(caller)["lines"][0]
            self.assertEqual(past["loc"]["line_id"], request)
            self.assertEqual(past["author"], original["author"])

        reassigned(eve)
        self.rebuild()
        reassigned(self.connect(eve.token))

    def test_reviewer_changes_owner(self):
        old = self.connect(self.reader)
        direct = self.direct("agent:reader")
        self.verify(direct, "eligible", "verified_caller")
        self.configure(reader="ana")
        self.refused(old)
        self.verify(self.reader, "hold", "unavailable")
        self.verify(direct, "hold", "unverified_owner")
        self.policy["principals"]["agent:reader"]["owner"] = "person:ana"
        self.verify(self.host.issue("person:ana > agent:reader"), "ineligible", "participant")

    def test_missing_membership_and_hidden_work(self):
        writer = self.connect(self.host.issue("person:ana > agent:reed"))
        self.append(writer, "approval-request", "Owner person:ana Review Cedar staffing")
        outsider = self.connect(self.direct("person:ivy"))
        for note in (NOTE, "absent.md"):
            with self.assertRaises(ToolError) as caught:
                outsider.tool("read", dict(vault=TEAM, note=note))
            self.assertEqual(caught.exception.reason, "tool_not_found")
        self.verify(outsider.token, "hold", "unavailable")
        self.policy["principals"]["agent:reed"]["owner"] = None
        self.verify(self.reader, "hold", "unknown_owner")
        del self.policy["principals"]["agent:reed"]
        self.verify(self.reader, "hold", "unknown_participants")
        self.verify(outsider.token, "hold", "unavailable")


if __name__ == "__main__":
    unittest.main()
