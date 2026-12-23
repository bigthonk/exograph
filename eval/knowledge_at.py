"""Which Harbor limit applied on 20 February, using only records available by then?

Run from the repository root with python3 eval/knowledge_at.py --binary target/debug/exograph.
See docs/decisions/2026-12-23-knowledge-at-time.md. No model, network or real vault.
"""

import argparse
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
import shutil
import tempfile
import threading
import unittest

import mcp
from time_axes import expected
from time_axes import run as axes


BINARY = "target/debug/exograph"
CASE = axes.load()
ROOT = Path(axes.HERE) / "root"
FIRST = CASE["lines"]["first"]["line_id"]
LATE = CASE["lines"]["late"]["line_id"]
COURIER = CASE["lines"]["unstamped"]["line_id"]
WITHDRAWAL = "3d7a6deb4883"
WITHDRAW = (
    "- [supersedes] @effective:2026-02-18 Withdraw [[Harbor refunds#^c850201323f6]] "
    "without replacement #stated (by:alice 2026-03-15) (unsourced - owner fiat, postmortem) (2026-03-15)"
)
LINES = {expected.line_id(line): line for line in
         axes.note_lines(ROOT, CASE) + [CASE["correction"]["line"], WITHDRAW]}

# Stipulated recording evidence for this exercise only. The files have no write log.
CORRECTED = {FIRST: "2026-02-02T09:00:00Z", LATE: "2026-03-10T12:00:00Z"}
RETRACTED = {**CORRECTED, WITHDRAWAL: "2026-03-15T10:00:00Z"}
FEB = "2026-02-20"


def utc_second(text):
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    instant = datetime.strptime(text, fmt)
    if instant.strftime(fmt) != text:
        raise ValueError(text)
    return instant


def answer(recorded, day, through, *, readable=True):
    """One complete Harbor topic, including its reviews, at a UTC day or whole second."""
    if not readable:
        return "not_found"
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError(day)
    cutoff = utc_second(through + "T23:59:59Z" if len(through) == 10 else through)

    # Cut the history first. Today's derived ends and pointers would leak later writes.
    lines = []
    for i, at in recorded.items():
        try:
            written = utc_second(at)
        except (TypeError, ValueError):
            return "unknown"
        if written <= cutoff:
            lines.append(LINES[i])
    roles = expected.roles(lines)
    return {i: (r["to"], r["superseded_by"]) for i, r in roles.items()
            if i != WITHDRAWAL and r["from"] and r["from"] <= day and (not r["to"] or day < r["to"])}


class Knowledge(unittest.TestCase):
    def test_same_day_different_evidence(self):
        # Each answer maps claim id to (exclusive end, superseder ids).
        original = {FIRST: (None, [])}
        self.assertEqual(answer({FIRST: CORRECTED[FIRST]}, FEB, FEB), original)
        self.assertEqual(answer(CORRECTED, FEB, FEB), original)
        self.assertEqual(answer(CORRECTED, FEB, "2026-03-10T11:59:59Z"), original)
        self.assertEqual(answer(CORRECTED, FEB, "2026-03-10T12:00:00Z"), {LATE: (None, [])})
        self.assertEqual(answer(CORRECTED, FEB, "2026-03-10"), {LATE: (None, [])})

    def test_only_full_days_or_utc_seconds(self):
        last_second = {**CORRECTED, LATE: "2026-03-10T23:59:59Z"}
        midnight = {**CORRECTED, LATE: "2026-03-10T00:00:00Z"}
        self.assertEqual(answer(last_second, FEB, "2026-03-10"), {LATE: (None, [])})
        self.assertEqual(answer(midnight, FEB, "2026-03-09"), {FIRST: (None, [])})
        for cutoff in ("2026", "2026-03", "2026-03-10T11:59:59", "2026-03-10T11:59:59.9Z"):
            with self.assertRaises(ValueError):
                answer(CORRECTED, FEB, cutoff)

    def test_validity_changes_at_the_effective_day(self):
        self.assertEqual(answer(CORRECTED, "2026-02-15", "2026-03-10"),
                         {FIRST: ("2026-02-16", [LATE])})
        self.assertEqual(answer(CORRECTED, "2026-02-16", "2026-03-10"), {LATE: (None, [])})

    def test_looking_ahead_does_not_advance_the_cutoff(self):
        self.assertEqual(answer(CORRECTED, "2026-03-10", FEB), {FIRST: (None, [])})

    def test_withdrawal_never_restores_the_old_limit(self):
        self.assertEqual(answer(RETRACTED, FEB, FEB), {FIRST: (None, [])})
        self.assertEqual(answer(RETRACTED, FEB, "2026-03-14"), {LATE: (None, [])})
        self.assertEqual(answer(RETRACTED, "2026-02-17", "2026-03-15"),
                         {LATE: ("2026-02-18", [WITHDRAWAL])})
        self.assertEqual(answer(RETRACTED, "2026-02-18", "2026-03-15"), {})
        self.assertEqual(answer(RETRACTED, FEB, "2026-03-15"), {})

    def test_missing_evidence_and_current_reach(self):
        self.assertEqual(answer({COURIER: None}, FEB, FEB), "unknown")
        self.assertEqual(answer({FIRST: None}, FEB, FEB), "unknown")
        self.assertEqual(answer({FIRST: "2026-02-02"}, FEB, FEB), "unknown")
        self.assertEqual(answer({FIRST: CORRECTED[FIRST], LATE: None}, FEB, FEB), "unknown")
        self.assertEqual(answer({**CORRECTED, WITHDRAWAL: None}, FEB, "2026-03-15"), "unknown")
        self.assertEqual(answer(CORRECTED, FEB, FEB, readable=False), "not_found")
        self.assertEqual(answer({COURIER: None}, FEB, FEB, readable=False), "not_found")


class CurrentTools(unittest.TestCase):
    def search(self, server, want, query="refund limit", readable=True, **bounds):
        args = dict(scope=["notes"], mode="literal", vault=[CASE["vault"]], query=query, **bounds)
        ok, body, _ = server.call("search", args)
        self.assertTrue(ok, body)
        self.assertEqual(body["vaults"], [CASE["vault"]] if readable else [])
        self.assertFalse(body["more"])
        self.assertFalse({"partial", "skipped", "cut", "unindexed", "match"}.intersection(body))
        got = []
        for hit in body["hits"]:
            self.assertFalse(hit.get("cut"))
            self.assertEqual(hit["loc"]["note"], CASE["note"])
            got.append((hit["loc"]["line_id"], [by["line_id"] for by in hit.get("superseded_by", [])]))
        self.assertCountEqual(got, want)

    @contextmanager
    def session(self, root):
        server = mcp.Server(BINARY, root, CASE["caller"], check_shapes=True)
        timer = threading.Timer(120, server.proc.kill)
        timer.start()
        try:
            server.handshake()
            yield server
        finally:
            code = server.close()
            server.proc.stdout.close()
            timer.cancel()
        self.assertEqual(code, 0)
        self.assertEqual(server.violations, [])

    def test_after_correction(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "root"
            shutil.copytree(ROOT, root)
            config = root / "exograph.toml"
            with config.open("a") as people:
                people.write('\n[people.bea]\nteams = ["harbor"]\n')
            axes.correct_file(root, CASE)
            axes.sync(BINARY, root)
            note_target = {"note": CASE["note"], "vault": CASE["vault"]}
            with self.session(root) as server:
                self.search(server, [(LATE, [])], as_of=FEB)
                self.search(server, [(FIRST, [LATE]), (LATE, [])], until=FEB)
                self.search(server, [(FIRST, [LATE])], as_of="2026-02-15")
                self.search(server, [(COURIER, [])], query="courier", as_of=FEB)
                ok, body, _ = server.call("read", dict(note_target, as_of=FEB))
                self.assertFalse(ok)
                self.assertEqual((body["error"]["code"], body["error"]["field"]),
                                 ("invalid_argument", "as_of"))

            with open(axes.note_path(root, CASE), "a", encoding="utf-8") as note:
                print(WITHDRAW, file=note)
            axes.sync(BINARY, root)
            with self.session(root) as server:
                self.search(server, [(LATE, [WITHDRAWAL])], as_of="2026-02-17")
                self.search(server, [], query="Withdraw", as_of="2026-02-17")
                self.search(server, [], as_of="2026-02-18")
                self.search(server, [(WITHDRAWAL, [])], query="Withdraw", as_of="2026-02-18")
                self.search(server, [], as_of=FEB)
                self.search(server, [(WITHDRAWAL, [])], query="Withdraw", as_of=FEB)

            # Keep the same files and caller. Only Alice's team membership changes.
            config.write_text(config.read_text().replace('teams = ["harbor"]', "teams = []", 1))
            with self.session(root) as server:
                self.search(server, [], readable=False, as_of="2026-02-17")
                ok, body, _ = server.call("read", note_target)
                self.assertFalse(ok)
                self.assertEqual(body["error"]["code"], "not_found")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=BINARY)
    BINARY = parser.parse_args().binary
    unittest.main(argv=[__file__], verbosity=2)
