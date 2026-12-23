"""Check the synthetic handoff and its scoring without starting a server."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import run
from scenario import callers, organisation, writes, visible


class Turnover(unittest.TestCase):
    def setUp(self):
        self.before, self.handoff, self.assigned = map(organisation, run.STAGES)
        self.notes = [note for stage in run.STAGES for note in writes(stage)]

    def test_seven_agents_and_a_new_reader(self):
        self.assertEqual(len(self.before["agents"]), 7)
        for agent in self.before["agents"]:
            self.assertIn((agent,), callers())
            self.assertIn("agent/" + agent, {n.vault for n in writes("before")})
        self.assertNotIn("decision.md", visible(self.before, ("bob",), writes("before")))
        self.assertIn("decision.md", visible(self.handoff, ("bob",), writes("before")))
        self.assertNotIn("decision.md", visible(self.handoff, ("ivy",), writes("before")))

    def test_ownership_then_and_now(self):
        records = {n.path: n.author for n in self.notes}
        decision = records["decision.md"]
        self.assertEqual(decision["actor"], "agent:scout")
        self.assertEqual(decision["chain"], ["person:alice", "agent:relay", "agent:scout"])
        self.assertEqual(decision["owners"], {"agent:relay": "team:platform",
                                              "agent:scout": "person:alice"})
        self.assertEqual(records["handoff-scout.md"]["owners"], {"agent:scout": "team:platform"})
        self.assertEqual(records["assigned-scout.md"]["owners"], {"agent:scout": "person:bob"})

    def test_sealed_work_and_lost_delegation(self):
        work = list(writes("before"))
        for chain in callers():
            self.assertNotIn("before-draft.md", visible(self.handoff, chain, work))
        self.assertIn("before-draft.md", visible(self.assigned, ("bob",), work))
        self.assertNotIn("before-alice.md", visible(self.assigned, ("bob",), work))
        delegate = ("cara", "relay", "scout")
        self.assertIn("decision.md", visible(self.handoff, delegate, work))
        self.assertFalse(visible(self.assigned, delegate, work))

    def test_suspension_hides_private_work_only(self):
        notes = visible(self.handoff, ("bob",), writes("before"))
        self.assertEqual(notes["release.md"].author["owners"], {"agent:draft": "person:alice"})
        private = next(n for n in self.notes if n.path == "before-draft.md")
        server = Mock()
        missing = False, {"error": {"code": "not_found", "message": "no note"}}, 0
        server.call.return_value = missing
        run.read(server, private, set())
        for ok, body in [(True, {}), (False, {"error": {"code": "refused"}})]:
            server.call.return_value = ok, body, 0
            with self.assertRaises(AssertionError):
                run.read(server, private, set())
        leak = False, {"error": {"code": "not_found", "message": "agent/draft is sealed"}}, 0
        server.call.side_effect = [leak, missing]
        with self.assertRaisesRegex(AssertionError, "hidden vault"):
            run.read(server, private, set())

    def test_unqualified_decision_cannot_leak(self):
        decision = next(n for n in self.notes if n.path == "decision.md")
        server = Mock()
        server.call.side_effect = [(False, {}, 0), (True, {}, 0)]
        with self.assertRaisesRegex(AssertionError, "unqualified decision"):
            run.read(server, decision, set())
        leak = False, {"error": {"code": "not_found", "message": "outside team/platform"}}, 0
        missing = False, {"error": {"code": "not_found", "message": "no note"}}, 0
        server.call.side_effect = [missing, leak, missing]
        with self.assertRaisesRegex(AssertionError, "hidden note"):
            run.read(server, decision, set())
        server.call.side_effect = [(True, {"vaults": ["team/platform"]}, 0),
                                   (True, {"vaults": ["agent/draft", "team/platform"]}, 0)]
        with self.assertRaisesRegex(AssertionError, "unqualified decision response"):
            run.read(server, decision, {"team/platform"})

    def test_rebuild_compares_the_actual_refusal(self):
        chain = ("cara", "relay", "scout")
        reason = "agent:scout may not act for person:cara"
        with patch.object(run, "callers", return_value=[chain]), patch("subprocess.run") as serve:
            serve.return_value = Mock(returncode=1, stdout="", stderr=reason + ": owned by person:bob")
            first = run.inspect(None, None, self.assigned, [])
            serve.return_value.stderr = reason + ": owned by team:platform"
            with self.assertRaisesRegex(AssertionError, "answers changed"):
                run.inspect(None, None, self.assigned, [], first)

    def test_read_only_write_cannot_land(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Mock()
            server.call.return_value = False, {"error": {"code": "refused"}}, 0
            root = Path(tmp)
            run.check_refused_write(server, root, "agent/scout")
            wrong = root / "vaults/person/bob/refused.md"
            wrong.parent.mkdir(parents=True)
            wrong.touch()
            with self.assertRaisesRegex(AssertionError, "refused file"):
                run.check_refused_write(server, root, "agent/scout")

    def test_delegated_default_checked_on_disk(self):
        note = next(n for n in self.notes if n.path == "before-alice-relay-scout.md")
        self.assertEqual(note.vault, "person/alice")
        with tempfile.TemporaryDirectory() as tmp, patch.object(run, "session") as session:
            server = session.return_value.__enter__.return_value
            result = {"author": note.author, "vault": note.vault, "note": note.path,
                      "checksum": "sha256:" + "0" * 64, "write_id": "0123456789ab.1",
                      "written": [{"line": 12, "line_id": "0123456789ab"}]}
            server.call.return_value = True, result, 0
            wrong = Path(tmp) / "vaults/agent/scout" / note.path
            wrong.parent.mkdir(parents=True)
            wrong.touch()
            with self.assertRaisesRegex(AssertionError, "destination"):
                run.write(None, Path(tmp), note)
            self.assertNotIn("vault", server.call.call_args.args[1])

    def test_wrong_owner_or_acting_for_fails(self):
        note = next(n for n in self.notes if n.path == "decision.md")
        owners = {**note.author["owners"], "agent:scout": "person:bob"}
        for change in ({"actor": "agent:relay"}, {"owners": {"agent:scout": "person:alice"}},
                       {"owners": owners},
                       {"chain": ["person:bob", "agent:relay", "agent:scout"]}):
            with self.assertRaises(AssertionError):
                run.check_author(note, dict(note.author, **change))


if __name__ == "__main__":
    unittest.main()
