#!/usr/bin/env python3
"""Colocated tests for examples/import/exposure (#1337).

Uses public synthetic fixtures in isolated temporary directories. No credentials,
network access, paid model calls, or destination modifications.
"""

from __future__ import annotations

import hashlib
import json
import contextlib
import io
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock

EXPOSURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXPOSURE_DIR.parents[2]
EXPOSURE_SCRIPT = EXPOSURE_DIR / "exposure.py"
PLAN_SCRIPT = REPO_ROOT / "examples/import/plan"
PLAN_BINARY = REPO_ROOT / "examples/import/target/debug/examples/import"
FIXTURE_SCRIPT = REPO_ROOT / "examples/import/fixture.py"
RUST_BINARY = REPO_ROOT / "target/debug/exograph"

if str(EXPOSURE_DIR) not in sys.path:
    sys.path.insert(0, str(EXPOSURE_DIR))

import audience  # noqa: E402
import exposure  # noqa: E402
import titles  # noqa: E402


# The parent of every child keeps this word in its HOME and in a variable of its own. No child
# may see either: each gets `child_env()` and nothing else.
PARENT_MARKER = "exposure-parent-marker-5d1c"
_HOMES: dict[str, Path] = {}


def setUpModule() -> None:
    temp = tempfile.TemporaryDirectory(prefix="exposure-homes-")
    unittest.addModuleCleanup(temp.cleanup)
    base = Path(temp.name).resolve()
    parent_home = base / PARENT_MARKER
    child_home = base / "home"
    parent_home.mkdir()
    (child_home / "tmp").mkdir(parents=True)
    (child_home / ".gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.test\n", encoding="utf-8"
    )
    _HOMES.update(parent=parent_home, child=child_home)
    patcher = mock.patch.dict(os.environ, {"HOME": str(parent_home), "EXPOSURE_PARENT_MARKER": PARENT_MARKER})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def tearDownModule() -> None:
    # A child that still found the parent's HOME would leave its files there.
    left = sorted(path.name for path in _HOMES["parent"].iterdir())
    if left:
        raise AssertionError(f"a child wrote into the parent's HOME: {left}")


def child_env() -> dict[str, str]:
    """The whole environment of a child: an isolated HOME, a fixed Git identity and
    configuration, and system directories to find `sh` and `git` in."""
    home = _HOMES["child"]
    path = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    git = shutil.which("git")
    if git is not None and str(Path(git).parent) not in path:
        path.append(str(Path(git).parent))
    return {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "TMPDIR": str(home / "tmp"),
        "PATH": os.pathsep.join(path),
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CEILING_DIRECTORIES": str(home.parent),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.test",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.test",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def run_child(
    cmd: list[str],
    *,
    stdin_bytes: bytes | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """Run one child. Every child of these tests starts here, with `child_env()` and in its
    own home, outside any repository whose Git configuration it could pick up."""
    proc = subprocess.run(
        cmd,
        input=stdin_bytes if stdin_bytes is not None else b"",
        capture_output=True,
        timeout=60,
        env=child_env(),
        cwd=_HOMES["child"],
    )
    if PARENT_MARKER.encode() in proc.stdout + proc.stderr:
        raise AssertionError(f"{Path(cmd[0]).name} saw the parent's HOME or variable")
    if check and proc.returncode != 0:
        raise AssertionError(
            f"{Path(cmd[0]).name} exited {proc.returncode}: {proc.stderr.decode(errors='replace')}"
        )
    return proc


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
        out = run_child([str(PLAN_SCRIPT), str(collection), str(vault), name], check=True)
        return json.loads(out.stdout)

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
    return run_child([sys.executable, "-B", str(EXPOSURE_SCRIPT), *args], stdin_bytes=stdin_bytes)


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


class IsolatedHomeTests(unittest.TestCase):
    """S7: no child of these tests sees the HOME, Git configuration or variables of its parent."""

    def test_children_get_an_isolated_home_and_controlled_git_config(self):
        # The parent holds the marker twice over.
        self.assertEqual(Path(os.environ["HOME"]).name, PARENT_MARKER)
        self.assertEqual(os.environ["EXPOSURE_PARENT_MARKER"], PARENT_MARKER)

        probe = run_child(
            [sys.executable, "-B", "-c", "import json, os; print(json.dumps(dict(os.environ)))"],
            check=True,
        )
        seen = json.loads(probe.stdout)
        self.assertEqual(seen["HOME"], str(_HOMES["child"]))
        self.assertNotIn("EXPOSURE_PARENT_MARKER", seen)
        self.assertNotIn(PARENT_MARKER, json.dumps(seen))
        self.assertEqual(seen["GIT_CONFIG_GLOBAL"], str(_HOMES["child"] / ".gitconfig"))
        self.assertEqual(seen["GIT_CONFIG_SYSTEM"], os.devnull)
        # Nothing of the parent's environment but what `child_env()` names.
        self.assertLessEqual(set(seen) - {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}, set(child_env()))

        # A grandchild inherits the same home: the planner's launcher is a shell script.
        nested = run_child(["/bin/sh", "-c", 'printf "%s\\n" "$HOME" "${EXPOSURE_PARENT_MARKER-unset}"'], check=True)
        self.assertEqual(nested.stdout.decode().splitlines(), [str(_HOMES["child"]), "unset"])

        if shutil.which("git", path=child_env()["PATH"]) is not None:
            listed = run_child(["git", "config", "--list", "--show-origin"], check=True).stdout.decode()
            self.assertIn("user.name=Test", listed)
            self.assertIn("user.email=test@example.test", listed)
            for line in listed.splitlines():
                self.assertTrue(
                    line.startswith(f"file:{_HOMES['child'] / '.gitconfig'}\t"),
                    f"Git read configuration from elsewhere: {line!r}",
                )

    def test_every_child_starts_in_run_child(self):
        source = Path(__file__).read_text(encoding="utf-8")
        launchers = {
            "subprocess." + name + "(": 0
            for name in ("Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")
        }
        launchers.update({"os." + name: 0 for name in ("system(", "popen(", "exec", "spawn", "posix_spawn", "fork")})
        launchers["subprocess." + "run("] = 1
        for needle, expected in launchers.items():
            self.assertEqual(source.count(needle), expected, f"{needle} outside run_child")
        # The exposure program starts no process of its own.
        for module in ("exposure.py", "audience.py", "titles.py"):
            text = (EXPOSURE_DIR / module).read_text(encoding="utf-8")
            self.assertNotIn("subprocess", text, module)
            self.assertNotIn("expanduser", text, module)
            self.assertNotIn("Path.home", text, module)


class SourceReachTests(unittest.TestCase):
    """B1: with `--as`, a collection that an Exograph root manages is read only within the
    caller's reach, and a refusal says nothing of what is there."""

    CANARY = "Severance Canary"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "root"
        self.alice_vault = self.root / "vaults/person/alice"
        self.secret_vault = self.root / "vaults/team/secret-team"
        self.public_vault = self.root / "vaults/team/public-team"
        self.bob_vault = self.root / "vaults/person/bob"
        (self.alice_vault / "sources/diary").mkdir(parents=True)
        (self.secret_vault / "plans").mkdir(parents=True)
        (self.public_vault / "drafts").mkdir(parents=True)
        self.bob_vault.mkdir(parents=True)
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "larkspur"\n\n'
            '[people.alice]\nteams = ["secret-team"]\n\n'
            '[people.bob]\nteams = ["public-team"]\n',
            encoding="utf-8",
        )
        (self.alice_vault / "salary.md").write_bytes(b"# Alice Severance Canary\nBody.\n")
        (self.alice_vault / "sources/diary/entry.md").write_bytes(
            b"---\ntitle: Diary Severance Canary\n---\nBody.\n"
        )
        (self.secret_vault / "plans/merger.md").write_bytes(b"# Merger Severance Canary\n")
        (self.public_vault / "drafts/open.md").write_bytes(b"# Open Draft\n")

    def _run(self, plan: dict, collection: Path, *flags: str) -> subprocess.CompletedProcess:
        return run_cli(
            "-", str(collection), str(self.bob_vault), "--as", "person:bob", *flags,
            stdin_bytes=json.dumps(plan).encode(),
        )

    def test_managed_collection_outside_the_callers_reach_is_denied_unread(self):
        before = snapshot(self.base)
        for collection in (
            self.alice_vault,
            self.alice_vault / "sources",
            self.alice_vault / "sources/diary",
            self.secret_vault,
            self.secret_vault / "plans",
        ):
            # The planner has no access rule. Its plan names the files, never their titles.
            plan = make_plan_for_collection(collection, self.bob_vault, "notes")
            self.assertTrue(plan["files"], collection)
            self.assertTrue(all(f["status"] == "copy" for f in plan["files"]), collection)
            self.assertNotIn(self.CANARY, json.dumps(plan))
            for root_flags in ([], ["--root", str(self.root)]):
                for flags in ([], ["--json"], ["--shareable"], ["--shareable", "--json"]):
                    res = self._run(plan, collection, *root_flags, *flags)
                    where = f"{collection} {root_flags} {flags}"
                    self.assertEqual(res.returncode, 0, where + res.stderr.decode())
                    self.assertNotIn(self.CANARY, res.stdout.decode() + res.stderr.decode(), where)
                body = json.loads(self._run(plan, collection, *root_flags, "--json").stdout)
                self.assertEqual(body["destination"]["unresolved_reasons"], ["source_not_in_caller_reach"])
                self.assertEqual(body["destination"]["policy_source"], "denied")
                self.assertIn("access_denied", body["completeness"]["missing_data_reasons"])
                self.assertFalse(body["completeness"]["complete"])
                for key in ("proposed_additions", "already_present", "refused", "existing_personal_entries"):
                    self.assertIsNone(body[key], key)
                share = json.loads(self._run(plan, collection, *root_flags, "--shareable", "--json").stdout)
                self.assertIsNone(share["counts"]["proposed_additions"])
                self.assertIsNone(share["counts"]["newly_discoverable_titles"])
        self.assertEqual(before, snapshot(self.base))

    def test_denial_does_not_say_whether_the_folder_exists(self):
        present = self.alice_vault / "sources/diary"
        absent = self.alice_vault / "sources/no-such-folder"
        plan = make_plan_for_collection(present, self.bob_vault, "notes")
        self.assertFalse(absent.exists())
        for flags in (["--json"], [], ["--shareable", "--json"]):
            there = self._run(plan, present, *flags)
            gone = self._run(plan, absent, *flags)
            self.assertEqual(there.returncode, 0, flags)
            self.assertEqual((there.returncode, there.stdout, there.stderr), (gone.returncode, gone.stdout, gone.stderr))

    def test_collection_in_a_vault_the_caller_reads_is_previewed(self):
        collection = self.public_vault / "drafts"
        plan = make_plan_for_collection(collection, self.bob_vault, "notes")
        for root_flags in ([], ["--root", str(self.root)]):
            res = self._run(plan, collection, *root_flags, "--json")
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            body = json.loads(res.stdout)
            self.assertTrue(body["completeness"]["complete"], body["completeness"])
            self.assertEqual([item["title"] for item in body["proposed_additions"]], ["Open Draft"])
        # Without a caller the program reads as the person at the keyboard, as the planner does.
        own_plan = make_plan_for_collection(self.alice_vault, self.bob_vault, "notes")
        local = run_cli(
            "-", str(self.alice_vault), str(self.bob_vault), "--json",
            stdin_bytes=json.dumps(own_plan).encode(),
        )
        self.assertEqual(local.returncode, 0, local.stderr.decode())
        self.assertIn(self.CANARY, local.stdout.decode())

    def test_vaults_of_another_root_are_out_of_reach(self):
        other = self.base / "other-root"
        zed_vault = other / "vaults/person/zed"
        zed_vault.mkdir(parents=True)
        (other / "exograph.toml").write_text(
            'schema = 2\norganisation = "elsewhere"\n[people.zed]\n[people.bob]\n', encoding="utf-8"
        )
        (zed_vault / "secret.md").write_bytes(b"# Zed Severance Canary\n")

        # 1. The collection lies in a vault of the other root: `person:bob` means nothing there.
        plan = make_plan_for_collection(zed_vault, self.bob_vault, "notes")
        for flags in ([], ["--json"], ["--shareable", "--json"]):
            res = self._run(plan, zed_vault, *flags)
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            self.assertNotIn(self.CANARY, res.stdout.decode() + res.stderr.decode())
        body = json.loads(self._run(plan, zed_vault, "--json").stdout)
        self.assertEqual(body["destination"]["unresolved_reasons"], ["source_not_in_caller_reach"])
        self.assertIsNone(body["proposed_additions"])

        # 2. The collection holds the other root: its plain files are read, its vaults are not.
        shelf = self.base / "shelf"
        (shelf / "plain").mkdir(parents=True)
        (shelf / "plain/ok.md").write_bytes(b"# Plain Note\n")
        other.rename(shelf / "kept")
        plan = make_plan_for_collection(shelf, self.bob_vault, "notes")
        managed = "kept/vaults/person/zed/secret.md"
        self.assertEqual(sorted(f["source"] for f in plan["files"]), [managed, "plain/ok.md"])
        res = self._run(plan, shelf, "--json")
        self.assertEqual(res.returncode, 0, res.stderr.decode())
        self.assertNotIn(self.CANARY, res.stdout.decode() + res.stderr.decode())
        body = json.loads(res.stdout)
        rows = {item["source"]: item for item in body["proposed_additions"]}
        self.assertEqual(rows["plain/ok.md"]["title"], "Plain Note")
        self.assertIsNone(rows[managed]["title"])
        self.assertEqual(rows[managed]["title_status"], "source_not_in_caller_reach")
        self.assertFalse(body["completeness"]["complete"])
        self.assertIn("source_not_in_caller_reach", body["completeness"]["missing_data_reasons"])
        text = self._run(plan, shelf)
        self.assertNotIn(self.CANARY, text.stdout.decode() + text.stderr.decode())

    MEMO = b"---\ntitle: Nested Severance Canary\n---\nBody.\n"

    def _second_root(self, at: Path, vault: str = "person/alex") -> Path:
        """A root of its own at `at` that knows `person:bob` and his team too, and one of its vaults."""
        collection = at / "vaults" / vault
        collection.mkdir(parents=True)
        (at / "exograph.toml").write_text(
            'schema = 2\norganisation = "second"\n\n[people.alex]\n\n[people.bob]\nteams = ["public-team"]\n',
            encoding="utf-8",
        )
        return collection

    def _nestings(self) -> dict[str, tuple[Path, Path, bool]]:
        """Collections that `person:bob` may not read although he reads `team/public-team`.

        Each row is `(collection, stop, entered)`: `stop` is the first folder on the way down
        that is not his, and `entered` says whether the walk may open that folder itself to
        see that it is a root. Every collection holds the same one note.
        """
        public = self.public_vault
        far = self.base / "far"
        behind_link = self._second_root(far)
        (public / "link").symlink_to(far, target_is_directory=True)
        first = public / "one"
        second = self._second_root(first, "team/public-team") / "two"
        low = public / "deep/.h/one"
        lower = self._second_root(low, "person/bob") / "two"
        nested = public / "nested"
        rows = {
            "root in a vault the caller cannot read": (
                self._second_root(self.alice_vault / "inner", "person/bob"), self.alice_vault, False,
            ),
            "root in a hidden folder": (self._second_root(public / ".other"), public / ".other", False),
            "root in a plain folder": (self._second_root(nested), nested, True),
            "the second root itself": (nested, nested, True),
            "plain folder of the second root": (nested / "plain", nested, True),
            "two levels": (self._second_root(second, "person/bob"), first, True),
            "two levels below a hidden folder": (
                self._second_root(lower, "person/bob"), public / "deep/.h", False,
            ),
            "a link between them": (public / "link/vaults/person/alex", far, False),
            "the target of the link by its own path": (behind_link, far / "vaults", False),
            "root next to the vaults": (
                self._second_root(self.root / "side", "person/bob"), self.root / "side", False,
            ),
            "root among the vaults": (
                self._second_root(self.root / "vaults/side", "person/bob"), self.root / "vaults/side", False,
            ),
            "hidden folder": (public / ".stash", public / ".stash", False),
            "folder below a hidden folder": (public / ".stash/sub", public / ".stash", False),
            "folder name the server does not read": (public / "back\\slash", public / "back\\slash", False),
        }
        for collection, _, _ in rows.values():
            collection.mkdir(parents=True, exist_ok=True)
            (collection / "memo.md").write_bytes(self.MEMO)
        return rows

    def _memo_plan(self) -> tuple[dict, Path]:
        """One plan for every row, made where Bob may read: a plain folder of his team's vault."""
        control = self.public_vault / "open/deep"
        control.mkdir(parents=True)
        (control / "memo.md").write_bytes(self.MEMO)
        plan = make_plan_for_collection(control, self.bob_vault, "notes")
        self.assertEqual([(f["source"], f["status"]) for f in plan["files"]], [("memo.md", "copy")])
        self.assertNotIn(self.CANARY, json.dumps(plan))
        return plan, control

    def test_no_vault_answers_for_a_root_or_a_hidden_folder_inside_it(self):
        rows = self._nestings()
        plan, control = self._memo_plan()
        modes = [
            (*root_flags, *flags)
            for root_flags in ([], ["--root", str(self.root)])
            for flags in ([], ["--json"], ["--shareable"], ["--shareable", "--json"])
        ]
        before = snapshot(self.base)

        # The one refusal: what a folder that does not exist anywhere gives.
        refusal = {}
        for mode in modes:
            res = self._run(plan, self.base / "no-such-collection", *mode)
            refusal[mode] = (res.returncode, res.stdout, res.stderr)
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            self.assertNotIn(self.CANARY, res.stdout.decode() + res.stderr.decode())
        for root_flags in ((), ("--root", str(self.root))):
            body = json.loads(refusal[(*root_flags, "--json")][1])
            self.assertEqual(body["destination"]["unresolved_reasons"], ["source_not_in_caller_reach"])
            self.assertEqual(body["destination"]["policy_source"], "denied")
            self.assertFalse(body["completeness"]["complete"])
            for key in (
                "proposed_additions", "already_present", "refused", "ambiguous_titles",
                "existing_shared_entries", "existing_personal_entries",
                "existing_unresolved_entries", "observed_existing_entries",
            ):
                self.assertIsNone(body[key], key)
            # No count comes from the disk: two are the plan's own, the rest are unknown.
            counts = json.loads(refusal[(*root_flags, "--shareable", "--json")][1])["counts"]
            from_the_plan = {
                "planned_files_total": len(plan["files"]),
                "excluded": len(plan["ignored"]),
                "excluded_by_reason": {},
            }
            self.assertEqual(plan["ignored"], [])
            for key, value in counts.items():
                self.assertEqual(value, from_the_plan.get(key), key)

        def assert_refused(name: str, state: str, path: Path) -> None:
            for mode in modes:
                res = self._run(plan, path, *mode)
                self.assertEqual(
                    (res.returncode, res.stdout, res.stderr), refusal[mode], f"{name}, {state}, {mode}"
                )

        for name, (collection, _, _) in rows.items():
            self.assertTrue((collection / "memo.md").is_file(), name)
            assert_refused(name, "present", collection)
            absent = collection.parent / "no-such-folder"
            self.assertFalse(absent.exists(), name)
            assert_refused(name, "absent", absent)

        # The same plan and caller in a plain folder of the same vault: the refusals above
        # come from the place, and from nothing else.
        for root_flags in ([], ["--root", str(self.root)]):
            body = json.loads(self._run(plan, control, *root_flags, "--json").stdout)
            self.assertTrue(body["completeness"]["complete"], body["completeness"])
            self.assertEqual([item["title"] for item in body["proposed_additions"]], ["Nested Severance Canary"])

        # Without `--as` there is no caller to hold the collection to: the person at the
        # keyboard reads their own disk, as the planner does. A link is never followed.
        for name, (collection, _, _) in rows.items():
            local = run_cli(
                "-", str(collection), str(self.bob_vault), "--json", stdin_bytes=json.dumps(plan).encode()
            )
            if name == "a link between them":
                self.assertEqual(local.returncode, 2, name)
                self.assertNotIn(self.CANARY, local.stdout.decode() + local.stderr.decode())
                continue
            self.assertEqual(local.returncode, 0, name + local.stderr.decode())
            body = json.loads(local.stdout)
            self.assertIsNone(body["destination"]["caller_chain"], name)
            self.assertEqual(body["destination"]["unresolved_reasons"], [], name)
            self.assertEqual(
                [item["title"] for item in body["proposed_additions"]], ["Nested Severance Canary"], name
            )
        self.assertEqual(before, snapshot(self.base))

        # A collection that is there and cannot be opened is the third state.
        if os.geteuid() == 0:
            return
        for name, (collection, _, _) in rows.items():
            os.chmod(collection, 0)
            try:
                with self.assertRaises(PermissionError):
                    os.listdir(collection)
                assert_refused(name, "unreadable", collection)
            finally:
                os.chmod(collection, 0o755)

    def test_the_walk_stops_before_the_first_folder_that_is_not_the_callers(self):
        rows = self._nestings()

        def place_of(target) -> tuple[int, int]:
            st = os.fstat(target) if isinstance(target, int) else os.stat(target)
            return st.st_dev, st.st_ino

        real_open, real_listdir, real_scandir = os.open, os.listdir, os.scandir
        fd_dir = Path("/proc/self/fd")
        for name, (collection, stop, entered) in rows.items():
            below = {place_of(path) for path in stop.rglob("*") if path.is_dir() and not path.is_symlink()}
            self.assertTrue(below or collection == stop, name)
            opened: set[tuple[int, int]] = set()
            listed: set[tuple[int, int]] = set()

            def spy_open(path, flags, mode=0o777, *, dir_fd=None):
                fd = real_open(path, flags, mode, dir_fd=dir_fd)
                opened.add(place_of(fd))
                return fd

            def spy_listdir(path="."):
                listed.add(place_of(path))
                return real_listdir(path)

            def spy_scandir(path="."):
                listed.add(place_of(path))
                return real_scandir(path)

            before_fds = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None
            with (
                mock.patch.object(os, "open", spy_open),
                mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {spy_open}),
                mock.patch.object(os, "listdir", spy_listdir),
                mock.patch.object(os, "scandir", spy_scandir),
            ):
                result = audience.resolve_audience(
                    self.bob_vault, caller_chain=[("person", "bob")], source_dir=collection
                )
            after_fds = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None
            self.assertEqual(result.unresolved_reasons, ["source_not_in_caller_reach"], name)
            self.assertFalse(result.vault_access_allowed, name)
            self.assertIsNone(result.source_fd, name)
            self.assertIsNone(result.vault_fd, name)
            self.assertEqual(before_fds, after_fds, f"{name}: a refusal left a descriptor open")
            # The walk did run: it opened the root on its way.
            self.assertIn(place_of(self.root), opened, name)
            self.assertFalse(below & (opened | listed), f"{name}: something inside {stop.name} was opened or listed")
            self.assertNotIn(place_of(stop), listed, name)
            if not entered:
                self.assertNotIn(place_of(stop), opened, name)
            self.assertFalse(result.source_managed, name)

    def _resolve(self, collection: Path) -> tuple[list[str], bool]:
        """Bob's answer for `collection` from `resolve_audience`: its reasons, and whether the
        collection was opened as one of the root's."""
        result = audience.resolve_audience(
            self.bob_vault, caller_chain=[("person", "bob")], source_dir=collection
        )
        for fd in (result.vault_fd, result.source_fd):
            if fd is not None:
                os.close(fd)
        return result.unresolved_reasons, result.source_fd is not None and result.source_managed

    def test_a_relative_path_is_walked_from_the_top_too(self):
        hidden = self._second_root(self.public_vault / ".other")
        (hidden / "memo.md").write_bytes(self.MEMO)
        refused = (["source_not_in_caller_reach"], False)
        self.addCleanup(os.chdir, os.getcwd())
        for cwd, collection, expected in (
            (self.public_vault, Path("drafts"), ([], True)),
            (self.public_vault, Path("."), ([], True)),
            (self.base, Path("root/vaults/team/public-team/drafts"), ([], True)),
            (hidden, Path("."), refused),
            (hidden.parent, Path("alex"), refused),
            (self.public_vault / ".other", Path("vaults/person/alex"), refused),
            (self.public_vault, Path(".other/vaults/person/alex"), refused),
            (self.base, Path("root/vaults/team/public-team/.other/vaults/person/alex"), refused),
            (self.alice_vault, Path("sources"), refused),
            (self.root, Path("."), refused),
            (self.root, Path("vaults"), refused),
            (self.root, Path("vaults/team"), refused),
        ):
            os.chdir(cwd)
            self.assertEqual(self._resolve(collection), expected, f"{collection} from {cwd}")

    def test_the_walk_takes_no_name_on_trust(self):
        drafts = self.public_vault / "drafts"
        self.assertEqual(self._resolve(drafts), ([], True))
        refused = (["source_not_in_caller_reach"], False)
        root_place = (self.root.stat().st_dev, self.root.stat().st_ino)
        drafts_place = (drafts.stat().st_dev, drafts.stat().st_ino)

        # The place that was reached is looked at once more from below. Ancestors that are
        # unknown, or that hold another root with the collection in its vaults, are a refusal.
        for seen in (None, ([drafts_place], []), ([drafts_place, root_place], [root_place, (0, 0)])):
            with mock.patch.object(audience, "ancestry", side_effect=[([root_place], []), seen]):
                self.assertEqual(self._resolve(drafts), refused, seen)
        loose = self.base / "loose"
        loose.mkdir()
        self.assertEqual(self._resolve(loose), ([], False))
        loose_place = (loose.stat().st_dev, loose.stat().st_ino)
        for seen in (None, ([loose_place], [(0, 0)]), ([loose_place, root_place], [])):
            with mock.patch.object(audience, "ancestry", side_effect=[([root_place], []), seen]):
                self.assertEqual(self._resolve(loose), refused, seen)

        # The vault that the names spell must be the one the root holds under that name.
        real_open_vault = audience._open_vault_relative_to_root

        def another_vault(root_fd: int, vault_id: str):
            return real_open_vault(root_fd, "person/bob" if vault_id == "team/public-team" else vault_id)

        with mock.patch.object(audience, "_open_vault_relative_to_root", another_vault):
            self.assertEqual(self._resolve(drafts), refused)
        with mock.patch.object(
            audience, "_open_vault_relative_to_root",
            lambda root_fd, vault_id: (
                (None, "vault_case_mismatch", "") if vault_id == "team/public-team" else real_open_vault(root_fd, vault_id)
            ),
        ):
            self.assertEqual(self._resolve(drafts), refused)

        # A folder between the root and the vault is held to the rule as well.
        for folder in (self.root / "vaults", self.root / "vaults/team", self.public_vault, drafts):
            config = folder / "exograph.toml"
            config.write_text('schema = 2\norganisation = "between"\n', encoding="utf-8")
            self.assertEqual(self._resolve(drafts), refused, folder)
            config.unlink()
            self.assertEqual(self._resolve(drafts), ([], True), folder)

    def test_planned_files_follow_the_rule_that_led_to_the_collection(self):
        # The collection is all of a vault that Bob reads. A plan written by hand names files
        # in a folder of it that the server serves to nobody, and in a root of its own.
        public = self.public_vault
        nested = public / "nested"
        in_its_vault = self._second_root(nested)
        for folder in (public / "back\\slash", public / ".stash", nested / "plain"):
            folder.mkdir()
        for folder in (public / "back\\slash", public / ".stash", in_its_vault, nested / "plain", nested):
            (folder / "memo.md").write_bytes(self.MEMO)
        kept = {
            "back\\slash/memo.md", "back\\slash/no-such-note.md", "nested/memo.md",
            "nested/plain/memo.md", "nested/vaults/person/alex/memo.md",
        }
        plan = {
            "version": 1,
            "subtree": "sources/notes",
            "files": [
                {
                    "source": source,
                    "destination": f"sources/notes/{source}",
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "status": "copy",
                }
                for source, raw in sorted(
                    [(source, self.MEMO) for source in kept] + [("drafts/open.md", b"# Open Draft\n")]
                )
            ],
            "ignored": [],
            "ambiguous_titles": [],
        }
        self.assertNotIn(self.CANARY, json.dumps(plan))
        for root_flags in ([], ["--root", str(self.root)]):
            for flags in ([], ["--json"], ["--shareable"], ["--shareable", "--json"]):
                res = self._run(plan, public, *root_flags, *flags)
                self.assertEqual(res.returncode, 0, res.stderr.decode())
                self.assertNotIn(self.CANARY, res.stdout.decode() + res.stderr.decode(), flags)
            body = json.loads(self._run(plan, public, *root_flags, "--json").stdout)
            rows = {item["source"]: item for item in body["proposed_additions"]}
            self.assertEqual(sorted(rows), sorted(kept | {"drafts/open.md"}))
            self.assertEqual(rows["drafts/open.md"]["title"], "Open Draft")
            self.assertEqual(rows["drafts/open.md"]["title_status"], "ok")
            for source in kept:
                # One answer for a note that is there and one that is not.
                self.assertIsNone(rows[source]["title"], source)
                self.assertEqual(rows[source]["title_status"], "source_not_in_caller_reach", source)
            self.assertFalse(body["completeness"]["complete"])
            self.assertIn("source_not_in_caller_reach", body["completeness"]["missing_data_reasons"])
            share = json.loads(self._run(plan, public, *root_flags, "--shareable", "--json").stdout)
            self.assertIsNone(share["counts"]["newly_discoverable_titles"])

        # A plan cannot name a hidden folder. The reader refuses one all the same, there or not.
        vault_fd = titles.open_plain_directory(public)
        try:
            for note in (".stash/memo.md", ".stash/no-such-note.md"):
                self.assertEqual(
                    titles.read_regular_file_at(vault_fd, note, served_only=True),
                    (None, "source_not_in_caller_reach"),
                )
            self.assertEqual(titles.read_regular_file_at(vault_fd, ".stash/memo.md"), (self.MEMO, None))
        finally:
            os.close(vault_fd)

        # A collection that no root manages is the caller's own business, as before.
        loose = self.base / "loose"
        (loose / "back\\slash").mkdir(parents=True)
        (loose / "back\\slash/memo.md").write_bytes(self.MEMO)
        plan["files"] = [item for item in plan["files"] if item["source"] == "back\\slash/memo.md"]
        body = json.loads(self._run(plan, loose, "--json").stdout)
        self.assertEqual([item["title"] for item in body["proposed_additions"]], ["Nested Severance Canary"])


class EnclosingRootTests(unittest.TestCase):
    """B2: a vault of a root that lies in the `vaults/` of another root is read by that
    root's readers too, so its audience is never reported as resolved."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "collection"
        self.source.mkdir()
        (self.source / "note.md").write_bytes(b"# Nested Canary Title\nBody.\n")
        self.inner_config = 'schema = 2\norganisation = "inner"\n\n[people.alex]\n'

        self.outer = self.base / "outer"
        self.inner = self.outer / "vaults/team/maps/nested"
        self.vault = self.inner / "vaults/person/alex"
        self.vault.mkdir(parents=True)
        (self.outer / "exograph.toml").write_text(
            'schema = 2\norganisation = "outer"\n\n'
            '[people.alex]\nteams = ["maps"]\n\n[people.blair]\nteams = ["maps"]\n',
            encoding="utf-8",
        )
        (self.inner / "exograph.toml").write_text(self.inner_config, encoding="utf-8")
        (self.vault / "kept.md").write_bytes(b"# Kept Canary Title\n")
        self.plan = make_plan_for_collection(self.source, self.vault, "notes")
        self.forbidden = (
            "alex", "blair", "maps", "nested", "outer", "inner", "note.md", "kept.md",
            "Nested Canary Title", "Kept Canary Title", str(self.base),
        )

    def _run(self, vault: Path, *flags: str) -> subprocess.CompletedProcess:
        return run_cli("-", str(self.source), str(vault), *flags, stdin_bytes=json.dumps(self.plan).encode())

    def test_nested_personal_vault_is_unresolved_in_both_modes(self):
        before = snapshot(self.base)
        for root_flags in ([], ["--root", str(self.inner)]):
            res = self._run(self.vault, *root_flags, "--json")
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            body = json.loads(res.stdout)
            dest = body["destination"]
            self.assertEqual(dest["vault_id"], "person/alex")
            self.assertEqual(dest["audience_status"], "unresolved", root_flags)
            self.assertEqual(dest["audience_kind"], "unresolved")
            self.assertEqual(dest["unresolved_reasons"], ["enclosing_root"])
            self.assertIsNone(dest["known_readers"])
            self.assertFalse(body["completeness"]["complete"])
            self.assertIn("unresolved_audience", body["completeness"]["missing_data_reasons"])
            self.assertIsNone(body["existing_personal_entries"])
            self.assertIsNone(body["existing_shared_entries"])
            self.assertEqual(len(body["existing_unresolved_entries"]), 1)
            self.assertEqual(len(body["unresolved_audience"]["proposed_additions"]), 1)
            self.assertTrue(all(item["audience"] == "unresolved" for item in body["proposed_additions"]))

            text = self._run(self.vault, *root_flags).stdout.decode()
            self.assertIn("UNRESOLVED AUDIENCE", text)
            self.assertNotIn("Existing Personal Entries", text)

            for flags in (["--shareable", "--json"], ["--shareable"]):
                share_res = self._run(self.vault, *root_flags, *flags)
                self.assertEqual(share_res.returncode, 0, share_res.stderr.decode())
                out = share_res.stdout.decode() + share_res.stderr.decode()
                for word in self.forbidden:
                    self.assertNotIn(word, out, f"shareable output leaked {word!r}")
            share = json.loads(self._run(self.vault, *root_flags, "--shareable", "--json").stdout)
            self.assertEqual(share["destination"]["audience_status"], "unresolved")
            self.assertEqual(share["destination"]["audience_kind"], "unresolved")
            self.assertEqual(share["destination"]["unresolved_reasons"], ["enclosing_root"])
            self.assertIsNone(share["destination"]["known_reader_counts"])
            self.assertFalse(share["completeness"]["complete"])
            self.assertIsNone(share["counts"]["proposed_additions_personal"])
            self.assertIsNone(share["counts"]["existing_personal_entries"])
            self.assertEqual(share["counts"]["proposed_additions_unresolved"], 1)
        self.assertEqual(before, snapshot(self.base))

    def test_a_caller_of_the_inner_root_is_not_authorized_by_it_alone(self):
        for root_flags in ([], ["--root", str(self.inner)]):
            for flags in (["--json"], [], ["--shareable", "--json"]):
                res = self._run(self.vault, *root_flags, "--as", "person:alex", *flags)
                self.assertEqual(res.returncode, 0, res.stderr.decode())
                out = res.stdout.decode() + res.stderr.decode()
                self.assertNotIn("Canary Title", out)
                self.assertNotIn("kept.md", out)
            body = json.loads(self._run(self.vault, *root_flags, "--as", "person:alex", "--json").stdout)
            self.assertEqual(body["destination"]["unresolved_reasons"], ["enclosing_root"])
            self.assertEqual(body["destination"]["policy_source"], "denied")
            self.assertIn("access_denied", body["completeness"]["missing_data_reasons"])
            self.assertIsNone(body["proposed_additions"])
            self.assertIsNone(body["existing_unresolved_entries"])

    def test_a_root_beside_another_config_stays_resolved(self):
        # An `exograph.toml` further up does not enclose a root that is outside its `vaults/`.
        parent = self.base / "plain-parent"
        root = parent / "work/root"
        vault = root / "vaults/person/alex"
        vault.mkdir(parents=True)
        (parent / "vaults").mkdir()
        (parent / "exograph.toml").write_text(
            'schema = 2\norganisation = "outer"\n\n[people.blair]\n', encoding="utf-8"
        )
        (root / "exograph.toml").write_text(self.inner_config, encoding="utf-8")
        for root_flags in ([], ["--root", str(root)]):
            for caller in ([], ["--as", "person:alex"]):
                res = self._run(vault, *root_flags, *caller, "--json")
                self.assertEqual(res.returncode, 0, res.stderr.decode())
                body = json.loads(res.stdout)
                self.assertEqual(body["destination"]["audience_status"], "resolved")
                self.assertEqual(body["destination"]["audience_kind"], "personal")
                self.assertEqual(body["destination"]["known_readers"]["people"], ["person:alex"])
                self.assertTrue(body["completeness"]["complete"], body["completeness"])
                self.assertEqual(len(body["proposed_additions"]), 1)


class InventoryParityTests(unittest.TestCase):
    """S2, S4, S6 and N1: what the planner refuses or cannot see is never an addition."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "s"
        self.vault = self.base / "v"
        self.source.mkdir()
        self.vault.mkdir()

    def _report(self, plan: dict, *flags: str) -> subprocess.CompletedProcess:
        return run_cli(
            "-", str(self.source), str(self.vault), *flags, stdin_bytes=json.dumps(plan).encode()
        )

    def test_unusable_vault_inventory_is_rejected(self):
        (self.source / "new.md").write_bytes(b"# New Private Title\n")
        (self.vault / "sub").mkdir()
        (self.vault / "sub/kept.md").write_bytes(b"# Kept\n")
        plan = make_plan_for_collection(self.source, self.vault, "notes")
        self.assertEqual([f["status"] for f in plan["files"]], ["copy"])
        plan_file = self.base / "plan.json"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        root_ino = self.vault.stat().st_ino

        def open_fails(dir_fd: int):
            raise OSError(5, "simulated listing failure")

        class _NoEntry:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def __iter__(self):
                return self

            def __next__(self):
                raise OSError(5, "simulated entry failure")

        def all_entries_fail(dir_fd: int):
            return _NoEntry()

        def below_the_root(failing):
            def scandir(dir_fd: int):
                if os.fstat(dir_fd).st_ino == root_ino:
                    return os.scandir(dir_fd)
                return failing(dir_fd)

            return scandir

        for failing in (open_fails, all_entries_fail):
            vault_fd = titles.open_plain_directory(self.vault)
            self.addCleanup(os.close, vault_fd)
            with self.assertRaises(ValueError, msg=failing.__name__):
                titles.scan_vault_notes_fd(vault_fd, scandir_fn=failing)

            def failing_scan(fd: int, **kwargs):
                return titles.scan_vault_notes_fd(fd, scandir_fn=failing, **kwargs)

            with mock.patch.object(exposure, "scan_vault_notes_fd", failing_scan):
                with self.assertRaises(exposure.ExposureInputError, msg=failing.__name__):
                    exposure.build_report(exposure.parse_plan(json.dumps(plan)), self.source, self.vault)
                for flags in (["--json"], ["--shareable", "--json"], ["--shareable"]):
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = exposure.main([str(plan_file), str(self.source), str(self.vault), *flags])
                    self.assertEqual(code, 2, (failing.__name__, flags))
                    self.assertEqual(out.getvalue(), "", (failing.__name__, flags))
                    if "--shareable" in flags:
                        self.assertEqual(err.getvalue(), "exposure: invalid directory\n")

            # The same failure below the root leaves a partial inventory, as in the planner.
            scan = titles.scan_vault_notes_fd(vault_fd, scandir_fn=below_the_root(failing))
            self.assertFalse(scan.complete)
            self.assertEqual(scan.notes, [])
            self.assertIn("sub", scan.entries)

        # Neither can the planner list a vault whose own path leaves no room for `/.`.
        vault_fd = titles.open_plain_directory(self.vault)
        self.addCleanup(os.close, vault_fd)
        listed = titles.scan_vault_notes_fd(vault_fd, abs_len=4093, path_max=4096)
        self.assertEqual(listed.entries, {"sub": "unreadable"})
        with self.assertRaises(ValueError):
            titles.scan_vault_notes_fd(vault_fd, abs_len=4094, path_max=4096)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux PATH_MAX")
    def test_existing_note_past_path_max_stays_an_obstruction(self):
        path_max = os.pathconf(str(self.vault), "PC_PATH_MAX")
        name = "b" * 200
        subtree = f"sources/{name}"
        leaf = "n" * 197 + ".md"
        seg = "a" * 99
        segs: list[str] = []
        top = len(os.fsencode(self.vault)) + 1 + len(subtree)
        while top + (len(segs) + 1) * (len(seg) + 1) < path_max - 60:
            segs.append(seg)
        rel = "/".join([*segs, leaf])
        dest = f"{subtree}/{rel}"
        dest_parent = self.vault / subtree / "/".join(segs)
        # The planner can list the parent and read the source, but cannot name the note itself.
        self.assertLess(len(os.fsencode(dest_parent)) + 2, path_max)
        self.assertGreaterEqual(len(os.fsencode(dest_parent / leaf)), path_max + 4)
        self.assertLess(len(os.fsencode(self.source / rel)), path_max)

        raw = b"# Deep Private Title\nSame bytes.\n"
        (self.source / "/".join(segs)).mkdir(parents=True)
        (self.source / rel).write_bytes(raw)
        dest_parent.mkdir(parents=True)
        parent_fd = os.open(dest_parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            note_fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=parent_fd)
            try:
                os.write(note_fd, raw)
            finally:
                os.close(note_fd)
            self.assertEqual(os.stat(leaf, dir_fd=parent_fd).st_size, len(raw))
        finally:
            os.close(parent_fd)
        with self.assertRaises(OSError):
            os.lstat(dest_parent / leaf)

        row = {
            "source": rel,
            "destination": dest,
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "status": "blocked",
            "reason": f"incompatible entry at {dest} (unreadable)",
            "existing": "blocked",
        }
        plan = {"version": 1, "subtree": subtree, "files": [row], "ignored": [], "ambiguous_titles": []}
        if PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK):
            real = json.loads(
                run_child([str(PLAN_SCRIPT), str(self.source), str(self.vault), name], check=True).stdout
            )
            self.assertEqual(real, plan)

        res = self._report(plan, "--json")
        self.assertEqual(res.returncode, 0, res.stderr.decode())
        body = json.loads(res.stdout)
        self.assertEqual(body["already_present"], [])
        self.assertEqual(body["proposed_additions"], [])
        self.assertEqual(
            [(r["status"], r["reason"], r["existing"]) for r in body["refused"]],
            [("blocked", row["reason"], "blocked")],
        )
        self.assertNotIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])
        # The note cannot be named by the vault's loader either, so it is no known entry.
        self.assertIn("incomplete_vault_scan", body["completeness"]["missing_data_reasons"])
        self.assertEqual(body["observed_existing_entries"], [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux PATH_MAX")
    def test_directory_the_planner_cannot_enter_stays_an_obstruction(self):
        # The planner looks at `<directory>/.` before it trusts a listing, so a directory two
        # bytes short of the limit is unreadable to it, though a descriptor opens it.
        path_max = os.pathconf(str(self.vault), "PC_PATH_MAX")
        name = "b" * 200
        subtree = f"sources/{name}"
        room = path_max - 2 - (len(os.fsencode(self.vault)) + 1 + len(subtree))
        segs = []
        while room > 0:
            size = min(100, room - 1)
            if 0 < room - 1 - size < 2:
                size -= 2
            segs.append("d" * size)
            room -= size + 1
        self.assertEqual(room, 0)
        rel_dir = "/".join(segs)
        dest_dir = self.vault / subtree / rel_dir
        self.assertEqual(len(os.fsencode(dest_dir)), path_max - 2)

        raw = b"# Edge Private Title\n"
        (self.source / rel_dir).mkdir(parents=True)
        (self.source / rel_dir / "x.md").write_bytes(raw)
        dest_dir.mkdir(parents=True)
        row = {
            "source": f"{rel_dir}/x.md",
            "destination": f"{subtree}/{rel_dir}/x.md",
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "status": "blocked",
            "reason": f"incompatible entry at {subtree}/{rel_dir} (unreadable)",
        }
        plan = {"version": 1, "subtree": subtree, "files": [row], "ignored": [], "ambiguous_titles": []}
        if PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK):
            real = json.loads(
                run_child([str(PLAN_SCRIPT), str(self.source), str(self.vault), name], check=True).stdout
            )
            self.assertEqual(real, plan)

        res = self._report(plan, "--json")
        self.assertEqual(res.returncode, 0, res.stderr.decode())
        body = json.loads(res.stdout)
        self.assertEqual(body["proposed_additions"], [])
        self.assertEqual(
            [(r["status"], r["reason"], r["existing"]) for r in body["refused"]],
            [("blocked", row["reason"], None)],
        )
        self.assertNotIn("stale_destination_plan", body["completeness"]["missing_data_reasons"])

    def _collision_plan(self, incoming: str, statuses: dict[str, tuple[str, str | None]]) -> dict:
        """The real plan when the planner is built, else the rows as the planner writes them."""
        if PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK):
            return json.loads(
                run_child([str(PLAN_SCRIPT), str(self.source), str(self.vault), "notes"], check=True).stdout
            )
        plan = make_plan_for_collection(self.source, self.vault, "notes")
        for row in plan["files"]:
            status, reason = statuses[row["source"]]
            row["status"] = status
            if reason is not None:
                row["reason"] = reason
        return plan

    def test_spellings_this_python_cannot_fold_are_never_additions(self):
        # U+1C89 and U+1C8A are a case pair since Unicode 16, which Python 3.12 does not have.
        # Add dotless i / i. The planner folds the pair together, while
        # case-insensitive APFS can still store the two names separately.
        capital, small = "\u1c89\u0131.md", "\u1c8ai.md"
        known = unicodedata.category("\u1c89") != "Cn" and unicodedata.category("\u1c8a") != "Cn"
        (self.vault / "sources/notes").mkdir(parents=True)
        (self.vault / "sources/notes" / capital).write_bytes(b"# Stored\n")
        (self.source / small).write_bytes(b"# Incoming Private Title\n")
        reason = f"sources/notes/{small} conflicts with sources/notes/{capital}"
        plan = self._collision_plan(small, {small: ("case_collision", reason)})
        self.assertEqual(
            [(f["source"], f["status"], f.get("reason")) for f in plan["files"]],
            [(small, "case_collision", reason)],
            "the planner refuses this pair",
        )

        res = self._report(plan, "--json")
        self.assertEqual(res.returncode, 0, res.stderr.decode())
        body = json.loads(res.stdout)
        self.assertEqual(body["proposed_additions"], [])
        self.assertEqual(body["already_present"], [])
        self.assertEqual(len(body["refused"]), 1)
        refused = body["refused"][0]
        missing = body["completeness"]["missing_data_reasons"]
        share = json.loads(self._report(plan, "--shareable", "--json").stdout)
        # The plan is the planner's own and the vault has not changed since.
        self.assertNotIn("stale_destination_plan", missing)
        if known:
            self.assertEqual((refused["status"], refused["reason"]), ("case_collision", reason))
            self.assertEqual(share["counts"]["proposed_additions"], 0)
        else:
            self.assertEqual(refused["status"], "blocked")
            self.assertIn(f"sources/notes/{capital}", refused["reason"])
            self.assertIn("Unicode " + unicodedata.unidata_version, refused["reason"])
            self.assertIn("unicode_fold_uncertain", missing)
            self.assertFalse(body["completeness"]["complete"])
            self.assertFalse(share["completeness"]["complete"])
            self.assertIsNone(share["counts"]["proposed_additions"])
            self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
            self.assertIsNone(share["counts"]["refused"])

        # Both spellings in the collection: neither is an addition.
        (self.vault / "sources/notes" / capital).unlink()
        (self.source / capital).write_bytes(b"# Second Private Title\n")
        both = {
            small: ("case_collision", f"sources/notes/{small} conflicts with sources/notes/{capital}"),
            capital: ("case_collision", f"sources/notes/{capital} conflicts with sources/notes/{small}"),
        }
        plan = self._collision_plan(small, both)
        self.assertEqual({f["status"] for f in plan["files"]}, {"case_collision"})
        body = json.loads(self._report(plan, "--json").stdout)
        self.assertEqual(body["proposed_additions"], [])
        self.assertEqual(len(body["refused"]), 2)

    def test_characters_no_unicode_table_knows_are_uncertain_only_against_a_possible_partner(self):
        # APFS refuses the Unicode noncharacters used here on Linux. For
        # that filesystem, use private-use stand-ins and give only the report
        # reader the same unknown category (Cn). Keep the real planner.
        mac = sys.platform == "darwin"
        left, right = ("\ue000", "\ue001") if mac else ("\ufdd0", "\ufdd1")
        (self.vault / "sources/notes").mkdir(parents=True)
        (self.vault / f"sources/notes/x{right}.md").write_bytes(b"# Stored\n")
        (self.vault / "sources/notes/plain.md").write_bytes(b"# Plain\n")
        (self.source / f"x{left}.md").write_bytes(b"# Unknown Pair Title\n")
        (self.source / f"solo{left}note.md").write_bytes(b"# Unknown Solo Title\n")
        (self.source / "fresh.md").write_bytes(b"# Fresh Title\n")
        plan = make_plan_for_collection(self.source, self.vault, "notes")
        self.assertEqual({f["status"] for f in plan["files"]}, {"copy"})

        if mac:
            category = unicodedata.category
            with mock.patch.object(unicodedata, "category", lambda ch: "Cn" if ch in (left, right) else category(ch)):
                body = exposure.build_report(exposure.parse_plan(json.dumps(plan)), self.source, self.vault)
                share = exposure.build_shareable_report(body)
        else:
            res = self._report(plan, "--json")
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            body = json.loads(res.stdout)
            share = json.loads(self._report(plan, "--shareable", "--json").stdout)
        self.assertEqual(
            sorted(item["source"] for item in body["proposed_additions"]),
            ["fresh.md", f"solo{left}note.md"],
        )
        self.assertEqual([item["source"] for item in body["refused"]], [f"x{left}.md"])
        self.assertEqual(body["refused"][0]["status"], "blocked")
        self.assertIn(f"sources/notes/x{right}.md", body["refused"][0]["reason"])
        self.assertFalse(body["completeness"]["complete"])
        self.assertEqual(body["completeness"]["missing_data_reasons"], ["unicode_fold_uncertain", "unresolved_audience"])
        self.assertIsNone(share["counts"]["proposed_additions"])
        self.assertIsNone(share["counts"]["refused"])
        self.assertIsNone(share["counts"]["newly_discoverable_filenames"])
        self.assertIsNone(share["counts"]["newly_discoverable_titles"])

    def test_shareable_spellings_never_echo_arguments(self):
        (self.source / "note.md").write_bytes(b"# Private Title\n")
        plan = make_plan_for_collection(self.source, self.vault, "notes")
        canary = "PrivateArgCanary"
        for spelling in ("--shareable", "--shareabl", "--share", "--sh", "--s", "--shareable=yes", "--share=1"):
            for extra in ([f"--bogus-{canary}"], [f"positional-{canary}"], ["--for", canary], ["--as"]):
                res = self._report(plan, spelling, *extra)
                where = f"{spelling} {extra}"
                self.assertEqual(res.returncode, 2, where)
                self.assertEqual(res.stdout, b"", where)
                self.assertNotIn(canary, res.stderr.decode(), where)
                self.assertNotIn(str(self.base), res.stderr.decode(), where)
                self.assertIn(
                    res.stderr.decode(),
                    ("exposure: invalid arguments\n", "exposure: invalid caller identity\n"),
                    where,
                )
        # Only the whole word asks for the count-only report. A shortened one is refused and
        # prints nothing, instead of printing the private report or the counts.
        for short in ("--share", "--sh", "--js", "--ro"):
            res = self._report(plan, short)
            self.assertEqual(res.returncode, 2, short)
            self.assertEqual(res.stdout, b"", short)
        whole = self._report(plan, "--shareable", "--json")
        self.assertEqual(whole.returncode, 0, whole.stderr.decode())
        self.assertEqual(json.loads(whole.stdout)["mode"], "shareable")


@unittest.skipUnless(
    PLAN_BINARY.is_file() and os.access(PLAN_BINARY, os.X_OK),
    "build examples/import first with: cargo build --locked --manifest-path examples/import/Cargo.toml --examples",
)
class RealPlannerIntegrationTests(unittest.TestCase):
    def test_consumes_real_examples_import_plan_output_including_backslash_filename(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            fixture = base / "fixture"
            run_child([sys.executable, "-B", str(FIXTURE_SCRIPT), str(fixture)], check=True)
            collection = fixture / "collection"
            vault = fixture / "vault"
            if sys.platform.startswith("linux"):
                (collection / "budget\\2026.md").write_bytes(b"# Budget 2026\nSynthetic.\n")

            before = snapshot(base)
            plan_bytes = run_child(
                [str(PLAN_SCRIPT), str(collection), str(vault), "notes"], check=True
            ).stdout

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
            plan_bytes = run_child(
                [str(PLAN_SCRIPT), str(source), str(alice_vault), "notes"], check=True
            ).stdout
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
            plan_bytes = run_child(
                [str(PLAN_SCRIPT), str(source), str(vault), subtree_name], check=True
            ).stdout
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
    "build portable exograph binary first with: cargo build --locked --manifest-path Cargo.toml -p exograph",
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

            run_child([str(RUST_BINARY), "sync", "--root", str(root), "--no-fetch"], check=True)
            for name, py_title in py_titles.items():
                rel = f"sources/parity/{name}"
                out = run_child(
                    [
                        str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                        "read", json.dumps({"vault": "person/alex", "note": py_title}),
                    ],
                    check=True,
                ).stdout
                self.assertEqual(json.loads(out)["loc"]["note"], rel, f"exact title mismatch for {name}: {py_title!r}")
                if name in shadows:
                    shadow_rel, swapped = shadows[name]
                    shadow_out = run_child(
                        [
                            str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                            "read", json.dumps({"vault": "person/alex", "note": swapped}),
                        ],
                        check=True,
                    ).stdout
                    self.assertEqual(json.loads(shadow_out)["loc"]["note"], shadow_rel)

            # Confirm Rust rejects "Budget 2026" (proving U+001C was NOT collapsed to space).
            wrong_ws = run_child(
                [
                    str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alex",
                    "read", json.dumps({"vault": "person/alex", "note": "Budget 2026"}),
                ]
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
                proc = run_child(
                    [str(RUST_BINARY), "call", "--root", str(root), *cli_flags, "status", "{}"]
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
                    proc = run_child(
                        [str(RUST_BINARY), "call", "--root", str(root), "--as", "person:alice", "status", "{}"]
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
