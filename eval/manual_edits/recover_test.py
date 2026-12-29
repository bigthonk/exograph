#!/usr/bin/env python3
"""Can a reader review and export the missing marigold paragraph without changing the root?"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run

EXAMPLES = run.HERE.parents[1] / "examples"
sys.path.insert(0, str(EXAMPLES / "memory-workflow"))
import replay

COMMAND = run.HERE / "recover.py"
PASSAGE = "The marigold stall opens at dawn."
SOURCE = "sources/excerpts.md"
CITE = ("--source", SOURCE, "--at", "m2")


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

    def invoke(self, *args, note=run.NOTE, vault="org", actor="person:alex", binary=None, error=False):
        before = snapshot(self.root)
        result = subprocess.run(
            [sys.executable, COMMAND, "--binary", binary or BINARY, "--root", self.root,
             "--as", actor, "--vault", vault, "--note", note, *args],
            env=self.env, capture_output=True, text=True)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 1 if error else 0, result.stdout)
        if error or ("--preview" not in args and "--export" not in args):
            for secret in ("marigold", "scout", "CONFIDENTIAL", str(self.root)):
                self.assertNotIn(secret, result.stdout)
        return json.loads(result.stdout)

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"], env=self.env,
                       check=True, stdout=subprocess.DEVNULL)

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

    def test_can_a_fresh_session_find_the_exported_paragraph(self):
        source = self.vault / SOURCE
        source.write_text(f"m1 CONFIDENTIAL\nm2 {PASSAGE}\nm3 CONFIDENTIAL\n")
        self.note.write_bytes(run.ORIGINAL + b"\nCONFIDENTIAL\n")
        self.sync()
        selection = self.invoke()["passages"][0]["preview"]
        review = self.invoke("--preview", selection, *CITE)
        self.assertNotIn("CONFIDENTIAL", json.dumps(review))
        self.assertEqual(review["status"], "review")
        args = ("--export", review["export"], *CITE)
        proposal = self.invoke(*args)
        self.assertEqual(proposal["status"], "proposed")
        draft = proposal["draft"]
        self.assertEqual(draft, dict(
            vault="org", note=run.NOTE, title=None, asked=False, share=False,
            original_author="unknown", source_says=PASSAGE,
            paste=dict(vault="org", note=run.NOTE, checksum=run.checksum(self.note.read_bytes()),
                       lines=[6, 6]),
            citation=dict(vault="org", note=SOURCE, checksum=run.checksum(source.read_bytes()),
                          lines=[2, 2], at="m2"),
            line=dict(category="fact", provenance="stated", text=PASSAGE,
                      sources=[dict(title=SOURCE, at="m2")])))
        self.assertEqual(draft["citation"], review["citation"])
        self.assertEqual(review["draft"], dict(text=PASSAGE, original_author="unknown",
                                               source=draft["paste"]))

        # Only the separate workflow gets consent, here simulated on invented data.
        actor = ["person:alex"]
        with patch.dict(os.environ, self.env, clear=True):
            with replay.Client(BINARY, self.root, actor) as client:
                client.identify(actor)
                self.assertEqual(client.remember(draft)["outcome"], "proposed")
                self.assertEqual(client.remember(dict(draft, asked=True))["outcome"],
                                 "nobody said to share it")
                self.assertFalse(any(x["tool"] == "note_append" for x in client.log))
                approved = dict(draft, asked=True, share=True)
                result = client.remember(approved)
                self.assertEqual(result["outcome"], "written to org")
            self.sync()
            with replay.Client(BINARY, self.root, actor) as reader:
                reader.identify(actor)
                hits, cursor = [], None
                for _ in range(replay.PAGES):
                    page, cursor, complete = reader.search(PASSAGE, cursor, vault="org")
                    self.assertTrue(complete)
                    hits.extend(page)
                    if not cursor:
                        break
                self.assertIsNone(cursor)
                hit, = [h for h in hits if h["line"].get("write_id")]
                self.assertEqual({k: hit["loc"][k] for k in result["loc"]}, result["loc"])
                row = reader.read_line(hit["loc"], strict=True)
                self.assertTrue(reader.approved(draft["line"], row, row["text"]))
                self.assertEqual(row["author"]["origin"], "record")
                self.assertEqual(row["sources"], [dict(target=SOURCE, at="m2", resolved=True)])
                self.assertEqual(reader.evidence(row)[0]["says"], ["m2 " + PASSAGE])
                self.assertEqual(reader.remember(approved)["outcome"], "already in org")
                self.assertFalse(any(x["tool"] == "note_append" for x in reader.log))
        self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})
        self.assertEqual(self.invoke()["passages"][0]["evidence"], "captured")

    def test_export_revalidates_the_paste_source_and_access(self):
        source = self.vault / SOURCE
        source.write_text(f"m2 {PASSAGE}\n")
        with (self.root / "exograph.toml").open("a") as config:
            config.write("\n[people.bob]\n")
        selection = self.invoke()["passages"][0]["preview"]
        token = self.invoke("--preview", selection, *CITE)["export"]
        args = ("--export", token, *CITE)
        copy = shutil.copytree(self.root, self.root.parent / "copy")
        with patch.object(self, "root", copy):
            self.assertEqual(self.invoke("--preview", selection, error=True), {"status": "stale"})
            self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})
        self.assertEqual(self.invoke(*CITE, error=True), {"status": "invalid_source"})
        for option in (CITE[:2], CITE[2:]):
            self.assertEqual(self.invoke("--preview", selection, *option, error=True),
                             {"status": "invalid_source"})
        self.assertEqual(self.invoke("--export", selection, *CITE, error=True), {"status": "stale"})
        self.assertEqual(self.invoke("--export", token, error=True), {"status": "invalid_source"})
        self.assertEqual(self.invoke(*args, actor="person:bob", error=True), {"status": "stale"})
        status = json.loads(subprocess.check_output(
            [BINARY, "call", "--root", self.root, "--as", "person:alex", "status",
             '{"verbosity":"detailed"}'], env=self.env))
        status["server"]["write_vaults"].remove("org")
        reader = self.stub("status", status)
        self.assertEqual(self.invoke("--preview", selection, binary=reader)["status"], "review")
        self.assertEqual(self.invoke("--preview", selection, *CITE, binary=reader, error=True),
                         {"status": "unavailable"})
        self.assertEqual(self.invoke(*args, binary=reader, error=True), {"status": "unavailable"})
        self.assertEqual(self.invoke(*args, binary=self.stub("search", {"cut": True}), error=True),
                         {"status": "incomplete_search"})
        self.note.write_bytes(run.EDITED)
        self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})
        self.note.write_bytes(run.ORIGINAL)
        source.write_text(f"m2 {PASSAGE}\nCONFIDENTIAL\n")
        self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})
        source.unlink()
        self.assertEqual(self.invoke(*args, error=True), {"status": "unavailable"})

    def test_private_terminal_capture_needs_a_new_confirmation(self):
        vault = "person/alex"
        private = self.root / "vaults" / vault
        (private / "sources").mkdir(parents=True)
        (private / run.NOTE).write_bytes(run.ORIGINAL)
        (private / SOURCE).write_text("m2 " + PASSAGE)
        # A source in a readable private vault cannot support a shared draft.
        public = self.invoke()["passages"][0]["preview"]
        self.assertEqual(self.invoke("--preview", public, *CITE, error=True), {"status": "unavailable"})
        (self.vault / SOURCE).write_text("m2 A different message.")
        self.assertEqual(self.invoke("--preview", public, *CITE, error=True), {"status": "invalid_source"})
        token = self.invoke(vault=vault)["passages"][0]["preview"]
        export = self.invoke("--preview", token, *CITE, vault=vault)["export"]
        args = ("--export", export, *CITE)
        draft = self.invoke(*args, vault=vault)["draft"]
        line = draft["line"]
        source, = line["sources"]
        command = [sys.executable, EXAMPLES / "capture/capture.py", "--binary", BINARY,
                   "--root", self.root, "--as", "person:alex", "--json", "--vault", draft["vault"],
                   "--note", draft["note"], "--category", line["category"], "--source", source["title"],
                   "--at", source["at"], "--", line["text"]]
        before = snapshot(self.root / "vaults")
        cancelled = subprocess.run(command, env=self.env, input="no\n", capture_output=True, text=True)
        self.assertEqual(json.loads(cancelled.stdout)["outcome"], "cancelled")
        self.assertEqual(snapshot(self.root / "vaults"), before)
        self.assertEqual(self.invoke(*args, vault=vault)["draft"], draft)
        saved = subprocess.run(command, env=self.env, input="yes\n", capture_output=True, text=True,
                               check=True)
        receipt = json.loads(saved.stdout)
        self.assertEqual((receipt["outcome"], receipt["vault"], receipt["differs"]),
                         ("written", vault, []))
        self.assertEqual(self.invoke(*args, vault=vault, error=True), {"status": "stale"})

    def test_requires_one_exact_source_message(self):
        self.note.write_text("CONFIDENTIAL\n\nFirst line\nsecond line\n")
        selection = self.invoke()["passages"][1]["preview"]
        preview = ("--preview", selection)
        for path in (run.NOTE, "../" + SOURCE, run.SOURCE):
            self.assertEqual(self.invoke(*preview, "--source", path, "--at", "m2", error=True),
                             {"status": "invalid_source"})
        source = self.vault / SOURCE
        line = "m2 First line second line"
        for wrong in (line + " except today.", line + "\nm2 CONFIDENTIAL", line.replace("m2", "m20")):
            source.write_text(wrong)
            self.assertEqual(self.invoke(*preview, *CITE, error=True), {"status": "invalid_source"})
        source.write_text(line)
        review = self.invoke(*preview, *CITE)
        result = self.invoke("--export", review["export"], *CITE)
        self.assertEqual(result["draft"]["line"]["text"], "First line second line")
        self.assertNotIn("CONFIDENTIAL", json.dumps(result))
        empty = self.stub("search", dict(vaults=["org"], hits=[], more=False))
        self.assertEqual(self.invoke("--export", review["export"], *CITE, binary=empty, error=True),
                         {"status": "incomplete_search"})

    def test_rejects_metadata_and_oversize_text(self):
        for text in ("Text (by:scout 2026-01-01)", "Text #inferred", "Text #stated", "Text #hunch",
                     "Text [[other]]", "Text @effective:2026", "Text src:other", "Text (2026-01-01)",
                     "Text (unsourced - owner fiat, meeting)", "See code://repo/file@" + "a" * 40,
                     "x" * 2001):
            self.note.write_text(text)
            (self.vault / SOURCE).write_text("m2 " + text)
            selection = self.invoke()["passages"][0]["preview"]
            self.assertEqual(self.invoke("--preview", selection, *CITE, error=True),
                             {"status": "unsupported_text"})

    def test_cited_copy_on_later_page(self):
        (self.vault / "sources/extra.md").write_text("Filler\n" * 110)
        (self.vault / SOURCE).write_text("m2 " + PASSAGE)
        token = self.invoke()["passages"][0]["preview"]
        export = self.invoke("--preview", token, *CITE)["export"]
        # Only test setup writes. Capture the same text in a different derived note.
        args = dict(vault="org", note="zz-saved.md", title="Saved", observations=[
            dict(text=PASSAGE, category="fact", provenance="stated",
                 sources=[dict(title=run.SOURCE, at="m4")])])
        subprocess.run([BINARY, "call", "--root", self.root, "--as", "person:alex",
                        "note_append", json.dumps(args)], env=self.env, check=True,
                       stdout=subprocess.DEVNULL)
        self.sync()
        for rebuild in (False, True):
            if rebuild:
                shutil.rmtree(self.root / "index")
            item, = self.invoke()["passages"]
            self.assertEqual(item, {"lines": [6, 6], "search": "missing", "evidence": "captured"})
            self.assertEqual(self.invoke("--preview", token, error=True), {"status": "stale"})
            self.assertEqual(self.invoke("--export", export, *CITE, error=True), {"status": "stale"})

    def test_changed_and_selected_paragraph(self):
        self.note.write_text("# Heading\n\nCONFIDENTIAL\n\nFirst line\nsecond line\n"
                             "\n~~~\nCONFIDENTIAL\n~~~\n")
        self.sync()
        first, second = self.invoke()["passages"]
        self.assertEqual(first["lines"], [3, 3])
        self.assertEqual(second["lines"], [5, 6])
        args = ["--preview", second["preview"]]
        review = self.invoke(*args)
        self.assertEqual(review["draft"]["text"], "First line\nsecond line")
        self.assertNotIn("CONFIDENTIAL", json.dumps(review))
        self.note.write_text(self.note.read_text().replace("First", "Third"))
        self.assertEqual(self.invoke(*args, error=True), {"status": "stale"})
        self.assertNotEqual(self.invoke()["passages"][1]["preview"], second["preview"])

    def test_horizontal_rule_inline_and_indented_code(self):
        for line in ("---", "```foo``` is inline code.", "    ~~~"):
            self.note.write_text(f"{line}\n\n{PASSAGE}\n")
            last = self.invoke()["passages"][-1]
            self.assertEqual(last["lines"], [3, 3])
            self.assertIn("preview", last)
        self.note.write_text(f"\ufeff--- \ntitle: CONFIDENTIAL\n...\n{PASSAGE}\n")
        item, = self.invoke()["passages"]
        self.assertEqual(item["lines"], [4, 4])

    def test_prose_between_dividers(self):
        for end in ("---", "..."):
            self.note.write_text(f"---\n\n{PASSAGE}\n\n{end}\n")
            item, = self.invoke()["passages"]
            self.assertEqual(item["lines"], [3, 3])
            self.assertEqual(self.invoke("--preview", item["preview"])["draft"]["text"], PASSAGE)

    def test_labeled_prose_between_dividers(self):
        for label in ("Note", "Summary", "Title", "note"):
            text = f"{label}: {PASSAGE}"
            self.note.write_text(f"---\n{text}\n---\n")
            item, = self.invoke()["passages"]
            self.assertEqual(item["lines"], [2, 2])
            self.assertEqual(self.invoke("--preview", item["preview"])["draft"]["text"], text)
        self.note.write_text(f"---\n  title: CONFIDENTIAL\n{PASSAGE}\n---\n")
        item, = self.invoke()["passages"]
        self.assertEqual(item["lines"], [3, 3])

    def test_unverified_citation_and_longer_statement(self):
        other = self.vault / "other.md"
        other.write_text(f"- [fact] {PASSAGE} On Fridays only. #stated src:[[{run.SOURCE}]]\n")
        token = self.invoke()["passages"][0]["preview"]
        for embedded in ("#stated", "src:[[old.md]]"):
            longer = f"{PASSAGE} {embedded} was retracted."
            other.write_text(f"- [fact] {longer} #stated src:[[{run.SOURCE}]]\n")
            self.note.write_text(f"{PASSAGE}\n\n{longer}\n")
            short, full = self.invoke()["passages"]
            self.assertIn("preview", short)
            self.assertEqual(full["evidence"], "unverified")
        self.note.write_bytes(run.ORIGINAL)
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
        token = self.invoke()["passages"][0]["preview"]
        self.assertEqual(self.invoke("--preview", token, actor="person:bob", error=True),
                         {"status": "stale"})
        secret = self.root / "vaults/person/bob/CONFIDENTIAL.md"
        secret.parent.mkdir(parents=True)
        secret.write_text("CONFIDENTIAL\n")
        for vault in ("person/bob", "org", "*"):
            self.assertEqual(self.invoke(vault=vault, note=secret.name, error=True),
                             {"status": "unavailable"})
        self.note.write_text("CONFIDENTIAL\n" * 2001)
        self.assertEqual(self.invoke(error=True), {"status": "incomplete_read"})

    def stub(self, tool, response):
        fake = self.root.parent / "stub"
        fake.write_text(
            "#!/usr/bin/env python3\nimport os, sys\n"
            f"if sys.argv[-2] == {tool!r}:\n"
            "    print('CONFIDENTIAL', file=sys.stderr)\n"
            f"    print({json.dumps(response)!r})\n"
            "else:\n"
            f"    os.execv({str(BINARY)!r}, [{str(BINARY)!r}, *sys.argv[1:]])\n")
        fake.chmod(0o700)
        return fake

    def test_status_diagnostics_do_not_block_authorized_reads(self):
        status = json.loads(subprocess.check_output(
            [BINARY, "call", "--root", self.root, "--as", "person:alex", "status",
             '{"verbosity":"detailed"}'], env=self.env))
        status["repos"] = [dict(repo="test/repo", ref="main", lag_seconds=None,
                                sync_error=dict(message="CONFIDENTIAL", since="2026-12-01T00:00:00Z"))]
        status["totals"].update(repos=1, behind=1)
        self.assertEqual(self.invoke(binary=self.stub("status", status)), self.invoke())
        for malformed in ("CONFIDENTIAL", {"message": "CONFIDENTIAL"}, None):
            broken = dict(status, repos=[dict(status["repos"][0], sync_error=malformed)])
            self.assertEqual(self.invoke(binary=self.stub("status", broken), error=True),
                             {"status": "unavailable"})
        status["server"]["config_error"] = "CONFIDENTIAL"
        self.assertEqual(self.invoke(binary=self.stub("status", status)), self.invoke())
        status["vault"]["skipped"]["unreadable"] = 1
        self.assertEqual(self.invoke(binary=self.stub("status", status), error=True),
                         {"status": "incomplete_search"})
        status["vault"]["skipped"]["unreadable"] = 0
        status["server"]["vaults"].remove("org")
        status["server"]["write_vaults"].remove("org")
        self.assertEqual(self.invoke(binary=self.stub("status", status), error=True),
                         {"status": "unavailable"})

    def test_incomplete_search_never_offers_a_draft(self):
        self.note.write_text("CONFIDENTIAL\n")
        token = self.invoke()["passages"][0]["preview"]
        code = dict(scope="code", score=1, loc=dict(repo="test/repo", path="file",
                                                   commit="a" * 40, lines=[1, 1]))
        for flag in ({"more": True}, {"partial": [{"vault": "org", "note": run.NOTE}]},
                     {"partial": [{"repo": "test/repo"}]}, {"hits": [code]},
                     {"skipped": [{"scope": "notes", "filter": "path"}]},
                     {"unindexed": {"notes": True}}, {"match": "partial", "words": 2},
                     {"cut": True}, {"hits": [{"cut": True}]}, {"vaults": []}):
            page = dict({"vaults": ["org"], "hits": [], "more": False}, **flag)
            if "skipped" in flag:
                del page["vaults"]
            self.assertEqual(self.invoke("--preview", token, binary=self.stub("search", page), error=True),
                             {"status": "incomplete_search"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    options, rest = parser.parse_known_args()
    BINARY = options.binary.resolve()
    unittest.main(argv=[sys.argv[0], *rest])
