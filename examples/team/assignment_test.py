"""Who took this work, and did that person approve this assignment?"""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import assignment
from departure_test import BINARY, NOTE, OUTSIDER, TEAM, WorkNote
import run

CARA = "person:cara"


def cite(ident):
    return f"{TEAM}/{NOTE}#^{ident}"


class Assignment(WorkNote):
    def setUp(self):
        super().setUp()
        self.configure("3-alice-left.toml")
        with (self.root / "exograph.toml").open("a") as config:
            config.write('\n[people.cara]\nteams = ["platform"]\n')
            config.write('\n[agents.relay]\nowner = "team:platform"\nteams = ["platform"]\n'
                         'ceiling = ["org"]\n')
        self.original = dict(owner=run.ALICE, work=cite(self.request))

    def lookup(self, *allowed, work=None, caller=run.BOT_FOR_BOB, note=NOTE, code=0):
        work = work or self.request
        cmd = [sys.executable, str(Path(run.HERE) / "assignment.py"), "--binary", BINARY,
               "--root", self.root, *run.flags(caller), "--vault", TEAM, "--note", note,
               "--work", work]
        for person in allowed:
            cmd.extend(["--allow", person + "=" + work])
        before = run.on_disk(self.root)
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=70)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, "")
        self.assertEqual(run.on_disk(self.root), before)
        return json.loads(result.stdout)

    def withdraw(self, who, ident):
        self.add(who, "supersedes", "Withdrawn [[Work#^" + ident + "]]")

    def test_returning_assistant_after_overlap_replacement_and_withdrawal(self):
        self.assertEqual(self.lookup(run.BOB, caller=run.BOB), dict(self.original, status="pending"))
        self.add(run.BOT_FOR_BOB, "assignment", "Take " + self.request)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="pending"))
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.assertEqual(self.lookup(run.BOB, work=first, code=1), {"status": "missing"})
        consent = self.add(run.BOB, "approval", "Approve " + first)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="accepted",
                         assignee=run.BOB, assignment=cite(first), approval=cite(consent)))
        second = self.add(CARA, "assignment", "Take " + self.request)
        self.assertEqual(self.lookup(run.BOB, CARA), dict(self.original, status="disputed",
                         assignments=[cite(first), cite(second)]))
        self.assertEqual(self.lookup(run.BOB, code=1), {"status": "incomplete"})
        self.withdraw(run.BOB, first)
        self.add(run.BOB, "approval", "Approve " + second)
        self.add(CARA + " > " + run.BOT, "approval", "Approve " + second)
        self.add(CARA, "approval", "Approve " + second + " if ready")
        replacement = dict(self.original, assignee=CARA, assignment=cite(second))
        self.assertEqual(self.lookup(CARA), dict(replacement, status="pending"))
        approval = self.add(CARA, "approval", "Approve " + second)
        expected = dict(replacement, status="accepted", approval=cite(approval))
        self.assertEqual(self.lookup(CARA), expected)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.lookup(CARA), expected)
        self.withdraw(CARA, approval)
        self.assertEqual(self.lookup(CARA), dict(replacement, status="revoked",
                                                revoked_approval=cite(approval)))
        self.withdraw(CARA, second)
        self.assertEqual(self.lookup(CARA), dict(self.original, status="revoked",
                                                revoked_assignment=cite(second)))

    def test_same_person_needs_new_consent_for_each_assignment_and_work_id(self):
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + first)
        self.withdraw(run.BOB, first)
        with patch.object(run, "CLIENT", ("other-client", "1")):
            second = self.add(run.BOB, "assignment", "Take " + self.request)
        other = self.add(run.BOB, "approval-request", "Owner person:alice Another build")
        take = self.add(run.BOB, "assignment", "Take " + other)
        self.add(run.BOB, "approval", "Approve " + take)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="pending",
                         assignee=run.BOB, assignment=cite(second)))
        self.withdraw(run.BOB, self.request)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="revoked",
                                                    revoked_work=cite(self.request)))

    def test_expired_transfer_and_question(self):
        expired = self.add(run.BOB, "assignment", "Take " + self.question,
                           unsourced="team review", effective_from="2001-01-01",
                           effective_to="2001-01-02")
        original = dict(owner=run.ALICE, work=cite(self.question))
        self.assertEqual(self.lookup(CARA, work=self.question, code=1), {"status": "incomplete"})
        self.assertEqual(self.lookup(run.BOB, work=self.question), dict(original,
                         status="revoked", revoked_assignment=cite(expired)))
        current = self.add(CARA, "assignment", "Take " + self.question)
        self.assertEqual(self.lookup(CARA, work=self.question), dict(original,
                         status="accepted", assignee=CARA, assignment=cite(current)))

    def test_withdrawal_of_the_latest_consent_does_not_restore_old_consent(self):
        take = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + take)
        with patch.object(run, "CLIENT", ("other-client", "1")):
            latest = self.add(run.BOB, "approval", "Approve " + take)
        self.withdraw(run.BOB, latest)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="revoked",
                         assignee=run.BOB, assignment=cite(take), revoked_approval=cite(latest)))

    def test_withdrawal_before_the_explicit_end(self):
        window = dict(unsourced="team review", effective_from="2001-01-01",
                      effective_to="2099-01-01")
        work = self.add(run.BOB, "approval-request", "Owner person:alice Next release", **window)
        take = self.add(CARA, "assignment", "Take " + work, **window)
        consent = self.add(CARA, "approval", "Approve " + take, **window)
        self.add(CARA, "supersedes", "Scheduled [[Work#^" + consent + "]]",
                 unsourced="team review", effective_from="2098-01-01")
        original = dict(owner=run.ALICE, work=cite(work))
        current = dict(original, assignee=CARA, assignment=cite(take))
        self.assertEqual(self.lookup(CARA, work=work), dict(current, status="accepted",
                         approval=cite(consent)))
        self.withdraw(CARA, consent)
        self.assertEqual(self.lookup(CARA, work=work), dict(current, status="revoked",
                         revoked_approval=cite(consent)))
        self.withdraw(CARA, take)
        self.assertEqual(self.lookup(CARA, work=work), dict(original, status="revoked",
                         revoked_assignment=cite(take)))
        self.withdraw(run.BOB, work)
        self.assertEqual(self.lookup(CARA, work=work), dict(original, status="revoked",
                         revoked_work=cite(work)))

    def test_missing_work_or_policy_and_unauthorised_reader(self):
        self.assertEqual(self.lookup(code=1), {"status": "incomplete"})
        self.assertEqual(self.lookup(run.ALICE, code=1), {"status": "incomplete"})
        self.assertEqual(self.lookup(run.BOB, work="0123456789ab", code=1), {"status": "missing"})
        for note in (NOTE, "notes/absent.md"):
            self.assertEqual(self.lookup(run.BOB, caller=OUTSIDER, note=note, code=1),
                             {"status": "unavailable"})
        # Dropping an earlier identity would bypass Relay's narrower ceiling.
        chain = run.BOB + " > agent:relay > " + run.BOT
        with run.Session(BINARY, self.root, chain) as live:
            self.assertNotIn(TEAM, live.must("status")["server"]["vaults"])
        self.assertEqual(self.lookup(run.BOB, caller=chain, code=1), {"status": "unavailable"})

    def test_authority_is_for_this_work_only(self):
        cmd = [sys.executable, str(Path(run.HERE) / "assignment.py"), "--binary", BINARY,
               "--root", self.root, "--as", run.BOB, "--vault", TEAM, "--note", NOTE,
               "--work", self.request]
        for args in (["--allow", run.BOB + "=" + self.question],
                     ["--allow", run.BOT + "=" + self.request],
                     ["--vault", "person/bob"], ["--note", "../work.md"]):
            result = subprocess.run(cmd + args, text=True, capture_output=True, timeout=70)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    def test_two_live_takes_even_by_one_person_need_resolution(self):
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + first)
        with patch.object(run, "CLIENT", ("other-client", "1")):
            second = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + second)
        self.assertEqual(self.lookup(run.BOB), dict(self.original, status="disputed",
                         assignments=[cite(first), cite(second)]))

    def test_only_one_scoped_read_and_no_claim_on_partial_authority(self):
        take = self.add(run.BOB, "assignment", "Take " + self.request)
        approval = self.add(run.BOB, "approval", "Approve " + take)
        args = dict(vault=TEAM, note=NOTE, verbosity="detailed", max_lines=2000)
        session = Mock()
        with run.Session(BINARY, self.root, run.BOB) as live:
            session.must.return_value = live.must("status")
            body = live.must("read", **args)

        def check(reply, vault=TEAM):
            session.call.return_value = (True, reply)
            return assignment.lookup(session, vault, NOTE, [run.BOB], self.request, {run.BOB})

        self.assertEqual(check(body), dict(self.original, status="accepted",
                         assignee=run.BOB, assignment=cite(take), approval=cite(approval)))
        session.must.assert_called_once_with("status")
        session.call.assert_called_once_with("read", **args)
        session.reset_mock()
        self.assertEqual(check(body, "person/bob"), {"status": "unavailable"})
        session.call.assert_not_called()
        for damage in (lambda b: b.update(truncated=True), lambda b: b["lines"].pop(),
                       lambda b: b["lines"][-2]["author"].update(origin="implicit"),
                       lambda b: b["lines"][-1]["loc"].update(vault="person/bob"),
                       lambda b: b["lines"][-1].pop("valid")):
            reply = deepcopy(body)
            damage(reply)
            self.assertEqual(check(reply), {"status": "incomplete"})


if __name__ == "__main__":
    unittest.main()
