#!/usr/bin/env python3
"""Local tests and disposable-home installed-release smoke tests for check_clients.py.

Run from the repository root:
    python3 scripts/client-versions/check_clients_test.py
    EXOGRAPH_SMOKE_BIN=/path/to/exograph python3 scripts/client-versions/check_clients_test.py --require-real-binary
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import pathlib
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import check_clients  # noqa: E402
import configs  # noqa: E402
import diagnose  # noqa: E402

REQUIRE_REAL_BINARY = False


def make_fake_exograph(path: pathlib.Path, version: str) -> pathlib.Path:
    """Create a small executable script that prints `exograph <version>` on --version."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"#!/bin/sh\n"
        f"if [ \"${{1:-}}\" = \"--version\" ]; then\n"
        f"  printf 'exograph {version}\\n'\n"
        f"  exit 0\n"
        f"fi\n"
        f"exec sleep 60\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def make_root(root_dir: pathlib.Path, *, org: str = "acme", schema: int = 2) -> pathlib.Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    (root_dir / "exograph.toml").write_text(
        f'schema = {schema}\norganisation = "{org}"\n\n[people.alex]\n\n'
        '[agents.claude-code]\nowner = "person:alex"\n'
        '[agents.claude-desktop]\nowner = "person:alex"\n'
        '[agents.cursor]\nowner = "person:alex"\n'
        '[agents.codex]\nowner = "person:alex"\n',
        encoding="utf-8",
    )
    return root_dir


def unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def detect_install_target() -> str:
    sys_name = platform.system()
    machine = platform.machine().lower()
    if sys_name == "Darwin":
        return "aarch64-apple-darwin" if machine in ("arm64", "aarch64") else "x86_64-apple-darwin"
    if sys_name == "Linux":
        return (
            "aarch64-unknown-linux-musl"
            if machine in ("arm64", "aarch64")
            else "x86_64-unknown-linux-musl"
        )
    raise RuntimeError(f"unsupported test OS: {sys_name} {machine}")


def build_release_archive(
    releases_dir: pathlib.Path, version: str, binary_src: pathlib.Path, target: str
) -> pathlib.Path:
    """Create `<releases_dir>/download/v<ver>/exograph-v<ver>-<target>.tar.gz` + SHA256SUMS."""
    tag = version if version.startswith("v") else f"v{version}"
    stem = f"exograph-{tag}-{target}"
    out_dir = releases_dir / "download" / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / f"{stem}.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(binary_src.resolve(), arcname=f"{stem}/exograph")
    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    (out_dir / "SHA256SUMS").write_text(f"{digest}  {stem}.tar.gz\n", encoding="utf-8")
    return tar_path


class MockExographServer:
    """Localhost HTTP server simulating MCP /mcp (SSE) and UI /api/session + /api/status."""

    def __init__(
        self,
        *,
        version: str,
        token: str,
        serve_mcp: bool = True,
        serve_ui: bool = True,
        principal: str = "acme",
        sse: bool = True,
    ) -> None:
        self.version = version
        self.token = token
        self.serve_mcp = serve_mcp
        self.serve_ui = serve_ui
        self.principal = principal
        self.sse = sse
        self.deleted_sessions: list[str] = []
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def __enter__(self) -> MockExographServer:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _check_auth(self) -> bool:
                auth = self.headers.get("Authorization")
                if auth != f"Bearer {parent.token}":
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"code":"refused","message":"unauthorized"}}')
                    return False
                return True

            def do_GET(self) -> None:
                if self.path == "/api/session":
                    if not parent.serve_ui:
                        self.send_response(404)
                        self.end_headers()
                        return
                    if not self._check_auth():
                        return
                    body = json.dumps(
                        {
                            "api": 1,
                            "mode": "local",
                            "server": {"name": "exograph", "version": parent.version},
                            "caller": {
                                "actor": "person:alex",
                                "chain": ["person:alex"],
                                "identity_trust": "local",
                            },
                            "vaults": {"read": ["person/alex"], "write": ["person/alex"]},
                            "tools": ["status"],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_DELETE(self) -> None:
                if self.path == "/mcp" and parent.serve_mcp:
                    if not self._check_auth():
                        return
                    sid = self.headers.get("Mcp-Session-Id")
                    if sid:
                        parent.deleted_sessions.append(sid)
                    self.send_response(202)
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b""
                if self.path == "/api/status":
                    if not parent.serve_ui:
                        self.send_response(404)
                        self.end_headers()
                        return
                    if not self._check_auth():
                        return
                    body = json.dumps(
                        {
                            "server": {
                                "version": parent.version,
                                "schema": 1,
                                "role": "indexer",
                                "principal": parent.principal,
                                "identity_trust": "local",
                                "chain": ["person:alex"],
                            },
                            "totals": {"repos": 0, "behind": 0, "max_lag_seconds": 0},
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/mcp" and parent.serve_mcp:
                    if not self._check_auth():
                        return
                    msg = json.loads(raw.decode("utf-8"))
                    method = msg.get("method")
                    if method == "notifications/initialized":
                        self.send_response(202)
                        self.end_headers()
                        return
                    if method == "initialize":
                        resp_obj = {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": {
                                "protocolVersion": "2025-11-25",
                                "capabilities": {"tools": {}},
                                "serverInfo": {"name": "exograph", "version": parent.version},
                            },
                        }
                        self._send_mcp(resp_obj, session_id="sess-test-1")
                        return
                    if method == "tools/call":
                        status_payload = {
                            "server": {
                                "version": parent.version,
                                "schema": 1,
                                "role": "indexer",
                                "principal": parent.principal,
                                "identity_trust": "credential",
                                "chain": ["person:alex"],
                            },
                            "totals": {"repos": 0, "behind": 0, "max_lag_seconds": 0},
                        }
                        resp_obj = {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": {
                                "content": [
                                    {"type": "text", "text": json.dumps(status_payload)}
                                ],
                                "structuredContent": status_payload,
                                "isError": False,
                            },
                        }
                        self._send_mcp(resp_obj)
                        return
                self.send_response(404)
                self.end_headers()

            def _send_mcp(self, obj: dict[str, Any], session_id: str | None = None) -> None:
                self.send_response(200)
                if session_id:
                    self.send_header("Mcp-Session-Id", session_id)
                if parent.sse:
                    payload = f"event: message\ndata: {json.dumps(obj)}\n\n".encode("utf-8")
                    self.send_header("Content-Type", "text/event-stream")
                else:
                    payload = json.dumps(obj).encode("utf-8")
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


def run_cli(args: list[str], extra_env: dict[str, str] | None = None) -> tuple[int, str, dict[str, Any] | None]:
    saved: dict[str, str | None] = {}
    if extra_env:
        for k, v in extra_env.items():
            saved[k] = os.environ.get(k)
            os.environ[k] = v
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            code = check_clients.main(args)
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
    text = buf.getvalue()
    parsed = json.loads(text) if "--json" in args and text.strip() else None
    return code, text, parsed


def write_all_client_configs(
    home: pathlib.Path, binary: pathlib.Path, root: pathlib.Path, *, os_name: str = "linux"
) -> None:
    cmd = str(binary)
    base_args = ["serve", "--root", str(root)]
    # Claude Code
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "exograph": {
                        "command": cmd,
                        "args": base_args + ["--as", "agent:claude-code", "--for", "person:alex"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    # Claude Desktop
    cd_path = configs.default_config_path("claude-desktop", home=home, os_name=os_name)
    cd_path.parent.mkdir(parents=True, exist_ok=True)
    cd_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "exograph": {
                        "command": cmd,
                        "args": base_args + ["--as", "agent:claude-desktop", "--for", "person:alex"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    # Cursor
    cur_path = configs.default_config_path("cursor", home=home, os_name=os_name)
    cur_path.parent.mkdir(parents=True, exist_ok=True)
    cur_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "exograph": {
                        "command": cmd,
                        "args": base_args + ["--as", "agent:cursor", "--for", "person:alex"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    # Codex
    codex_path = configs.default_config_path("codex", home=home, os_name=os_name)
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    codex_args = json.dumps(base_args + ["--as", "agent:codex", "--for", "person:alex"])
    codex_path.write_text(
        f'[mcp_servers.exograph]\ncommand = {json.dumps(cmd)}\nargs = {codex_args}\n',
        encoding="utf-8",
    )


def find_real_exograph_binary() -> pathlib.Path | None:
    override = os.environ.get("EXOGRAPH_SMOKE_BIN")
    if override:
        p = pathlib.Path(override)
        return p if p.is_file() and os.access(p, os.X_OK) else None
    candidates = [
        REPO_ROOT / "rattle" / "rust" / "target" / "release" / "exograph",
        REPO_ROOT / "rattle" / "rust" / "target" / "debug" / "exograph",
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    on_path = shutil.which("exograph")
    if on_path:
        return pathlib.Path(on_path)
    return None


class ClientVersionsTest(unittest.TestCase):
    def test_fresh_cli_cannot_establish_running_stdio_version_and_includes_manual_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            write_all_client_configs(home, binary, root)

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(binary.parent),
                    "--json",
                ]
            )
            assert report is not None
            # Exit 3: no mismatch on disk, but configured stdio clients are unobservable live
            self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE)
            self.assertEqual(set(report["targets"].keys()), set(configs.ALL_TARGETS))
            self.assertEqual(report["installed"]["version"], "0.2.0")
            for client in configs.CLIENTS:
                t = report["targets"][client]
                self.assertEqual(t["transport"], "stdio")
                self.assertEqual(t["configured_binary_version"], "0.2.0")
                self.assertIsNone(t["observed_live_version"])
                self.assertIn("unobservable_instance", t["flags"])
                self.assertTrue(t["manual_fallback"])
                self.assertTrue(t["root_identity"].startswith("root:"))
                self.assertTrue(t["root"]["matches_intended"])

    def test_new_executable_with_old_http_ui_and_captured_stdio_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            write_all_client_configs(home, binary, root)

            old_status = pathlib.Path(tmp) / "old-claude-status.json"
            old_status.write_text(
                json.dumps(
                    {
                        "server": {
                            "version": "0.1.0",
                            "schema": 1,
                            "role": "indexer",
                            "principal": "acme",
                            "chain": ["person:alex", "agent:claude-code"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            with MockExographServer(version="0.1.0", token="tok-old-srv") as srv:
                code, _, report = run_cli(
                    [
                        "--intended-release",
                        "0.2.0",
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--os",
                        "linux",
                        "--path",
                        str(binary.parent),
                        "--http-url",
                        f"http://127.0.0.1:{srv.port}/mcp",
                        "--http-token-env",
                        "TEST_HTTP_TOK",
                        "--ui-url",
                        f"http://127.0.0.1:{srv.port}",
                        "--ui-token-env",
                        "TEST_UI_TOK",
                        "--live-status",
                        f"claude-code={old_status}",
                        "--json",
                    ],
                    extra_env={"TEST_HTTP_TOK": "tok-old-srv", "TEST_UI_TOK": "tok-old-srv"},
                )
                assert report is not None
                self.assertEqual(code, diagnose.EXIT_PROBLEM)
                self.assertEqual(srv.deleted_sessions, ["sess-test-1"])

                for target_name in ("claude-code", "http", "ui"):
                    t = report["targets"][target_name]
                    self.assertEqual(t["installed_version"], "0.2.0")
                    self.assertEqual(t["observed_live_version"], "0.1.0")
                    self.assertIn("version_mismatch", t["flags"])
                    self.assertIn("stale_process", t["flags"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux /proc/<pid>/exe stale inode check")
    def test_new_executable_replaces_running_binary_detected_via_explicit_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            bin_path = home / ".local" / "bin" / "exograph"
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            # Copy a real ELF binary (sleep) as the old executable so /proc/<pid>/exe points to it
            sleep_bin = shutil.which("sleep")
            assert sleep_bin is not None
            shutil.copy2(sleep_bin, bin_path)
            bin_path.chmod(0o755)
            write_all_client_configs(home, bin_path, root)

            proc = subprocess.Popen(
                [str(bin_path), "30"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                # Atomically replace the binary on disk (same cp + mv -f pattern as install.sh)
                new_tmp = bin_path.parent / ".exograph.new"
                make_fake_exograph(new_tmp, "0.2.0")
                os.replace(new_tmp, bin_path)

                code, _, report = run_cli(
                    [
                        "--intended-release",
                        "0.2.0",
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--os",
                        "linux",
                        "--path",
                        str(bin_path.parent),
                        "--pid",
                        f"claude-code={proc.pid}",
                        "--json",
                    ]
                )
                assert report is not None
                self.assertEqual(code, diagnose.EXIT_PROBLEM)
                cc = report["targets"]["claude-code"]
                self.assertEqual(cc["configured_binary_version"], "0.2.0")
                # Must NOT falsely report 0.2.0 as live!
                self.assertIsNone(cc["observed_live_version"])
                self.assertTrue(cc["process"]["exe_deleted"])
                self.assertIn("stale_process", cc["flags"])
                self.assertIn("unobservable_instance", cc["flags"])
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def test_source_build_flagged_even_when_version_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            src_bin = make_fake_exograph(
                pathlib.Path(tmp) / "checkout" / "rattle" / "rust" / "target" / "release" / "exograph",
                "0.2.0",
            )
            write_all_client_configs(home, src_bin, root)

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--binary",
                    str(src_bin),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(src_bin.parent),
                    "--json",
                ]
            )
            assert report is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertEqual(report["installed"]["binary_origin"], "source_build")
            self.assertIn("source_build", report["installed"]["flags"])
            for client in configs.CLIENTS:
                self.assertIn("source_build", report["targets"][client]["flags"])
                self.assertEqual(
                    report["targets"][client]["configured_binary"]["binary_origin"],
                    "source_build",
                )

    def test_missing_client_disabled_server_and_darwin_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            # Claude Code config exists without exograph entry -> not_configured
            (home / ".claude.json").write_text('{"mcpServers": {}}', encoding="utf-8")
            # Claude Desktop (macOS path) absent -> client_missing
            # Cursor absent -> client_missing
            # Codex configured but disabled -> server_disabled
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                f'[mcp_servers.exograph]\nenabled = false\ncommand = "{binary}"\n'
                f'args = ["serve", "--root", "{root}"]\n',
                encoding="utf-8",
            )

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--home",
                    str(home),
                    "--os",
                    "darwin",
                    "--path",
                    str(binary.parent),
                    "--expect-client",
                    "cursor",
                    "--json",
                ]
            )
            assert report is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertEqual(report["targets"]["claude-code"]["state"], "not_configured")
            self.assertEqual(report["targets"]["claude-desktop"]["state"], "client_missing")
            self.assertIn(
                "Library/Application Support/Claude/claude_desktop_config.json",
                report["targets"]["claude-desktop"]["config_path"],
            )
            self.assertEqual(report["targets"]["cursor"]["state"], "client_missing")
            self.assertIn("expected_client_missing", report["targets"]["cursor"]["flags"])
            self.assertEqual(report["targets"]["codex"]["state"], "configured")
            self.assertIn("server_disabled", report["targets"]["codex"]["flags"])

    def test_wrong_root_symlink_parity_and_relative_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            # Two distinct roots with the EXACT SAME organisation name
            intended = make_root(home / "exograph", org="same-org")
            legacy = make_root(home / "exograph-legacy", org="same-org")
            symlink_to_intended = home / "exograph-link"
            symlink_to_intended.symlink_to(intended)

            # Claude Code points at symlink to intended -> MUST MATCH opaque root ID
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(binary),
                                "args": ["serve", "--root", str(symlink_to_intended)],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            # Cursor points at separate legacy root -> root_mismatch!
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(binary),
                                "args": ["serve", "--root", str(legacy)],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            # Codex uses relative --root -> relative_root_path!
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                f'[mcp_servers.exograph]\ncommand = "{binary}"\nargs = ["serve", "--root", "./memory"]\n',
                encoding="utf-8",
            )

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(intended),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(binary.parent),
                    "--json",
                ]
            )
            assert report is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            intended_id = report["intended_root_identity"]
            self.assertTrue(intended_id.startswith("root:"))
            # Symlink matches intended root
            self.assertEqual(report["targets"]["claude-code"]["root_identity"], intended_id)
            self.assertTrue(report["targets"]["claude-code"]["root"]["matches_intended"])
            self.assertNotIn("root_mismatch", report["targets"]["claude-code"]["flags"])
            # Legacy root differs even though org name is identical
            self.assertNotEqual(report["targets"]["cursor"]["root_identity"], intended_id)
            self.assertFalse(report["targets"]["cursor"]["root"]["matches_intended"])
            self.assertIn("root_mismatch", report["targets"]["cursor"]["flags"])
            # Relative root flagged
            self.assertIsNone(report["targets"]["codex"]["root_identity"])
            self.assertIn("relative_root_path", report["targets"]["codex"]["flags"])

    def test_inaccessible_remote_and_unauthorized_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            closed_port = unused_loopback_port()

            # Codex points at an unreachable remote URL
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                f'[mcp_servers.exograph]\nurl = "http://127.0.0.1:{closed_port}/mcp"\n'
                'bearer_token_env_var = "MISSING_REMOTE_TOKEN"\n',
                encoding="utf-8",
            )

            with MockExographServer(version="0.2.0", token="expected-secret-token") as srv:
                code, _, report = run_cli(
                    [
                        "--intended-release",
                        "0.2.0",
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--os",
                        "linux",
                        "--path",
                        str(binary.parent),
                        "--http-url",
                        f"http://127.0.0.1:{closed_port}/mcp",
                        "--ui-url",
                        f"http://127.0.0.1:{srv.port}",
                        "--probe-configured-remotes",
                        "--timeout",
                        "2.0",
                        "--json",
                    ]
                )
                assert report is not None
                self.assertEqual(code, diagnose.EXIT_PROBLEM)
                self.assertIn("inaccessible_remote", report["targets"]["http"]["flags"])
                self.assertEqual(
                    report["targets"]["http"]["remote_probe"]["error_code"], "connection_refused"
                )
                self.assertIn("inaccessible_remote", report["targets"]["codex"]["flags"])
                self.assertEqual(report["targets"]["codex"]["transport"], "streamable-http")
                # UI server answered 401 because no token env var was passed
                self.assertIn("unauthorized_probe", report["targets"]["ui"]["flags"])
                self.assertEqual(report["targets"]["ui"]["remote_probe"]["http_status"], 401)

    def test_credentials_never_revealed_and_files_never_modified(self) -> None:
        secrets = [
            "exg_supersecret_http_token_99999",
            "exgui_supersecret_ui_token_88888",
            "secret-env-api-key-77777",
            "secret-header-value-66666",
            "urlsecretpass55555",
            "urlsecretquery44444",
            "urlsecretfrag33333",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            claude_cfg = home / ".claude.json"
            claude_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(binary),
                                "args": ["serve", "--root", str(root)],
                                "env": {
                                    "EXOGRAPH_ROOT": str(root),
                                    "PRIVATE_API_KEY": secrets[2],
                                },
                                "headers": {"Authorization": f"Bearer {secrets[3]}"},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            cursor_cfg = home / ".cursor" / "mcp.json"
            cursor_cfg.parent.mkdir(parents=True)
            cursor_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "url": f"https://alice:{secrets[4]}@example.test/mcp?token={secrets[5]}#token={secrets[6]}",
                                "headers": {"Authorization": f"Bearer {secrets[3]}"},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            before_claude = claude_cfg.read_bytes()
            before_cursor = cursor_cfg.read_bytes()
            before_root = (root / "exograph.toml").read_bytes()

            with MockExographServer(version="0.2.0", token=secrets[0]) as http_srv, MockExographServer(
                version="0.2.0", token=secrets[1]
            ) as ui_srv:
                for extra_flag in (["--json"], []):
                    _, output, _ = run_cli(
                        [
                            "--intended-release",
                            "0.2.0",
                            "--intended-root",
                            str(root),
                            "--home",
                            str(home),
                            "--os",
                            "linux",
                            "--path",
                            str(binary.parent),
                            "--http-url",
                            f"http://127.0.0.1:{http_srv.port}/mcp",
                            "--http-token-env",
                            "EXO_TEST_HTTP_SECRET",
                            "--ui-url",
                            f"http://127.0.0.1:{ui_srv.port}/#token={secrets[1]}",
                            "--ui-token-env",
                            "EXO_TEST_UI_SECRET",
                            "--redact-paths",
                        ]
                        + extra_flag,
                        extra_env={
                            "EXO_TEST_HTTP_SECRET": secrets[0],
                            "EXO_TEST_UI_SECRET": secrets[1],
                        },
                    )
                    for secret in secrets:
                        self.assertNotIn(secret, output, f"secret leaked in output: {secret}")

            # Read-only guarantee: configs and root untouched
            self.assertEqual(claude_cfg.read_bytes(), before_claude)
            self.assertEqual(cursor_cfg.read_bytes(), before_cursor)
            self.assertEqual((root / "exograph.toml").read_bytes(), before_root)

    def test_path_shadowing_env_wrapper_redaction_and_toml_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            old_cargo_bin = make_fake_exograph(home / ".cargo" / "bin" / "exograph", "0.1.0")
            new_local_bin = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            legacy_schema_root = make_root(home / "legacy-v1", schema=1)
            root = make_root(home / "exograph", schema=2)

            # Claude Code uses `/usr/bin/env` wrapper with a secret env var and EXOGRAPH_ROOT
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": "/usr/bin/env",
                                "args": [
                                    "SECRET_WRAPPER_TOKEN=wrap_secret_12345",
                                    f"EXOGRAPH_ROOT={legacy_schema_root}",
                                    str(new_local_bin),
                                    "serve",
                                ],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            # Exercise minimal TOML fallback directly with multiline args and nested env table
            parsed_toml = configs._parse_toml_minimal(
                '[mcp_servers.exograph]\n'
                'command = "/usr/local/bin/exograph"\n'
                'args = [\n'
                '  "serve",\n'
                '  "--root", "/tmp/example",\n'
                ']\n'
                '[mcp_servers.exograph.env]\n'
                'EXOGRAPH_ROOT = "/tmp/example"\n'
            )
            self.assertEqual(
                parsed_toml["mcp_servers"]["exograph"]["args"],
                ["serve", "--root", "/tmp/example"],
            )
            self.assertEqual(
                parsed_toml["mcp_servers"]["exograph"]["env"]["EXOGRAPH_ROOT"],
                "/tmp/example",
            )

            code, text_out, _ = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--binary",
                    str(new_local_bin),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    f"{old_cargo_bin.parent}:{new_local_bin.parent}",
                ]
            )
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertNotIn("wrap_secret_12345", text_out)
            self.assertIn("path_shadowing", text_out)
            self.assertIn("legacy_schema_1", text_out)
            self.assertIn("root_mismatch", text_out)
            self.assertIn("[Claude Code]", text_out)
            self.assertIn("[UI]", text_out)
            self.assertIn("[HTTP]", text_out)

    def test_installed_release_smoke_synthetic_disposable_home(self) -> None:
        """Install a synthetic 0.2.0 release through the real install.sh into a disposable home."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            releases = tmp_path / "releases"
            staged_bin = make_fake_exograph(tmp_path / "stage" / "exograph", "0.2.0")
            target = detect_install_target()
            build_release_archive(releases, "0.2.0", staged_bin, target)

            install_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "EXOGRAPH_VERSION": "v0.2.0",
                "EXOGRAPH_TARGET": target,
                "EXOGRAPH_INSTALL_DIR": str(home / ".local" / "bin"),
                "EXOGRAPH_DOWNLOAD_URL": f"file://{releases}",
            }
            inst = subprocess.run(
                ["sh", str(REPO_ROOT / "install.sh")],
                env=install_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(inst.returncode, 0, msg=inst.stdout + inst.stderr)
            self.assertIn("Installed exograph 0.2.0", inst.stdout)

            installed_bin = home / ".local" / "bin" / "exograph"
            root = make_root(home / "exograph")
            write_all_client_configs(home, installed_bin, root)

            # Supply manual status captures for stdio clients + live mock UI & HTTP servers -> exit 0!
            captures: list[str] = []
            for client in configs.CLIENTS:
                cap_file = tmp_path / f"{client}-status.json"
                cap_file.write_text(
                    json.dumps(
                        {
                            "server": {
                                "version": "0.2.0",
                                "schema": 1,
                                "role": "reader",
                                "principal": "acme",
                                "chain": ["person:alex", f"agent:{client}"],
                            }
                        }
                    ),
                    encoding="utf-8",
                )
                captures.extend(["--live-status", f"{client}={cap_file}"])

            with MockExographServer(version="0.2.0", token="smoke-tok") as srv:
                code, _, report = run_cli(
                    [
                        "--intended-release",
                        "0.2.0",
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--os",
                        "linux",
                        "--path",
                        str(installed_bin.parent),
                        "--http-url",
                        f"http://127.0.0.1:{srv.port}/mcp",
                        "--http-token-env",
                        "SMOKE_TOK",
                        "--http-root",
                        str(root),
                        "--ui-url",
                        f"http://127.0.0.1:{srv.port}",
                        "--ui-token-env",
                        "SMOKE_TOK",
                        "--ui-root",
                        str(root),
                        "--json",
                    ]
                    + captures,
                    extra_env={"SMOKE_TOK": "smoke-tok"},
                )
                assert report is not None
                self.assertEqual(code, diagnose.EXIT_OK, msg=json.dumps(report, indent=2))
                self.assertEqual(report["overall"], "verified")
                self.assertEqual(report["flags"], [])
                for name in configs.ALL_TARGETS:
                    self.assertEqual(report["targets"][name]["observed_live_version"], "0.2.0")
                    self.assertEqual(
                        report["targets"][name]["root_identity"],
                        report["intended_root_identity"],
                    )

    def test_installed_release_smoke_real_binary_in_disposable_home(self) -> None:
        """End-to-end disposable-home smoke test using a real exograph binary, install.sh,
        exograph init, real HTTP MCP server, real UI server, and real stdio MCP server."""
        real_bin = find_real_exograph_binary()
        if real_bin is None:
            if REQUIRE_REAL_BINARY:
                self.fail("no real exograph binary found (set EXOGRAPH_SMOKE_BIN)")
            self.skipTest("no real exograph binary available; set EXOGRAPH_SMOKE_BIN to run")

        ver_proc = subprocess.run(
            [str(real_bin), "--version"], capture_output=True, text=True, timeout=10, check=True
        )
        version = configs.normalize_release(ver_proc.stdout.strip())
        assert version is not None

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            releases = tmp_path / "releases"
            target = detect_install_target()
            build_release_archive(releases, version, real_bin, target)

            # 1. Install through real install.sh into disposable home
            install_dir = home / ".local" / "bin"
            install_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "EXOGRAPH_VERSION": f"v{version}",
                "EXOGRAPH_TARGET": target,
                "EXOGRAPH_INSTALL_DIR": str(install_dir),
                "EXOGRAPH_DOWNLOAD_URL": f"file://{releases}",
            }
            inst = subprocess.run(
                ["sh", str(REPO_ROOT / "install.sh")],
                env=install_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(inst.returncode, 0, msg=inst.stdout + inst.stderr)
            installed_bin = install_dir / "exograph"
            self.assertTrue(installed_bin.is_file())

            # 2. Prepare disposable client directories + stub claude/codex shims so real `exograph init` registers all 4
            (home / ".cursor").mkdir()
            (home / ".config" / "Claude").mkdir(parents=True)
            (home / ".codex").mkdir()
            shims = tmp_path / "shims"
            shims.mkdir()

            claude_shim = shims / "claude"
            claude_shim.write_text(
                f"#!{sys.executable}\n"
                "import json, os, pathlib, sys\n"
                "args = sys.argv[1:]\n"
                "if '--' in args:\n"
                "    idx = args.index('--')\n"
                "    cmd = args[idx+1]\n"
                "    cargs = args[idx+2:]\n"
                "    p = pathlib.Path(os.environ['HOME']) / '.claude.json'\n"
                "    doc = json.loads(p.read_text()) if p.exists() else {}\n"
                "    doc.setdefault('mcpServers', {})['exograph'] = {'command': cmd, 'args': cargs}\n"
                "    p.write_text(json.dumps(doc, indent=2))\n",
                encoding="utf-8",
            )
            claude_shim.chmod(0o755)

            codex_shim = shims / "codex"
            codex_shim.write_text(
                f"#!{sys.executable}\n"
                "import json, os, pathlib, sys\n"
                "args = sys.argv[1:]\n"
                "cfg = pathlib.Path(os.environ['HOME']) / '.codex' / 'config.toml'\n"
                "if args[:2] == ['mcp', 'get']:\n"
                "    sys.stderr.write('No MCP server named exograph\\n')\n"
                "    sys.exit(1)\n"
                "if args[:2] == ['mcp', 'add'] and '--' in args:\n"
                "    idx = args.index('--')\n"
                "    cmd = args[idx+1]\n"
                "    cargs = args[idx+2:]\n"
                "    cfg.parent.mkdir(parents=True, exist_ok=True)\n"
                "    cfg.write_text(f'[mcp_servers.exograph]\\ncommand = {json.dumps(cmd)}\\nargs = {json.dumps(cargs)}\\n')\n",
                encoding="utf-8",
            )
            codex_shim.chmod(0o755)

            disposable_path = f"{install_dir}:{shims}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            exo_env = {
                "HOME": str(home),
                "USER": "alex",
                "PATH": disposable_path,
                "TMPDIR": str(tmp_path),
            }
            root = home / "exograph"
            init_proc = subprocess.run(
                [str(installed_bin), "init", "--root", str(root), "--name", "alex", "--org", "acme"],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(init_proc.returncode, 0, msg=init_proc.stdout + init_proc.stderr)

            # 3. Issue a credential for the real HTTP MCP server
            cred_proc = subprocess.run(
                [
                    str(installed_bin),
                    "credential",
                    "issue",
                    "--root",
                    str(root),
                    "--as",
                    "person:alex",
                    "--expires",
                    "10m",
                ],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            http_token = json.loads(cred_proc.stdout)["token"]

            # 4. Start real HTTP MCP server, real UI server, and real stdio MCP server
            http_proc = subprocess.Popen(
                [str(installed_bin), "serve", "--root", str(root), "--http", "127.0.0.1:0"],
                env=exo_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            ui_proc = subprocess.Popen(
                [str(installed_bin), "ui", "--root", str(root), "--as", "person:alex", "--port", "0"],
                env=exo_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            stdio_proc = subprocess.Popen(
                [
                    str(installed_bin),
                    "serve",
                    "--root",
                    str(root),
                    "--as",
                    "agent:claude-code",
                    "--for",
                    "person:alex",
                ],
                env=exo_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            def wait_stderr_match(proc: subprocess.Popen[str], pattern: str) -> re.Match[str]:
                assert proc.stderr is not None
                deadline = time.monotonic() + 20.0
                seen: list[str] = []
                while time.monotonic() < deadline:
                    line = proc.stderr.readline()
                    if not line:
                        break
                    seen.append(line.strip())
                    m = re.search(pattern, line)
                    if m:
                        return m
                raise AssertionError(f"did not match {pattern!r}; stderr={seen}")

            try:
                http_match = wait_stderr_match(http_proc, r"(http://127\.0\.0\.1:\d+/mcp)")
                http_url = http_match.group(1)

                ui_match = wait_stderr_match(ui_proc, r"(http://127\.0\.0\.1:\d+)/#token=(\S+)")
                ui_url = ui_match.group(1)
                ui_token = ui_match.group(2)

                # Real MCP stdio initialize + status call on stdio_proc
                assert stdio_proc.stdin is not None and stdio_proc.stdout is not None
                stdio_proc.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2025-11-25",
                                "capabilities": {},
                                "clientInfo": {"name": "smoke-test", "version": "1.0"},
                            },
                        }
                    )
                    + "\n"
                )
                stdio_proc.stdin.flush()
                init_line = stdio_proc.stdout.readline()
                init_resp = json.loads(init_line)
                self.assertEqual(init_resp["result"]["serverInfo"]["version"], version)

                stdio_proc.stdin.write(
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
                )
                stdio_proc.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "tools/call",
                            "params": {"name": "status", "arguments": {}},
                        }
                    )
                    + "\n"
                )
                stdio_proc.stdin.flush()
                status_line = stdio_proc.stdout.readline()
                live_status_file = tmp_path / "live-stdio-status.json"
                live_status_file.write_text(status_line, encoding="utf-8")

                # 5. Run check_clients.py against the real stack!
                # First: without manual captures for desktop/cursor/codex -> exit 3 (unobservable_instance)
                code_unobs, raw_unobs, rep_unobs = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--os",
                        "linux",
                        "--path",
                        disposable_path,
                        "--http-url",
                        http_url,
                        "--http-token-env",
                        "REAL_HTTP_TOK",
                        "--pid",
                        f"http={http_proc.pid}",
                        "--ui-url",
                        ui_url,
                        "--ui-token-env",
                        "REAL_UI_TOK",
                        "--pid",
                        f"ui={ui_proc.pid}",
                        "--pid",
                        f"claude-code={stdio_proc.pid}",
                        "--live-status",
                        f"claude-code={live_status_file}",
                        "--json",
                    ],
                    extra_env={"REAL_HTTP_TOK": http_token, "REAL_UI_TOK": ui_token},
                )
                assert rep_unobs is not None
                self.assertEqual(code_unobs, diagnose.EXIT_UNOBSERVABLE, msg=raw_unobs)
                self.assertNotIn(http_token, raw_unobs)
                self.assertNotIn(ui_token, raw_unobs)
                self.assertEqual(rep_unobs["targets"]["http"]["observed_live_version"], version)
                self.assertEqual(rep_unobs["targets"]["ui"]["observed_live_version"], version)
                self.assertEqual(rep_unobs["targets"]["claude-code"]["observed_live_version"], version)
                self.assertEqual(rep_unobs["targets"]["http"]["flags"], [])
                self.assertEqual(rep_unobs["targets"]["ui"]["flags"], [])
                self.assertEqual(rep_unobs["targets"]["claude-code"]["flags"], [])
                # Other configured stdio clients must be flagged unobservable_instance
                for other in ("claude-desktop", "cursor", "codex"):
                    self.assertIn("unobservable_instance", rep_unobs["targets"][other]["flags"])

                # 6. Now atomically replace the installed binary while the real servers stay alive!
                if sys.platform.startswith("linux"):
                    next_tmp = install_dir / ".exograph.upgrade"
                    make_fake_exograph(next_tmp, "0.3.0")
                    os.replace(next_tmp, installed_bin)

                    code_stale, raw_stale, rep_stale = run_cli(
                        [
                            "--intended-release",
                            "0.3.0",
                            "--intended-root",
                            str(root),
                            "--home",
                            str(home),
                            "--os",
                            "linux",
                            "--path",
                            disposable_path,
                            "--http-url",
                            http_url,
                            "--http-token-env",
                            "REAL_HTTP_TOK",
                            "--pid",
                            f"http={http_proc.pid}",
                            "--ui-url",
                            ui_url,
                            "--ui-token-env",
                            "REAL_UI_TOK",
                            "--pid",
                            f"ui={ui_proc.pid}",
                            "--pid",
                            f"claude-code={stdio_proc.pid}",
                            "--json",
                        ],
                        extra_env={"REAL_HTTP_TOK": http_token, "REAL_UI_TOK": ui_token},
                    )
                    assert rep_stale is not None
                    self.assertEqual(code_stale, diagnose.EXIT_PROBLEM, msg=raw_stale)
                    self.assertNotIn(http_token, raw_stale)
                    self.assertNotIn(ui_token, raw_stale)
                    self.assertEqual(rep_stale["installed"]["version"], "0.3.0")
                    self.assertEqual(rep_stale["targets"]["http"]["observed_live_version"], version)
                    self.assertEqual(rep_stale["targets"]["ui"]["observed_live_version"], version)
                    for tgt in ("http", "ui", "claude-code"):
                        self.assertIn("stale_process", rep_stale["targets"][tgt]["flags"])
                        self.assertTrue(rep_stale["targets"][tgt]["process"]["exe_deleted"])
            finally:
                for p in (stdio_proc, ui_proc, http_proc):
                    try:
                        p.terminate()
                        p.wait(timeout=5)
                    except Exception:
                        p.kill()
                        p.wait(timeout=5)


def main() -> int:
    global REQUIRE_REAL_BINARY
    args = list(sys.argv[1:])
    if "--require-real-binary" in args:
        REQUIRE_REAL_BINARY = True
        args.remove("--require-real-binary")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ClientVersionsTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
