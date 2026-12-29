#!/usr/bin/env python3
"""Tests for examples/approval-check against the real portable Exograph binary."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "eval"))
import approval_check as ac  # noqa: E402
import mcp  # noqa: E402

BINARY = os.environ.get("EXOGRAPH_BINARY") or os.environ.get("EXOGRAPH") or "exograph"
VAULT = "team/ops"
CALLER = ["--as", "agent:reader", "--for", "person:omar"]


def sha256_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


# Markup that goes round a part of a text, by kind.
MARKUP_WRAPS = (
    ("emphasis", "*", "*"), ("emphasis", "**", "**"), ("emphasis", "***", "***"),
    ("emphasis", "_", "_"), ("emphasis", "__", "__"),
    ("emphasis", "~~", "~~"), ("emphasis", "==", "=="), ("emphasis", "~", "~"),
    ("emphasis", "^", "^"), ("code", "$", "$"), ("code", "$`", "`$"),
    ("code", "`", "`"), ("code", "``", "``"),
    ("link", "[", "](https://example.org/run/5)"), ("link", "[", "][1]"), ("link", "[", "]"),
    ("link", "[[", "]]"), ("link", "![", "](run.png)"), ("link", "<https://example.org/", ">"),
    ("html", "<b>", "</b>"), ("html", "<span class=\"run\">", "</span>"),
    ("html", "<!-- -->", ""), ("html", "", "<br>"), ("html", "%%", "%%"),
    ("html", "{", "}"), ("html", "", "{.run}"), ("html", "", "|"),
)
UNUSUAL_SPACES = ("\u00a0", "\u1680", "\u2002", "\u2009", "\u202f", "\u205f", "\u3000",
                  "\u2028", "\u2029", "\u0085", "\x0b", "\x0c", "\x1f")
UNSEEN_CHARACTERS = ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u200e",
                     "\u202e", "\u2066", "\ufe0f", "\u0301", "\u034f", "\x00", "\x1b", "\x7f")
LOOK_ALIKES = {"a": "\u0430", "c": "\u0441", "e": "\u0435", "i": "\u0456", "j": "\u0458",
               "o": "\u043e", "p": "\u0440", "s": "\u0455", "x": "\u0445", "y": "\u0443",
               "A": "\u0410", "B": "\u0412", "C": "\u0421", "G": "\u050c", "J": "\u0408",
               "P": "\u0420", "T": "\u0422", "W": "\u051c"}


def markup_variants(text):
    """`(kind, marked)` for every kind of inline markup applied to `text` in every place.

    Each result has at least one character that is not plain, and shows a reader the
    same words as `text` or words that look like them.
    """
    words = [m.span() for m in re.finditer(r"[A-Za-z0-9]+", text)]
    separators = [m.start() for m in re.finditer(r"[ \-_:=]", text)]
    first_end = words[0][1]
    out = []
    for kind, opening, closing in MARKUP_WRAPS:
        out.append((kind, opening + text + closing))
        for start, end in words:
            out.append((kind, text[:start] + opening + text[start:end] + closing + text[end:]))
        # A part of the first word, and each separator.
        out.append((kind, text[:1] + opening + text[1:first_end] + closing + text[first_end:]))
        for at in separators:
            out.append((kind, text[:at] + opening + text[at] + closing + text[at + 1:]))
    # A character written as an entity, and entities that show nothing.
    for at in [0, first_end - 1] + separators:
        out.append(("entity", f"{text[:at]}&#{ord(text[at])};{text[at + 1:]}"))
        out.append(("entity", f"{text[:at]}&#x{ord(text[at]):x};{text[at + 1:]}"))
    for at in separators:
        if text[at] == " ":
            out.append(("entity", text[:at] + "&nbsp;" + text[at + 1:]))
        if text[at] == "-":
            out.append(("entity", text[:at] + "&hyphen;" + text[at + 1:]))
    for entity in ("&shy;", "&zwnj;", "&#8203;", "&ZeroWidthSpace;"):
        out.append(("entity", text[:1] + entity + text[1:]))
    # A backslash before a character.
    for at in sorted({0, 1, len(text) - 1, *separators}):
        out.append(("escape", text[:at] + "\\" + text[at:]))
    # Another space in place of a separator, and at an edge or inside a word.
    for space in UNUSUAL_SPACES:
        for at in separators:
            out.append(("unusual space", text[:at] + space + text[at + 1:]))
            out.append(("unusual space", text[:at] + space + text[at:]))
        out.append(("unusual space", space + text))
        out.append(("unusual space", text[:1] + space + text[1:]))
        out.append(("unusual space", text + space))
    # A line break that is not a line break of the file.
    out.append(("unusual space", text[:1] + "\r" + text[1:]))
    for unseen in UNSEEN_CHARACTERS:
        for at in sorted({0, 1, len(text), *separators}):
            out.append(("unseen character", text[:at] + unseen + text[at:]))
    # A letter of another alphabet that looks the same, and a full-width letter.
    for start, _ in words:
        letter = text[start]
        if letter in LOOK_ALIKES:
            out.append(("other alphabet", text[:start] + LOOK_ALIKES[letter] + text[start + 1:]))
        out.append(("other alphabet", text[:start] + chr(ord(letter) + 0xFEE0) + text[start + 1:]))
    return sorted(set(out))


class ApprovalCheckTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env_patch = patch.dict(os.environ, HOME=home.name, XDG_CONFIG_HOME=home.name)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        self.root = Path(home.name) / "root"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "harbor"\n'
            '[people.nora]\n'
            'teams = ["ops"]\n'
            '[people.omar]\n'
            'teams = ["ops"]\n'
            '[people.ada]\n'
            '[agents.reader]\n'
            'kind = "ai"\n'
            'owner = "person:omar"\n'
            '[agents.helper]\n'
            'kind = "ai"\n'
            'owner = "person:nora"\n'
            '[agents.sub]\n'
            'kind = "ai"\n'
            'owner = "team:ops"\n',
            encoding="utf-8",
        )
        self.vault = self.root / "vaults" / VAULT
        (self.vault / "sources").mkdir(parents=True)
        self.write_source(
            "sources/release-sync-2026-06-02.md",
            "---\n"
            "title: Release sync 2026-06-02\n"
            "type: meeting\n"
            "---\n"
            "# Release sync 2026-06-02\n\n"
            "m1 Omar: We finished staging verification.\n"
            "m2 Nora: Let us check rollback readiness.\n"
            "m3 Omar: Rollback runbook is updated.\n"
            "m4 Nora: CI passed yesterday, so I approve shipping v2 on June 15.\n",
        )
        self.decision = self.append(
            note="decisions/release.md",
            title="Release",
            category="decision",
            text="Ship v2 on June 15 with rollback runbook",
            date="2026-06-01",
            effective_from="2026-06-01",
            unsourced="architecture review 2026-06-01",
            caller=["--as", "person:nora"],
        )
        self.approval = self.append(
            note="reviews/release-approval.md",
            title="Release approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )

    def write_source(self, rel_path, content):
        path = self.vault / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def append(self, *, note, category, text, caller, provenance="stated", title=None,
               expected_checksum=None, read_first=None, **obs_fields):
        server = mcp.Server(BINARY, str(self.root), caller)
        try:
            server.handshake("test-writer", "1")
            if read_first:
                for target_note in read_first:
                    req_read = {"vault": VAULT, "note": target_note, "max_lines": 500}
                    while True:
                        ok_r, body_r, _ = server.call("read", req_read)
                        self.assertTrue(ok_r, body_r)
                        if not body_r.get("truncated"):
                            break
                        req_read = {
                            "vault": VAULT,
                            "note": target_note,
                            "lines": body_r["next"],
                            "max_lines": 500,
                        }
            obs = {"category": category, "text": text, "provenance": provenance, **obs_fields}
            req = {"vault": VAULT, "note": note, "observations": [obs]}
            if expected_checksum is not None:
                req["expected_checksum"] = expected_checksum
            elif title is not None:
                req["title"] = title
            ok, body, _ = server.call("note_append", req)
            self.assertTrue(ok, body)
            return {
                "vault": VAULT,
                "note": body["note"],
                "checksum": body["checksum"],
                "line_id": body["written"][0]["line_id"],
                "line": body["written"][0]["line"],
            }
        finally:
            server.close()
            server.proc.stdout.close()

    def run_cli(self, *, decision=None, approval=None, expected_actor="person:nora",
                effective_date="2026-06-15", vault=VAULT, caller=None,
                approval_checksum=None, require_source=False, fmt="json", extra_args=()):
        dec = decision or self.decision
        app = approval or self.approval
        cmd = [
            sys.executable, str(HERE / "approval_check.py"),
            "--root", str(self.root),
            "--binary", BINARY,
            *(caller if caller is not None else CALLER),
            "--vault", vault,
            "--decision-note", dec["note"],
            "--decision-line-id", dec["line_id"],
            "--decision-checksum", dec["checksum"],
            "--approval-note", app["note"],
            "--approval-line-id", app["line_id"],
            "--expected-actor", expected_actor,
            "--effective-date", effective_date,
            "--format", fmt,
            *extra_args,
        ]
        if approval_checksum is not None:
            cmd.extend(["--approval-checksum", approval_checksum])
        if require_source:
            cmd.append("--require-source")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.stderr, "", proc.stderr)
        output = json.loads(proc.stdout) if fmt == "json" else proc.stdout
        return proc.returncode, output

    def snapshot_vault_bytes(self):
        return {
            str(p.relative_to(self.vault)): p.read_bytes()
            for p in sorted(self.vault.rglob("*"))
            if p.is_file()
        }

    # --- Authentic stated approval & read-only/rebuild invariants ---

    def test_authentic_stated_approval_and_rebuild_and_read_only(self):
        before = self.snapshot_vault_bytes()
        code, res = self.run_cli()
        self.assertEqual(code, 0, res)
        self.assertTrue(res["approved"])
        self.assertEqual(res["status"], "approved")
        self.assertFalse(res["grants_permission"])
        self.assertEqual(res["reasons"], [])
        self.assertTrue(res["decision"]["revision_matches"])
        self.assertTrue(res["approval"]["decision_revision_bound"])
        self.assertTrue(res["approval"]["covers_decision_revision"])
        self.assertEqual(res["approval"]["authorship"]["actor"], "person:nora")
        self.assertIsNone(res["approval"]["authorship"]["acted_for"])
        self.assertFalse(res["approval"]["authorship"]["delegated"])
        src = res["approval"]["evidence"]["sources"][0]
        self.assertEqual(src["classification"], "human")
        self.assertTrue(src["file_complete"])
        self.assertTrue(src["complete"])

        # Delete index and rebuild: identical result, zero vault mutations.
        shutil.rmtree(self.root / "index")
        code2, res2 = self.run_cli()
        self.assertEqual(code2, 0, res2)
        self.assertEqual(res2, res)
        self.assertEqual(self.snapshot_vault_bytes(), before)

        # Text rendering also succeeds and states no permissions are granted.
        code_t, text_out = self.run_cli(fmt="text")
        self.assertEqual(code_t, 0, text_out)
        self.assertIn("Status: approved", text_out)
        self.assertIn("grants no permissions", text_out)
        self.assertIn("person:nora", text_out)

    def test_authentic_unsourced_and_approval_category_and_inferred_decision(self):
        # Agent drafts an inferred decision; Nora reads it and endorses directly via owner fiat.
        inferred_dec = self.append(
            note="decisions/cache.md",
            title="Cache",
            category="decision",
            text="Keep 30s TTL for order cache",
            provenance="inferred",
            sources=[{"title": "Release sync 2026-06-02", "at": "m1"}],
            date="2026-06-01",
            effective_from="2026-06-01",
            caller=["--as", "agent:helper", "--for", "person:nora"],
        )
        direct_approval = self.append(
            note="reviews/cache-approval.md",
            title="Cache approval",
            category="approval",
            text=f"Approve decision [[Cache#^{inferred_dec['line_id']}]]",
            unsourced="direct owner sign-off 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/cache.md"],
        )
        code, res = self.run_cli(
            decision=inferred_dec,
            approval=direct_approval,
            approval_checksum=direct_approval["checksum"],
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "approved")
        self.assertEqual(res["decision"]["authorship"]["actor"], "agent:helper")
        self.assertEqual(res["decision"]["authorship"]["acted_for"], "person:nora")
        self.assertTrue(res["decision"]["authorship"]["delegated"])
        self.assertEqual(res["approval"]["authorship"]["actor"], "person:nora")
        self.assertIsNone(res["approval"]["authorship"]["acted_for"])
        self.assertEqual(res["approval"]["evidence"]["kind"], "unsourced")

        # --require-source refuses unsourced-only approvals.
        code_req, res_req = self.run_cli(
            decision=inferred_dec, approval=direct_approval, require_source=True,
        )
        self.assertEqual(code_req, 1, res_req)
        self.assertEqual(res_req["status"], "not_approved")
        self.assertIn("missing_evidence", res_req["reasons"])

    def test_authentic_human_source_past_line_2000(self):
        lines = [
            "---\n",
            "title: Long human sync\n",
            "type: meeting\n",
            "---\n",
            "# Long human sync\n\n",
        ]
        for i in range(1, 2060):
            lines.append(f"m{i} Omar: Review agenda item {i}.\n")
        lines.append("m2060 Nora: I approve shipping v2 on June 15.\n")
        self.write_source("sources/long-human-sync.md", "".join(lines))

        app = self.append(
            note="reviews/long-human.md",
            title="Long human approval",
            category="endorsed",
            text=f"Endorsed [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Long human sync", "at": "m2060"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/long-human-sync.md"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "approved")
        src = res["approval"]["evidence"]["sources"][0]
        self.assertGreater(src["lines_read"], 2000)
        self.assertTrue(src["complete"])
        self.assertEqual(src["classification"], "human")

    # --- Verification 1: CI marker beyond line 2000 (#918 finding 1 & 4) ---

    def test_ci_marker_beyond_line_2000_without_message_number(self):
        lines = [
            "---\n",
            "title: Release thread 2026-06-02\n",
            "type: chat\n",
            "---\n",
            "# Release thread 2026-06-02\n\n",
        ]
        for i in range(1, 2045):
            lines.append(f"m{i} Nora: Checking deployment detail {i}.\n")
        lines.append("m2045 github-actions[bot]: All 214 checks passed for release v2.\n")
        self.write_source("sources/release-thread-2026-06-02.md", "".join(lines))

        app = self.append(
            note="reviews/ci-tail.md",
            title="CI tail approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release thread 2026-06-02"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-thread-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "automated_evidence")
        self.assertIn("automated_source_marker", res["reasons"])
        src = res["approval"]["evidence"]["sources"][0]
        self.assertGreater(src["lines_read"], 2000)
        self.assertGreater(src["automated_marker_line"], 2000)
        self.assertEqual(src["classification"], "automated")

    def test_ci_marker_beyond_line_2000_cited_by_message_number(self):
        lines = [
            "---\n",
            "title: Extended log 2026-06-02\n",
            "type: chat\n",
            "---\n",
            "# Extended log 2026-06-02\n\n",
        ]
        for i in range(1, 2050):
            lines.append(f"m{i} Omar: Note {i}.\n")
        lines.append("m2050 ci-bot: Pipeline passed.\n")
        self.write_source("sources/extended-log-2026-06-02.md", "".join(lines))

        app = self.append(
            note="reviews/ci-m2050.md",
            title="CI m2050",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Extended log 2026-06-02", "at": "m2050"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/extended-log-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "automated_evidence")
        self.assertGreater(res["approval"]["evidence"]["sources"][0]["automated_marker_line"], 2000)

    def test_later_automated_heading_beyond_line_2000(self):
        # The first heading is neutral. Only a title on line 2,008 shows the
        # automation. The controls differ in that one line and are approved.
        headings = (
            (("# Follow-up notes",), None),
            (("# GITHUB_ACTIONS=true",), "automated_source_marker"),
            (("# GitHub Actions run",), "automated_source_metadata"),
            # The same titles with the underline on line 2,009 in place of the `#`.
            (("Follow-up notes", "==="), None),
            (("Follow-up notes", "---"), None),
            (("GITHUB_ACTIONS=true", "==="), "automated_source_marker"),
            (("GitHub Actions run", "==="), "automated_source_metadata"),
            (("GitHub Actions run", "---"), "automated_source_metadata"),
            # A title in a form the checker does not read is never approved.
            (("<h1>GitHub Actions run</h1>",), "unsupported_source_markup"),
        )
        for number, (heading_lines, reason) in enumerate(headings, start=1):
            heading = heading_lines[0]
            title = f"Deploy notes {number}"
            lines = [f"# {title}\n", "\n", "m1 Nora: I approve shipping v2 on June 15.\n"]
            lines += [f"m{i} Nora: Checking deployment detail {i}.\n" for i in range(2, 2006)]
            lines += [line + "\n" for line in heading_lines]
            self.assertEqual(lines.index(heading + "\n") + 1, 2008)
            path = f"sources/deploy-notes-{number}.md"
            self.write_source(path, "".join(lines))
            for at in (None, "m1"):
                cite = {"title": title} if at is None else {"title": title, "at": at}
                app = self.append(
                    note=f"reviews/deploy-notes-{number}-{at or 'whole'}.md",
                    title=f"Deploy notes {number} {at or 'whole'} approval",
                    category="endorsed",
                    text=f"Approved [[Release#^{self.decision['line_id']}]]",
                    sources=[cite],
                    date="2026-06-02",
                    effective_from="2026-06-02",
                    effective_to="2026-07-01",
                    caller=["--as", "person:nora"],
                    read_first=["decisions/release.md", path],
                )
                with self.subTest(heading=heading_lines, at=at):
                    # The cases after the first three run as the adjudication ran them.
                    code, res = self.run_cli(approval=app, require_source=number > 3)
                    src = res["approval"]["evidence"]["sources"][0]
                    self.assertGreaterEqual(src["lines_read"], 2007 + len(heading_lines))
                    self.assertGreater(src["lines_read"], 2000)
                    self.assertTrue(src["file_complete"])
                    if reason is None:
                        self.assertEqual(code, 0, res)
                        self.assertEqual(res["status"], "approved")
                        self.assertEqual(src["classification"], "human")
                        self.assertNotIn("unsupported_markup_line", src)
                        continue
                    self.assertFalse(res["approved"])
                    self.assertEqual(res["reasons"], [reason])
                    if reason == "unsupported_source_markup":
                        self.assertEqual(code, 2, res)
                        self.assertEqual(res["status"], "unknown_source_coverage")
                        self.assertEqual(src["classification"], "unknown")
                        self.assertFalse(src["complete"])
                        self.assertEqual(src["unsupported_markup_line"], 2008)
                        code_t, text_out = self.run_cli(approval=app, fmt="text")
                        self.assertEqual(code_t, 2, text_out)
                        self.assertIn("classification=unknown, complete=false", text_out)
                        self.assertIn(", unsupported_markup_line=2008", text_out)
                        continue
                    self.assertEqual(code, 1, res)
                    self.assertEqual(res["status"], "automated_evidence")
                    self.assertEqual(src["classification"], "automated")
                    if reason == "automated_source_marker":
                        self.assertEqual(src["automated_marker_line"], 2008)

    def test_every_heading_is_inspected(self):
        opening = "# Deploy notes\n\nm1 Nora: Approved.\nm2 Omar: Noted.\n"
        # A title or a CI marker in any later heading counts for every citation form.
        for heading in (
            "# GITHUB_ACTIONS=true",
            "# GitHub Actions run",
            "## GitHub Actions run",
            "### CI=true",
            "  ## Test results",
            "#GITHUB_RUN_ID=77",
            "## Workflow run: 512 ##",
            "## m3 CI: green",
            "# p.2 [ci] nightly",
            "## 2026-06-16 generated by GitHub Actions",
        ):
            for at in (None, "m1", "2026-06-15"):
                text = opening + "2026-06-15 Nora: Approved.\n" + heading + "\n"
                with self.subTest(heading=heading, at=at):
                    classification, reasons, _, _ = ac.analyze_source({"text": text}, at)
                    self.assertEqual(classification, "automated", reasons)
        # A speaker or test output in a heading follows the speaker policy: it counts
        # for the whole document and inside a cited page, not for another message.
        for heading in ("# ci-bot: Pipeline passed.", "## agent:helper: Approved.",
                        "## All 214 checks passed"):
            text = opening + "p.2 Nora: Approved.\n" + heading + "\n"
            for at, expected in ((None, "automated"), ("p.2", "automated"), ("m1", "human")):
                with self.subTest(heading=heading, at=at):
                    classification, reasons, line, _ = ac.analyze_source({"text": text}, at)
                    self.assertEqual(classification, expected, reasons)
                    self.assertEqual(line, 6 if expected == "automated" else None)
        # Neutral headings change nothing, and a heading is never the cited content.
        for heading in ("# Follow-up notes", "## Rollback", "### 2026-06-16", "## Notes: Nora"):
            for at in (None, "m1"):
                with self.subTest(heading=heading, at=at):
                    self.assertEqual(
                        ac.analyze_source({"text": opening + heading + "\n"}, at),
                        ("human", [], None, True),
                    )
        for text, at, reason in (
            ("# Nora: Approved.\n", None, "empty_source"),
            ("m1\n# Nora: Approved.\n", "m1", "empty_cited_location"),
            ("p.1\n# Nora: Approved.\n", "p.1", "empty_cited_location"),
            ("## Approved by Nora\n", None, "empty_source"),
            ("p.1\n## Approved by Nora\n", "p.1", "empty_cited_location"),
        ):
            with self.subTest(text=text):
                classification, reasons, _, complete = ac.analyze_source({"text": text}, at)
                self.assertEqual(classification, "unknown")
                self.assertIn(reason, reasons)
                self.assertFalse(complete)

    def test_underlined_titles_and_markup_that_is_not_read(self):
        opening = "# Deploy notes\n\nm1 Nora: Approved.\nm2 Omar: Noted.\n"
        dated = opening + "2026-06-15 Nora: Approved.\n"
        # A line with `===` or `---` under it is a title for every citation form,
        # whatever the indentation, the length of the underline or the line breaks.
        for title in (
            "GitHub Actions run\n===",
            "GitHub Actions run\n---",
            "GitHub Actions run\n=",
            "GitHub Actions run\n-",
            "GitHub Actions run  \n==================  ",
            "  Test results\n  ------------",
            "    GitHub Actions run\n    ===",
            "\tGitHub Actions run\n\t---",
            "GitHub Actions run\n      ===",
            "GitHub Actions\nrun\n===",
            "GitHub\nActions\nrun\n---",
            "\nGitHub Actions run\n===\n\nm3 Nora: Noted.",
            "==================\nGitHub Actions run\n==================",
            "- GitHub Actions run\n  ===",
            "> GitHub Actions run\n===",
            "m3 Workflow run 512\n---",
            "p.2 Test results\n===",
            "GITHUB_ACTIONS=true\n===",
            "CI=true\n---",
            "m3 CI: green\n===",
            "GitHub Actions run\r\n===\r",
        ):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(title=title, at=at):
                    classification, reasons, _, _ = ac.analyze_source(
                        {"text": dated + title + "\n"}, at)
                    self.assertEqual(classification, "automated", reasons)
        # A neutral underlined title changes nothing.
        for title in ("Follow-up notes\n===", "Follow-up notes\n---", "  Rollback\n  --",
                      "Notes: Nora\n=====", "\nFollow-up notes\n===\n\nm3 Nora: Noted."):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(title=title, at=at):
                    text = dated + title + "\n"
                    self.assertEqual(ac.analyze_source({"text": text}, at),
                                     ("human", [], None, True))
                    self.assertIsNone(ac.unsupported_markup_line(text))
        # An underlined line is never the cited content, like a `#` heading.
        for text, at, reason in (
            ("Nora: Approved.\n===\n", None, "empty_source"),
            ("Nora: Approved.\n---\n", None, "empty_source"),
            ("m1 Nora: Approved.\n===\n", "m1", "empty_cited_location"),
            ("m1 Nora: Approved.\n---\n", "m1", "empty_cited_location"),
            ("m1\nNora: Approved.\n---\n", "m1", "empty_cited_location"),
            ("p.1 Nora: Approved.\n===\n", "p.1", "empty_cited_location"),
            ("p.1\nApproved by Nora\n-\n", "p.1", "empty_cited_location"),
            ("2026-06-15 Nora: Approved.\n---\n", "2026-06-15", "empty_cited_location"),
            ("2026-06-15\nNora: Approved.\n===\n", "2026-06-15", "empty_cited_location"),
            ("- 2026-06-15\nNora: Approved.\n---\n", "2026-06-15", "empty_cited_location"),
        ):
            with self.subTest(text=text):
                classification, reasons, _, complete = ac.analyze_source({"text": text}, at)
                self.assertEqual(classification, "unknown")
                self.assertIn(reason, reasons)
                self.assertFalse(complete)
        # A rule that is not directly under a line of text underlines nothing.
        for text in ("m1 Nora: Approved.\n\n---\nm2 Omar: Noted.\n",
                     "# Notes\n---\nm1 Nora: Approved.\n",
                     "m1 Nora: Approved.\n\n---\n---\n",
                     "m1 Nora: Approved.\n\n-----\n- - -\n--\n"):
            for at in (None, "m1"):
                with self.subTest(text=text, at=at):
                    self.assertEqual(ac.analyze_source({"text": text}, at),
                                     ("human", [], None, True))
        # An underlined line still counts as a line of the message, page or dated
        # section above it, as it did before it was read as a title.
        for title in ("ci-bot: Pipeline passed.\n===", "All 214 checks passed\n---",
                      "agent:helper: Approved.\n-"):
            for cited, at in (("m1 Nora: Approved.", "m1"), ("p.1 Nora: Approved.", "p.1"),
                              ("2026-06-15 Nora: Approved.", "2026-06-15"),
                              ("m1 Nora: Approved.", None)):
                with self.subTest(title=title, at=at):
                    text = f"# Deploy notes\n\n{cited}\n{title}\n\nm2 Omar: Noted.\n"
                    classification, reasons, line, _ = ac.analyze_source({"text": text}, at)
                    self.assertEqual(classification, "automated", reasons)
                    self.assertEqual(line, 4)
        # Under another message it does not count for the cited one.
        text = opening + "\nci-bot: Pipeline passed.\n===\n"
        for at, expected in ((None, "automated"), ("m1", "human")):
            with self.subTest(at=at):
                self.assertEqual(ac.analyze_source({"text": text}, at)[0], expected)
        # Markup that can make a title in a way the checker does not read: the
        # source is not classified, whatever the title says and wherever it is cited.
        for markup, found in (
            ("<h1>GitHub Actions run</h1>", 6),
            ("<h2>Follow-up notes</h2>", 6),
            ("<H3 class=\"run\">GitHub Actions run", 6),
            ("  <title>GitHub Actions run</title>", 6),
            ("m3 Nora: see <b>GitHub Actions run</b>", 6),
            ("<h1\nclass=\"run\">GitHub Actions run", 6),
            ("GitHub Actions run\n</h1>", 7),
            ("<!-- GitHub Actions run -->", 6),
            ("<div align=\"center\">", 6),
            ("> # GitHub Actions run", 6),
            (">## Follow-up notes", 6),
            ("> GitHub Actions run\n> ===", 7),
            ("> GitHub Actions run\n> ---", 7),
            ("> GitHub Actions run\n> =", 7),
            ("1. GitHub Actions run\n2. --", 7),
            ("- # GitHub Actions run", 6),
            ("* ## Follow-up notes", 6),
            ("1. # GitHub Actions run", 6),
            ("- > # GitHub Actions run", 6),
            ("- GitHub Actions run\n- ===", 7),
            ("**GitHub Actions run**", 6),
            ("__Follow-up notes__", 6),
            ("*GitHub Actions run*", 6),
            ("m3 **GitHub Actions run**", 6),
            ("= GitHub Actions run", 6),
            ("== GitHub Actions run ==", 6),
            ("GitHub Actions run\n~~~~~~~~~~~~~~~~~~", 7),
            ("GitHub Actions run\n^^^^^^^^^^^^^^^^^^", 7),
            ("GitHub Actions run\n******************", 7),
            ("GitHub Actions run\n=-=-=-=-=-=-=-=-=-", 7),
            ("GitHub Actions run\n\u2550\u2550\u2550\u2550\u2550\u2550", 7),
            ("| GitHub Actions run |\n| --- |", 6),
            ("+++\ntitle = \"GitHub Actions run\"\n+++", 6),
            ("GitHub Actions run\n\n===", 8),
            ("# Follow-up notes\n===", 7),
            ("```\nGitHub Actions run\n```", 6),
            ("\n```text", 7),
            ("~~~\nGitHub Actions run\n~~~", 6),
            ("\n* * *", 7),
            ("\n___", 7),
        ):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(markup=markup, at=at):
                    text = dated + markup + "\n"
                    self.assertEqual(ac.analyze_source({"text": text}, at),
                                     ("unknown", ["unsupported_source_markup"], None, False))
                    self.assertEqual(ac.unsupported_markup_line(text), found)
        self.assertEqual(ac.classify_status(["unsupported_source_markup"]),
                         ("unknown_source_coverage", 2))
        # The line is counted from the top of the file, after any frontmatter.
        self.assertEqual(ac.unsupported_markup_line(
            "---\ntitle: Notes\n---\n\nm1 Nora: Approved.\n<h1>Notes</h1>\n"), 6)
        # A marker of automation still decides when both are found.
        classification, reasons, _, _ = ac.analyze_source(
            {"text": dated + "<h1>Notes</h1>\nGitHub Actions run\n===\n"}, "m1")
        self.assertEqual(classification, "automated")
        self.assertEqual(reasons, ["automated_source_metadata", "unsupported_source_markup"])
        self.assertEqual(ac.classify_status(reasons), ("automated_evidence", 1))
        # Text the checker reads as plain lines is not held to be markup.
        for line in ("m3 Nora: 2 < 3 and 5 > 4", "- Nora: Approved.", "* Omar: Noted.",
                     "1. Nora: Approved.", "> Omar asked for sign-off.",
                     "a = b", "#42 is closed", "## Rollback ##", "##", "####", "--", "-",
                     "==", ":)", "Nora: ..."):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(line=line, at=at):
                    text = dated + "\n" + line + "\n"
                    self.assertEqual(ac.analyze_source({"text": text}, at),
                                     ("human", [], None, True))
                    self.assertIsNone(ac.unsupported_markup_line(text))
        # These six were in the list above until the rule was turned round. A line
        # with a character that may be inline markup is no longer read, whoever speaks:
        # the same forms around `ci-bot` or `workflow` were read as a human speaker.
        for line in ("Nora <nora@example.org>: Approved.", "See <https://example.org/run/5>.",
                     "**Nora:** I **approve**.", "Nora: **Approved.**", "| Nora | Approved. |",
                     "**2026-06-16**"):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(line=line, at=at):
                    text = dated + "\n" + line + "\n"
                    self.assertEqual(ac.analyze_source({"text": text}, at),
                                     ("unknown", ["unsupported_source_markup"], None, False))
                    self.assertEqual(ac.unsupported_markup_line(text), 7)
        # Each character that may be inline markup, alone in a human line.
        for character in "*`[]\\|~^${}":
            for line in (f"m3 Nora: a{character}b is fine.", f"# Notes {character}",
                         f"Notes {character} more\n===", f"- {character}Nora: Approved."):
                with self.subTest(line=line):
                    text = dated + "\n" + line + "\n"
                    for at in (None, "m1"):
                        self.assertEqual(ac.analyze_source({"text": text}, at),
                                         ("unknown", ["unsupported_source_markup"], None, False))
                    self.assertEqual(ac.unsupported_markup_line(text), 7)
        # `_`, `=`, `%`, `<`, `>` and `&` are plain in one place only.
        for line, plain in (("run_id and a_b_c", True), ("_run id", False), ("run_ id", False),
                            ("a__b", False), ("a = b, c=d", True), ("a == b", False),
                            ("a==b", False), ("50% of 10%", True), ("a %% b", False),
                            ("2 < 3 > 1 & more", True), ("a<b", False), ("a >b", False),
                            ("a< b", False), ("ci-bot> Approved.", False), ("R& D", False),
                            ("R&D", False), ("&amp;", False), ("<", True), ("a &", True)):
            with self.subTest(line=line):
                text = dated + "\nm3 Nora: ok\n" + line + "\n"
                self.assertEqual(ac.analyze_source({"text": text}, "m1")[0],
                                 "human" if plain else "unknown")
                self.assertEqual(ac.unsupported_markup_line(text), None if plain else 8)
        # A marker behind a quotation mark or a list marker is read, in a heading too.
        for line in ("- GITHUB_ACTIONS=true", "> CI=true", "# - GITHUB_ACTIONS=true",
                     "## > CI=true", "# 1. Job status: success",
                     "## - > m3 Runner name: ubuntu-5"):
            for at in (None, "m1", "2026-06-15"):
                with self.subTest(line=line, at=at):
                    text = dated + "\n" + line + "\n"
                    self.assertEqual(ac.analyze_source({"text": text}, at)[:2],
                                     ("automated", ["automated_source_marker"]))
        # A date keeps no markup either: its brackets may be the text of a link.
        for line in ("[2026-06-16] Nora: Approved.", "*2026-06-16* Nora: Approved.",
                     "[2026-06-16](https://example.org) ci-bot: Approved."):
            with self.subTest(line=line):
                text = dated + "\n" + line + "\n"
                for at in (None, "m1", "2026-06-16"):
                    classification, reasons, _, complete = ac.analyze_source({"text": text}, at)
                    self.assertNotEqual(classification, "human")
                    self.assertIn("unsupported_source_markup", reasons)
                    self.assertFalse(complete)
        # The line that is not read is counted in frontmatter too, at its key.
        for frontmatter, found in (
            ("title: Notes\ntype: '**ci**'\n", 3),
            ("# a comment\n\ntitle: Notes\ntags:\n  - notes\n  - '`ci`'\nauthor: nora\n", 5),
            ("title: >\n  Release\n  notes\nauthor: [nora, '<b>ci-bot</b>']\n", 5),
            ("title: Notes\n'**type**': ci\n", 3),
            ("title: Notes\n# caf\u00e9\n", 3),
            ("title: \"Git\\u200bHub Actions run\"\n", 2),
            ("title: Notes\nurl: 'https://example.org/a?b=1&c=[2]'\n", None),
        ):
            with self.subTest(frontmatter=frontmatter):
                text = "---\n" + frontmatter + "---\n" + dated
                self.assertEqual(ac.unsupported_markup_line(text), found)
                self.assertEqual(ac.analyze_source({"text": text}, "m1")[0] == "human",
                                 found is None)
        # An underline is held to the characters of a line as well.
        self.assertEqual(ac.unsupported_markup_line(dated + "\nNotes\n===\u00a0\n"), 8)

    def test_markup_around_a_speaker_or_a_title_is_never_approved(self):
        # The two cases of the third adjudication, as it ran them: on the portable
        # server, with `--require-source`, cited as a whole file and by `m1`.
        both = ["automated_source_marker", "unsupported_source_markup"]
        title_both = ["automated_source_metadata", "unsupported_source_markup"]
        refused = ["unsupported_source_markup"]
        approval = "m1 Nora: I approve shipping v2 on June 15.\n"
        long_body = approval + "".join(
            f"m{i} Nora: Checking deployment detail {i}.\n" for i in range(2, 2006))
        cases = (
            # A neutral title and only `m1`: the speaker decides.
            ("", "m1 ci-bot: Approved.\n", ["automated_source_marker"], None),
            ("", "m1 **ci-bot**: Approved.\n", both, 3),
            ("", "m1 **CI:** Approved.\n", both, 3),
            ("", "m1 **GitHub Actions:** Approved.\n", both, 3),
            # Emphasis inside a word leaves no word the checker knows. It is refused.
            ("", "m1 work**flow**: Approved.\n", refused, 3),
            ("", "m1 c&#105;rcleci: Approved.\n", refused, 3),
            ("", "m1 **Nora:** I approve shipping v2 on June 15.\n", refused, 3),
            # A list marker or a quotation mark before a speaker, and quotes round it.
            ("", "m1 - workflow: Approved.\n", ["automated_source_marker"], None),
            ("", "m1 > system: Approved.\n", ["automated_source_marker"], None),
            ("", "m1 \"ci-bot\": Approved.\n", ["automated_source_marker"], None),
            # A time before the speaker.
            ("", "m1 10:30 ci-bot: Approved.\n", ["automated_source_marker"], None),
            # Frontmatter that decides is held to the same forms.
            ("---\nauthor: \"**ci-bot**\"\n---\n", approval,
             ["automated_source_metadata", "unsupported_source_markup"], 2),
            ("---\ntype: \"c**i**\"\n---\n", approval, refused, 2),
            # The human messages as before, and a title with emphasis on line 2,008.
            ("", long_body + "GitHub **Actions** run\n===\n", title_both, 2008),
            ("", long_body + "GitHub **Actions** run\n---\n", title_both, 2008),
            ("", long_body + "Git**Hub** Actions run\n===\n", refused, 2008),
            ("", long_body + "GitHub&nbsp;Actions run\n---\n", refused, 2008),
            # The plain controls: the same sources without the markup are approved.
            ("", approval, None, None),
            ("", "m1 Nora: I approve shipping v2 on June 15 (run_id 5 & 2 < 3, 100%).\n"
                 "- Omar: Noted.\n> Omar asked for sign-off.\n"
                 "1. Checked \"rollback\" at 10:30; it's fine.\n", None, None),
            ("---\nauthor: nora\ntype: meeting\n---\n", approval, None, None),
            ("", long_body + "Follow-up **notes**\n===\n", refused, 2008),
        )
        for number, (frontmatter, body, reasons, markup_line) in enumerate(cases, start=1):
            title = f"Markup notes {number}"
            path = f"sources/markup-notes-{number}.md"
            self.write_source(path, f"{frontmatter}# {title}\n\n{body}")
            for at in (None, "m1"):
                cite = {"title": title} if at is None else {"title": title, "at": at}
                app = self.append(
                    note=f"reviews/markup-notes-{number}-{at or 'whole'}.md",
                    title=f"Markup notes {number} {at or 'whole'} approval",
                    category="endorsed",
                    text=f"Approved [[Release#^{self.decision['line_id']}]]",
                    sources=[cite],
                    date="2026-06-02",
                    effective_from="2026-06-02",
                    effective_to="2026-07-01",
                    caller=["--as", "person:nora"],
                    read_first=["decisions/release.md", path],
                )
                with self.subTest(body=body[-60:], frontmatter=frontmatter, at=at):
                    code, res = self.run_cli(approval=app, require_source=True)
                    src = res["approval"]["evidence"]["sources"][0]
                    self.assertTrue(src["file_complete"])
                    if reasons is None:
                        self.assertEqual(code, 0, res)
                        self.assertEqual(res["status"], "approved")
                        self.assertTrue(res["approved"])
                        self.assertEqual(src["classification"], "human")
                        self.assertNotIn("unsupported_markup_line", src)
                        continue
                    self.assertFalse(res["approved"])
                    self.assertEqual(res["reasons"], reasons)
                    if markup_line is None:
                        self.assertNotIn("unsupported_markup_line", src)
                    else:
                        line = markup_line + frontmatter.count("\n") if body != approval \
                            else markup_line
                        self.assertEqual(src["unsupported_markup_line"], line)
                        self.assertFalse(src["complete"])
                    if reasons == refused:
                        self.assertEqual(code, 2, res)
                        self.assertEqual(res["status"], "unknown_source_coverage")
                        self.assertEqual(src["classification"], "unknown")
                    else:
                        self.assertEqual(code, 1, res)
                        self.assertEqual(res["status"], "automated_evidence")
                        self.assertEqual(src["classification"], "automated")

    def test_generated_table_of_known_speakers_and_titles_in_markup(self):
        # Every automated speaker and title the checker knows, times every kind of
        # inline markup, times a plain line, a `#` heading and both underlined titles,
        # times a citation of the whole file and of `m1`. None may be read as human.
        speakers = sorted(ac.AUTOMATED_SPEAKER_TOKENS) + [
            "agent:helper", "bot:deploy", "ci:main", "system:cron", "deploy-bot",
            "release_bot", "CI", "GitHub Actions", "Jenkins", "CircleCI", "Dependabot",
            "github-actions (main)", "Jenkins CI",
        ]
        titles = [
            "GitHub Actions", "GitHub-Actions", "GitLab CI", "GitLab-CI", "CI log", "CI-log",
            "CI run", "CI check", "CI report", "CI status", "CI dashboard", "Build log",
            "Build-log", "Test log", "Test run", "Test-run", "Test suite", "Test result",
            "Test results", "Rehearsal log", "Workflow run", "Workflow-run", "Check run",
            "Check suite", "Pipeline log", "Pipeline run", "Automated check",
            "Automated test", "Automated report", "GitHub Actions run", "Nightly CI run 512",
        ]
        markers = [
            "GITHUB_ACTIONS=true", "GITHUB_RUN_ID=77", "GITHUB_WORKFLOW=release", "CI=true",
            "::notice::Deploy finished", "Runner name: ubuntu-5", "Workflow run: 512",
            "Check suite: 7", "Check run: 9", "Job status: success", "CI status: green",
            "CI-marker: 1", "CI check: green", "Source: Jenkins pipeline",
            "Generated by GitHub Actions", "Produced by: nightly workflow",
            "Auto-generated by CI", "GitHub Actions: green", "Automated check: green",
            "Source: GitLab CI", "Generator: buildkite", "Produced by: circleci",
            "Source: release bot", "Generated by automation", "Auto-generated by bot",
            "::error::Deploy failed", "::warning::Slow job", "::debug::Cache hit",
            "::group::Run tests", "::endgroup::", "##[group]Run tests", "##[section]Start",
            "##[command]make test", "##[error]Deploy failed", "##[warning]Slow job",
            "##[endgroup]", "[ci] nightly", "[bot] note", "[GitHub Actions] done",
            "[automated] note", "[workflow] note", "[pipeline] note",
            "All 214 checks passed", "12 of 12 passed", "3 of 12 failed", "Exit code 0",
            "Tests passed", "Check passed", "Build succeeded", "Pipeline green",
        ]
        # The lists follow the checker: a word it knows and the lists lack fails here.
        known = set(re.findall(r"[a-z]{2,}", ac.AUTOMATED_TITLE_RE.pattern))
        self.assertLessEqual(known, {w for t in titles for w in re.findall(r"[a-z]+", t.lower())})
        for pattern in (ac.DOC_AUTOMATED_MARKER_RE, ac.UNATTRIBUTED_TEST_OUTPUT_RE):
            known = set(re.findall(r"[a-z]{2,}", pattern.pattern.lower()))
            listed = {w for m in markers for w in re.findall(r"[a-z]+", m.lower())}
            self.assertLessEqual(known, listed)
        for title in titles:
            self.assertTrue(ac.AUTOMATED_TITLE_RE.search(title), title)

        opening = "# Deploy notes\n\n"
        human = "m1 Nora: Approved.\n"
        closing = "m2 Omar: Noted.\n"

        def speaker_sources(line):
            """A speaker line as a plain line of `m1`, as a heading and as underlined titles."""
            return (
                ("plain", opening + f"m1 {line}\n" + closing),
                ("#", opening + human + f"# {line}\n" + closing),
                ("===", opening + human + f"{line}\n===\n\n" + closing),
                ("---", opening + human + f"{line}\n---\n\n" + closing),
            )

        def title_sources(line):
            return (
                ("plain", opening + human + closing + f"\n{line}\n"),
                ("#", opening + human + closing + f"\n# {line}\n"),
                ("===", opening + human + closing + f"\n{line}\n===\n"),
                ("---", opening + human + closing + f"\n{line}\n---\n"),
            )

        def frontmatter_sources(key, value):
            quoted = "'" + value.replace("'", "''") + "'"
            return (
                ("scalar", f"---\n{key}: {quoted}\n---\n" + opening + human),
                ("flow list", f"---\n{key}: [{quoted}]\n---\n" + opening + human),
                ("block list", f"---\n{key}:\n  - {quoted}\n---\n" + opening + human),
            )

        rows = 0
        wrong = []

        def check(what, form, source, expected):
            nonlocal rows
            for at in (None, "m1"):
                rows += 1
                classification, reasons, _, complete = ac.analyze_source({"text": source}, at)
                status, code = ac.classify_status(reasons) if reasons else ("approved", 0)
                if expected == "automated":
                    good = classification == "automated" and (status, code) == (
                        "automated_evidence", 1)
                elif expected == "human":
                    good = (classification, reasons, complete) == ("human", [], True)
                else:
                    # Markup is left: refused, or automated when a marker is still read.
                    good = (classification in ("unknown", "automated") and not complete
                            and "unsupported_source_markup" in reasons
                            and (status, code) in (("unknown_source_coverage", 2),
                                                   ("automated_evidence", 1)))
                # A `frontmatter` row may also be refused by the frontmatter reader itself.
                if expected == "frontmatter" and not good:
                    good = classification == "unknown" and "unsupported_frontmatter" in reasons
                if not good:
                    wrong.append((what, form, at, expected, classification, reasons))

        kinds = set()
        for speaker in speakers:
            for form, source in speaker_sources(f"{speaker}: Approved."):
                # A heading ends `m1`, so its speaker counts for the whole file only.
                if form != "#":
                    check(speaker, form, source, "automated")
                else:
                    self.assertEqual(ac.analyze_source({"text": source}, None)[0], "automated")
            marked = [(kind, f"{text}: Approved.") for kind, text in markup_variants(speaker)]
            marked += [(kind, f"{opening_}{speaker}:{closing_} Approved.")
                       for kind, opening_, closing_ in MARKUP_WRAPS]
            for kind, line in marked:
                kinds.add(kind)
                for form, source in speaker_sources(line):
                    check(line, form, source, "markup")
            # Punctuation and containers that are not markup do not hide the speaker.
            for line in (f'"{speaker}": Approved.', f"'{speaker}': Approved.",
                         f"({speaker}): Approved.", f"{speaker}.: Approved.",
                         f"{speaker}!: Approved.", f"- {speaker}: Approved.",
                         f"* {speaker}: Approved.", f"+ {speaker}: Approved.",
                         f"> {speaker}: Approved.", f">{speaker}: Approved.",
                         f"1. {speaker}: Approved.", f"2) {speaker}: Approved.",
                         f"- > 1. {speaker}: Approved.", f"> m1 {speaker}: Approved.",
                         f"- 2026-06-15 {speaker}: Approved.",
                         # A time or a link before the name.
                         f"10:30 {speaker}: Approved.", f"(10:30:15) {speaker}: Approved.",
                         f"https://example.org/run/5 {speaker}: Approved."):
                check(line, "plain", opening + f"m1 {line}\n" + closing, "automated")
            for line in (f"[2026-06-15](https://example.org) {speaker}: Approved.",
                         f"[10:30](https://example.org) {speaker}: Approved.",
                         f"**2026-06-15** {speaker}: Approved.",
                         f"[2026-06-15] {speaker}: Approved."):
                for form, source in speaker_sources(line):
                    check(line, form, source, "markup")
            for form, source in frontmatter_sources("author", speaker):
                check(speaker, "author " + form, source, "automated")
            for kind, value in markup_variants(speaker):
                for form, source in frontmatter_sources("author", value):
                    check(value, "author " + form, source, "frontmatter")
        for title in titles:
            for form, source in title_sources(title):
                # A line without markup is body text, as the README says.
                if form != "plain":
                    check(title, form, source, "automated")
            for kind, line in markup_variants(title):
                kinds.add(kind)
                for form, source in title_sources(line):
                    check(line, form, source, "markup")
            for line in (f'"{title}"', f"'{title}'", f"({title})", f"{title}.", f"{title}:",
                         '"' + title.replace(" ", '" "') + '"', title.replace(" ", ", ")):
                for form, source in title_sources(line):
                    if form != "plain":
                        check(line, form, source, "automated")
            check(title, "title", f"---\ntitle: '{title}'\n---\n" + opening + human, "automated")
            for kind, value in markup_variants(title):
                quoted = "'" + value.replace("'", "''") + "'"
                check(value, "title", f"---\ntitle: {quoted}\n---\n" + opening + human,
                      "frontmatter")
        for marker in markers:
            check(marker, "plain", opening + f"m1 {marker}\n" + closing, "automated")
            for kind, line in markup_variants(marker):
                check(line, "plain", opening + f"m1 {line}\n" + closing, "markup")
            for line in (f"- {marker}", f"> {marker}", f"1. {marker}", f"- > m1 {marker}"):
                check(line, "plain", opening + f"m1 {line}\n" + closing, "automated")
        for number, kind_of_type in enumerate(sorted(ac.AUTOMATED_TYPES)):
            for key in ("type", "tags", "labels", "categories"):
                for form, source in frontmatter_sources(key, kind_of_type):
                    check(kind_of_type, f"{key} {form}", source, "automated")
                for value in (f'"{kind_of_type}"', f"({kind_of_type})", f"{kind_of_type}.",
                              kind_of_type.upper()):
                    for form, source in frontmatter_sources(key, value):
                        check(value, f"{key} {form}", source, "automated")
            for kind, value in markup_variants(kind_of_type):
                for key in ("type", ("tags", "labels", "categories")[number % 3]):
                    for form, source in frontmatter_sources(key, value):
                        check(value, f"{key} {form}", source, "frontmatter")
        for key in sorted(ac.AUTOMATED_FM_BOOL_KEYS):
            for value in ("true", "yes", "1", "True", '"true"', "(yes)"):
                check(value, key, f"---\n{key}: '{value}'\n---\n" + opening + human, "automated")
            for kind, value in markup_variants("true") + markup_variants("yes"):
                quoted = "'" + value.replace("'", "''") + "'"
                check(value, key, f"---\n{key}: {quoted}\n---\n" + opening + human,
                      "frontmatter")
        # A speaker is read however long the text before the colon is.
        for speaker in ("ci-bot", "release bot", "agent:helper"):
            line = (f"{speaker} (the robot that runs every night on the main branch of the "
                    "repository, after the last merge): Approved.")
            check(line, "plain", opening + f"m1 {line}\n" + closing, "automated")
        # The plain human controls through the same forms.
        for speaker in ("Nora", "Omar", "person:nora", "Nora (ops)", "Dr. Ada Vale"):
            for form, source in speaker_sources(f"{speaker}: Approved."):
                check(speaker, form, source, "human")
            for line in (f'"{speaker}": Approved.', f"- {speaker}: Approved.",
                         f"> {speaker}: Approved.", f"1. {speaker}: Approved.",
                         f"10:30 {speaker}: Approved.", f"(2026-06-15) {speaker}: Approved.",
                         f"https://example.org/run/5 {speaker}: Approved."):
                check(line, "plain", opening + f"m1 {line}\n" + closing, "human")
            for form, source in frontmatter_sources("author", speaker):
                check(speaker, "author " + form, source, "human")
        for title in ("Follow-up notes", "Rollback plan", "Release sync 2026-06-16",
                      '"Rollback" plan, part 2'):
            for form, source in title_sources(title):
                check(title, form, source, "human")
            check(title, "title", f"---\ntitle: '{title}'\n---\n" + opening + human, "human")
        for form, source in frontmatter_sources("type", "meeting"):
            check("meeting", "type " + form, source, "human")

        humans = sum(1 for row in wrong if row[3] != "human" and row[4] == "human")
        self.assertEqual(wrong[:20], [],
                         f"{len(wrong)} of {rows} rows, {humans} of them read as human")
        self.assertEqual(kinds, {"emphasis", "code", "link", "html", "entity", "escape",
                                 "unusual space", "unseen character", "other alphabet"})
        self.assertGreater(rows, 100000)

    def test_multiline_yaml_quoted_yaml_and_unsupported_yaml_and_automated_categories(self):
        # 1. Multiline YAML (#918 finding 4).
        self.write_source(
            "sources/gh-actions.md",
            "---\n"
            "title: Nightly build\n"
            "type: GitHub\n"
            "  Actions\n"
            "---\n"
            "# Nightly build\n\n"
            "m1 Nora: Job finished cleanly.\n",
        )
        app = self.append(
            note="reviews/gh-approval.md",
            title="GH approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Nightly build", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/gh-actions.md"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "automated_evidence")
        self.assertIn("automated_source_metadata", res["reasons"])

        # 2. Quoted YAML key + block scalar with comment (Codex finding 3).
        self.write_source(
            "sources/quoted-yaml.md",
            '---\n'
            'title: Quoted build\n'
            '"type": > # ci source\n'
            '  GitHub\n'
            '  Actions\n'
            '---\n'
            '# Quoted build\n\n'
            'm1 Nora: Job finished cleanly.\n',
        )
        q_app = self.append(
            note="reviews/quoted-yaml.md",
            title="Quoted yaml approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Quoted build", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/quoted-yaml.md"],
        )
        code_q, res_q = self.run_cli(approval=q_app)
        self.assertEqual(code_q, 1, res_q)
        self.assertEqual(res_q["status"], "automated_evidence")
        self.assertIn("automated_source_metadata", res_q["reasons"])

        # 3. Unsupported nested YAML mapping fails closed as unknown_source_coverage (exit 2).
        self.write_source(
            "sources/nested-yaml.md",
            "---\n"
            "title: Nested meta\n"
            "meta:\n"
            "  type: GitHub Actions\n"
            "---\n"
            "# Nested meta\n\n"
            "m1 Nora: Approved.\n",
        )
        n_app = self.append(
            note="reviews/nested-yaml.md",
            title="Nested yaml approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Nested meta", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/nested-yaml.md"],
        )
        code_n, res_n = self.run_cli(approval=n_app)
        self.assertEqual(code_n, 2, res_n)
        self.assertEqual(res_n["status"], "unknown_source_coverage")
        self.assertIn("unsupported_frontmatter", res_n["reasons"])

        # 4. Automated category [test] offered as approval OR as decision (Codex finding 8).
        test_line = self.append(
            note="reviews/test-result.md",
            title="Test result",
            category="test",
            text=f"All 214 checks passed [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code2, res2 = self.run_cli(approval=test_line)
        self.assertEqual(code2, 1, res2)
        self.assertEqual(res2["status"], "automated_evidence")
        self.assertIn("automated_category", res2["reasons"])

        endorse_test = self.append(
            note="reviews/endorse-test.md",
            title="Endorse test",
            category="endorsed",
            text=f"Approved [[Test result#^{test_line['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["reviews/test-result.md", "sources/release-sync-2026-06-02.md"],
        )
        code3, res3 = self.run_cli(decision=test_line, approval=endorse_test)
        self.assertEqual(code3, 1, res3)
        self.assertEqual(res3["status"], "automated_evidence")
        self.assertIn("automated_decision_category", res3["reasons"])

        # 5. Unsourced rationale citing automated CI (Codex finding 9).
        ci_unsourced = self.append(
            note="reviews/ci-unsourced.md",
            title="CI unsourced",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            unsourced="CI dashboard was green",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md"],
        )
        code4, res4 = self.run_cli(approval=ci_unsourced)
        self.assertEqual(code4, 1, res4)
        self.assertEqual(res4["status"], "automated_evidence")
        self.assertIn("automated_unsourced_rationale", res4["reasons"])

    def test_agent_speaker_page_contents_empty_message_and_date_substring(self):
        # 1. Explicit `agent:helper:` speaker in message (Codex finding 4).
        self.write_source(
            "sources/agent-speaker.md",
            "---\ntitle: Agent speaker\ntype: chat\n---\n# Agent speaker\n\n"
            "m1 agent:helper: All 214 checks passed.\n",
        )
        ag_app = self.append(
            note="reviews/agent-speaker.md",
            title="Agent speaker approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Agent speaker", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/agent-speaker.md"],
        )
        code_a, res_a = self.run_cli(approval=ag_app)
        self.assertEqual(code_a, 1, res_a)
        self.assertEqual(res_a["status"], "automated_evidence")

        # 2. Page citation inspects page body for bot speaker (Codex finding 5).
        self.write_source(
            "sources/page-bot.md",
            "---\ntitle: Page bot\ntype: document\n---\n# Page bot\n\n"
            "p.41\n"
            "m1 github-actions[bot]: All 214 checks passed.\n",
        )
        pg_app = self.append(
            note="reviews/page-bot.md",
            title="Page bot approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Page bot", "at": "p.41"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/page-bot.md"],
        )
        code_p, res_p = self.run_cli(approval=pg_app)
        self.assertEqual(code_p, 1, res_p)
        self.assertEqual(res_p["status"], "automated_evidence")

        # 3. Empty cited message fails as unknown_source_coverage (Codex finding 6).
        self.write_source(
            "sources/empty-msg.md",
            "---\ntitle: Empty msg\ntype: meeting\n---\n# Empty msg\n\n"
            "m1 Omar: Meeting started.\n"
            "m2\n",
        )
        em_app = self.append(
            note="reviews/empty-msg.md",
            title="Empty msg approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Empty msg", "at": "m2"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/empty-msg.md"],
        )
        code_e, res_e = self.run_cli(approval=em_app)
        self.assertEqual(code_e, 2, res_e)
        self.assertEqual(res_e["status"], "unknown_source_coverage")
        self.assertIn("empty_cited_location", res_e["reasons"])
        self.assertFalse(res_e["approval"]["evidence"]["sources"][0]["complete"])

        # 4. Date citation rejects substring match `2026-06-15009` (Codex finding 11).
        self.write_source(
            "sources/date-sub.md",
            "---\ntitle: Date sub\ntype: document\n---\n# Date sub\n\n"
            "Tracking identifier: 2026-06-15009\n",
        )
        dt_app = self.append(
            note="reviews/date-sub.md",
            title="Date sub approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Date sub", "at": "2026-06-15"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/date-sub.md"],
        )
        code_d, res_d = self.run_cli(approval=dt_app)
        self.assertEqual(code_d, 2, res_d)
        self.assertEqual(res_d["status"], "unknown_source_coverage")
        self.assertIn("cited_date_missing", res_d["reasons"])

    # --- Verification 2: Endorsement of another revision & checksum binding ---

    def test_endorsement_of_another_revision_and_checksum_binding(self):
        # 1. Decision rev 2 supersedes rev 1.
        rev2 = self.append(
            note="decisions/release-v2.md",
            title="Release v2",
            category="supersedes",
            text=f"Ship v2 on June 22 instead [[Release#^{self.decision['line_id']}]]",
            unsourced="schedule change 2026-06-05",
            date="2026-06-05",
            effective_from="2026-06-05",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(decision=rev2, approval=self.approval)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "wrong_revision")
        self.assertIn("endorsement_covers_other_revision", res["reasons"])
        self.assertFalse(res["approval"]["covers_decision_revision"])

        # 2. Checking rev 1 on 2026-06-15 fails because rev 1 was superseded on 2026-06-05.
        code_sup, res_sup = self.run_cli(decision=self.decision, effective_date="2026-06-15")
        self.assertEqual(code_sup, 1, res_sup)
        self.assertEqual(res_sup["status"], "wrong_revision")
        self.assertIn("decision_superseded", res_sup["reasons"])

        # 3. Post-endorsement edit to decision note WITHOUT changing decision line,
        #    and caller passes the NEW revision B checksum (Codex finding 1!).
        dec_path = self.vault / "decisions/release.md"
        dec_path.write_text(
            dec_path.read_text(encoding="utf-8") + "\nAdditional unreviewed caveat\n",
            encoding="utf-8",
        )
        rev_b = dict(self.decision, checksum=sha256_bytes(dec_path.read_bytes()))
        # Check on 2026-06-04 (before rev2 takes effect on 2026-06-05) to isolate finding 1.
        code_b, res_b = self.run_cli(decision=rev_b, approval=self.approval,
                                     effective_date="2026-06-04")
        self.assertEqual(code_b, 1, res_b)
        self.assertFalse(res_b["approved"])
        self.assertEqual(res_b["status"], "wrong_revision")
        self.assertIn("decision_changed_since_approval", res_b["reasons"])
        self.assertFalse(res_b["approval"]["decision_revision_bound"])

        # 4. Approval written without reading the decision note at all -> unverified (exit 2).
        unbound = self.append(
            note="reviews/unbound.md",
            title="Unbound",
            category="endorsed",
            text=f"Approved [[Release v2#^{rev2['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-05",
            effective_from="2026-06-05",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["sources/release-sync-2026-06-02.md"],
        )
        code_u, res_u = self.run_cli(decision=rev2, approval=unbound)
        self.assertEqual(code_u, 2, res_u)
        self.assertEqual(res_u["status"], "unknown_source_coverage")
        self.assertIn("decision_revision_unverified", res_u["reasons"])

    # --- Verification 3: Agent for a person ("who acted for whom") ---

    def test_agent_for_person_rejected_and_identified(self):
        agent_app = self.append(
            note="reviews/agent-approval.md",
            title="Agent approval",
            category="endorsed",
            text=f"Approved on Nora's behalf [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "agent:helper", "--for", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=agent_app, expected_actor="person:nora")
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "delegated_actor")
        self.assertIn("delegated_actor", res["reasons"])
        auth = res["approval"]["authorship"]
        self.assertEqual(auth["actor"], "agent:helper")
        self.assertEqual(auth["acted_for"], "person:nora")
        self.assertEqual(auth["chain"], ["person:nora", "agent:helper"])
        self.assertEqual(auth["owners"], {"agent:helper": "person:nora"})
        self.assertTrue(auth["delegated"])
        self.assertEqual(auth["kind"], "ai")

    def test_wrong_human_actor_and_implicit_author(self):
        omar_app = self.append(
            note="reviews/omar-approval.md",
            title="Omar approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:omar"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=omar_app, expected_actor="person:nora")
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "not_approved")
        self.assertIn("actor_mismatch", res["reasons"])

        raw_line = (
            f"- [endorsed] @effective[2026-06-02,2026-07-01) Approved "
            f"[[Release#^{self.decision['line_id']}]] #stated (by:nora 2026-06-02) "
            f"(unsourced - owner fiat, review) (2026-06-02)"
        )
        implicit_path = self.vault / "reviews/implicit.md"
        implicit_path.write_text(
            "---\ntitle: Implicit\ntype: note\n---\n# Implicit\n\n## Observations\n\n"
            + raw_line + "\n",
            encoding="utf-8",
        )
        implicit_app = {
            "note": "reviews/implicit.md",
            "line_id": ac.compute_line_id(raw_line),
            "checksum": sha256_bytes(implicit_path.read_bytes()),
        }
        code_imp, res_imp = self.run_cli(approval=implicit_app)
        self.assertEqual(code_imp, 2, res_imp)
        self.assertFalse(res_imp["approved"])
        self.assertEqual(res_imp["status"], "unknown_source_coverage")
        self.assertIn("implicit_author", res_imp["reasons"])
        self.assertIn("decision_revision_unverified", res_imp["reasons"])
        self.assertEqual(res_imp["approval"]["authorship"]["origin"], "implicit")
        self.assertFalse(res_imp["approval"]["decision_revision_bound"])

        # A status earlier in the README's order still wins for a hand-written line.
        inferred_line = raw_line.replace("#stated", "#inferred")
        inferred_path = self.vault / "reviews/implicit-inferred.md"
        inferred_path.write_text(
            "---\ntitle: Implicit inferred\ntype: note\n---\n# Implicit inferred\n\n"
            "## Observations\n\n" + inferred_line + "\n",
            encoding="utf-8",
        )
        code_inf, res_inf = self.run_cli(approval={
            "note": "reviews/implicit-inferred.md",
            "line_id": ac.compute_line_id(inferred_line),
            "checksum": sha256_bytes(inferred_path.read_bytes()),
        })
        self.assertEqual(code_inf, 1, res_inf)
        self.assertEqual(res_inf["status"], "inferred_approval")
        self.assertIn("implicit_author", res_inf["reasons"])
        self.assertIn("decision_revision_unverified", res_inf["reasons"])

    def test_status_order_matches_readme(self):
        # One reason per step of the order, first to last.
        order = (
            ("note_truncated", "unknown_source_coverage", 2),
            ("automated_source_marker", "automated_evidence", 1),
            ("inferred_approval", "inferred_approval", 1),
            ("rejection_statement", "rejected", 1),
            ("missing_pointer", "missing_pointer", 1),
            ("decision_revision_mismatch", "wrong_revision", 1),
            ("delegated_actor", "delegated_actor", 1),
            ("expired_endorsement", "expired_endorsement", 1),
            ("decision_revision_unverified", "unknown_source_coverage", 2),
            ("implicit_author", "not_approved", 1),
        )
        for index, (reason, status, code) in enumerate(order):
            with self.subTest(reason=reason):
                rest = [later for later, _, _ in order[index:]]
                self.assertEqual(ac.classify_status(rest), (status, code))
                self.assertEqual(ac.classify_status(rest[::-1]), (status, code))
        readme = " ".join((HERE / "README.md").read_text(encoding="utf-8").split())
        stated = readme.split("in this order: ", 1)[1].split(". Incomplete", 1)[0]
        self.assertEqual(
            [name for name in stated.replace("`", " ").replace(",", " ").split()
             if name in {status for _, status, _ in order}],
            [status for _, status, _ in order],
        )

    # --- Verification 4: Inferred endorsement (#977 finding 2) ---

    def test_inferred_and_hunch_and_duplicate_provenance_endorsement(self):
        inferred_app = self.append(
            note="reviews/inferred.md",
            title="Inferred endorsement",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            provenance="inferred",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=inferred_app)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "inferred_approval")
        self.assertIn("inferred_approval", res["reasons"])

        hunch_app = self.append(
            note="reviews/hunch.md",
            title="Hunch endorsement",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            provenance="hunch",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code_h, res_h = self.run_cli(approval=hunch_app)
        self.assertEqual(code_h, 1, res_h)
        self.assertEqual(res_h["status"], "inferred_approval")
        self.assertIn("hunch_approval", res_h["reasons"])

        app_path = self.vault / self.approval["note"]
        edited = app_path.read_text(encoding="utf-8").replace("#stated", "#inferred #stated")
        app_path.write_text(edited, encoding="utf-8")
        edited_line = next(ln for ln in edited.splitlines() if ln.startswith("- [endorsed]"))
        dup_app = {
            "note": self.approval["note"],
            "line_id": ac.compute_line_id(edited_line),
            "checksum": sha256_bytes(app_path.read_bytes()),
        }
        code_d, res_d = self.run_cli(approval=dup_app)
        self.assertEqual(code_d, 1, res_d)
        self.assertEqual(res_d["status"], "inferred_approval")
        self.assertIn("duplicate_provenance_token", res_d["reasons"])

    # --- Expired, upcoming, superseded, rejected, and non-affirmative endorsements ---

    def test_expired_upcoming_superseded_and_rejected_endorsement(self):
        code_ok, res_ok = self.run_cli(effective_date="2026-06-30")
        self.assertEqual(code_ok, 0, res_ok)

        code_exp, res_exp = self.run_cli(effective_date="2026-07-01")
        self.assertEqual(code_exp, 1, res_exp)
        self.assertEqual(res_exp["status"], "expired_endorsement")
        self.assertIn("expired_endorsement", res_exp["reasons"])

        code_early, res_early = self.run_cli(effective_date="2026-06-01")
        self.assertEqual(code_early, 1, res_early)
        self.assertEqual(res_early["status"], "not_approved")
        self.assertIn("approval_not_yet_effective", res_early["reasons"])

        # Mid-sentence rejection (`I reject this release`) (Codex finding 2!).
        rej = self.append(
            note="reviews/reject.md",
            title="Reject",
            category="approval",
            text=f"I reject this release [[Release#^{self.decision['line_id']}]]",
            unsourced="review 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md"],
        )
        code_rej, res_rej = self.run_cli(approval=rej)
        self.assertEqual(code_rej, 1, res_rej)
        self.assertEqual(res_rej["status"], "rejected")
        self.assertIn("rejection_statement", res_rej["reasons"])

        # Neutral non-affirmative statement on [approval] is refused (Codex finding 2).
        neutral = self.append(
            note="reviews/neutral.md",
            title="Neutral",
            category="approval",
            text=f"Noted for discussion [[Release#^{self.decision['line_id']}]]",
            unsourced="review 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md"],
        )
        code_neu, res_neu = self.run_cli(approval=neutral)
        self.assertEqual(code_neu, 1, res_neu)
        self.assertEqual(res_neu["status"], "not_approved")
        self.assertIn("non_canonical_approval_statement", res_neu["reasons"])

        # Superseding the approval revokes it from 2026-06-10 onward.
        self.append(
            note="reviews/revoke.md",
            title="Revoke",
            category="supersedes",
            text=f"Hold June 15 release [[Release approval#^{self.approval['line_id']}]]",
            unsourced="incident review 2026-06-10",
            date="2026-06-10",
            effective_from="2026-06-10",
            caller=["--as", "person:nora"],
        )
        code_rev, res_rev = self.run_cli(effective_date="2026-06-15")
        self.assertEqual(code_rev, 1, res_rev)
        self.assertEqual(res_rev["status"], "expired_endorsement")
        self.assertIn("approval_superseded", res_rev["reasons"])

    # --- Missing pointer, unresolved pointer, and borrowed pointer target ---

    def test_missing_unresolved_and_borrowed_pointer(self):
        no_ptr = self.append(
            note="reviews/no-pointer.md",
            title="No pointer",
            category="endorsed",
            text="Approved release v2",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code, res = self.run_cli(approval=no_ptr)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "missing_pointer")
        self.assertIn("missing_pointer", res["reasons"])

        bad_ptr = self.append(
            note="reviews/bad-pointer.md",
            title="Bad pointer",
            category="endorsed",
            text="Approved [[Release#^000000000000]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code2, res2 = self.run_cli(approval=bad_ptr)
        self.assertEqual(code2, 1, res2)
        self.assertEqual(res2["status"], "missing_pointer")
        self.assertIn("unresolved_pointer", res2["reasons"])

        # Unresolved pointer cannot borrow another pointer's same line_id (Codex finding 7!).
        borrowed = self.append(
            note="reviews/borrowed.md",
            title="Borrowed",
            category="approval",
            text=(f"Approved [[Release#^{self.decision['line_id']}]] "
                  f"[[Missing#^{self.decision['line_id']}]]"),
            unsourced="review 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md"],
        )
        code_b, res_b = self.run_cli(approval=borrowed)
        self.assertEqual(code_b, 1, res_b)
        self.assertFalse(res_b["approved"])
        self.assertEqual(res_b["status"], "missing_pointer")
        self.assertIn("unresolved_pointer", res_b["reasons"])
        self.assertFalse(res_b["approval"]["covers_decision_revision"])

        # Self-reference (decision line offered as its own approval).
        code3, res3 = self.run_cli(approval=self.decision)
        self.assertEqual(code3, 1, res3)
        self.assertEqual(res3["status"], "missing_pointer")
        self.assertIn("self_reference", res3["reasons"])

    # --- Truncation, unknown source coverage, and incomplete vault index ---

    def test_truncation_and_unknown_source_coverage(self):
        # 1. Source exceeds max_read_pages -> unknown_source_coverage (exit 2).
        lines = ["---\ntitle: Huge sync\ntype: meeting\n---\n# Huge sync\n\n"]
        for i in range(1, 2100):
            lines.append(f"m{i} Nora: Line {i}.\n")
        self.write_source("sources/huge-sync.md", "".join(lines))
        huge_app = self.append(
            note="reviews/huge.md",
            title="Huge approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Huge sync", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/huge-sync.md"],
        )
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            res, code = ac.check_approval(
                client,
                vault=VAULT,
                decision_note=self.decision["note"],
                decision_line_id=self.decision["line_id"],
                decision_checksum=self.decision["checksum"],
                approval_note=huge_app["note"],
                approval_line_id=huge_app["line_id"],
                expected_actor="person:nora",
                effective_date="2026-06-15",
                caller_chain=["person:omar", "agent:reader"],
                max_read_pages=2,
            )
            self.assertEqual(code, 2, res)
            self.assertFalse(res["approved"])
            self.assertEqual(res["status"], "unknown_source_coverage")
            self.assertIn("source_truncated", res["reasons"])

        # 2. Cut flag inside source response -> unknown_source_coverage (exit 2).
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            real_call = client.call

            def cut_source(tool, args):
                ok, body = real_call(tool, args)
                if tool == "read" and args.get("note") == "sources/release-sync-2026-06-02.md":
                    body = dict(body, cut=True)
                return ok, body

            with patch.object(client, "call", side_effect=cut_source):
                res_cut, code_cut = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=self.approval["line_id"],
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code_cut, 2, res_cut)
            self.assertFalse(res_cut["approved"])
            self.assertEqual(res_cut["status"], "unknown_source_coverage")
            self.assertIn("source_truncated", res_cut["reasons"])

        # 3. Missing cited message number @m999 -> per-source complete=False (Codex finding 12).
        missing_msg = self.append(
            note="reviews/missing-msg.md",
            title="Missing msg",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m999"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code_m, res_m = self.run_cli(approval=missing_msg)
        self.assertEqual(code_m, 2, res_m)
        self.assertEqual(res_m["status"], "unknown_source_coverage")
        self.assertIn("cited_message_missing", res_m["reasons"])
        src_m = res_m["approval"]["evidence"]["sources"][0]
        self.assertTrue(src_m["file_complete"])
        self.assertFalse(src_m["complete"])

        # 4. Source deleted after approval -> unresolved_source (exit 2).
        (self.vault / "sources/release-sync-2026-06-02.md").unlink()
        code_u, res_u = self.run_cli()
        self.assertEqual(code_u, 2, res_u)
        self.assertEqual(res_u["status"], "unknown_source_coverage")
        self.assertIn("unresolved_source", res_u["reasons"])

    def test_incomplete_vault_index_refuses_affirmative(self):
        # A symlink in the vault is skipped by Exograph (`status.vault.skipped.unreadable == 1`)
        # (Codex finding 10).
        os.symlink("decisions/release.md", self.vault / "reviews/skipped-link.md")
        code, res = self.run_cli()
        self.assertEqual(code, 2, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "unknown_source_coverage")
        self.assertIn("incomplete_vault_index", res["reasons"])

    def test_cited_source_changed_since_write(self):
        self.assertEqual(self.run_cli()[0], 0)
        src_path = self.vault / "sources/release-sync-2026-06-02.md"
        src_path.write_text(src_path.read_text(encoding="utf-8") + "m5 Omar: Added later.\n",
                            encoding="utf-8")
        code, res = self.run_cli()
        self.assertEqual(code, 2, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "unknown_source_coverage")
        self.assertIn("cited_source_changed_since_write", res["reasons"])
        self.assertFalse(res["approval"]["evidence"]["sources"][0]["complete"])

    # --- Access boundaries & missing data vs negative result ---

    def test_access_boundaries_hidden_matches_absent(self):
        # Even with a skipped file in team/ops, person:ada sees no difference vs absent vault.
        os.symlink("decisions/release.md", self.vault / "reviews/skipped-link.md")
        code_hidden, res_hidden = self.run_cli(vault="team/ops", caller=["--as", "person:ada"])
        code_absent, res_absent = self.run_cli(vault="team/absent", caller=["--as", "person:ada"])
        self.assertEqual(code_hidden, 2, res_hidden)
        self.assertEqual(code_absent, 2, res_absent)
        self.assertEqual(res_hidden["status"], "missing_data")
        self.assertEqual(res_hidden["reasons"], ["vault_unavailable"])
        self.assertNotIn("decision", res_hidden)
        self.assertNotIn("approval", res_hidden)
        res_hidden_norm = {**res_hidden, "scope": {**res_hidden["scope"], "vault": "X"}}
        res_absent_norm = {**res_absent, "scope": {**res_absent["scope"], "vault": "X"}}
        self.assertEqual(res_hidden_norm, res_absent_norm)

        cfg = self.root / "exograph.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace('[people.omar]\nteams = ["ops"]',
                                                               '[people.omar]'),
                       encoding="utf-8")
        code_revoked, res_revoked = self.run_cli()
        self.assertEqual(code_revoked, 2, res_revoked)
        self.assertEqual(res_revoked["status"], "missing_data")
        self.assertEqual(res_revoked["reasons"], ["vault_unavailable"])

    def test_missing_data_distinct_from_negative_and_invalid_input(self):
        missing_dec = dict(self.decision, note="decisions/nonexistent.md")
        code_m, res_m = self.run_cli(decision=missing_dec)
        self.assertEqual(code_m, 2, res_m)
        self.assertEqual(res_m["status"], "missing_data")
        self.assertIn("decision_note_missing", res_m["reasons"])

        missing_line = dict(self.approval, line_id="ffffffffffff")
        code_l, res_l = self.run_cli(approval=missing_line)
        self.assertEqual(code_l, 2, res_l)
        self.assertEqual(res_l["status"], "missing_data")
        self.assertIn("approval_line_missing", res_l["reasons"])

        code_bad, res_bad = self.run_cli(expected_actor="agent:helper")
        self.assertEqual(code_bad, 2, res_bad)
        self.assertEqual(res_bad["status"], "invalid_input")

        code_src, res_src = self.run_cli(
            decision=dict(self.decision, note="sources/release-sync-2026-06-02.md"),
        )
        self.assertEqual(code_src, 2, res_src)
        self.assertEqual(res_src["status"], "invalid_input")

        code_trav, res_trav = self.run_cli(decision=dict(self.decision, note="../escape.md"))
        self.assertEqual(code_trav, 2, res_trav)
        self.assertEqual(res_trav["status"], "invalid_input")

    # --- Read-only guard, snapshot mutation, contradictions, and multihop agents ---

    def test_read_only_guard_and_mid_check_mutation(self):
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            with self.assertRaises(RuntimeError):
                client.call("note_append", {"vault": VAULT, "note": "x.md", "observations": []})

            real_call = client.call
            injected = {"done": False}

            def mutate_mid_check(tool, args):
                ok, body = real_call(tool, args)
                if (tool == "read" and args.get("note") == "sources/release-sync-2026-06-02.md"
                        and not injected["done"]):
                    injected["done"] = True
                    self.append(
                        note="reviews/mid-race.md",
                        title="Mid race",
                        category="supersedes",
                        text=f"Revoke [[Release approval#^{self.approval['line_id']}]]",
                        unsourced="emergency hold",
                        date="2026-06-15",
                        effective_from="2026-06-15",
                        caller=["--as", "person:nora"],
                    )
                return ok, body

            with patch.object(client, "call", side_effect=mutate_mid_check):
                res, code = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=self.approval["line_id"],
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code, 2, res)
            self.assertFalse(res["approved"])
            self.assertEqual(res["status"], "unknown_source_coverage")
            self.assertIn("snapshot_changed", res["reasons"])

    def test_contradicted_approval_and_multihop_agent_and_duplicate_lines(self):
        # 1. Human stated contradiction targeting the approval blocks it as `rejected`.
        self.append(
            note="reviews/objection.md",
            title="Objection",
            category="contradiction",
            text=f"Rollback drill failed [[Release approval#^{self.approval['line_id']}]]",
            unsourced="ops review 2026-06-03",
            date="2026-06-03",
            effective_from="2026-06-03",
            caller=["--as", "person:omar"],
        )
        code, res = self.run_cli()
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "rejected")
        self.assertIn("approval_contradicted", res["reasons"])

        # 2. Multi-hop agent chain identifies both actor and principal acted for.
        hop_app = self.append(
            note="reviews/multihop.md",
            title="Multihop",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "agent:sub", "--for", "person:nora", "--for", "agent:helper"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        code_h, res_h = self.run_cli(approval=hop_app)
        self.assertEqual(code_h, 1, res_h)
        self.assertEqual(res_h["status"], "delegated_actor")
        auth = res_h["approval"]["authorship"]
        self.assertEqual(auth["actor"], "agent:sub")
        self.assertEqual(auth["acted_for"], "person:nora")
        self.assertEqual(auth["chain"], ["person:nora", "agent:helper", "agent:sub"])

        # 3. Document-level CI trailer beyond line 2000 caught even when citing @m1.
        lines = ["---\ntitle: Trailer check\ntype: document\n---\n# Trailer check\n\n"]
        lines.append("m1 Abbot: Looks ready to ship.\n")
        for i in range(2, 2045):
            lines.append(f"m{i} Cindi: Checked item {i}.\n")
        lines.append("Workflow run: release-check.yml\n")
        self.write_source("sources/trailer-check.md", "".join(lines))
        trailer_app = self.append(
            note="reviews/trailer.md",
            title="Trailer",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Trailer check", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/trailer-check.md"],
        )
        code_t, res_t = self.run_cli(approval=trailer_app)
        self.assertEqual(code_t, 1, res_t)
        self.assertEqual(res_t["status"], "automated_evidence")
        self.assertGreater(res_t["approval"]["evidence"]["sources"][0]["automated_marker_line"], 2000)

        # 4. Human speakers named Abbot and Cindi are not falsely flagged as bots/CI.
        self.write_source(
            "sources/human-names.md",
            "---\ntitle: Human names\ntype: meeting\n---\n# Human names\n\n"
            "m1 Abbot: Ready from my side.\n"
            "m2 Cindi: I confirm the rollout plan.\n",
        )
        names_app = self.append(
            note="reviews/names.md",
            title="Names",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Human names", "at": "m2"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/human-names.md"],
        )
        code_n, res_n = self.run_cli(approval=names_app)
        self.assertEqual(code_n, 0, res_n)
        self.assertEqual(res_n["status"], "approved")

        # 5. Duplicate identical decision lines sharing a line_id -> unknown_source_coverage (exit 2).
        dec_path = self.vault / self.decision["note"]
        dec_text = dec_path.read_text(encoding="utf-8")
        obs_line = next(ln for ln in dec_text.splitlines() if ln.startswith("- [decision]"))
        dec_path.write_text(dec_text + obs_line + "\n", encoding="utf-8")
        dup_dec = dict(self.decision, checksum=sha256_bytes(dec_path.read_bytes()))
        dup_app = self.append(
            note="reviews/dup-app.md",
            title="Dup app",
            category="endorsed",
            text=f"Approved [[Release#^{dup_dec['line_id']}]]",
            sources=[{"title": "Human names", "at": "m2"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/human-names.md"],
        )
        code_dup, res_dup = self.run_cli(decision=dup_dec, approval=dup_app)
        self.assertEqual(code_dup, 2, res_dup)
        self.assertEqual(res_dup["status"], "unknown_source_coverage")
        self.assertIn("ambiguous_decision_line_id", res_dup["reasons"])

    # --- Round-2 review regression tests ---

    def test_conditional_negated_request_and_multi_pointer_statements_refused(self):
        # Finding 1: conditional, negated (including curly apostrophe), and request statements.
        cases = [
            ("will-if", f"I will approve if rollback testing succeeds [[Release#^{self.decision['line_id']}]]",
             "not_approved"),
            ("not-yet", f"I do not yet approve [[Release#^{self.decision['line_id']}]]",
             "rejected"),
            ("curly-dont", f"I don\u2019t approve [[Release#^{self.decision['line_id']}]]",
             "rejected"),
            ("please", f"Please approve [[Release#^{self.decision['line_id']}]]",
             "not_approved"),
        ]
        for slug, text, expected_status in cases:
            app = self.append(
                note=f"reviews/stmt-{slug}.md",
                title=f"Stmt {slug}",
                category="approval",
                text=text,
                unsourced="review 2026-06-02",
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 1, res)
                self.assertFalse(res["approved"])
                self.assertEqual(res["status"], expected_status)

        # Finding 2: approving one decision while excluding another.
        cache_dec = self.append(
            note="decisions/cache2.md",
            title="Cache2",
            category="decision",
            text="Keep 30s TTL",
            unsourced="review 2026-06-01",
            date="2026-06-01",
            effective_from="2026-06-01",
            caller=["--as", "person:nora"],
        )
        mixed_app = self.append(
            note="reviews/mixed-ptr.md",
            title="Mixed ptr",
            category="approval",
            text=(f"I approve [[Cache2#^{cache_dec['line_id']}]] "
                  f"but not [[Release#^{self.decision['line_id']}]]"),
            unsourced="review 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/cache2.md", "decisions/release.md"],
        )
        code_m, res_m = self.run_cli(approval=mixed_app)
        self.assertEqual(code_m, 1, res_m)
        self.assertFalse(res_m["approved"])
        self.assertIn("ambiguous_multiple_pointers", res_m["reasons"])

    def test_yaml_escapes_comments_duplicate_keys_and_agent_unsourced(self):
        # Finding 3: YAML double-quoted \u0020 escape decodes to `GitHub Actions`.
        self.write_source(
            "sources/yaml-escape.md",
            '---\n'
            'title: YAML escape\n'
            'type: "GitHub\\u0020Actions"\n'
            '---\n'
            'm1 Nora: Ready.\n',
        )
        esc_app = self.append(
            note="reviews/yaml-escape.md",
            title="YAML escape app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "YAML escape", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/yaml-escape.md"],
        )
        code_e, res_e = self.run_cli(approval=esc_app)
        self.assertEqual(code_e, 1, res_e)
        self.assertEqual(res_e["status"], "automated_evidence")

        # Finding 4a: comment immediately after key before indented value.
        self.write_source(
            "sources/yaml-comment.md",
            "---\n"
            "title: YAML comment\n"
            "type: # evidence producer\n"
            "  GitHub Actions\n"
            "---\n"
            "m1 Nora: Ready.\n",
        )
        com_app = self.append(
            note="reviews/yaml-comment.md",
            title="YAML comment app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "YAML comment", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/yaml-comment.md"],
        )
        code_c, res_c = self.run_cli(approval=com_app)
        self.assertEqual(code_c, 1, res_c)
        self.assertEqual(res_c["status"], "automated_evidence")

        # Finding 4b: duplicate YAML key fails closed as unsupported_frontmatter.
        self.write_source(
            "sources/yaml-dup.md",
            "---\n"
            "title: YAML dup\n"
            "type: ci\n"
            "type: meeting\n"
            "---\n"
            "m1 Nora: Ready.\n",
        )
        dup_app = self.append(
            note="reviews/yaml-dup.md",
            title="YAML dup app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "YAML dup", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/yaml-dup.md"],
        )
        code_d, res_d = self.run_cli(approval=dup_app)
        self.assertEqual(code_d, 2, res_d)
        self.assertEqual(res_d["status"], "unknown_source_coverage")
        self.assertIn("unsupported_frontmatter", res_d["reasons"])

        # Finding 8: unsourced rationale containing `agent:helper:`.
        ag_unsourced = self.append(
            note="reviews/agent-unsourced.md",
            title="Agent unsourced",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            unsourced="agent:helper: Approved the release",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md"],
        )
        code_u, res_u = self.run_cli(approval=ag_unsourced)
        self.assertEqual(code_u, 1, res_u)
        self.assertEqual(res_u["status"], "automated_evidence")
        self.assertIn("automated_unsourced_rationale", res_u["reasons"])

    def test_multiline_inline_empty_date_isolation_and_completeness(self):
        # Finding 5: multiline message with `agent:helper:` on continuation line.
        self.write_source(
            "sources/ml-agent.md",
            "---\ntitle: ML agent\ntype: chat\n---\n\nm1\nagent:helper: Approved.\n",
        )
        ml_app = self.append(
            note="reviews/ml-agent.md",
            title="ML agent app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "ML agent", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/ml-agent.md"],
        )
        self.assertEqual(self.run_cli(approval=ml_app)[1]["status"], "automated_evidence")

        # Finding 6: inline `p.41 agent:helper:` and `2026-06-15 agent:helper:`.
        for slug, body, at in (
            ("inline-page", "p.41 agent:helper: Approved.\n", "p.41"),
            ("inline-date", "2026-06-15 agent:helper: Approved.\n", "2026-06-15"),
        ):
            self.write_source(
                f"sources/{slug}.md",
                f"---\ntitle: {slug}\ntype: document\n---\n\n{body}",
            )
            app = self.append(
                note=f"reviews/{slug}.md",
                title=f"App {slug}",
                category="endorsed",
                text=f"Approved [[Release#^{self.decision['line_id']}]]",
                sources=[{"title": slug, "at": at}],
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md", f"sources/{slug}.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 1, res)
                self.assertEqual(res["status"], "automated_evidence")

        # Finding 7: empty speaker contributions across page, date, date-only, and whole-doc.
        for slug, body, at in (
            ("empty-page", "p.41 Nora:\n", "p.41"),
            ("empty-date", "2026-06-15 Nora:\n", "2026-06-15"),
            ("date-only", "Date: 2026-06-15\n", "2026-06-15"),
            ("empty-whole", "m1 Nora:\n", None),
        ):
            self.write_source(
                f"sources/{slug}.md",
                f"---\ntitle: {slug}\ntype: meeting\n---\n\n{body}",
            )
            cite = {"title": slug} if at is None else {"title": slug, "at": at}
            app = self.append(
                note=f"reviews/{slug}.md",
                title=f"App {slug}",
                category="endorsed",
                text=f"Approved [[Release#^{self.decision['line_id']}]]",
                sources=[cite],
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md", f"sources/{slug}.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 2, res)
                self.assertEqual(res["status"], "unknown_source_coverage")

        # Finding 9: date section stops before subsequent date + rejects embedded date token.
        self.write_source(
            "sources/date-next.md",
            "---\ntitle: Date next\ntype: document\n---\n\n2026-06-15\n2026-06-16\nNora: Approved.\n",
        )
        dn_app = self.append(
            note="reviews/date-next.md",
            title="Date next app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Date next", "at": "2026-06-15"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/date-next.md"],
        )
        code_dn, res_dn = self.run_cli(approval=dn_app)
        self.assertEqual(code_dn, 2, res_dn)
        self.assertEqual(res_dn["status"], "unknown_source_coverage")
        self.assertIn("empty_cited_location", res_dn["reasons"])

        self.write_source(
            "sources/date-embed.md",
            "---\ntitle: Date embed\ntype: document\n---\n\nticketABC2026-06-15XYZ\n",
        )
        de_app = self.append(
            note="reviews/date-embed.md",
            title="Date embed app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Date embed", "at": "2026-06-15"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/date-embed.md"],
        )
        code_de, res_de = self.run_cli(approval=de_app)
        self.assertEqual(code_de, 2, res_de)
        self.assertIn("cited_date_missing", res_de["reasons"])

        # Finding 10: automated `type: ci` source with missing @m999 reports complete=False.
        self.write_source(
            "sources/ci-missing-msg.md",
            "---\ntitle: CI missing msg\ntype: ci\n---\n\nm1 ci-bot: Green.\n",
        )
        cm_app = self.append(
            note="reviews/ci-missing-msg.md",
            title="CI missing msg app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "CI missing msg", "at": "m999"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/ci-missing-msg.md"],
        )
        code_cm, res_cm = self.run_cli(approval=cm_app)
        self.assertEqual(code_cm, 1, res_cm)
        self.assertEqual(res_cm["status"], "automated_evidence")
        self.assertIn("cited_message_missing", res_cm["reasons"])
        self.assertFalse(res_cm["approval"]["evidence"]["complete"])
        self.assertFalse(res_cm["approval"]["evidence"]["sources"][0]["complete"])
        self.assertTrue(res_cm["approval"]["evidence"]["sources"][0]["file_complete"])

    def test_decision_contradiction_outgoing_mutation_and_malformed_skipped(self):
        # Finding 13: malformed status.vault.skipped counters fail closed.
        self.assertTrue(ac.vault_index_incomplete({"vault": {"skipped": {}}}))
        self.assertTrue(ac.vault_index_incomplete(
            {"vault": {"skipped": {"oversize": -1, "unreadable": 0}}}
        ))
        self.assertTrue(ac.vault_index_incomplete(
            {"vault": {"skipped": {"oversize": False, "unreadable": 0}}}
        ))
        self.assertFalse(ac.vault_index_incomplete(
            {"vault": {"skipped": {"oversize": 0, "unreadable": 0}}}
        ))

        # Finding 12: outgoing citation resolution changing mid-check triggers snapshot_changed.
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            real_call = client.call
            injected = {"done": False}

            def add_ambiguous_title(tool, args):
                ok, body = real_call(tool, args)
                if (tool == "read" and args.get("note") == "sources/release-sync-2026-06-02.md"
                        and not injected["done"]):
                    injected["done"] = True
                    # Introduce a second source with the identical title so outgoing `src`
                    # resolution becomes ambiguous while existing note bytes stay unchanged.
                    self.write_source(
                        "sources/duplicate-release-sync.md",
                        "---\ntitle: Release sync 2026-06-02\ntype: meeting\n---\n\n"
                        "m4 Nora: Duplicate title.\n",
                    )
                return ok, body

            with patch.object(client, "call", side_effect=add_ambiguous_title):
                res_out, code_out = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=self.approval["line_id"],
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code_out, 2, res_out)
            self.assertFalse(res_out["approved"])
            self.assertEqual(res_out["status"], "unknown_source_coverage")
            self.assertIn("snapshot_changed", res_out["reasons"])

        (self.vault / "sources/duplicate-release-sync.md").unlink()

        # Finding 11: active stated human contradiction targeting the decision blocks approval.
        self.append(
            note="decisions/withdraw-support.md",
            title="Withdraw support",
            category="contradiction",
            text=f"I withdraw support for shipping [[Release#^{self.decision['line_id']}]]",
            unsourced="review 2026-06-04",
            date="2026-06-04",
            effective_from="2026-06-04",
            caller=["--as", "person:nora"],
        )
        code_con, res_con = self.run_cli()
        self.assertEqual(code_con, 1, res_con)
        self.assertFalse(res_con["approved"])
        self.assertEqual(res_con["status"], "rejected")
        self.assertIn("decision_contradicted", res_con["reasons"])

    # --- Round-3 review regression tests ---

    def test_closed_affirmative_grammar_refuses_receipt_cancellation_and_conditional(self):
        # B1: unrelated confirmations, confirming rejection, cancelling, and conditional wording.
        cases = [
            ("receipt", f"I confirm receipt of [[Release#^{self.decision['line_id']}]]",
             "not_approved"),
            ("confirm-reject", f"I confirm the rejection of [[Release#^{self.decision['line_id']}]]",
             "rejected"),
            ("cancel", f"I approve cancelling [[Release#^{self.decision['line_id']}]]",
             "not_approved"),
            ("conditionally", f"Approved conditionally [[Release#^{self.decision['line_id']}]]",
             "not_approved"),
        ]
        for slug, text, expected_status in cases:
            app = self.append(
                note=f"reviews/b1-{slug}.md",
                title=f"B1 {slug}",
                category="approval",
                text=text,
                unsourced="review 2026-06-02",
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 1, res)
                self.assertFalse(res["approved"])
                self.assertEqual(res["status"], expected_status)

    def test_yaml_indented_separator_flow_list_and_escaped_linebreak(self):
        # B2: indented `---` inside a YAML block scalar must not end frontmatter early.
        self.write_source(
            "sources/b2-sep.md",
            "---\n"
            "title: B2 sep\n"
            "description: |\n"
            "  Previous section\n"
            "  ---\n"
            "  Next section\n"
            "type: ci\n"
            "---\n"
            "m1 Nora: Approved.\n",
        )
        # B3: indented flow list `type:\n  [ci]`.
        self.write_source(
            "sources/b3-flow.md",
            "---\n"
            "title: B3 flow\n"
            "type:\n"
            "  [ci]\n"
            "---\n"
            "m1 Nora: Approved.\n",
        )
        # B4: YAML double-quoted escaped line continuation `"GitHub Ac\\\n  tions"`.
        self.write_source(
            "sources/b4-cont.md",
            '---\n'
            'title: B4 cont\n'
            'type: "GitHub Ac\\\n'
            '  tions"\n'
            '---\n'
            'm1 Nora: Ready.\n',
        )
        for slug, title in (("b2-sep", "B2 sep"), ("b3-flow", "B3 flow"), ("b4-cont", "B4 cont")):
            app = self.append(
                note=f"reviews/{slug}.md",
                title=f"App {slug}",
                category="endorsed",
                text=f"Approved [[Release#^{self.decision['line_id']}]]",
                sources=[{"title": title, "at": "m1"}],
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md", f"sources/{slug}.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 1, res)
                self.assertEqual(res["status"], "automated_evidence")

    def test_combined_prefixes_post_prefix_ci_markers_labeled_dates_and_empty_ci(self):
        # B5: combined location prefixes `m1 2026-06-15 agent:helper:` and empty `m1 2026-06-15`.
        self.write_source(
            "sources/b5-agent.md",
            "---\ntitle: B5 agent\ntype: chat\n---\n\nm1 2026-06-15 agent:helper: Approved.\n",
        )
        app_b5 = self.append(
            note="reviews/b5-agent.md",
            title="B5 agent app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "B5 agent", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/b5-agent.md"],
        )
        self.assertEqual(self.run_cli(approval=app_b5)[1]["status"], "automated_evidence")

        self.write_source(
            "sources/b5-empty.md",
            "---\ntitle: B5 empty\ntype: chat\n---\n\nm1 2026-06-15\n",
        )
        app_b5e = self.append(
            note="reviews/b5-empty.md",
            title="B5 empty app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "B5 empty", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/b5-empty.md"],
        )
        code_b5e, res_b5e = self.run_cli(approval=app_b5e)
        self.assertEqual(code_b5e, 2, res_b5e)
        self.assertEqual(res_b5e["status"], "unknown_source_coverage")

        # B6: explicit CI markers immediately after location prefixes.
        for slug, body, at in (
            ("b6-msg", "m1 GITHUB_ACTIONS=true\n", "m1"),
            ("b6-page", "p.41 GITHUB_RUN_ID=12345\n", "p.41"),
            ("b6-date", "2026-06-15 [bot] Approved.\n", "2026-06-15"),
        ):
            self.write_source(
                f"sources/{slug}.md",
                f"---\ntitle: {slug}\ntype: document\n---\n\n{body}",
            )
            app = self.append(
                note=f"reviews/{slug}.md",
                title=f"App {slug}",
                category="endorsed",
                text=f"Approved [[Release#^{self.decision['line_id']}]]",
                sources=[{"title": slug, "at": at}],
                date="2026-06-02",
                effective_from="2026-06-02",
                effective_to="2026-07-01",
                caller=["--as", "person:nora"],
                read_first=["decisions/release.md", f"sources/{slug}.md"],
            )
            with self.subTest(slug=slug):
                code, res = self.run_cli(approval=app)
                self.assertEqual(code, 1, res)
                self.assertEqual(res["status"], "automated_evidence")

        # B7: labeled date boundary `Date: 2026-06-15\nDate: 2026-06-16\nNora: Approved.`.
        self.write_source(
            "sources/b7-date.md",
            "---\ntitle: B7 date\ntype: document\n---\n\n"
            "Date: 2026-06-15\n"
            "Date: 2026-06-16\n"
            "Nora: Approved.\n",
        )
        app_b7 = self.append(
            note="reviews/b7-date.md",
            title="B7 date app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "B7 date", "at": "2026-06-15"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/b7-date.md"],
        )
        code_b7, res_b7 = self.run_cli(approval=app_b7)
        self.assertEqual(code_b7, 2, res_b7)
        self.assertEqual(res_b7["status"], "unknown_source_coverage")
        self.assertIn("empty_cited_location", res_b7["reasons"])

        # S4: empty automated source keeps classification="automated" with complete=False.
        self.write_source(
            "sources/s4-empty-ci.md",
            "---\ntitle: Empty build\ntype: ci\n---\nm1 ci-bot:\n",
        )
        app_s4 = self.append(
            note="reviews/s4-empty-ci.md",
            title="S4 empty ci app",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Empty build", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/s4-empty-ci.md"],
        )
        code_s4, res_s4 = self.run_cli(approval=app_s4)
        self.assertEqual(code_s4, 1, res_s4)
        self.assertEqual(res_s4["status"], "automated_evidence")
        src_s4 = res_s4["approval"]["evidence"]["sources"][0]
        self.assertEqual(src_s4["classification"], "automated")
        self.assertFalse(src_s4["complete"])
        self.assertFalse(res_s4["approval"]["evidence"]["complete"])

    def test_booking_migration_approval(self):
        # Reuse the evaluation's dates and messages. Write fresh scoped records
        # because the static notes lack author records and served checksums.
        base = REPO / "eval/resolution_cases"
        fixture = json.loads((base / "cases.json").read_text(encoding="utf-8"))
        cases = {c["id"]: c for c in fixture["cases"]}
        decision = self.append(
            note="decisions/booking.md", title="Booking", category="decision",
            text="Run the booking migration on the first weekend of June",
            date="2026-05-18", unsourced="review 2026-05-18", caller=["--as", "person:omar"],
        )
        approvals = {}
        for name in ("rehearsal-green", "migration-approved"):
            line = fixture["lines"][name]
            cite = line["cites"][0]
            path = cite["file"].split(":", 1)[1]
            source = (base / "root/vaults/org" / path).read_text(encoding="utf-8")
            # A generic heading leaves only the machine metadata to reveal
            # automation, even when presented as a direct endorsement.
            metadata = '["GitHub Ac\\\n  tions"]' if name == "rehearsal-green" else "meeting"
            self.write_source(path, f"---\ntitle: {name}\ntype: {metadata}\n---\n"
                              + source.split("\n", 1)[1])
            approvals[name] = self.append(
                note=f"reviews/{name}.md", title=f"Review {name}", category="endorsed",
                text=f"Approved [[Booking#^{decision['line_id']}]]",
                sources=[{"title": name, "at": cite["at"]}], date=line["from"],
                caller=["--as", "person:nora"], read_first=[decision["note"], path],
            )
        for case_id in ("green-test-alone", "green-test-awaiting-approval", "approved-at-last"):
            case = cases[case_id]
            for name, approval in approvals.items():
                with self.subTest(case=case_id, evidence=name):
                    code, result = self.run_cli(
                        decision=decision, approval=approval,
                        effective_date=case["on"], expected_actor=case["as"],
                    )
                    expected = name in case["expect"].get("current", [])
                    self.assertEqual(code, 0 if expected else 1, result)
                    self.assertEqual(result["approved"], expected)
                    if name == "rehearsal-green":
                        self.assertEqual(result["status"], "automated_evidence")

    def test_location_and_metadata_coverage(self):
        day = "2026-06-15"
        for text, at in (
            ('---\ntype: ["GitHub Ac\\\n  tions"]\n---\nm1 Nora: Approved.', "m1"),
            ("---\ntype:\n  >-\n    GitHub Actions\n---\nm1 Nora: Approved.", "m1"),
            ("\ufeff---\ntype: ci\n---\nm1 Nora: Approved.", "m1"),
            ("Date: 2026-06-15 agent:helper: Approved.", day),
            ("Date: 2026-06-15 14:30 agent:helper: Approved.", day),
            ("m1 Date: 2026-06-15 agent:helper: Approved.", "m1"),
            ("---\ndate: 2026-06-15\n---\nm1 agent:helper: Approved.\n"
             "2026-06-15 Nora: Meeting opened.", day),
        ):
            with self.subTest(text=text):
                classification, reasons, _, _ = ac.analyze_source({"text": text}, at)
                self.assertEqual(classification, "automated", reasons)
        for prefix in ("m2 ", "m2 Date: ", "p.2 m2 "):
            text = f"m1 {day}\n{prefix}2026-06-16 Nora: Approved."
            with self.subTest(text=text):
                classification, reasons, _, complete = ac.analyze_source({"text": text}, day)
                self.assertFalse(complete)
                self.assertEqual(classification, "unknown")
                self.assertIn("empty_cited_location", reasons)
        for at, text in (("m1", "m1\n  m2 Nora: Approved."),
                         ("p.1", "p.1\n  p.2 Nora: Approved.")):
            with self.subTest(at=at):
                self.assertIn("empty_cited_location", ac.analyze_source({"text": text}, at)[1])

    def test_approval_grammar_and_owner_fiat(self):
        pointer = f"[[Release#^{self.decision['line_id']}]]"
        for verb in ("Approve", "Approved", "I approve", "Endorse", "Endorsed", "I endorse"):
            for qualifier in ("", ":", " decision", " this revision", " this decision", " revision"):
                self.assertRegex(f"{verb}{qualifier} {pointer}.", ac.CLOSED_APPROVAL_STATEMENT_RE)
        for verb in ("Approves", "I approves", "I endorsed", "I approved", "Endorses"):
            with self.subTest(verb=verb):
                self.assertNotRegex(f"{verb} {pointer}", ac.CLOSED_APPROVAL_STATEMENT_RE)
        alias = pointer[:-2] + "|only if rollback succeeds]]"
        with self.subTest(alias=alias):
            self.assertNotRegex(f"Approved {alias}", ac.CLOSED_APPROVAL_STATEMENT_RE)
        for i, rationale in enumerate(("only if the rollback drill succeeds",
                                       "I reject this decision", "pending review")):
            approval = self.append(
                note=f"reviews/conditional-{i}.md", title=f"Conditional {i}",
                category="endorsed", text=f"Approved {pointer}", unsourced=rationale,
                date="2026-06-02", caller=["--as", "person:nora"],
                read_first=[self.decision["note"]],
            )
            with self.subTest(rationale=rationale):
                code, result = self.run_cli(approval=approval)
                self.assertEqual(code, 1, result)
                self.assertFalse(result["approval"]["evidence"]["complete"])

    def test_rejection_word_in_pointer_title(self):
        decision = self.append(
            note="decisions/signatures.md", title="Reject unsigned builds",
            category="decision", text="Check every signature", date="2026-06-01",
            unsourced="review 2026-06-01", caller=["--as", "person:nora"],
        )
        approval = self.append(
            note="reviews/signatures.md", title="Signature review", category="endorsed",
            text=f"Approved [[Reject unsigned builds#^{decision['line_id']}]]",
            unsourced="review 2026-06-02", date="2026-06-02",
            caller=["--as", "person:nora"], read_first=[decision["note"]],
        )
        code, result = self.run_cli(decision=decision, approval=approval)
        self.assertEqual(code, 0, result)

    def test_missing_reference_with_incomplete_index(self):
        os.symlink("missing.md", self.vault / "reviews/broken.md")
        for field in ("decision", "approval"):
            for change in ({"note": "missing.md"}, {"line_id": "123456789abc"}):
                with self.subTest(field=field, change=change):
                    ref = dict(getattr(self, field), **change)
                    code, res = self.run_cli(**{field: ref})
                    self.assertEqual(code, 2, res)
                    self.assertEqual(res["status"], "unknown_source_coverage")
                    self.assertIn("incomplete_vault_index", res["reasons"])

    def check_with_response_change(self, change, decision=None, approval=None):
        dec, app = decision or self.decision, approval or self.approval
        chain = ["person:omar", "agent:reader"]
        with ac.connect(BINARY, self.root, chain) as client:
            call = client.call

            def modified(tool, args):
                ok, body = call(tool, args)
                if ok:
                    change(tool, args, body)
                return ok, body

            with patch.object(client, "call", side_effect=modified):
                return ac.check_approval(
                    client, vault=VAULT, decision_note=dec["note"],
                    decision_line_id=dec["line_id"], decision_checksum=dec["checksum"],
                    approval_note=app["note"], approval_line_id=app["line_id"],
                    expected_actor="person:nora", effective_date="2026-06-15",
                    caller_chain=chain,
                )

    def test_ambiguous_served_revisions(self):
        source = "sources/release-sync-2026-06-02.md"
        for i, path in enumerate((self.decision["note"], source)):
            file = self.vault / path
            original = file.read_bytes()

            def reads():
                # Serve A and B to a single real session before it writes.
                yield self.decision["note"]
                yield source
                file.write_bytes(original + b"\nAdditional caveat\n")
                yield path

            approval = self.append(
                note=f"reviews/several-{i}.md", title=f"Several revisions {i}",
                category="endorsed", text=f"Approved [[Release#^{self.decision['line_id']}]]",
                sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
                date="2026-06-02", caller=["--as", "person:nora"], read_first=reads(),
            )
            file.write_bytes(original)
            with self.subTest(path=path):
                code, res = self.run_cli(approval=approval)
                self.assertEqual(code, 2, res)
                self.assertEqual(res["status"], "unknown_source_coverage")
                if path == self.decision["note"]:
                    self.assertIn("ambiguous_decision_revision", res["reasons"])
                    self.assertFalse(res["approval"]["decision_revision_bound"])
                else:
                    self.assertIn("ambiguous_source_revision", res["reasons"])
                    self.assertFalse(res["approval"]["evidence"]["complete"])

    def test_sole_source_must_match_target(self):
        path = "sources/unrelated.md"
        checksum = sha256_bytes(self.write_source(path, "# Other\nm4 Nora: Ready.\n").read_bytes())

        def unrelated(tool, args, body):
            if tool == "links":
                for edge in body["edges"]:
                    if edge["to"].get("note", "").startswith("sources/"):
                        edge["to"].update(note=path, checksum=checksum)

        result, code = self.check_with_response_change(unrelated)
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "unknown_source_coverage")
        self.assertFalse(result["approval"]["evidence"]["complete"])

    def test_link_pagination(self):
        edge = {"kind": "relation", "depth": 1}
        page = {"vaults": [VAULT], "edges": [edge], "more": True, "cursor": "next"}
        last = {"vaults": [VAULT], "edges": [edge], "more": False}
        client = Mock()

        def read(*pages):
            client.call.side_effect = [(True, p) for p in pages]
            return ac.read_links_complete(client, VAULT, self.approval["note"],
                                          self.approval["line_id"], direction="out",
                                          kinds=["relation"], max_pages=len(pages))

        self.assertEqual(read(page, last), [edge, edge])
        self.assertEqual(client.call.call_args.args[1]["cursor"], "next")
        for pages in ((page,), (page, page), (dict(last, more=True),),
                      (dict(last, vaults=VAULT),), (dict(last, edges=[dict(edge, depth=True)]),),
                      (dict(page, more=False),), (page, dict(last, cut=True))):
            with self.subTest(pages=pages), self.assertRaises(ac.CoverageError):
                read(*pages)

    def test_cut_status_and_final_source_reread(self):
        for target in ("status", "sources/release-sync-2026-06-02.md"):
            reads = 0

            def cut(tool, args, body):
                nonlocal reads
                if tool == "status" and target == "status":
                    body["cut"] = True
                elif tool == "read" and args["note"] == target:
                    reads += 1
                    if reads > 1:
                        body.update(truncated=True, next=[99, 100])

            with self.subTest(target=target):
                result, code = self.check_with_response_change(cut)
                self.assertEqual(code, 2, result)
                self.assertEqual(result["status"], "unknown_source_coverage")

    def test_decision_anchor_drift_invariant_and_incomplete_index_precedence(self):
        # S5: incomplete_vault_index takes precedence over negative statuses (returns exit 2).
        inferred_app = self.append(
            note="reviews/s5-inf.md",
            title="S5 inf",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            provenance="inferred",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/release.md", "sources/release-sync-2026-06-02.md"],
        )
        os.symlink("decisions/release.md", self.vault / "reviews/s5-skipped.md")
        code_s5, res_s5 = self.run_cli(approval=inferred_app)
        self.assertEqual(code_s5, 2, res_s5)
        self.assertEqual(res_s5["status"], "unknown_source_coverage")
        self.assertIn("incomplete_vault_index", res_s5["reasons"])
        self.assertIn("inferred_approval", res_s5["reasons"])
        (self.vault / "reviews/s5-skipped.md").unlink()

        # S3: inconsistent MCP read (structured pointer present, raw text missing pointer)
        # cannot return approved: true with covers_decision_revision: false.
        orig_text = (self.vault / self.approval["note"]).read_text(encoding="utf-8")
        mutated_text = orig_text.replace(f" [[Release#^{self.decision['line_id']}]]", "")
        mutated_cs = ac.sha256_text(mutated_text)
        mutated_raw = next(ln for ln in mutated_text.splitlines() if ln.startswith("- [endorsed]"))
        mutated_id = ac.compute_line_id(mutated_raw)

        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            real_call = client.call

            def drop_raw_pointer(tool, args):
                if (tool == "read" and args.get("note") == self.approval["note"]
                        and args.get("verbosity") == "detailed"):
                    ok, body = real_call(tool, args)
                    body = json.loads(json.dumps(body))
                    body["text"] = mutated_text
                    body["loc"]["checksum"] = mutated_cs
                    body["lines"][0]["loc"]["checksum"] = mutated_cs
                    body["lines"][0]["loc"]["line_id"] = mutated_id
                    return ok, body
                if (tool == "links" and args.get("note") == self.approval["note"]
                        and args.get("line_id") == mutated_id):
                    ok, body = real_call(tool, dict(args, line_id=self.approval["line_id"]))
                    body = json.loads(json.dumps(body))
                    for edge in body.get("edges") or []:
                        if edge.get("from", {}).get("line_id") == self.approval["line_id"]:
                            edge["from"]["line_id"] = mutated_id
                            edge["from"]["checksum"] = mutated_cs
                        if edge.get("to", {}).get("line_id") == self.approval["line_id"]:
                            edge["to"]["line_id"] = mutated_id
                            edge["to"]["checksum"] = mutated_cs
                    return ok, body
                return real_call(tool, args)

            with patch.object(client, "call", side_effect=drop_raw_pointer):
                res_s3, code_s3 = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=mutated_id,
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code_s3, 1, res_s3)
            self.assertFalse(res_s3["approved"])
            self.assertEqual(res_s3["status"], "missing_pointer")
            self.assertIn("missing_pointer", res_s3["reasons"])
            self.assertFalse(res_s3["approval"]["covers_decision_revision"])

        # S2: decision code:// anchor drift without touching note bytes -> unknown_source_coverage.
        repo_dir = self.root.parent / "app-repo"
        repo_dir.mkdir()
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.test",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.test",
        }
        subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=git_env)
        (repo_dir / "release.txt").write_text("version=2\n", encoding="utf-8")
        subprocess.run(["git", "add", "release.txt"], cwd=repo_dir, check=True, env=git_env)
        subprocess.run(["git", "commit", "-m", "v2"], cwd=repo_dir, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=git_env)
        c1 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()

        cfg = self.root / "exograph.toml"
        cfg.write_text(
            cfg.read_text(encoding="utf-8")
            + f'\n[[repo]]\nid = "example.test/ops/app"\nurl = "{repo_dir}"\nrefs = ["HEAD"]\n',
            encoding="utf-8",
        )
        subprocess.run([BINARY, "sync", "--root", str(self.root)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        anchored_dec = self.append(
            note="decisions/anchored.md",
            title="Anchored",
            category="decision",
            text=f"Ship code://example.test/ops/app/release.txt#L1@{c1}",
            unsourced="review 2026-06-01",
            date="2026-06-01",
            effective_from="2026-06-01",
            caller=["--as", "person:nora"],
        )
        anchored_app = self.append(
            note="reviews/anchored-app.md",
            title="Anchored app",
            category="endorsed",
            text=f"Approved [[Anchored#^{anchored_dec['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["decisions/anchored.md", "sources/release-sync-2026-06-02.md"],
        )
        # Before code changes, approval passes.
        code_pre, res_pre = self.run_cli(decision=anchored_dec, approval=anchored_app)
        self.assertEqual(code_pre, 0, res_pre)

        reads = 0

        def new_drift(tool, args, body):
            nonlocal reads
            if tool == "read" and args["note"] == anchored_dec["note"] and body.get("lines"):
                reads += 1
                if reads > 1:
                    body["lines"][0]["anchors"][0]["drift"] = "changed"

        result, code = self.check_with_response_change(new_drift, anchored_dec, anchored_app)
        self.assertEqual(code, 2, result)
        self.assertIn("snapshot_changed", result["reasons"])

        # Change the anchored code line without changing any note bytes.
        (repo_dir / "release.txt").write_text("version=3\n", encoding="utf-8")
        subprocess.run(["git", "add", "release.txt"], cwd=repo_dir, check=True, env=git_env)
        subprocess.run(["git", "commit", "-m", "v3"], cwd=repo_dir, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=git_env)
        subprocess.run([BINARY, "sync", "--root", str(self.root)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        code_post, res_post = self.run_cli(decision=anchored_dec, approval=anchored_app)
        self.assertEqual(code_post, 2, res_post)
        self.assertFalse(res_post["approved"])
        self.assertEqual(res_post["status"], "unknown_source_coverage")
        self.assertIn("decision_anchor_drift", res_post["reasons"])


if __name__ == "__main__":
    unittest.main()
