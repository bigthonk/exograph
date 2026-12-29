"""Which of Alice's shared requests still need attention after she leaves?"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from departure_test import BINARY, NOTE, OUTSIDER, TEAM, WorkNote
import inventory
import run


def cite(ident, note=NOTE, vault=TEAM):
    return f"{vault}/{note}#^{ident}"


class Inventory(WorkNote):
    def setUp(self):
        super().setUp()
        self.configure("3-alice-left.toml")

    def append(self, note, kind, text, vault=TEAM):
        with run.Session(BINARY, self.root, run.BOB) as session:
            ok, body = run.write(session, run.BOB, vault, note, text, kind)
            self.assertTrue(ok, body)
            return body["written"][0]["line_id"]

    def scan(self, *args, caller=run.BOB, code=0, vault=TEAM):
        cmd = [sys.executable, str(Path(run.HERE) / "inventory.py"), "--binary", BINARY,
               "--root", self.root, "--as", caller, "--departing", run.ALICE,
               "--vault", vault, *args]
        before = run.on_disk(self.root)
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=70)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(run.on_disk(self.root), before)
        if code == 2:
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_page_two_repeated_reference_and_cross_note_closure(self):
        other = "notes/decisions.md"
        release = "notes/yearly.md"
        request = self.append(release, "approval-request", "Owner person:alice Annual release")
        self.append(other, "supersedes", f"Closed [[Work#^{self.request}]]")
        self.append(other, "supersedes", f"Answered [[Work#^{self.question}]]")
        self.append(other, "question", f"Owner person:bob Check [[Yearly#^{request}]]")
        # Three hits in Decisions and three in Work. Only page two finds Yearly.
        with run.Session(BINARY, self.root, run.BOB) as session:
            query = dict(query=".", mode="regex", scope=["notes"], vault=[TEAM],
                         kind=["question", "approval-request", "supersedes"], limit=6)
            first = session.must("search", **query)
            second = session.must("search", **query, cursor=first["cursor"])
            self.assertEqual([h["loc"]["line_id"] for h in second["hits"]], [request])
        expected = {"status": "complete", "items": [
            dict(kind="approval-request", work=cite(request, release), owner=run.ALICE, status="pending")
        ]}
        self.assertEqual(self.scan("--page-size", "6"), expected)
        self.assertEqual(self.scan("--page-size", "6", "--max-pages", "1", code=1),
                         {"status": "incomplete"})
        for vault in (TEAM, "team/absent"):
            self.assertEqual(self.scan(caller=OUTSIDER, vault=vault, code=1), {"status": "unavailable"})
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.scan("--page-size", "1"), expected)
        self.add(run.BOB, "supersedes", f"Closed [[Yearly#^{request}]]")
        self.assertEqual(self.scan(), {"status": "complete", "items": []})
        self.assertEqual(self.scan("--allow", run.BOB + "=" + cite(request, release), code=1),
                         {"status": "incomplete"})

    def test_missing_owner_is_not_a_negative_result(self):
        self.append("notes/other.md", "question", "Ask person:alice before Friday")
        self.assertEqual(self.scan(code=1), {"status": "incomplete"})

    def test_competing_claims_stay_visible_even_with_consent(self):
        with (self.root / "exograph.toml").open("a") as config:
            config.write('\n[people.cara]\nteams = ["platform"]\n')
        ref = cite(self.request)
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + first)
        second = self.add("person:cara", "assignment", "Take " + self.request)
        bob = ["--allow", run.BOB + "=" + ref]
        self.assertEqual(self.scan(*bob)["items"][-1]["status"], "unverified")
        items = self.scan(*bob, "--allow", "person:cara=" + ref)["items"]
        self.assertEqual(items[-1], dict(kind="approval-request", status="disputed",
                                         owner=run.ALICE, work=ref,
                                         assignments=[cite(first), cite(second)]))

    def test_replacement_needs_its_own_approval_even_after_a_move(self):
        ref = cite(self.request)
        grant = ["--allow", run.BOB + "=" + ref]
        self.add(run.BOB, "supersedes", f"Answered [[Work#^{self.question}]]")
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + first)
        self.assertEqual(self.scan()["items"][0]["status"], "unverified")
        self.assertEqual(self.scan(*grant)["items"], [])
        self.append("notes/changes.md", "supersedes", f"Withdrawn [[Work#^{first}]]")
        self.assertEqual(self.scan(*grant)["items"][0]["revoked_assignment"], cite(first))
        with patch.object(run, "CLIENT", ("other-client", "1")):
            second = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOT_FOR_BOB, "approval", "Approve " + second)
        self.add(run.BOB, "approval", "Approve " + first + " again")
        pending = dict(kind="approval-request", work=ref, owner=run.ALICE, status="pending",
                       assignment=cite(second), assignee=run.BOB)
        self.assertEqual(self.scan(*grant)["items"], [pending])
        approved = self.add(run.BOB, "approval", "Approve " + second)
        self.assertEqual(self.scan(*grant)["items"], [])
        self.append("notes/changes.md", "supersedes", f"Withdrawn [[Work#^{approved}]]")
        moved = "notes/moved.md"
        vault = self.root / "vaults" / TEAM
        (vault / NOTE).rename(vault / moved)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.scan(*grant, code=1), {"status": "incomplete"})
        new = cite(self.request, moved)
        expected = dict(pending, work=new, assignment=cite(second, moved),
                        status="revoked", revoked_approval=cite(approved, moved))
        self.assertEqual(self.scan("--allow", run.BOB + "=" + new)["items"], [expected])

    def test_same_line_id_in_distinct_teams_does_not_share_authority(self):
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('teams = ["platform"]',
                                                     'teams = ["platform", "audit"]', 1))
        audit = "team/audit"
        self.assertEqual(self.scan(vault=audit), {"status": "complete", "items": []})
        text = "Owner person:alice Which route?"
        ident = self.add(run.BOB, "question", text)
        self.assertEqual(self.add(run.BOB, "question", text, audit), ident)
        for team in (TEAM, audit):
            self.add(run.BOB, "assignment", "Take " + ident, team)
        grant = ["--allow", run.BOB + "=" + cite(ident)]
        self.assertEqual(len(self.scan(*grant)["items"]), 2)
        items = self.scan(*grant, "--vault", audit)["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0], dict(work=cite(ident, vault=audit), owner=run.ALICE,
                                        kind="question", status="unverified"))
        self.assertEqual(self.scan("--vault", "team/absent", code=1), {"status": "unavailable"})

    def test_explicit_scope_and_limits(self):
        for vault in ("team/*", "person/bob", "org", "team/../person"):
            self.scan(vault=vault, code=2)
        for args in (["--max-pages", "0"], ["--page-size", "201"], ["--vault", TEAM],
                     ["--allow", run.BOB + "=" + self.request],
                     ["--allow", run.ALICE + "=" + cite(self.request)]):
            self.scan(*args, code=2)

    def test_incomplete_evidence_never_produces_zero(self):
        def scan(session):
            return inventory.inventory(session, [TEAM], run.BOB, run.ALICE, {}, 50, 3)

        with run.Session(BINARY, self.root, run.BOB) as live:
            session = Mock(wraps=live)
            self.assertEqual(len(scan(session)["items"]), 2)
            _, search, read = session.must.call_args_list
            self.assertEqual(search.kwargs["scope"], ["notes"])
            self.assertEqual(search.kwargs["vault"], [TEAM])
            self.assertEqual(read.kwargs["vault"], TEAM)
            self.assertEqual(read.kwargs["note"], NOTE)
            me = live.must("status")
            page = live.must("search", **search.kwargs)
            note = live.must("read", **read.kwargs)
        session = Mock()
        for damage in (dict(unindexed={"notes": True}), dict(partial=[dict(vault=TEAM, note=NOTE)]),
                       dict(cut=True), dict(vaults=[]), dict(more=True), dict(hits=page["hits"][1:])):
            session.must.side_effect = [me, dict(page, **damage), note]
            self.assertEqual(scan(session), {"status": "incomplete"})
        for reply in (dict(note, truncated=True), dict(note, lines=note["lines"][:-1]),
                      dict(note, text=""), RuntimeError("unavailable")):
            session.must.side_effect = [me, page, reply]
            self.assertEqual(scan(session), {"status": "incomplete"})
        session.must.side_effect = [me, dict(page, hits=page["hits"][:1], more=True, cursor="again"),
                                    dict(page, hits=page["hits"][1:], more=True, cursor="again")]
        self.assertEqual(scan(session), {"status": "incomplete"})
        with patch.object(inventory, "MAX_NOTES", 0):
            session.must.side_effect = [me, page]
            self.assertEqual(scan(session), {"status": "incomplete"})
        session.must.side_effect = [dict(me, server=dict(me["server"], chain=[OUTSIDER]))]
        self.assertEqual(scan(session), {"status": "unavailable"})
        me["vault"]["skipped"]["oversize"] = 1
        session.must.side_effect = [me]
        self.assertEqual(scan(session), {"status": "incomplete"})


if __name__ == "__main__":
    unittest.main()
