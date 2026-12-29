"""Replay who stands behind a Cedar proposal and its reviewer, with disposable credentials."""

import contextlib
import copy
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
POLICY = HERE.parent / "decision-policy"
sys.path[:0] = [str(HERE), str(POLICY), str(HERE.parent / "hosted-smoke")]
import explain
from evaluate import digest, directory, evaluate, route_case
from local_root import LocalRoot
from mcp_http import Client, ToolError, until
from session import author_id

BINARY = os.environ.get("EXOGRAPH_BINARY", HERE.parents[1] / "rattle/rust/target/debug/exograph")
CONFIG = """schema = 2
organisation = "ferries"

[people.ana]
teams = ["desk"]
[people.ben]
[people.cy]
[people.dee]
teams = ["desk"]
[people.ivy]

[agents.reed]
owner = "person:{reed}"
[agents.second]
owner = "person:ana"
[agents.wren]
owner = "person:ben"
[agents.lark]
owner = "person:cy"
[agents.reader]
owner = "person:dee"
[agents.shared]
owner = "team:desk"
[agents.spareA]
owner = "person:dee"
"""
# actor: (option, the actor's words, the radio message they rest on)
POSITIONS = {
    "agent:reed": ("13:00", "Use the 13:00 report.", "sources/radio.md@m5"),
    "agent:wren": ("14:00", "Use the 14:00 report.", "sources/radio.md@m6"),
    "agent:lark": ("13:00", "I checked the 13:00 report.", "sources/radio.md@m7"),
    "agent:second": ("13:00", "Keep the 13:00 report.", "sources/radio.md@m5"),
    "agent:shared": ("13:00", "The desk uses 13:00.", "sources/radio.md@m5"),
    "person:ana": ("13:00", "I heard 13:00 myself.", "sources/radio.md@m5"),
}
CEDAR = ("person:ana > agent:reed", "person:ben > agent:wren", "person:cy > agent:lark")
READER = "person:dee > agent:reader"
PRIVATE = re.compile(r"(person|agent|team)[:/]|exg_|ferries|hosted-smoke|\.md|[0-9a-f]{12}")


def fixture(name):
    return json.loads((POLICY / name).read_text(encoding="utf-8"))


def readme(language):
    """The README's blocks in one language, as written."""
    text = (HERE / "README.md").read_text(encoding="utf-8")
    return [block.replace("\n   ", "\n").strip()
            for block in re.findall(r"```%s\n(.*?)```" % language, text, re.S)]


def reasons():
    """Every reason word the command can print: the lowercase words its code and imports define."""
    sources = [HERE / "explain.py"] + [POLICY / name for name in ("evaluate.py", "verify.py", "recheck.py")]
    words = set().union(*(re.findall(r'"([a-z_]+)"', path.read_text(encoding="utf-8")) for path in sources))
    return words | {kind + name for kind in ("missing_", "unreadable_", "invalid_")
                    for name in ("policy", "case", "notes")}


def fixed(test, result):
    """The explanation is made of fixed words, fixed sentences, one boolean and four counts."""
    condition, step = explain.EXPLANATIONS.get(result["reason"], explain.OTHER)
    expected = dict(status=result["status"], reason=result["reason"], condition=condition, next=step)
    test.assertIn(result["status"], ("eligible", "ineligible", "human_required", "hold", "reconsider"))
    test.assertIn(result["reason"], reasons())
    if result.keys() != expected.keys():
        rule, found = result["rule"], result["participants"]
        test.assertIn(result["caller"], ("verified_delegation", "verified_caller"))
        test.assertIn(rule["role"], ("held", "missing"))
        test.assertIs(type(rule["human_only"]), bool)
        test.assertEqual(list(found), list(explain.RELATIONS))
        test.assertTrue(all(type(count) is int and count >= 0 for count in found.values()))
        expected.update(identity_trust="credential", caller=result["caller"], participants=found, rule=dict(
            owner="distinct_from_every_participant", role=rule["role"], human_only=rule["human_only"]))
    test.assertEqual(result, expected)


def counts(same_actor=0, same_owner=0, separate=0, unverified=0):
    return dict(same_actor=same_actor, same_owner=same_owner, separate=separate, unverified=unverified)


class Replay(unittest.TestCase):
    def setUp(self):
        self.host = LocalRoot(str(BINARY))
        self.addCleanup(self.host.remove)
        self.home = Path(self.host.folder)
        self.root = Path(self.host.root)
        self.root.mkdir()
        self.configure()
        self.endpoint = self.host.serve()
        self.policy = fixture("policy.json")
        self.policy["principals"]["agent:second"] = dict(
            kind="ai", owner="person:ana", roles=["editor"], aliases=[])
        self.case = dict(fixture("cedar.json"), participants=[], claims={})
        self.paths, self.tokens = {}, {}

    def configure(self, reed="ana"):
        pending = self.root / "exograph.new"
        pending.write_text(CONFIG.format(reed=reed))
        pending.replace(self.root / "exograph.toml")

    def token(self, chain):
        if chain not in self.tokens:
            if " > " in chain:
                self.tokens[chain] = self.host.issue(chain)
            else:
                run = subprocess.run([self.host.binary, "credential", "issue", "--root", self.root,
                                      "--as", chain, "--expires", "1h"], env=self.host.env,
                                     capture_output=True, check=True, timeout=10)
                self.tokens[chain] = json.loads(run.stdout)["token"]
        return self.tokens[chain]

    def connect(self, chain, tool):
        client = Client(tool, self.endpoint, self.token(chain), 10)
        client.initialize()
        return client

    def claim(self, chain, tool="tool-a", local=False, note=None):
        """One participant states a position. `local` gives the chain on a command line."""
        *behind, actor = chain.split(" > ")
        option, text, source = POSITIONS[actor]
        note = note or actor.split(":")[1] + ".md"
        line = dict(category="decision", text=text, provenance="stated", unsourced="radio log")
        args = dict(vault="org", note=note, title=note[:-3].title(), observations=[line])
        if local:
            command = [self.host.binary, "call", "--root", self.root, "--as", actor]
            for name in behind:
                command += ["--for", name]
            run = subprocess.run(command + ["note_append", json.dumps(args)], env=self.host.env,
                                 capture_output=True, check=True, timeout=60)
            body = json.loads(run.stdout)
        else:
            body = self.connect(chain, tool).tool("note_append", args, 40)
        key = body["written"][0]["line_id"]
        if actor not in self.case["participants"]:
            self.case["participants"].append(actor)
        self.case["claims"][key] = dict(by=actor, option=option, text=text, sources=[source],
                                        depends_on=[])
        self.paths[key] = note
        return self.line(key)

    def line(self, key):
        """The cited line as an org reader gets it, once the index has it."""
        reader = self.connect("person:ivy", "tool-a")

        def find():
            try:
                body = reader.tool("read", dict(vault="org", note=self.paths[key], verbosity="detailed"))
            except ToolError:
                return None
            return next((row for row in body["lines"] if row["loc"]["line_id"] == key), None)

        found, _ = until(20, find)
        self.assertIsNotNone(found)
        return found

    def cedar(self, tool="tool-a"):
        return [self.claim(chain, tool) for chain in CEDAR]

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and ".git" not in p.parts
                and p.relative_to(self.root).parts[0] in ("credentials", "vaults", "exograph.toml")}

    def run_explain(self, chain, organisation="ferries", token=None):
        token = self.token(chain) if token is None else token
        args = [sys.executable, "-I", "-B", HERE / "explain.py", "--port", str(self.endpoint.port),
                "--organisation", organisation]
        for name, data in (("trusted-policy", self.policy), ("case", self.case), ("notes", self.paths)):
            (self.home / name).write_text(json.dumps(data), encoding="utf-8")
            args.extend(["--" + name, name])
        before = self.files()
        run = subprocess.run(args, cwd=self.home, env=dict(self.host.env, EXOGRAPH_TOKEN=token),
                             capture_output=True, text=True, timeout=30)
        # No vote, note, author record or credential is written, whatever the answer.
        self.assertTrue(before == self.files(), "unexpected write")
        self.assertEqual(run.stderr, "")
        # The explanation holds fixed words and counts only: no name, vault, note, line or token.
        self.assertIsNone(PRIVATE.search(run.stdout), run.stdout)
        result = json.loads(run.stdout)
        fixed(self, result)
        self.assertEqual(run.returncode, int(result["status"] != "eligible"))
        return result

    def explained(self, chain, status, reason, caller="verified_delegation", role="held",
                  human_only=False, **relations):
        result = self.run_explain(chain)
        condition, step = explain.EXPLANATIONS[reason]
        self.assertEqual(result, dict(
            status=status, reason=reason, condition=condition, next=step,
            identity_trust="credential", caller=caller,
            rule=dict(owner="distinct_from_every_participant", role=role, human_only=human_only),
            participants=counts(**relations)))

    def stopped(self, chain, status, reason, **options):
        """A stop before any participant was compared carries no counts, not zeros."""
        result = self.run_explain(chain, **options)
        condition, step = explain.EXPLANATIONS.get(reason, explain.OTHER)
        self.assertEqual(result, dict(status=status, reason=reason, condition=condition, next=step))

    def documented(self, chain):
        """The README's own command gives the README's own output."""
        _, command = readme("sh")
        self.assertIn("explain.py", command)
        names = dict(PORT=str(self.endpoint.port), POLICY=str(self.home / "trusted-policy"),
                     CASE=str(self.home / "case"), NOTES=str(self.home / "notes"))
        self.assertEqual(set(re.findall(r"\$(\w+)", command)), set(names))
        run = subprocess.run(["sh", "-c", command.replace("python3", sys.executable, 1)],
                             cwd=HERE.parents[1], capture_output=True, text=True, timeout=30,
                             env=dict(self.host.env, EXOGRAPH_TOKEN=self.token(chain), **names))
        notes, sample = readme("json")
        self.assertEqual(run.stdout.strip(), sample)
        self.assertEqual((run.returncode, run.stderr), (1, ""))
        self.assertTrue(all(re.fullmatch("[0-9a-f]{12}", key) and explain.note_path(path)
                            for key, path in json.loads(notes).items()))

    def inside(self, alter=None):
        """Explain in this process, seeing each call and perhaps altering its answer."""
        calls, answers = [], []

        class Watched(Client):
            def tool(self, name, arguments, seconds=None):
                body = super().tool(name, arguments, seconds)
                calls.append((name, arguments))
                answers.append(copy.deepcopy(body))
                if alter:
                    alter(len(calls), body)
                return body

        env = dict(self.host.env, EXOGRAPH_TOKEN=self.token(READER))
        before = self.files()
        with patch.dict(os.environ, env, clear=True), patch.object(explain, "Client", Watched):
            try:
                result = explain.explain(self.policy, self.case, self.paths, self.endpoint.port, "ferries")
            except explain.Hold as exc:
                result = dict(status="hold", reason=str(exc))
        self.assertTrue(before == self.files(), "unexpected write")
        self.answers = answers
        return (result["status"], result["reason"]), calls

    def propose(self, reviewer):
        self.case["reviewer"] = reviewer

    def route(self):
        result = evaluate(self.policy, self.case, None)
        return result["status"], result["reason"]

    def verify(self, chain):
        """The existing check of a pinned proposal, for the same caller and directory."""
        choice = dict(fixture("choice.json"), by=directory(self.policy)[self.case["reviewer"]],
                      snapshot=digest(self.policy, dict(self.case, corrections={})))
        pin = evaluate(self.policy, self.case, choice)["proposal"]
        args = [sys.executable, "-I", "-B", POLICY / "verify.py", "--port", str(self.endpoint.port),
                "--organisation", "ferries", "--expected", pin]
        for name, data in (("trusted-policy", self.policy), ("case", self.case), ("decision", choice)):
            (self.home / name).write_text(json.dumps(data), encoding="utf-8")
            args.extend(["--" + name, name])
        run = subprocess.run(args, cwd=self.home, capture_output=True, text=True, timeout=30,
                             env=dict(self.host.env, EXOGRAPH_TOKEN=self.token(chain)))
        result = json.loads(run.stdout)
        return result["status"], result["reason"]

    def session(self, chain, tool):
        return self.connect(chain, tool).tool("status", {"verbosity": "detailed"})["author"]


class Relations(Replay):
    def test_one_person_using_two_tools(self):
        reed, _, _ = self.cedar("tool-a")
        second = self.session("person:ana > agent:second", "tool-b")
        # Two tools and two agent names. A credential put the same person first in both chains.
        self.assertNotEqual(reed["author"]["harness"], second["harness"])
        self.assertNotEqual(reed["author"]["actor"], second["actor"])
        self.assertEqual(reed["author"]["chain"][0], second["chain"][0])
        self.assertEqual({reed["author"]["identity_trust"], second["identity_trust"]}, {"credential"})

        self.propose("agent:second")
        self.assertEqual(self.route(), ("ineligible", "participant"))
        self.explained("person:ana > agent:second", "ineligible", "common_owner",
                       same_owner=1, separate=2)
        self.explained("agent:second", "ineligible", "common_owner", caller="verified_caller",
                       same_owner=1, separate=2)
        self.documented("person:ana > agent:second")

        # The directory still lists the first tool's agent under an earlier owner. The route
        # and the existing check pass. The line Reed wrote for Ana does not.
        self.policy["principals"]["agent:reed"]["owner"] = "person:eve"
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.assertEqual(self.verify("person:ana > agent:second"), ("eligible", "verified_delegation"))
        self.explained("person:ana > agent:second", "ineligible", "common_owner",
                       same_owner=1, separate=2)

        # A stale entry for the reviewer itself is not a finding about anyone.
        self.policy["principals"]["agent:second"]["owner"] = "person:eve"
        self.stopped("person:ana > agent:second", "hold", "unverified_owner")

    def test_independent_people_using_the_same_tool(self):
        # The tool is the one the explanation itself connects with.
        lines = self.cedar("reviewer-independence")
        self.propose("agent:reader")
        self.assertEqual(self.inside()[0], ("eligible", "separate_owners"))
        reader = self.answers[0]["author"]
        self.assertEqual({line["author"]["harness"] for line in lines}, {reader["harness"]})
        self.assertEqual(len({line["author"]["chain"][0] for line in lines} | {reader["chain"][0]}), 4)

        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained(READER, "eligible", "separate_owners", separate=3)
        self.explained("agent:reader", "eligible", "separate_owners", caller="verified_caller", separate=3)
        self.propose("desk")
        self.explained(READER, "eligible", "separate_owners", separate=3)

        # After a recorded transfer both owners are known, and neither is the reviewer's.
        self.policy["principals"]["agent:wren"]["owner"] = "person:eve"
        self.explained(READER, "eligible", "separate_owners", separate=3)

    def test_one_team_agent_for_two_people_holds(self):
        self.cedar()
        shared = self.claim("person:ana > agent:shared")["author"]
        self.assertEqual(shared["owners"], {"agent:shared": "team:desk"})
        self.assertEqual(shared["identity_trust"], "credential")
        # The policy format gives every agent one person. A team's agent has several.
        self.policy["principals"]["agent:shared"] = dict(
            kind="ai", owner="person:ana", roles=["editor"], aliases=[])
        self.propose("agent:reader")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained(READER, "hold", "missing_identity_evidence", separate=3, unverified=1)
        # Ana is first in that chain. With a team as owner that settles nothing for her other
        # agent either, until the directory itself names her.
        self.case["participants"].remove("agent:reed")
        key, = (k for k, claim in self.case["claims"].items() if claim["by"] == "agent:reed")
        del self.case["claims"][key], self.paths[key]
        self.policy["principals"]["agent:shared"]["owner"] = "person:eve"
        self.propose("agent:second")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained("person:ana > agent:second", "hold", "missing_identity_evidence",
                       separate=2, unverified=1)
        self.policy["principals"]["agent:shared"]["owner"] = "person:ana"
        self.explained("person:ana > agent:second", "ineligible", "common_owner",
                       same_owner=1, separate=2)
        self.policy["principals"]["agent:shared"]["owner"] = "person:eve"
        # The same team agent acting for Dee cannot show whose reviewer it is.
        self.propose("agent:shared")
        self.stopped("person:dee > agent:shared", "hold", "unverified_owner")
        self.policy["principals"]["agent:shared"]["owner"] = "team:desk"
        self.stopped("person:dee > agent:shared", "hold", "unknown_owner")

    def test_a_transferred_agent_has_both_owners_behind_its_lines(self):
        self.cedar()
        self.configure(reed="dee")
        later = self.claim("person:dee > agent:reed", note="reed-later.md")["author"]
        self.assertEqual((later["chain"][0], later["identity_trust"]), ("person:dee", "credential"))
        # Two lines of one participant, recorded for two people. Each rules out their own agents,
        # whichever of them the directory names now.
        for listed in ("person:ana", "person:dee", "person:eve"):
            self.policy["principals"]["agent:reed"]["owner"] = listed
            with self.subTest(listed=listed):
                self.propose("agent:second")
                self.explained("person:ana > agent:second", "ineligible", "common_owner",
                               same_owner=1, separate=2)
                self.propose("agent:reader")
                self.explained(READER, "ineligible", "common_owner", same_owner=1, separate=2)
                self.propose("agent:lark")
                self.explained("person:cy > agent:lark", "ineligible", "same_actor",
                               same_actor=1, separate=2)
        # Someone behind neither line is separate from Reed.
        self.case["participants"].remove("agent:lark")
        key, = (k for k, claim in self.case["claims"].items() if claim["by"] == "agent:lark")
        del self.case["claims"][key], self.paths[key]
        self.explained("person:cy > agent:lark", "eligible", "separate_owners", separate=2)

    def test_separate_sessions_of_one_reviewer(self):
        reed, _, _ = self.cedar("tool-a")
        again = self.session("person:ana > agent:reed", "tool-b")
        self.assertNotEqual(reed["author"]["id"], again["id"])
        self.assertEqual(reed["author"]["chain"], again["chain"])

        self.propose("agent:reed")
        self.assertEqual(self.route(), ("ineligible", "participant"))
        self.tokens.clear()     # a new credential and a new session for the same chain
        self.explained("person:ana > agent:reed", "ineligible", "same_actor", same_actor=1, separate=2)
        self.explained("agent:reed", "ineligible", "same_actor", caller="verified_caller",
                       same_actor=1, separate=2)
        self.propose("reed-alt")
        self.explained("agent:reed", "ineligible", "same_actor", caller="verified_caller",
                       same_actor=1, separate=2)
        # Someone else's session says nothing about the proposed reviewer.
        self.stopped(READER, "ineligible", "different_caller")

    def test_a_person_and_their_own_agent(self):
        self.claim("person:ana")
        self.claim(CEDAR[1])
        self.policy["principals"]["person:ana"] = dict(
            kind="human", owner="person:ana", roles=["editor"], aliases=[])
        self.propose("agent:second")
        self.explained("person:ana > agent:second", "ineligible", "common_owner",
                       same_owner=1, separate=1)
        self.propose("person:ana")
        self.explained("person:ana", "ineligible", "same_actor", caller="verified_caller",
                       same_actor=1, separate=1)
        self.propose("agent:reader")
        self.explained(READER, "eligible", "separate_owners", separate=2)


class Evidence(Replay):
    def test_unverified_delegation(self):
        self.claim(CEDAR[0])
        wren = self.claim(CEDAR[1], local=True)["author"]
        self.claim(CEDAR[2])
        # The chain names Ben, as the directory does. Only a command line said so.
        self.assertEqual((wren["chain"], wren["owners"]),
                         (["person:ben", "agent:wren"], {"agent:wren": "person:ben"}))
        self.assertEqual(wren["identity_trust"], "local")

        self.propose("agent:reader")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.assertEqual(self.verify(READER), ("eligible", "verified_delegation"))
        self.explained(READER, "hold", "missing_identity_evidence", separate=2, unverified=1)

        # A common owner in the directory is a finding without that line.
        self.policy["principals"]["agent:wren"]["owner"] = "person:dee"
        self.assertEqual(self.route(), ("ineligible", "participant"))
        self.explained(READER, "ineligible", "common_owner", same_owner=1, separate=2)

    def test_claimed_common_owner_is_not_proof(self):
        self.claim("person:ana > agent:second", local=True)
        self.claim(CEDAR[1])
        self.policy["principals"]["agent:second"]["owner"] = "person:eve"
        self.propose("agent:reed")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained("person:ana > agent:reed", "hold", "missing_identity_evidence",
                       separate=1, unverified=1)
        self.policy["principals"]["agent:second"]["owner"] = "person:ana"
        self.explained("person:ana > agent:reed", "ineligible", "common_owner",
                       same_owner=1, separate=1)

    def test_participant_without_a_line(self):
        self.cedar()
        self.case["participants"].append("agent:second")
        self.propose("agent:reader")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained(READER, "hold", "missing_identity_evidence", separate=3, unverified=1)
        self.case["participants"][-1] = "desk"
        self.explained(READER, "ineligible", "same_actor", same_actor=1, separate=3)

    def test_missing_lines_are_not_a_result(self):
        reed, _, _ = self.cedar()
        self.propose("agent:reader")
        key = reed["loc"]["line_id"]
        self.paths[key] = "absent.md"
        self.stopped(READER, "hold", "unverifiable_evidence")
        self.paths[key] = "wren.md"
        self.stopped(READER, "hold", "unverifiable_claim")
        self.paths[key] = "reed.md"
        self.case["claims"][key]["by"] = "agent:wren"
        self.stopped(READER, "hold", "unverifiable_claim")
        self.case["claims"][key]["by"] = "agent:reed"
        del self.paths[key]
        self.stopped(READER, "hold", "invalid_notes")
        self.paths[key] = "../reed.md"
        self.stopped(READER, "hold", "invalid_notes")
        self.paths[key] = "reed.md"
        self.case["complete"] = False
        self.stopped(READER, "hold", "incomplete_case")
        self.case["complete"] = True
        self.case["participants"].append("agent:unlisted")
        self.stopped(READER, "hold", "unknown_participants")

    def test_access_and_credentials(self):
        self.cedar()
        self.propose("agent:reader")
        self.stopped(READER, "hold", "missing_credential", token="")
        self.stopped(READER, "hold", "unavailable", token="exg_" + "0" * 12 + "_" + "0" * 64)
        self.stopped(READER, "hold", "unavailable", organisation="other")
        # A team vault outside the caller's reach and one that never existed answer alike.
        self.connect("person:dee", "tool-a").tool("note_append", dict(
            vault="team/desk", note="desk.md", title="Desk", observations=[dict(
                category="decision", text="Desk only.", provenance="stated", unsourced="desk")]), 40)
        for vault in ("team/none", "team/desk"):
            self.policy["vault"] = self.case["vault"] = vault
            self.stopped("person:ben > agent:wren", "hold", "unavailable")
        self.stopped(READER, "hold", "unverifiable_evidence")


class Rule(Replay):
    def test_human_required_decisions_stay_human_required(self):
        self.cedar()
        self.case["class"] = "publication"
        self.propose("agent:reader")
        self.assertEqual(self.route(), ("human_required", "human_only"))
        self.explained(READER, "human_required", "human_only", human_only=True, separate=3)
        # Sharing an owner does not turn the human gate into anything else.
        self.propose("agent:second")
        self.assertEqual(self.route(), ("human_required", "human_only"))
        self.explained("person:ana > agent:second", "human_required", "human_only",
                       human_only=True, same_owner=1, separate=2)
        # A person's credential shows who called. It is not that person's approval.
        self.propose("person:dee")
        self.explained("person:dee", "human_required", "independent_human_proof_required",
                       caller="verified_caller", human_only=True, separate=3)
        self.stopped(READER, "ineligible", "different_caller")
        self.case["participants"].append("desk")
        self.explained("person:dee", "ineligible", "common_owner", caller="verified_caller",
                       human_only=True, same_owner=1, separate=3)
        self.case["participants"].pop()
        self.case["class"] = "draft"
        self.explained("person:dee", "eligible", "separate_owners", caller="verified_caller", separate=3)

    def test_role_correction_and_class_follow_the_policy(self):
        self.cedar()
        self.propose("agent:reader")
        self.policy["principals"]["agent:reader"]["roles"] = []
        self.assertEqual(self.route(), ("ineligible", "missing_role"))
        self.explained(READER, "ineligible", "missing_role", role="missing", separate=3)
        self.policy["classes"]["draft"]["role"] = "duty lead"
        self.policy["principals"]["agent:reader"]["roles"] = ["duty lead"]
        self.explained(READER, "eligible", "separate_owners", separate=3)
        self.case["corrections"]["sources/radio.md@m12"] = dict(
            corrects="sources/radio.md@m6", text="14:00 was for another ferry.")
        self.assertEqual(self.route(), ("reconsider", "corrected_evidence"))
        self.explained(READER, "reconsider", "corrected_evidence", separate=3)
        self.case["class"] = "unlisted"
        self.stopped(READER, "hold", "unknown_class")

    def test_only_status_and_read_are_called(self):
        self.cedar()
        self.propose("agent:reader")
        result, calls = self.inside()
        self.assertEqual(result, ("eligible", "separate_owners"))
        status = ("status", dict(verbosity="detailed"))
        self.assertEqual([calls[0], calls[-1]], [status, status])
        # The note paths and the vault are all that the case contributes to a call.
        self.assertEqual(sorted(calls[1:-1], key=lambda call: call[1]["note"]), [
            ("read", dict(vault="org", note=note, verbosity="detailed", max_lines=2000))
            for note in ("lark.md", "reed.md", "wren.md")])

    def test_a_changed_or_partial_answer_holds(self):
        self.cedar()
        self.propose("agent:reader")

        def skipped(body):
            body["vault"]["skipped"]["unreadable"] = 1

        def later_owner(body):
            body["author"]["owners"] = {"agent:reader": "person:ana"}

        def repeated(body):
            body["lines"] *= 2

        def local(body):
            body["lines"][0]["author"]["identity_trust"] = "local"

        def other_record(body):
            body["lines"][0]["author"]["id"] = "0a0b0c0d"

        def other_owner(body):
            # The same stamp and id, with another person behind it than the record was hashed for.
            author = body["lines"][0]["author"]
            author["chain"], author["owners"] = [author["actor"]], {author["actor"]: "person:dee"}

        def totals_cut(body):
            body["totals"]["cut"] = True

        for call, change, reason in (
                (1, skipped, "unverifiable_evidence"), (5, skipped, "unverifiable_evidence"),
                (5, later_owner, "unverified_caller"),
                (5, lambda body: body["server"].update(vaults=[]), "unavailable"),
                (2, lambda body: body.update(truncated=True), "unverifiable_evidence"),
                (3, lambda body: body["lines"][0].update(cut=True), "unverifiable_evidence"),
                (4, lambda body: body.update(text=body["text"] + "more"), "unverifiable_evidence"),
                (2, lambda body: body["lines"][0].pop("author"), "unverifiable_evidence"),
                (3, repeated, "unverifiable_claim"),
                (4, lambda body: body["lines"].clear(), "unverifiable_claim"),
                (2, local, "missing_identity_evidence"), (3, other_record, "missing_identity_evidence"),
                (3, other_owner, "missing_identity_evidence"),
                (1, totals_cut, "unavailable"), (5, totals_cut, "unavailable"),
                (1, lambda body: body.update(extra=1), "unavailable"),
                (4, lambda body: body["lines"][0].update(extra=1), "unverifiable_evidence")):
            with self.subTest(call=call, reason=reason):
                result, calls = self.inside(lambda n, body: change(body) if n == call else None)
                self.assertEqual(result, ("hold", reason))
                self.assertLessEqual({name for name, _ in calls}, {"status", "read"})

    def test_usage_does_not_echo_bad_arguments(self):
        run = subprocess.run([sys.executable, "-I", "-B", HERE / "explain.py", "--bogus", "secret"],
                             cwd=self.home, env=self.host.env, capture_output=True, text=True, timeout=10)
        self.assertEqual((run.returncode, run.stdout), (2, ""))
        self.assertIn("usage:", run.stderr)
        self.assertNotIn("secret", run.stderr)


JUNK = (None, 0, 1, True, "", " ", "x", [], {}, [1], {"a": 1}, "person:dee", ["agent:reader"],
        "credential", "record", "ai", "0a0b0c0e", {"cut": True})
# The places in an answer that say nothing about who acted or whether the answer is whole.
# Any other place, once damaged, must never leave an `eligible`.
BESIDE = {("server", "version"), ("server", "schema"), ("server", "role"), ("server", "write_vaults"),
          ("author", "id"),
          ("author", "origin"), ("author", "harness"), ("author", "harness_trust"),
          ("totals", "repos"), ("totals", "behind"), ("totals", "max_lag_seconds"), ("repos",),
          ("vault", "lines"), ("vault", "notes"), ("vault", "defects"), ("vault", "drifted"),
          ("vault", "rejected_authors")}
BESIDE_LINE = {"anchors", "category", "date", "pointers", "provenance", "sources", "unsourced",
               "valid", "write_id", "written"}
DAY = "2026-11-01"


def nodes(value, path=()):
    """Every place in a JSON value, as the keys and indexes that lead to it."""
    yield path
    for key, inner in (value.items() if isinstance(value, dict) else
                       enumerate(value) if isinstance(value, list) else ()):
        yield from nodes(inner, path + (key,))


def at(value, path):
    for key in path:
        value = value[key]
    return value


def replaced(value, path, junk):
    value = copy.deepcopy(value)
    if not path:
        return junk
    at(value, path[:-1])[path[-1]] = junk
    return value


def named(author, **changes):
    """The record with these fields, under the id that contract 7.5 gives exactly those fields."""
    author = dict(author, **changes)
    return dict(author, id=author_id(author))


def record(actor, owner, trust="credential", origin="record", delegated=True):
    """An author record as the contract gives it: a person, or an agent with a person owner."""
    human = actor.startswith("person:")
    return named(dict(kind="human" if human else "ai", actor=actor, origin=origin,
                      chain=[actor] if human or not delegated else [owner, actor],
                      owners={} if human else {actor: owner}, identity_trust=trust))


def stamped(author, text="Use the 13:00 report."):
    """A line as it stands in a note, stamped with its author's name and record."""
    stamp = f"(by:{author['actor'].split(':')[1]}@{author['id']} {DAY})"
    return f"- [decision] {text} #stated {stamp} (unsourced - owner fiat, radio log) ({DAY})"


def written(author, text, name=None):
    """A complete detailed read of a note with one line of that author."""
    name, row = name or author["actor"].split(":")[1], stamped(author, text)
    key = hashlib.sha256(row[2:].encode()).hexdigest()[:12]
    body = f"---\ntitle: {name}\ntype: note\n---\n# {name}\n\n## Observations\n\n{row}\n"
    checksum = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    loc = dict(vault="org", note=name + ".md", checksum=checksum)
    line = dict(loc=dict(loc, lines=[9, 9], line_id=key), author=author, category="decision", date=DAY,
                written=DAY, valid={"from": DAY}, provenance="stated", unsourced="radio log",
                sources=[], pointers=[], anchors=[], write_id="0a0b0c0d0e0f.1")
    return key, dict(loc=loc, text=body, lines=[line], truncated=False, vaults=["org"], drift=[])


class Service:
    """Stands in for the client of a loopback service, with invented answers."""

    session = "invented"

    def __init__(self, status, notes):
        self.status, self.notes, self.calls = status, notes, []

    def __call__(self, label, endpoint, token, seconds):
        return self

    def initialize(self):
        pass

    def close(self):
        pass

    def tool(self, name, arguments, seconds=None):
        self.calls.append(name)
        if name == "status":
            return copy.deepcopy(self.status)
        if arguments["note"] not in self.notes:
            raise ToolError("not_found")
        return copy.deepcopy(self.notes[arguments["note"]])


class Offline(unittest.TestCase):
    """The command and its conclusion over invented answers. No server and no binary."""

    PEOPLE = ("person:p1", "person:p2", "person:p3")

    def setUp(self):
        self.policy = fixture("policy.json")
        self.case = dict(fixture("cedar.json"), claims={})
        self.paths, self.notes = {}, {}
        for actor, owner in (("agent:reed", "person:ana"), ("agent:wren", "person:ben"),
                             ("agent:lark", "person:cy")):
            option, text, source = POSITIONS[actor]
            key, note = written(record(actor, owner), text)
            self.case["claims"][key] = dict(by=actor, option=option, text=text, sources=[source],
                                            depends_on=[])
            self.paths[key] = note["loc"]["note"]
            self.notes[self.paths[key]] = note
        chain = ["person:dee", "agent:reader"]
        self.status = dict(
            server=dict(chain=chain, principal="ferries", agent="reader", identity_trust="credential",
                        vaults=["agent/reader", "org", "person/dee"], write_vaults=["person/dee", "org"],
                        version="0.2.0", schema=1, role="indexer"),
            author=named(record("agent:reader", "person:dee"),
                         harness="invented 1", harness_trust="client-reported"),
            totals=dict(repos=0, behind=0, max_lag_seconds=0), repos=[],
            vault=dict(lines=3, notes=3, defects=0, drifted=0, rejected_authors=0,
                       skipped=dict(oversize=0, unreadable=0)))

    def command(self, **given):
        """The whole command in this process, against invented answers."""
        service = Service(given.get("status", self.status), given.get("notes", self.notes))
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as home:
            args = ["explain.py", "--port", given.get("port", "1"),
                    "--organisation", given.get("organisation", "ferries")]
            for name, data in (("trusted-policy", given.get("policy", self.policy)),
                               ("case", given.get("case", self.case)),
                               ("notes", given.get("paths", self.paths))):
                (Path(home) / name).write_text(json.dumps(data), encoding="utf-8")
                args += ["--" + name, str(Path(home) / name)]
            token = "exg_" + "0" * 12 + "_" + "0" * 64
            with patch.object(sys, "argv", args), patch.object(explain, "Client", service), \
                    patch.dict(os.environ, {"EXOGRAPH_TOKEN": token}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = explain.main()
        self.assertEqual(err.getvalue(), "")
        result = json.loads(out.getvalue())
        self.assertIsNone(PRIVATE.search(out.getvalue()), out.getvalue())
        self.assertEqual(code, int(result["status"] != "eligible"))
        fixed(self, result)
        self.assertLessEqual(set(service.calls), {"status", "read"})
        return result, service.calls

    def answer(self, **given):
        result, calls = self.command(**given)
        return result["status"], result["reason"], calls

    def test_invented_answers_have_the_contract_shape_and_the_live_result(self):
        detailed = dict(verbosity="detailed")
        self.assertEqual(explain.violations("status", detailed, True, self.status), [])
        for note in self.notes.values():
            self.assertEqual(explain.violations("read", detailed, True, note), [])
        result, calls = self.command()
        self.assertEqual((result["status"], result["reason"], result["participants"]),
                         ("eligible", "separate_owners", counts(separate=3)))
        self.assertEqual(calls, ["status", "read", "read", "read", "status"])
        result, calls = self.command(notes={})
        self.assertEqual((result["status"], result["reason"]), ("hold", "unverifiable_evidence"))
        self.assertNotIn("participants", result)

    def test_two_records_under_one_stamp_are_not_both_evidence(self):
        # Reed has a second line. Both lines carry one stamp, and the two answers disagree about
        # the owner behind it. At most one of them is the record that the stamp names.
        first = record("agent:reed", "person:ana", delegated=False)
        other = dict(first, owners={"agent:reed": "person:dee"})
        for authors, reason, found in (
                ((first, first), "separate_owners", counts(separate=3)),
                ((first, other), "missing_identity_evidence", counts(separate=2, unverified=1)),
                ((other, first), "missing_identity_evidence", counts(separate=2, unverified=1)),
                ((other, other), "missing_identity_evidence", counts(separate=2, unverified=1)),
                ((named(other), named(other)), "common_owner", counts(same_owner=1, separate=2))):
            case, paths, notes = copy.deepcopy((self.case, self.paths, self.notes))
            for key in [key for key, claim in case["claims"].items() if claim["by"] == "agent:reed"]:
                del case["claims"][key], notes[paths.pop(key)]
            for name, text, author in zip(("one", "two"), ("Use the 13:00 report.", "Keep it."), authors):
                key, note = written(author, text, name)
                case["claims"][key] = dict(by="agent:reed", option="13:00", text=text, depends_on=[],
                                           sources=["sources/radio.md@m5"])
                paths[key], notes[name + ".md"] = name + ".md", note
            with self.subTest(owners=[author["owners"] for author in authors]):
                result, _ = self.command(case=case, paths=paths, notes=notes)
                self.assertEqual((result["reason"], result["participants"]), (reason, found))

    def test_a_vault_name_with_capitals_is_the_one_allowed_difference(self):
        def reach(*more):
            server = dict(self.status["server"], vaults=sorted(self.status["server"]["vaults"] + [*more]))
            return dict(self.status, server=server)

        self.assertEqual(self.answer(status=reach("agent/spareA", "team/deskB"))[:2],
                         ("eligible", "separate_owners"))
        for vault in ("agent/Spare", "agent/spare_a", "agent/spare a", "other/spareA", "agent/", "Org",
                      "agent/spareA'", "agent/spare/A"):
            with self.subTest(vault=vault):
                self.assertEqual(self.answer(status=reach(vault)), ("hold", "unavailable", ["status"]))

    def test_names_the_service_could_not_hold_stop_before_connecting(self):
        owner = dict(self.policy["principals"], **{"agent:reed": dict(
            self.policy["principals"]["agent:reed"], owner="person:_")})
        for given, reason in ((dict(policy=dict(self.policy, principals=owner)), "invalid_identity"),
                              (dict(policy=dict(self.policy, vault="shelf"),
                                    case=dict(self.case, vault="shelf")), "invalid_policy"),
                              (dict(port="0"), "invalid_target"), (dict(port="65536"), "invalid_target"),
                              (dict(organisation=" "), "invalid_target")):
            with self.subTest(reason=reason):
                self.assertEqual(self.answer(**given), ("hold", reason, []))

    def test_any_damaged_input_or_answer_still_gives_a_safe_explanation(self):
        whole, _ = self.command()
        note = self.paths[min(self.paths)]
        tried = answers = 0
        for name, value in (("policy", self.policy), ("case", self.case), ("paths", self.paths),
                            ("status", self.status), ("notes", self.notes)):
            for path, junk in itertools.product(nodes(value), JUNK):
                if name == "notes" and path[:1] not in ((), (note,)):
                    continue
                damaged = replaced(value, path, junk)
                with self.subTest(name=name, path=path, junk=junk):
                    result, calls = self.command(**{name: damaged})
                    tried += 1
                    beside = path in BESIDE if name == "status" else path[1:] == ("drift",) or (
                        path[1:3] == ("lines", 0) and len(path) > 3 and path[3] in BESIDE_LINE)
                    if name in ("status", "notes") and damaged != value and not beside:
                        # Nothing an answer says about identity or wholeness can be lost quietly.
                        self.assertNotEqual(result["status"], "eligible")
                        answers += 1
                    if result["status"] != "eligible":
                        continue
                    # Damage that still passes changed nothing the result rests on.
                    self.assertEqual(result, whole)
                    self.assertEqual(calls, ["status", "read", "read", "read", "status"])
        self.assertGreater(tried, 3000)
        self.assertGreater(answers, 700)

    def test_a_cut_or_an_unknown_field_anywhere_in_an_answer_holds(self):
        note = self.paths[min(self.paths)]
        tried = 0
        for name, value in (("status", self.status), ("notes", self.notes)):
            for path, extra in itertools.product(nodes(value), ("cut", "next", "error", "more")):
                inner = at(value, path)
                if not isinstance(inner, dict) or (name == "notes" and path[:1] != (note,)):
                    continue
                with self.subTest(name=name, path=path, extra=extra):
                    damaged = replaced(value, path, dict(inner, **{extra: True}))
                    self.assertEqual(self.command(**{name: damaged})[0]["status"], "hold")
                    tried += 1
        self.assertGreater(tried, 40)

    def test_reviewer_status_that_is_local_or_not_plain_stops_before_any_read(self):
        longer = ["person:dee", "agent:relay", "agent:reader"]
        relayed = {"agent:relay": "person:dee", "agent:reader": "person:dee"}
        for server, author, reason in (
                ({"identity_trust": "local"}, {"identity_trust": "local"}, "unverified_caller"),
                ({"chain": ["agent:reader"]}, {}, "unverified_caller"),
                ({"principal": "other"}, {}, "unavailable"),
                ({"vaults": ["agent/reader", "person/dee"], "write_vaults": ["person/dee"]}, {},
                 "unavailable"),
                ({}, {"owners": {"agent:reader": "team:desk"}}, "unverified_owner"),
                ({}, {"owners": {"agent:reader": "person:ana"}}, "unverified_owner"),
                ({"chain": longer}, {"chain": longer, "owners": relayed}, "unverified_owner"),
                ({"chain": ["person:ana", "agent:reader"]}, {"chain": ["person:ana", "agent:reader"]},
                 "unverified_owner"),
                ({}, {"kind": "human"}, "unverified_owner")):
            status = dict(self.status, server=dict(self.status["server"], **server),
                          author=dict(self.status["author"], **author))
            with self.subTest(server=server, author=author):
                self.assertEqual(explain.violations("status", dict(verbosity="detailed"), True, status), [])
                self.assertEqual(self.answer(status=status), ("hold", reason, ["status"]))
        # Another actor's session is an answer about the caller, not about evidence.
        other = ["person:ana", "agent:second"]
        status = dict(self.status, server=dict(self.status["server"], chain=other, agent="second"),
                      author=record("agent:second", "person:ana"))
        self.assertEqual(self.answer(status=status), ("ineligible", "different_caller", ["status"]))

    def test_cited_line_is_located_by_id_position_and_text(self):
        key, note = written(record("agent:reed", "person:ana"), "Use the 13:00 report.")
        line = note["lines"][0]
        self.assertEqual(explain.cited_line(note, key), (line["author"], stamped(line["author"])))
        for change, reason in (
                (dict(lines=[]), "unverifiable_claim"), (dict(lines=[line, line]), "unverifiable_claim"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[8, 9]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[7, 7]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[19, 19]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], note="other.md"))]), "unverifiable_evidence"),
                (dict(text=note["text"].replace("13:00", "14:00")), "unverifiable_evidence")):
            with self.subTest(change=change), self.assertRaisesRegex(explain.Hold, f"^{reason}$"):
                explain.cited_line(dict(note, **change), key)

    def test_only_a_plain_credential_record_that_fits_its_stamp_is_evidence(self):
        def owner(author, quote=None, actor="agent:a", kind="ai"):
            return explain.recorded(author, stamped(author) if quote is None else quote, actor, kind)

        plain = record("agent:a", "person:p1")
        person = record("person:p1", "person:p1")
        self.assertEqual(owner(plain), "person:p1")
        self.assertEqual(owner(record("agent:a", "person:p1", delegated=False)), "person:p1")
        self.assertEqual(owner(person, actor="person:p1", kind="human"), "person:p1")
        self.assertEqual(owner(named(plain, model="invented/model", model_trust="client-reported",
                                     harness="invented 1", harness_trust="client-reported")), "person:p1")
        # Each of these is a whole record under its own right id. Only its shape is not plain.
        relayed = dict(chain=["person:p1", "agent:relay", "agent:a"],
                       owners={"agent:relay": "team:desk", "agent:a": "person:p1"})
        for changes in (
                dict(identity_trust="local"), dict(origin="implicit"),
                dict(owners={"agent:a": "team:desk"}), dict(owners={"agent:a": "agent:b"}),
                dict(chain=["agent:a"], owners={"agent:a": "team:desk"}), relayed,
                # A chain and an owner that no config allows together: evidence for neither person.
                dict(chain=["person:p2", "agent:a"]), dict(owners={"agent:a": "person:p2"}),
                dict(owners={"agent:a": "person:p1", "agent:b": "person:p2"}),
                dict(owners={}), dict(owners=[]), dict(owners={"agent:a": 1}),
                dict(chain=[]), dict(chain="person:p1"), dict(kind="human"),
                dict(chain=["agent:b", "agent:a"],
                     owners={"agent:b": "person:p2", "agent:a": "person:p1"})):
            with self.subTest(changes=changes):
                self.assertIsNone(owner(named(plain, **changes)))
        for changes in (dict(kind="ai"), dict(owners={"agent:a": "person:p2"}),
                        dict(chain=["person:p2", "person:p1"]), dict(chain=[])):
            with self.subTest(changes=changes):
                self.assertIsNone(owner(named(person, **changes), actor="person:p1", kind="human"))
        # Each of these has a plain shape, under an id that its fields do not give. Two records
        # that disagree can so never both stand under one stamp.
        alone = record("agent:a", "person:p1", delegated=False)
        for author in (dict(alone, owners={"agent:a": "person:p2"}), dict(plain, chain=["agent:a"]),
                       dict(alone, chain=["person:p1", "agent:a"]), dict(plain, harness="invented 1"),
                       dict(plain, model="invented/model", model_trust="client-reported"),
                       dict(plain, id="0a0b0c0d"), dict(person, id=plain["id"])):
            with self.subTest(author=author):
                self.assertIsNone(owner(author, kind=author["kind"], actor=author["actor"]))
        # The record must be the one the line itself is stamped with, once.
        good = stamped(plain)
        self.assertNotEqual(plain["id"], plain["id"].upper())
        for quote in (stamped(dict(plain, id="0a0b0c0d")), good.replace("by:a@", "by:b@"),
                      good.replace(f" {DAY})", ")", 1), good.replace("(by:", "(by "),
                      "- [decision] No stamp.",
                      good + " " + good[good.index("(by:"):],
                      good.replace(plain["id"], plain["id"].upper())):
            with self.subTest(quote=quote):
                self.assertIsNone(owner(plain, quote))
        with self.assertRaisesRegex(explain.Hold, "^unverifiable_claim$"):
            owner(person)

    def conclude(self, policy, case, owners, **shape):
        aliases = directory(policy)
        route = route_case(policy, case, aliases)
        reviewer = route["reviewer"]
        author = record(reviewer, policy["principals"][reviewer]["owner"])
        lines = {}
        for actor in case["participants"]:
            found = record(actor, owners[actor], **shape)
            kind = policy["principals"][actor]["kind"]
            lines[actor] = [explain.recorded(found, stamped(found), actor, kind)]
        return route, explain.conclude(policy, route, author, lines)

    def worlds(self):
        """Every way to give three agents and one person reviewer owners, roles and a class."""
        actors = ("agent:a", "agent:b", "agent:r", "person:p3")
        for owners in itertools.product(self.PEOPLE, repeat=3):
            for reviewer, role, human_only in itertools.product(actors[2:], (True, False), (True, False)):
                principals = {
                    actor: dict(kind="ai", owner=owner, roles=["editor"] if role else [], aliases=[])
                    for actor, owner in zip(actors, owners)}
                principals["person:p3"] = dict(kind="human", owner="person:p3",
                                               roles=["editor"] if role else [], aliases=[])
                policy = dict(version="v", vault="org", principals=principals,
                              classes={"draft": dict(role="editor", human_only=human_only)})
                case = dict(fixture("cedar.json"), participants=["agent:a", "agent:b"],
                            reviewer=reviewer, claims={
                    "0" * 12: dict(by="agent:a", option="13:00", text="One.",
                                   sources=["sources/radio.md@m5"], depends_on=[]),
                    "1" * 12: dict(by="agent:b", option="14:00", text="Two.",
                                   sources=["sources/radio.md@m6"], depends_on=[])})
                yield policy, case, {a: principals[a]["owner"] for a in actors}

    def test_verified_chains_that_match_the_directory_give_the_policy_route(self):
        same = {"participant": "common_owner", "independent_owner_and_authorized_role": "separate_owners"}
        seen, worlds = set(), 0
        for policy, case, owners in self.worlds():
            route, result = self.conclude(policy, case, owners)
            status, reason = route["status"], route["reason"]
            if status == "eligible" and route["human_only"]:
                status, reason = "human_required", "independent_human_proof_required"
            self.assertEqual((result["status"], result["reason"]), (status, same.get(reason, reason)))
            self.assertEqual(sum(result["participants"].values()), 2)
            seen.add(result["reason"])
            worlds += 1
        self.assertEqual(worlds, 216)
        self.assertEqual(seen, {"separate_owners", "common_owner", "missing_role", "human_only",
                                "independent_human_proof_required"})

    def test_chains_never_widen_the_policy_route(self):
        for policy, case, owners in self.worlds():
            route, _ = self.conclude(policy, case, owners)
            reviewer_owner = owners[route["reviewer"]]
            for moved, shape in itertools.product(self.PEOPLE, (
                    {}, dict(trust="local"), dict(origin="implicit"), dict(delegated=False))):
                found = dict(owners, **{"agent:a": moved})
                _, result = self.conclude(policy, case, found, **shape)
                verified = not (shape.get("trust") or shape.get("origin"))
                if result["status"] == "eligible":
                    self.assertEqual(route["status"], "eligible")
                    self.assertTrue(verified)
                    self.assertNotEqual(moved, reviewer_owner)
                if route["status"] in ("human_required", "ineligible"):
                    self.assertEqual(result["status"], route["status"])
                # A verified line for the reviewer's owner is a finding. A claimed one is not.
                if route["status"] == "eligible" and moved == reviewer_owner:
                    self.assertEqual((result["status"], result["reason"]),
                                     ("ineligible", "common_owner") if verified
                                     else ("hold", "missing_identity_evidence"))

    def test_every_line_of_a_participant_counts(self):
        policy, case, owners = next(
            world for world in self.worlds()
            if len(set(world[2].values())) == 3 and world[1]["reviewer"] == "agent:r"
            and not world[0]["classes"]["draft"]["human_only"]
            and world[0]["principals"]["agent:r"]["roles"])
        route = route_case(policy, case, directory(policy))
        self.assertEqual(route["status"], "eligible")
        mine, theirs, other = owners["agent:r"], owners["agent:a"], owners["agent:b"]
        author = record("agent:r", mine)
        for lines, reason, found in (
                ([theirs, theirs], "separate_owners", counts(separate=2)),
                ([theirs, mine], "common_owner", counts(same_owner=1, separate=1)),
                ([mine, theirs], "common_owner", counts(same_owner=1, separate=1)),
                ([theirs, None], "missing_identity_evidence", counts(separate=1, unverified=1)),
                ([None, theirs], "missing_identity_evidence", counts(separate=1, unverified=1)),
                ([None, mine], "common_owner", counts(same_owner=1, separate=1)),
                ([mine, None], "common_owner", counts(same_owner=1, separate=1)),
                ([other, theirs], "separate_owners", counts(separate=2)),
                ([], "missing_identity_evidence", counts(separate=1, unverified=1))):
            with self.subTest(lines=lines):
                result = explain.conclude(policy, route, author, {"agent:a": lines, "agent:b": [other]})
                self.assertEqual((result["reason"], result["participants"]), (reason, found))


if __name__ == "__main__":
    unittest.main()
