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
    if PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK):
        out = subprocess.check_output([str(PLAN_SCRIPT), str(collection), str(vault), name], timeout=60)
        return json.loads(out)

    # Pure-Python fallback when the Rust example binary is not yet built.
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
        if target.exists():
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
        [sys.executable, str(EXPOSURE_SCRIPT), *args],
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

        # Identical synthetic source collection containing private-sounding filenames,
        # frontmatter/heading/stem titles, and excluded entries.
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
        (self.source / "scratch.txt").write_bytes(b"Not markdown excluded file.\n")
        (self.source / "alias-link.md").symlink_to("health-journal.md")

        # Synthetic Exograph root with personal and team vaults.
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

        # Populate identical existing notes in both personal and team vaults to contrast
        # existing shared entries vs existing personal entries.
        for vault in (self.personal_vault, self.team_vault):
            (vault / "charter.md").write_bytes(b"# Team Charter\nAlready in vault.\n")
            (vault / "sources/private-notes").mkdir(parents=True)
            (vault / "sources/private-notes/shared-already.md").write_bytes(
                b"# Existing Shared Title\nSame bytes.\n"
            )

        # Standalone destination with unknown reader policy (no exograph.toml).
        self.standalone_vault = self.base / "standalone-vault"
        self.standalone_vault.mkdir()
        (self.standalone_vault / "charter.md").write_bytes(b"# Team Charter\nAlready in vault.\n")
        (self.standalone_vault / "sources/private-notes").mkdir(parents=True)
        (self.standalone_vault / "sources/private-notes/shared-already.md").write_bytes(
            b"# Existing Shared Title\nSame bytes.\n"
        )

        # Root with an unrecognized reader policy extension in exograph.toml.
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
            "Team Charter",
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

        # 1. Personal destination (local JSON + text, shareable JSON + text)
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
        self.assertEqual(len(p_local["proposed_additions"]), 3)
        self.assertTrue(all(item["audience"] == "personal" for item in p_local["proposed_additions"]))
        self.assertEqual(len(p_local["already_present"]), 1)
        self.assertEqual({e["source"] for e in p_local["excluded"]}, {".secret-cache", "alias-link.md", "scratch.txt"})

        p_share_json = run_cli(
            "-", str(self.source), str(self.personal_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(personal_plan).encode(),
        )
        self.assertEqual(p_share_json.returncode, 0, p_share_json.stderr.decode())
        self._assert_no_metadata(p_share_json.stdout.decode())
        p_share = json.loads(p_share_json.stdout)
        self.assertEqual(p_share["destination"]["vault_kind"], "person")
        self.assertEqual(p_share["destination"]["audience_kind"], "personal")
        self.assertEqual(p_share["destination"]["known_reader_counts"], {"people": 1, "agents": 0, "delegated_agents": 2})
        self.assertEqual(p_share["counts"]["existing_shared_entries"], 0)
        self.assertEqual(p_share["counts"]["existing_personal_entries"], 2)
        self.assertEqual(p_share["counts"]["proposed_additions_shared"], 0)
        self.assertEqual(p_share["counts"]["proposed_additions_personal"], 3)
        self.assertEqual(p_share["counts"]["proposed_additions_unresolved"], 0)
        self.assertEqual(p_share["counts"]["newly_discoverable_filenames"], 3)
        self.assertEqual(p_share["counts"]["newly_discoverable_titles"], 2)
        self.assertEqual(p_share["counts"]["excluded"], 3)

        p_share_text = run_cli(
            "-", str(self.source), str(self.personal_vault), "--shareable",
            stdin_bytes=json.dumps(personal_plan).encode(),
        )
        self.assertEqual(p_share_text.returncode, 0)
        self._assert_no_metadata(p_share_text.stdout.decode())

        # 2. Team destination (identical source folder -> shared audience!)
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
        # overlap-title.md has a new filename, but its title "Team Charter" already exists in charter.md!
        self.assertTrue(by_source["overlap-title.md"]["newly_discoverable_filename"])
        self.assertFalse(by_source["overlap-title.md"]["newly_discoverable_title"])
        self.assertEqual(by_source["overlap-title.md"]["existing_title_matches"], ["charter.md"])
        # Excluded files never enter proposed_additions.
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
        self.assertIn("Proposed Additions (3; audience: shared)", text_out)
        self.assertIn("Q4 Compensation Review", text_out)
        self.assertIn("person:blair", text_out)
        self.assertNotIn("canary_alpha", text_out)
        self.assertNotIn("canary_beta", text_out)

        t_share_json = run_cli(
            "-", str(self.source), str(self.team_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_share_json.returncode, 0)
        self._assert_no_metadata(t_share_json.stdout.decode())
        t_share = json.loads(t_share_json.stdout)
        self.assertEqual(t_share["destination"]["vault_kind"], "team")
        self.assertEqual(t_share["destination"]["audience_kind"], "shared")
        self.assertEqual(t_share["destination"]["known_reader_counts"], {"people": 2, "agents": 1, "delegated_agents": 2})
        self.assertEqual(t_share["counts"]["existing_shared_entries"], 2)
        self.assertEqual(t_share["counts"]["proposed_additions_shared"], 3)
        self.assertEqual(t_share["counts"]["proposed_additions_personal"], 0)
        self.assertEqual(t_share["counts"]["newly_discoverable_filenames"], 3)
        self.assertEqual(t_share["counts"]["newly_discoverable_titles"], 2)

        t_share_text = run_cli(
            "-", str(self.source), str(self.team_vault), "--shareable",
            stdin_bytes=json.dumps(team_plan).encode(),
        )
        self.assertEqual(t_share_text.returncode, 0)
        self._assert_no_metadata(t_share_text.stdout.decode())

        # 3a. Unknown reader policy: missing exograph.toml (never treated as private!)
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
        self.assertEqual(len(s_local["unresolved_audience"]["proposed_additions"]), 3)

        s_share_json = run_cli(
            "-", str(self.source), str(self.standalone_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(standalone_plan).encode(),
        )
        self.assertEqual(s_share_json.returncode, 0)
        self._assert_no_metadata(s_share_json.stdout.decode())
        s_share = json.loads(s_share_json.stdout)
        self.assertEqual(s_share["destination"]["audience_status"], "unresolved")
        self.assertEqual(s_share["destination"]["audience_kind"], "unresolved")
        self.assertIsNone(s_share["destination"]["known_reader_counts"])
        self.assertIsNone(s_share["counts"]["existing_shared_entries"])
        self.assertIsNone(s_share["counts"]["existing_personal_entries"])
        self.assertEqual(s_share["counts"]["existing_unresolved_entries"], 2)
        self.assertIsNone(s_share["counts"]["proposed_additions_shared"])
        self.assertIsNone(s_share["counts"]["proposed_additions_personal"])
        self.assertEqual(s_share["counts"]["proposed_additions_unresolved"], 3)

        # 3b. Unknown reader policy: unrecognized policy table [access] in exograph.toml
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
        self._assert_no_metadata(u_share_json.stdout.decode())
        u_share = json.loads(u_share_json.stdout)
        self.assertEqual(u_share["destination"]["unresolved_reasons"], ["unknown_policy_key"])
        self.assertIsNone(u_share["destination"]["known_reader_counts"])

        u_share_text = run_cli(
            "-", str(self.source), str(self.unknown_policy_vault), "--shareable",
            stdin_bytes=json.dumps(unknown_policy_plan).encode(),
        )
        self.assertEqual(u_share_text.returncode, 0)
        self._assert_no_metadata(u_share_text.stdout.decode())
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
        self.secret_vault.mkdir(parents=True)
        (self.secret_vault / "roadmap.md").write_bytes(b"# Secret Roadmap\nRestricted.\n")

        self.nonexistent_team_vault = self.root / "vaults/team/ghost-team"
        self.nonexistent_team_vault.mkdir(parents=True)

        self.org_vault = self.root / "vaults/org"
        self.org_vault.mkdir(parents=True)

        self.suspended_agent_vault = self.root / "vaults/agent/orphan"
        self.suspended_agent_vault.mkdir(parents=True)

    def test_access_boundary_hides_unreachable_vault_existence_and_entries(self):
        plan_secret = make_plan_for_collection(self.source, self.secret_vault, "notes")
        plan_ghost = make_plan_for_collection(self.source, self.nonexistent_team_vault, "notes")

        # Bob is not in secret-team. The answer for secret-team vs ghost-team must be
        # indistinguishable (Krimto's rule) and must never disclose Secret Roadmap or Alice.
        res_secret = run_cli(
            "-", str(self.source), str(self.secret_vault), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan_secret).encode(),
        )
        res_ghost = run_cli(
            "-", str(self.source), str(self.nonexistent_team_vault), "--root", str(self.root),
            "--as", "person:bob", "--json",
            stdin_bytes=json.dumps(plan_ghost).encode(),
        )
        self.assertEqual(res_secret.returncode, 0, res_secret.stderr.decode())
        self.assertEqual(res_ghost.returncode, 0, res_ghost.stderr.decode())
        self.assertEqual(res_secret.stdout, res_ghost.stdout)
        body = json.loads(res_secret.stdout)
        self.assertEqual(body["destination"]["audience_status"], "unresolved")
        self.assertEqual(body["destination"]["unresolved_reasons"], ["vault_not_in_caller_reach"])
        self.assertIsNone(body["destination"]["known_readers"])
        self.assertIsNone(body["existing_shared_entries"])
        self.assertIsNone(body["existing_unresolved_entries"])
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("access_denied", body["completeness"]["missing_data_reasons"])
        self.assertNotIn("Secret Roadmap", res_secret.stdout.decode())
        self.assertNotIn("alice", res_secret.stdout.decode())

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
        self.assertEqual(len(alice_body["existing_shared_entries"]), 1)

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

    def test_empty_org_vault_vs_unconfigured_and_suspended_vaults(self):
        # Empty org vault: confirmed negative (0 existing shared entries) with resolved shared audience!
        org_plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        org_res = run_cli(
            "-", str(self.source), str(self.org_vault), "--json",
            stdin_bytes=json.dumps(org_plan).encode(),
        )
        self.assertEqual(org_res.returncode, 0)
        org_body = json.loads(org_res.stdout)
        self.assertTrue(org_body["completeness"]["complete"])
        self.assertEqual(org_body["destination"]["vault_id"], "org")
        self.assertEqual(org_body["destination"]["audience_status"], "resolved")
        self.assertEqual(org_body["destination"]["audience_kind"], "shared")
        self.assertEqual(org_body["destination"]["known_readers"]["people"], ["person:alice", "person:bob"])
        self.assertEqual(org_body["existing_shared_entries"], [])

        # Unconfigured team vault without --as: unresolved (never treated as private).
        ghost_plan = make_plan_for_collection(self.source, self.nonexistent_team_vault, "notes")
        ghost_res = run_cli(
            "-", str(self.source), str(self.nonexistent_team_vault), "--json",
            stdin_bytes=json.dumps(ghost_plan).encode(),
        )
        self.assertEqual(ghost_res.returncode, 0)
        ghost_body = json.loads(ghost_res.stdout)
        self.assertEqual(ghost_body["destination"]["audience_status"], "unresolved")
        self.assertEqual(ghost_body["destination"]["unresolved_reasons"], ["unconfigured_team"])

        # Suspended agent vault: unresolved (sealed until reassigned, never treated as private).
        susp_plan = make_plan_for_collection(self.source, self.suspended_agent_vault, "notes")
        susp_res = run_cli(
            "-", str(self.source), str(self.suspended_agent_vault), "--json",
            stdin_bytes=json.dumps(susp_plan).encode(),
        )
        self.assertEqual(susp_res.returncode, 0)
        susp_body = json.loads(susp_res.stdout)
        self.assertEqual(susp_body["destination"]["audience_status"], "unresolved")
        self.assertEqual(susp_body["destination"]["unresolved_reasons"], ["suspended_agent"])

    def test_stale_plan_and_incomplete_vault_distinguish_missing_data(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        # Modify the source file AFTER planning -> stale_plan missing data!
        (self.source / "note.md").write_bytes(b"# Changed After Plan\nDifferent content.\n")
        res = run_cli(
            "-", str(self.source), str(self.org_vault), "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 0)
        body = json.loads(res.stdout)
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("stale_plan", body["completeness"]["missing_data_reasons"])
        self.assertIsNone(body["proposed_additions"][0]["title"])
        self.assertEqual(body["proposed_additions"][0]["title_status"], "stale_plan")
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_title"])

        share_res = run_cli(
            "-", str(self.source), str(self.org_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(share_res.returncode, 0)
        share_body = json.loads(share_res.stdout)
        self.assertFalse(share_body["completeness"]["complete"])
        self.assertEqual(share_body["counts"]["title_unavailable"], 1)
        self.assertIsNone(share_body["counts"]["newly_discoverable_titles"])

    def test_incomplete_vault_scan_distinguished_from_empty_vault(self):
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
        # Cannot claim filename/title is newly discoverable when vault scan was incomplete.
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_filename"])
        self.assertIsNone(body["proposed_additions"][0]["newly_discoverable_title"])

        share = json.loads(
            run_cli(
                "-", str(self.source), str(self.org_vault), "--shareable", "--json",
                stdin_bytes=json.dumps(plan).encode(),
            ).stdout
        )
        self.assertFalse(share["completeness"]["complete"])
        self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(share["counts"]["newly_discoverable_titles"])

    def test_custom_ignored_reason_cannot_smuggle_metadata_into_shareable(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        plan["ignored"].append({"source": "secret.pdf", "reason": "leaked-private-filename-xyz"})
        res = run_cli(
            "-", str(self.source), str(self.org_vault), "--shareable", "--json",
            stdin_bytes=json.dumps(plan).encode(),
        )
        self.assertEqual(res.returncode, 0)
        out = res.stdout.decode()
        self.assertNotIn("leaked-private-filename-xyz", out)
        self.assertNotIn("secret.pdf", out)
        body = json.loads(out)
        self.assertEqual(body["counts"]["excluded_by_reason"], {"other": 1})

    def test_invalid_inputs_fail_closed_with_empty_stdout(self):
        plan = make_plan_for_collection(self.source, self.org_vault, "notes")
        bad_version = dict(plan, version=2)
        link = self.base / "link-vault"
        link.symlink_to(self.org_vault, target_is_directory=True)
        cases = [
            (["-", str(self.source), str(self.org_vault)], json.dumps(bad_version).encode()),
            (["-", str(self.source), str(self.source)], json.dumps(plan).encode()),
            (["-", str(self.source), str(link)], json.dumps(plan).encode()),
            (["-", str(self.source), str(self.org_vault), "--for", "person:alice"], json.dumps(plan).encode()),
        ]
        for args, stdin_bytes in cases:
            res = run_cli(*args, stdin_bytes=stdin_bytes)
            self.assertEqual(res.returncode, 2, args)
            self.assertEqual(res.stdout, b"", args)

    def test_config_validation_edge_cases(self):
        # Unsupported schema = 1
        org, code, _ = audience.parse_org_config('schema = 1\nprincipal = "alex"\n')
        self.assertIsNone(org)
        self.assertEqual(code, "unsupported_schema")

        # Unknown key inside [people.alex]
        org, code, _ = audience.parse_org_config(
            'schema = 2\norganisation = "o"\n[people.alex]\nteams = ["t"]\nextra_grant = true\n'
        )
        self.assertIsNone(org)
        self.assertEqual(code, "unknown_policy_key")

        # Case-colliding identity names across person and team
        org, code, _ = audience.parse_org_config(
            'schema = 2\norganisation = "o"\n[people.devOps]\nteams = ["devops"]\n'
        )
        self.assertIsNone(org)
        self.assertEqual(code, "invalid_config")

        # Departed owner passes agent to first team
        org, code, _ = audience.parse_org_config(
            'schema = 2\norganisation = "o"\n[people.alex]\nteams = ["maps"]\n'
            '[agents.bot]\nowner = "person:gone"\nteams = ["maps"]\n'
        )
        self.assertIsNone(code)
        assert org is not None
        self.assertEqual(org.owner_of("bot"), ("team", "maps"))


@unittest.skipUnless(
    PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK),
    "build examples/import first with: cargo build --locked --example import",
)
class RealPlannerIntegrationTests(unittest.TestCase):
    def test_consumes_real_examples_import_plan_output(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            fixture = base / "fixture"
            subprocess.run([sys.executable, str(FIXTURE_SCRIPT), str(fixture)], check=True)
            collection = fixture / "collection"
            vault = fixture / "vault"

            before = snapshot(base)
            plan_bytes = subprocess.check_output(
                [str(PLAN_SCRIPT), str(collection), str(vault), "notes"],
                timeout=60,
            )

            # Standalone fixture vault has no exograph.toml -> unresolved audience!
            local_res = run_cli("-", str(collection), str(vault), "--json", stdin_bytes=plan_bytes)
            self.assertEqual(local_res.returncode, 0, local_res.stderr.decode())
            local = json.loads(local_res.stdout)
            self.assertEqual(local["destination"]["audience_status"], "unresolved")
            self.assertEqual(local["destination"]["audience_kind"], "unresolved")
            self.assertEqual(local["destination"]["subtree"], "sources/notes")
            self.assertTrue(local["completeness"]["complete"])
            by_src = {item["source"]: item for item in local["proposed_additions"]}
            self.assertEqual(set(by_src.keys()), {".visible.md", "field/東京.md", "return.md"})
            self.assertEqual(by_src["field/東京.md"]["title"], "Field trip")
            self.assertFalse(by_src["field/東京.md"]["newly_discoverable_title"])
            self.assertEqual(by_src["field/東京.md"]["existing_title_matches"], ["local.md"])
            self.assertEqual(by_src["return.md"]["title"], "Field trip")
            self.assertEqual(by_src[".visible.md"]["title"], ".visible")
            self.assertTrue(by_src[".visible.md"]["newly_discoverable_title"])
            self.assertEqual(len(local["already_present"]), 1)
            self.assertEqual(len(local["refused"]), 2)
            self.assertEqual(len(local["excluded"]), 5)

            share_res = run_cli("-", str(collection), str(vault), "--shareable", "--json", stdin_bytes=plan_bytes)
            self.assertEqual(share_res.returncode, 0)
            share_text = share_res.stdout.decode()
            for leaked in ("東京", "Field trip", ".visible", "return.md", "local.md", "Route.md", "notes"):
                self.assertNotIn(leaked, share_text)
            share = json.loads(share_text)
            self.assertEqual(share["counts"]["proposed_additions"], 3)
            self.assertEqual(share["counts"]["proposed_additions_unresolved"], 3)
            self.assertEqual(share["counts"]["newly_discoverable_filenames"], 3)
            self.assertEqual(share["counts"]["newly_discoverable_titles"], 1)
            self.assertEqual(share["counts"]["excluded"], 5)

            self.assertEqual(before, snapshot(base))


if __name__ == "__main__":
    unittest.main()
