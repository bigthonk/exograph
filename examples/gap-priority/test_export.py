"""Only a scoped, reviewed, representable inspection can leave as v1."""

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo as d
import export_request
import priority

BINARY = Path(os.environ.get("EXOGRAPH", d.HERE.parents[1] / "rattle/rust/target/debug/exograph")).resolve()


class Export(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        d.inspection(self.root)
        self.review = json.loads((d.HERE / "eval/review.json").read_text())
        self.survey = self.review["allowed"]["independent survey"]
        self.source = self.root / "vaults/org/sources/inspection.md"

    def export(self, choices=d.INSPECTION, budget=2, refusal=None):
        d.sync(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = files()
        result = d.run(BINARY, self.root, choices, "person:reader", "--budget", str(budget),
                       "--export-request", review=json.dumps(self.review))
        self.assertEqual(before, files())
        if refusal:
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn(refusal, result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_request_and_rules_round_trip_without_approval(self):
        paths = [str(d.HERE.parent / name) for name in ("exploration", "investigations")]
        with patch.object(sys, "path", paths + sys.path):
            import collect
            import investigate

        raw = self.export()
        # Pin the bytes accepted by Factory at abee1fe even on offline runs.
        self.assertEqual(sha256(raw.encode()).hexdigest(),
                         "60d4c09875ad4b94a6c6785f726617d90a2de7b066ab88f4cba1e16b4b3ad842")
        request = json.loads(raw, object_pairs_hook=investigate.unique)
        self.assertEqual(set(request), {"version", "id", "question", "decision_refs",
                                       "evidence_refs", "test_id", "hypotheses",
                                       "outcome_rules", "max_attempts"})
        self.assertEqual((request["version"], request["max_attempts"]), (1, 1))
        self.assertEqual(request["test_id"], "gap_direct_replay")
        self.assertIn("Does South meet the depth threshold?", request["question"])
        self.assertNotIn("rebuild affected outputs", request["question"])
        plan = json.loads(request["question"].splitlines()[-1])
        self.assertEqual(plan, dict(name="independent survey", cost=2, max_cost=2,
                                    replace=self.survey["replace"], failed=["east", "west"],
                                    controls=["tank"]))
        self.assertEqual(len(request["hypotheses"]), 2)
        for answer, hypothesis in zip(("yes", "no"), request["hypotheses"]):
            self.assertEqual(json.loads(hypothesis),
                             dict(answer=answer, cause=self.review["causes"][answer],
                                  predict=self.survey["predict"][answer]))
        rules = request["outcome_rules"]
        self.assertEqual(rules, {'{"east":"pass","tank":"pass","west":"pass"}': "supported",
                                 '{"east":"fail","tank":"pass","west":"fail"}': "refuted"})
        for unexpected in ('{"east":"fail","west":"fail"}',
                           '{"east":"pass","tank":"pass","west":"fail"}',
                           '{"east":"fail","tank":"fail","west":"fail"}'):
            self.assertNotIn(unexpected, rules)

        def revision(ref, note):
            return ref + "@sha256:" + sha256((self.root / "vaults/org" / note).read_bytes()).hexdigest()

        self.assertEqual(request["decision_refs"], [revision(d.INSPECTION[2], "choices.md")])
        self.assertEqual(set(request["evidence_refs"]), {
            revision(self.review["question_ref"], "checks.md"),
            *(f'org:sources/inspection.md#L{n}@{self.review["checksum"]}' for n in (3, 4, 5))})
        self.assertNotIn("Safety", raw)
        self.assertNotIn("swap for same model", raw)
        # As collect.read_note gives them: the fourth value is the whole line.
        line = dict(pointers=[])
        entries = [({}, "scope", "Harbour", line),
                   (dict(vault="org", note="history.md", line_id="a" * 12), "request", raw, line)]
        self.assertEqual(collect.history(entries, ["Harbour"], {}, {}, {}), [{"request": request}])
        path = self.root / "request.json"
        path.write_text(raw)
        view, issued = investigate.imported_proposal(path, BINARY)
        self.assertEqual(view["status"], "incompatible request")
        self.assertIsNone(issued)

    @unittest.skipUnless(os.environ.get("FACTORY_ROOT"), "optional Factory v1 parser checkout")
    def test_factory_parser_only(self):
        with patch.object(sys, "path", [os.environ["FACTORY_ROOT"], *sys.path]):
            from integrations.exograph.investigations.request import parse_json, parse_request, TESTS

        raw = self.export().encode()
        request = parse_request(parse_json(raw))
        self.assertEqual(request, json.loads(raw))
        self.assertNotIn(request["test_id"], TESTS)

    def test_wire_limits_before_emission(self):
        fields = json.loads(self.export())
        del fields["id"]
        # Exercise each parser limit independently, even where the selector
        # or the full prediction bound would already rule a large design out.
        for key, value, reason in [
            ("evidence_refs", ["r"] * 33, "32 references"),
            ("decision_refs", ["x" * 257], "256 characters"),
            ("hypotheses", ["h" * 1001], "hypothesis"),
            ("evidence_refs", ["\U0001f600" * 256] * 32, "64 KiB"),
        ]:
            with self.subTest(key=key, reason=reason), self.assertRaisesRegex(
                    export_request.Unsupported, reason):
                export_request.encode(dict(fields, **{key: value}))

    def test_second_pass_cut_withholds_the_request(self):
        d.sync(BINARY, self.root)
        args = ["priority.py", "--binary", str(BINARY), "--root", str(self.root),
                "--as", "person:reader", *d.INSPECTION, "--budget", "2", "--export-request"]
        original = priority.Reader.must
        reads = []

        def cut(reader, tool, **params):
            body = original(reader, tool, **params)
            if params.get("note") == self.review["source"]:
                reads.append(reader.chain)
                if len(reads) == 2:
                    body["loc"]["cut"] = True
            return body

        data = io.BytesIO(json.dumps(self.review).encode())
        with patch.object(priority.Reader, "must", cut), patch.object(sys, "argv", args), \
                patch.dict(os.environ, d.environment(self.root), clear=True), \
                patch.object(sys, "stdin", buffer=data), patch("builtins.print") as output, \
                patch.object(sys, "stderr", io.StringIO()) as errors, self.assertRaises(SystemExit) as stop:
            priority.main()
        self.assertEqual(stop.exception.code, 1)
        self.assertIn("Coverage incomplete", errors.getvalue())
        output.assert_not_called()
        self.assertEqual(reads, [["person:reader"]] * 2)

    def test_equivalent_orders_and_changed_premises(self):
        other = d.observation("decision", "Send crew " + d.pointer("Checks", d.DEPTH))
        d.note(self.root, "Choices", d.BERTH, other)
        crew = d.choice(8, other, "send", "hold")
        self.review["decision_refs"].append(crew[2])
        choices = crew + d.INSPECTION[:5]
        raw = self.export(choices)
        self.assertEqual(len(json.loads(raw)["decision_refs"]), 2)
        shutil.rmtree(self.root / "index")
        for key in ("failed", "decision_refs"):
            self.review[key].reverse()
        for key in ("causes", "allowed"):
            self.review[key] = dict(reversed(self.review[key].items()))
        self.survey["predict"] = dict(reversed(self.survey["predict"].items()))
        self.assertEqual(self.export(d.INSPECTION[:5] + crew), raw)
        original = json.loads(raw)["id"]
        self.assertNotEqual(json.loads(self.export(choices, budget=3))["id"], original)
        self.survey["replace"]["yes"] = "another instrument"
        self.assertNotEqual(json.loads(self.export(choices))["id"], original)
        self.survey["replace"]["yes"] = "calibrated sounding line"
        self.survey["predict"]["yes"]["west"] = "fail"
        self.assertNotEqual(json.loads(self.export(choices))["id"], original)
        self.survey["predict"]["yes"]["west"] = "pass"
        self.source.write_text(self.source.read_text().replace("reference gauge", "new standard"))
        self.export(choices, refusal="incomplete")
        self.review["checksum"] = "sha256:" + sha256(self.source.read_bytes()).hexdigest()
        self.assertNotEqual(json.loads(self.export(choices))["id"], original)

    def test_indirect_change_needs_a_producer_and_long_rules_do_not_get_shortened(self):
        producer = dict(claim="Calibrated", run="setup", test="calibrate", result="pass",
                        fixtures=["South gauge"], assumptions=[])
        text = self.source.read_text()
        self.source.write_text(text.replace("South gauge", "output:setup") + json.dumps(producer) + "\n")
        self.review["checksum"] = "sha256:" + sha256(self.source.read_bytes()).hexdigest()
        self.export(refusal="indirect substitution")

        long_id = "east" * 20
        self.source.write_text(text.replace('"east"', json.dumps(long_id)))
        self.review["checksum"] = "sha256:" + sha256(self.source.read_bytes()).hexdigest()
        self.review["failed"] = [long_id, "west"]
        for option in self.review["allowed"].values():
            for prediction in option["predict"].values():
                prediction[long_id] = prediction.pop("east")
        self.export(refusal="outcome key limit")

    def test_unrepresentable_and_ambiguous(self):
        self.export(budget=1, refusal="over budget")
        self.survey["predict"]["no"]["tank"] = "fail"
        self.export(refusal="a control could fail")
        self.survey["predict"]["no"]["tank"] = "pass"
        self.survey["replace"]["yes"] = "output:other"
        self.export(refusal="output")
        self.survey["replace"]["yes"] = "x" * 1000
        self.export(refusal="question")
        self.survey["predict"]["yes"] = self.survey["predict"]["no"]
        self.export(refusal="identical predictions")
        del self.survey["predict"]["yes"]["east"]
        self.export(refusal="missing predictions")

    def test_duplicate_predictions_and_missing_review_are_usage_errors(self):
        d.sync(BINARY, self.root)
        review = json.dumps(self.review).replace('"east": "pass"', '"east": "fail", "east": "pass"')
        for flags, reason in [([], "requires --budget"), (["--budget", "2"], "unique fields")]:
            result = d.run(BINARY, self.root, d.INSPECTION, "person:reader", "--export-request",
                           *flags, review=review)
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            self.assertIn(reason, result.stderr)
            self.assertNotIn("survey", result.stderr)

    def test_no_fallback_to_lower_question_or_other_reader(self):
        self.review["reviewed"] = False
        self.export(refusal="incomplete")
        self.review["reviewed"] = True
        self.source.unlink()
        absent = self.export(refusal="incomplete")
        private = self.root / "vaults/person/pilot/sources"
        private.mkdir(parents=True)
        shutil.copyfile(d.HERE / "eval/inspection.md", private / "inspection.md")
        self.assertEqual(self.export(refusal="incomplete"), absent)
        self.assertNotIn("survey", absent)
        d.note(self.root, "Checks", d.SOUTH, d.INK, d.DEPTH, d.answer(d.DEPTH))
        self.export(refusal="human review")
        self.export(d.INSPECTION[:5], refusal="no impact")
        (self.root / "vaults/org/checks.md").unlink()
        self.export(refusal="Coverage incomplete")
