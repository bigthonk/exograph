#!/usr/bin/env python3
"""The decision follows the evidence: a platform is go only with every check and no hold.

    python3 docs/launch/release-review/review_test.py

No network and no build. The records in this folder are held to the README as well.
"""

import contextlib
import copy
import io
import json
import pathlib
import re
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import review

LINUX = "x86_64-unknown-linux-musl"
NAME, REVISION = "v9.9.9-dev.aaaaaaaaaaaa", "a" * 40
PINNED = "".join("%s  exograph-%s-%s.tar.gz\n" % (str(n) * 64, NAME, t) for n, t in enumerate(review.TARGETS))


def candidate(*holds):
    return {"name": NAME, "revision": REVISION, "installed": list(review.TARGETS), "holds": list(holds)}


def hold(targets="all", holds="distribution"):
    return {"id": "H", "holds": holds, "targets": targets}


def passed(target=LINUX):
    return {"target": target, "revision": REVISION,
            "archive_sha256": review.sums(PINNED)["exograph-%s-%s.tar.gz" % (NAME, target)],
            "checks": {c: {"result": "PASS"} for c in review.CHECKS}}


def names_a_build(name, revision):
    """A tag's run is named vX.Y.Z or vX.Y.Z-rc.N. A run by hand adds -dev and its commit."""
    number = "(?:0|[1-9][0-9]*)"
    return bool(re.fullmatch("[0-9a-f]{40}", revision)
                and re.fullmatch(r"v{0}\.{0}\.{0}(-rc\.{0})?(-dev\.{1})?".format(number, revision[:12]), name))


def verdicts(c, results):
    return {t: v for t, _, _, v in review.decide(c, PINNED, results)}


class Decision(unittest.TestCase):
    def test_go_needs_every_check_on_that_platform(self):
        found = verdicts(candidate(), {LINUX: passed()})
        self.assertEqual(found.pop(LINUX), "GO")
        self.assertEqual(set(found.values()), {"HOLD"})     # one pass says nothing of the other three

    def test_one_missing_or_failed_check_holds(self):
        for name in review.CHECKS:
            for change in ({"result": "FAIL"}, None):
                result = passed()
                if change:
                    result["checks"][name] = change
                else:
                    del result["checks"][name]
                row = review.decide(candidate(), PINNED, {LINUX: result})[0]
                self.assertEqual((row[1], row[3]), ([name], "HOLD"))

    def test_a_result_of_another_build_or_platform_counts_for_nothing(self):
        for field, value in (("revision", "b" * 40), ("archive_sha256", "f" * 64), ("target", "x86_64-apple-darwin")):
            self.assertEqual(verdicts(candidate(), {LINUX: dict(passed(), **{field: value})})[LINUX], "HOLD", field)

    def test_the_release_run_has_to_have_installed_it(self):
        c = candidate()
        c["installed"].remove(LINUX)
        self.assertEqual(verdicts(c, {LINUX: passed()})[LINUX], "HOLD")

    def test_holds(self):
        results = {t: passed(t) for t in review.TARGETS}
        self.assertEqual(set(verdicts(candidate(), results).values()), {"GO"})
        self.assertEqual(set(verdicts(candidate(hold()), results).values()), {"HOLD"})
        one = verdicts(candidate(hold([LINUX])), results)
        self.assertEqual([t for t, v in one.items() if v == "HOLD"], [LINUX])
        # Retiring the original waits for more than a release does.
        self.assertEqual(set(verdicts(candidate(hold(holds="retirement")), results).values()), {"GO"})

    def test_a_hold_it_does_not_know_is_refused(self):
        for wrong in (hold(holds="release"), hold("linux"), hold([]), hold(["linux"])):
            with self.assertRaises(review.Refused):
                review.decide(candidate(wrong), PINNED, {})

    def test_decide_reads_the_results_beside_the_candidate(self):
        # A tagged build has a plain version, and may be reviewed in a folder of its own.
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp)
            pinned = PINNED.replace(NAME, "v9.9.9")
            (folder / "SHA256SUMS").write_text(pinned)
            (folder / "candidate.json").write_text(json.dumps(dict(candidate(), name="v9.9.9")))
            (folder / "results").mkdir()
            for t in review.TARGETS:
                (folder / "results" / (t + ".json")).write_text(json.dumps(passed(t)))
            out = io.StringIO()
            with mock.patch("sys.argv", ["review.py", "--candidate", str(folder / "candidate.json"), "decide"]), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(review.main(), 0)
            self.assertEqual(out.getvalue().count("**GO**"), 4)


class Journeys(unittest.TestCase):
    PART = "a journey"

    def report(self, **by_mode):
        return {"suites": [{"suites": [{"specs": [
            {"title": "a journey of one", "tests": [{"projectName": m, "status": s} for m, s in by_mode.items()]}]}]}]}

    def test_passes_in_both_modes_or_not_at_all(self):
        self.assertIsNone(review.judged(self.report(local="expected", hosted="expected"), [self.PART]))
        for bad in ({"local": "expected"}, {"local": "expected", "hosted": "skipped"},
                    {"local": "unexpected", "hosted": "expected"}, {"local": "expected", "hosted": "flaky"}):
            self.assertIsNotNone(review.judged(self.report(**bad), [self.PART]), bad)
        self.assertIsNotNone(review.judged({"suites": []}, [self.PART]))

    def test_a_local_journey_needs_no_hosted_run(self):
        self.assertIsNone(review.judged(self.report(local="expected"), [self.PART], [self.PART]))

    def test_a_suite_that_failed_elsewhere_passes_nothing(self):
        # Every named journey passed, and Playwright still said no: another journey or its teardown.
        with tempfile.TemporaryDirectory() as tmp:
            report = {"suites": [{"specs": [{"title": part, "tests": [
                {"projectName": m, "status": "expected"} for m in ("local", "hosted")]} for part in review.JOURNEYS["first_minutes"]]}]}
            (pathlib.Path(tmp) / "results.json").write_text(json.dumps(report))
            for code, wanted in ((0, "PASS"), (1, "FAIL")):
                suite = (["first_minutes"], [sys.executable, "-c", "raise SystemExit(%d)" % code], tmp, {"E2E_OUT": tmp})
                self.assertEqual(review.run(suite, pathlib.Path(tmp))["first_minutes"]["result"], wanted)

    def test_a_failed_suite_says_why_without_its_sign_in_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = io.StringIO()
            suite = (["upgrade"], [sys.executable, "-c", "raise SystemExit('lost a line at http://x/#token=s3cret')"], tmp, {})
            with contextlib.redirect_stderr(said):
                self.assertEqual(review.run(suite, pathlib.Path(tmp))["upgrade"]["why"], "exit 1")
            self.assertIn("lost a line", said.getvalue())
            self.assertNotIn("s3cret", said.getvalue())

    def test_the_titles_are_those_of_the_suites(self):
        e2e = review.HERE.parents[2] / "ui/e2e"
        text = "".join(p.read_text() for p in (e2e / "repositories.e2e.ts",
                                               e2e / "first-five-minutes/first-five-minutes.e2e.ts"))
        for parts in review.JOURNEYS.values():
            for part in parts:
                self.assertEqual(text.count(part), 1, part)


class Inputs(unittest.TestCase):
    def test_a_candidate_is_named_as_a_release_run_names_it(self):
        for name in ("v0.2.0", "v0.2.0-rc.1", "v0.10.0-rc.12", "v0.1.0-dev." + "a" * 12, "v0.2.0-rc.1-dev." + "a" * 12):
            self.assertTrue(names_a_build(name, REVISION), name)
        for name in ("0.2.0-rc.1", "v0.2", "v0.2.0-", "v0.2.0-rc", "v0.2.0-rc.", "v0.2.0-rc.01", "v0.2.0-rc1", "v0.2.0-RC.1",
                     "v0.2.0-beta.1", "v0.2.0-rc.1.2", "v0.2.0-rc.1-rc.2", "v0.2.0-rc.1\n", "v0.2.0-rc.1-dev",
                     "v0.2.0-rc.1-dev." + "b" * 12, "v0.2.0-rc.1-dev." + "a" * 11, "v0.2.0-dev.%s-rc.1" % ("a" * 12)):
            self.assertFalse(names_a_build(name, REVISION), name)
        for revision in ("a" * 11, "." * 40, "A" * 40, ""):
            self.assertFalse(names_a_build("v0.2.0-rc.1-dev." + revision[:12], revision), revision)

    def test_only_the_candidates_own_archive_is_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = pathlib.Path(tmp)

            def stage(revision):
                stem = "exograph-%s-%s" % (NAME, LINUX)
                binary = b"\0exograph-revision=%s;\0" % revision.encode()
                with tarfile.open(dist / (stem + ".tar.gz"), "w:gz") as archive:
                    info = tarfile.TarInfo(stem + "/exograph")
                    info.size = len(binary)
                    archive.addfile(info, io.BytesIO(binary))
                (dist / "install.sh").write_text("installer")
                text = "".join("%s  %s\n" % (review.digest((dist / n).read_bytes()), n)
                               for n in (stem + ".tar.gz", "install.sh"))
                (dist / "SHA256SUMS").write_text(text)
                return text, binary

            def ask(pinned):
                return review.binary_of(dist, candidate(), LINUX, pinned)[1]

            pinned, binary = stage(REVISION)
            self.assertEqual(ask(pinned), binary)
            with self.assertRaisesRegex(review.Refused, "SHA256SUMS"):
                ask(pinned.replace("install.sh", "other.sh"))
            (dist / "install.sh").write_text("another installer")
            with self.assertRaisesRegex(review.Refused, "install.sh"):
                ask(pinned)
            with self.assertRaisesRegex(review.Refused, "commit"):
                ask(stage("b" * 40)[0])


class Records(unittest.TestCase):
    """What is committed here agrees with itself."""

    def setUp(self):
        self.candidate = review.load(review.HERE / "candidate.json")
        self.pinned = (review.HERE / "SHA256SUMS").read_text()
        self.results = review.stored(review.HERE / "results")

    def test_readme_has_the_decision(self):
        rows = review.decide(self.candidate, self.pinned, self.results)
        self.assertIn(review.table(rows), (review.HERE / "README.md").read_text())

    def test_sums_name_the_candidates_files(self):
        wanted = {"exograph-%s-%s.tar.gz" % (self.candidate["name"], t) for t in review.TARGETS} | {"install.sh"}
        self.assertEqual(set(review.sums(self.pinned)), wanted)
        self.assertTrue(names_a_build(self.candidate["name"], self.candidate["revision"]), self.candidate["name"])

    def test_every_hold_can_be_acted_on(self):
        for h in self.candidate["holds"]:
            self.assertIn(h["holds"], ("distribution", "retirement"), h["id"])
            self.assertTrue(h["targets"] == "all" or set(h["targets"]) <= set(review.TARGETS), h["id"])
            for field in ("why", "owner", "next"):
                self.assertTrue(h[field].strip(), (h["id"], field))
            self.assertIn(h["id"], (review.HERE / "README.md").read_text())

    def test_a_damaged_record_is_noticed(self):
        for target in self.results:
            changed = copy.deepcopy(self.results)
            changed[target]["checks"]["handoff"]["result"] = "FAIL"
            self.assertNotEqual(review.decide(self.candidate, self.pinned, changed),
                                review.decide(self.candidate, self.pinned, self.results))


if __name__ == "__main__":
    unittest.main()
