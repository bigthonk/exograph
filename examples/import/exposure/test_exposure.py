#!/usr/bin/env python3
"""Colocated tests for examples/import/exposure (#1337).

Uses public synthetic fixtures in isolated temporary directories. No credentials,
network access, paid model calls, or destination modifications.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

EXPOSURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXPOSURE_DIR.parents[2]
EXPOSURE_SCRIPT = EXPOSURE_DIR / "exposure.py"
PLAN_SCRIPT = REPO_ROOT / "examples/import/plan"
PLAN_BINARY = REPO_ROOT / "target/debug/examples/import"
FIXTURE_SCRIPT = REPO_ROOT / "examples/import/fixture.py"
RUST_BINARY = REPO_ROOT / "rattle/rust/target/debug/exograph"

if str(EXPOSURE_DIR) not in sys.path:
    sys.path.insert(0, str(EXPOSURE_DIR))

import audience  # noqa: E402
import exposure  # noqa: E402
import titles  # noqa: E402


def snapshot(root: Path) -> dict[Path, tuple]:
    """Capture directories, symlinks, modes, timestamps, and hashes to detect any write."""
    result: dict[Path, tuple] = {}
    for path in sorted([root, *root.rglob("*")]):
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            data: object = os.readlink(path)
        elif stat.S_ISREG(st.st_mode):
            data = hashlib.sha256(path.read_bytes()).digest()
        else:
            data = None
        result[path] = (st.st_ino, st.st_mode, st.st_mtime_ns, st.st_ctime_ns, data)
    return result


def make_plan_for_collection(collection: Path, vault: Path, name: str = "private-notes") -> dict:
    """Build a version-1 plan JSON matching `examples/import/plan` for synthetic tests."""
    if PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK) and vault.is_dir():
        out = subprocess.check_output([str(PLAN_SCRIPT), str(collection), str(vault), name], timeout=60)
        return json.loads(out)

    subtree = f"sources/{name}"
    files = []
    ignored = []
    title_groups: dict[str, set[str]] = {}
    incoming_keys: set[str] = set()
    if vault.is_dir():
        for note in titles.scan_vault_notes(vault).notes:
            title_groups.setdefault(note.title.lower(), set()).add(note.vault_path)
    for path in sorted(collection.rglob("*")):
        rel = path.relative_to(collection).as_posix()
        parts = path.relative_to(collection).parts
        if any(part.startswith(".") for part in parts[:-1]):
            continue
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            ignored.append({"source": rel, "reason": "symlink"})
            continue
        if stat.S_ISDIR(st.st_mode):
            if parts[-1].startswith("."):
                ignored.append({"source": rel, "reason": "hidden_directory"})
            continue
        if not stat.S_ISREG(st.st_mode):
            ignored.append({"source": rel, "reason": "not_regular"})
            continue
        if not parts[-1].endswith(".md"):
            ignored.append({"source": rel, "reason": "not_markdown"})
            continue
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        dest = f"{subtree}/{rel}"
        parsed_title, _ = titles.parse_title(dest, raw)
        key = parsed_title.lower()
        incoming_keys.add(key)
        title_groups.setdefault(key, set()).add(dest)
        target = vault / dest
        if vault.is_dir() and target.exists():
            status = "identical" if hashlib.sha256(target.read_bytes()).hexdigest() == sha else "changed"
        else:
            status = "copy"
        files.append(
            {
                "source": rel,
                "destination": dest,
                "size": len(raw),
                "sha256": sha,
                "status": status,
            }
        )
    ambiguous = sorted(sorted(paths) for k, paths in title_groups.items() if len(paths) > 1 and k in incoming_keys)
    return {
        "version": 1,
        "subtree": subtree,
        "files": files,
        "ignored": sorted(ignored, key=lambda item: item["source"]),
        "ambiguous_titles": ambiguous,
    }


def run_cli(*args: str, stdin_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(EXPOSURE_SCRIPT), *args],
        input=stdin_bytes,
        capture_output=True,
        timeout=60,
    )


class TitleParsingTests(unittest.TestCase):
    def test_frontmatter_heading_and_stem_precedence(self):
        self.assertEqual(
            titles.parse_title("sources/notes/field/tokyo.md", b"---\ntitle: 'Field trip'\n---\n# Other\n"),
            ("Field trip", "frontmatter"),
        )
        self.assertEqual(
            titles.parse_title(
                "sources/notes/return.md",
                b"~~~\n# Fenced heading\n~~~\n## Real Heading ##\n",
            ),
            ("Real Heading", "heading"),
        )
        self.assertEqual(
            titles.parse_title(
                "sources/notes/fenced.md",
                b"```md\n# Inside backticks\n```\nBody without heading\n",
            ),
            ("fenced", "filename"),
        )
        self.assertEqual(
            titles.parse_title("sources/notes/.visible.md", b"Plain paragraph only\n"),
            (".visible", "filename"),
        )

    def test_frontmatter_edge_cases_including_rust_whitespace(self):
        self.assertEqual(
            titles.parse_title("a.md", b"\xef\xbb\xbf---\ntitle: \"Quoted \\\"Title\\\"\"\n...\n# Ignored\n"),
            ('Quoted "Title"', "frontmatter"),
        )
        self.assertEqual(
            titles.parse_title("a.md", b"---\ntitle: null\n---\n# Fallback Heading\n"),
            ("Fallback Heading", "heading"),
        )
        self.assertEqual(
            titles.parse_title("a.md", b"---\ntitle: |\n  Line one\n  Line two\n---\n"),
            ("Line one Line two", "frontmatter"),
        )
        self.assertEqual(
            titles.parse_title("a.md", b"---\ntitle: Wrapped\n  across lines # comment\n---\n"),
            ("Wrapped across lines", "frontmatter"),
        )
        self.assertEqual(
            titles.parse_title("lossy.md", b"\xff\n# Heading after bad utf8\n"),
            ("Heading after bad utf8", "heading"),
        )
        # Rust `char::is_whitespace()` excludes U+001C..U+001F (unlike Python `str.isspace()`).
        self.assertEqual(
            titles.parse_title("sep.md", b'---\ntitle: "Budget\\x1c2026"\n---\n'),
            ("Budget\x1c2026", "frontmatter"),
        )


class VerificationMatrixTests(unittest.TestCase):
    """Core verification required by #1337: identical source folders with personal,
    team, and unknown reader policies, excluded files, zero shareable metadata, and
    zero destination changes.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

        self.source = self.base / "private-collection"
        (self.source / "finance").mkdir(parents=True)
        (self.source / ".secret-cache").mkdir()
        (self.source / ".secret-cache/hidden-private.md").write_bytes(b"# Hidden Private Note\n")
        (self.source / "finance/compensation-draft.md").write_bytes(
            b"---\ntitle: 'Q4 Compensation Review'\n---\nConfidential body canary_alpha.\n"
        )
        (self.source / "health-journal.md").write_bytes(
            b"```\n# Not a title\n```\n# Personal Clinic Log\nBody canary_beta.\n"
        )
        (self.source / "shared-already.md").write_bytes(b"# Existing Shared Title\nSame bytes.\n")
        (self.source / "overlap-title.md").write_bytes(b"# Team Charter\nNew file, existing title.\n")
        (self.source / "case-title.md").write_bytes(b"# team charter\nLowercase spelling resolves uniquely.\n")
        (self.source / "scratch.txt").write_bytes(b"Not markdown excluded file.\n")
        (self.source / "alias-link.md").symlink_to("health-journal.md")

        self.root = self.base / "org-root"
        self.personal_vault = self.root / "vaults/person/alex"
        self.team_vault = self.root / "vaults/team/maps"
        self.personal_vault.mkdir(parents=True)
        self.team_vault.mkdir(parents=True)
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "fernway"\n\n'
            '[people.alex]\n'
            'teams = ["maps"]\n\n'
            '[people.blair]\n'
            'teams = ["maps"]\n\n'
            '[people.casey]\n'
            'teams = ["ops"]\n\n'
            '[agents.maps-bot]\n'
            'owner = "team:maps"\n'
            'teams = ["maps"]\n\n'
            '[agents.alex-helper]\n'
            'owner = "person:alex"\n'
            'ceiling = ["person", "team"]\n',
            encoding="utf-8",
        )

        for vault in (self.personal_vault, self.team_vault):
            (vault / "charter.md").write_bytes(b"# Team Charter\nAlready in vault.\n")
            (vault / "sources/private-notes").mkdir(parents=True)
            (vault / "sources/private-notes/shared-already.md").write_bytes(
                b"# Existing Shared Title\nSame bytes.\n"
            )

        self.standalone_vault = self.base / "standalone-vault"
        self.standalone_vault.mkdir()
        (self.standalone_vault / "charter.md").write_bytes(b"# Team Charter\nAlready in vault.\n")
        (self.standalone_vault / "sources/private-notes").mkdir(parents=True)
        (self.standalone_vault / "sources/private-notes/shared-already.md").write_bytes(
            b"# Existing Shared Title\nSame bytes.\n"
        )

        self.unknown_policy_root = self.base / "unknown-policy-root"
        self.unknown_policy_vault = self.unknown_policy_root / "vaults/team/maps"
        self.unknown_policy_vault.mkdir(parents=True)
        (self.unknown_policy_root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "fernway"\n\n'
            '[people.alex]\n'
            'teams = ["maps"]\n\n'
            '[access]\n'
            'external_readers = ["guest:external-auditor"]\n',
            encoding="utf-8",
        )
        (self.unknown_policy_vault / "charter.md").write_bytes(b"# Team Charter\nAlready in vault.\n")

        self.forbidden_metadata = [
            "compensation-draft.md",
            "Q4 Compensation Review",
            "health-journal.md",
            "Personal Clinic Log",
            "shared-already.md",
            "Existing Shared Title",
            "overlap-title.md",
            "case-title.md",
            "Team Charter",
            "team charter",
            "charter.md",
            "scratch.txt",
            "alias-link.md",
            ".secret-cache",
            "hidden-private.md",
            "private-notes",
            "private-collection",
            "canary_alpha",
            "canary_beta",
            "fernway",
            "person/alex",
            "team/maps",
            "alex",
            "blair",
            "casey",
            "maps-bot",
            "alex-helper",
            "external_readers",
            "external-auditor",
            str(self.base),
        ]

    def _assert_no_metadata(self, output: str):
        for secret in self.forbidden_metadata:
            self.assertNotIn(secret, output, f"shareable output leaked metadata: {secret!r}")

    def test_identical_source_personal_team_and_unknown_policy(self):
        before = snapshot(self.base)

        personal_plan = make_plan_for_collection(self.source, self.personal_vault, "private-notes")
        team_plan = make_plan_for_collection(self.source, self.team_vault, "private-notes")
        standalone_plan = make_plan_for_collection(self.source, self.standalone_vault, "private-notes")
        unknown_policy_plan = make_plan_for_collection(self.source, self.unknown_policy_vault, "private-notes")

        # 1. Personal destination
        p_local_res = run_cli(
            "-", str(self.source), str(self.personal_vault), "--json",
            stdin_bytes=json.dumps(personal_plan).encode(),
        )
        self.assertEqual(p_local_res.returncode, 0, p_local_res.stderr.decode())
        p_local = json.loads(p_local_res.stdout)
        self.assertTrue(p_local["completeness"]["complete"])
        self.assertEqual(p_local["destination"]["vault_id"], "person/alex")
        self.assertEqual(p_local["destination"]["audience_status"], "resolved")
        self.assertEqual(p_local["destination"]["audience_kind"], "personal")
        self.assertEqual(p_local["destination"]["known_readers"]["people"], ["person:alex"])
        self.assertEqual(p_local["destination"]["known_readers"]["agents"], [])
        delegated_names = [d["agent"] for d in p_local["destination"]["known_readers"]["delegated_agents"]]
        self.assertEqual(delegated_names, ["agent:alex-helper", "agent:maps-bot"])
        self.assertEqual(p_local["existing_shared_entries"], [])
        self.assertEqual(len(p_local["existing_personal_entries"]), 2)
        self.assertEqual(p_local["existing_unresolved_entries"], [])
        self.assertIsNone(p_local["unresolved_audience"])
        self.assertEqual(len(p_local["proposed_additions"]), 4)
        self.assertTrue(all(item["audience"] == "personal" for item in p_local["proposed_additions"]))
        self.assertEqual(len(p_local["already_present"]), 1)
        self.assertEqual({e["source"] for e in p_local["excluded"]}, {".secret-cache", "alias-link.md", "scratch.txt"})

        p_share_json = run_cli(
            "-", str(self.source), str(self.personal_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(personal_plan).encode(),
        )
        self.assertEqual(p_share_json.returncode, 0, p_share_json.stderr.decode())
        self._assert_no_metadata(p_share_json.stdout.decode() + p_share_json.stderr.decode())
        p_share = json.loads(p_share_json.stdout)
        self.assertTrue(p_share["completeness"]["complete"])
        self.assertEqual(p_share["destination"]["vault_kind"], "person")
        self.assertEqual(p_share["destination"]["audience_kind"], "personal")
        self.assertEqual(
            p_share["destination"]["known_reader_counts"],
            {"people": 1, "agents": 0, "delegated_agents": 2},
        )
        self.assertEqual(p_share["counts"]["existing_shared_entries"], 0)
        self.assertEqual(p_share["counts"]["existing_personal_entries"], 2)
        self.assertEqual(p_share["counts"]["proposed_additions_shared"], 0)
        self.assertEqual(p_share["counts"]["proposed_additions_personal"], 4)
        self.assertEqual(p_share["counts"]["proposed_additions_unresolved"], 0)
        self.assertEqual(p_share["counts"]["newly_discoverable_filenames"], 4)
        self.assertEqual(p_share["counts"]["newly_discoverable_titles"], 3)
        self.assertEqual(p_share["counts"]["excluded"], 3)

        p_share_text = run_cli(
            "-", str(self.source), str(self.personal_vault), "--shareable",
            stdin_bytes=json.dumps(personal_plan).encode(),
        )
        self.assertEqual(p_share_text.returncode, 0)
        self._assert_no_metadata(p_share_text.stdout.decode() + p_share_text.stderr.decode())

        # 2. Team destination
        t_local_res = run_cli(
            "-", str(self.source), str(self.team_vault), "--json",
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_local_res.returncode, 0, t_local_res.stderr.decode())
        t_local = json.loads(t_local_res.stdout)
        self.assertTrue(t_local["completeness"]["complete"])
        self.assertEqual(t_local["destination"]["vault_id"], "team/maps")
        self.assertEqual(t_local["destination"]["audience_status"], "resolved")
        self.assertEqual(t_local["destination"]["audience_kind"], "shared")
        self.assertEqual(t_local["destination"]["known_readers"]["people"], ["person:alex", "person:blair"])
        self.assertEqual(t_local["destination"]["known_readers"]["agents"], ["agent:maps-bot"])
        self.assertEqual(
            t_local["destination"]["known_readers"]["delegated_agents"],
            [
                {"agent": "agent:alex-helper", "owner": "person:alex", "acting_for": ["person:alex"]},
                {"agent": "agent:maps-bot", "owner": "team:maps", "acting_for": ["person:alex", "person:blair"]},
            ],
        )
        self.assertEqual(
            [e["vault_path"] for e in t_local["existing_shared_entries"]],
            ["charter.md", "sources/private-notes/shared-already.md"],
        )
        self.assertEqual(t_local["existing_personal_entries"], [])
        self.assertIsNone(t_local["unresolved_audience"])
        by_source = {item["source"]: item for item in t_local["proposed_additions"]}
        self.assertEqual(by_source["finance/compensation-draft.md"]["title"], "Q4 Compensation Review")
        self.assertEqual(by_source["finance/compensation-draft.md"]["title_source"], "frontmatter")
        self.assertTrue(by_source["finance/compensation-draft.md"]["newly_discoverable_filename"])
        self.assertTrue(by_source["finance/compensation-draft.md"]["newly_discoverable_title"])
        self.assertEqual(by_source["health-journal.md"]["title"], "Personal Clinic Log")
        self.assertEqual(by_source["health-journal.md"]["title_source"], "heading")
        self.assertTrue(by_source["health-journal.md"]["newly_discoverable_title"])
        self.assertTrue(by_source["overlap-title.md"]["newly_discoverable_filename"])
        self.assertFalse(by_source["overlap-title.md"]["newly_discoverable_title"])
        self.assertEqual(by_source["overlap-title.md"]["existing_title_matches"], ["charter.md"])
        self.assertEqual(by_source["overlap-title.md"]["case_insensitive_title_matches"], [])
        self.assertTrue(by_source["case-title.md"]["newly_discoverable_title"])
        self.assertEqual(by_source["case-title.md"]["existing_title_matches"], [])
        self.assertEqual(by_source["case-title.md"]["case_insensitive_title_matches"], ["charter.md"])
        self.assertNotIn("scratch.txt", by_source)
        self.assertNotIn("alias-link.md", by_source)
        self.assertNotIn(".secret-cache/hidden-private.md", by_source)

        t_local_text = run_cli(
            "-", str(self.source), str(self.team_vault),
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_local_text.returncode, 0)
        text_out = t_local_text.stdout.decode()
        self.assertIn("Existing Shared Entries (2)", text_out)
        self.assertIn("Proposed Additions (4; audience: shared)", text_out)
        self.assertIn("Q4 Compensation Review", text_out)
        self.assertIn("person:blair", text_out)
        self.assertNotIn("canary_alpha", text_out)
        self.assertNotIn("canary_beta", text_out)

        t_share_json = run_cli(
            "-", str(self.source), str(self.team_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_share_json.returncode, 0)
        self._assert_no_metadata(t_share_json.stdout.decode() + t_share_json.stderr.decode())
        t_share = json.loads(t_share_json.stdout)
        self.assertTrue(t_share["completeness"]["complete"])
        self.assertEqual(t_share["destination"]["vault_kind"], "team")
        self.assertEqual(t_share["destination"]["audience_kind"], "shared")
        self.assertEqual(
            t_share["destination"]["known_reader_counts"],
            {"people": 2, "agents": 1, "delegated_agents": 2},
        )
        self.assertEqual(t_share["counts"]["existing_shared_entries"], 2)
        self.assertEqual(t_share["counts"]["proposed_additions_shared"], 4)
        self.assertEqual(t_share["counts"]["proposed_additions_personal"], 0)
        self.assertEqual(t_share["counts"]["newly_discoverable_filenames"], 4)
        self.assertEqual(t_share["counts"]["newly_discoverable_titles"], 3)

        t_share_text = run_cli(
            "-", str(self.source), str(self.team_vault), "--shareable",
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_share_text.returncode, 0)
        self._assert_no_metadata(t_share_text.stdout.decode() + t_share_text.stderr.decode())

        # 3a. Unknown reader policy: missing exograph.toml -> unresolved AND incomplete!
        s_local_res = run_cli(
            "-", str(self.source), str(self.standalone_vault), "--json",
            stdin_bytes=json.dumps(standalone_plan).encode(),
        )
        self.assertEqual(s_local_res.returncode, 0, s_local_res.stderr.decode())
        s_local = json.loads(s_local_res.stdout)
        self.assertFalse(s_local["completeness"]["complete"])
        self.assertIn("unresolved_audience", s_local["completeness"]["missing_data_reasons"])
        self.assertEqual(s_local["destination"]["audience_status"], "unresolved")
        self.assertEqual(s_local["destination"]["audience_kind"], "unresolved")
        self.assertIsNone(s_local["destination"]["known_readers"])
        self.assertIn("missing_config", s_local["destination"]["unresolved_reasons"])
        self.assertIsNone(s_local["existing_shared_entries"])
        self.assertIsNone(s_local["existing_personal_entries"])
        self.assertEqual(len(s_local["existing_unresolved_entries"]), 2)
        self.assertIsNotNone(s_local["unresolved_audience"])
        self.assertEqual(len(s_local["unresolved_audience"]["proposed_additions"]), 4)

        s_share_json = run_cli(
            "-", str(self.source), str(self.standalone_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(standalone_plan).encode(),
        )
        self.assertEqual(s_share_json.returncode, 0)
        self._assert_no_metadata(s_share_json.stdout.decode() + s_share_json.stderr.decode())
        s_share = json.loads(s_share_json.stdout)
        self.assertFalse(s_share["completeness"]["complete"])
        self.assertIn("unresolved_audience", s_share["completeness"]["missing_data_reasons"])
        self.assertEqual(s_share["destination"]["audience_status"], "unresolved")
        self.assertEqual(s_share["destination"]["audience_kind"], "unresolved")
        self.assertIsNone(s_share["destination"]["known_reader_counts"])
        self.assertIsNone(s_share["counts"]["existing_shared_entries"])
        self.assertIsNone(s_share["counts"]["existing_personal_entries"])
        self.assertEqual(s_share["counts"]["existing_unresolved_entries"], 2)
        self.assertIsNone(s_share["counts"]["proposed_additions_shared"])
        self.assertIsNone(s_share["counts"]["proposed_additions_personal"])
        self.assertEqual(s_share["counts"]["proposed_additions_unresolved"], 4)

        # 3b. Unknown reader policy: unrecognized policy table [access]
        u_local_res = run_cli(
            "-", str(self.source), str(self.unknown_policy_vault), "--json",
            stdin_bytes=json.dumps(unknown_policy_plan).encode(),
        )
        self.assertEqual(u_local_res.returncode, 0, u_local_res.stderr.decode())
        u_local = json.loads(u_local_res.stdout)
        self.assertFalse(u_local["completeness"]["complete"])
        self.assertIn("unresolved_audience", u_local["completeness"]["missing_data_reasons"])
        self.assertEqual(u_local["destination"]["audience_status"], "unresolved")
        self.assertEqual(u_local["destination"]["audience_kind"], "unresolved")
        self.assertEqual(u_local["destination"]["unresolved_reasons"], ["unknown_policy_key"])
        self.assertIsNone(u_local["destination"]["known_readers"])
        self.assertIsNone(u_local["existing_shared_entries"])

        u_share_json = run_cli(
            "-", str(self.source), str(self.unknown_policy_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(unknown_policy_plan).encode(),
        )
        self.assertEqual(u_share_json.returncode, 0)
        self._assert_no_metadata(u_share_json.stdout.decode() + u_share_json.stderr.decode())
        u_share = json.loads(u_share_json.stdout)
        self.assertEqual(u_share["destination"]["unresolved_reasons"], ["unknown_policy_key"])
        self.assertIsNone(u_share["destination"]["known_reader_counts"])

        u_share_text = run_cli(
            "-", str(self.source), str(self.unknown_policy_vault), "--shareable",
            stdin_bytes=json.dumps(unknown_policy_plan).encode(),
        )
        self.assertEqual(u_share_text.returncode, 0)
        self._assert_no_metadata(u_share_text.stdout.decode() + u_share_text.stderr.decode())
        self.assertIn("do not assume private", u_share_text.stdout.decode())

        self.assertEqual(before, snapshot(self.base))


class AccessBoundaryAndMissingDataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

        self.source = self.base / "collection"
        self.source.mkdir()
        (self.source / "note.md").write_bytes(b"# Private Plan\nSecret text.\n")
        (self.source / "route.md").write_bytes(b"# Route\nSouth.\n")

        self.root = self.base / "root"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "larkspur"\n\n'
            '[people.alice]\n'
            'teams = ["secret-team"]\n\n'
            '[people.bob]\n'
            'teams = ["public-team"]\n\n'
            '[agents.restricted]\n'
            'owner = "person:alice"\n'
            'ceiling = ["person"]\n\n'
            '[agents.orphan]\n'
            'owner = "person:departed"\n',
            encoding="utf-8",
        )
        self.secret_vault = self.root / "vaults/team/secret-team"
        (self.secret_vault / "sources/notes").mkdir(parents=True)
        (self.secret_vault / "confidential-acquisition.md").write_bytes(b"# Private Plan\nRestricted.\n")
        (self.secret_vault / "sources/notes/Route.md").write_bytes(b"# Route\nNorth.\n")
        (self.secret_vault / "sources/notes/note.md").write_bytes(b"# Private Plan\nSecret text.\n")

        self.absent_vault = self.root / "vaults/team/ghost-team"
        self.org_vault = self.root / "vaults/org"
        self.org_vault.mkdir(parents=True)
        self.bob_vault = self.root / "vaults/person/bob"
        self.bob_vault.mkdir(parents=True)
        self.suspended_agent_vault = self.root / "vaults/agent/orphan"
        self.suspended_agent_vault.mkdir(parents=True)

    def test_empty_as_flag_and_parent_traversal_are_rejected(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        # Empty --as, empty collection/vault/root strings, and parent traversal (..) must all be rejected.
        for bad_args in (
            ["-", str(self.source), str(self.secret_vault), "--root", str(self.root), "--as", "", "--json"],
            ["-", "", str(self.org_vault), "--json"],
            ["-", str(self.source), "", "--json"],
            ["-", str(self.source), str(self.org_vault), "--root", "", "--json"],
        ):
            res_bad = run_cli(*bad_args, stdin_bytes=json.dumps(plan).encode())
            self.assertEqual(res_bad.returncode, 2, bad_args)
            self.assertEqual(res_bad.stdout, b"", bad_args)

        # Parent traversal (..) must fail identically whether the intermediate team exists or not!
        probe_existing = self.root / "vaults/team/secret-team/../../org"
        probe_absent = self.root / "vaults/team/ghost-team/../../org"
        r1 = run_cli(
            "-", str(self.source), str(probe_existing), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        r2 = run_cli(
            "-", str(self.source), str(probe_absent), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(r1.returncode, 2)
        self.assertEqual(r2.returncode, 2)
        self.assertEqual(r1.stdout, b"")
        self.assertEqual(r2.stdout, b"")
        self.assertEqual(r1.stderr, r2.stderr)

    def test_denied_report_hides_physical_existence_and_plan_destination_metadata(self):
        plan_secret = make_plan_for_collection(self.source, self.secret_vault, "notes")
        plan_secret["ambiguous_titles"] = [["confidential-acquisition.md", "sources/notes/note.md"]]
        for f in plan_secret["files"]:
            if f["source"] == "route.md":
                f["status"] = "case_collision"
                f["reason"] = "sources/notes/route.md conflicts with sources/notes/Route.md"

        plan_absent = make_plan_for_collection(self.source, self.absent_vault, "notes")
        self.assertFalse(self.absent_vault.exists())

        res_secret = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan_secret).encode(),
        )
        res_absent = run_cli(
            "-", str(self.source), str(self.absent_vault), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan_absent).encode(),
        )
        self.assertEqual(res_secret.returncode, 0, res_secret.stderr.decode())
        self.assertEqual(res_absent.returncode, 0, res_absent.stderr.decode())
        self.assertEqual(res_secret.stdout, res_absent.stdout)
        self.assertEqual(res_secret.stderr, res_absent.stderr)

        body = json.loads(res_secret.stdout)
        self.assertEqual(body["destination"]["audience_status"], "unresolved")
        self.assertEqual(body["destination"]["unresolved_reasons"], ["vault_not_in_caller_reach"])
        self.assertIsNone(body["destination"]["known_readers"])
        self.assertIsNone(body["existing_shared_entries"])
        self.assertIsNone(body["proposed_additions"])
        self.assertIsNone(body["already_present"])
        self.assertIsNone(body["refused"])
        self.assertIsNone(body["ambiguous_titles"])
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("access_denied", body["completeness"]["missing_data_reasons"])
        out_str = res_secret.stdout.decode()
        for secret in ("confidential-acquisition.md", "Route.md", "alice", "secret-team", "case_collision"):
            self.assertNotIn(secret, out_str)

        share_secret = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--as", "person:bob", "--shareable", "--json",
            stdin_bytes=json.dumps(plan_secret).encode(),
        )
        share_absent = run_cli(
            "-", str(self.source), str(self.absent_vault), "--root", str(self.root),
            "--as", "person:bob", "--shareable", "--json",
            stdin_bytes=json.dumps(plan_absent).encode(),
        )
        self.assertEqual(share_secret.returncode, 0)
        self.assertEqual(share_absent.returncode, 0)
        self.assertEqual(share_secret.stdout, share_absent.stdout)

    def test_foreign_vault_plan_does_not_leak_other_vault_metadata_into_authorized_vault(self):
        # Populate Bob's authorized vault with different bytes at sources/notes/note.md while
        # the foreign plan (from Alice's vault) marks note.md identical, route.md case_collision,
        # and confidential-acquisition.md in ambiguous_titles.
        (self.bob_vault / "sources/notes").mkdir(parents=True)
        (self.bob_vault / "sources/notes/note.md").write_bytes(b"# Bob Different\nOther bytes.\n")

        foreign_plan = make_plan_for_collection(self.source, self.secret_vault, "notes")
        if not any(f["status"] == "case_collision" for f in foreign_plan["files"]):
            foreign_plan["ambiguous_titles"] = [["confidential-acquisition.md", "sources/notes/note.md"]]
            for f in foreign_plan["files"]:
                if f["source"] == "route.md":
                    f["status"] = "case_collision"
                    f["reason"] = "sources/notes/route.md conflicts with sources/notes/Route.md"

        res = run_cli(
            "-", str(self.source), str(self.bob_vault), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(foreign_plan).encode(),
        )
        self.assertEqual(res.returncode, 0, res.stderr.decode())
        text = res.stdout.decode()
        for foreign_secret in ("confidential-acquisition.md", "Route.md", "case_collision", "identical_in_plan"):
            self.assertNotIn(foreign_secret, text)
        body = json.loads(text)
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])
        self.assertEqual(body["already_present"], [])
        self.assertEqual(len(body["refused"]), 1)
        self.assertEqual(body["refused"][0]["status"], "changed")
        self.assertEqual(body["existing_personal_entries"][0]["plan_relation"], "changed_in_plan")
        self.assertEqual(body["ambiguous_titles"], [])
        self.assertEqual(len(body["proposed_additions"]), 1)

    def test_collision_reason_change_and_partial_directory_listing_and_plan_path_hardening(self):
        # 1. Collision reason change (Route.md -> ROUTE.md) is detected as stale_destination_plan.
        (self.org_vault / "sources/notes").mkdir(parents=True)
        (self.org_vault / "sources/notes/Route.md").write_bytes(b"# Existing Distinct Title\nNorth.\n")
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        for f in plan["files"]:
            if f["source"] == "route.md":
                f["status"] = "case_collision"
                f["reason"] = "sources/notes/route.md conflicts with sources/notes/Route.md"
        (self.org_vault / "sources/notes/Route.md").rename(self.org_vault / "sources/notes/ROUTE.md")
        body = json.loads(
            run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])
        route_ref = next(r for r in body["refused"] if r["source"] == "route.md")
        self.assertIn("ROUTE.md", route_ref["reason"])
        self.assertNotIn("Route.md", route_ref["reason"])

        # 2. Mid-listing OSError keeps readable siblings and reports blocked + existing="identical".
        partial_vault = self.base / "partial-vault"
        (partial_vault / "sources/notes").mkdir(parents=True)
        same_bytes = b"# Same\n"
        (partial_vault / "sources/notes/same.md").write_bytes(same_bytes)
        vault_fd = titles.open_plain_directory(partial_vault)
        self.addCleanup(os.close, vault_fd)

        def failing_scandir(dir_fd: int):
            real = os.scandir(dir_fd)

            class _PartialIter:
                def __enter__(self):
                    self._it = real.__enter__()
                    self._yielded = False
                    return self

                def __exit__(self, *exc):
                    return real.__exit__(*exc)

                def __iter__(self):
                    return self

                def __next__(self):
                    if not self._yielded:
                        self._yielded = True
                        return next(self._it)
                    raise OSError("simulated mid-listing failure")

            return _PartialIter()

        scan = titles.scan_vault_notes_fd(vault_fd, scandir_fn=failing_scandir)
        self.assertFalse(scan.complete)
        self.assertIn(".", scan.incomplete_dirs)
        self.assertEqual([n.vault_path for n in scan.notes], ["sources/notes/same.md"])
        planned = exposure.PlannedFile(
            source="same.md",
            destination="sources/notes/same.md",
            size=len(same_bytes),
            sha256=hashlib.sha256(same_bytes).hexdigest(),
            status="blocked",
            reason="incomplete vault listing",
            existing="identical",
        )
        status, reason, existing = exposure._classify_live_destination(
            planned,
            vault_fd,
            scan.entries,
            {n.vault_path: n for n in scan.notes},
            {},
            incomplete_dirs=scan.incomplete_dirs,
        )
        self.assertEqual(status, "blocked")
        self.assertEqual(reason, "incomplete vault listing")
        self.assertEqual(existing, "identical")

        # 3. Symlinked plan file and parent traversal (..) in plan path are rejected.
        real_plan = self.base / "real-plan.json"
        real_plan.write_text(json.dumps(plan), encoding="utf-8")
        sym_plan = self.base / "sym-plan.json"
        sym_plan.symlink_to(real_plan)
        sub = self.base / "sub"
        sub.mkdir()
        for bad_plan in (str(sym_plan), str(sub / "../real-plan.json")):
            res = run_cli(bad_plan, str(self.source), str(self.org_vault), "--shareable")
            self.assertEqual(res.returncode, 2, bad_plan)
            self.assertEqual(res.stdout, b"", bad_plan)
            self.assertNotIn("real-plan.json", res.stderr.decode())
            self.assertNotIn("sym-plan.json", res.stderr.decode())

    def test_destination_reconciliation_catches_obstructions_collisions_and_live_ambiguity(self):
        # 1. Parent obstruction created after planning (sources/notes becomes a regular file).
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        (self.org_vault / "sources").mkdir()
        (self.org_vault / "sources/notes").write_bytes(b"obstruction\n")
        obs_body = json.loads(
            run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertFalse(obs_body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", obs_body["completeness"]["missing_data_reasons"])

        # Clean up obstruction.
        (self.org_vault / "sources/notes").unlink()
        (self.org_vault / "sources/notes").mkdir()

        # 2. Case collision introduced after planning (Route.md added while plan has route.md as copy).
        (self.org_vault / "sources/notes/Route.md").write_bytes(b"North\n")
        col_body = json.loads(
            run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertFalse(col_body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", col_body["completeness"]["missing_data_reasons"])
        (self.org_vault / "sources/notes/Route.md").unlink()

        # 3. Live title ambiguity introduced after planning (elsewhere.md titled "Private Plan").
        (self.org_vault / "elsewhere.md").write_bytes(b"# Private Plan\nAdded after plan.\n")
        amb_body = json.loads(
            run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertFalse(amb_body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", amb_body["completeness"]["missing_data_reasons"])
        self.assertEqual(amb_body["ambiguous_titles"], [["elsewhere.md", "sources/notes/note.md"]])
        (self.org_vault / "elsewhere.md").unlink()

        # 4. Formerly refused case_collision resolved after planning.
        (self.org_vault / "sources/notes/Route.md").write_bytes(b"North\n")
        collision_plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        for f in collision_plan["files"]:
            if f["source"] == "route.md":
                f["status"] = "case_collision"
                f["reason"] = "sources/notes/route.md conflicts with sources/notes/Route.md"
        (self.org_vault / "sources/notes/Route.md").unlink()
        res_body = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--json",
                stdin_bytes=json.dumps(collision_plan).encode(),
            ).stdout
        )
        self.assertFalse(res_body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", res_body["completeness"]["missing_data_reasons"])

    def test_invalid_policy_does_not_leak_identities_to_unauthorized_caller(self):
        bad_root = self.base / "bad-policy-root"
        bad_vault = bad_root / "vaults/team/secret-team"
        bad_vault.mkdir(parents=True)
        (bad_root / "exograph.toml").write_text(
            'schema = 2\norganisation = "larkspur"\n'
            '[people.alice]\nteams = ["secret-team"]\nsecret_grant_key = true\n'
            '[people.bob]\n',
            encoding="utf-8",
        )
        plan = make_plan_for_collection(self.source, bad_vault, "notes")
        res = run_cli(
            "-", str(self.source), str(bad_vault), "--root", str(bad_root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 0)
        combined = res.stdout.decode() + res.stderr.decode()
        self.assertNotIn("alice", combined)
        self.assertNotIn("secret_grant_key", combined)
        body = json.loads(res.stdout)
        self.assertEqual(body["destination"]["unresolved_reasons"], ["unknown_policy_key"])
        self.assertIsNone(body["existing_shared_entries"])

    def test_duplicate_json_keys_and_shareable_error_paths_fail_closed(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        bad_sha_plan = json.loads(json.dumps(plan))
        bad_sha_plan["files"][0]["sha256"] = "not-a-hash"

        dup_version = b'{"version": 2, "version": 1, "subtree": "sources/notes", "files": [], "ignored": [], "ambiguous_titles": []}'
        dup_status = (
            '{"version": 1, "subtree": "sources/notes", "files": [{"source": "note.md", '
            '"destination": "sources/notes/note.md", "size": 1, "sha256": "' + ("0" * 64) + '", '
            '"status": "blocked", "status": "copy"}], "ignored": [], "ambiguous_titles": []}'
        ).encode()
        dup_dest = (
            '{"version": 1, "subtree": "sources/notes", "files": [{"source": "note.md", '
            '"destination": "sources/other/note.md", "destination": "sources/notes/note.md", '
            '"size": 1, "sha256": "' + ("0" * 64) + '", "status": "copy"}], "ignored": [], "ambiguous_titles": []}'
        ).encode()

        nan_plan = b'{"version": 1, "subtree": "sources/notes", "files": [], "ignored": [], "ambiguous_titles": [], "extra": NaN}'
        surrogate_plan = b'{"version": 1, "subtree": "sources/notes", "files": [], "ignored": [{"source": "bad\\ud800.md", "reason": "not_markdown"}], "ambiguous_titles": []}'

        cases = [
            (["-", str(self.source), str(self.org_vault), "--shareable", "--json"], json.dumps(bad_sha_plan).encode()),
            (["-", str(self.source), str(self.org_vault), "--as", "person:Private_Alice!", "--shareable"], json.dumps(plan).encode()),
            (["-", str(self.source), str(self.org_vault), "--shareable", "--bogus-flag-PrivatePathXYZ"], json.dumps(plan).encode()),
            (["-", str(self.source), str(self.org_vault), "--shareable"], json.dumps(
                {**plan, "files": [{**plan["files"][0], "status": []}]}
            ).encode()),
            (["-", str(self.source), str(self.org_vault), "--shareable"], json.dumps(
                {**plan, "files": [{**plan["files"][0], "existing": {}}]}
            ).encode()),
            (["-", str(self.source), str(self.org_vault), "--shareable"], (b"[" * 5000) + (b"]" * 5000)),
            (["-", str(self.source), str(self.org_vault), "--shareable"], dup_version),
            (["-", str(self.source), str(self.org_vault), "--shareable"], dup_status),
            (["-", str(self.source), str(self.org_vault), "--shareable"], dup_dest),
            (["-", str(self.source), str(self.org_vault), "--shareable"], nan_plan),
            (["-", str(self.source), str(self.org_vault), "--shareable"], surrogate_plan),
        ]
        for args, stdin_bytes in cases:
            res = run_cli(*args, stdin_bytes=stdin_bytes)
            self.assertEqual(res.returncode, 2, args)
            self.assertEqual(res.stdout, b"", args)
            err = res.stderr.decode()
            for secret in ("note.md", "route.md", "Private_Alice", "PrivatePathXYZ", "Traceback", str(self.base)):
                self.assertNotIn(secret, err, f"shareable stderr leaked {secret!r}: {err!r}")

    def test_incomplete_vault_scan_returns_null_totals_never_zero(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        locked = self.org_vault / "locked-dir"
        locked.mkdir()
        (locked / "existing.md").write_bytes(b"# Private Plan\n")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        if os.access(locked, os.R_OK):
            self.skipTest("user can list mode 000 directories")

        res = run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode())
        self.assertEqual(res.returncode, 0)
        body = json.loads(res.stdout)
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("incomplete_vault_scan", body["completeness"]["missing_data_reasons"])
        self.assertIsNone(body["existing_shared_entries"])
        self.assertEqual(body["observed_existing_entries"], [])
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_filename"])
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_title"])

        text_res = run_cli("-", str(self.source), str(self.org_vault), stdin_bytes=json.dumps(plan).encode())
        self.assertEqual(text_res.returncode, 0)
        self.assertIn("incomplete scan; observed 0, total unknown", text_res.stdout.decode())

        share = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(plan).encode(),
            ).stdout
        )
        self.assertFalse(share["completeness"]["complete"])
        self.assertIsNone(share["counts"]["existing_vault_entries"])
        self.assertIsNone(share["counts"]["existing_shared_entries"])
        self.assertEqual(share["counts"]["observed_existing_vault_entries"], 0)
        self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(share["counts"]["newly_discoverable_titles"])

    def test_incomplete_scan_with_unrelated_locked_dir_and_deleted_identical_source(self):
        # Single identical file in vault + unrelated unreadable sibling directory:
        # live classification of the readable identical file stays identical (not stale),
        # while shareable novelty counts are None (not 0) because the vault scan is incomplete.
        one_src = self.base / "one-src"
        one_src.mkdir()
        (one_src / "same.md").write_bytes(b"# Same\nBody.\n")
        (self.org_vault / "sources/notes").mkdir(parents=True)
        (self.org_vault / "sources/notes/same.md").write_bytes(b"# Same\nBody.\n")
        plan = make_plan_for_collection(one_src, self.org_vault, "notes")
        self.assertEqual([f["status"] for f in plan["files"]], ["identical"])

        locked_sibling = self.org_vault / "unrelated-locked"
        locked_sibling.mkdir()
        locked_sibling.chmod(0)
        self.addCleanup(locked_sibling.chmod, 0o700)
        if os.access(locked_sibling, os.R_OK):
            self.skipTest("user can list mode 000 directories")

        body = json.loads(
            run_cli("-", str(one_src), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertEqual(len(body["already_present"]), 1)
        self.assertNotIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])
        self.assertIn("incomplete_vault_scan", body["completeness"]["missing_data_reasons"])
        share = json.loads(
            run_cli(
                "-", str(one_src), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(plan).encode(),
            ).stdout
        )
        self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(share["counts"]["newly_discoverable_titles"])

        # Restore sibling dir, then delete the single identical source file -> missing_source_file
        # with empty proposed_additions must still report None (not 0) for newly discoverable counts!
        locked_sibling.chmod(0o700)
        (one_src / "same.md").unlink()
        del_share = json.loads(
            run_cli(
                "-", str(one_src), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(plan).encode(),
            ).stdout
        )
        self.assertFalse(del_share["completeness"]["complete"])
        self.assertIn("missing_source_file", del_share["completeness"]["missing_data_reasons"])
        self.assertEqual(del_share["counts"]["title_unavailable"], 1)
        self.assertIsNone(del_share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(del_share["counts"]["newly_discoverable_titles"])

        # Unreadable parent directory along candidate path (`sources/notes`) -> live status blocked, not copy.
        (one_src / "fresh.md").write_bytes(b"# Fresh\n")
        (self.org_vault / "sources/notes/same.md").unlink()
        fresh_plan = make_plan_for_collection(one_src, self.org_vault, "notes")
        (self.org_vault / "sources/notes").chmod(0)
        self.addCleanup((self.org_vault / "sources/notes").chmod, 0o700)
        blocked_body = json.loads(
            run_cli(
                "-", str(one_src), str(self.org_vault), "--json",
                stdin_bytes=json.dumps(fresh_plan).encode(),
            ).stdout
        )
        self.assertEqual(blocked_body["proposed_additions"], [])
        self.assertEqual(len(blocked_body["refused"]), 1)
        self.assertEqual(blocked_body["refused"][0]["status"], "blocked")
        self.assertIn("stale_destination_plan", blocked_body["completeness"]["missing_data_reasons"])

    def test_vault_scanner_does_not_leak_file_descriptors(self):
        many_dirs = self.base / "many-dirs"
        many_dirs.mkdir()
        for idx in range(150):
            (many_dirs / f"d{idx:03d}").mkdir()
        (many_dirs / "d000/hello.md").write_bytes(b"# Hello\n")

        fd_dir = Path("/proc/self/fd")
        before_fds = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None
        scan = titles.scan_vault_notes(many_dirs)
        after_fds = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None

        self.assertTrue(scan.complete)
        self.assertEqual(len(scan.notes), 1)
        if before_fds is not None and after_fds is not None:
            self.assertEqual(before_fds, after_fds, "scan_vault_notes leaked file descriptors")

    def test_stale_source_and_missing_ambiguities_and_terminal_escaping(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        (self.source / "note.md").unlink()
        body = json.loads(
            run_cli("-", str(self.source), str(self.org_vault), "--json", stdin_bytes=json.dumps(plan).encode()).stdout
        )
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("missing_source_file", body["completeness"]["missing_data_reasons"])
        note_row = next(item for item in body["proposed_additions"] if item["source"] == "note.md")
        self.assertIsNone(note_row["title"])
        self.assertIsNone(note_row["newly_discoverable_filename"])
        self.assertIsNone(note_row["newly_discoverable_title"])

        (self.source / "note.md").write_bytes(b"# Private Plan\nSecret text.\n")

        # Omitted ambiguous_titles -> missing_ambiguous_titles, None (never 0).
        fresh_plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        del fresh_plan["ambiguous_titles"]
        no_ambig = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--json",
                stdin_bytes=json.dumps(fresh_plan).encode(),
            ).stdout
        )
        self.assertFalse(no_ambig["completeness"]["complete"])
        self.assertIn("missing_ambiguous_titles", no_ambig["completeness"]["missing_data_reasons"])
        self.assertIsNone(no_ambig["ambiguous_titles"])
        self.assertIsNone(no_ambig["proposed_additions"][0]["in_ambiguous_title_group"])

        # Escaping in ignored reasons.
        fresh_plan["ambiguous_titles"] = []
        fresh_plan["ignored"].append(
            {"source": "odd.bin", "reason": "ignored\n== Destination & Audience ==\n  audience_kind: personal\x1b[31m"}
        )
        local_text = run_cli(
            "-", str(self.source), str(self.org_vault),
            stdin_bytes=json.dumps(fresh_plan).encode(),
        ).stdout.decode()
        self.assertNotIn("\x1b[31m", local_text)
        self.assertEqual(local_text.splitlines().count("== Destination & Audience =="), 1)
        self.assertIn("\\n== Destination & Audience ==", local_text)

        # Unhashable value in [legacy].
        org, code, _ = audience.parse_org_config('schema = 2\norganisation = "o"\n[legacy]\nalex = []\n')
        self.assertIsNone(org)
        self.assertEqual(code, "invalid_config")

        # Suspended agent vault -> unresolved and incomplete.
        susp_plan = make_plan_for_collection(self.source, self.suspended_agent_vault, "notes")
        susp_body = json.loads(
            run_cli(
                "-", str(self.source), str(self.suspended_agent_vault), "--json",
                stdin_bytes=json.dumps(susp_plan).encode(),
            ).stdout
        )
        self.assertFalse(susp_body["completeness"]["complete"])
        self.assertEqual(susp_body["destination"]["audience_status"], "unresolved")
        self.assertEqual(susp_body["destination"]["unresolved_reasons"], ["suspended_agent"])


@unittest.skipUnless(
    PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK),
    "build examples/import first with: cargo build --locked --example import",
)
class RealPlannerIntegrationTests(unittest.TestCase):
    def test_consumes_real_examples_import_plan_output_including_backslash_filename(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            fixture = base / "fixture"
            subprocess.run([sys.executable, str(FIXTURE_SCRIPT), str(fixture)], check=True)
            collection = fixture / "collection"
            vault = fixture / "vault"
            if sys.platform.startswith("linux"):
                (collection / "budget\\2026.md").write_bytes(b"# Budget 2026\nSynthetic.\n")

            before = snapshot(base)
            plan_bytes = subprocess.check_output(
                [str(PLAN_SCRIPT), str(collection), str(vault), "notes"],
                timeout=60,
            )

            local_res = run_cli("-", str(collection), str(vault), "--json", stdin_bytes=plan_bytes)
            self.assertEqual(local_res.returncode, 0, local_res.stderr.decode())
            local = json.loads(local_res.stdout)
            self.assertEqual(local["destination"]["audience_status"], "unresolved")
            self.assertEqual(local["destination"]["audience_kind"], "unresolved")
            self.assertEqual(local["destination"]["subtree"], "sources/notes")
            self.assertFalse(local["completeness"]["complete"])
            self.assertEqual(local["completeness"]["missing_data_reasons"], ["unresolved_audience"])
            by_src = {item["source"]: item for item in local["proposed_additions"]}
            self.assertIn(".visible.md", by_src)
            self.assertIn("field/東京.md", by_src)
            self.assertIn("return.md", by_src)
            if sys.platform.startswith("linux"):
                self.assertIn("budget\\2026.md", by_src)
                self.assertEqual(by_src["budget\\2026.md"]["title"], "Budget 2026")
            self.assertEqual(by_src["field/東京.md"]["title"], "Field trip")
            self.assertFalse(by_src["field/東京.md"]["newly_discoverable_title"])
            self.assertEqual(by_src["field/東京.md"]["existing_title_matches"], ["local.md"])

            share_res = run_cli("-", str(collection), str(vault), "--shareable", "--json", stdin_bytes=plan_bytes)
            self.assertEqual(share_res.returncode, 0)
            share_text = share_res.stdout.decode()
            for leaked in ("東京", "Field trip", ".visible", "return.md", "local.md", "Route.md", "budget", "notes"):
                self.assertNotIn(leaked, share_text)
            self.assertEqual(before, snapshot(base))

    def test_real_planner_foreign_vault_plan_hides_alice_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            source = base / "source"
            source.mkdir()
            (source / "note.md").write_bytes(b"# Private Plan\nSame bytes.\n")
            (source / "route.md").write_bytes(b"# Route\nSouth.\n")

            root = base / "root"
            alice_vault = root / "vaults/person/alice"
            bob_vault = root / "vaults/person/bob"
            (alice_vault / "sources/notes").mkdir(parents=True)
            (bob_vault / "sources/notes").mkdir(parents=True)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "o"\n[people.alice]\n[people.bob]\n', encoding="utf-8"
            )
            (alice_vault / "confidential-acquisition.md").write_bytes(b"# Private Plan\n")
            (alice_vault / "sources/notes/note.md").write_bytes(b"# Private Plan\nSame bytes.\n")
            (alice_vault / "sources/notes/Route.md").write_bytes(b"# Other\nNorth.\n")
            (bob_vault / "sources/notes/note.md").write_bytes(b"# Bob Note\nDifferent bytes.\n")

            # Generate genuine Rust plan directly from examples/import/plan (no Python fallback).
            plan_bytes = subprocess.check_output(
                [str(PLAN_SCRIPT), str(source), str(alice_vault), "notes"], timeout=60
            )
            rust_plan = json.loads(plan_bytes)
            by_src = {f["source"]: f for f in rust_plan["files"]}
            self.assertEqual(by_src["note.md"]["status"], "identical")
            self.assertEqual(by_src["route.md"]["status"], "case_collision")
            self.assertIn("confidential-acquisition.md", json.dumps(rust_plan["ambiguous_titles"]))

            res = run_cli(
                "-", str(source), str(bob_vault), "--root", str(root),
                "--as", "person:bob", "--json", stdin_bytes=plan_bytes,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            text = res.stdout.decode()
            for secret in ("confidential-acquisition.md", "Route.md", "case_collision", "identical_in_plan"):
                self.assertNotIn(secret, text)
            body = json.loads(text)
            self.assertEqual(body["existing_personal_entries"][0]["plan_relation"], "changed_in_plan")
            self.assertIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux PATH_MAX boundary check")
    def test_real_planner_long_path_boundary_matches_rust(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            source = base / "s"
            vault = base / "v"
            vault.mkdir()
            # Build nested directories under `source` so `source/.../n.md` fits under 4096 bytes
            # while `vault/sources/<200-char-name>/.../n.md` exceeds Linux PATH_MAX (4096).
            seg = "a" * 100
            cur = source
            while len(str(cur / seg / "n.md")) < 4050:
                cur = cur / seg
            cur.mkdir(parents=True)
            (cur / "n.md").write_bytes(b"# Deep Note\n")
            subtree_name = "b" * 200
            plan_bytes = subprocess.check_output(
                [str(PLAN_SCRIPT), str(source), str(vault), subtree_name], timeout=60
            )
            rust_plan = json.loads(plan_bytes)
            self.assertEqual(rust_plan["files"][0]["status"], "blocked")

            body = json.loads(
                run_cli("-", str(source), str(vault), "--json", stdin_bytes=plan_bytes).stdout
            )
            self.assertEqual(body["proposed_additions"], [])
            self.assertEqual(len(body["refused"]), 1)
            self.assertEqual(body["refused"][0]["status"], "blocked")
            self.assertNotIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])


@unittest.skipUnless(
    RUST_BINARY.is_file() and os.access(RUST_BINARY, os.X_OK),
    "build portable exograph binary first with: cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph",
)
class RustParityDifferentialTests(unittest.TestCase):
    """Differential parity tests comparing Python title parsing and access reach
    against the actual portable Rust `exograph` binary (`exo_vault` and `exo_access`).
    """

    def test_exact_title_parsing_matches_rust_loader(self):
        cases = {
            "tab_then_space_comment.md": b"---\ntitle: Public\t# private # second\n---\n# Heading\n",
            "tab_only_comment.md": b"---\ntitle: Public\t# comment\n---\n# Heading\n",
            "single_quoted.md": b"---\ntitle: 'It''s quoted: yes'\n---\n",
            "double_quoted.md": b'---\ntitle: "Say \\"hi\\" \\u00e9"\n---\n',
            "wrapped_plain.md": b"---\ntitle: Line one\n  line two\n---\n",
            "block_literal.md": b"---\ntitle: |\n  First\n  Second\n---\n",
            "null_falls_back.md": b"---\ntitle: null\n---\n~~~\n# Fenced\n~~~\n## Real ##\n",
            "stem_fallback.md": b"```\n# Hidden\n```\nPlain text.\n",
            "bom_frontmatter.md": b"\xef\xbb\xbf---\ntitle: BOM Title\n...\n",
            "lossy_utf8.md": b"\xff\n# Heading after lossy\n",
            "rust_whitespace_sep.md": b'---\ntitle: "Budget\\x1c2026"\n---\n',
            "case_upper.md": b"# ExactCase\n",
            "case_lower.md": b"# exactcase\n",
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            sources = root / "vaults/person/alex/sources/parity"
            sources.mkdir(parents=True)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "parity"\n[people.alex]\n', encoding="utf-8"
            )
            # For every case whose title has alphabetic characters, also plant a shadow note
            # with swapcased title so case-insensitive fallback would be ambiguous and ONLY
            # an exact character-and-case match resolves uniquely!
            py_titles: dict[str, str] = {}
            shadows: dict[str, tuple[str, str]] = {}
            for name, raw in cases.items():
                (sources / name).write_bytes(raw)
                rel = f"sources/parity/{name}"
                py_title, _ = titles.parse_title(rel, raw)
                py_titles[name] = py_title
                swapped = py_title.swapcase()
                if swapped != py_title and name not in ("case_upper.md", "case_lower.md"):
                    shadow_name = f"shadow_{name}"
                    # Use JSON string encoding for double-quoted YAML frontmatter title.
                    (sources / shadow_name).write_text(
                        f"---\ntitle: {json.dumps(swapped)}\n---\n", encoding="utf-8"
                    )
                    shadows[name] = (f"sources/parity/{shadow_name}", swapped)

            subprocess.run(
                [str(RUST_BINARY), "sync", "--root", str(root), "--no-fetch"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            for name, py_title in py_titles.items():
                rel = f"sources/parity/{name}"
                out = subprocess.check_output(
                    [
                        str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                        "read", json.dumps({"vault": "person/alex", "note": py_title}),
                    ],
                    timeout=60,
                )
                self.assertEqual(json.loads(out)["loc"]["note"], rel, f"exact title mismatch for {name}: {py_title!r}")
                if name in shadows:
                    shadow_rel, swapped = shadows[name]
                    shadow_out = subprocess.check_output(
                        [
                            str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                            "read", json.dumps({"vault": "person/alex", "note": swapped}),
                        ],
                        timeout=60,
                    )
                    self.assertEqual(json.loads(shadow_out)["loc"]["note"], shadow_rel)

            # Confirm Rust rejects "Budget 2026" (proving U+001C was NOT collapsed to space).
            wrong_ws = subprocess.run(
                [
                    str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                    "read", json.dumps({"vault": "person/alex", "note": "Budget 2026"}),
                ],
                capture_output=True,
                timeout=60,
            )
            self.assertNotEqual(wrong_ws.returncode, 0)
            self.assertEqual(json.loads(wrong_ws.stdout)["error"]["code"], "not_found")

    def test_access_reach_matches_rust_server(self):
        config_text = (
            'schema = 2\n'
            'organisation = "parity"\n\n'
            '[people.alice]\n'
            'teams = ["maps", "ops"]\n\n'
            '[people.bob]\n'
            'teams = ["maps"]\n\n'
            '[agents.maps-bot]\n'
            'owner = "team:maps"\n'
            'teams = ["maps"]\n\n'
            '[agents.alice-limited]\n'
            'owner = "person:alice"\n'
            'ceiling = ["person", "team"]\n\n'
            '[agents.empty-ceiling]\n'
            'owner = "person:alice"\n'
            'ceiling = []\n\n'
            '[agents.transferred]\n'
            'owner = "person:departed"\n'
            'teams = ["ops"]\n\n'
            '[agents.suspended]\n'
            'owner = "person:departed"\n\n'
            + "".join(f'[agents.hop{i}]\nowner = "person:alice"\n\n' for i in range(1, 9))
        )
        org, code, detail = audience.parse_org_config(config_text)
        self.assertIsNone(code, detail)
        assert org is not None

        # (actor, earlier, expected_py_kind): "ok" | "parse_error" | "reach_refused"
        cases: list[tuple[str, list[str], str]] = [
            ("person:alice", [], "ok"),
            ("person:bob", [], "ok"),
            ("agent:maps-bot", [], "ok"),
            ("agent:transferred", [], "ok"),
            ("agent:suspended", [], "reach_refused"),
            ("agent:alice-limited", ["person:alice"], "ok"),
            ("agent:alice-limited", ["person:bob"], "reach_refused"),
            ("agent:empty-ceiling", ["person:alice"], "ok"),
            ("agent:maps-bot", ["person:alice", "agent:alice-limited"], "ok"),
            ("agent:transferred", ["person:alice"], "ok"),
            ("agent:transferred", ["person:bob"], "reach_refused"),
            # Chain length boundary: 8 identities allowed, 9 identities rejected (Chain::MAX_LEN = 8).
            ("agent:hop7", ["person:alice", "agent:hop1", "agent:hop2", "agent:hop3", "agent:hop4", "agent:hop5", "agent:hop6"], "ok"),
            ("agent:hop8", ["person:alice", "agent:hop1", "agent:hop2", "agent:hop3", "agent:hop4", "agent:hop5", "agent:hop6", "agent:hop7"], "parse_error"),
            # Malformed chains: team acting, repeated agent, person after first, non-Rust whitespace U+001C.
            ("team:maps", [], "parse_error"),
            ("agent:maps-bot", ["person:alice", "agent:maps-bot"], "parse_error"),
            ("person:bob", ["person:alice"], "parse_error"),
            ("person:alice\x1c", [], "parse_error"),
        ]

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "exograph.toml").write_text(config_text, encoding="utf-8")
            for actor, earlier, expected in cases:
                cli_flags = [arg for item in earlier for arg in ("--for", item)] + ["--as", actor]
                proc = subprocess.run(
                    [str(RUST_BINARY), "call", "--root", str(root), *cli_flags, "status", "{}"],
                    capture_output=True,
                    timeout=60,
                )
                if expected == "parse_error":
                    with self.assertRaises(ValueError, msg=f"expected parse_chain error for {cli_flags}"):
                        audience.parse_chain(actor, earlier)
                    self.assertNotEqual(proc.returncode, 0, f"expected Rust refusal for {cli_flags}")
                    self.assertEqual(json.loads(proc.stdout)["error"]["code"], "refused")
                elif expected == "reach_refused":
                    py_chain = audience.parse_chain(actor, earlier)
                    self.assertIsNone(org.reach(py_chain), f"expected reach refusal for {cli_flags}")
                    self.assertNotEqual(proc.returncode, 0, f"expected Rust refusal for {cli_flags}")
                    self.assertEqual(json.loads(proc.stdout)["error"]["code"], "refused")
                else:
                    py_chain = audience.parse_chain(actor, earlier)
                    py_reach = org.reach(py_chain)
                    self.assertIsNotNone(py_reach, f"expected Python allow for {cli_flags}")
                    self.assertEqual(proc.returncode, 0, f"Rust refused {cli_flags}: {proc.stderr.decode()}")
                    server = json.loads(proc.stdout)["server"]
                    self.assertEqual(sorted(py_reach[0]), sorted(server["vaults"]), f"read mismatch for {cli_flags}")
                    self.assertEqual(sorted(py_reach[1]), sorted(server["write_vaults"]), f"write mismatch for {cli_flags}")

    def test_config_validation_matches_rust_server(self):
        config_cases: list[tuple[str, str, bool]] = [
            (
                "valid_space_model",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[agents.bot]\nowner = "person:alice"\nmodel = " "\n',
                True,
            ),
            (
                "valid_distinct_refs",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "https://example.test/a/b.git"\nrefs = ["HEAD", "main"]\n',
                True,
            ),
            (
                "invalid_repo_id",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "project"\nid = "../invalid"\nrefs = ["HEAD"]\n',
                False,
            ),
            (
                "duplicate_refs",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "https://example.test/a/b.git"\nrefs = ["HEAD", "HEAD"]\n',
                False,
            ),
            (
                "duplicate_repo_ids",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "https://example.test/a/b.git"\n'
                '[[repo]]\nurl = "https://example.test/a/b"\n',
                False,
            ),
            (
                "unicode_host_duplicate_ascii_case",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "https://Ä.test/project.git"\n'
                '[[repo]]\nurl = "other"\nid = "Ä.test/project"\n',
                False,
            ),
            (
                "unicode_host_distinct_ascii_case",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[[repo]]\nurl = "https://Ä.test/project.git"\n'
                '[[repo]]\nurl = "other"\nid = "ä.test/project"\n',
                True,
            ),
            (
                "u64_overflow_poll_seconds",
                'schema = 2\norganisation = "parity"\n[people.alice]\n'
                '[fetch]\npoll_seconds = 18446744073709551616\n',
                False,
            ),
            (
                "large_config_over_1mib",
                'schema = 2\norganisation = "parity"\n[people.alice]\n' + ("# padding comment line\n" * 55000),
                True,
            ),
        ]
        for label, cfg, expected_valid in config_cases:
            with self.subTest(label=label):
                py_org, py_code, _ = audience.parse_org_config(cfg)
                self.assertEqual(py_org is not None and py_code is None, expected_valid)
                with tempfile.TemporaryDirectory() as temp:
                    root = Path(temp).resolve()
                    vault = root / "vaults/person/alice"
                    vault.mkdir(parents=True)
                    (root / "exograph.toml").write_text(cfg, encoding="utf-8")
                    proc = subprocess.run(
                        [str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alice", "status", "{}"],
                        capture_output=True,
                        timeout=60,
                    )
                    self.assertEqual(proc.returncode == 0, expected_valid, f"Rust disagreed on {label}: {proc.stderr.decode()}")
                    if not expected_valid:
                        err = json.loads(proc.stdout)["error"]
                        self.assertEqual(err["code"], "internal")
                        self.assertTrue(err["message"].startswith("config:"), err)
                    elif label == "large_config_over_1mib":
                        # Also verify `_read_config_from_root_fd` reads >1 MiB end-to-end.
                        aud = audience.resolve_audience(vault, explicit_root=root, caller_chain=[("person", "alice")])
                        try:
                            self.assertEqual(aud.audience_status, "resolved")
                            self.assertTrue(aud.vault_access_allowed)
                        finally:
                            if aud.vault_fd is not None:
                                os.close(aud.vault_fd)


if __name__ == "__main__":
    unittest.main()
