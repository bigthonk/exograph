"""Verification suite and negative controls for installed client handoff.

Set EXOGRAPH to a compiled or published exograph binary for this host.
"""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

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


def _make_nonregular_archive(dest_dir, version, target, link_type):
    stem = f"exograph-{version}-{target}"
    archive_name = f"{stem}.tar.gz"
    archive_path = dest_dir / archive_name
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo(name=f"{stem}/exograph")
        info.type = link_type
        info.linkname = "/bin/sh"
        tar.addfile(info)
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    return archive_name, digest


def _filtered_path(dest_dir, exclude):
    """Build a minimal PATH directory with symlinks to host tools except `exclude`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    needed = ["sh", "git", "python3", "claude", "codex", "env", "dirname", "basename"]
    for tool in needed:
        if tool in exclude:
            continue
        if tool in ("codex", "claude"):
            _write_script(dest_dir / tool, "echo fixture\n")
            continue
        found = shutil.which(tool)
        if found:
            link = dest_dir / tool
            if not link.exists():
                os.symlink(found, link)
    return str(dest_dir)


def _write_script(path, body):
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    os.chmod(path, 0o755)
    return path


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["EXOGRAPH"]).resolve()
        cls.host_target, _ = release.host_target()
        cls.cli_version = clients.probe_binary(cls.binary)["cli_version"]

    def test_conflicting_release_options(self):
        done = subprocess.run(
            [sys.executable, run.__file__, "--release", "v0.2.0", "--release-version", "v0.1.0",
             "--download-url", "http://example.invalid"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--release-version requires --release-dir", done.stderr)

    def test_usage_errors_fail_and_never_look_like_a_missing_prerequisite(self):
        binary = str(self.binary)
        cases = {
            "no source": ([], "one of the arguments --binary --release --release-dir is required"),
            "invalid profile": (["--binary", binary, "--profile", "windows"], "invalid choice: 'windows'"),
            "conflicting controls": (
                ["--binary", binary, "--break-client", "codex", "--stale-client", "codex"],
                "use only one of --break-client or --stale-client",
            ),
            "two sources": (["--binary", binary, "--release", "v0.2.0"], "not allowed with argument"),
            "unknown option": (["--binary", binary, "--no-such-option"], "unrecognized arguments"),
            "option without its value": (["--binary"], "expected one argument"),
            "invalid target": (["--binary", binary, "--target", "sparc-sun-solaris"], "invalid choice"),
            "invalid control client": (["--binary", binary, "--break-client", "emacs"], "invalid choice"),
        }
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            for name, (argv, message) in cases.items():
                with self.subTest(name):
                    done = subprocess.run(
                        [sys.executable, run.__file__, *argv, "--json-report", str(report)],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(done.returncode, run.EXIT_FAIL, done.stdout + done.stderr)
                    self.assertIn("usage:", done.stderr)
                    self.assertIn("run.py: error: ", done.stderr)
                    self.assertIn(message, done.stderr)
                    self.assertEqual(done.stdout, "")
                    self.assertFalse(report.exists(), "a usage error ran no check and writes no report")

    def test_help_exits_zero(self):
        done = subprocess.run(
            [sys.executable, run.__file__, "--help"], capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, run.EXIT_PASS, done.stdout + done.stderr)
        self.assertIn("usage:", done.stdout)
        self.assertIn("--break-client", done.stdout)
        self.assertEqual(done.stderr, "")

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
        # Under Rosetta on Apple Silicon, an x86_64 Python interpreter is permitted for
        # launching the resolver wrapper, while native arm64 is still required for Exograph.
        with tempfile.TemporaryDirectory() as tmp:
            macho_x64 = _make_macho(Path(tmp) / "python-x64", 0x01000007)
            release.check_binary_for_host(
                macho_x64, target="aarch64-apple-darwin", allow_rosetta_x86_64=True
            )
            with self.assertRaises(release.ArchitectureError):
                release.check_binary_for_host(
                    macho_x64, target="aarch64-apple-darwin", allow_rosetta_x86_64=False
                )

    def test_preflight_probes_are_isolated_from_real_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            sentinel_home = base / "sentinel-home"
            sentinel_home.mkdir()
            record_file = base / "probe-env.json"
            path_dir = Path(_filtered_path(base / "path", exclude={"claude"}))
            # Fake `claude` checks that HOME, config dirs, TMPDIR and cwd are isolated
            # from sentinel_home and writes a marker file to HOME (which must land in the
            # disposable probe dir, never sentinel_home).
            probe_py = base / "fake_claude.py"
            probe_py.write_text(
                "import json, os, pathlib, sys\n"
                f"out = pathlib.Path({str(record_file)!r})\n"
                "info = {k: os.environ.get(k) for k in "
                "('HOME', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'XDG_CONFIG_HOME', 'TMPDIR')}\n"
                "info['cwd'] = os.getcwd()\n"
                "out.write_text(json.dumps(info), encoding='utf-8')\n"
                "(pathlib.Path(os.environ['HOME']) / 'probe-touched').write_text('x', encoding='utf-8')\n"
                "print('9.9.9 (Fake Claude)')\n",
                encoding="utf-8",
            )
            _write_script(
                path_dir / "claude",
                f"exec {shlex.quote(sys.executable)} -I {shlex.quote(str(probe_py))} \"$@\"\n",
            )
            with patch.dict(os.environ, {"HOME": str(sentinel_home)}):
                probe = clients.probe_environment(self.binary, path_env=str(path_dir))
            self.assertEqual(probe["clients"]["claude-code"]["status"], "available")
            seen = json.loads(record_file.read_text(encoding="utf-8"))
            self.assertTrue(seen["HOME"] and Path(seen["HOME"]).resolve() != sentinel_home)
            self.assertEqual(seen["CLAUDE_CONFIG_DIR"], seen["HOME"])
            self.assertEqual(seen["cwd"], seen["HOME"])
            self.assertTrue(seen["CODEX_HOME"].startswith(seen["HOME"]))
            self.assertTrue(seen["XDG_CONFIG_HOME"].startswith(seen["HOME"]))
            self.assertTrue(seen["TMPDIR"].startswith(seen["HOME"]))
            self.assertEqual(list(sentinel_home.iterdir()), [])

    def test_rosetta_probe_uses_system_tool_in_disposable_home(self):
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "1")) as probe:
            self.assertEqual(release.host_target("Darwin", "x86_64"), ("aarch64-apple-darwin", True))
        self.assertEqual(probe.call_args.args[0][0], "/usr/sbin/sysctl")
        options = probe.call_args.kwargs
        self.assertEqual(options["cwd"], options["env"]["HOME"])
        self.assertFalse(Path(options["cwd"]).exists())

    def test_wrong_action_and_redacted_owner_hit(self):
        real_run = clients.Home.run
        real_search = run.search

        def corrupt_write(home, *args, **kwargs):
            if "note_append" in args and action in args[-1]:
                args = (*args[:-1], args[-1].replace(action, "Collect the crates on Tuesday"))
            return real_run(home, *args, **kwargs)

        def redact(*args, **kwargs):
            hits = real_search(*args, **kwargs)
            if args[1] == run.PRIVATE:
                for hit in hits:
                    hit["text"] = ["redacted"]
            return hits

        for action, stage in ((run.NEW, "human correction"), (run.OTHER, "conflict"), ("", "capture")):
            damage = patch.object(clients.Home, "run", corrupt_write) if action else patch.object(run, "search", redact)
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                with damage, redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, f"^{stage} failed:"):
                    run.journey(Path(tmp).resolve(), self.binary, *clients.JSON_CLIENTS)

    def test_mismatched_pre_swap_handshake(self):
        proxy = run._VERSION_PROXY_PY.replace('sinfo["version"] = fake_ver', 'sinfo["version"] = "9.9.9"')
        with tempfile.TemporaryDirectory() as tmp, patch.object(run, "_VERSION_PROXY_PY", proxy):
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "MCP version 9.9.9"):
                run.check_binary_swap(Path(tmp).resolve(), self.binary)

    def test_permission_denied_and_missing_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = _filtered_path(base / "path", exclude={"codex"})
            bad = Path(path) / "codex"
            bad.touch(mode=0o644)
            for missing_git in (False, True):
                if missing_git:
                    (Path(path) / "git").unlink()
                    _write_script(bad, "exit 1\n")
                with self.subTest(missing_git=missing_git):
                    result = subprocess.run(
                        [sys.executable, run.__file__, "--binary", str(self.binary)],
                        capture_output=True, text=True, env=dict(os.environ, PATH=path),
                    )
                    self.assertEqual(result.returncode, run.EXIT_FAIL)
                    self.assertIn("broken client installation", result.stderr)

    def test_absent_git_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            report = base / "report.json"
            path = _filtered_path(base / "tools", exclude={"git"})
            done = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(self.binary),
                 "--json-report", str(report)],
                env=dict(os.environ, PATH=path), capture_output=True, text=True,
            )
            self.assertEqual(done.returncode, run.EXIT_INCOMPLETE, done.stdout + done.stderr)
            self.assertIn("INCOMPLETE: git CLI absent on PATH", done.stdout)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "incomplete")
            self.assertEqual(data["environment"]["git"]["status"], "absent")
            self.assertEqual(data["directions"], [])

    @unittest.skipUnless(os.environ.get("OLD_EXOGRAPH"), "set OLD_EXOGRAPH for the two-release check")
    def test_two_release_binary_swap(self):
        old = Path(os.environ["OLD_EXOGRAPH"]).resolve()
        version = clients.probe_binary(old, require_native=True)["cli_version"]
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            result = run.check_binary_swap(Path(tmp).resolve(), self.binary, pre_swap_binary=old)
        self.assertEqual(result["version_source"], "genuine_binary")
        self.assertNotEqual(version, self.cli_version)
        self.assertEqual(result["open_session_after_swap"], version)
        self.assertEqual(result["cli_after_swap"], self.cli_version)
        self.assertEqual(result["fresh_session_after_swap"], self.cli_version)
        self.assertEqual([s["server_info"]["version"] for s in result["sessions"]], [version, self.cli_version])
        self.assertTrue(all(s["version_matches_cli"] for s in result["sessions"]))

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
            self.assertEqual(report["binary_swap"]["version_source"], "simulated_version_proxy")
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

            # Replace the registered path itself with a same-version copy.
            client.config.unlink()
            client.install(other_bin, root, expected_version=self.cli_version)
            replacement = base / "replacement"
            shutil.copy2(self.binary, replacement)
            os.replace(replacement, other_bin)
            with self.assertRaisesRegex(ValueError, "stale launcher"):
                with client.session("exograph"):
                    pass

        # 3. Live stdio session outliving an atomic binary swap (simulated version proxy).
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                result = run.check_binary_swap(
                    Path(tmp).resolve(), self.binary, expected_version=self.cli_version
                )
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["version_source"], "simulated_version_proxy")
            self.assertEqual(result["open_session_after_swap"], "0.1.0-pre-swap")
            self.assertEqual(result["cli_after_swap"], self.cli_version)
            self.assertEqual(result["fresh_session_after_swap"], self.cli_version)
            self.assertTrue(result["session_outlived_swap"])

    def test_absent_and_broken_clients_distinguished(self):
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

            # Case B: both claude and codex absent -> --clients available --check-swap still passes.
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

            # Case C: broken codex installation (exits 1) -> FAIL (exit 1) in both default and --clients available.
            broken_codex_dir = Path(_filtered_path(base / "path-broken-codex", exclude={"codex"}))
            _write_script(broken_codex_dir / "codex", "echo 'codex crashed' >&2; exit 1\n")
            for extra in ([], ["--clients", "available"]):
                with self.subTest(broken_codex_args=extra):
                    rep = base / f"report-broken-{len(extra)}.json"
                    done = subprocess.run(
                        [sys.executable, run.__file__, "--binary", str(self.binary),
                         *extra, "--json-report", str(rep)],
                        encoding="utf-8",
                        capture_output=True,
                        env=dict(os.environ, PATH=str(broken_codex_dir), HOME=str(sentinel_home)),
                    )
                    self.assertEqual(done.returncode, run.EXIT_FAIL, done.stdout + done.stderr)
                    self.assertIn("broken client installation", done.stderr)
                    self.assertNotIn("INCOMPLETE", done.stdout)
                    self.assertNotIn("PASS", done.stdout)
                    self.assertEqual(json.loads(rep.read_text(encoding="utf-8"))["status"], "fail")

            # Case D: broken git installation -> FAIL (exit 1), not INCOMPLETE.
            broken_git_dir = Path(_filtered_path(base / "path-broken-git", exclude={"git"}))
            _write_script(broken_git_dir / "git", "echo 'git broken' >&2; exit 1\n")
            rep_git = base / "report-broken-git.json"
            done_git = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(self.binary),
                 "--json-report", str(rep_git)],
                encoding="utf-8",
                capture_output=True,
                env=dict(os.environ, PATH=str(broken_git_dir), HOME=str(sentinel_home)),
            )
            self.assertEqual(done_git.returncode, run.EXIT_FAIL, done_git.stdout + done_git.stderr)
            self.assertIn("broken git installation", done_git.stderr)
            self.assertEqual(json.loads(rep_git.read_text(encoding="utf-8"))["status"], "fail")

            # Real user home must remain completely untouched across every case.
            self.assertEqual(list(sentinel_home.iterdir()), [])

    def test_macos_with_only_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            path = _filtered_path(base / "tools", exclude={"claude", "codex"})
            os.symlink(shutil.which("codex"), base / "tools/codex")
            # Preserve interpreter dependencies for a Node-based Codex launcher.
            if node := shutil.which("node"):
                os.symlink(node, base / "tools/node")
            report = base / "mixed.json"
            done = subprocess.run(
                [sys.executable, run.__file__, "--binary", str(self.binary),
                 "--profile", "macos", "--json-report", str(report)],
                env=dict(os.environ, PATH=path), capture_output=True, text=True,
            )
            self.assertEqual(done.returncode, run.EXIT_INCOMPLETE, done.stdout + done.stderr)
            results = json.loads(report.read_text(encoding="utf-8"))
            mixed = [d for d in results["directions"] if "codex" in d["direction"] and d["status"] == "pass"]
            self.assertEqual(len(mixed), 2)
            for item in mixed:
                self.assertTrue(item["resolver_exercised"])
                self.assertEqual(item["sender_resolver_exercised"], item["sender"] == "codex")
                self.assertEqual(item["receiver_resolver_exercised"], item["receiver"] == "codex")

    def test_release_traversal_limits_and_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stem = "exograph-v0.2.0-aarch64-apple-darwin"
            executable = _make_macho(base / "arm", 0x0100000C)
            blob = io.BytesIO()
            with tarfile.open(fileobj=blob, mode="w:gz") as tar:
                tar.add(executable, arcname=f"{stem}/exograph")
                extra = tarfile.TarInfo(name="unrelated")
                extra.size = 32768
                tar.addfile(extra, io.BytesIO(bytes(extra.size)))
            archive = blob.getvalue()
            sums = f"{hashlib.sha256(archive).hexdigest()}  {stem}.tar.gz\n".encode()

            def stage():
                with patch.object(release, "_download_https", side_effect=[sums, archive]):
                    return release.stage_release(
                        base, target="aarch64-apple-darwin", download_url="https://example.invalid"
                    )

            with patch.object(release, "MAX_TAR_BYTES", 16384):
                with self.assertRaisesRegex(ValueError, "decompressed archive exceeds"):
                    stage()
            with patch.object(release, "MAX_MEMBERS", 1):
                with self.assertRaisesRegex(ValueError, "too many archive members"):
                    stage()
            self.assertEqual(stage()["source"], "custom-mirror")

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
            release.check_binary_for_host(macho_arm64, target="aarch64-apple-darwin", require_native=True)
            release.check_binary_for_host(macho_fat, target="aarch64-apple-darwin", require_native=True)
            for bad in (macho_x64, elf_arm64, elf_x64):
                with self.assertRaises(release.ArchitectureError):
                    release.check_binary_for_host(bad, target="aarch64-apple-darwin", require_native=True)

            # Linux x86_64 rejects Mach-O arm64 and ELF arm64.
            for bad in (macho_arm64, macho_x64, elf_arm64):
                with self.assertRaises(release.ArchitectureError):
                    release.check_binary_for_host(bad, target="x86_64-unknown-linux-musl", require_native=True)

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

            # Offline release staging: valid host archive, mismatched target binary, version mismatch,
            # script masquerading as release binary, tampered checksum, corrupted gzip, symlinks/hardlinks,
            # oversized member, and HTTPS downgrade redirect refusal.
            rel_dir = base / "release-dir"
            rel_dir.mkdir()
            version_tag = f"v{self.cli_version}"
            host_archive, host_sha = _make_release_archive(
                rel_dir, version_tag, self.host_target, self.binary.read_bytes()
            )
            wrong_archive, wrong_sha = _make_release_archive(
                rel_dir, version_tag, wrong_target, wrong_bin.read_bytes()
            )
            sums_path = rel_dir / "SHA256SUMS"
            sums_path.write_text(
                f"{host_sha}  {host_archive}\n{wrong_sha}  {wrong_archive}\n",
                encoding="utf-8",
            )

            # 1. Valid host archive passes with zero Rattle/Cargo build.
            ok_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--release-version", version_tag, "--clients", "claude-desktop,cursor"],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(ok_run.returncode, run.EXIT_PASS, ok_run.stdout + ok_run.stderr)
            self.assertIn("PASS", ok_run.stdout)

            # 2. Wrong-target archive verifies SHA-256, extracts, then fails cleanly at wrong architecture.
            bad_arch_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--release-version", version_tag, "--target", wrong_target],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(bad_arch_run.returncode, run.EXIT_FAIL, bad_arch_run)
            self.assertIn("FAIL preflight: wrong architecture:", bad_arch_run.stderr)

            # 3. Host binary packaged under a mismatched release target filename is rejected at staging.
            mis_dir = base / "rel-mismatch-target"
            mis_dir.mkdir()
            mis_arch, mis_sha = _make_release_archive(
                mis_dir, version_tag, wrong_target, self.binary.read_bytes()
            )
            (mis_dir / "SHA256SUMS").write_text(f"{mis_sha}  {mis_arch}\n", encoding="utf-8")
            with self.assertRaises(release.ArchitectureError):
                release.stage_release(
                    base / "stage-mis", version=version_tag, target=wrong_target, release_dir=mis_dir
                )

            # 4. Release version mismatch (archive tagged v9.9.9 holding 0.2.0 binary) fails preflight.
            ver_dir = base / "rel-version-mismatch"
            ver_dir.mkdir()
            ver_arch, ver_sha = _make_release_archive(
                ver_dir, "v9.9.9", self.host_target, self.binary.read_bytes()
            )
            (ver_dir / "SHA256SUMS").write_text(f"{ver_sha}  {ver_arch}\n", encoding="utf-8")
            ver_rep = base / "report-ver-mismatch.json"
            ver_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(ver_dir),
                 "--release-version", "v9.9.9", "--json-report", str(ver_rep)],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(ver_run.returncode, run.EXIT_FAIL, ver_run)
            self.assertIn("release version mismatch", ver_run.stderr)
            self.assertEqual(json.loads(ver_rep.read_text(encoding="utf-8"))["status"], "fail")

            # 5. Shell script masquerading as a release binary is rejected (require_native=True).
            script_dir = base / "rel-script"
            script_dir.mkdir()
            script_arch, script_sha = _make_release_archive(
                script_dir, version_tag, self.host_target, b"#!/bin/sh\necho exograph 0.2.0\n"
            )
            (script_dir / "SHA256SUMS").write_text(f"{script_sha}  {script_arch}\n", encoding="utf-8")
            with self.assertRaises(release.ArchitectureError):
                release.stage_release(
                    base / "stage-script", version=version_tag, target=self.host_target,
                    release_dir=script_dir,
                )

            # 6. Tampered checksum fails closed before extracting.
            sums_path.write_text(f"{'0' * 64}  {host_archive}\n", encoding="utf-8")
            bad_sum_run = subprocess.run(
                [sys.executable, run.__file__, "--release-dir", str(rel_dir),
                 "--release-version", version_tag, "--clients", "claude-desktop,cursor"],
                encoding="utf-8",
                capture_output=True,
            )
            self.assertEqual(bad_sum_run.returncode, run.EXIT_FAIL, bad_sum_run)
            self.assertIn("checksum mismatch", bad_sum_run.stderr)

            # 7. Checksum-valid corrupted gzip fails cleanly through structured preflight (no traceback).
            corrupt_dir = base / "rel-corrupt"
            corrupt_dir.mkdir()
            for corrupt_bytes in (b"not a valid gzip archive", b"\x1f\x8b"):
                corrupt_name = f"exograph-{version_tag}-{self.host_target}.tar.gz"
                (corrupt_dir / corrupt_name).write_bytes(corrupt_bytes)
                corrupt_sha = hashlib.sha256(corrupt_bytes).hexdigest()
                (corrupt_dir / "SHA256SUMS").write_text(f"{corrupt_sha}  {corrupt_name}\n", encoding="utf-8")
                corrupt_rep = base / "report-corrupt.json"
                corrupt_run = subprocess.run(
                    [sys.executable, run.__file__, "--release-dir", str(corrupt_dir),
                     "--release-version", version_tag, "--json-report", str(corrupt_rep)],
                    encoding="utf-8",
                    capture_output=True,
                )
                self.assertEqual(corrupt_run.returncode, run.EXIT_FAIL, corrupt_run)
                self.assertIn("FAIL preflight:", corrupt_run.stderr)
                self.assertNotIn("Traceback", corrupt_run.stderr)
                self.assertEqual(json.loads(corrupt_rep.read_text(encoding="utf-8"))["status"], "fail")

            # 8. Symlink and hardlink executable members are rejected.
            for kind, label in ((tarfile.SYMTYPE, "symlink"), (tarfile.LNKTYPE, "hardlink")):
                with self.subTest(tar_member=label):
                    l_dir = base / f"rel-{label}"
                    l_dir.mkdir()
                    l_arch, l_sha = _make_nonregular_archive(l_dir, version_tag, self.host_target, kind)
                    (l_dir / "SHA256SUMS").write_text(f"{l_sha}  {l_arch}\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "is not a regular file"):
                        release.stage_release(
                            base / f"stage-{label}",
                            version=version_tag,
                            target=self.host_target,
                            release_dir=l_dir,
                        )

            # 9. Oversized extracted member is rejected by resource bounds.
            big_dir = base / "rel-oversize"
            big_dir.mkdir()
            big_arch, big_sha = _make_release_archive(
                big_dir, version_tag, self.host_target, b"\x00" * 4096
            )
            (big_dir / "SHA256SUMS").write_text(f"{big_sha}  {big_arch}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exceeds size limit"):
                release.stage_release(
                    base / "stage-big",
                    version=version_tag,
                    target=self.host_target,
                    release_dir=big_dir,
                    max_binary_bytes=1024,
                )

            # 10. Non-HTTPS URL and HTTPS -> HTTP downgrade redirect are both refused.
            with self.assertRaises(ValueError):
                release.stage_release(
                    base / "bad-url",
                    version=version_tag,
                    target="aarch64-apple-darwin",
                    download_url="http://example.invalid/releases",
                )
            req = urllib.request.Request("https://example.invalid/releases/download/v0.2.0/SHA256SUMS")
            with self.assertRaisesRegex(ValueError, "refusing non-HTTPS redirect"):
                release._HttpsOnlyRedirect().redirect_request(
                    req, None, 302, "Found", {}, "http://example.invalid/downgraded"
                )

    def test_transport_canary_and_direct_citation_controls(self):
        # 1. Transport-level scan rejects canary and private vault name in raw MCP frames
        #    even when search hits are empty, and rejects canary in restricted-read errors.
        for label, inject_word, mode in (
            ("duplicate_outer_field", None, "duplicate_outer"),
            ("duplicate_text_field", None, "duplicate_text"),
            ("canary_hidden_by_duplicate_key", run.CANARY, "duplicate"),
            ("canary_in_empty_search", run.CANARY, "search"),
            ("private_vault_in_empty_search", "person/alex", "search"),
            ("canary_in_restricted_read_error", run.CANARY, "error_read"),
        ):
            with self.subTest(transport_case=label), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp).resolve()
                root = base / "memory"
                root.mkdir()
                (root / "exograph.toml").write_text(
                    'schema = 2\norganisation = "farm"\n[people.blair]\nteams = ["farm"]\n'
                    '[agents.cursor]\nowner = "person:blair"\n',
                    encoding="utf-8",
                )
                home = clients.Home(base / "admin")
                home.run(self.binary, "sync", "--root", root)
                reader = clients.Client(base, "cursor", "blair")
                reader.install(self.binary, root, expected_version=self.cli_version)
                reader.reject = (run.CANARY, "person/alex")

                real_connect = clients.Client.connect

                def tampered_connect(client_self, proc):
                    real_stdout = proc.stdout

                    class TamperedStdout:
                        def close(self_inner):
                            real_stdout.close()

                        def readline(self_inner):
                            line = real_stdout.readline()
                            if not line:
                                return line
                            msg = json.loads(line)
                            res = msg.get("result")
                            if isinstance(res, dict) and isinstance(res.get("structuredContent"), dict):
                                sc = res["structuredContent"]
                                if mode == "duplicate_outer" and sc.get("hits") == []:
                                    return '{"note":1,"note":2,' + line[1:]
                                if mode == "duplicate_text" and sc.get("hits") == []:
                                    text = json.dumps(sc)
                                    res["content"][0]["text"] = '{"hits":["hidden"],' + text[1:]
                                    return json.dumps(msg) + "\n"
                                if mode == "duplicate" and sc.get("hits") == []:
                                    return '{"note":"' + inject_word + '","note":"ok",' + line[1:]
                                if mode == "search" and "hits" in sc and sc["hits"] == []:
                                    sc["_leaked"] = inject_word
                                    res["content"][0]["text"] = json.dumps(sc)
                                    return json.dumps(msg) + "\n"
                                if mode == "error_read" and res.get("isError"):
                                    sc["error"]["message"] += f" {inject_word}"
                                    res["content"][0]["text"] = json.dumps(sc)
                                    return json.dumps(msg) + "\n"
                            return line

                    proc.stdout = TamperedStdout()
                    return real_connect(client_self, proc)

                with patch.object(clients.Client, "connect", tampered_connect):
                    error = "restricted vault exposed" if inject_word else "duplicate JSON field"
                    with self.assertRaisesRegex(ValueError, error):
                        if mode != "error_read":
                            reader.call("search", query=run.PRIVATE, scope=["notes"], verbosity="detailed")
                        else:
                            reader.call_error("read", vault="person/alex", note=run.NOTE)

        # 2. JSON-client citation check fails when the correction line cites the wrong source/message.
        real = run.Client.connect

        def wrong_citation_connect(client, proc):
            call = real(client, proc)
            if client.chain[0] != "person:blair":
                return call

            def mutate(tool, **arguments):
                body = call(tool, **arguments)
                if tool == "read" and arguments.get("note") == run.NOTE:
                    body["text"] = body["text"].replace("src:[[Revised plan]] @m2", "src:[[Farm plan]] @m1")
                return body

            return mutate

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(run.Client, "connect", wrong_citation_connect), redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "^citation failed:"):
                    run.journey(
                        Path(tmp).resolve(),
                        self.binary,
                        "claude-desktop",
                        "cursor",
                        broken=False,
                    )

    def test_preflight_timeout_reports_structured_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            hanging = _write_script(base / "exograph-hang", "sleep 30\n")
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                clients.probe_binary(hanging, timeout=1)


if __name__ == "__main__":
    unittest.main()
