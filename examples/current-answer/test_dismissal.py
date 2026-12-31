"""Exercise the companions with the actual Review writer, including the 0.2.0 form."""

import contextlib
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES.parent / "eval"), *(str(EXAMPLES / name) for name in
                ("resolve-mcp", "ask-mcp", "project-brief"))]
from fixture_root import FIXTURE, id_of
import brief
import investigate
import mcp
import server as resolve
from endorsement import endorsement_in, is_endorsement

BINARY = os.environ.get("EXOGRAPH", EXAMPLES.parent / "rattle/rust/target/debug/exograph")
WHO = ["--as", "person:alice"]
NOTE = dict(vault="org", note="falcon.md")
QUERY = "Falcon ships"


def call(root, caller, tool, **args):
    client = mcp.Server(BINARY, root, caller)
    with client.proc.stdout, contextlib.closing(client):
        client.handshake()
        ok, body, _ = client.call(tool, dict(NOTE, **args))
        if not ok:
            raise AssertionError(body)
        return body


def review(root, action, **more):
    before = call(root, WHO, "read", verbosity="detailed")
    data = dict(NOTE, expected_checksum=before["loc"]["checksum"],
                line_id=before["lines"][0]["loc"]["line_id"], unsourced="review by hand", **more)
    with subprocess.Popen([BINARY, "ui", "--root", root, *WHO, "--port", "0"],
                          stderr=subprocess.PIPE, text=True) as ui:
        try:
            for row in ui.stderr:
                link = re.search(r"(http://\S+/)#token=(\S+)", row)
                if link:
                    request = Request(link[1] + "api/review/" + action, json.dumps(data).encode(),
                                      {"Content-Type": "application/json", "Authorization": "Bearer " + link[2]})
                    with urlopen(request, timeout=10) as response:
                        response.read()
                    return
            raise AssertionError("UI did not start")
        finally:
            ui.terminate()


class Dismissal(unittest.TestCase):
    def test_shared_reviews(self):
        for case in json.loads(Path(__file__).with_name("review_cases.json").read_text()):
            with self.subTest(case=case["name"]):
                target_id = "abcdefabcdef"
                raw = case["raw"].replace("{id}", target_id)
                digest = id_of(raw + " changed" if case.get("badDigest") else raw)
                pointer = dict(type="endorses", target=case["target"], line_id=target_id, resolved=True)
                line = dict(loc=dict(lines=[1, 1], line_id=digest), pointers=[pointer])
                if "extraTarget" in case:
                    line["pointers"].append(dict(pointer, target=case["extraTarget"]))
                self.assertEqual(endorsement_in(dict(text=raw), line), case["result"] == "approved")

    def test_metadata_does_not_hide_a_dismissal(self):
        raw = ("- [endorsed] (unsourced - owner fiat, see [[Notes (old)]]) Dismissed "
               "[[Launch#^abcdefabcdef]] #stated (by:alice 2026-10-02) (2026-10-02)")
        self.assertFalse(is_endorsement(raw, id_of(raw)))
        anchor = raw.replace("[[Notes (old)]]", "code://demo/src/foo(old).rs@0123456789abcdef")
        self.assertFalse(is_endorsement(anchor, id_of(anchor)))

    def test_metadata_inside_the_first_word(self):
        for prefix in ("Dis(by:alice 2026-10-02)missed", "Dis(unsourced - owner fiat, review)missed",
                       "@effective:2026-10-01(unsourced - owner fiat, review) Dismissed"):
            with self.subTest(prefix=prefix):
                raw = f"- [endorsed] {prefix} [[Launch#^abcdefabcdef]] #stated (2026-10-02)"
                self.assertFalse(is_endorsement(raw, id_of(raw)))

    def test_a_date_is_not_a_review(self):
        raw = "- [endorsed] #stated (by:alice 2026-10-02) (unsourced - owner fiat, review) (2026-10-02)"
        self.assertFalse(is_endorsement(raw, id_of(raw)))
        approval = raw.replace("#stated", "[[Launch#^abcdefabcdef]] #stated")
        self.assertTrue(is_endorsement(approval, id_of(approval)))

    def test_only_surviving_approvals_count_in_either_order(self):
        guess = "- [decision] Falcon ships #inferred (by:scout 2026-10-01) (2026-10-01)"
        pointer = f"[[Falcon#^{id_of(guess)}]]"

        def review_line(actor, text, day):
            return f"- [endorsed] {text} {pointer} #stated (by:{actor} {day}) ({day})"

        first, last = "2026-10-02", "2026-10-03"
        dismissal = review_line("alice", "Dismissed", first)
        withdrawn = (f"- [supersedes] Withdrawn [[Falcon#^{id_of(dismissal)}]] "
                     f"#stated (by:alice {last}) ({last})")
        for reviews, expected in [
            ([dismissal, review_line("alice", "Accepted", last)], ["person:alice"]),
            ([review_line("alice", "Accepted", first), review_line("alice", "Dismissed", last)], ["person:alice"]),
            ([dismissal, review_line("bob", "Accepted", last)], ["person:bob"]),
            ([review_line("bob", "Dismissed earlier", first)], []),
            ([review_line("alice", "@effective:2026-10-02 Dismissed", first)], []),
            ([dismissal, withdrawn], []),
            ([review_line("bob", "Accepted", first), dismissal, withdrawn], ["person:bob"]),
        ]:
            with self.subTest(reviews=reviews), tempfile.TemporaryDirectory() as root:
                path = Path(root)
                (path / "exograph.toml").write_bytes((Path(FIXTURE) / "exograph.toml").read_bytes())
                vault = path / "vaults/org"
                vault.mkdir(parents=True)
                (vault / NOTE["note"]).write_text("---\ntitle: Falcon\ntype: project\n---\n## Observations\n"
                                                 + "\n".join([guess, *reviews]) + "\n")
                with resolve.Session(BINARY, root, WHO) as client:
                    answer = resolve.current_answer(client, QUERY, last, settle=0)
                self.assertEqual(answer["state"], "current" if expected else "unknown")
                claim, = answer["current" if expected else "unconfirmed"]
                self.assertEqual([e["actor"] for e in claim["endorsed_by"]], expected)
                if withdrawn in reviews and expected:
                    with self.subTest(query="Falcon"), resolve.Session(BINARY, root, WHO) as client:
                        self.assertEqual(resolve.current_answer(client, "Falcon", last, settle=0)["state"],
                                         "current")
                    with self.subTest(query="Withdrawn"), resolve.Session(BINARY, root, WHO) as client:
                        found = resolve.current_answer(client, "Withdrawn", last, settle=0)
                        self.assertEqual(found["reason"], "leads_only")
                    with self.subTest(reader="brief"), brief.Session(BINARY, root, WHO) as client:
                        result = brief.project_brief(client, NOTE["vault"], last, last)
                        self.assertNotIn("lead", result)
                        hits = brief.Record(client, NOTE["vault"], last, last).pages()
                        for hit in hits:
                            if hit["line"]["loc"]["line_id"] == id_of(dismissal):
                                hit["cut"] = True
                        with patch.object(brief.Record, "pages", return_value=hits):
                            partial = brief.project_brief(client, NOTE["vault"], last, last)
                        self.assertNotIn("lead", partial)
                    with self.subTest(reader="brief mixed targets"):
                        fact = "- [fact] Limit 50 #stated (by:alice 2026-10-01) (2026-10-01)"
                        changed = withdrawn.replace("Withdrawn", f"Limit 35 [[Falcon#^{id_of(fact)}]]")
                        file = vault / NOTE["note"]
                        file.write_text(file.read_text().replace(withdrawn, fact + "\n" + changed))
                        with brief.Session(BINARY, root, WHO) as client:
                            result = brief.project_brief(client, NOTE["vault"], last, last)
                        self.assertEqual(result["lead"]["id"], "falcon.md#^" + id_of(changed))
                if expected and dismissal in reviews and withdrawn not in reviews:
                    with self.subTest(query="Dismissed"), resolve.Session(BINARY, root, WHO) as client:
                        # No word of the decision or of the independent approval matched.
                        self.assertEqual(resolve.current_answer(client, "Dismissed", last, settle=0)["state"],
                                         "unknown")

    def test_review(self):
        for action, approved in [("dismiss", False), ("accept", True)]:
            with self.subTest(action=action), tempfile.TemporaryDirectory() as home:
                root = Path(home) / "root"
                subprocess.run([BINARY, "init", "--root", root, "--name", "alice", "--no-clients"],
                               env=dict(os.environ, HOME=home), check=True, capture_output=True)
                call(root, ["--as", "agent:claude-code", "--for", "person:alice"], "note_append",
                     title="Falcon", observations=[dict(category="decision", provenance="inferred",
                                                       text="Dismissed objections. Falcon ships on Thursday.",
                                                       unsourced="guess")])
                review(root, action)
                note = call(root, WHO, "read", verbosity="detailed")
                if not approved:
                    self.assertIn("- [endorsed] Dismissed [[", note["text"])
                launch = BINARY, root, WHO
                day = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                with self.subTest(reader="resolve"):
                    answer = resolve.resolve(launch, dict(query=QUERY, day=day))["structuredContent"]
                    self.assertEqual(answer["state"], "current" if approved else "unknown")
                with self.subTest(reader="ask"):
                    answer = investigate.investigate(launch, dict(question=QUERY), day, threading.Event())
                    self.assertEqual(answer["status"], "current" if approved else "unsettled")
                with self.subTest(reader="ask evidence"), resolve.Session(*launch) as client:
                    review_line = investigate.Record(note["lines"][1], note["text"].splitlines()[-1])
                    state, _ = investigate.standing(client, review_line, day)
                    self.assertEqual(state, "holds" if approved else "unconfirmed")
                with self.subTest(reader="project-brief"), brief.Session(*launch) as client:
                    record = brief.Record(client, NOTE["vault"], day, day)
                    decision = record.lines[NOTE["note"], note["lines"][0]["loc"]["line_id"]]
                    self.assertEqual(record.now.basis(decision), "human" if approved else "inference")
                    if not approved:
                        review_id = note["lines"][1]["loc"]["line_id"]
                        expanded = brief.project_brief(client, NOTE["vault"], day, day,
                                                       expand=NOTE["note"] + "#^" + review_id)
                        self.assertEqual(expanded["item"]["basis"], "review")
                    if approved:
                        for text in ([], [""], ["- [endorsed] \ufffd"], ["- [endorsed] Accepted"]):
                            with self.subTest(text=text):
                                hits = record.pages()
                                for hit in hits:
                                    if hit["line"]["category"] == "endorsed":
                                        hit["text"] = text
                                with patch.object(brief.Record, "pages", return_value=hits):
                                    partial = brief.Record(client, NOTE["vault"], day, day)
                                self.assertEqual(partial.now.basis(partial.lines[decision.key]), "inference")


if __name__ == "__main__":
    unittest.main()
