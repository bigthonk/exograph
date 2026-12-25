"""Rehearse the operator's answer key and day-30 decision offline."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from dry_run import decide, observations, tally


class Study(unittest.TestCase):
    def test_fictional_cohort(self):
        rows = observations()
        self.assertEqual(len(rows), 10)
        for segment, expected in (
            ("local", (5, 4, 4, 3, 2, 0)),
            ("hosted", (5, 4, 5, 4, 3, 2)),
        ):
            self.assertEqual(tally([r for r in rows if r.segment == segment]), expected)
        self.assertEqual(tally(rows), (10, 8, 9, 7, 5, 2))
        self.assertEqual(decide(rows, 200, 400), "local")

    def test_decision_boundaries(self):
        rows = observations()
        # One more returning hosted prospect commits at the proposed price.
        rows[7] = rows[7]._replace(pilot="yes")
        self.assertEqual(decide(rows, 200, 400), "hosted")
        self.assertEqual(decide(rows, 200, 401), "local")
        self.assertEqual(decide(rows, 400, None), "local")
        self.assertEqual(decide(rows, None, None), "pause")
        self.assertEqual(decide(rows, 401, 401), "pause")
        self.assertEqual(decide(rows[:-1], 0, 0), "pause")
        self.assertEqual(decide(rows[:-1] + [rows[0]], 0, 0), "pause")
        rows[0] = rows[0]._replace(source="help")
        self.assertEqual(decide(rows, 0, 0), "pause")

    def test_portable_rehearsal(self):
        executable = os.environ.get("EXOGRAPH_BIN")
        if not executable or not Path(executable).is_file():
            self.fail("Set EXOGRAPH_BIN to the portable build as shown in the study README")
        binary = Path(executable).resolve()
        with tempfile.TemporaryDirectory() as scratch:
            def run(*args):
                return subprocess.check_output(
                    [binary, *args], cwd=scratch, text=True, timeout=30,
                    env={"PATH": os.environ["PATH"], "HOME": scratch, "TMPDIR": scratch},
                )

            usage = run("--help")
            for flag in ("--root", "--name", "--no-clients", "--json", "--same-client",
                         "--without-correction"):
                self.assertIn(flag, usage)
            setup = run("init", "--root", "study", "--name", "alice", "--no-clients")
            self.assertIn("person:alice", setup)
            self.assertIn("No client was registered", setup)
            self.assertTrue((Path(scratch) / "study/exograph.toml").is_file())
            self.assertRegex(run("demo", "--without-correction"), r"Current +The launch is Thursday")
            story = run("demo")
            self.assertRegex(story, r"Current +The launch is Friday\. Stated by Alice")
            self.assertRegex(story, r"History +The launch is Thursday\..*Replaced by \[launch-3\]")
            replay = json.loads(run("demo", "--json"))
            self.assertEqual(replay["reader"], "agent:relay")
            self.assertEqual(replay["events"][2]["actor"], "person:alice")
            self.assertEqual(replay["events"][2]["supersedes"], "launch-1")
            self.assertEqual(replay["events"][1]["actor"], "agent:scout")
            self.assertEqual(replay["events"][1]["provenance"], "inferred")
            self.assertEqual(replay["answer"], {
                "current": "launch-3", "history": ["launch-1"], "unconfirmed": ["launch-2"],
            })
            self.assertEqual(replay["source"]["note"], "sources/checklist.md")
            self.assertIn("The accessibility review is still pending.", replay["source"]["text"])
            control = json.loads(run("demo", "--same-client", "--without-correction", "--json"))
            self.assertEqual(control["writer"], "agent:scout")
            self.assertEqual(control["reader"], control["writer"])
            self.assertEqual(control["answer"]["current"], "launch-1")
            self.assertEqual(control["answer"]["history"], [])


if __name__ == "__main__":
    unittest.main()
