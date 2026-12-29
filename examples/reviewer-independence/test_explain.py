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
        # Ana is first in that chain, so her other agent is no separate reviewer of it.
        self.case["participants"].remove("agent:reed")
        key, = (k for k, claim in self.case["claims"].items() if claim["by"] == "agent:reed")
        del self.case["claims"][key], self.paths[key]
        self.policy["principals"]["agent:shared"]["owner"] = "person:eve"
        self.propose("agent:second")
        self.assertEqual(self.route(), ("eligible", "independent_owner_and_authorized_role"))
        self.explained("person:ana > agent:second", "ineligible", "common_owner",
                       same_owner=1, separate=2)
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
                (2, local, "missing_identity_evidence")):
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


JUNK = (None, 0, True, "", " ", "x", [], {}, [1], {"a": 1}, "person:dee", ["agent:reader"], {"cut": True})
# Places in an answer that say nothing about who acted or whether the answer is whole.
BESIDE = {("server", "version"), ("server", "vaults", 1), ("author", "id"), ("author", "origin"),
          ("vault", "lines"), ("vault", "notes"), ("drift",), ("lines", 0, "category"),
          ("lines", 0, "author", "id")}


def nodes(value, path=()):
    """Every place in a JSON value, as the keys and indexes that lead to it."""
    yield path
    for key, inner in (value.items() if isinstance(value, dict) else
                       enumerate(value) if isinstance(value, list) else ()):
        yield from nodes(inner, path + (key,))


def replaced(value, path, junk):
    value = copy.deepcopy(value)
    if not path:
        return junk
    inner = value
    for key in path[:-1]:
        inner = inner[key]
    inner[path[-1]] = junk
    return value


def written(actor, owner, text):
    """A complete detailed read of a note with one credential-recorded line."""
    name = actor.split(":")[1]
    row = f"- [decision] {text} #stated (by:{name}@0a0b0c0d 2026-11-01) (unsourced - owner fiat, radio log)"
    key = hashlib.sha256(row[2:].encode()).hexdigest()[:12]
    body = f"# {name}\n\n## Observations\n\n{row}\n"
    checksum = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    loc = dict(vault="org", note=name + ".md", checksum=checksum)
    author = dict(id="0a0b0c0d", kind="ai", actor=actor, chain=[owner, actor], owners={actor: owner},
                  identity_trust="credential", origin="record")
    line = dict(loc=dict(loc, lines=[5, 5], line_id=key), author=author, category="decision")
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
    """The conclusion alone, over invented records. No server and no binary."""

    PEOPLE = ("person:p1", "person:p2", "person:p3")

    def setUp(self):
        self.policy = fixture("policy.json")
        self.case = dict(fixture("cedar.json"), claims={})
        self.paths, self.notes = {}, {}
        for actor, owner in (("agent:reed", "person:ana"), ("agent:wren", "person:ben"),
                             ("agent:lark", "person:cy")):
            option, text, source = POSITIONS[actor]
            key, note = written(actor, owner, text)
            self.case["claims"][key] = dict(by=actor, option=option, text=text, sources=[source],
                                            depends_on=[])
            self.paths[key] = note["loc"]["note"]
            self.notes[self.paths[key]] = note
        chain = ["person:dee", "agent:reader"]
        self.status = dict(
            server=dict(chain=chain, principal="ferries", agent="reader", identity_trust="credential",
                        vaults=["org", "person/dee"], version="0.2.0"),
            author=dict(id="0e0f0a0b", chain=chain, actor="agent:reader", kind="ai", origin="record",
                        identity_trust="credential", owners={"agent:reader": "person:dee"}),
            vault=dict(lines=3, notes=3, skipped=dict(oversize=0, unreadable=0)))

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

    def test_invented_service_gives_the_live_answer(self):
        result, calls = self.command()
        self.assertEqual((result["status"], result["reason"], result["participants"]),
                         ("eligible", "separate_owners", counts(separate=3)))
        self.assertEqual(calls, ["status", "read", "read", "read", "status"])
        result, calls = self.command(notes={})
        self.assertEqual((result["status"], result["reason"]), ("hold", "unverifiable_evidence"))
        self.assertNotIn("participants", result)

    def test_names_the_service_could_not_hold_stop_before_connecting(self):
        owner = dict(self.policy["principals"], **{"agent:reed": dict(
            self.policy["principals"]["agent:reed"], owner="person:_")})
        for given, reason in ((dict(policy=dict(self.policy, principals=owner)), "invalid_identity"),
                              (dict(policy=dict(self.policy, vault="shelf"),
                                    case=dict(self.case, vault="shelf")), "invalid_policy"),
                              (dict(port="0"), "invalid_target"), (dict(port="65536"), "invalid_target"),
                              (dict(organisation=" "), "invalid_target")):
            with self.subTest(reason=reason):
                result, calls = self.command(**given)
                self.assertEqual((result["status"], result["reason"], calls), ("hold", reason, []))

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
                    place = path[1:] if name == "notes" else path
                    if name in ("status", "notes") and damaged != value and place not in BESIDE:
                        # Nothing an answer says about identity or wholeness can be lost quietly.
                        self.assertNotEqual(result["status"], "eligible")
                        answers += 1
                    if result["status"] != "eligible":
                        continue
                    # Damage that still passes changed nothing the result rests on.
                    self.assertEqual(result, whole)
                    self.assertEqual(calls, ["status", "read", "read", "read", "status"])
        self.assertGreater(tried, 1500)
        self.assertGreater(answers, 500)

    def test_a_cut_anywhere_in_an_answer_holds(self):
        note = self.paths[min(self.paths)]
        for name, value in (("status", self.status), ("notes", self.notes)):
            for path in nodes(value):
                inner = value
                for key in path:
                    inner = inner[key]
                if not isinstance(inner, dict) or (name == "notes" and path[:1] != (note,)):
                    continue
                with self.subTest(name=name, path=path):
                    result, _ = self.command(**{name: replaced(value, path, dict(inner, cut=True))})
                    self.assertEqual(result["status"], "hold")

    def test_cited_line_is_located_by_id_position_and_text(self):
        key, note = written("agent:reed", "person:ana", "Use the 13:00 report.")
        line = note["lines"][0]
        self.assertEqual(explain.cited_line(note, key), line["author"])
        for change, reason in (
                (dict(lines=[]), "unverifiable_claim"), (dict(lines=[line, line]), "unverifiable_claim"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[4, 5]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[3, 3]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], lines=[9, 9]))]), "unverifiable_evidence"),
                (dict(lines=[dict(line, loc=dict(line["loc"], note="other.md"))]), "unverifiable_evidence"),
                (dict(text=note["text"].replace("13:00", "14:00")), "unverifiable_evidence")):
            with self.subTest(change=change), self.assertRaisesRegex(explain.Hold, f"^{reason}$"):
                explain.cited_line(dict(note, **change), key)

    def record(self, actor, owner, trust="credential", origin="record", delegated=True):
        chain = [actor] if actor == owner or not delegated else [owner, actor]
        return dict(actor=actor, chain=chain, owners={} if actor == owner else {actor: owner},
                    kind="human" if actor == owner else "ai", identity_trust=trust, origin=origin)

    def conclude(self, policy, case, owners, **record):
        aliases = directory(policy)
        route = route_case(policy, case, aliases)
        reviewer = route["reviewer"]
        author = self.record(reviewer, policy["principals"][reviewer]["owner"])
        lines = {actor: [explain.recorded(self.record(actor, owners[actor], **record), actor,
                                          policy["principals"][actor]["kind"])]
                 for actor in case["participants"]}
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
        seen = set()
        for policy, case, owners in self.worlds():
            route, result = self.conclude(policy, case, owners)
            status, reason = route["status"], route["reason"]
            if status == "eligible" and route["human_only"]:
                status, reason = "human_required", "independent_human_proof_required"
            self.assertEqual((result["status"], result["reason"]), (status, same.get(reason, reason)))
            self.assertEqual(sum(result["participants"].values()), 2)
            seen.add(result["reason"])
        self.assertEqual(seen, {"separate_owners", "common_owner", "missing_role", "human_only",
                                "independent_human_proof_required"})

    def test_chains_never_widen_the_policy_route(self):
        for policy, case, owners in self.worlds():
            route, _ = self.conclude(policy, case, owners)
            reviewer_owner = owners[route["reviewer"]]
            for moved, record in itertools.product(self.PEOPLE, (
                    {}, dict(trust="local"), dict(origin="implicit"), dict(delegated=False))):
                found = dict(owners, **{"agent:a": moved})
                _, result = self.conclude(policy, case, found, **record)
                if result["status"] == "eligible":
                    self.assertEqual(route["status"], "eligible")
                    self.assertFalse(record.get("trust") or record.get("origin"))
                    self.assertNotEqual(moved, reviewer_owner)
                if route["status"] in ("human_required", "ineligible"):
                    self.assertEqual(result["status"], route["status"])
                # A verified line for the reviewer's owner is a finding. A claimed one is not.
                verified = not (record.get("trust") or record.get("origin"))
                if route["status"] == "eligible" and moved == reviewer_owner:
                    self.assertEqual((result["status"], result["reason"]),
                                     ("ineligible", "common_owner") if verified
                                     else ("hold", "missing_identity_evidence"))

    def test_chain_shapes(self):
        behind = frozenset(["person:p1"])
        for author, expected in (
                (self.record("agent:a", "person:p1"), (behind, "person:p1")),
                (self.record("agent:a", "person:p1", delegated=False), (behind, "person:p1")),
                (self.record("agent:a", "person:p1", trust="local"), (frozenset(), None)),
                (self.record("agent:a", "person:p1", origin="implicit"), (frozenset(), None)),
                (dict(self.record("agent:a", "person:p1"), owners={"agent:a": "team:desk"}),
                 (behind, None)),
                (dict(self.record("agent:a", "team:desk"), chain=["agent:a"]), (frozenset(), None)),
                (dict(self.record("agent:a", "person:p1"), chain=["person:p2", "agent:a"]),
                 (frozenset(["person:p1", "person:p2"]), None)),
                (dict(actor="agent:a", chain=["person:p1", "agent:relay", "agent:a"], kind="ai",
                      owners={"agent:relay": "team:desk", "agent:a": "person:p1"},
                      identity_trust="credential", origin="record"), (behind, None)),
                (dict(actor="agent:a", chain=["agent:b", "agent:a"], kind="ai",
                      owners={"agent:b": "person:p2", "agent:a": "team:desk"},
                      identity_trust="credential", origin="record"), (frozenset(["person:p2"]), None))):
            with self.subTest(author=author):
                self.assertEqual(explain.recorded(author, "agent:a", "ai"), expected)
        person = self.record("person:p1", "person:p1")
        self.assertEqual(explain.recorded(person, "person:p1", "human"), (behind, "person:p1"))
        with self.assertRaisesRegex(explain.Hold, "^unverifiable_claim$"):
            explain.recorded(person, "agent:a", "ai")
        agent = self.record("agent:a", "person:p1")
        # A record that is not one actor of the policy's kind with the owners of its own chain
        # is no evidence for anyone, whoever it names.
        for broken, actor in (
                (dict(person, chain=[]), "person:p1"), (dict(person, chain=["person:p2"]), "person:p1"),
                (dict(person, owners=[]), "person:p1"), (dict(person, kind="ai"), "person:p1"),
                (dict(person, owners={"agent:a": "person:p2"}), "person:p1"),
                (dict(agent, kind="human"), "agent:a"), (dict(agent, owners={}), "agent:a"),
                (dict(agent, owners={"agent:a": 1}), "agent:a"),
                (dict(agent, owners={"agent:a": "person:p1", "agent:b": "person:p2"}), "agent:a"),
                (dict(agent, chain=["person:p1", "person:p2", "agent:a"]), "agent:a"),
                (dict(agent, chain=["someone", "agent:a"]), "agent:a")):
            with self.subTest(broken=broken), \
                    self.assertRaisesRegex(explain.Hold, "^unverifiable_evidence$"):
                explain.recorded(broken, actor, "human" if actor == "person:p1" else "ai")

    def test_every_line_of_a_participant_counts(self):
        policy, case, owners = next(
            world for world in self.worlds()
            if len(set(world[2].values())) == 3 and world[1]["reviewer"] == "agent:r"
            and not world[0]["classes"]["draft"]["human_only"]
            and world[0]["principals"]["agent:r"]["roles"])
        route = route_case(policy, case, directory(policy))
        self.assertEqual(route["status"], "eligible")
        mine, theirs = owners["agent:r"], owners["agent:a"]
        author = self.record("agent:r", mine)
        plain = explain.recorded(self.record("agent:b", owners["agent:b"]), "agent:b", "ai")
        for records, reason, found in (
                ([self.record("agent:a", theirs)] * 2, "separate_owners", counts(separate=2)),
                ([self.record("agent:a", theirs), self.record("agent:a", mine)], "common_owner",
                 counts(same_owner=1, separate=1)),
                ([self.record("agent:a", mine), self.record("agent:a", theirs)], "common_owner",
                 counts(same_owner=1, separate=1)),
                ([self.record("agent:a", theirs), self.record("agent:a", theirs, trust="local")],
                 "missing_identity_evidence", counts(separate=1, unverified=1)),
                ([self.record("agent:a", theirs, trust="local"), self.record("agent:a", theirs)],
                 "missing_identity_evidence", counts(separate=1, unverified=1)),
                ([self.record("agent:a", mine, trust="local"), self.record("agent:a", theirs)],
                 "missing_identity_evidence", counts(separate=1, unverified=1)),
                ([self.record("agent:a", theirs, origin="implicit"), self.record("agent:a", mine)],
                 "common_owner", counts(same_owner=1, separate=1))):
            lines = {"agent:a": [explain.recorded(record, "agent:a", "ai") for record in records],
                     "agent:b": [plain]}
            with self.subTest(records=records):
                result = explain.conclude(policy, route, author, lines)
                self.assertEqual((result["reason"], result["participants"]), (reason, found))

    def test_local_or_incomplete_status_stops_before_any_read(self):
        policy, case = fixture("policy.json"), fixture("cedar.json")
        server = dict(chain=["agent:reader"], principal="ferries", agent="reader",
                      identity_trust="credential", vaults=["org"])
        author = dict(chain=["agent:reader"], actor="agent:reader", kind="ai",
                      identity_trust="credential", owners={"agent:reader": "person:dee"})
        longer = ["person:dee", "agent:relay", "agent:reader"]
        token = "exg_" + "0" * 12 + "_" + "0" * 64
        for change, by, reason in [
                ({"identity_trust": "local"}, {"identity_trust": "local"}, "unverified_caller"),
                ({"cut": True}, {}, "unavailable"),
                ({"vaults": ["person/dee"]}, {}, "unavailable"),
                ({}, {"owners": {"agent:reader": "team:desk"}}, "unverified_owner"),
                ({"chain": longer}, {"chain": longer}, "unverified_owner"),
                ({}, {"owners": {}}, "unverified_owner")]:
            with self.subTest(change=change, by=by), patch.object(explain, "Client") as client, \
                    patch.dict(os.environ, {"EXOGRAPH_TOKEN": token}):
                client.return_value.tool.return_value = dict(server=dict(server, **change),
                                                            author=dict(author, **by))
                with self.assertRaisesRegex(explain.Hold, f"^{reason}$"):
                    explain.explain(policy, case, {key: "note.md" for key in case["claims"]}, 1, "ferries")
                called = [call.args[0] for call in client.return_value.tool.call_args_list]
                self.assertEqual(called, ["status"])


if __name__ == "__main__":
    unittest.main()
