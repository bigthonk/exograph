"""Verification suite and negative controls for installed client handoff.

Set EXOGRAPH to a compiled or published exograph binary for this host.
"""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import clients
import release
import run


def _make_elf(path, e_machine):
    header = bytearray(64)
    header[0:4] = b"\x7fELF"
    header[4] = 2  # 64-bit
    header[5] = 1  # little-endian
    struct.pack_into("<H", header, 18, e_machine)
    path.write_bytes(bytes(header))
    os.chmod(path, 0o755)
    return path


def _make_macho(path, cputype):
    header = bytearray(32)
    header[0:4] = b"\xcf\xfa\xed\xfe"  # MH_MAGIC_64 (little-endian)
    struct.pack_into("<I", header, 4, cputype)
    path.write_bytes(bytes(header))
    os.chmod(path, 0o755)
    return path


def _make_fat_macho(path, cputypes):
    buf = bytearray(8 + 20 * len(cputypes))
    buf[0:4] = b"\xca\xfe\xba\xbe"
    struct.pack_into(">I", buf, 4, len(cputypes))
    for idx, cputype in enumerate(cputypes):
        struct.pack_into(">I", buf, 8 + idx * 20, cputype)
    path.write_bytes(bytes(buf))
    os.chmod(path, 0o755)
    return path


def _make_release_archive(dest_dir, version, target, binary_bytes):
    stem = f"exograph-{version}-{target}"
    archive_name = f"{stem}.tar.gz"
    archive_path = dest_dir / archive_name
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo(name=f"{stem}/exograph")
        info.size = len(binary_bytes)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(binary_bytes))
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    return archive_name, digest


def _filtered_path(dest_dir, exclude):
    """Build a minimal PATH directory with symlinks to host tools except `exclude`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    needed = ["sh", "git", "python3", "claude", "codex", "env", "dirname", "basename"]
    for tool in needed:
        if tool in exclude:
            continue
        found = shutil.which(tool)
        if found:
            link = dest_dir / tool
            if not link.exists():
                os.symlink(found, link)
    return str(dest_dir)


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["EXOGRAPH"]).resolve()
        cls.host_target, _ = release.host_target()
        cls.cli_version = clients.probe_binary(cls.binary)["cli_version"]

    def test_macos_config_paths_and_rosetta(self):
        self.assertEqual(
            clients.client_config_relpath("claude-desktop", platform="darwin"),
            Path("Library/Application Support/Claude/claude_desktop_config.json"),
        )
        self.assertEqual(
            clients.client_config_relpath("claude-desktop", platform="linux"),
            Path(".config/Claude/claude_desktop_config.json"),
        )
        self.assertEqual(
            clients.client_config_relpath("cursor", platform="darwin"),
            Path(".cursor/mcp.json"),
        )
        self.assertEqual(
            release.host_target(system="Darwin", machine="arm64"),
            ("aarch64-apple-darwin", False),
        )
        self.assertEqual(
            release.host_target(system="Darwin", machine="x86_64", rosetta=True),
            ("aarch64-apple-darwin", True),
        )
        self.assertEqual(
            release.host_target(system="Darwin", machine="x86_64", rosetta=False),
            ("x86_64-apple-darwin", False),
        )
        self.assertEqual(
            release.host_target(system="Linux", machine="x86_64"),
            ("x86_64-unknown-linux-musl", False),
        )
        self.assertEqual(
            release.host_target(system="Linux", machine="aarch64"),
            ("aarch64-unknown-linux-musl", False),
        )

    def test_broken_registration(self):
        # Spaces + non-BMP Unicode must remain valid in JSON and TOML after the edit.
        for receiver in run.CLIENTS:
            with self.subTest(receiver=receiver), tempfile.TemporaryDirectory(
                prefix="Application Support - farm-\U0001f350-"
            ) as tmp:
                done = subprocess.run(
                    [sys.executable, run.__file__, "--binary", str(self.binary),
                     "--break-client", receiver],
                    encoding="utf-8",
                    capture_output=True,
                    env=dict(os.environ, TMPDIR=tmp),
                )
                self.assertEqual(done.returncode, run.EXIT_FAIL, done)
                self.assertIn("ok  retrieval", done.stdout)
                self.assertIn(f"-> {receiver}: resolver launch failed:", done.stderr)
                self.assertIn(f"/{receiver}/missing", done.stderr)
                self.assertNotIn("PASS", done.stdout)

        for receiver in clients.JSON_CLIENTS:
            with self.subTest(receiver=receiver), tempfile.TemporaryDirectory(
                prefix="Application Support - farm-\U0001f350-"
            ) as tmp:
                done = subprocess.run(
                    [sys.executable, run.__file__, "--binary", str(self.binary),
                     "--clients", "claude-desktop,cursor", "--break-client", receiver],
                    encoding="utf-8",
                    capture_output=True,
                    env=dict(os.environ, TMPDIR=tmp),
                )
                self.assertEqual(done.returncode, run.EXIT_FAIL, done)
                self.assertIn(f"-> {receiver}: retrieval failed:", done.stderr)
                self.assertIn(f"/{receiver}/missing", done.stderr)
                self.assertNotIn("PASS", done.stdout)

    def test_first_failure(self):
        # Damage one actual reply at a time, after transport checks.
        real = run.Client.connect

        def connect(client, proc):
            call = real(client, proc)
            if client.chain[0] != "person:blair":
                return call

            def damaged(tool, **arguments):
                body = call(tool, **arguments)
                damage(body, tool, arguments)
                return body

            return damaged

        def damage(body, tool, arguments):
            if stage == "retrieval" and tool == "search":
                body["hits"].clear()
            if stage == "resolution" and tool == "resolve":
                body["current"], body["previous"] = body["previous"], body["current"]
            if stage == "citation" and tool == "read":
                body["text"] = body["text"].replace("Friday", "Tuesday")
            if stage == "private search" and tool == "search" and arguments.get("query") == run.PRIVATE:
                body["hits"].append({"text": ["locker key"]})
            if stage == "privacy" and tool == "resolve" and arguments.get("query") == run.PRIVATE:
                body["reason"] = "incomplete"
            if stage == "conflict" and body.get("state") == "disputed":
                body["current"].pop()

        for stage in ("retrieval", "resolution", "citation", "private search", "privacy", "conflict"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                with patch.object(run.Client, "connect", connect), redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, f"^{stage} failed:"):
                        run.journey(Path(tmp).resolve(), self.binary, *run.CLIENTS, broken=False)

    def test_spaces_and_unicode_paths(self):
        with tempfile.TemporaryDirectory(prefix="Application Support - orchard \U0001f350 caf\u00e9 ") as tmp:
            base = Path(tmp).resolve()
            bin_dir = base / "Application Support" / "Exograph \U0001f350 caf\u00e9"
            bin_dir.mkdir(parents=True)
            staged = bin_dir / "exograph"
            shutil.copy2(self.binary, staged)
            os.chmod(staged, 0o755)
            report_path = base / "Application Support" / "report \U0001f350.json"
            done = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(staged),
                 "--profile", "macos", "--json-report", str(report_path)],
                encoding="utf-8",
                capture_output=True,
                env=dict(os.environ, TMPDIR=str(base)),
            )
            self.assertEqual(done.returncode, run.EXIT_PASS, done.stdout + done.stderr)
            self.assertIn("PASS", done.stdout)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["environment"]["exograph"]["cli_version"], self.cli_version)
            self.assertFalse(report["boundaries"]["interactive_model_decision"]["exercised"])
            self.assertTrue(report["binary_swap"]["session_outlived_swap"])
            self.assertEqual(len(report["directions"]), 4)
            for item in report["directions"]:
                self.assertEqual(item["status"], "pass")
                receiver_data = item["clients"][item["receiver"]]
                exo_sessions = [s for s in receiver_data["sessions"] if s["server"] == "exograph"]
                self.assertTrue(exo_sessions, f"missing exograph stdio session for {item['direction']}")
                self.assertTrue(all(s["version_matches_cli"] for s in exo_sessions))

    def test_stale_launcher_and_binary_swap(self):
        # 1. Live stale launcher control across CLI and JSON-config receivers.
        for receiver, extra in (
            ("codex", []),
            ("claude-code", []),
            ("claude-desktop", ["--clients", "claude-desktop,cursor"]),
        ):
            with self.subTest(stale_receiver=receiver), tempfile.TemporaryDirectory(
                prefix="Application Support - stale "
            ) as tmp:
                done = subprocess.run(
                    [sys.executable, run.__file__, "--binary", str(self.binary),
                     *extra, "--stale-client", receiver],
                    encoding="utf-8",
                    capture_output=True,
                    env=dict(os.environ, TMPDIR=tmp),
                )
                self.assertEqual(done.returncode, run.EXIT_FAIL, done)
                self.assertIn(f"-> {receiver}: retrieval failed: stale launcher:", done.stderr)
                self.assertIn("0.1.0-stale", done.stderr)
                self.assertIn(self.cli_version, done.stderr)
                self.assertNotIn("PASS", done.stdout)

        # 2. Path-only stale launcher (same version string, different file/inode).
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            other_bin = base / "other-copy" / "exograph"
            other_bin.parent.mkdir(parents=True)
            shutil.copy2(self.binary, other_bin)
            os.chmod(other_bin, 0o755)
            root = base / "memory"
            root.mkdir()
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "farm"\n[people.blair]\nteams = ["farm"]\n'
                '[agents.cursor]\nowner = "person:blair"\n',
                encoding="utf-8",
            )
            home = clients.Home(base / "admin")
            home.run(self.binary, "sync", "--root", root)
            client = clients.Client(base, "cursor", "blair")
            client.install(self.binary, root, expected_version=self.cli_version)
            client.set_stale_launcher(other_bin, server="exograph")
            with self.assertRaisesRegex(ValueError, "stale launcher: exograph launched"):
                with client.session("exograph"):
                    pass

        # 3. Live stdio session outliving an atomic binary swap.
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                result = run.check_binary_swap(Path(tmp).resolve(), self.binary, expected_version=self.cli_version)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["open_session_after_swap"], "0.1.0-pre-swap")
            self.assertEqual(result["cli_after_swap"], self.cli_version)
            self.assertEqual(result["fresh_session_after_swap"], self.cli_version)
            self.assertTrue(result["session_outlived_swap"])

    def test_absent_client_distinguished_from_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            sentinel_home = base / "real-user-home"
            sentinel_home.mkdir()
            # Case A: codex absent -> default cross-client run reports INCOMPLETE (exit 2), not FAIL or PASS.
            no_codex_path = _filtered_path(base / "path-no-codex", exclude={"codex"})
            report_a = base / "report-no-codex.json"
            env_a = dict(os.environ, PATH=no_codex_path, HOME=str(sentinel_home))
            done_a = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(self.binary),
                 "--json-report", str(report_a)],
                encoding="utf-8",
                capture_output=True,
                env=env_a,
            )
            self.assertEqual(done_a.returncode, run.EXIT_INCOMPLETE, done_a.stdout + done_a.stderr)
            self.assertIn("INCOMPLETE:", done_a.stdout)
            self.assertIn("missing prerequisite, not a negative result", done_a.stdout)
            self.assertNotIn("PASS", done_a.stdout)
            data_a = json.loads(report_a.read_text(encoding="utf-8"))
            self.assertEqual(data_a["status"], "incomplete")
            self.assertEqual(data_a["environment"]["clients"]["codex"]["status"], "absent")
            self.assertEqual(
                [d["status"] for d in data_a["directions"]],
                ["skipped_missing_client", "skipped_missing_client"],
            )

            # Case B: both claude and codex absent -> --clients available --check-swap still runs JSON clients and passes.
            no_cli_path = _filtered_path(base / "path-no-cli", exclude={"claude", "codex"})
            report_b = base / "report-available.json"
            env_b = dict(os.environ, PATH=no_cli_path, HOME=str(sentinel_home))
            done_b = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(self.binary),
                 "--clients", "available", "--check-swap", "--json-report", str(report_b)],
                encoding="utf-8",
                capture_output=True,
                env=env_b,
            )
            self.assertEqual(done_b.returncode, run.EXIT_PASS, done_b.stdout + done_b.stderr)
            self.assertIn("PASS", done_b.stdout)
            data_b = json.loads(report_b.read_text(encoding="utf-8"))
            self.assertEqual(data_b["status"], "pass")
            self.assertEqual(data_b["environment"]["clients"]["claude-code"]["status"], "absent")
            self.assertEqual(data_b["environment"]["clients"]["codex"]["status"], "absent")
            self.assertEqual(
                [d["direction"] for d in data_b["directions"]],
                ["claude-desktop -> cursor", "cursor -> claude-desktop"],
            )
            self.assertTrue(data_b["binary_swap"]["session_outlived_swap"])

            # Real user home must remain completely untouched.
            self.assertEqual(list(sentinel_home.iterdir()), [])

    def test_wrong_architecture_and_release_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            macho_arm64 = _make_macho(base / "exograph-darwin-arm64", 0x0100000C)
            macho_x64 = _make_macho(base / "exograph-darwin-x64", 0x01000007)
            macho_fat = _make_fat_macho(base / "exograph-darwin-fat", [0x0100000C, 0x01000007])
            elf_arm64 = _make_elf(base / "exograph-linux-arm64", 183)
            elf_x64 = _make_elf(base / "exograph-linux-x64", 62)

            self.assertEqual(release.inspect_binary(macho_arm64).describe(), "mach-o (Darwin aarch64)")
            self.assertEqual(release.inspect_binary(macho_x64).describe(), "mach-o (Darwin x86_64)")
            self.assertEqual(
                release.inspect_binary(macho_fat).describe(),
                "mach-o-universal (Darwin aarch64/x86_64)",
            )
            self.assertEqual(release.inspect_binary(elf_arm64).describe(), "elf (Linux aarch64)")
            self.assertEqual(release.inspect_binary(elf_x64).describe(), "elf (Linux x86_64)")

            # Apple Silicon arm64 accepts Mach-O arm64 and universal, rejects Mach-O x86_64 and ELF.
            release.check_binary_for_host(macho_arm64, target="aarch64-apple-darwin")
            release.check_binary_for_host(macho_fat, target="aarch64-apple-darwin")
            for bad in (macho_x64, elf_arm64, elf_x64):
                with self.assertRaises(release.ArchitectureError):
                    release.check_binary_for_host(bad, target="aarch64-apple-darwin")

            # Linux x86_64 rejects Mach-O arm64 and ELF arm64.
            for bad in (macho_arm64, macho_x64, elf_arm64):
                with self.assertRaises(release.ArchitectureError):
                    release.check_binary_for_host(bad, target="x86_64-unknown-linux-musl")

            # End-to-end CLI check with a wrong-architecture binary for this host.
            wrong_bin = elf_x64 if self.host_target.endswith("apple-darwin") else macho_arm64
            wrong_target = (
                "x86_64-unknown-linux-musl"
                if self.host_target.endswith("apple-darwin")
                else "aarch64-apple-darwin"
            )
            done = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(wrong_bin)],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(done.returncode, run.EXIT_FAIL, done)
            self.assertIn("FAIL preflight: wrong architecture:", done.stderr)
            self.assertNotIn("PASS", done.stdout)

            # Offline release staging: valid host archive, tampered checksum, and wrong-target archive.
            rel_dir = base / "release-dir"
            rel_dir.mkdir()
            host_archive, host_sha = _make_release_archive(
                rel_dir, "v0.2.0", self.host_target, self.binary.read_bytes()
            )
            wrong_archive, wrong_sha = _make_release_archive(
                rel_dir, "v0.2.0", wrong_target, wrong_bin.read_bytes()
            )
            sums_path = rel_dir / "SHA256SUMS"
            sums_path.write_text(
                f"{host_sha}  {host_archive}\n{wrong_sha}  {wrong_archive}\n",
                encoding="utf-8",
            )

            # Valid host archive passes with zero Rattle/Cargo build.
            ok_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--clients", "claude-desktop,cursor"],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(ok_run.returncode, run.EXIT_PASS, ok_run.stdout + ok_run.stderr)
            self.assertIn("PASS", ok_run.stdout)

            # Wrong-target archive verifies SHA-256, extracts, then fails cleanly at wrong architecture.
            bad_arch_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--target", wrong_target],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(bad_arch_run.returncode, run.EXIT_FAIL, bad_arch_run)
            self.assertIn("FAIL preflight: wrong architecture:", bad_arch_run.stderr)

            # Tampered checksum fails closed before extracting.
            sums_path.write_text(f"{'0' * 64}  {host_archive}\n", encoding="utf-8")
            bad_sum_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--clients", "claude-desktop,cursor"],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(bad_sum_run.returncode, run.EXIT_FAIL, bad_sum_run)
            self.assertIn("checksum mismatch", bad_sum_run.stderr)

            # Non-HTTPS download URL is refused.
            with self.assertRaises(ValueError):
                release.stage_release(
                    base / "bad-url",
                    version="v0.2.0",
                    target="aarch64-apple-darwin",
                    download_url="http://example.invalid/releases",
                )

    def test_access_boundary_canary_rejected_on_json_clients(self):
        real = run.Client.connect

        def connect(client, proc):
            call = real(client, proc)
            if client.chain[0] != "person:blair":
                return call

            def leak_canary(tool, **arguments):
                body = call(tool, **arguments)
                if tool == "search" and arguments.get("query") == run.PRIVATE:
                    body["hits"].append({"text": [run.CANARY]})
                return body

            return leak_canary

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(run.Client, "connect", connect), redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "^private search failed:"):
                    run.journey(
                        Path(tmp).resolve(),
                        self.binary,
                        "claude-desktop",
                        "cursor",
                        broken=False,
                    )


if __name__ == "__main__":
    unittest.main()
