#!/usr/bin/env python3
"""Can a reader review the missing marigold paragraph without changing the root?"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import run

COMMAND = run.HERE / "recover.py"
PASSAGE = "The marigold stall opens at dawn."


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.env = {"HOME": str(home), "PATH": os.environ["PATH"], "XDG_CONFIG_HOME": str(home)}
        self.root = home / "root"
        self.vault = self.root / "vaults/org"
        (self.vault / "sources").mkdir(parents=True)
        shutil.copyfile(run.FIXTURE / "exograph.toml", self.root / "exograph.toml")
        for name in (run.SOURCE, run.NOTE, run.REVIEW):
            shutil.copyfile(run.FIXTURE / Path(name).name, self.vault / name)
        self.note = self.vault / run.NOTE

    def invoke(self, *args, note=run.NOTE, vault="org", binary=None, error=False):
        before = snapshot(self.root)
        result = subprocess.run(
            [sys.executable, COMMAND, "--binary", binary or BINARY, "--root", self.root,
             "--as", "person:alex", "--vault", vault, "--note", note, *args],
            env=self.env, capture_output=True, text=True)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 1 if error else 0, result.stdout)
        if "--preview" not in args or error:
            for secret in ("marigold", "scout", "CONFIDENTIAL", str(self.root)):
                self.assertNotIn(secret, result.stdout)
        return json.loads(result.stdout)

    def test_marigold(self):
        scan = self.invoke()
        self.assertEqual(scan["status"], "complete")
        item, = scan["passages"]
        self.assertEqual(item["lines"], [6, 6])
        self.assertEqual((item["search"], item["evidence"]), ("missing", "none"))
        source, = self.invoke(note=run.SOURCE)["passages"]
        self.assertEqual(source["search"], "indexed")
        self.assertNotIn("preview", source)
        review = self.invoke("--preview", item["preview"])
        self.assertEqual(review, {"status": "review", "draft": {
            "text": PASSAGE, "original_author": "unknown",
            "source": {"vault": "org", "note": run.NOTE, "lines": [6, 6],
                       "checksum": run.checksum(run.ORIGINAL)}}})
        self.assertFalse((self.root / "index").exists())

    def test_cited_copy_on_later_page(self):
        (self.vault / "sources/extra.md").write_text("Filler\n" * 110)
        token = self.invoke()["passages"][0]["preview"]
        # Only test setup writes. Capture the same text in a different derived note.
        args = dict(vault="org", note="zz-saved.md", title="Saved", observations=[
            dict(text=PASSAGE, category="fact", provenance="stated",
                 sources=[dict(title=run.SOURCE)])])
        subprocess.run([BINARY, "call", "--root", self.root, "--as", "person:alex",
                        "note_append", json.dumps(args)], env=self.env, check=True,
                       stdout=subprocess.DEVNULL)
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"], env=self.env,
                       check=True, stdout=subprocess.DEVNULL)
        for rebuild in (False, True):
            if rebuild:
                shutil.rmtree(self.root / "index")
            item, = self.invoke()["passages"]
            self.assertEqual(item, {"lines": [6, 6], "search": "missing", "evidence": "captured"})
            self.assertEqual(self.invoke("--preview", token, error=True), {"status": "stale"})

    def test_changed_and_selected_paragraph(self):
        self.note.write_text("# Heading\n\nCONFIDENTIAL\n\nFirst line\nsecond line\n"
                             "\n~~~\nCONFIDENTIAL\n~~~\n")
        first, second = self.invoke()["passages"]
        self.assertEqual(first["lines"], [3, 3])
        self.assertEqual(second["lines"], [5, 6])
        args = ["--preview", second["preview"]]
        self.assertEqual(self.invoke(*args)["draft"]["text"], "First line\nsecond line")
        self.note.write_text(self.note.read_text().replace("First", "Third"))
        self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})

    def test_unverified_citation_and_longer_statement(self):
        other = self.vault / "other.md"
        other.write_text(f"- [fact] {PASSAGE} On Fridays only. #stated src:[[{run.SOURCE}]]\n")
        token = self.invoke()["passages"][0]["preview"]
        for target in (run.SOURCE, "sources/missing.md"):
            other.write_text(f"- [fact] {PASSAGE} #stated src:[[{target}]]\n")
            self.assertEqual(self.invoke()["passages"], [
                {"lines": [6, 6], "search": "missing", "evidence": "unverified"}])
            self.assertEqual(self.invoke("--preview", token, error=True), {"status": "stale"})

    def test_scope_and_skips(self):
        private = self.root / "vaults/person/alex"
        private.mkdir(parents=True)
        (private / run.NOTE).write_bytes(run.ORIGINAL)
        token = self.invoke()["passages"][0]["preview"]
        self.assertEqual(self.invoke("--preview", token, vault="person/alex", error=True),
                         {"status": "stale"})
        (private / "other.md").write_text(f"- [fact] {PASSAGE} #stated src:[[CONFIDENTIAL]]\n")
        self.assertEqual(self.invoke()["passages"][0]["preview"], token)
        (self.vault / "link.md").symlink_to(self.note)
        self.assertEqual(self.invoke(error=True), {"status": "incomplete_search"})

    def test_denied_absent_or_incomplete(self):
        self.assertEqual(self.invoke(note=run.REVIEW), {"status": "complete", "passages": []})
        with (self.root / "exograph.toml").open("a") as config:
            config.write("\n[people.bob]\n")
        secret = self.root / "vaults/person/bob/CONFIDENTIAL.md"
        secret.parent.mkdir(parents=True)
        secret.write_text("CONFIDENTIAL\n")
        for vault in ("person/bob", "org", "*"):
            self.assertEqual(self.invoke(vault=vault, note=secret.name, error=True),
                             {"status": "unavailable"})
        self.note.write_text("CONFIDENTIAL\n" * 2001)
        self.assertEqual(self.invoke(error=True), {"status": "incomplete_read"})

    def test_incomplete_search_never_offers_a_draft(self):
        self.note.write_text("CONFIDENTIAL\n")
        token = self.invoke()["passages"][0]["preview"]
        fake = self.root.parent / "stub"
        for flag in ({"more": True}, {"partial": [{"vault": "org", "note": run.NOTE}]},
                     {"skipped": [{"scope": "notes", "filter": "path"}]},
                     {"unindexed": {"notes": True}}, {"match": "partial", "words": 2},
                     {"cut": True}, {"hits": [{"cut": True}]}, {"vaults": []}):
            page = dict({"vaults": ["org"], "hits": [], "more": False}, **flag)
            fake.write_text(
                "#!/usr/bin/env python3\nimport os, sys\n"
                "if sys.argv[-2] == 'search':\n"
                "    print('CONFIDENTIAL', file=sys.stderr)\n"
                f"    print({json.dumps(page)!r})\n"
                "else:\n"
                f"    os.execv({str(BINARY)!r}, [{str(BINARY)!r}, *sys.argv[1:]])\n")
            fake.chmod(0o700)
            self.assertEqual(self.invoke("--preview", token, binary=fake, error=True),
                             {"status": "incomplete_search"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    options, rest = parser.parse_known_args()
    BINARY = options.binary.resolve()
    unittest.main(argv=[sys.argv[0], *rest])
