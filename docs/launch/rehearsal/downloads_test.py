"""Compare the staged downloads with the claims in the quickstart. See README.md."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REVIEW = HERE.parent / "release-review"
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "next-release"))
import compare  # noqa: E402


class Downloads(unittest.TestCase):
    def install(self, which, pin):
        directory = Path(os.environ["REHEARSAL"]) / which
        files = compare.verify(directory, pin)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        build = compare.Build(directory, pin, Path(temporary.name).resolve())
        machine = build.personal()
        print(machine.archive.name, files[machine.archive.name], "binary", machine.digest())
        return machine

    def recall(self, machine):
        # Like site/start, with separate processes in place of the assistant.
        note = {"vault": "person/alice", "note": "kestrel.md"}

        def call(tool, **args):
            return json.loads(machine.run("exograph", "call", "--as", "agent:claude-code",
                                          "--for", "person:alice", tool, json.dumps(args)))

        def append(category, text, **extra):
            line = dict(category=category, text=text, provenance="stated", unsourced="Alice said so")
            result = call("note_append", **note, observations=[line], **extra)
            return result["written"][0]["line_id"]

        old = append("decision", compare.THURSDAY, title="Kestrel")
        before = call("read", **note)
        self.assertIn(compare.THURSDAY, before["text"])
        new = append("supersedes", f"{compare.FRIDAY}. Replaces [[Kestrel#^{old}]]",
                     expected_checksum=before["loc"]["checksum"])

        def check():
            machine.sync("--no-fetch")
            hits = call("search", query="Kestrel", scope=["notes"])["hits"]
            found = {hit["loc"]["line_id"]: hit for hit in hits if "line_id" in hit["loc"]}
            self.assertEqual([link["line_id"] for link in found[old]["superseded_by"]], [new])
            self.assertFalse(found[new].get("superseded_by"))
            answer = call("read", **note, verbosity="detailed")
            self.assertIn(compare.THURSDAY, answer["text"])
            self.assertIn(compare.FRIDAY, answer["text"])
            self.assertEqual([line["category"] for line in answer["lines"]], ["decision", "supersedes"])
            for line in answer["lines"]:
                self.assertEqual(line["author"]["chain"], ["person:alice", "agent:claude-code"])
                self.assertEqual(line["provenance"], "stated")
            return hits, answer["text"]

        first = check()
        shutil.rmtree(machine.root / "index")
        self.assertEqual(check(), first)

    def test_public(self):
        machine = self.install("public", compare.BUILDS["public"])
        self.recall(machine)
        for command in ("ui", "demo"):
            self.assertTrue(compare.unknown(machine, command))

    def test_candidate(self):
        candidate = json.loads((REVIEW / "candidate.json").read_text())
        machine = self.install("candidate", dict(name=candidate["name"], version="0.1.0",
                                                sums=compare.sha256(REVIEW / "SHA256SUMS")))
        self.assertEqual(compare.stamp(machine.archive), candidate["revision"])
        self.recall(machine)
        self.assertIn("Friday", machine.run("exograph", "demo"))
        # The existing browser check opens Atlas and searches the corrected note.
        subprocess.run(["node", "--test", "site/start/tests/handoff.test.mjs"], cwd=ROOT,
                       env=dict(os.environ, EXOGRAPH_BIN=str(machine.bin)), check=True)


if __name__ == "__main__":
    unittest.main()
