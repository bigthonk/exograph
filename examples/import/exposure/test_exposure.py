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
    return {
        "version": 1,
        "subtree": subtree,
        "files": files,
        "ignored": sorted(ignored, key=lambda item: item["source"]),
        "ambiguous_titles": [],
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

    def test_frontmatter_edge_cases(self):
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
        # Exact-title novelty: "Q4 Compensation Review", "Personal Clinic Log", and "team charter" (differs in case from "Team Charter").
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
        # Exact title match: "Team Charter" already exists in charter.md.
        self.assertTrue(by_source["overlap-title.md"]["newly_discoverable_filename"])
        self.assertFalse(by_source["overlap-title.md"]["newly_discoverable_title"])
        self.assertEqual(by_source["overlap-title.md"]["existing_title_matches"], ["charter.md"])
        self.assertEqual(by_source["overlap-title.md"]["case_insensitive_title_matches"], [])
        # Case-only match: "team charter" is a NEW exact title, with case-insensitive match charter.md.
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

        # 3a. Unknown reader policy: missing exograph.toml
        s_local_res = run_cli(
            "-", str(self.source), str(self.standalone_vault), "--json",
            stdin_bytes=json.dumps(standalone_plan).encode(),
        )
        self.assertEqual(s_local_res.returncode, 0, s_local_res.stderr.decode())
        s_local = json.loads(s_local_res.stdout)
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

        # Assert zero writes or metadata changes anywhere in source, vaults, or roots.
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
        (self.secret_vault / "roadmap.md").write_bytes(b"# Private Plan\nRestricted.\n")
        (self.secret_vault / "sources/notes/Route.md").write_bytes(b"# Route\nNorth.\n")
        (self.secret_vault / "sources/notes/note.md").write_bytes(b"# Private Plan\nSecret text.\n")

        # Physically ABSENT vault directory (not created on disk!) for Krimto indistinguishability.
        self.absent_vault = self.root / "vaults/team/ghost-team"

        self.org_vault = self.root / "vaults/org"
        self.org_vault.mkdir(parents=True)

        self.suspended_agent_vault = self.root / "vaults/agent/orphan"
        self.suspended_agent_vault.mkdir(parents=True)

    def test_empty_as_flag_is_rejected_not_bypassed(self):
        plan = make_plan_for_collection(self.source, self.secret_vault, "notes")
        res = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--as", "", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 2)
        self.assertEqual(res.stdout, b"")
        self.assertNotIn("Secret", res.stderr.decode())
        self.assertNotIn("alice", res.stderr.decode())

    def test_denied_report_hides_physical_existence_and_plan_destination_metadata(self):
        # Plan against populated secret vault contains identical match, case_collision reason,
        # and ambiguous_titles referencing roadmap.md and sources/notes/Route.md!
        plan_secret = make_plan_for_collection(self.source, self.secret_vault, "notes")
        plan_secret["ambiguous_titles"] = [["roadmap.md", "sources/notes/note.md"]]
        for f in plan_secret["files"]:
            if f["source"] == "route.md":
                f["status"] = "case_collision"
                f["reason"] = "sources/notes/route.md conflicts with sources/notes/Route.md"

        # Plan against physically absent ghost-team has only copy entries and empty ambiguities.
        plan_absent = make_plan_for_collection(self.source, self.absent_vault, "notes")
        self.assertFalse(self.absent_vault.exists())

        # Local JSON: Bob's output for populated existing secret-team vs physically absent ghost-team
        # must be BYTE-FOR-BYTE IDENTICAL (Krimto's rule) and leak zero destination details.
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
        for secret in ("roadmap.md", "Route.md", "alice", "secret-team", "case_collision"):
            self.assertNotIn(secret, out_str)

        # Shareable JSON: also byte-for-byte identical between populated secret vault and absent vault!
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
        share_body = json.loads(share_secret.stdout)
        self.assertIsNone(share_body["counts"]["proposed_additions"])
        self.assertIsNone(share_body["counts"]["refused"])
        self.assertIsNone(share_body["counts"]["already_present"])
        self.assertIsNone(share_body["counts"]["ambiguous_title_groups"])
        self.assertEqual(share_body["counts"]["planned_files_total"], 2)

        # Alice CAN read secret-team directly, but NOT via agent:restricted (ceiling=["person"]).
        res_alice = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--as", "person:alice", "--json",
            stdin_bytes=json.dumps(plan_secret).encode(),
        )
        self.assertEqual(res_alice.returncode, 0)
        alice_body = json.loads(res_alice.stdout)
        self.assertEqual(alice_body["destination"]["audience_status"], "resolved")
        self.assertEqual(alice_body["destination"]["known_readers"]["people"], ["person:alice"])
        self.assertEqual(len(alice_body["existing_shared_entries"]), 3)

        res_delegated = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--for", "person:alice", "--as", "agent:restricted", "--json",
            stdin_bytes=json.dumps(plan_secret).encode(),
        )
        self.assertEqual(res_delegated.returncode, 0)
        delegated_body = json.loads(res_delegated.stdout)
        self.assertEqual(delegated_body["destination"]["audience_status"], "unresolved")
        self.assertEqual(delegated_body["destination"]["unresolved_reasons"], ["vault_not_in_caller_reach"])
        self.assertIsNone(delegated_body["existing_shared_entries"])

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

    def test_shareable_error_paths_emit_zero_private_metadata(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        bad_sha_plan = json.loads(json.dumps(plan))
        bad_sha_plan["files"][0]["sha256"] = "not-a-hash"

        cases = [
            # Invalid checksum in plan naming private file note.md
            (["-", str(self.source), str(self.org_vault), "--shareable", "--json"], json.dumps(bad_sha_plan).encode()),
            # Invalid caller identity naming private person
            (["-", str(self.source), str(self.org_vault), "--as", "person:Private_Alice!", "--shareable"], json.dumps(plan).encode()),
            # Unexpected CLI argument naming private path
            (["-", str(self.source), str(self.org_vault), "--shareable", "--bogus-flag-PrivatePathXYZ"], json.dumps(plan).encode()),
            # Unhashable status list and existing dict
            (["-", str(self.source), str(self.org_vault), "--shareable"], json.dumps(
                {**plan, "files": [{**plan["files"][0], "status": []}]}
            ).encode()),
            (["-", str(self.source), str(self.org_vault), "--shareable"], json.dumps(
                {**plan, "files": [{**plan["files"][0], "existing": {}}]}
            ).encode()),
            # Deeply nested JSON triggering RecursionError
            (["-", str(self.source), str(self.org_vault), "--shareable"], (b"[" * 5000) + (b"]" * 5000)),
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

        res = run_cli(
            "-", str(self.source), str(self.org_vault), "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 0)
        body = json.loads(res.stdout)
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("incomplete_vault_scan", body["completeness"]["missing_data_reasons"])
        self.assertIsNone(body["existing_shared_entries"])
        self.assertEqual(body["observed_existing_entries"], [])
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_filename"])
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_title"])

        text_res = run_cli(
            "-", str(self.source), str(self.org_vault),
            stdin_bytes=json.dumps(plan).encode(),
        )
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

    def test_stale_source_and_stale_destination_and_missing_ambiguities(self):
        # 1. Stale/missing source propagates None to BOTH filename and title novelty.
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        (self.source / "note.md").unlink()
        res = run_cli(
            "-", str(self.source), str(self.org_vault), "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 0)
        body = json.loads(res.stdout)
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("missing_source_file", body["completeness"]["missing_data_reasons"])
        note_row = next(item for item in body["proposed_additions"] if item["source"] == "note.md")
        self.assertIsNone(note_row["title"])
        self.assertIsNone(note_row["newly_discoverable_filename"])
        self.assertIsNone(note_row["newly_discoverable_title"])
        share = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(plan).encode(),
            ).stdout
        )
        self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(share["counts"]["newly_discoverable_titles"])
        self.assertEqual(share["counts"]["title_unavailable"], 1)

        # Restore note.md for destination drift test.
        (self.source / "note.md").write_bytes(b"# Private Plan\nSecret text.\n")

        # 2. Stale destination: plan says identical against populated vault, then destination file is deleted!
        (self.org_vault / "sources/notes").mkdir(parents=True)
        (self.org_vault / "sources/notes/note.md").write_bytes(b"# Private Plan\nSecret text.\n")
        drift_plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        (self.org_vault / "sources/notes/note.md").unlink()
        drift_res = run_cli(
            "-", str(self.source), str(self.org_vault), "--json",
            stdin_bytes=json.dumps(drift_plan).encode(),
        )
        self.assertEqual(drift_res.returncode, 0)
        drift_body = json.loads(drift_res.stdout)
        self.assertFalse(drift_body["completeness"]["complete"])
        self.assertIn("stale_destination_plan", drift_body["completeness"]["missing_data_reasons"])
        drift_share = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(drift_plan).encode(),
            ).stdout
        )
        self.assertIsNone(drift_share["counts"]["already_present"])
        self.assertIsNone(drift_share["counts"]["proposed_additions"])

        # 3. Omitted ambiguous_titles field -> missing_ambiguous_titles, None (not 0).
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
        no_ambig_share = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(fresh_plan).encode(),
            ).stdout
        )
        self.assertIsNone(no_ambig_share["counts"]["ambiguous_title_groups"])

    def test_terminal_escaping_in_ignored_reasons_and_config_edge_cases(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        plan["ignored"].append(
            {
                "source": "odd.bin",
                "reason": "ignored\n== Destination & Audience ==\n  audience_kind: personal\x1b[31m",
            }
        )
        local_text = run_cli(
            "-", str(self.source), str(self.org_vault),
            stdin_bytes=json.dumps(plan).encode(),
        ).stdout.decode()
        self.assertNotIn("\x1b[31m", local_text)
        self.assertEqual(local_text.splitlines().count("== Destination & Audience =="), 1)
        self.assertIn("\\n== Destination & Audience ==", local_text)

        # Unhashable value in [legacy] must not raise TypeError.
        org, code, _ = audience.parse_org_config(
            'schema = 2\norganisation = "o"\n[legacy]\nalex = []\n'
        )
        self.assertIsNone(org)
        self.assertEqual(code, "invalid_config")

        # Suspended agent vault -> unresolved (sealed).
        susp_plan = make_plan_for_collection(self.source, self.suspended_agent_vault, "notes")
        susp_body = json.loads(
            run_cli(
                "-", str(self.source), str(self.suspended_agent_vault), "--json",
                stdin_bytes=json.dumps(susp_plan).encode(),
            ).stdout
        )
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
            # Legal POSIX filename with literal backslash (accepted by examples/import/apply/plan.rs).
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
            self.assertTrue(local["completeness"]["complete"])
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


@unittest.skipUnless(
    RUST_BINARY.is_file() and os.access(RUST_BINARY, os.X_OK),
    "build portable exograph binary first with: cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph",
)
class RustParityDifferentialTests(unittest.TestCase):
    """Differential parity tests comparing Python title parsing and access reach
    against the actual portable Rust `exograph` binary (`exo_vault` and `exo_access`).
    """

    def test_title_parsing_matches_rust_loader(self):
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
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            sources = root / "vaults/person/alex/sources/parity"
            sources.mkdir(parents=True)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "parity"\n[people.alex]\n', encoding="utf-8"
            )
            for name, raw in cases.items():
                (sources / name).write_bytes(raw)

            subprocess.run(
                [str(RUST_BINARY), "sync", "--root", str(root), "--no-fetch"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            for name, raw in cases.items():
                rel = f"sources/parity/{name}"
                py_title, _ = titles.parse_title(rel, raw)
                out = subprocess.check_output(
                    [
                        str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                        "read", json.dumps({"vault": "person/alex", "note": py_title}),
                    ],
                    timeout=60,
                )
                resolved_note = json.loads(out)["loc"]["note"]
                self.assertEqual(resolved_note, rel, f"title lookup mismatch for {name}: {py_title!r}")
            # Confirm tab-then-space comment matches Rust's exact precedence (" #" checked before "\t#").
            self.assertEqual(
                titles.parse_title("sources/parity/tab_then_space_comment.md", cases["tab_then_space_comment.md"]),
                ("Public # private", "frontmatter"),
            )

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
            '[agents.transferred]\n'
            'owner = "person:departed"\n'
            'teams = ["ops"]\n\n'
            '[agents.suspended]\n'
            'owner = "person:departed"\n'
        )
        org, code, detail = audience.parse_org_config(config_text)
        self.assertIsNone(code, detail)
        assert org is not None

        chains = [
            (["--as", "person:alice"], [("person", "alice")]),
            (["--as", "person:bob"], [("person", "bob")]),
            (["--as", "agent:maps-bot"], [("agent", "maps-bot")]),
            (["--as", "agent:transferred"], [("agent", "transferred")]),
            (["--as", "agent:suspended"], [("agent", "suspended")]),
            (["--for", "person:alice", "--as", "agent:alice-limited"], [("person", "alice"), ("agent", "alice-limited")]),
            (["--for", "person:bob", "--as", "agent:alice-limited"], [("person", "bob"), ("agent", "alice-limited")]),
            (
                ["--for", "person:alice", "--for", "agent:alice-limited", "--as", "agent:maps-bot"],
                [("person", "alice"), ("agent", "alice-limited"), ("agent", "maps-bot")],
            ),
            (["--for", "person:alice", "--as", "agent:transferred"], [("person", "alice"), ("agent", "transferred")]),
            (["--for", "person:bob", "--as", "agent:transferred"], [("person", "bob"), ("agent", "transferred")]),
        ]

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "exograph.toml").write_text(config_text, encoding="utf-8")
            for cli_flags, py_chain in chains:
                py_reach = org.reach(py_chain)
                proc = subprocess.run(
                    [str(RUST_BINARY), "call", "--root", str(root), *cli_flags, "status", "{}"],
                    capture_output=True,
                    timeout=60,
                )
                if py_reach is None:
                    self.assertNotEqual(proc.returncode, 0, f"expected Rust refusal for {cli_flags}")
                else:
                    self.assertEqual(proc.returncode, 0, f"Rust refused {cli_flags}: {proc.stderr.decode()}")
                    server = json.loads(proc.stdout)["server"]
                    self.assertEqual(sorted(py_reach[0]), sorted(server["vaults"]), f"read mismatch for {cli_flags}")
                    self.assertEqual(sorted(py_reach[1]), sorted(server["write_vaults"]), f"write mismatch for {cli_flags}")


if __name__ == "__main__":
    unittest.main()
