"""End-to-end tests for backup preflight using public synthetic hosted and local fixtures."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import http.client
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/restore"))
import run as fixture  # noqa: E402


def snapshot(root):
    def record(path):
        info = path.lstat()
        data = (
            os.readlink(path)
            if path.is_symlink()
            else path.read_bytes()
            if path.is_file()
            else None
        )
        return info.st_mode, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, data

    return {p.relative_to(root): record(p) for p in [root, *root.rglob("*")]}


def sha256_file(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def parse_sse_or_json(body, content_type):
    if "text/event-stream" not in content_type:
        return json.loads(body)
    payloads = []
    for line in body.splitlines():
        if line.startswith("data:"):
            data = line[len("data:"):].strip()
            if data:
                payloads.append(json.loads(data))
    if not payloads:
        raise AssertionError(f"empty SSE body: {body!r}")
    return payloads[-1]


class HostedClient:
    """Minimal MCP-over-HTTP client for synthetic hosted server tests."""

    def __init__(self, addr, token):
        host, port = addr.rsplit(":", 1)
        self.host = host
        self.port = int(port)
        self.token = token
        self.session_id = None
        self.next_id = 1

    def _post(self, payload):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=30)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Host": f"{self.host}:{self.port}",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            conn.request("POST", "/mcp", body=json.dumps(payload).encode("utf-8"), headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            sid = resp.getheader("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            return resp.status, resp.getheader("Content-Type") or "", raw
        finally:
            conn.close()

    def initialize(self):
        status, ctype, raw = self._post(
            {
                "jsonrpc": "2.0",
                "id": self.next_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "preflight-test", "version": "1"},
                },
            }
        )
        self.next_id += 1
        assert status == 200, (status, raw)
        parse_sse_or_json(raw, ctype)
        status, _, raw = self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )
        assert status in (200, 202), (status, raw)

    def call(self, tool, arguments):
        req_id = self.next_id
        self.next_id += 1
        status, ctype, raw = self._post(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert status == 200, (status, raw)
        msg = parse_sse_or_json(raw, ctype)
        assert "result" in msg, msg
        result = msg["result"]
        assert not result.get("isError"), result
        text = result["content"][0]["text"]
        return json.loads(text)


def start_hosted_server(binary, root):
    proc = subprocess.Popen(
        [binary, "serve", "--root", root, "--http", "127.0.0.1:0"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 30
    addr = None
    buf = b""
    captured = []
    fd = proc.stderr.fileno()
    try:
        while time.monotonic() < deadline:
            remaining = max(0.01, min(0.5, deadline - time.monotonic()))
            ready, _, _ = select.select([fd], [], [], remaining)
            if ready:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", errors="replace")
                    captured.append(line)
                    if " over HTTP at http://" in line:
                        after = line.split(" over HTTP at http://", 1)[1].strip()
                        addr = after.removesuffix("/mcp")
                        break
                if addr:
                    break
            elif proc.poll() is not None:
                break
    except Exception:
        proc.kill()
        proc.wait()
        raise
    if not addr:
        proc.kill()
        proc.wait()
        raise AssertionError(f"hosted server failed to start: {' | '.join(captured)}")
    return proc, addr


def stop_hosted_server(proc):
    proc.send_signal(signal.SIGTERM)
    try:
        _, err = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    assert proc.returncode == 0, (proc.returncode, err)


def issue_token(binary, root, *who_flags):
    res = subprocess.run(
        [binary, "credential", "issue", "--root", root, *who_flags],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)["token"]


def make_capture(root, mode="hosted", writer_stopped=True, vaults=("org", "person/alice")):
    vault_heads = {}
    for v in vaults:
        vdir = root / "vaults" / v
        if (vdir / ".git").is_dir():
            proc = subprocess.run(
                ["git", "-C", vdir, "rev-parse", "--verify", "HEAD"],
                capture_output=True,
                text=True,
            )
            vault_heads[v] = proc.stdout.strip() if proc.returncode == 0 else None
        else:
            vault_heads[v] = None
    mirror = root / "mirrors" / (fixture.REPO + ".git")
    head_ref = fixture.git(mirror, "symbolic-ref", "HEAD")
    head = fixture.git(mirror, "rev-parse", head_ref)
    return {
        "version": 1,
        "mode": mode,
        "writer_stopped": writer_stopped,
        "captured_at": "2026-12-26T12:00:00Z",
        "config_sha256": sha256_file(root / "exograph.toml"),
        "vault_heads": vault_heads,
        "mirror_heads": {fixture.REPO: {head_ref: head}},
    }


def make_hosted_fixture(binary, work):
    """Build a stopped hosted root with two authors in org and a cross-vault read."""
    base = work / "hosted_seed"
    base.mkdir()
    root = base / "original"
    upstream = base / "upstream"
    upstream.mkdir()
    fixture.git(upstream, "init", "-q")
    timer = upstream / "timer.py"
    timer.write_text("minutes = 10\n")
    older_commit = fixture.commit(upstream)
    timer.write_text("minutes = 12\n")
    pin = fixture.commit(upstream)
    timer.write_text("minutes = 15\n")
    head = fixture.commit(upstream)
    anchor = f"code://{fixture.REPO}/timer.py#L1@{pin}"

    root.mkdir()
    (root / "exograph.toml").write_text(fixture.CONFIG + "\n[hosted]\ncommit_seconds = 60\n")
    org = root / "vaults/org"
    (org / "sources").mkdir(parents=True)
    fixture.git(org, "init", "-q")
    (org / fixture.SOURCE["note"]).write_text("# Recipe\nBake until golden.\n")
    fixture.commit(org)
    fixture.expect(fixture.sync(binary, root, offline=False), head, "hosted mirror head")

    alice_token = issue_token(binary, root, "--as", "person:alice")
    scout_token = issue_token(binary, root, "--as", "agent:scout", "--for", "person:alice")

    proc, addr = start_hosted_server(binary, root)
    try:
        alice = HostedClient(addr, alice_token)
        alice.initialize()
        alice.call(
            "note_append",
            dict(
                fixture.PRIVATE,
                title="Trial",
                observations=[
                    {
                        "category": "fact",
                        "text": "The saffron batch browned early.",
                        "provenance": "stated",
                        "unsourced": "Personal observation",
                    }
                ],
            ),
        )
        alice.call("read", fixture.SOURCE)
        first_shared = alice.call(
            "note_append",
            dict(
                fixture.SHARED,
                title="Timing",
                verbosity="detailed",
                observations=[
                    {
                        "category": "fact",
                        "text": "Initial oven preheat note.",
                        "provenance": "stated",
                        "unsourced": "Fixture baseline",
                    }
                ],
            ),
        )

        # Second author (Scout acting for Alice) reads private + shared + code and appends.
        scout = HostedClient(addr, scout_token)
        scout.initialize()
        for args in (fixture.PRIVATE, fixture.SOURCE, {"anchor": anchor}):
            scout.call("read", args)
        second_shared = scout.call(
            "note_append",
            dict(
                fixture.SHARED,
                expected_checksum=first_shared["checksum"],
                verbosity="detailed",
                observations=[
                    {
                        "category": "decision",
                        "text": f"Use the earlier timer {anchor}",
                        "provenance": "inferred",
                    }
                ],
            ),
        )
    finally:
        stop_hosted_server(proc)

    # Intermediate before/after states for interrupted-copy synthesis are built by
    # make_two_step_roots(); this fixture returns only the final stopped hosted root.
    fixture.sync(binary, root)
    shutil.rmtree(upstream)
    return {
        "root": root,
        "older_commit": older_commit,
        "pin": pin,
        "head": head,
        "anchor": anchor,
        "first_shared": first_shared,
        "second_shared": second_shared,
    }


def make_two_step_roots(binary, work):
    """Create two committed roots: before Scout's append and after Scout's append."""
    base = work / "steps_seed"
    base.mkdir()
    before_root = base / "before"
    upstream = base / "upstream"
    upstream.mkdir()
    fixture.git(upstream, "init", "-q")
    timer = upstream / "timer.py"
    timer.write_text("minutes = 12\n")
    pin = fixture.commit(upstream)
    timer.write_text("minutes = 15\n")
    head = fixture.commit(upstream)
    anchor = f"code://{fixture.REPO}/timer.py#L1@{pin}"

    before_root.mkdir()
    (before_root / "exograph.toml").write_text(fixture.CONFIG + "\n[hosted]\ncommit_seconds = 60\n")
    org = before_root / "vaults/org"
    (org / "sources").mkdir(parents=True)
    fixture.git(org, "init", "-q")
    (org / fixture.SOURCE["note"]).write_text("# Recipe\nBake until golden.\n")
    fixture.commit(org)
    fixture.expect(fixture.sync(binary, before_root, offline=False), head, "step mirror head")

    alice_token = issue_token(binary, before_root, "--as", "person:alice")
    scout_token = issue_token(binary, before_root, "--as", "agent:scout", "--for", "person:alice")

    proc, addr = start_hosted_server(binary, before_root)
    try:
        alice = HostedClient(addr, alice_token)
        alice.initialize()
        alice.call(
            "note_append",
            dict(
                fixture.PRIVATE,
                title="Trial",
                observations=[
                    {
                        "category": "fact",
                        "text": "The saffron batch browned early.",
                        "provenance": "stated",
                        "unsourced": "Personal observation",
                    }
                ],
            ),
        )
        alice.call("read", fixture.SOURCE)
        first_shared = alice.call(
            "note_append",
            dict(
                fixture.SHARED,
                title="Timing",
                verbosity="detailed",
                observations=[
                    {
                        "category": "fact",
                        "text": "Initial oven preheat note.",
                        "provenance": "stated",
                        "unsourced": "Fixture baseline",
                    }
                ],
            ),
        )
    finally:
        stop_hosted_server(proc)

    fixture.sync(binary, before_root)
    detail = fixture.call(binary, before_root, "read", dict(fixture.SHARED, verbosity="detailed"))
    first_line, = detail["lines"]
    links = fixture.call(binary, before_root, "links", fixture.EVIDENCE)
    first_baseline = {
        "loc": first_line["loc"],
        "author": first_line["author"],
        "write_id": first_line["write_id"],
        "evidence": [edge["to"] for edge in links["edges"]],
    }

    # Copy `before_root` to `after_root` and execute Scout's second append there.
    after_root = work / "step_after"
    shutil.copytree(before_root, after_root)
    proc, addr = start_hosted_server(binary, after_root)
    try:
        scout = HostedClient(addr, scout_token)
        scout.initialize()
        for args in (fixture.PRIVATE, fixture.SOURCE, {"anchor": anchor}):
            scout.call("read", args)
        second_shared = scout.call(
            "note_append",
            dict(
                fixture.SHARED,
                expected_checksum=first_shared["checksum"],
                verbosity="detailed",
                observations=[
                    {
                        "category": "decision",
                        "text": f"Use the earlier timer {anchor}",
                        "provenance": "inferred",
                    }
                ],
            ),
        )
    finally:
        stop_hosted_server(proc)
    fixture.sync(binary, after_root)
    shutil.rmtree(upstream)
    return before_root, after_root, first_shared, second_shared, first_baseline


class PreflightTest(unittest.TestCase):
    @classmethod
    def seed(cls, binary, work):
        cls.binary = binary
        cls.hosted = make_hosted_fixture(binary, work)
        cls.original = cls.hosted["root"]
        cls.capture_template = make_capture(cls.original, mode="hosted", writer_stopped=True)
        (
            cls.step_before,
            cls.step_after,
            cls.step_first,
            cls.step_second,
            cls.step_first_baseline,
        ) = make_two_step_roots(binary, work)
        # Also build a local stopped fixture (with untracked note, like eval/restore).
        local_base = work / "local_seed"
        local_base.mkdir()
        cls.local_original = local_base / "original"
        local_upstream = local_base / "upstream"
        fixture.seed(binary, cls.local_original, local_upstream)
        fixture.sync(binary, cls.local_original)
        shutil.rmtree(local_upstream)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.backup = self.work / "backup"
        self.destination = self.work / "existing"
        self.destination.mkdir()
        (self.destination / "keep").write_text("untouched")
        fixture.backup(self.original, self.backup)
        # Verify that the marker stays unchanged and never appears in output.
        (self.backup / "credentials").mkdir(exist_ok=True)
        (self.backup / "credentials/synthetic").write_text("secret-token-material")
        self.capture_data = deepcopy(self.capture_template)
        self.capture_path = self.work / "capture.json"

    @contextmanager
    def start(
        self,
        person="alice",
        binary=None,
        backup=None,
        capture=True,
        mode=None,
        script=HERE / "preflight.py",
    ):
        cmd = [
            sys.executable,
            "-I",
            script,
            backup or self.backup,
            "--binary",
            binary or self.binary,
            "--as",
            "person:" + person,
        ]
        if capture is True:
            self.capture_path.write_text(json.dumps(self.capture_data))
            cmd.extend(["--capture", self.capture_path])
        elif capture is not None and capture is not False:
            cmd.extend(["--capture", capture])
        if mode is not None:
            cmd.extend(["--mode", mode])

        roots = [self.original, self.backup, self.destination]
        before = [snapshot(r) for r in roots]
        env = dict(
            os.environ,
            TMPDIR=str(self.destination),
            EXOGRAPH_TOKEN="synthetic",
            GIT_DIR=str(self.original),
            SSH_AUTH_SOCK="unused",
        )
        with subprocess.Popen(
            cmd,
            env=env,
            cwd=self.destination,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(before, [snapshot(r) for r in roots])

    def run_preflight(self, status=1, **options):
        with self.start(**options) as proc:
            out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, status, (out, err))
        for secret in (
            b"trial.md",
            b"saffron",
            b"minutes",
            b"synthetic",
            b"secret-token-material",
            self.hosted["first_shared"]["write_id"].encode(),
            self.hosted["second_shared"]["write_id"].encode(),
        ):
            self.assertNotIn(secret, out + err)
        if status == 2:
            self.assertFalse(out)
            self.assertTrue(err)
            return None
        self.assertFalse(err)
        return json.loads(out)

    def materialize_all_visible_vaults(self):
        # Without an inventory, completeness requires every reachable vault
        # to exist, including the agent vault that Scout has never written to.
        fixture.git(self.backup, "init", "-q", "vaults/agent/scout")

    def test_intact_stopped_hosted_control_without_disposable_index(self):
        self.assertFalse((self.backup / "index").exists())
        report = self.run_preflight(0)
        self.assertEqual(report["consistency"], "consistent")
        self.assertEqual(report["completeness"], "complete")
        self.assertEqual(report["capture_metadata"], "attested")
        self.assertEqual(report["disposable_index"], "absent")
        self.assertTrue(report["rehearsal_ready"])
        self.assertEqual(
            report["checks"],
            {
                "rebuild": "ok",
                "authority_logs": {
                    "author_records": "ok",
                    "write_logs": "ok",
                    "redacted_read_logs": "ok",
                },
                "revisions": {
                    "served_notes": "ok",
                    "write_checksums": "ok",
                    "git_integrity": "ok",
                    "hosted_commits": "ok",
                    "mirror_pins": "ok",
                },
                "file_copies": {
                    "temp_files": "ok",
                    "git_locks": "ok",
                    "log_framing": "ok",
                    "note_encoding": "ok",
                },
            },
        )

    def test_intact_stopped_hosted_control_with_disposable_index(self):
        shutil.copytree(self.original / "index", self.backup / "index")
        report = self.run_preflight(0)
        self.assertEqual(report["disposable_index"], "present")
        self.assertEqual(report["consistency"], "consistent")
        self.assertEqual(report["completeness"], "complete")
        self.assertTrue(report["rehearsal_ready"])

    def test_absent_capture_metadata_not_consistent_from_timestamps_alone(self):
        self.materialize_all_visible_vaults()
        # Force identical mtime/atime on every file and directory in the backup.
        ts = 1798286400
        for p in sorted(self.backup.rglob("*"), reverse=True):
            if not p.is_symlink():
                os.utime(p, (ts, ts))
        os.utime(self.backup, (ts, ts))

        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["capture_metadata"], "absent")
        self.assertEqual(report["completeness"], "complete")
        self.assertEqual(report["consistency"], "unverifiable")
        self.assertFalse(report["rehearsal_ready"])

    def test_unstopped_capture_metadata(self):
        self.capture_data["writer_stopped"] = False
        report = self.run_preflight(1)
        self.assertEqual(report["capture_metadata"], "unstopped")
        self.assertEqual(report["completeness"], "complete")
        self.assertEqual(report["consistency"], "unverifiable")
        self.assertFalse(report["rehearsal_ready"])

    def test_capture_metadata_mismatches(self):
        for name, mutate in [
            ("config_sha256", lambda c: c.__setitem__("config_sha256", "sha256:" + "0" * 64)),
            ("vault_head", lambda c: c["vault_heads"].__setitem__("org", "0" * 40)),
            ("mirror_head", lambda c: c["mirror_heads"][fixture.REPO].__setitem__(next(iter(c["mirror_heads"][fixture.REPO])), "0" * 40)),
            ("mode_flag", lambda c: c.__setitem__("mode", "local")),
        ]:
            with self.subTest(name):
                self.capture_data = deepcopy(self.capture_template)
                mutate(self.capture_data)
                mode = "hosted" if name == "mode_flag" else None
                report = self.run_preflight(1, mode=mode)
                self.assertEqual(report["capture_metadata"], "mismatch")
                self.assertEqual(report["consistency"], "inconsistent")
                self.assertGreater(report["counts"]["capture_mismatches"], 0)

    def test_interrupted_append_after_shared_log_before_note_and_private_read(self):
        # Start from the committed state BEFORE Scout's append, then copy ONLY
        # org's new author record and shared write log from AFTER Scout's append
        # (simulating interruption right after append_line, before append_read_line
        # and before write_atomically renamed timing.md).
        shutil.rmtree(self.backup)
        fixture.backup(self.step_before, self.backup)
        shutil.rmtree(self.backup / "vaults/org/.exograph")
        shutil.copytree(
            self.step_after / "vaults/org/.exograph",
            self.backup / "vaults/org/.exograph",
        )
        # First demonstrate the gap: drill.py rehearsing the earlier observation
        # still exits 0 and does not detect the interrupted append.
        expect_file = self.work / "first_expected.json"
        expect_file.write_text(json.dumps(self.step_first_baseline))
        drill_proc = subprocess.run(
            [
                sys.executable,
                "-I",
                HERE / "drill.py",
                self.backup,
                "--binary",
                self.binary,
                "--as",
                "person:alice",
                "--expect",
                expect_file,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(drill_proc.returncode, 0, drill_proc.stderr)

        # Preflight catches the unlanded write, missing redacted read log, and
        # uncommitted hosted vault changes.
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["revisions"]["write_checksums"], "inconsistent")
        self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "missing")
        self.assertEqual(report["counts"]["unlanded_writes"], 1)
        self.assertEqual(report["counts"]["missing_redacted_reads"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_interrupted_append_torn_write_log_line(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.step_before, self.backup)
        after_log = fixture.log_file(
            self.step_after, "org", self.step_second["write_id"]
        )
        rel = after_log.relative_to(self.step_after)
        dst = self.backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Copy only a truncated prefix of the new write log line (no newline, partial JSON).
        dst.write_bytes(after_log.read_bytes()[:45])

        # Existing drill.py on the earlier observation still passes.
        expect_file = self.work / "first_expected.json"
        expect_file.write_text(json.dumps(self.step_first_baseline))
        drill_proc = subprocess.run(
            [
                sys.executable,
                "-I",
                HERE / "drill.py",
                self.backup,
                "--binary",
                self.binary,
                "--as",
                "person:alice",
                "--expect",
                expect_file,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(drill_proc.returncode, 0, drill_proc.stderr)

        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["file_copies"]["log_framing"], "incomplete")
        self.assertEqual(report["checks"]["authority_logs"]["write_logs"], "incomplete")
        self.assertGreaterEqual(report["counts"]["damaged_log_lines"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_interrupted_append_empty_log_file(self):
        empty_log = self.backup / "vaults/org/.exograph/writes/2026-12/abcdef012345.jsonl"
        empty_log.parent.mkdir(parents=True, exist_ok=True)
        empty_log.write_bytes(b"")
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["file_copies"]["log_framing"], "incomplete")
        self.assertEqual(report["counts"]["empty_log_files"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_interrupted_append_temp_files(self):
        for rel in (
            "vaults/org/.timing.md.0123456789ab-0123456789abcdef.tmp",
            "vaults/org/.exograph/authors/.deadbeef.md.author-0123456789abcdef.tmp",
        ):
            with self.subTest(rel=rel):
                tmp_file = self.backup / rel
                tmp_file.write_text("partial")
                try:
                    report = self.run_preflight(1, capture=False)
                    self.assertEqual(report["checks"]["file_copies"]["temp_files"], "incomplete")
                    self.assertEqual(report["counts"]["temp_files"], 1)
                    self.assertEqual(report["completeness"], "incomplete")
                    self.assertEqual(report["consistency"], "inconsistent")
                finally:
                    tmp_file.unlink()

    def test_interrupted_append_after_note_before_private_read_log(self):
        # Cross-vault skew: org copied AFTER append, person/alice copied BEFORE append.
        shutil.rmtree(self.backup)
        fixture.backup(self.step_after, self.backup)
        shutil.rmtree(self.backup / "vaults/person/alice")
        shutil.copytree(
            self.step_before / "vaults/person/alice",
            self.backup / "vaults/person/alice",
        )
        # Alice can reach every vault in Scout's chain, so she definitively detects missing data.
        alice_report = self.run_preflight(1, person="alice", capture=False)
        self.assertEqual(alice_report["checks"]["authority_logs"]["redacted_read_logs"], "missing")
        self.assertEqual(alice_report["counts"]["missing_redacted_reads"], 1)
        self.assertEqual(alice_report["completeness"], "incomplete")
        self.assertEqual(alice_report["consistency"], "inconsistent")

        # Bob cannot reach person/alice, so he reports unverifiable, NOT missing.
        bob_report = self.run_preflight(1, person="bob", capture=False)
        self.assertEqual(
            bob_report["checks"]["authority_logs"]["redacted_read_logs"], "unverifiable"
        )
        self.assertEqual(bob_report["counts"]["missing_redacted_reads"], 0)
        self.assertEqual(bob_report["counts"]["unverifiable_redacted_reads"], 1)
        self.assertEqual(bob_report["completeness"], "unverifiable")
        self.assertEqual(bob_report["consistency"], "unverifiable")

    def test_interrupted_append_note_copied_without_write_log(self):
        # Note copied after append while write log still reflects pre-append state.
        shutil.rmtree(self.backup)
        fixture.backup(self.step_before, self.backup)
        shutil.copyfile(
            self.step_after / "vaults/org/timing.md",
            self.backup / "vaults/org/timing.md",
        )
        shutil.rmtree(self.backup / "vaults/org/.exograph/authors")
        shutil.copytree(
            self.step_after / "vaults/org/.exograph/authors",
            self.backup / "vaults/org/.exograph/authors",
        )
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["authority_logs"]["write_logs"], "missing")
        self.assertEqual(report["counts"]["unlogged_stamped_lines"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_interrupted_hosted_uncommitted_write_complete_but_inconsistent(self):
        # All authority files landed after Scout's append, but the vault's .git is still
        # at the pre-append commit (hosted commit had not run yet).
        shutil.rmtree(self.backup)
        fixture.backup(self.step_after, self.backup)
        self.materialize_all_visible_vaults()
        for vault in ("org", "person/alice"):
            shutil.rmtree(self.backup / "vaults" / vault / ".git")
            shutil.copytree(
                self.step_before / "vaults" / vault / ".git",
                self.backup / "vaults" / vault / ".git",
            )
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "inconsistent")
        self.assertEqual(report["counts"]["uncommitted_hosted_vaults"], 2)
        # Completeness and consistency are reported separately: every file is present,
        # yet hosted git revisions are inconsistent with the working tree.
        self.assertEqual(report["completeness"], "complete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_interrupted_hosted_commit_index_lock_and_staged_changes(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.step_after, self.backup)
        shutil.rmtree(self.backup / "vaults/org/.git")
        shutil.copytree(
            self.step_before / "vaults/org/.git",
            self.backup / "vaults/org/.git",
        )
        fixture.git(self.backup / "vaults/org", "add", "-A")
        (self.backup / "vaults/org/.git/index.lock").write_bytes(b"")
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["file_copies"]["git_locks"], "incomplete")
        self.assertEqual(report["checks"]["revisions"]["git_integrity"], "inconsistent")
        self.assertEqual(report["counts"]["git_locks"], 1)
        self.assertEqual(report["counts"]["staged_git_vaults"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_partially_copied_author_ledger(self):
        authors_dir = self.backup / "vaults/org/.exograph/authors"
        records = sorted(authors_dir.glob("*.md"))
        self.assertGreaterEqual(len(records), 2)
        second = records[1]
        original_bytes = second.read_bytes()

        with self.subTest("missing_second_author_record"):
            second.unlink()
            try:
                report = self.run_preflight(1)
                self.assertEqual(report["checks"]["authority_logs"]["author_records"], "missing")
                self.assertEqual(report["counts"]["missing_authors"], 1)
                self.assertEqual(report["checks"]["authority_logs"]["write_logs"], "ok")
                self.assertEqual(report["completeness"], "incomplete")
                self.assertEqual(report["consistency"], "inconsistent")
            finally:
                second.write_bytes(original_bytes)

        with self.subTest("truncated_second_author_record"):
            second.write_bytes(original_bytes[:24])
            try:
                report = self.run_preflight(1)
                self.assertEqual(report["checks"]["authority_logs"]["author_records"], "incomplete")
                self.assertEqual(report["counts"]["rejected_authors"], 1)
                self.assertEqual(report["completeness"], "incomplete")
                self.assertEqual(report["consistency"], "inconsistent")
            finally:
                second.write_bytes(original_bytes)

    def test_orphan_private_read_line(self):
        fixture.log_file(self.backup, "org", self.hosted["second_shared"]["write_id"]).unlink()
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "inconsistent")
        self.assertGreaterEqual(report["counts"]["orphan_read_lines"], 1)
        self.assertEqual(report["counts"]["missing_committed_writes"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_mirror_revision_skew_absent_and_corrupt(self):
        with self.subTest("mirror_missing_pinned_commit"):
            self.materialize_all_visible_vaults()
            mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
            # Rebuild mirror containing only the commit before Scout's pinned commit.
            older = self.hosted["older_commit"]
            small = self.work / "older_mirror.git"
            fixture.git(self.work, "init", "--bare", "-q", str(small))
            fixture.git(mirror, "push", "-q", str(small), f"{older}:refs/heads/main")
            fixture.git(small, "symbolic-ref", "HEAD", "refs/heads/main")
            shutil.rmtree(mirror)
            shutil.copytree(small, mirror)
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["checks"]["rebuild"], "ok")
            self.assertEqual(report["checks"]["revisions"]["mirror_pins"], "inconsistent")
            self.assertEqual(report["counts"]["missing_mirror_pins"], 1)
            self.assertEqual(report["completeness"], "complete")
            self.assertEqual(report["consistency"], "inconsistent")

        with self.subTest("absent_mirror_is_unverifiable_for_pins"):
            shutil.rmtree(self.backup)
            fixture.backup(self.original, self.backup)
            shutil.rmtree(self.backup / "mirrors")
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["checks"]["rebuild"], "incomplete")
            self.assertEqual(report["checks"]["revisions"]["mirror_pins"], "unverifiable")
            self.assertEqual(report["counts"]["missing_mirror_pins"], 0)
            self.assertEqual(report["completeness"], "incomplete")
            self.assertEqual(report["consistency"], "unverifiable")

        with self.subTest("corrupt_mirror_object"):
            shutil.rmtree(self.backup)
            fixture.backup(self.original, self.backup)
            mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
            objects = mirror / "objects"
            packs = objects / "pack"
            if packs.exists():
                stash = self.work / "packs"
                packs.rename(stash)
                for pack in stash.glob("*.pack"):
                    subprocess.run(
                        ["git", "-C", mirror, "unpack-objects", "-q"],
                        input=pack.read_bytes(),
                        check=True,
                    )
            blob = fixture.git(mirror, "rev-parse", self.hosted["pin"] + ":timer.py")
            obj = objects / blob[:2] / blob[2:]
            obj.chmod(0o600)
            obj.write_bytes(obj.read_bytes()[:4])
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["checks"]["revisions"]["git_integrity"], "incomplete")
            self.assertGreaterEqual(report["counts"]["corrupt_git_repos"], 1)
            self.assertEqual(report["completeness"], "incomplete")
            self.assertEqual(report["consistency"], "inconsistent")

    def test_access_boundary_bob_does_not_observe_alice_vault(self):
        bob_capture = deepcopy(self.capture_template)
        bob_capture["vault_heads"] = {"org": self.capture_template["vault_heads"]["org"]}

        self.capture_data = bob_capture
        baseline = self.run_preflight(1, person="bob")
        self.assertEqual(baseline["capture_metadata"], "attested")
        self.assertEqual(
            baseline["checks"]["authority_logs"]["redacted_read_logs"], "unverifiable"
        )
        self.assertEqual(baseline["counts"]["missing_redacted_reads"], 0)
        self.assertEqual(baseline["counts"]["unverifiable_redacted_reads"], 1)

        # Corrupt Alice's vault (broken author, torn log, invalid note, outside symlink).
        alice_vault = self.backup / "vaults/person/alice"
        (alice_vault / "escaped").symlink_to(self.destination / "keep")
        (alice_vault / "bad.md").write_bytes(b"\xff\xfe\x00")
        for author in (alice_vault / ".exograph/authors").glob("*.md"):
            author.write_bytes(b"---\n")
        for log in (alice_vault / ".exograph/writes").rglob("*.jsonl"):
            log.write_bytes(b"{broken")
        self.assertEqual(self.run_preflight(1, person="bob"), baseline)

        # Delete Alice's vault entirely.
        shutil.rmtree(alice_vault)
        self.assertEqual(self.run_preflight(1, person="bob"), baseline)

        # Even if capture metadata mentions person/alice, Bob marks it unverifiable
        # without probing backup/vaults/person/alice.
        self.capture_data = deepcopy(self.capture_template)
        bob_with_alice_manifest = self.run_preflight(1, person="bob")
        self.assertEqual(bob_with_alice_manifest["capture_metadata"], "unverifiable")
        self.assertEqual(bob_with_alice_manifest["counts"]["capture_unverifiable"], 1)

    def test_oversized_note_is_unverifiable_not_missing(self):
        with self.subTest("oversized_source_note"):
            with (self.backup / "vaults/org/sources/recipe.md").open("ab") as f:
                f.truncate(8 * 1024 * 1024 + 1)
            fixture.commit(self.backup / "vaults/org")
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["checks"]["rebuild"], "unverifiable")
            self.assertEqual(report["counts"]["skipped_oversize"], 1)
            self.assertEqual(report["completeness"], "unverifiable")
            self.assertEqual(report["consistency"], "unverifiable")

        with self.subTest("oversized_logged_note_not_reported_missing"):
            shutil.rmtree(self.backup)
            fixture.backup(self.original, self.backup)
            with (self.backup / "vaults/org/timing.md").open("ab") as f:
                f.truncate(8 * 1024 * 1024 + 1)
            fixture.commit(self.backup / "vaults/org")
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["counts"]["missing_logged_notes"], 0)
            self.assertEqual(report["counts"]["unlanded_writes"], 0)
            self.assertEqual(report["checks"]["revisions"]["write_checksums"], "unverifiable")
            self.assertEqual(report["completeness"], "unverifiable")
            self.assertEqual(report["consistency"], "unverifiable")

    def test_missing_before_field_is_damaged_not_exit_2(self):
        log_path = fixture.log_file(self.backup, "org", self.hosted["second_shared"]["write_id"])
        lines = log_path.read_text().splitlines()
        obj = json.loads(lines[-1])
        del obj["before"]
        lines[-1] = json.dumps(obj)
        log_path.write_text("\n".join(lines) + "\n")
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["file_copies"]["log_framing"], "incomplete")
        self.assertEqual(report["checks"]["authority_logs"]["write_logs"], "incomplete")
        self.assertGreaterEqual(report["counts"]["damaged_log_lines"], 1)

    def test_empty_vaults_dir_without_vault_heads_not_ready(self):
        for child in list((self.backup / "vaults").iterdir()):
            shutil.rmtree(child)
        minimal_cap = deepcopy(self.capture_template)
        minimal_cap.pop("vault_heads", None)
        self.capture_data = minimal_cap
        report = self.run_preflight(1)
        self.assertEqual(report["capture_metadata"], "unverifiable")
        self.assertEqual(report["completeness"], "unverifiable")
        self.assertEqual(report["consistency"], "unverifiable")
        self.assertFalse(report["rehearsal_ready"])

    def test_executable_committed_file_stays_clean(self):
        helper = self.backup / "vaults/org/sources/helper.sh"
        helper.write_text("#!/bin/sh\necho ok\n")
        helper.chmod(0o755)
        fixture.commit(self.backup / "vaults/org")
        self.capture_data = make_capture(self.backup, mode="hosted", writer_stopped=True)
        report = self.run_preflight(0)
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "ok")
        self.assertEqual(report["counts"]["uncommitted_hosted_vaults"], 0)
        self.assertEqual(report["consistency"], "consistent")
        self.assertEqual(report["completeness"], "complete")

    def test_deleted_tracked_source_is_incomplete_and_inconsistent(self):
        (self.backup / "vaults/org/sources/recipe.md").unlink()
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["counts"]["missing_tracked_files"], 1)
        self.assertEqual(report["checks"]["revisions"]["git_integrity"], "incomplete")
        self.assertEqual(report["completeness"], "incomplete")
        self.assertEqual(report["consistency"], "inconsistent")

    def test_unreachable_mirror_pin_detected_separately_from_missing_object(self):
        mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
        # Move the mirror's tracked HEAD branch back to older_commit while leaving the
        # pinned commit intact as an unreachable object in the mirror ODB.
        head_ref = fixture.git(mirror, "symbolic-ref", "HEAD")
        fixture.git(mirror, "update-ref", head_ref, self.hosted["older_commit"])
        self.assertEqual(
            fixture.git(mirror, "cat-file", "-t", self.hosted["pin"]), "commit"
        )
        report = self.run_preflight(1, capture=False)
        self.assertEqual(report["checks"]["rebuild"], "ok")
        self.assertEqual(report["checks"]["revisions"]["mirror_pins"], "inconsistent")
        self.assertEqual(report["counts"]["missing_mirror_pins"], 0)
        self.assertEqual(report["counts"]["unreachable_mirror_pins"], 1)
        self.assertEqual(report["consistency"], "inconsistent")

    def test_redacted_read_corroboration_and_git_history(self):
        read_log = fixture.log_file(
            self.backup, "person/alice", self.hosted["second_shared"]["write_id"]
        )
        orig_log = read_log.read_text()

        with self.subTest("fabricated_nonexistent_note_path"):
            lines = orig_log.splitlines()
            obj = json.loads(lines[-1])
            obj["notes"] = [{"path": "ghost.md", "checksum": "sha256:" + "a" * 64, "at": 0}]
            lines[-1] = json.dumps(obj)
            read_log.write_text("\n".join(lines) + "\n")
            fixture.commit(self.backup / "vaults/person/alice")
            self.capture_data = make_capture(self.backup, mode="hosted", writer_stopped=True)
            report = self.run_preflight(1)
            self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "inconsistent")
            self.assertEqual(report["counts"]["uncorroborated_redacted_reads"], 1)
            self.assertEqual(report["consistency"], "inconsistent")

        with self.subTest("unknown_checksum_for_existing_note_is_unverifiable"):
            shutil.rmtree(self.backup)
            fixture.backup(self.original, self.backup)
            read_log = fixture.log_file(
                self.backup, "person/alice", self.hosted["second_shared"]["write_id"]
            )
            lines = read_log.read_text().splitlines()
            obj = json.loads(lines[-1])
            obj["notes"] = [{"path": "trial.md", "checksum": "sha256:" + "b" * 64, "at": 0}]
            lines[-1] = json.dumps(obj)
            read_log.write_text("\n".join(lines) + "\n")
            fixture.commit(self.backup / "vaults/person/alice")
            self.capture_data = make_capture(self.backup, mode="hosted", writer_stopped=True)
            report = self.run_preflight(1)
            self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "unverifiable")
            self.assertGreaterEqual(report["counts"]["unverifiable_redacted_reads"], 1)
            self.assertEqual(report["consistency"], "unverifiable")

        with self.subTest("legitimately_updated_note_corroborated_by_history"):
            shutil.rmtree(self.backup)
            fixture.backup(self.original, self.backup)
            # Legitimately append to Alice's private note after Scout read the earlier version.
            alice_token = issue_token(self.binary, self.backup, "--as", "person:alice")
            proc, addr = start_hosted_server(self.binary, self.backup)
            try:
                alice = HostedClient(addr, alice_token)
                alice.initialize()
                cur = alice.call("read", fixture.PRIVATE)
                alice.call(
                    "note_append",
                    dict(
                        fixture.PRIVATE,
                        expected_checksum=cur["loc"]["checksum"],
                        observations=[
                            {
                                "category": "fact",
                                "text": "Follow-up note after the earlier trial.",
                                "provenance": "stated",
                                "unsourced": "Personal follow-up",
                            }
                        ],
                    ),
                )
            finally:
                stop_hosted_server(proc)
            shutil.rmtree(self.backup / "index", ignore_errors=True)
            self.capture_data = make_capture(self.backup, mode="hosted", writer_stopped=True)
            report = self.run_preflight(0)
            self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "ok")
            self.assertEqual(report["consistency"], "consistent")

    def test_missing_unborn_vault(self):
        alice = self.backup / "vaults/person/alice"
        shutil.rmtree(alice)
        alice.mkdir()
        fixture.git(alice, "init", "-q")
        (alice / "draft.md").write_text("Pending trial.\n")
        # Empty org so no other check depends on Alice.
        org = self.backup / "vaults/org"
        shutil.rmtree(org)
        org.mkdir()
        fixture.git(org, "init", "-q")
        self.capture_data = make_capture(self.backup, mode="local")
        self.assertIsNone(self.capture_data["vault_heads"]["person/alice"])
        self.run_preflight(0)
        shutil.rmtree(alice)
        report = self.run_preflight()
        self.assertEqual(report["capture_metadata"], "mismatch")
        self.assertEqual(report["completeness"], "incomplete")

    def test_missing_staged_file_before_first_commit(self):
        org = self.backup / "vaults/org"
        shutil.rmtree(org)
        org.mkdir()
        fixture.git(org, "init", "-q")
        draft = org / "draft.md"
        draft.write_text("Pending draft.\n")
        fixture.git(org, "add", "draft.md")
        draft.unlink()
        self.capture_data = make_capture(self.backup, mode="local")
        report = self.run_preflight()
        self.assertEqual(report["counts"]["missing_tracked_files"], 1)
        self.assertEqual(report["completeness"], "incomplete")

    def test_sha256_vault_is_not_unborn(self):
        org = self.backup / "vaults/org"
        shutil.rmtree(org)
        org.mkdir()
        fixture.git(org, "init", "--object-format=sha256", "-q")
        (org / "welcome.md").write_text("# Welcome\n")
        fixture.commit(org)
        # Drop unrelated cross-vault log data.
        alice = self.backup / "vaults/person/alice"
        shutil.rmtree(alice)
        self.capture_data = make_capture(self.backup, mode="local", vaults=("org",))
        self.assertEqual(len(self.capture_data["vault_heads"]["org"]), 64)
        self.run_preflight(0)
        self.capture_data["vault_heads"]["org"] = None
        self.assertEqual(self.run_preflight()["capture_metadata"], "mismatch")

    def test_local_mode_overrides_hosted_capture(self):
        (self.backup / "vaults/org/untracked.md").write_text("Local draft.\n")
        report = self.run_preflight(mode="local")
        self.assertEqual(report["capture_metadata"], "mismatch")
        self.assertEqual(report["counts"]["uncommitted_hosted_vaults"], 0)
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "ok")

    def test_mixed_write_order(self):
        # Equal UTC seconds, different offsets. Legacy entries win ties.
        for key, stamp in (("first_shared", "2026-12-26T13:00:00+01:00"),
                           ("second_shared", "2026-12-26T12:00:00Z")):
            log = fixture.log_file(self.backup, "org", self.hosted[key]["write_id"])
            entry = json.loads(log.read_text())
            entry["time"] = stamp
            if key == "first_shared":
                del entry["order"]
            log.write_text(json.dumps(entry) + "\n")
        fixture.commit(self.backup / "vaults/org")
        self.capture_data = make_capture(self.backup)
        self.run_preflight(0)

    def test_partial_inventory_without_attestation(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.step_before, self.backup)
        self.capture_data = make_capture(self.backup)
        shutil.rmtree(self.backup / "vaults/person/alice")
        # No redacted read yet, so only the inventory can establish loss.
        self.assertEqual(self.run_preflight(capture=False)["completeness"], "unverifiable")
        self.assertEqual(self.run_preflight()["completeness"], "incomplete")
        # A trusted inventory can also establish that only org existed.
        del self.capture_data["vault_heads"]["person/alice"]
        self.run_preflight(0)

    def test_crash_then_successful_retry(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.local_original, self.backup)
        self.capture_data = make_capture(self.backup, mode="local")
        logs = self.backup / "vaults/org/.exograph/writes"
        log, = logs.glob("*/*.jsonl")
        landed = json.loads(log.read_text())
        retry = dict(landed, order=landed["order"] + 1)
        # The first process crashed before copying the redacted read or note.
        # Only the retry has a private read line and the final checksum.
        for identical in (False, True):
            with self.subTest(identical=identical):
                first = dict(landed, session="abcdabcdabcd", id="abcdabcdabcd.1")
                if not identical:
                    first.update(after="sha256:" + "f" * 64, lines=["Earlier attempt"])
                log.with_name("abcdabcdabcd.jsonl").write_text(json.dumps(first) + "\n")
                log.write_text(json.dumps(retry) + "\n")
                report = self.run_preflight(0)
                self.assertEqual(report["counts"]["abandoned_retries"], 1)
                self.assertEqual(report["counts"]["missing_redacted_reads"], 0)

    def test_visible_served_note_skew(self):
        path = fixture.log_file(self.backup, "org", self.hosted["first_shared"]["write_id"])
        entry = json.loads(path.read_text())
        note, = entry["served"]["notes"]
        self.assertEqual(note["path"], fixture.SOURCE["note"])
        note["checksum"] = "sha256:" + "f" * 64
        path.write_text(json.dumps(entry) + "\n")
        fixture.commit(self.backup / "vaults/org")
        self.capture_data = make_capture(self.backup)
        report = self.run_preflight()
        self.assertEqual(report["checks"]["revisions"]["served_notes"], "unverifiable")
        self.assertEqual(report["counts"]["unverifiable_served_notes"], 1)
        self.assertFalse(report["rehearsal_ready"])

    def test_merged_vault_can_repeat_order_but_not_write_id(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.local_original, self.backup)
        self.capture_data = make_capture(self.backup, mode="local")
        org = self.backup / "vaults/org"
        first, = (org / ".exograph/writes").glob("*/*.jsonl")
        original = json.loads(first.read_text())
        receipt = fixture.call(self.binary, self.backup, "note_append", dict(
            vault="org", note="parallel.md", title="Parallel", verbosity="detailed",
            observations=[dict(category="fact", text="Another trial.", provenance="stated",
                               unsourced="Personal observation")]))
        other = fixture.log_file(self.backup, "org", receipt["write_id"])
        entry = dict(json.loads(other.read_text()), order=original["order"])
        other.write_text(json.dumps(entry) + "\n")
        self.run_preflight(0)
        other.write_text(json.dumps(entry) + "\n" + json.dumps(entry) + "\n")
        self.assertEqual(self.run_preflight()["counts"]["order_anomalies"], 1)

    def test_legacy_session_numbers_are_numeric(self):
        # Preserve the original write IDs and trailers from one hosted session.
        token = issue_token(self.binary, self.backup, "--as", "person:alice")
        proc, addr = start_hosted_server(self.binary, self.backup)
        try:
            client = HostedClient(addr, token)
            client.initialize()
            args = dict(vault="org", note="legacy.md", title="Legacy", verbosity="detailed")
            for n in range(10):
                result = client.call("note_append", dict(args, observations=[dict(
                    category="fact", text=f"Trial number {n}.", provenance="stated",
                    unsourced="Personal observation",
                )]))
                args.pop("title", None)
                args["expected_checksum"] = result["checksum"]
        finally:
            stop_hosted_server(proc)
        log = fixture.log_file(self.backup, "org", result["write_id"])
        entries = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(entries), 10)
        for entry in entries:
            del entry["order"]
            entry["time"] = "2026-12-26T12:00:00Z"
        log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
        fixture.commit(self.backup / "vaults/org")
        self.capture_data = make_capture(self.backup)
        self.run_preflight(0)

    def test_duplicate_capture_fields(self):
        for key in ("writer_stopped", "org", next(iter(self.capture_data["mirror_heads"][fixture.REPO]))):
            with self.subTest(key):
                field = json.dumps(key) + ":"
                self.capture_path.write_text(json.dumps(self.capture_data).replace(
                    field, field + " false, " + field, 1
                ))
                self.run_preflight(2, capture=self.capture_path)

    def test_index_flags_cannot_hide_incomplete_copy(self):
        org = self.backup / "vaults/org"
        helper = org / "sources/helper.sh"
        helper.write_text("echo complete\n")
        fixture.commit(org)
        self.capture_data = make_capture(self.backup)
        fixture.git(org, "update-index", "--skip-worktree", "sources/helper.sh")
        helper.unlink()
        self.assertFalse(fixture.git(org, "status", "--porcelain"))
        report = self.run_preflight()
        self.assertEqual(report["counts"]["missing_tracked_files"], 1)
        self.assertEqual(report["completeness"], "incomplete")
        helper.write_text("echo")
        self.assertEqual(self.run_preflight()["consistency"], "inconsistent")

    def test_missing_hosted_trailer(self):
        org = self.backup / "vaults/org"
        fixture.git(org, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "commit", "--amend", "-qm", "Ordinary snapshot")
        self.capture_data = make_capture(self.backup)
        report = self.run_preflight()
        self.assertEqual(report["counts"]["uncommitted_hosted_vaults"], 0)
        self.assertGreater(report["counts"]["missing_write_trailers"], 0)
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "inconsistent")
        self.assertEqual(report["completeness"], "complete")

    def test_malformed_committed_entry(self):
        path = fixture.log_file(self.backup, "org", self.hosted["second_shared"]["write_id"])
        original = json.loads(path.read_text())
        for fields in (dict(time="partial"), dict(v=True),
                       dict(served=dict(original["served"], notes=[{}]))):
            with self.subTest(fields=fields.keys()):
                path.write_text(json.dumps(dict(original, **fields)) + "\n")
                fixture.commit(self.backup / "vaults/org")
                self.capture_data = make_capture(self.backup)
                report = self.run_preflight()
                self.assertEqual(report["counts"]["damaged_log_lines"], 1)
                self.assertEqual(report["completeness"], "incomplete")

    def test_unavailable_pin_inspection(self):
        report = self.with_git_failure('"cat-file" in sys.argv')
        self.assertEqual(report["checks"]["revisions"]["mirror_pins"], "unverifiable")
        self.assertEqual(report["counts"]["missing_mirror_pins"], 0)
        self.assertEqual(report["consistency"], "unverifiable")

    def change_read(self, **fields):
        path = fixture.log_file(self.backup, "person/alice", self.hosted["second_shared"]["write_id"])
        lines = path.read_text().splitlines()
        lines[-1] = json.dumps(dict(json.loads(lines[-1]), **fields))
        path.write_text("\n".join(lines) + "\n")
        fixture.commit(self.backup / "vaults/person/alice")
        self.capture_data = make_capture(self.backup)

    def test_orphan_cannot_mask_missing_read(self):
        self.change_read(write="abcdef123456.1")
        report = self.run_preflight()
        self.assertEqual(report["counts"]["orphan_read_lines"], 1)
        self.assertEqual(report["counts"]["missing_redacted_reads"], 1)
        self.assertEqual(report["completeness"], "incomplete")

    def test_non_note_cannot_corroborate_private_read(self):
        for name in ("helper.sh", ".exograph/internal.md", "sources/.hidden/trial.md"):
            with self.subTest(name):
                path = self.backup / "vaults/person/alice" / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("Private data.\n")
                self.change_read(notes=[dict(at=0, path=name, checksum=sha256_file(path))])
                self.assertEqual(self.run_preflight()["counts"]["damaged_log_lines"], 1)

    def test_unknown_writer_reach(self):
        wrapper = self.work / "exograph"
        wrapper.write_text(f"""#!/usr/bin/python3
import os, sys
if "agent:scout" in sys.argv and "status" in sys.argv:
    print('{{"error": {{}}}}')
    sys.exit(1)
os.execv({str(self.binary)!r}, [{str(self.binary)!r}, *sys.argv[1:]])
""")
        wrapper.chmod(0o700)
        report = self.run_preflight(binary=wrapper)
        self.assertEqual(report["counts"]["unverifiable_redacted_reads"], 1)
        self.assertEqual(report["checks"]["authority_logs"]["redacted_read_logs"], "unverifiable")

    def test_read_only_in_git_history(self):
        alice = self.backup / "vaults/person/alice"
        name = "sources/past.md"
        source = alice / name
        source.parent.mkdir()
        source.write_text("Historical trial.\n")
        self.change_read(notes=[dict(at=0, path=name, checksum=sha256_file(source))])
        source.unlink()
        fixture.commit(alice)
        self.capture_data = make_capture(self.backup)
        self.run_preflight(0)
        report = self.with_git_failure('"cat-file" in sys.argv and "blob" in sys.argv')
        self.assertEqual(report["counts"]["uncorroborated_redacted_reads"], 0)
        self.assertEqual(report["counts"]["unverifiable_redacted_reads"], 1)
        self.assertEqual(report["consistency"], "unverifiable")

    def test_git_config_escape_rejected_before_running_git(self):
        sentinel = self.destination / "external.gitconfig"
        sentinel.write_text("[core]\n\tbare = false\n")
        for name, extra in [
            ("include_path", f"[include]\n\tpath = {sentinel}\n"),
            ("include_if", f'[includeIf "gitdir:/"]\n\tpath = {sentinel}\n'),
            ("filter_clean", '[filter "evil"]\n\tclean = /bin/true\n'),
            ("core_worktree", f"[core]\n\tworktree = {self.destination}\n"),
        ]:
            with self.subTest(name):
                cfg = self.backup / "vaults/org/.git/config"
                orig = cfg.read_bytes()
                cfg.write_bytes(orig + extra.encode("utf-8"))
                try:
                    self.run_preflight(2, capture=False)
                finally:
                    cfg.write_bytes(orig)

    def with_git_failure(self, condition):
        real_git = shutil.which("git")
        fake_dir = self.work / "fakebin"
        fake_dir.mkdir()
        fake_git = fake_dir / "git"
        fake_git.write_text(
            f"""#!/usr/bin/python3
import os, sys
if {condition}:
    sys.exit(1)
os.execv({real_git!r}, [{real_git!r}, *sys.argv[1:]])
"""
        )
        fake_git.chmod(0o700)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{fake_dir}:{old_path}"
        try:
            report = self.run_preflight(1)
        finally:
            os.environ["PATH"] = old_path
        return report

    def test_git_log_failure_is_unverifiable_not_ok(self):
        report = self.with_git_failure('"log" in sys.argv[1:]')
        self.assertGreaterEqual(report["counts"]["git_inspection_errors"], 1)
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "unverifiable")
        self.assertEqual(report["checks"]["revisions"]["git_integrity"], "unverifiable")
        self.assertEqual(report["consistency"], "unverifiable")
        self.assertFalse(report["rehearsal_ready"])

    def test_note_encoding_and_unclosed_frontmatter(self):
        with self.subTest("unclosed_frontmatter"):
            note = self.backup / "vaults/org/partial.md"
            note.write_text("---\ntitle: Partial\n")
            try:
                report = self.run_preflight(1, capture=False)
                self.assertEqual(report["checks"]["file_copies"]["note_encoding"], "incomplete")
                self.assertEqual(report["counts"]["unclosed_frontmatter"], 1)
                self.assertEqual(report["completeness"], "incomplete")
                self.assertEqual(report["consistency"], "inconsistent")
            finally:
                note.unlink()

        with self.subTest("invalid_utf8"):
            note = self.backup / "vaults/org/broken.md"
            note.write_bytes(b"# Broken\n\xff\xfe")
            try:
                report = self.run_preflight(1, capture=False)
                self.assertEqual(report["checks"]["file_copies"]["note_encoding"], "incomplete")
                self.assertEqual(report["counts"]["invalid_utf8_notes"], 1)
                self.assertEqual(report["completeness"], "incomplete")
                self.assertEqual(report["consistency"], "inconsistent")
            finally:
                note.unlink()

    def test_missing_logged_note_and_missing_vaults_dir(self):
        with self.subTest("missing_logged_note"):
            (self.backup / "vaults/org/timing.md").unlink()
            report = self.run_preflight(1, capture=False)
            self.assertEqual(report["counts"]["missing_logged_notes"], 1)
            self.assertGreaterEqual(report["counts"]["unlanded_writes"], 1)
            self.assertEqual(report["checks"]["revisions"]["write_checksums"], "inconsistent")
            self.assertEqual(report["completeness"], "incomplete")
            self.assertEqual(report["consistency"], "inconsistent")

        with self.subTest("missing_vaults_dir_not_consistent_even_with_minimal_capture"):
            shutil.rmtree(self.backup / "vaults")
            minimal_cap = deepcopy(self.capture_template)
            minimal_cap.pop("vault_heads", None)
            self.capture_data = minimal_cap
            report = self.run_preflight(1)
            self.assertEqual(report["completeness"], "incomplete")
            self.assertEqual(report["consistency"], "unverifiable")
            self.assertFalse(report["rehearsal_ready"])

    def test_local_stopped_backup_with_untracked_note(self):
        shutil.rmtree(self.backup)
        fixture.backup(self.local_original, self.backup)
        self.capture_data = make_capture(self.backup, mode="local", writer_stopped=True)
        report = self.run_preflight(0)
        self.assertEqual(report["consistency"], "consistent")
        self.assertEqual(report["completeness"], "complete")
        self.assertEqual(report["capture_metadata"], "attested")
        self.assertEqual(report["checks"]["revisions"]["hosted_commits"], "ok")

        self.materialize_all_visible_vaults()
        unattested = self.run_preflight(1, capture=False)
        self.assertEqual(unattested["capture_metadata"], "absent")
        self.assertEqual(unattested["completeness"], "complete")
        self.assertEqual(unattested["consistency"], "unverifiable")

    def test_unsafe_paths_and_bad_inputs(self):
        alias = self.work / "alias"
        alias.symlink_to(self.backup)
        self.run_preflight(2, backup=alias)
        self.run_preflight(2, backup=self.backup / "../backup")

        inside_bin = self.backup / "exograph"
        shutil.copy(self.binary, inside_bin)
        try:
            self.run_preflight(2, binary=inside_bin)
        finally:
            inside_bin.unlink()

        inside_cap = self.backup / "capture.json"
        inside_cap.write_text(json.dumps(self.capture_data))
        try:
            self.run_preflight(2, capture=inside_cap)
        finally:
            inside_cap.unlink()

        # Timestamp-only capture metadata (missing writer_stopped) is rejected.
        bad_cap = self.work / "ts_only.json"
        bad_cap.write_text(json.dumps({"captured_at": "2026-12-26T12:00:00Z"}))
        self.run_preflight(2, capture=bad_cap)

        # Unknown field in capture metadata is rejected.
        extra_cap = deepcopy(self.capture_template)
        extra_cap["unexpected"] = True
        self.capture_data = extra_cap
        self.run_preflight(2)
        self.capture_data = deepcopy(self.capture_template)

        # Symlinked index is refused without following.
        (self.backup / "index").symlink_to(self.destination)
        try:
            self.run_preflight(2, capture=False)
        finally:
            (self.backup / "index").unlink()

        # Symlinks, hardlinks, git redirections and FIFOs inside a visible vault are refused.
        org = self.backup / "vaults/org"
        outside = self.destination / "keep"
        for name, make in [
            ("escaped", lambda p: p.symlink_to(outside)),
            ("hardlink", lambda p: p.hardlink_to(outside)),
            (".git/objects/info/alternates", lambda p: p.write_text(str(outside))),
            (".git/commondir", lambda p: p.write_text(str(outside))),
            ("pipe", os.mkfifo),
        ]:
            with self.subTest(name):
                path = org / name
                path.parent.mkdir(exist_ok=True)
                make(path)
                try:
                    self.run_preflight(2, capture=False)
                finally:
                    path.unlink()

        # Bad config never leaks details.
        cfg = self.backup / "exograph.toml"
        orig_cfg = cfg.read_bytes()
        cfg.write_text('schema = "synthetic"')
        try:
            self.run_preflight(2, capture=False)
        finally:
            cfg.write_bytes(orig_cfg)

    def test_interruption_and_cleanup(self):
        marker = self.work / "ready"
        wrapper = self.work / "probe"
        wrapper.write_text(
            f"""#!/usr/bin/python3
import json, os, sys, time
from pathlib import Path
if sys.argv[1] == "call":
    print(json.dumps({{
        "server": {{"chain": ["person:alice"], "identity_trust": "local", "vaults": ["org"]}},
        "vault": {{"rejected_authors": 0, "skipped": {{"oversize": 0, "unreadable": 0}}}},
    }}))
    sys.exit(0)
assert sys.argv[1:3] == ["sync", "--root"] and sys.argv[4:] == ["--no-fetch"]
root = Path(sys.argv[3])
assert not set(os.environ) & {{"EXOGRAPH_TOKEN", "SSH_AUTH_SOCK", "GIT_DIR"}}
print("synthetic", file=sys.stderr, flush=True)
marker = Path({str(marker)!r})
pending = marker.with_suffix(".tmp")
pending.write_text(str(root.parent))
pending.rename(marker)
time.sleep(90)
"""
        )
        wrapper.chmod(0o700)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig):
                marker.unlink(missing_ok=True)
                with self.start(binary=wrapper, capture=False) as proc:
                    for _ in range(1500):
                        if marker.exists() or proc.poll() is not None:
                            break
                        time.sleep(0.02)
                    self.assertTrue(marker.exists())
                    proc.send_signal(sig)
                    out, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 130)
                self.assertNotIn(b"synthetic", out + err)
                self.assertFalse(Path(marker.read_text()).exists())

    def test_interrupt_during_cleanup(self):
        probe = self.work / "cleanup.py"
        marker = self.work / "cleanup"
        probe.write_text(
            f"""
import os, runpy, signal, sys
from pathlib import Path
def on_remove(event, args):
    if event == "shutil.rmtree":
        Path({str(marker)!r}).write_text(str(args[0]))
        os.kill(os.getpid(), signal.SIGTERM)
sys.addaudithook(on_remove)
runpy.run_path({str(HERE / 'preflight.py')!r}, run_name="__main__")
"""
        )
        self.run_preflight(0, script=probe)
        self.assertFalse(Path(marker.read_text()).exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(
            HOME=home, XDG_CONFIG_HOME=home, PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1"
        )
        PreflightTest.seed(args.binary.resolve(strict=True), Path(home))
        unittest.main(argv=[sys.argv[0], *remaining])
