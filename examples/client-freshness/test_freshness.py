"""Negative controls based on eval/freshness. No server needed."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
import time
import unittest

from freshness import check

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval/freshness"))
from freshness_test import corrected  # noqa: E402
from decision import Decision, NOTE, SOURCE, SOURCE_PATH, append_args, checksum  # noqa: E402

OLD = checksum(b"earlier")


def cited_timetable():
    """Use the evaluator's correction with source tokens in the actual bytes."""
    data, previous = b"", None
    for i in range(3):
        obs, = append_args(i, previous)["observations"]
        text = (f"[{obs['category']}] {obs['text']} #stated (by:ana 2026-12-01) "
                f"src:[[Dispatch]] @m{i + 1} ({obs['date']})")
        data += f"- {text}\n".encode()
        written = dict(line=i + 1, line_id=sha256(text.encode()).hexdigest()[:12])
        ack = dict(NOTE, checksum=checksum(data), written=[written])
        previous = Decision(data, ack, previous)
    return previous


def fixture(d=None):
    d = d or cited_timetable()
    old, _, new = d.locations
    ack = dict(d.note, written=[dict(line=3, line_id=new["line_id"])])
    lines = [dict(loc=loc, category="decision", sources=[dict(target="Dispatch", resolved=True)],
                  pointers=[]) for loc in d.locations]
    lines[0]["superseded_by"] = [new]
    lines[2].update(category="supersedes", pointers=[
        dict(type="supersedes", line_id=old["line_id"], target="Schedule", resolved=True)])
    read = dict(loc=d.note, text=d.text, lines=lines, truncated=False,
                superseded=[dict(line=1, by=[new])])
    hits = [dict(scope="notes", loc=line["loc"], line=line, text=[quote])
            for line, quote in zip(lines, d.quotes)]
    hits[0]["superseded_by"] = [new]
    source = dict(vault="org", note=SOURCE_PATH, checksum=checksum(SOURCE.encode()))
    edges = [{"kind": "relation", "name": "src", "from": loc, "to": source}
             for loc in d.locations]
    edges.append({"kind": "relation", "name": "supersedes", "from": new, "to": old})
    answers = dict(read=read, search=dict(hits=hits, more=False),
                   links=dict(edges=edges, more=False))
    for tool, body in answers.items():
        body["vaults"] = ["org"]
        assert d.correct(tool, body)
    # Wire replies don't share nested objects.
    return ack, json.loads(json.dumps(answers))


class Freshness(unittest.TestCase):
    def setUp(self):
        self.ack, self.answers = fixture()

    def once(self):
        return check(lambda tool, args: (True, self.answers[tool]), self.ack, attempts=1)

    def test_one_round(self):
        result = self.once()
        self.assertEqual(result["status"], "fresh")
        expected = {tool: [self.ack["checksum"]] for tool in self.answers}
        self.assertEqual(result["observed"], expected)
        self.assertEqual(result["attempts"], 1)
        self.assertGreaterEqual(result["elapsed_ms"], 0)

    def test_one_old_location_poisons_the_round(self):
        for tool, path in [
            ("read", ("loc",)), ("read", ("lines", 0, "loc")),
            ("read", ("superseded", 0, "by", 0)),
            ("search", ("hits", 0, "loc")), ("search", ("hits", 1, "line", "loc")),
            ("search", ("hits", 0, "superseded_by", 0)),
            ("links", ("edges", 0, "from")), ("links", ("edges", -1, "to")),
        ]:
            with self.subTest(tool=tool, path=path):
                loc = self.answers[tool]
                for key in path:
                    loc = loc[key]
                loc["checksum"] = OLD
                result = self.once()
                self.assertEqual(result["status"], "stale")
                self.assertIn(OLD, result["observed"][tool])
                loc["checksum"] = self.ack["checksum"]

    def test_successes_never_accumulate(self):
        calls = []

        def call(tool, args):
            calls.append(tool)
            if tool == "search":
                self.assertEqual(args["scope"], ["notes"])
                self.assertEqual(args["vault"], ["org"])
                self.assertEqual(args["path"], NOTE["note"])
            else:
                self.assertEqual({k: args[k] for k in NOTE}, NOTE)
            body = deepcopy(self.answers[tool])
            # As in eval/freshness, only replies 1, 2 and 6 are current.
            if len(calls) == 3:
                body["edges"][-1]["to"]["checksum"] = OLD
            if len(calls) == 4:
                body["loc"]["checksum"] = OLD
            if len(calls) == 5:
                body["hits"][0]["loc"]["checksum"] = OLD
            return True, body

        self.assertEqual(check(call, self.ack, attempts=2)["status"], "stale")
        self.assertEqual(calls, ["read", "search", "links"] * 2)

    def test_current_checksum_alone_cannot_prove_correction(self):
        for mutate in [
            lambda a: a["read"].pop("superseded"),
            lambda a: a["read"]["lines"][0].pop("superseded_by"),
            lambda a: a["read"].update(text="old"),
            lambda a: a["search"]["hits"][0].pop("superseded_by"),
            lambda a: a["search"]["hits"][-1].update(text=["old"]),
            lambda a: a["search"]["hits"].pop(),
            lambda a: a["links"]["edges"].pop(),
            lambda a: a["links"]["edges"].pop(0),
            lambda a: a["links"]["edges"][0]["to"].update(note="sources/other.md"),
            lambda a: a["links"]["edges"][-1]["to"].update(line_id="0" * 12),
            lambda a: a["links"]["edges"][0]["from"].update(vault="person/other"),
        ]:
            with self.subTest(mutate=mutate):
                _, self.answers = fixture()
                mutate(self.answers)
                self.assertNotEqual(self.once()["status"], "fresh")
        self.ack["written"][0]["line_id"] = "0" * 12
        _, self.answers = fixture()
        self.assertNotEqual(self.once()["status"], "fresh")

    def test_index_invents_citations_missing_from_the_bytes(self):
        self.ack, self.answers = fixture(corrected())
        self.assertEqual(self.once()["status"], "unknown")

    def test_dropped_endorsement_or_contradiction(self):
        for category in ("endorsed", "contradiction"):
            with self.subTest(category=category):
                self.ack, self.answers = fixture()
                read = self.answers["read"]
                hits = self.answers["search"]["hits"]
                edges = self.answers["links"]["edges"]
                # A different review replaces the correction in the fixture.
                # Omit its pointer and edge, retaining the real citation.
                read.pop("superseded")
                read["lines"][0].pop("superseded_by")
                hits[0].pop("superseded_by")
                edges.pop()
                last = read["lines"][-1]
                last.update(category=category, pointers=[])
                read["text"] = read["text"].replace("[supersedes]", f"[{category}]")
                quote = read["text"].splitlines()[-1]
                digest = checksum(read["text"].encode())
                line_id = sha256(quote[2:].encode()).hexdigest()[:12]
                self.ack.update(checksum=digest, written=[dict(line=3, line_id=line_id)])
                read["loc"]["checksum"] = digest
                last["loc"]["line_id"] = line_id
                hits[-1]["text"] = [quote]
                for line, hit, edge in zip(read["lines"], hits, edges):
                    line["loc"]["checksum"] = digest
                    hit.update(line=line, loc=line["loc"])
                    edge["from"] = line["loc"]
                self.assertEqual(self.once()["status"], "unknown")

    def test_no_time_for_retry_keeps_completed_result(self):
        def call(tool, args):
            return False, {"error": {"code": "not_indexed"}}

        result = check(call, self.ack, timeout=0.25)
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["reason"], "not_indexed")

    def test_incomplete_or_missing_is_unknown(self):
        for tool, fields in [
            ("read", dict(truncated=True)), ("read", dict(lines=[])),
            ("search", dict(hits=[])), ("search", dict(more=True)),
            ("search", dict(unindexed={"notes": True})), ("search", dict(partial=[{}])),
            ("links", dict(edges=[])), ("links", dict(cut=True)),
        ]:
            with self.subTest(tool=tool, fields=fields):
                _, self.answers = fixture()
                self.answers[tool].update(fields)
                self.assertEqual(self.once()["status"], "unknown")

    def test_source_revisions_are_separate_and_private(self):
        edges = self.answers["links"]["edges"]
        digest = edges[0]["to"]["checksum"]
        self.assertNotIn(digest, json.dumps(self.once()))
        edges[0]["to"]["checksum"] = OLD
        result = self.once()
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn(OLD, json.dumps(result))

    def test_wrong_vault_and_transport_failure_stop_immediately(self):
        def broken(tool, args):
            raise OSError("sensitive")

        for call, reason in [(broken, "transport"),
                             (lambda *_: (True, dict(vaults=[])), "vault_unavailable")]:
            report = check(call, self.ack)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(report["attempts"], 1)
            self.assertEqual(report["reason"], reason)
            self.assertNotIn("sensitive", json.dumps(report))

    def test_bad_budgets_never_probe(self):
        for options in [dict(timeout=float("nan")), dict(timeout=0),
                        dict(timeout=True), dict(timeout="5"),
                        dict(attempts=0), dict(attempts=101), dict(attempts=1.5)]:
            with self.assertRaises(ValueError):
                check(self.fail, self.ack, **options)

    def test_no_access_inference_or_error_details(self):
        for code, status in [("refused", "unknown"), ("not_found", "unknown"),
                             ("not_indexed", "stale"), ("internal", "unknown")]:
            calls = []

            def call(tool, args):
                calls.append(tool)
                return False, {"error": {"code": code, "message": "sensitive"}}

            result = check(call, self.ack, attempts=2)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["reason"], code)
            self.assertNotIn("sensitive", json.dumps(result))
            if code in ("refused", "internal"):
                self.assertEqual(calls, ["read"])

    def test_recover_on_a_complete_round(self):
        calls = []

        def call(tool, args):
            calls.append(tool)
            if len(calls) == 1:
                return False, {"error": {"code": "not_indexed"}}
            return True, self.answers[tool]

        result = check(call, self.ack, attempts=2)
        self.assertEqual(result["status"], "fresh")
        self.assertEqual(calls, ["read", "read", "search", "links"])

    def test_bad_reference_never_probes(self):
        for fields in [dict(vault="team/*"), dict(note="*.md"), dict(written=[]),
                       dict(checksum=""), dict(written=[{}]), dict(unresolved=[{}]),
                       dict(note="../schedule.md"), dict(written=self.ack["written"] * 2),
                       dict(cut=True)]:
            calls = []
            result = check(lambda *args: calls.append(args), dict(self.ack, **fields))
            self.assertEqual(result["status"], "unknown")
            self.assertEqual(calls, [])

    def test_hung_call_does_not_receive_a_new_budget(self):
        release = threading.Event()
        calls = []

        def call(tool, args):
            calls.append(tool)
            if tool == "links":
                release.wait(5)
            return True, self.answers[tool]

        start = time.monotonic()
        try:
            result = check(call, self.ack, timeout=0.15)
        finally:
            release.set()
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(calls, ["read", "search", "links"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "deadline")


if __name__ == "__main__":
    unittest.main()
