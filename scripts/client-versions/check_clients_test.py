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
import queue
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from typing import Any, Iterator
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import check_clients  # noqa: E402
import configs  # noqa: E402
import diagnose  # noqa: E402
import probes  # noqa: E402

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

REQUIRE_REAL_BINARY = False


def make_fake_exograph(path: pathlib.Path, version: str) -> pathlib.Path:
    """Create a small executable script that prints `exograph <version>` on --version.

    `--help` answers at once: since main's `install.sh` asks the installed binary for its help
    to see whether it has `demo`, a stand-in that sleeps on every other argument stalls it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"#!/bin/sh\n"
        f"if [ \"${{1:-}}\" = \"--version\" ]; then\n"
        f"  printf 'exograph {version}\\n'\n"
        f"  exit 0\n"
        f"fi\n"
        f"if [ \"${{1:-}}\" = \"--help\" ]; then\n"
        f"  printf 'Usage:\\n  exograph serve --root <dir>\\n'\n"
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
        status_http_code: int | None = None,
        status_is_error: bool = False,
        status_version_override: str | None = None,
        server_name_override: str = "exograph",
        chain_override: list[str] | None = None,
        custom_status_payload: dict[str, Any] | None = None,
        custom_status_rpc_raw: bytes | None = None,
        custom_status_rpc_error_code: Any = None,
        custom_init_rpc_obj: dict[str, Any] | None = None,
        initialized_http_code: int | None = None,
        session_chain_override: list[str] | None = None,
        contradictory_text_version: str | None = None,
        second_text_version: str | None = None,
        init_http_code: int | None = None,
        keep_alive: bool = False,
        silent_close: bool = False,
        listen_socket: socket.socket | None = None,
    ) -> None:
        self.version = version
        self.token = token
        self.serve_mcp = serve_mcp
        self.serve_ui = serve_ui
        self.principal = principal
        self.sse = sse
        self.status_http_code = status_http_code
        self.status_is_error = status_is_error
        self.status_version_override = status_version_override
        self.server_name_override = server_name_override
        self.chain_override = chain_override
        self.custom_status_payload = custom_status_payload
        self.custom_status_rpc_raw = custom_status_rpc_raw
        self.custom_status_rpc_error_code = custom_status_rpc_error_code
        self.custom_init_rpc_obj = custom_init_rpc_obj
        self.initialized_http_code = initialized_http_code
        self.session_chain_override = session_chain_override
        self.contradictory_text_version = contradictory_text_version
        self.second_text_version = second_text_version
        self.init_http_code = init_http_code
        self.keep_alive = keep_alive
        self.silent_close = silent_close
        self.listen_socket = listen_socket
        self.deleted_sessions: list[str] = []
        self.seen_auth_headers: list[str | None] = []
        self.seen_paths: list[str] = []
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def __enter__(self) -> MockExographServer:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            # HTTP/1.0 closes after every answer, so each request of a probe needs a new
            # connection. `keep_alive` answers as the real server does, on one connection.
            protocol_version = "HTTP/1.1" if parent.keep_alive else "HTTP/1.0"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def handle_one_request(self) -> None:
                super().handle_one_request()
                if parent.silent_close:
                    # promise to keep the connection, then close it without a word: the
                    # client learns of it only when its next request fails
                    self.close_connection = True

            def _check_auth(self) -> bool:
                parent.seen_paths.append(self.path)
                auth = self.headers.get("Authorization")
                parent.seen_auth_headers.append(auth)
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
                            "server": {
                                "name": parent.server_name_override,
                                "version": parent.version,
                            },
                            "caller": {
                                "actor": "person:alex",
                                "chain": (
                                    parent.session_chain_override
                                    if parent.session_chain_override is not None
                                    else (parent.chain_override or ["person:alex"])
                                ),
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
                    self.send_header("Content-Length", "0")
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
                    if parent.status_http_code is not None:
                        self.send_response(parent.status_http_code)
                        self.end_headers()
                        self.wfile.write(b'{"error":{"code":"internal","message":"boom"}}')
                        return
                    payload = (
                        parent.custom_status_payload
                        if parent.custom_status_payload is not None
                        else {
                            "server": {
                                "version": parent.status_version_override or parent.version,
                                "schema": 1,
                                "role": "indexer",
                                "principal": parent.principal,
                                "identity_trust": "local",
                                "chain": parent.chain_override or ["person:alex"],
                            },
                            "totals": {"repos": 0, "behind": 0, "max_lag_seconds": 0},
                        }
                    )
                    body = json.dumps(payload).encode("utf-8")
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
                        self.send_response(
                            parent.initialized_http_code
                            if parent.initialized_http_code is not None
                            else 202
                        )
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if method == "initialize" and parent.init_http_code is not None:
                        self.send_response(parent.init_http_code)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if method == "initialize":
                        resp_obj = (
                            parent.custom_init_rpc_obj
                            if parent.custom_init_rpc_obj is not None
                            else {
                                "jsonrpc": "2.0",
                                "id": msg["id"],
                                "result": {
                                    "protocolVersion": "2025-11-25",
                                    "capabilities": {"tools": {}},
                                    "serverInfo": {
                                        "name": parent.server_name_override,
                                        "version": parent.version,
                                    },
                                },
                            }
                        )
                        self._send_mcp(resp_obj, session_id="sess-test-1")
                        return
                    if method == "tools/call":
                        if parent.status_http_code is not None:
                            self.send_response(parent.status_http_code)
                            self.end_headers()
                            return
                        if parent.custom_status_rpc_raw is not None:
                            self.send_response(200)
                            self.send_header("Content-Type", "text/event-stream")
                            self.send_header("Content-Length", str(len(parent.custom_status_rpc_raw)))
                            self.end_headers()
                            self.wfile.write(parent.custom_status_rpc_raw)
                            return
                        if parent.custom_status_rpc_error_code is not None:
                            self._send_mcp(
                                {
                                    "jsonrpc": "2.0",
                                    "id": msg["id"],
                                    "error": {
                                        "code": parent.custom_status_rpc_error_code,
                                        "message": "failed",
                                    },
                                }
                            )
                            return
                        status_payload = (
                            parent.custom_status_payload
                            if parent.custom_status_payload is not None
                            else {
                                "server": {
                                    "version": parent.status_version_override or parent.version,
                                    "schema": 1,
                                    "role": "indexer",
                                    "principal": parent.principal,
                                    "identity_trust": "credential",
                                    "chain": parent.chain_override or ["person:alex"],
                                },
                                "totals": {"repos": 0, "behind": 0, "max_lag_seconds": 0},
                            }
                        )
                        text_payload = dict(status_payload)
                        if parent.contradictory_text_version is not None:
                            text_payload = {
                                **status_payload,
                                "server": {
                                    **status_payload["server"],
                                    "version": parent.contradictory_text_version,
                                },
                            }
                        content_items = [{"type": "text", "text": json.dumps(text_payload)}]
                        if parent.second_text_version is not None:
                            # a second JSON text item that reports another version
                            content_items.append(
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            **status_payload,
                                            "server": {
                                                **status_payload["server"],
                                                "version": parent.second_text_version,
                                            },
                                        }
                                    ),
                                }
                            )
                        resp_obj = {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": {
                                "content": content_items,
                                "structuredContent": status_payload,
                                "isError": parent.status_is_error,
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

        if self.listen_socket is not None:
            # serve on a listening socket made by the caller (which may share it)
            self._server = http.server.ThreadingHTTPServer(
                ("127.0.0.1", 0), Handler, bind_and_activate=False
            )
            self._server.socket.close()
            self._server.socket = self.listen_socket
            self._server.server_address = self.listen_socket.getsockname()
        else:
            self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


def run_cli(
    args: list[str], extra_env: dict[str, str] | None = None
) -> tuple[int, str, dict[str, Any] | None]:
    saved: dict[str, str | None] = {}
    if extra_env:
        for k, v in extra_env.items():
            saved[k] = os.environ.get(k)
            os.environ[k] = v
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    try:
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            code = check_clients.main(args)
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
    text = buf_out.getvalue()
    parsed = json.loads(text) if "--json" in args and text.strip() else None
    return code, text + buf_err.getvalue(), parsed


def write_all_client_configs(
    home: pathlib.Path, binary: pathlib.Path, root: pathlib.Path, *, os_name: str = "linux"
) -> None:
    cmd = str(binary)
    base_args = ["serve", "--root", str(root)]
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


def start_line_queue(stream: Any) -> queue.Queue[str | None]:
    q: queue.Queue[str | None] = queue.Queue()

    def reader() -> None:
        try:
            for line in stream:
                q.put(line)
        finally:
            q.put(None)

    threading.Thread(target=reader, daemon=True).start()
    return q


def wait_queue_match(
    q: queue.Queue[str | None], pattern: str, *, timeout: float = 20.0
) -> re.Match[str]:
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            line = q.get(timeout=remaining)
        except queue.Empty:
            break
        if line is None:
            break
        sanitized = configs.redact_secret_text(re.sub(r"#token=\S+", "#token=[redacted]", line.strip()))
        seen.append(sanitized)
        m = re.search(pattern, line)
        if m:
            return m
    raise AssertionError(f"timed out waiting for {pattern!r}; sanitized stderr={seen}")


def wait_queue_line(q: queue.Queue[str | None], *, timeout: float = 15.0) -> str:
    try:
        line = q.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError("timed out waiting for stdio MCP response line") from None
    if line is None:
        raise AssertionError("stdio MCP process closed stdout before replying")
    return line


def sanitize_for_assert(text: str, secrets: list[str]) -> str:
    out = text
    for sec in secrets:
        if sec:
            out = out.replace(sec, "[REDACTED_TEST_SECRET]")
    return out


HELPER_SPEC_ENV = "CLIENT_VERSIONS_TEST_HELPER"


def helper_main() -> None:
    """Body of a stand-in server process (see `HelperProcess`).

    Reads one JSON spec from the environment. `serve` answers as `MockExographServer`, on an
    inherited listening socket if `listen_fd` is given. Otherwise it only holds what it was
    given. A line `listen <port>` on stdin makes it listen on that loopback port without
    answering. It ends when stdin closes.
    """
    spec = json.loads(os.environ.get(HELPER_SPEC_ENV) or "{}")
    held: list[Any] = []
    port = 0
    if spec.get("serve"):
        inherited = (
            socket.socket(fileno=int(spec["listen_fd"])) if spec.get("listen_fd") is not None else None
        )
        server = MockExographServer(
            version=spec.get("version", "0.2.0"),
            token=spec.get("token", ""),
            init_http_code=spec.get("init_http_code"),
            keep_alive=bool(spec.get("keep_alive")),
            silent_close=bool(spec.get("silent_close")),
            listen_socket=inherited,
        )
        server.__enter__()
        held.append(server)
        port = server.port
    sys.stdout.write(f"ready {port}\n")
    sys.stdout.flush()
    for line in sys.stdin:
        words = line.split()
        if len(words) == 2 and words[0] == "listen":
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", int(words[1])))
            sock.listen(8)
            held.append(sock)
            sys.stdout.write(f"listening {sock.getsockname()[1]}\n")
            sys.stdout.flush()


class HelperProcess:
    """A real process whose command line reads as an Exograph server.

    It runs `python3 <kind> <args...>` where `<kind>` is a script named `serve` or `ui` in the
    working directory, so `/proc/<pid>/cmdline` after the interpreter is `serve --root ...`
    or `ui --root ...`, exactly what `inspect_pid` parses. Its sockets, working directory and
    environment are real. Only its executable is Python and not the installed binary; see
    `helper_exe_counts_as_installed`.
    """

    def __init__(
        self,
        workdir: pathlib.Path,
        kind: str,
        args: list[str],
        *,
        spec: dict[str, Any] | None = None,
        env_home: str | None = None,
        pass_fds: tuple[int, ...] = (),
    ) -> None:
        assert kind in ("serve", "ui")
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / kind).write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(HERE)!r})\n"
            "import check_clients_test\n"
            "check_clients_test.helper_main()\n",
            encoding="utf-8",
        )
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": env_home if env_home is not None else str(workdir),
            HELPER_SPEC_ENV: json.dumps(spec or {}),
        }
        self.proc = subprocess.Popen(
            [sys.executable, kind, *args],
            cwd=str(workdir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            pass_fds=pass_fds,
        )
        self.pid = self.proc.pid
        self._lines = start_line_queue(self.proc.stdout)
        self.port = int(self._expect("ready"))

    def _expect(self, word: str) -> str:
        line = wait_queue_line(self._lines, timeout=30.0).split()
        if len(line) != 2 or line[0] != word:
            raise AssertionError(f"helper said {line!r}, expected `{word} <n>`")
        return line[1]

    def listen(self, port: int) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(f"listen {port}\n")
        self.proc.stdin.flush()
        self._expect("listening")

    def close(self) -> None:
        # Our own child, still unreaped: closing stdin ends it, and kill() is the fallback.
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait(timeout=10)
        if self.proc.stdout is not None:
            self.proc.stdout.close()

    def __enter__(self) -> HelperProcess:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


@contextmanager
def helper_exe_counts_as_installed(*pids: int) -> Iterator[None]:
    """Take the executable of the given helper PIDs for the installed binary.

    Everything else `inspect_pid` reports about them stays as read from the kernel. Without
    this a helper is `stale_process` (it runs Python), which would hide every exit code the
    tests below are about behind exit 1.
    """
    real_inspect = probes.inspect_pid

    def inspect(pid: int, **kwargs: Any) -> dict[str, Any]:
        info = real_inspect(pid, **kwargs)
        if pid in pids and info.get("state") == "running":
            info["exe_identity_checked"] = True
            info["exe_deleted"] = False
            info["exe_matches_installed"] = True
            info["exe_is_source_build"] = False
            if kwargs.get("configured_stat_key") is not None:
                info["exe_matches_configured"] = True
        return info

    with mock.patch.object(probes, "inspect_pid", inspect):
        yield


@contextmanager
def switch_peer_from_connection(number: int, other_port: int) -> Iterator[None]:
    """Send the probe's connections from the `number`-th on to another responder."""
    real_open = probes._open_connection
    count = 0

    def open_connection(scheme: str, host: str, port: int, **kwargs: Any) -> Any:
        nonlocal count
        count += 1
        return real_open(scheme, host, other_port if count >= number else port, **kwargs)

    with mock.patch.object(probes, "_open_connection", open_connection):
        yield


def status_capture(path: pathlib.Path, *, version: str = "0.2.0", chain: list[str] | None = None) -> pathlib.Path:
    server: dict[str, Any] = {"version": version, "schema": 1, "role": "indexer", "principal": "acme"}
    if chain is not None:
        server["chain"] = chain
    path.write_text(json.dumps({"server": server}), encoding="utf-8")
    return path


def readme_attainable_exits() -> dict[str, int]:
    """Best exit per case, as the table in README step 6 states it."""
    text = (HERE / "README.md").read_text(encoding="utf-8")
    section = text[text.index("### 6. Verification") : text.index("### 7. Rollback")]
    out: dict[str, int] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        m = re.match(r"`(local|hosted|stdio)`:", cells[0]) if len(cells) == 4 else None
        if m:
            out[m.group(1)] = int(cells[2].strip("`"))
    return out


class ClientVersionsTest(unittest.TestCase):
    def test_fresh_cli_cannot_establish_running_stdio_version_and_includes_manual_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            write_all_client_configs(home, binary, root)

            code, text_out, report = run_cli(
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
            self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE)
            self.assertEqual(set(report["targets"].keys()), set(configs.ALL_TARGETS))
            self.assertEqual(report["installed"]["version"], "0.2.0")
            for client in configs.CLIENTS:
                t = report["targets"][client]
                self.assertEqual(t["transport"], "stdio")
                self.assertEqual(t["configured_binary_version"], "0.2.0")
                self.assertIsNone(t["observed_live_version"])
                self.assertIsNone(t["observed_live_root_identity"])
                self.assertFalse(t["root_identity_verified_live"])
                self.assertIn("unobservable_instance", t["flags"])
                self.assertIn("unobservable_live_root", t["flags"])
                self.assertTrue(t["manual_fallback"])
                self.assertTrue(t["configured_root_identity"].startswith("root:"))

            # Plain text prints both Configured root and Observed root separately
            _, plain, _ = run_cli(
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
                ]
            )
            self.assertIn("Configured root:", plain)
            self.assertIn("Observed root:", plain)

    def test_same_version_client_still_using_legacy_root_and_explicit_evidence_activation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root_a = make_root(home / "exograph", org="acme")
            root_b = make_root(home / "exograph-legacy", org="acme")

            status_file = pathlib.Path(tmp) / "claude-status.json"
            status_file.write_text(
                json.dumps(
                    {
                        "server": {
                            "version": "0.2.0",
                            "schema": 1,
                            "role": "indexer",
                            "principal": "acme",
                            "chain": ["person:alex", "agent:claude-code"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            # B2: Saved config deleted (`not_configured`), but explicit `--live-status` supplied without PID -> MUST NOT exit 0!
            code_deleted_cfg, _, rep_deleted_cfg = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root_a),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(binary.parent),
                    "--live-status",
                    f"claude-code={status_file}",
                    "--json",
                ]
            )
            assert rep_deleted_cfg is not None
            self.assertEqual(code_deleted_cfg, diagnose.EXIT_UNOBSERVABLE)
            self.assertIn("unobservable_live_root", rep_deleted_cfg["targets"]["claude-code"]["flags"])

            # Now write saved config pointing at root A
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(binary),
                                "args": [
                                    "serve",
                                    "--root",
                                    str(root_a),
                                    "--as",
                                    "agent:claude-code",
                                    "--for",
                                    "person:alex",
                                ],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            # S3: Capture omits `server.chain` when config specifies --as/--for -> identity_mismatch (exit 1)!
            no_chain_file = pathlib.Path(tmp) / "no-chain.json"
            no_chain_file.write_text(
                json.dumps({"server": {"version": "0.2.0", "schema": 1, "role": "reader", "principal": "acme"}}),
                encoding="utf-8",
            )
            code_no_chain, _, rep_no_chain = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root_a),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(binary.parent),
                    "--live-status",
                    f"claude-code={no_chain_file}",
                    "--json",
                ]
            )
            assert rep_no_chain is not None
            self.assertEqual(code_no_chain, diagnose.EXIT_PROBLEM)
            self.assertIn("identity_mismatch", rep_no_chain["targets"]["claude-code"]["flags"])

            # B3: Unverifiable executable identity (simulated via inspect_pid output with exe_identity_checked=False)
            flags_b3: list[str] = []
            notes_b3: list[str] = []
            diagnose._evaluate_pid_flags(
                "claude-code",
                {
                    "pid": 999999,
                    "state": "running",
                    "transport_mode": "stdio",
                    "exe_deleted": False,
                    "exe_identity_checked": False,
                    "exe_matches_installed": None,
                    "exe_matches_configured": None,
                    "exe_is_source_build": False,
                    "explicit_port": None,
                    "_pid_chain": ["person:alex", "agent:claude-code"],
                    "live_root": configs.inspect_root(str(root_a), home=None, intended_root_id=configs.compute_opaque_root_id(os.path.realpath(str(root_a)))),
                },
                configured_root_id=configs.compute_opaque_root_id(os.path.realpath(str(root_a))),
                intended_root_id=configs.compute_opaque_root_id(os.path.realpath(str(root_a))),
                expected_url_port=None,
                expected_chain=["person:alex", "agent:claude-code"],
                flags=flags_b3,
                notes=notes_b3,
            )
            self.assertIn("unobservable_process_exe", flags_b3)

            # B1: Passing a `ui` process PID as `--pid http=...` MUST be rejected with `pid_target_mismatch`!
            flags_b1: list[str] = []
            notes_b1: list[str] = []
            compat = diagnose._evaluate_pid_flags(
                "http",
                {
                    "pid": 999998,
                    "state": "running",
                    "transport_mode": "ui",
                    "exe_deleted": False,
                    "exe_identity_checked": True,
                    "exe_matches_installed": True,
                    "exe_matches_configured": None,
                    "exe_is_source_build": False,
                    "explicit_port": None,
                    "_pid_chain": None,
                    "live_root": configs.inspect_root(str(root_a), home=None),
                },
                configured_root_id=None,
                intended_root_id=configs.compute_opaque_root_id(os.path.realpath(str(root_a))),
                expected_url_port=8080,
                expected_chain=None,
                flags=flags_b1,
                notes=notes_b1,
            )
            self.assertFalse(compat)
            self.assertIn("pid_target_mismatch", flags_b1)

    def test_untrusted_binaries_default_path_boundary_and_invalid_server_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            sentinel = pathlib.Path(tmp) / "evil-was-executed"

            evil_bin = pathlib.Path(tmp) / "path-dir" / "exograph"
            evil_bin.parent.mkdir(parents=True)
            evil_bin.write_text(
                f"#!/bin/sh\ntouch {sentinel}\nprintf 'exograph 0.2.0\\n'\n",
                encoding="utf-8",
            )
            evil_bin.chmod(0o755)

            # S1: Without --binary and without ~/.local/bin/exograph, a PATH binary MUST NOT be executed!
            code_path_only, _, rep_path_only = run_cli(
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
                    str(evil_bin.parent),
                    "--json",
                ]
            )
            assert rep_path_only is not None
            self.assertFalse(sentinel.exists(), "PATH exograph must NOT be executed without --binary")
            self.assertEqual(code_path_only, diagnose.EXIT_PROBLEM)
            self.assertIn("no_installed_binary", rep_path_only["installed"]["flags"])

            # Now install a trusted binary at ~/.local/bin/exograph
            installed = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            # S7: Empty entry `{}` in Cursor and non-server subcommand `sync` in Claude Code
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text(json.dumps({"mcpServers": {"exograph": {}}}), encoding="utf-8")
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(installed),
                                "args": ["sync", "--root", str(root)],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            # Disabled Codex points at evil_bin -> must not run
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                f'[mcp_servers.exograph]\nenabled = false\ncommand = "{evil_bin}"\nargs = ["serve"]\n',
                encoding="utf-8",
            )
            code, _, rep = run_cli(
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
                    str(installed.parent),
                    "--json",
                ]
            )
            assert rep is not None
            self.assertFalse(sentinel.exists())
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertIn("invalid_server_config", rep["targets"]["cursor"]["flags"])
            self.assertIn("invalid_server_config", rep["targets"]["claude-code"]["flags"])
            self.assertIn("server_disabled", rep["targets"]["codex"]["flags"])

    def test_non_executable_and_unreadable_sha256_binary_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            non_exec = home / ".local" / "bin" / "exograph"
            non_exec.parent.mkdir(parents=True)
            non_exec.write_text("not executable", encoding="utf-8")
            non_exec.chmod(0o644)

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--binary",
                    str(non_exec),
                    "--expected-sha256",
                    "0" * 64,
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(non_exec.parent),
                    "--json",
                ]
            )
            assert report is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertIn("binary_not_executable", report["installed"]["flags"])
            self.assertIn("binary_digest_mismatch", report["installed"]["flags"])

            # B7: Unreadable (execute-only 0o111) binary with --expected-sha256 MUST fail closed
            exec_only = pathlib.Path(tmp) / "exograph-exec-only"
            shutil.copy2(shutil.which("true") or "/bin/true", exec_only)
            exec_only.chmod(0o111)
            try:
                if os.geteuid() != 0:  # root bypasses chmod 0111 read checks
                    info = configs.inspect_binary(
                        str(exec_only),
                        home=home,
                        expected_sha256="a" * 64,
                        allow_exec=False,
                    )
                    self.assertTrue(info["sha256_unreadable"])
                    self.assertFalse(info["sha256_matches_expected"])
                    fl: list[str] = []
                    diagnose._evaluate_binary_flags(
                        info,
                        intended_rel="0.2.0",
                        installed_version=None,
                        installed_stat_key=None,
                        flags=fl,
                        is_installed_binary=True,
                    )
                    self.assertIn("binary_digest_unreadable", fl)
            finally:
                exec_only.chmod(0o644)

    def test_remote_authorization_query_rejection_and_plaintext_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            with MockExographServer(version="0.2.0", token="expected-tok") as srv:
                # S2: Enabled Cursor entry with query token -> MUST NOT be probed without client auth, AND even with auth must refuse URL query!
                cur_cfg = home / ".cursor" / "mcp.json"
                cur_cfg.parent.mkdir(parents=True)
                cur_cfg.write_text(
                    json.dumps(
                        {
                            "mcpServers": {
                                "exograph": {
                                    "url": f"http://127.0.0.1:{srv.port}/mcp?token=query_secret_123",
                                    "bearer_token_env_var": "GITHUB_TOKEN",
                                }
                            }
                        }
                    ),
                    encoding="utf-8",
                )
                code1, out1, rep1 = run_cli(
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
                        "--probe-configured-remotes",
                        "--http-url",
                        "http://remote.example.test/mcp",
                        "--http-token-env",
                        "EXO_PLAIN_TEST",
                        "--json",
                    ],
                    extra_env={
                        "GITHUB_TOKEN": "ghp_should_never_be_sent_1234567890",
                        "EXO_PLAIN_TEST": "exg_should_never_go_over_http_12345",
                    },
                )
                assert rep1 is not None
                self.assertEqual(code1, diagnose.EXIT_PROBLEM)
                self.assertEqual(srv.seen_paths, [], "configured remote must NOT be probed without per-client authorization")
                self.assertIn("insecure_transport", rep1["targets"]["http"]["flags"])
                self.assertFalse("query_secret_123" in out1)

                # Even with explicit --allow-unauthenticated-probe cursor, URL with `?token=...` is refused before sending!
                code2, out2, rep2 = run_cli(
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
                        "--probe-configured-remotes",
                        "--allow-unauthenticated-probe",
                        "cursor",
                        "--json",
                    ]
                )
                assert rep2 is not None
                self.assertEqual(code2, diagnose.EXIT_PROBLEM)
                self.assertEqual(srv.seen_paths, [], "URL with query parameters must be refused before connecting")
                self.assertIn("insecure_transport", rep2["targets"]["cursor"]["flags"])
                self.assertFalse("query_secret_123" in out2)

    def test_empty_status_config_error_cut_jsonrpc_id_correlation_and_duplicate_captures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            # B6: Empty `{"server": {}}` status MUST fail with `probe_incomplete`!
            with MockExographServer(
                version="0.2.0", token="t1", custom_status_payload={"server": {}}
            ) as empty_srv:
                code, _, rep = run_cli(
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
                        f"http://127.0.0.1:{empty_srv.port}/mcp",
                        "--http-token-env",
                        "T1",
                        "--ui-url",
                        f"http://127.0.0.1:{empty_srv.port}",
                        "--ui-token-env",
                        "T1",
                        "--json",
                    ],
                    extra_env={"T1": "t1"},
                )
                assert rep is not None
                self.assertEqual(code, diagnose.EXIT_PROBLEM)
                self.assertIn("probe_incomplete", rep["targets"]["http"]["flags"])
                self.assertIn("probe_incomplete", rep["targets"]["ui"]["flags"])

            # S8: SSE returns error for id=2 followed by unrelated valid result for id=99 -> MUST reject!
            mismatched_sse = (
                'event: message\ndata: {"jsonrpc":"2.0","id":2,"error":{"code":-32000,"message":"fail"}}\n\n'
                'event: message\ndata: {"jsonrpc":"2.0","id":99,"result":{"structuredContent":{"server":{"version":"0.2.0","schema":1,"role":"indexer","principal":"acme"}}}}\n\n'
            ).encode("utf-8")
            with MockExographServer(
                version="0.2.0", token="t2", custom_status_rpc_raw=mismatched_sse
            ) as sse_srv:
                code_sse, _, rep_sse = run_cli(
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
                        f"http://127.0.0.1:{sse_srv.port}/mcp",
                        "--http-token-env",
                        "T2",
                        "--json",
                    ],
                    extra_env={"T2": "t2"},
                )
                assert rep_sse is not None
                self.assertEqual(code_sse, diagnose.EXIT_PROBLEM)
                self.assertIn("probe_incomplete", rep_sse["targets"]["http"]["flags"])

            # S9: Live server returns `server.config_error` and `cut: true` -> flagged without leaking raw error!
            with MockExographServer(
                version="0.2.0",
                token="t3",
                custom_status_payload={
                    "cut": True,
                    "server": {
                        "version": "0.2.0",
                        "schema": 1,
                        "role": "indexer",
                        "principal": "acme",
                        "config_error": "secret-config-line-text-999",
                    },
                },
            ) as cfg_err_srv:
                code_ce, out_ce, rep_ce = run_cli(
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
                        f"http://127.0.0.1:{cfg_err_srv.port}/mcp",
                        "--http-token-env",
                        "T3",
                        "--json",
                    ],
                    extra_env={"T3": "t3"},
                )
                assert rep_ce is not None
                self.assertEqual(code_ce, diagnose.EXIT_PROBLEM)
                self.assertIn("live_config_error", rep_ce["targets"]["http"]["flags"])
                self.assertIn("partial_status_answer", rep_ce["targets"]["http"]["flags"])
                self.assertFalse("secret-config-line-text-999" in out_ce)

            # S4: Repeated `--live-status http=...` with conflicting versions (0.1.0 then 0.2.0) MUST NOT overwrite!
            cap_old = pathlib.Path(tmp) / "old.json"
            cap_new = pathlib.Path(tmp) / "new.json"
            cap_old.write_text(
                json.dumps({"server": {"version": "0.1.0", "schema": 1, "role": "indexer", "principal": "acme"}}),
                encoding="utf-8",
            )
            cap_new.write_text(
                json.dumps({"server": {"version": "0.2.0", "schema": 1, "role": "indexer", "principal": "acme"}}),
                encoding="utf-8",
            )
            code_dup, _, rep_dup = run_cli(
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
                    "--live-status",
                    f"http={cap_old}",
                    "--live-status",
                    f"http={cap_new}",
                    "--json",
                ]
            )
            assert rep_dup is not None
            self.assertEqual(code_dup, diagnose.EXIT_PROBLEM)
            self.assertIn("conflicting_live_evidence", rep_dup["targets"]["http"]["flags"])
            self.assertIn("version_mismatch", rep_dup["targets"]["http"]["flags"])

    def test_credentials_redacted_for_env_dash_dash_split_string_and_rpc_string_code(self) -> None:
        secrets = [
            "ordinary-secret-after-dashdash-11111",
            "split-string-secret-22222",
            "exg_rpc_code_secret_33333",
            "exg_demotoken12345",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            # B5: `env -- PRIVATE_KEY=... exograph serve` AND `env -S 'KEY=secret exograph serve'`
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": "/usr/bin/env",
                                "args": [
                                    "--",
                                    f"PRIVATE_KEY={secrets[0]}",
                                    str(binary),
                                    "serve",
                                    "--root",
                                    str(root),
                                ],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": "/usr/bin/env",
                                "args": ["-S", f"API_KEY={secrets[1]} {binary} serve"],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            # B4: Hostile server returns token-shaped string as RPC error code AND as serverInfo.name!
            with MockExographServer(
                version="0.2.0",
                token="tok-ok",
                server_name_override=secrets[3],
                custom_status_rpc_error_code=secrets[2],
            ) as hostile:
                _, out, rep = run_cli(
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
                        f"http://127.0.0.1:{hostile.port}/mcp",
                        "--http-token-env",
                        "TOK_OK",
                        "--json",
                    ],
                    extra_env={"TOK_OK": "tok-ok"},
                )
                assert rep is not None
                for sec in secrets:
                    self.assertFalse(sec in out, "secret leaked in diagnostic output")
                # Cursor `-S` opaque wrapper must be flagged invalid_server_config
                self.assertIn("invalid_server_config", rep["targets"]["cursor"]["flags"])
                # Claude Code `env -- PRIVATE_KEY=... <binary> serve` must correctly find `<binary>`
                self.assertEqual(rep["targets"]["claude-code"]["configured_binary_version"], "0.2.0")

    def test_toml_fallback_differential_against_tomllib_and_env_unset_path(self) -> None:
        # S5: Differential check between `_parse_toml_minimal` and stdlib `tomllib`
        samples = [
            (
                'mcp_servers.exograph.command = "/opt/exograph"\n'
                'mcp_servers.exograph.args = ["serve", "--root", "/srv/legacy"]\n'
            ),
            (
                "[mcp_servers.exograph]\n"
                "command = '/usr/local/bin/exograph'\n"
                "args = ['serve', '--root', '/srv/legacy',]\n"
                "env = { EXOGRAPH_ROOT = '/srv/env-root', PATH = '/opt/bin' }\n"
            ),
            (
                "[mcp_servers.exograph]\n"
                'command = "/usr/local/bin/exograph"\n'
                "args = [\n"
                '  "serve",\n'
                '  "--root", "/srv/a",\n'
                "]\n"
                "[mcp_servers.exograph.env]\n"
                'EXOGRAPH_ROOT = "/srv/b"\n'
            ),
        ]
        for text in samples:
            minimal = configs._parse_toml_minimal(text)
            if tomllib is not None:
                self.assertEqual(minimal, tomllib.loads(text))

        # S6: `env -u EXOGRAPH_ROOT` unsets config `env.EXOGRAPH_ROOT` and config `env.PATH` selects older binary
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root_default = make_root(home / "exograph")
            root_env = make_root(home / "env-root")
            bin_new = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            bin_old_dir = pathlib.Path(tmp) / "old-bin"
            make_fake_exograph(bin_old_dir / "exograph", "0.1.0")

            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": "/usr/bin/env",
                                "args": ["-u", "EXOGRAPH_ROOT", "exograph", "serve"],
                                "env": {
                                    "EXOGRAPH_ROOT": str(root_env),
                                    "PATH": str(bin_old_dir),
                                },
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            code, _, rep = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root_default),
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(bin_new.parent),
                    "--json",
                ]
            )
            assert rep is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            cc = rep["targets"]["claude-code"]
            # Because `-u EXOGRAPH_ROOT` unset `root_env`, configured root fell back to `root_default`
            self.assertEqual(cc["configured_root_identity"], rep["intended_root_identity"])
            # Because config `env.PATH` pointed to `bin_old_dir`, `binary_mismatch` MUST be flagged!
            self.assertIn("binary_mismatch", cc["flags"])

    def test_explicit_unreadable_and_non_utf8_config_overrides_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")

            # Missing explicit config -> exit 2
            c1, _, _ = run_cli(["--home", str(home), "--codex-config", str(pathlib.Path(tmp) / "missing.toml")])
            self.assertEqual(c1, diagnose.EXIT_USAGE)

            # Invalid UTF-8 explicit config -> exit 2
            bad_utf8 = pathlib.Path(tmp) / "bad-utf8.toml"
            bad_utf8.write_bytes(b"\xff\xfe\x00invalid")
            c2, _, _ = run_cli(["--home", str(home), "--codex-config", str(bad_utf8)])
            self.assertEqual(c2, diagnose.EXIT_USAGE)

            # Invalid UTF-8 default config -> config_parse_error (exit 1, no crash)
            (home / ".claude.json").write_bytes(b"\xff\xfe")
            c3, _, rep3 = run_cli(["--home", str(home), "--intended-root", str(root), "--json"])
            assert rep3 is not None
            self.assertEqual(c3, diagnose.EXIT_PROBLEM)
            self.assertIn("config_parse_error", rep3["targets"]["claude-code"]["flags"])

            # Unreadable explicit config (chmod 000, non-root) -> exit 2
            if os.geteuid() != 0:
                unreadable = pathlib.Path(tmp) / "unreadable.toml"
                unreadable.write_text("[mcp_servers.exograph]\n", encoding="utf-8")
                unreadable.chmod(0o000)
                try:
                    c4, _, _ = run_cli(["--home", str(home), "--codex-config", str(unreadable)])
                    self.assertEqual(c4, diagnose.EXIT_USAGE)
                finally:
                    unreadable.chmod(0o644)

    def test_rollback_guard_in_readme_does_not_move_root_on_bad_backup_without_errexit(self) -> None:
        """Verify Option B rollback shell guard under an ordinary shell without `set -e`."""
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            script = (
                'BACKUP_DIR="$HOME/exograph-backup-before-upgrade.nonexistent"\n'
                'FAILED_DIR="$HOME/exograph-failed-0.2.0"\n'
                'test -f "$BACKUP_DIR/memory/exograph.toml" && \\\n'
                '  test ! -e "$FAILED_DIR" && \\\n'
                '  mv "$HOME/exograph" "$FAILED_DIR" && \\\n'
                '  cp -RLp "$BACKUP_DIR/memory" "$HOME/exograph" && \\\n'
                '  test -f "$HOME/exograph/exograph.toml"\n'
            )
            proc = subprocess.run(
                ["sh", "-c", script],
                env={"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue((root / "exograph.toml").is_file(), "primary root must stay intact on failed guard")
            self.assertFalse((home / "exograph-failed-0.2.0").exists())

    def test_installed_release_smoke_real_binary_exit_0_and_cross_root_mismatch(self) -> None:
        """Full end-to-end disposable-home smoke test with real exograph binary:
        1. Real install.sh + exograph init + real HTTP, UI and stdio servers -> EXIT 0 (verified!)
        2. Two real same-version servers on different roots (intended A vs legacy B), passing
           the wrong server's PID or wrong target's PID -> catches root_mismatch and pid_target_mismatch!
        3. Atomic binary upgrade on disk while real servers stay alive -> catches stale_process!
        """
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
        host_os = "darwin" if sys.platform == "darwin" else "linux"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            releases = tmp_path / "releases"
            target = detect_install_target()
            build_release_archive(releases, version, real_bin, target)

            expected_sha = configs.file_sha256(str(real_bin.resolve()))
            assert expected_sha is not None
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

            # Register ONLY Claude Code via shim so all active clients can be fully observed for exit 0!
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

            disposable_path = f"{install_dir}:{shims}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            exo_env = {
                "HOME": str(home),
                "USER": "alex",
                "PATH": disposable_path,
                "TMPDIR": str(tmp_path),
            }
            root_a = home / "exograph"
            root_b = home / "exograph-legacy"
            subprocess.run(
                [
                    str(installed_bin),
                    "init",
                    "--root",
                    str(root_a),
                    "--name",
                    "alex",
                    "--org",
                    "acme",
                    "--client",
                    "claude-code",
                ],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            # Second separate legacy root with the EXACT SAME org name
            subprocess.run(
                [str(installed_bin), "init", "--root", str(root_b), "--name", "alex", "--org", "acme", "--no-clients"],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )

            cred_proc = subprocess.run(
                [str(installed_bin), "credential", "issue", "--root", str(root_a), "--as", "person:alex", "--expires", "10m"],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            http_token = json.loads(cred_proc.stdout)["token"]

            cred_proc_b = subprocess.run(
                [str(installed_bin), "credential", "issue", "--root", str(root_b), "--as", "person:alex", "--expires", "10m"],
                env=exo_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            http_token_b = json.loads(cred_proc_b.stdout)["token"]

            http_proc = subprocess.Popen(
                [str(installed_bin), "serve", "--root", str(root_a), "--http", "127.0.0.1:0"],
                env=exo_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            # Second real same-version HTTP server on legacy root B (also ephemeral :0)!
            http_proc_b = subprocess.Popen(
                [str(installed_bin), "serve", "--root", str(root_b), "--http", "127.0.0.1:0"],
                env=exo_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            ui_proc = subprocess.Popen(
                [str(installed_bin), "ui", "--root", str(root_a), "--as", "person:alex", "--port", "0"],
                env=exo_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            stdio_a = subprocess.Popen(
                [str(installed_bin), "serve", "--root", str(root_a), "--as", "agent:claude-code", "--for", "person:alex"],
                env=exo_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            # Second real same-version stdio process still running against legacy root B!
            stdio_b = subprocess.Popen(
                [str(installed_bin), "serve", "--root", str(root_b), "--as", "agent:claude-code", "--for", "person:alex"],
                env=exo_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            # 1) Full EXIT 0 (verified!) for real loopback HTTP + UI with positive kernel socket/ns/root correlation!
            #    (With no configured stdio client yet, so only positively kernel-correlated HTTP & UI are active.)
            home_services = tmp_path / "home-services"
            home_services.mkdir()
            svc_bin_dir = home_services / ".local" / "bin"
            svc_bin_dir.mkdir(parents=True)
            shutil.copy2(installed_bin, svc_bin_dir / "exograph")
            os.chmod(svc_bin_dir / "exograph", 0o755)
            # We test against the actual installed_bin via --binary and --home home_services
            try:
                http_q = start_line_queue(http_proc.stderr)
                http_b_q = start_line_queue(http_proc_b.stderr)
                ui_q = start_line_queue(ui_proc.stderr)
                stdio_out_q = start_line_queue(stdio_a.stdout)
                stdio_b_out_q = start_line_queue(stdio_b.stdout)

                http_url = wait_queue_match(http_q, r"(http://127\.0\.0\.1:\d+/mcp)").group(1)
                http_url_b = wait_queue_match(http_b_q, r"(http://127\.0\.0\.1:\d+/mcp)").group(1)
                ui_match = wait_queue_match(ui_q, r"(http://127\.0\.0\.1:\d+)/#token=(\S+)")
                ui_url = ui_match.group(1)
                ui_token = ui_match.group(2)
                live_secrets = [http_token, http_token_b, ui_token]

                def capture_stdio_status(proc: subprocess.Popen[str], out_q: queue.Queue[str | None], dest: pathlib.Path) -> None:
                    assert proc.stdin is not None
                    proc.stdin.write(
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
                    proc.stdin.flush()
                    init_resp = json.loads(wait_queue_line(out_q))
                    self.assertEqual(init_resp["result"]["serverInfo"]["version"], version)
                    proc.stdin.write(
                        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
                    )
                    proc.stdin.write(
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
                    proc.stdin.flush()
                    dest.write_text(wait_queue_line(out_q), encoding="utf-8")

                live_status_a = tmp_path / "live-stdio-a-status.json"
                live_status_b = tmp_path / "live-stdio-b-status.json"
                capture_stdio_status(stdio_a, stdio_out_q, live_status_a)
                capture_stdio_status(stdio_b, stdio_b_out_q, live_status_b)

                # 1a) Loopback HTTP + UI with positive kernel socket/ns/root correlation -> EXIT 0 (verified)!
                code_ok, raw_ok, rep_ok = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root_a),
                        "--binary",
                        str(installed_bin),
                        "--expected-sha256",
                        expected_sha,
                        "--home",
                        str(home_services),
                        "--os",
                        host_os,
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
                        "--json",
                    ],
                    extra_env={"REAL_HTTP_TOK": http_token, "REAL_UI_TOK": ui_token},
                )
                assert rep_ok is not None
                self.assertFalse(http_token in raw_ok, "HTTP token leaked in report output")
                self.assertFalse(ui_token in raw_ok, "UI token leaked in report output")
                if sys.platform.startswith("linux"):
                    self.assertEqual(
                        code_ok,
                        diagnose.EXIT_OK,
                        msg=sanitize_for_assert(raw_ok, live_secrets),
                    )
                    self.assertEqual(rep_ok["overall"], "verified")
                    self.assertEqual(rep_ok["flags"], [])
                    self.assertTrue(rep_ok["targets"]["http"]["root_identity_verified_live"])
                    self.assertTrue(rep_ok["targets"]["ui"]["root_identity_verified_live"])
                    # README step 6, `local`: exit 0, because each named PID was seen holding
                    # the one connection all of its probe's answers arrived on.
                    self.assertEqual(code_ok, readme_attainable_exits()["local"])
                    for tgt, proc in (("http", http_proc), ("ui", ui_proc)):
                        t_ok = rep_ok["targets"][tgt]
                        self.assertEqual(t_ok["pairing_trust"], "connection_bound")
                        self.assertEqual(t_ok["process"]["endpoint_pairing"], "connection_bound")
                        self.assertEqual(t_ok["endpoint_probe"]["evidence_connections"], 1)
                        self.assertEqual(t_ok["endpoint_probe"]["connection_bound_pids"], [proc.pid])

                # README step 6, `hosted`: with the URL alone the version is seen and the root
                # is not, whatever the server. Exit 3 with that one flag.
                code_hosted, raw_hosted, rep_hosted = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root_a),
                        "--binary",
                        str(installed_bin),
                        "--home",
                        str(home_services),
                        "--os",
                        host_os,
                        "--path",
                        disposable_path,
                        "--http-url",
                        http_url,
                        "--http-token-env",
                        "REAL_HTTP_TOK",
                        "--json",
                    ],
                    extra_env={"REAL_HTTP_TOK": http_token},
                )
                assert rep_hosted is not None
                self.assertEqual(
                    code_hosted,
                    readme_attainable_exits()["hosted"],
                    msg=sanitize_for_assert(raw_hosted, live_secrets),
                )
                self.assertEqual(rep_hosted["targets"]["http"]["observed_live_version"], version)
                self.assertEqual(rep_hosted["targets"]["http"]["flags"], ["unobservable_live_root"])
                self.assertIsNone(rep_hosted["targets"]["http"]["observed_live_root_identity"])

                # README step 6, `stdio`: the right PID with its own capture is the best case,
                # and it is exit 3: both agree with the config, nothing binds them.
                code_pair, raw_pair, rep_pair = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root_a),
                        "--expected-sha256",
                        expected_sha,
                        "--home",
                        str(home),
                        "--os",
                        host_os,
                        "--path",
                        disposable_path,
                        "--pid",
                        f"claude-code={stdio_a.pid}",
                        "--live-status",
                        f"claude-code={live_status_a}",
                        "--json",
                    ]
                )
                assert rep_pair is not None
                self.assertEqual(code_pair, readme_attainable_exits()["stdio"], msg=raw_pair)
                cc_pair = rep_pair["targets"]["claude-code"]
                self.assertEqual(cc_pair["observed_live_version"], version)
                self.assertEqual(cc_pair["pairing_trust"], "operator_asserted")
                self.assertFalse(cc_pair["root_identity_verified_live"])
                if sys.platform.startswith("linux"):
                    self.assertEqual(cc_pair["flags"], ["uncorrelated_stdio_evidence"])
                    self.assertEqual(
                        cc_pair["observed_live_root_identity"], rep_pair["intended_root_identity"]
                    )
                    self.assertEqual(rep_pair["flags"], [{"target": "claude-code", "flag": "uncorrelated_stdio_evidence"}])

                # 1b) B2 reverse pairing: Claude Code has PID of root A + captured status of root B ->
                #     MUST NOT return exit 0; reports operator_asserted + uncorrelated_stdio_evidence (exit 3)!
                code_stdio, raw_stdio, rep_stdio = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root_a),
                        "--expected-sha256",
                        expected_sha,
                        "--home",
                        str(home),
                        "--os",
                        host_os,
                        "--path",
                        disposable_path,
                        "--pid",
                        f"claude-code={stdio_a.pid}",
                        "--live-status",
                        f"claude-code={live_status_b}",
                        "--json",
                    ]
                )
                assert rep_stdio is not None
                self.assertEqual(code_stdio, diagnose.EXIT_UNOBSERVABLE)
                cc_s = rep_stdio["targets"]["claude-code"]
                self.assertEqual(cc_s["pairing_trust"], "operator_asserted")
                self.assertFalse(cc_s["root_identity_verified_live"])
                self.assertIn("uncorrelated_stdio_evidence", cc_s["flags"])

                # 2) B1 regression: two real same-version `serve --http 127.0.0.1:0` servers on A vs B:
                #    supplying B's URL + A's PID MUST be caught via kernel socket correlation (`pid_target_mismatch`)!
                code_swap, raw_swap, rep_swap = run_cli(
                    [
                        "--intended-release",
                        version,
                        "--intended-root",
                        str(root_a),
                        "--home",
                        str(home),
                        "--os",
                        host_os,
                        "--path",
                        disposable_path,
                        "--http-url",
                        http_url_b,
                        "--http-token-env",
                        "REAL_HTTP_TOK_B",
                        "--pid",
                        f"http={http_proc.pid}",
                        "--pid",
                        f"claude-code={stdio_b.pid}",
                        "--live-status",
                        f"claude-code={live_status_a}",
                        "--json",
                    ],
                    extra_env={"REAL_HTTP_TOK_B": http_token_b},
                )
                assert rep_swap is not None
                self.assertFalse(http_token_b in raw_swap, "HTTP B token leaked in report output")
                self.assertEqual(code_swap, diagnose.EXIT_PROBLEM)
                self.assertFalse(rep_swap["targets"]["http"]["root_identity_verified_live"])
                if sys.platform.startswith("linux"):
                    self.assertIn("pid_target_mismatch", rep_swap["targets"]["http"]["flags"])
                self.assertIn("root_mismatch", rep_swap["targets"]["claude-code"]["flags"])
                self.assertIn("stale_process", rep_swap["targets"]["claude-code"]["flags"])

                # 3) Atomic upgrade on disk while real servers keep running -> stale_process!
                if sys.platform.startswith("linux"):
                    next_tmp = install_dir / ".exograph.upgrade"
                    make_fake_exograph(next_tmp, "0.3.0")
                    os.replace(next_tmp, installed_bin)

                    code_stale, raw_stale, rep_stale = run_cli(
                        [
                            "--intended-release",
                            "0.3.0",
                            "--intended-root",
                            str(root_a),
                            "--home",
                            str(home),
                            "--os",
                            host_os,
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
                            f"claude-code={stdio_a.pid}",
                            "--json",
                        ],
                        extra_env={"REAL_HTTP_TOK": http_token, "REAL_UI_TOK": ui_token},
                    )
                    assert rep_stale is not None
                    self.assertFalse(http_token in raw_stale, "HTTP token leaked in stale output")
                    self.assertFalse(ui_token in raw_stale, "UI token leaked in stale output")
                    self.assertEqual(code_stale, diagnose.EXIT_PROBLEM)
                    for tgt in ("http", "ui", "claude-code"):
                        self.assertIn("stale_process", rep_stale["targets"][tgt]["flags"])
                        self.assertTrue(rep_stale["targets"][tgt]["process"]["exe_deleted"])
            finally:
                for p in (stdio_b, stdio_a, ui_proc, http_proc_b, http_proc):
                    try:
                        p.terminate()
                        p.wait(timeout=5)
                    except Exception:
                        p.kill()
                        p.wait(timeout=5)

    def test_inaccessible_remote_invalid_port_and_unauthorized_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            closed_port = unused_loopback_port()

            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                '[mcp_servers.exograph]\nurl = "https://example.test:99999/mcp"\n',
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
                        "--allow-unauthenticated-probe",
                        "codex",
                        "--timeout",
                        "2.0",
                        "--json",
                    ]
                )
                assert report is not None
                self.assertEqual(code, diagnose.EXIT_PROBLEM)
                self.assertIn("inaccessible_remote", report["targets"]["http"]["flags"])
                self.assertEqual(
                    report["targets"]["http"]["endpoint_probe"]["error_code"], "connection_refused"
                )
                self.assertIn("inaccessible_remote", report["targets"]["codex"]["flags"])
                self.assertEqual(
                    report["targets"]["codex"]["endpoint_probe"]["error_code"], "invalid_url"
                )
                self.assertIn("unauthorized_probe", report["targets"]["ui"]["flags"])

    def test_source_build_and_wrong_root_symlink_and_literal_tilde(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            src_bin = make_fake_exograph(
                pathlib.Path(tmp) / "checkout" / "rattle" / "rust" / "target" / "release" / "exograph",
                "0.2.0",
            )
            intended = make_root(home / "exograph", org="same-org")
            legacy = make_root(home / "exograph-legacy", org="same-org")
            symlink_to_intended = home / "exograph-link"
            symlink_to_intended.symlink_to(intended)

            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(src_bin),
                                "args": ["serve", "--root", str(symlink_to_intended)],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(src_bin),
                                "args": ["serve", "--root", str(legacy)],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                f'[mcp_servers.exograph]\ncommand = "{src_bin}"\nargs = ["serve", "--root", "~/exograph"]\n',
                encoding="utf-8",
            )

            code, _, rep = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(intended),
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
            assert rep is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM)
            self.assertIn("source_build", rep["installed"]["flags"])
            intended_id = rep["intended_root_identity"]
            self.assertEqual(rep["targets"]["claude-code"]["configured_root_identity"], intended_id)
            self.assertNotIn("root_mismatch", rep["targets"]["claude-code"]["flags"])
            self.assertNotEqual(rep["targets"]["cursor"]["configured_root_identity"], intended_id)
            self.assertIn("root_mismatch", rep["targets"]["cursor"]["flags"])
            self.assertIsNone(rep["targets"]["codex"]["configured_root_identity"])
            self.assertIn("relative_root_path", rep["targets"]["codex"]["flags"])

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

    def test_missing_client_and_darwin_config_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            home.mkdir()
            binary = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")
            root = make_root(home / "exograph")
            (home / ".claude.json").write_text('{"mcpServers": {}}', encoding="utf-8")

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

    def test_installed_release_smoke_synthetic_disposable_home(self) -> None:
        """Install a synthetic 0.2.0 release through real install.sh into a disposable home."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            releases = tmp_path / "releases"
            staged_bin = make_fake_exograph(tmp_path / "stage" / "exograph", "0.2.0")
            expected_sha = configs.file_sha256(str(staged_bin))
            assert expected_sha is not None
            target = detect_install_target()
            build_release_archive(releases, "0.2.0", staged_bin, target)

            inst = subprocess.run(
                ["sh", str(REPO_ROOT / "install.sh")],
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "HOME": str(home),
                    "EXOGRAPH_VERSION": "v0.2.0",
                    "EXOGRAPH_TARGET": target,
                    "EXOGRAPH_INSTALL_DIR": str(home / ".local" / "bin"),
                    "EXOGRAPH_DOWNLOAD_URL": f"file://{releases}",
                },
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(inst.returncode, 0, msg=inst.stdout + inst.stderr)
            installed_bin = home / ".local" / "bin" / "exograph"
            root = make_root(home / "exograph")
            write_all_client_configs(home, installed_bin, root)

            code, _, report = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--expected-sha256",
                    expected_sha,
                    "--home",
                    str(home),
                    "--os",
                    "linux",
                    "--path",
                    str(installed_bin.parent),
                    "--json",
                ]
            )
            assert report is not None
            self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE)
            self.assertTrue(report["installed"]["sha256_matches_expected"])
            self.assertEqual(report["installed"]["version"], "0.2.0")

    def test_round3_regressions_digest_gate_redaction_env_null_and_backup_shells(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            sentinel = tmp_path / "digest-mismatch-ran"

            # B5: Executable failing --expected-sha256 MUST NOT be executed!
            bin_path = home / ".local" / "bin" / "exograph"
            bin_path.parent.mkdir(parents=True)
            bin_path.write_text(
                f"#!/bin/sh\ntouch {sentinel}\nprintf 'exograph 0.2.0\\n'\n",
                encoding="utf-8",
            )
            bin_path.chmod(0o755)
            code_b5, _, rep_b5 = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--expected-sha256",
                    "f" * 64,
                    "--home",
                    str(home),
                    "--json",
                ]
            )
            assert rep_b5 is not None
            self.assertFalse(sentinel.exists(), "binary failing --expected-sha256 must NOT be executed")
            self.assertEqual(code_b5, diagnose.EXIT_PROBLEM)
            self.assertIn("binary_digest_mismatch", rep_b5["installed"]["flags"])

            # Replace with normal fake binary for remaining checks
            make_fake_exograph(bin_path, "0.2.0")

            # B3: Incomplete manual capture `{"server":{"version":"0.2.0"}}` rejected (exit 2)
            bad_cap = tmp_path / "incomplete-cap.json"
            bad_cap.write_text(json.dumps({"server": {"version": "0.2.0"}}), encoding="utf-8")
            code_b3, _, _ = run_cli(
                ["--home", str(home), "--intended-root", str(root), "--live-status", f"http={bad_cap}"]
            )
            self.assertEqual(code_b3, diagnose.EXIT_USAGE)

            # B6: Relative install_dir="." resolves to absolute path, never bare "exograph"
            old_cwd = os.getcwd()
            try:
                os.chdir(str(bin_path.parent))
                resolved_rel = configs.default_installed_binary(home=home, install_dir=pathlib.Path("."))
                assert resolved_rel is not None
                self.assertTrue(resolved_rel.is_absolute())
                self.assertEqual(resolved_rel, bin_path.resolve())
            finally:
                os.chdir(old_cwd)

            # B7: Scheme-relative URL, `env - PRIVATE_KEY=...`, and token-named binary path
            b7_secrets = ["ordinary-secret-123", "exg_demotoken12345"]
            clean_schemeless, was_red = configs.sanitize_url(f"//example.test/mcp?token={b7_secrets[0]}")
            self.assertTrue(was_red)
            self.assertFalse(b7_secrets[0] in clean_schemeless)

            token_named_bin = tmp_path / b7_secrets[1]
            token_named_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            token_named_bin.chmod(0o755)
            bin_info_b7 = configs.inspect_binary(str(token_named_bin), home=home, allow_exec=False)
            self.assertFalse(b7_secrets[1] in json.dumps(bin_info_b7))

            san_env_dash = configs.sanitize_command_line(
                "/usr/bin/env", ["-", f"PRIVATE_KEY={b7_secrets[0]}", str(bin_path), "serve"]
            )
            self.assertFalse(b7_secrets[0] in san_env_dash)

            # S1 & S2: `env -u PATH` does not reuse shell PATH; `env.HOME` overrides default root
            legacy_home = tmp_path / "legacy-user"
            make_root(legacy_home / "exograph")
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": "/usr/bin/env",
                                "args": ["-u", "PATH", "exograph", "serve"],
                                "env": {"HOME": str(legacy_home)},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            # S3: `null` entry -> config_parse_error; local `serve --http` -> invalid_server_config
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text('{"mcpServers": {"exograph": null}}', encoding="utf-8")
            cd_cfg = home / ".config" / "Claude" / "claude_desktop_config.json"
            cd_cfg.parent.mkdir(parents=True)
            cd_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(bin_path),
                                "args": ["serve", "--http", "127.0.0.1:8080"],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            # B2: Remote Codex entry cannot be certified by a local PID
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                '[mcp_servers.exograph]\nurl = "https://example.test/mcp"\n',
                encoding="utf-8",
            )
            code_s, _, rep_s = run_cli(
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
                    f"codex={os.getpid()}",
                    "--json",
                ]
            )
            assert rep_s is not None
            self.assertEqual(code_s, diagnose.EXIT_PROBLEM)
            self.assertIn("missing_binary", rep_s["targets"]["claude-code"]["flags"])
            self.assertIn("root_mismatch", rep_s["targets"]["claude-code"]["flags"])
            self.assertIn("config_parse_error", rep_s["targets"]["cursor"]["flags"])
            self.assertIn("invalid_server_config", rep_s["targets"]["claude-desktop"]["flags"])
            self.assertIn("pid_target_mismatch", rep_s["targets"]["codex"]["flags"])

            # S4: Conflicting principals across two HTTP captures -> conflicting_live_evidence
            cap_p1 = tmp_path / "p1.json"
            cap_p2 = tmp_path / "p2.json"
            cap_p1.write_text(
                json.dumps({"server": {"version": "0.2.0", "schema": 1, "role": "indexer", "principal": "acme"}}),
                encoding="utf-8",
            )
            cap_p2.write_text(
                json.dumps({"server": {"version": "0.2.0", "schema": 1, "role": "indexer", "principal": "legacy-org"}}),
                encoding="utf-8",
            )
            code_s4, _, rep_s4 = run_cli(
                [
                    "--intended-release",
                    "0.2.0",
                    "--intended-root",
                    str(root),
                    "--home",
                    str(home),
                    "--live-status",
                    f"http={cap_p1}",
                    "--live-status",
                    f"http={cap_p2}",
                    "--json",
                ]
            )
            assert rep_s4 is not None
            self.assertEqual(code_s4, diagnose.EXIT_PROBLEM)
            self.assertIn("conflicting_live_evidence", rep_s4["targets"]["http"]["flags"])
            self.assertIn("identity_mismatch", rep_s4["targets"]["http"]["flags"])

            # S7: `+git.1234` version suffix preserved and triggers source_build + version_mismatch
            git_bin = make_fake_exograph(tmp_path / "exograph", "0.2.0+git.1234")
            git_info = configs.inspect_binary(str(git_bin), home=home, allow_exec=True)
            self.assertEqual(git_info["version"], "0.2.0+git.1234")
            self.assertTrue(git_info["is_source_build"])

            # S8: Contradictory initialize response (both result and error) AND 403 on notifications/initialized
            with MockExographServer(
                version="0.2.0",
                token="t8",
                custom_init_rpc_obj={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"serverInfo": {"name": "exograph", "version": "0.2.0"}},
                    "error": {"code": -32600, "message": "bad"},
                },
            ) as bad_init, MockExographServer(
                version="0.2.0",
                token="t8",
                initialized_http_code=403,
            ) as bad_notif:
                r1 = probes.probe_http_mcp(f"http://127.0.0.1:{bad_init.port}/mcp", token="t8")
                self.assertEqual(r1["probe_state"], "inaccessible")
                r2 = probes.probe_http_mcp(f"http://127.0.0.1:{bad_notif.port}/mcp", token="t8")
                self.assertEqual(r2["probe_state"], "unauthorized")

            # S9: TOML differential valid (`\U00000065`) and invalid (`["serve",,]`, duplicate keys)
            u_esc = '[mcp_servers.exograph]\ncommand = "/opt/\\U00000065xograph"\nargs = ["serve"]\n'
            parsed_u = configs._parse_toml_minimal(u_esc)
            self.assertEqual(parsed_u["mcp_servers"]["exograph"]["command"], "/opt/exograph")
            if tomllib is not None:
                self.assertEqual(parsed_u, tomllib.loads(u_esc))
            for bad_toml in (
                '[mcp_servers.exograph]\nargs = ["serve",,]\n',
                '[mcp_servers.exograph]\nargs = [,"serve"]\n',
                '[mcp_servers.exograph]\ncommand = "a"\ncommand = "b"\n',
            ):
                with self.assertRaises(ValueError):
                    configs._parse_toml_minimal(bad_toml)
                if tomllib is not None:
                    with self.assertRaises(ValueError):
                        tomllib.loads(bad_toml)

            # B4: Missing PID chain rejected when client config specifies --as/--for
            fl_b4: list[str] = []
            nt_b4: list[str] = []
            ok_b4 = diagnose._evaluate_pid_flags(
                "claude-code",
                {
                    "pid": 999997,
                    "state": "running",
                    "transport_mode": "stdio",
                    "exe_deleted": False,
                    "exe_identity_checked": True,
                    "exe_matches_installed": True,
                    "exe_matches_configured": True,
                    "exe_is_source_build": False,
                    "explicit_port": None,
                    "listening_ports_checked": False,
                    "listening_ports": None,
                    "_pid_chain": None,
                    "live_root": configs.inspect_root(str(root), home=None),
                },
                client_transport="stdio",
                configured_root_id=None,
                intended_root_id=None,
                expected_url_port=None,
                expected_chain=["person:alex", "agent:claude-code"],
                flags=fl_b4,
                notes=nt_b4,
            )
            self.assertFalse(ok_b4)
            self.assertIn("pid_target_mismatch", fl_b4)

            # B8/B7: Extract the VERBATIM backup recipe from README.md and run under BOTH sh and bash!
            readme_text = (HERE / "README.md").read_text(encoding="utf-8")
            backup_match = re.search(
                r'```sh\n([ \t]*BACKUP_DIR="\$\([\s\S]*?)\n[ \t]*```', readme_text
            )
            assert backup_match is not None, "could not locate verbatim backup recipe in README.md"
            backup_script = textwrap.dedent(backup_match.group(1)) + "\n"
            for shell in ("sh", "bash"):
                if shutil.which(shell) is None:
                    continue
                ok_bk = subprocess.run(
                    [shell, "-c", backup_script],
                    env={"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(ok_bk.returncode, 0, msg=ok_bk.stderr)
                self.assertIn("Backed up primary root to", ok_bk.stdout)

            # Plant unexpected symlink -> verbatim README backup recipe MUST return non-zero!
            (root / "stray-link").symlink_to(tmp_path)
            for shell in ("sh", "bash"):
                if shutil.which(shell) is None:
                    continue
                fail_bk = subprocess.run(
                    [shell, "-c", backup_script],
                    env={"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(fail_bk.returncode, 0, f"README backup returned 0 on failure under {shell}")
                self.assertNotIn("Backed up primary root", fail_bk.stdout)

    def test_round4_regressions_socket_ip_relative_url_null_section_and_empty_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            root = make_root(home / "exograph")
            bin_path = make_fake_exograph(home / ".local" / "bin" / "exograph", "0.2.0")

            # S10: Fresh home with binary + root and ZERO active clients/services MUST NOT return exit 0!
            code_empty, plain_empty, rep_empty = run_cli(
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
                    "--json",
                ]
            )
            assert rep_empty is not None
            self.assertEqual(code_empty, diagnose.EXIT_UNOBSERVABLE)
            self.assertEqual(rep_empty["overall"], "no_active_targets")

            # B1: Socket correlation checks exact `(ip, port)` — 127.0.0.1:8080 MUST NOT match 127.0.0.2:8080!
            status_ip, _ = diagnose._pid_compatible_with_target(
                "http",
                {
                    "pid": 12345,
                    "transport_mode": "http",
                    "explicit_port": 8080,
                    "same_net_namespace": True,
                    "listening_sockets_checked": True,
                    "_listening_sockets_raw": [("127.0.0.1", 8080)],
                },
                expected_peer_ip="127.0.0.2",
                expected_peer_port=8080,
                expected_url_port=8080,
                expected_url_is_loopback=True,
            )
            self.assertEqual(status_ip, "mismatch")

            # S8: Non-loopback HTTPS endpoint (port 443) + local PID on 8080 -> uncorrelatable (exit 3), NOT mismatch!
            status_proxy, _ = diagnose._pid_compatible_with_target(
                "http",
                {
                    "pid": 12345,
                    "transport_mode": "http",
                    "explicit_port": 8080,
                    "same_net_namespace": True,
                    "listening_sockets_checked": True,
                    "_listening_sockets_raw": [("127.0.0.1", 8080)],
                },
                expected_peer_ip="198.51.100.10",
                expected_peer_port=443,
                expected_url_port=443,
                expected_url_is_loopback=False,
            )
            self.assertEqual(status_proxy, "uncorrelatable")

            # B5 & B6: Relative URL ordinary query secret + token-named dir on PATH redacted across full report!
            token_dir = tmp_path / "exg_demotoken12345"
            token_bin = make_fake_exograph(token_dir / "exograph", "0.2.0")
            (home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {"url": "/mcp?token=ordinary-private-value-777"}
                        }
                    }
                ),
                encoding="utf-8",
            )
            # S1: `{"mcpServers": null}` -> config_parse_error
            cur_cfg = home / ".cursor" / "mcp.json"
            cur_cfg.parent.mkdir(parents=True)
            cur_cfg.write_text('{"mcpServers": null}', encoding="utf-8")
            # S2: Malformed `--for invalid` -> invalid_server_config
            cd_cfg = home / ".config" / "Claude" / "claude_desktop_config.json"
            cd_cfg.parent.mkdir(parents=True)
            cd_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "exograph": {
                                "command": str(bin_path),
                                "args": ["serve", "--root", str(root), "--as", "agent:claude-desktop", "--for", "invalid"],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            for flag in (["--json"], []):
                _, out_red, rep_red = run_cli(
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
                        f"{token_dir}:{bin_path.parent}",
                    ]
                    + flag
                )
                self.assertFalse("ordinary-private-value-777" in out_red, "relative URL query leaked")
                self.assertFalse("exg_demotoken12345" in out_red, "PATH token dir leaked")
                if rep_red is not None:
                    self.assertIn("config_parse_error", rep_red["targets"]["cursor"]["flags"])
                    self.assertIn("invalid_server_config", rep_red["targets"]["claude-desktop"]["flags"])

            # S3: UI `/api/session` chain differs from `/api/status` chain -> identity_mismatch + conflicting_live_evidence!
            with MockExographServer(
                version="0.2.0",
                token="ui-s3",
                session_chain_override=["person:alex"],
                chain_override=["person:blair"],
            ) as ui_mismatch_srv, MockExographServer(
                version="0.2.0",
                token="mcp-s5",
                contradictory_text_version="0.1.0",
            ) as mcp_s5_srv:
                code_s35, _, rep_s35 = run_cli(
                    [
                        "--intended-release",
                        "0.2.0",
                        "--intended-root",
                        str(root),
                        "--home",
                        str(home),
                        "--ui-url",
                        f"http://127.0.0.1:{ui_mismatch_srv.port}",
                        "--ui-token-env",
                        "UIS3",
                        "--http-url",
                        f"http://127.0.0.1:{mcp_s5_srv.port}/mcp",
                        "--http-token-env",
                        "MCPS5",
                        "--json",
                    ],
                    extra_env={"UIS3": "ui-s3", "MCPS5": "mcp-s5"},
                )
                assert rep_s35 is not None
                self.assertEqual(code_s35, diagnose.EXIT_PROBLEM)
                self.assertIn("conflicting_live_evidence", rep_s35["targets"]["ui"]["flags"])
                self.assertIn("identity_mismatch", rep_s35["targets"]["ui"]["flags"])
                # S5: Contradictory structuredContent vs text content -> probe_incomplete!
                self.assertIn("probe_incomplete", rep_s35["targets"]["http"]["flags"])

            # S4: Manual capture with string `error` + `result` rejected (exit 2)
            bad_env = tmp_path / "contradictory-capture.json"
            bad_env.write_text(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "error": "failed",
                        "result": {
                            "structuredContent": {
                                "server": {"version": "0.2.0", "role": "reader", "schema": 1, "principal": "acme"}
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            c_s4, _, _ = run_cli(["--home", str(home), "--intended-root", str(root), "--live-status", f"http={bad_env}"])
            self.assertEqual(c_s4, diagnose.EXIT_USAGE)

            # S6: Duplicate, inline-reopened, and dotted-key-reopened TOML tables rejected by both fallback and tomllib
            for bad_reopen in (
                '[mcp_servers.exograph]\ncommand = "/opt/exograph"\n\n[mcp_servers.exograph]\nargs = ["serve"]\n',
                '[mcp_servers]\nexograph = { command = "/opt/exograph" }\n\n[mcp_servers.exograph]\nargs = ["serve"]\n',
                'mcp_servers.exograph.command = "/opt/exograph"\n\n[mcp_servers.exograph]\nargs = ["serve"]\n',
            ):
                with self.assertRaises(ValueError):
                    configs._parse_toml_minimal(bad_reopen)
                if tomllib is not None:
                    with self.assertRaises(ValueError):
                        tomllib.loads(bad_reopen)

            # S7: Combined prerelease + build metadata `0.2.0-rc.1+git.1234` accepted
            self.assertEqual(configs.validate_version_field("0.2.0-rc.1+git.1234"), "0.2.0-rc.1+git.1234")
            rc_git_bin = make_fake_exograph(tmp_path / "exograph-rc", "0.2.0-rc.1+git.1234")
            rc_info = configs.inspect_binary(str(rc_git_bin), home=home, allow_exec=True)
            self.assertEqual(rc_info["version"], "0.2.0-rc.1+git.1234")
            self.assertTrue(rc_info["is_source_build"])

            # N2: Plain-text output uses `(live unverified)` when observed root matches intended ID but exe/pairing is unverified
            fake_report = {
                "overall": "unobservable_manual_check_required",
                "exit_status": 3,
                "intended_release": "0.2.0",
                "intended_root_identity": "root:aaaaaaaaaaaaaaaa",
                "installed": {
                    "version": "0.2.0",
                    "binary_origin": "heuristic_release_path",
                    "configured_path": "~/.local/bin/exograph",
                    "flags": [],
                },
                "targets": {
                    name: {
                        "target": name,
                        "label": configs.CLIENT_LABELS[name],
                        "state": "configured" if name == "claude-code" else "not_configured",
                        "transport": "stdio" if name == "claude-code" else "none",
                        "configured_command": None,
                        "configured_binary_version": None,
                        "observed_live_version": "0.2.0" if name == "claude-code" else None,
                        "live_observation_source": None,
                        "configured_root_identity": "root:aaaaaaaaaaaaaaaa" if name == "claude-code" else None,
                        "configured_root": {"matches_intended": True},
                        "observed_live_root_identity": "root:aaaaaaaaaaaaaaaa" if name == "claude-code" else None,
                        "root": {"matches_intended": True},
                        "root_identity_verified_live": False,
                        "flags": ["uncorrelated_stdio_evidence"] if name == "claude-code" else [],
                        "notes": [],
                        "manual_fallback": None,
                    }
                    for name in configs.ALL_TARGETS
                },
                "flags": [{"target": "claude-code", "flag": "uncorrelated_stdio_evidence"}],
            }
            rendered = check_clients.format_report(fake_report)
            self.assertIn("(live unverified)", rendered)
            self.assertNotIn("(live MISMATCH)", rendered)


LINUX = sys.platform.startswith("linux")


class BoundEvidenceTest(unittest.TestCase):
    """Regressions for the adjudicated points of #920: a process root and an endpoint version
    are two observations, and exit 0 is kept for evidence bound to one running instance."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.binary = make_fake_exograph(self.home / ".local" / "bin" / "exograph", "0.2.0")
        self.root = make_root(self.home / "exograph")
        self.legacy = make_root(self.home / "exograph-legacy")
        self.root_id = configs.compute_opaque_root_id(os.path.realpath(str(self.root)))
        self._helpers = 0

    def base_args(self) -> list[str]:
        return [
            "--intended-release",
            "0.2.0",
            "--intended-root",
            str(self.root),
            "--home",
            str(self.home),
            "--os",
            "linux",
            "--path",
            f"{self.binary.parent}:/usr/bin:/bin",
        ]

    def helper(self, kind: str, args: list[str], **kwargs: Any) -> HelperProcess:
        self._helpers += 1
        proc = HelperProcess(
            kwargs.pop("workdir", self.tmp / f"helper-{self._helpers}"), kind, args, **kwargs
        )
        self.addCleanup(proc.close)
        return proc

    def service_helper(self, target: str, root: pathlib.Path, **kwargs: Any) -> HelperProcess:
        """A process that reads as `serve --root R --http 127.0.0.1:0` or `ui --root R --port 0`."""
        if target == "http":
            return self.helper("serve", ["--root", str(root), "--http", "127.0.0.1:0"], **kwargs)
        return self.helper("ui", ["--root", str(root), "--port", "0"], **kwargs)

    @staticmethod
    def url_args(target: str, port: int, token: str) -> tuple[list[str], dict[str, str]]:
        url = f"http://127.0.0.1:{port}" + ("/mcp" if target == "http" else "")
        return (
            [f"--{target}-url", url, f"--{target}-token-env", "BOUND_TEST_TOKEN"],
            {"BOUND_TEST_TOKEN": token},
        )

    # ----- B1 -----
    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_b1_pid_with_a_capture_and_no_url_is_not_exit_0(self) -> None:
        capture = status_capture(self.tmp / "status-from-legacy-root.json")
        for target in ("http", "ui"):
            with self.subTest(target=target):
                proc = self.service_helper(target, self.root)
                with helper_exe_counts_as_installed(proc.pid):
                    code, out, rep = run_cli(
                        self.base_args()
                        + ["--pid", f"{target}={proc.pid}", "--live-status", f"{target}={capture}", "--json"]
                    )
                assert rep is not None
                t = rep["targets"][target]
                self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)
                self.assertEqual(rep["overall"], "unobservable_manual_check_required")
                self.assertFalse(t["root_identity_verified_live"])
                self.assertEqual(t["flags"], ["unbound_live_evidence"])
                self.assertEqual(t["pairing_trust"], "operator_asserted")
                # the two observations are both reported, each as what it is
                self.assertEqual(t["observed_live_version"], "0.2.0")
                self.assertEqual(t["live_observation_source"], "manual_status_capture")
                self.assertEqual(t["observed_live_root_identity"], self.root_id)
                self.assertTrue(t["manual_fallback"])

    # ----- B2 -----
    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_b2_answers_from_a_second_peer_leave_the_evidence_unbound(self) -> None:
        token = "tok-b2-switch"
        cases = (
            # (target, first connection that reaches the other responder, spec of the named PID)
            ("http", 3, {}),  # initialize and initialized from the PID, status from another
            ("ui", 2, {}),  # /api/session from the PID, /api/status from another
            ("http", 2, {"init_http_code": 400}),  # the PID refuses, the retry is answered elsewhere
            # the PID drops a connection it had kept open, and the request sent again on a
            # new connection is answered elsewhere
            ("http", 2, {"keep_alive": True, "silent_close": True}),
            ("ui", 2, {"keep_alive": True, "silent_close": True}),
        )
        for target, switch_at, extra in cases:
            with self.subTest(target=target, switch_at=switch_at, **extra):
                named = self.service_helper(
                    target, self.root, spec={"serve": True, "token": token, **extra}
                )
                with MockExographServer(version="0.2.0", token=token) as other:
                    url, env = self.url_args(target, named.port, token)
                    with helper_exe_counts_as_installed(named.pid), switch_peer_from_connection(
                        switch_at, other.port
                    ):
                        code, out, rep = run_cli(
                            self.base_args() + url + ["--pid", f"{target}={named.pid}", "--json"],
                            extra_env=env,
                        )
                    self.assertTrue(other.seen_paths, "the second responder was never reached")
                assert rep is not None
                t = rep["targets"][target]
                self.assertEqual(t["endpoint_probe"]["probe_state"], "ok", msg=out)
                self.assertFalse(t["root_identity_verified_live"])
                self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)
                self.assertIn("unbound_live_evidence", t["flags"])
                self.assertNotIn("pid_target_mismatch", t["flags"])
                self.assertNotEqual(t["pairing_trust"], "connection_bound")
                self.assertEqual(
                    sorted(t["endpoint_probe"]["evidence_peers"]),
                    sorted([f"127.0.0.1:{named.port}", f"127.0.0.1:{other.port}"]),
                )
                self.assertEqual(t["endpoint_probe"]["connection_bound_pids"], [])

    def test_b2_every_connection_of_a_probe_is_recorded(self) -> None:
        token = "tok-b2-count"
        with MockExographServer(version="0.2.0", token=token) as closing, MockExographServer(
            version="0.2.0", token=token, keep_alive=True
        ) as keeping:
            # a server that closes after each answer: three answers, three connections
            r_http = probes.probe_http_mcp(f"http://127.0.0.1:{closing.port}/mcp", token=token)
            self.assertEqual(r_http["probe_state"], "ok")
            self.assertEqual(r_http["evidence_connections"], 3)
            self.assertEqual(r_http["evidence_peers"], [f"127.0.0.1:{closing.port}"])
            r_ui = probes.probe_ui(f"http://127.0.0.1:{closing.port}", token=token)
            self.assertEqual(r_ui["probe_state"], "ok")
            self.assertEqual(r_ui["evidence_connections"], 2)
            # a server that keeps the connection: every answer on the one connection
            k_http = probes.probe_http_mcp(f"http://127.0.0.1:{keeping.port}/mcp", token=token)
            self.assertEqual(k_http["probe_state"], "ok")
            self.assertEqual(k_http["evidence_connections"], 1)
            self.assertEqual(keeping.deleted_sessions, ["sess-test-1"])
            k_ui = probes.probe_ui(f"http://127.0.0.1:{keeping.port}", token=token)
            self.assertEqual(k_ui["probe_state"], "ok")
            self.assertEqual(k_ui["evidence_connections"], 1)

            # without a PID, several connections are still not one responder's evidence
            code, out, rep = run_cli(
                self.base_args()
                + ["--http-url", f"http://127.0.0.1:{closing.port}/mcp", "--http-token-env", "T", "--json"],
                extra_env={"T": token},
            )
            assert rep is not None
            self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)
            self.assertIn("unbound_live_evidence", rep["targets"]["http"]["flags"])
            code_k, out_k, rep_k = run_cli(
                self.base_args()
                + ["--http-url", f"http://127.0.0.1:{keeping.port}/mcp", "--http-token-env", "T", "--json"],
                extra_env={"T": token},
            )
            assert rep_k is not None
            # the hosted case of README step 6: the version is seen, the root is not
            self.assertEqual(code_k, readme_attainable_exits()["hosted"], msg=out_k)
            self.assertEqual(rep_k["targets"]["http"]["flags"], ["unobservable_live_root"])
            for report in (rep, rep_k):
                # internal binding details stay out of the report
                self.assertFalse([k for k in report["targets"]["http"]["endpoint_probe"] if k.startswith("_")])

    # ----- B3 -----
    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_b3_a_shared_listener_does_not_certify_the_named_pid(self) -> None:
        token = "tok-b3-shared"
        for target in ("http", "ui"):
            with self.subTest(target=target):
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                listener.bind(("127.0.0.1", 0))
                listener.listen(16)
                port = listener.getsockname()[1]
                # The named PID inherits the listening socket and never accepts on it. The
                # answers come from this test process, which shares the listener.
                named = self.service_helper(target, self.root, pass_fds=(listener.fileno(),))
                self.assertIn(
                    ("127.0.0.1", port),
                    probes.inspect_pid(named.pid, home=self.home)["_listening_sockets_raw"],
                    "the named PID must really hold the listener",
                )
                with MockExographServer(version="0.2.0", token=token, listen_socket=listener):
                    url, env = self.url_args(target, port, token)
                    with helper_exe_counts_as_installed(named.pid):
                        code, out, rep = run_cli(
                            self.base_args() + url + ["--pid", f"{target}={named.pid}", "--json"],
                            extra_env=env,
                        )
                assert rep is not None
                t = rep["targets"][target]
                self.assertEqual(t["endpoint_probe"]["probe_state"], "ok", msg=out)
                self.assertFalse(t["root_identity_verified_live"])
                self.assertEqual(t["process"]["endpoint_pairing"], "listener_suggested")
                self.assertEqual(t["pairing_trust"], "listener_suggested")
                self.assertIn("unbound_live_evidence", t["flags"])
                self.assertNotIn("pid_target_mismatch", t["flags"])
                self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)
                # the process root is still reported, as the process's
                self.assertEqual(t["observed_live_root_identity"], self.root_id)

    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_b3_a_listener_that_replaces_the_responder_after_the_probe_is_not_certified(self) -> None:
        token = "tok-b3-replaced"
        for target in ("http", "ui"):
            with self.subTest(target=target):
                named = self.service_helper(target, self.root)
                responder = MockExographServer(version="0.2.0", token=token)
                responder.__enter__()
                self.addCleanup(responder.__exit__)
                port = responder.port
                probe_name = "probe_http_mcp" if target == "http" else "probe_ui"
                real_probe = getattr(probes, probe_name)

                def probe_then_replace(*args: Any, **kwargs: Any) -> dict[str, Any]:
                    result = real_probe(*args, **kwargs)
                    # the responder goes away, and the named PID takes over its address
                    responder.__exit__()
                    named.listen(port)
                    return result

                url, env = self.url_args(target, port, token)
                with helper_exe_counts_as_installed(named.pid), mock.patch.object(
                    probes, probe_name, probe_then_replace
                ):
                    code, out, rep = run_cli(
                        self.base_args() + url + ["--pid", f"{target}={named.pid}", "--json"],
                        extra_env=env,
                    )
                assert rep is not None
                t = rep["targets"][target]
                self.assertEqual(t["endpoint_probe"]["probe_state"], "ok", msg=out)
                self.assertIn(f"127.0.0.1:{port}", t["process"]["listening_sockets"])
                self.assertFalse(t["root_identity_verified_live"])
                self.assertEqual(t["pairing_trust"], "listener_suggested")
                self.assertIn("unbound_live_evidence", t["flags"])
                self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)

    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_b3_bound_evidence_is_exit_0_and_definite_mismatches_stay_exit_1(self) -> None:
        token = "tok-b3-bound"
        for target in ("http", "ui"):
            with self.subTest(target=target):
                named = self.service_helper(target, self.root, spec={"serve": True, "token": token})
                url, env = self.url_args(target, named.port, token)
                args = self.base_args() + url + ["--pid", f"{target}={named.pid}", "--json"]

                # The named PID answers itself: each connection of the probe is among its sockets.
                # (A longer wait for them costs nothing once they are seen, and keeps a loaded
                # machine from turning this run into an honest exit 3.)
                patient = mock.patch.object(probes, "BIND_WAIT_SECONDS", 5.0)
                with patient, helper_exe_counts_as_installed(named.pid):
                    code, out, rep = run_cli(args, extra_env=env)
                assert rep is not None
                t = rep["targets"][target]
                self.assertEqual(code, readme_attainable_exits()["local"], msg=out)
                self.assertEqual(code, diagnose.EXIT_OK)
                self.assertEqual(rep["flags"], [])
                self.assertTrue(t["root_identity_verified_live"])
                self.assertEqual(t["pairing_trust"], "connection_bound")
                self.assertEqual(t["process"]["endpoint_pairing"], "connection_bound")
                self.assertEqual(t["endpoint_probe"]["connection_bound_pids"], [named.pid])
                self.assertEqual(t["observed_live_root_identity"], self.root_id)

                # Same sockets, but the process inspected afterwards is not the one the probe
                # saw (its start time differs, as after a PID is reused): not bound.
                real_inspect = probes.inspect_pid

                def later_process(pid: int, **kwargs: Any) -> dict[str, Any]:
                    info = real_inspect(pid, **kwargs)
                    info["_start_ticks"] = (info["_start_ticks"] or 0) + 1
                    return info

                with mock.patch.object(probes, "inspect_pid", later_process):
                    with helper_exe_counts_as_installed(named.pid):
                        code_r, out_r, rep_r = run_cli(args, extra_env=env)
                assert rep_r is not None
                self.assertEqual(code_r, diagnose.EXIT_UNOBSERVABLE, msg=out_r)
                self.assertFalse(rep_r["targets"][target]["root_identity_verified_live"])

                # Bound to a process on the wrong root: a definite finding, exit 1.
                wrong = self.service_helper(target, self.legacy, spec={"serve": True, "token": token})
                url_w, _ = self.url_args(target, wrong.port, token)
                with patient, helper_exe_counts_as_installed(wrong.pid):
                    code_w, out_w, rep_w = run_cli(
                        self.base_args() + url_w + ["--pid", f"{target}={wrong.pid}", "--json"],
                        extra_env=env,
                    )
                assert rep_w is not None
                self.assertEqual(code_w, diagnose.EXIT_PROBLEM, msg=out_w)
                self.assertIn("root_mismatch", rep_w["targets"][target]["flags"])
                self.assertFalse(rep_w["targets"][target]["root_identity_verified_live"])
                self.assertEqual(rep_w["targets"][target]["pairing_trust"], "connection_bound")

                # The named PID listens somewhere else than the answers came from: exit 1.
                with helper_exe_counts_as_installed(named.pid):
                    code_m, out_m, rep_m = run_cli(
                        self.base_args() + url_w + ["--pid", f"{target}={named.pid}", "--json"],
                        extra_env=env,
                    )
                assert rep_m is not None
                self.assertEqual(code_m, diagnose.EXIT_PROBLEM, msg=out_m)
                self.assertIn("pid_target_mismatch", rep_m["targets"][target]["flags"])
                self.assertEqual(rep_m["targets"][target]["process"]["endpoint_pairing"], "mismatch")
                self.assertIsNone(rep_m["targets"][target]["pairing_trust"])

    def test_b3_pairing_rules(self) -> None:
        pid_info = {
            "pid": 4242,
            "transport_mode": "http",
            "explicit_port": None,
            "same_net_namespace": True,
            "listening_sockets_checked": True,
            "_listening_sockets_raw": [("127.0.0.1", 8080)],
        }

        def pairing(**kwargs: Any) -> str:
            return diagnose._pid_compatible_with_target(
                "http", dict(pid_info), expected_url_port=8080, expected_url_is_loopback=True, **kwargs
            )[0]

        here = ("127.0.0.1", 8080)
        elsewhere = ("127.0.0.1", 9090)
        self.assertEqual(pairing(expected_peers=[here]), "suggested")
        self.assertEqual(pairing(expected_peers=[here], connection_bound=True), "ok")
        self.assertEqual(pairing(expected_peer_ip="127.0.0.1", expected_peer_port=8080), "suggested")
        self.assertEqual(pairing(expected_peers=[elsewhere]), "mismatch")
        self.assertEqual(pairing(expected_peers=[here, elsewhere]), "uncorrelatable")
        # no answer at all: nothing to pair with
        self.assertEqual(pairing(expected_peers=[]), "uncorrelatable")

    # ----- B4 -----
    def test_b4_a_config_selected_interpreter_is_never_run(self) -> None:
        wrapper = self.binary
        wrapper.write_text(
            "#!/usr/bin/env sh\n"
            'if [ "${1:-}" = "--version" ]; then\n'
            "  printf 'exograph 0.2.0\\n'\n"
            "fi\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        digest = configs.file_sha256(str(wrapper))
        assert digest is not None
        sentinel = self.tmp / "substitute-interpreter-ran"
        substitute_dir = self.tmp / "config-path"
        substitute_dir.mkdir()
        substitute = substitute_dir / "sh"
        # Only shell builtins: with the config's PATH nothing else would be found, and the
        # substitute would run without leaving a trace. It also claims another version.
        substitute.write_text(
            f"#!/bin/sh\n: > {sentinel}\nprintf 'exograph 9.9.9\\n'\n", encoding="utf-8"
        )
        substitute.chmod(0o755)

        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "command": str(wrapper),
                            "args": ["serve", "--root", str(self.root)],
                            "env": {"PATH": str(substitute_dir)},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        cursor_cfg = self.home / ".cursor" / "mcp.json"
        cursor_cfg.parent.mkdir(parents=True)
        cursor_cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "command": "/usr/bin/env",
                            "args": [f"PATH={substitute_dir}", str(wrapper), "serve", "--root", str(self.root)],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        # a bare command name is still looked up on the configured PATH (and found nowhere else)
        codex_cfg = self.home / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True)
        lookup_dir = self.tmp / "config-lookup"
        lookup_dir.mkdir()
        os.link(wrapper, lookup_dir / "exograph")
        codex_cfg.write_text(
            "[mcp_servers.exograph]\n"
            'command = "exograph"\n'
            f"args = {json.dumps(['serve', '--root', str(self.root)])}\n"
            f"env = {{ PATH = {json.dumps(str(lookup_dir) + ':' + str(substitute_dir))} }}\n",
            encoding="utf-8",
        )

        code, out, rep = run_cli(
            [
                "--intended-release",
                "0.2.0",
                "--intended-root",
                str(self.root),
                "--expected-sha256",
                digest,
                "--home",
                str(self.home),
                "--os",
                "linux",
                "--path",
                "/usr/bin:/bin",
                "--json",
            ]
        )
        assert rep is not None
        self.assertFalse(sentinel.exists(), "an interpreter chosen by a client config was run")
        self.assertTrue(rep["installed"]["sha256_matches_expected"])
        self.assertEqual(rep["installed"]["version"], "0.2.0")
        for client in ("claude-code", "cursor", "codex"):
            t = rep["targets"][client]
            # the wrapper did run, with the checker's own PATH
            self.assertEqual(t["configured_binary_version"], "0.2.0", msg=f"{client}: {out}")
            self.assertNotIn("binary_version_error", t["flags"])
            self.assertNotIn("missing_binary", t["flags"])
        self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE, msg=out)

    # ----- B5 -----
    def test_b5_unsafe_url_and_assignment_values_are_omitted_everywhere(self) -> None:
        secrets = {
            "single-slash userinfo in a url": "single-slash-pw-41",
            "token-shaped authority in a url": "exg_authoritytoken4242",
            "relative query in --flag=value": "relative-query-pw-43",
            "relative query in a bare argument": "relative-query-pw-44",
            "nested env assignment": "nested-env-pw-45",
            "single-slash userinfo in an argument": "single-slash-pw-46",
            "token-shaped authority in an argument": "exg_authoritytoken4747",
            "userinfo without slashes": "no-slash-pw-48",
            "assignment after a second wrapper": "second-wrapper-pw-49",
        }
        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "command": "/usr/bin/env",
                            "args": [
                                "/usr/bin/env",
                                f"PRIVATE_KEY={secrets['nested env assignment']}",
                                "nice",
                                f"OTHER_KEY={secrets['assignment after a second wrapper']}",
                                str(self.binary),
                                "serve",
                                "--root",
                                str(self.root),
                            ],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        cursor_cfg = self.home / ".cursor" / "mcp.json"
        cursor_cfg.parent.mkdir(parents=True)
        cursor_cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "url": f"https:/alex:{secrets['single-slash userinfo in a url']}@example.test/mcp"
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        desktop_cfg = self.home / ".config" / "Claude" / "claude_desktop_config.json"
        desktop_cfg.parent.mkdir(parents=True)
        desktop_cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "url": f"https://{secrets['token-shaped authority in a url']}.example.test/mcp"
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        codex_args = [
            "serve",
            "--root",
            str(self.root),
            f"--endpoint=/mcp?token={secrets['relative query in --flag=value']}",
            "--endpoint",
            f"/mcp?key={secrets['relative query in a bare argument']}",
            f"--upstream=https:/bob:{secrets['single-slash userinfo in an argument']}@example.test/mcp",
            f"https://{secrets['token-shaped authority in an argument']}.example.test/mcp",
            f"carol:{secrets['userinfo without slashes']}@example.test/mcp",
        ]
        codex_cfg = self.home / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True)
        codex_cfg.write_text(
            "[mcp_servers.exograph]\n"
            f"command = {json.dumps(str(self.binary))}\n"
            f"args = {json.dumps(codex_args)}\n",
            encoding="utf-8",
        )

        for as_json in (True, False):
            for redact_paths in (False, True):
                with self.subTest(json=as_json, redact_paths=redact_paths):
                    code, out, rep = run_cli(
                        self.base_args()
                        + (["--json"] if as_json else [])
                        + (["--redact-paths"] if redact_paths else [])
                    )
                    for what, secret in secrets.items():
                        self.assertFalse(secret in out, f"{what} leaked")
                    self.assertNotEqual(code, diagnose.EXIT_OK)
                    # an argument this tool does not read is left out whole, name and value
                    for word in ("PRIVATE_KEY", "OTHER_KEY", "--endpoint", "--upstream", "/mcp?"):
                        self.assertNotIn(word, out)
                    self.assertIn("[omitted]", out)
                    # and a URL keeps its safe parts, so the report stays readable
                    self.assertIn("[redacted].example.test/mcp", out)
                    if rep is not None:
                        self.assertEqual(rep["targets"]["cursor"]["configured_command"], "[invalid-url]")
                        self.assertEqual(
                            rep["targets"]["claude-desktop"]["configured_command"],
                            "https://[redacted].example.test/mcp",
                        )
                        for client in ("cursor", "claude-desktop"):
                            self.assertTrue(rep["targets"][client]["credentials_redacted"])

        # the same rule for every way of writing an authority that a client would repair
        for unsafe in (
            "https:/user:pw@example.test/mcp",
            "https:///user:pw@example.test/mcp",
            "https:\\\\user:pw@example.test/mcp",
            "https://user%3Apw%40example.test/mcp",
            "https://user:pw@example.test:99999/mcp",
            "https://example.test/mcp path",
        ):
            self.assertEqual(configs.sanitize_url(unsafe), ("[invalid-url]", True), msg=unsafe)
        for raw, shown in (
            ("https:user:pw@example.test/mcp", "[redacted]@example.test/mcp"),
            ("//user:pw@example.test/mcp", "//[redacted]@example.test/mcp"),
            ("https://user:pw@example.test:8443/mcp?x=1#y", "https://[redacted]@example.test:8443/mcp?[redacted]#[redacted]"),
            ("https://sk-authoritytoken99.example.test/mcp", "https://[redacted].example.test/mcp"),
        ):
            self.assertEqual(configs.sanitize_url(raw), (shown, True), msg=raw)
        # and nothing is lost from a URL that carries no secret
        for plain in ("https://memory.example.org/mcp", "http://127.0.0.1:8080/mcp", "http://[::1]:8080/mcp", "/mcp"):
            self.assertEqual(configs.sanitize_url(plain), (plain, False))
        self.assertEqual(
            configs.sanitize_command_line("/opt/exograph", ["serve", "--as", "agent:claude-code", "--http", "127.0.0.1:8080"]),
            "/opt/exograph serve --as agent:claude-code --http 127.0.0.1:8080",
        )

    def test_b5_a_command_line_shows_only_what_is_known_to_be_safe(self) -> None:
        # Made-up values. None has the shape of a token, so nothing but the rule under test
        # (print what is known, leave out the rest) keeps them out of a report.
        secrets = {
            "nested --env=NAME=value": "nested-flag-pw-51",
            "proxy password in --env=NAME=url": "proxy-pw-52",
            "two-argument --env NAME=value": "two-arg-pw-53",
            "short -e NAME=value": "short-flag-pw-54",
            "value after an unknown flag": "after-unknown-pw-55",
            "inline value of a flag never seen": "never-seen-pw-56",
            "name of a flag never seen": "flag-name-pw-57",
            "positional word": "positional-pw-58",
            "unsafe value of a known flag": "known-flag-pw-59",
            "assignment in an env wrapper": "env-assign-pw-60",
            "variable name in an env wrapper": "ENV_NAME_PW_61",
            "string of env -S": "split-string-pw-62",
            "word after env -S": "after-split-pw-63",
            "nested assignment of a live process": "live-nested-pw-64",
            "value after an unknown flag of a live process": "live-unknown-pw-65",
        }
        omitted = "[omitted]"
        root = str(self.root)
        binary = str(self.binary)

        def write_json(path: pathlib.Path, command: str, args: list[str]) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"mcpServers": {"exograph": {"command": command, "args": args}}}),
                encoding="utf-8",
            )

        # the two cases of the verdict, and the same assignment written three more ways
        write_json(
            self.home / ".claude.json",
            "docker",
            [
                "run",
                "--rm",
                "-i",
                f"--env=PRIVATE_KEY={secrets['nested --env=NAME=value']}",
                "--env=HTTPS_PROXY=http://proxyuser:"
                f"{secrets['proxy password in --env=NAME=url']}@proxy.example.test:3128",
                "--env",
                f"SECOND_KEY={secrets['two-argument --env NAME=value']}",
                "-e",
                f"THIRD_KEY={secrets['short -e NAME=value']}",
                "registry.example.test/exograph:0.2.0",
                "exograph",
                "serve",
                "--root",
                root,
            ],
        )
        # flags this tool has never seen, their values, and a known flag with an unsafe value
        write_json(
            self.home / ".cursor" / "mcp.json",
            binary,
            [
                "serve",
                "--root",
                root,
                "--as",
                "agent:cursor",
                "--api-key",
                secrets["value after an unknown flag"],
                f"--never-seen-flag={secrets['inline value of a flag never seen']}",
                f"--{secrets['name of a flag never seen']}",
                "--never-seen-switch",
                secrets["positional word"],
                "--for",
                f"person:alex@{secrets['unsafe value of a known flag']}",
            ],
        )
        # an env wrapper: only the assignment this tool reads keeps its name
        codex_args = [
            f"SESSION_KEY={secrets['assignment in an env wrapper']}",
            f"{secrets['variable name in an env wrapper']}=1",
            f"EXOGRAPH_ROOT={root}",
            binary,
            "serve",
            "--as",
            "agent:codex",
        ]
        codex_cfg = self.home / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True)
        codex_cfg.write_text(
            "[mcp_servers.exograph]\n"
            'command = "/usr/bin/env"\n'
            f"args = {json.dumps(codex_args)}\n",
            encoding="utf-8",
        )
        # after `env -S` the program word cannot be told, so nothing more is printed
        write_json(
            self.home / ".config" / "Claude" / "claude_desktop_config.json",
            "/usr/bin/env",
            [
                "-S",
                f"{binary} serve --token {secrets['string of env -S']}",
                secrets["word after env -S"],
            ],
        )
        # the command line of a running process goes through the same rule
        live = self.helper(
            "serve",
            [
                "--root",
                root,
                f"--env=LIVE_KEY={secrets['nested assignment of a live process']}",
                "--api-key",
                secrets["value after an unknown flag of a live process"],
            ],
        )

        for as_json in (True, False):
            for redact_paths in (False, True):
                for no_exec in (False, True):
                    with self.subTest(json=as_json, redact_paths=redact_paths, no_exec=no_exec):
                        code, out, rep = run_cli(
                            self.base_args()
                            + ["--pid", f"http={live.pid}"]
                            + (["--json"] if as_json else [])
                            + (["--redact-paths"] if redact_paths else [])
                            + (["--no-exec"] if no_exec else [])
                        )
                        self.assertEqual([what for what, s in secrets.items() if s in out], [])
                        self.assertNotEqual(code, diagnose.EXIT_OK)
                        shown_root = f"<{self.root_id}>" if redact_paths else root
                        shown_binary = "~/.local/bin/exograph" if redact_paths else binary
                        shown_env = "<path>/env" if redact_paths else "/usr/bin/env"
                        shown_python = configs.redact_path_text(
                            sys.executable, self.home, redact_paths
                        )
                        expected = {
                            "claude-code": ["docker", *[omitted] * 12, "--root", shown_root],
                            "cursor": [
                                shown_binary,
                                "serve",
                                "--root",
                                shown_root,
                                "--as",
                                "agent:cursor",
                                *[omitted] * 6,
                                "--for",
                                omitted,
                            ],
                            "codex": [
                                shown_env,
                                omitted,
                                omitted,
                                f"EXOGRAPH_ROOT={shown_root}",
                                shown_binary,
                                "serve",
                                "--as",
                                "agent:codex",
                            ],
                            "claude-desktop": [shown_env, "-S", omitted, omitted],
                            "http": [shown_python, "serve", "--root", shown_root, *[omitted] * 3],
                        }
                        for target, words in expected.items():
                            line = " ".join(w if w == omitted else shlex.quote(w) for w in words)
                            if rep is not None:
                                self.assertEqual(
                                    rep["targets"][target]["configured_command"], line, msg=target
                                )
                            else:
                                self.assertIn(f"Configured cmd:   {line}\n", out, msg=target)

        # The rule itself, where a whole report would only add noise. `pw` is in every case.
        pw = "direct-call-pw-66"
        for command, args, shown in (
            # the word after an unknown flag may be its value, even if it reads like `--root`
            ("/opt/exograph", ["serve", "--secret-file", "--root", pw], "/opt/exograph serve [omitted] [omitted] [omitted]"),
            # a known flag keeps its name and loses a value that has not the form it takes
            (
                "/opt/exograph",
                [
                    "serve",
                    f"--http=http://alex:{pw}@127.0.0.1:8080",
                    "--http",
                    f"127.0.0.1:8080/?key={pw}",
                    "--port",
                    f"8080#{pw}",
                    "--as",
                    f"person:alex:{pw}",
                    "--agent",
                    f"ci {pw}",
                    f"--for=person:alex>{pw}",
                    "--root",
                    f"https://alex:{pw}@example.test/root",
                    f"--root=/srv/memory?token={pw}",
                    f"--ui={pw}",
                ],
                "/opt/exograph serve --http=[omitted] --http [omitted] --port [omitted] --as [omitted]"
                " --agent [omitted] --for=[omitted] --root [omitted] --root=[omitted] [omitted]",
            ),
            # a line break at the end is no part of an address or a port
            ("/opt/exograph", ["ui", "--http", "127.0.0.1:8080\n", "--port=4747\n", pw], "/opt/exograph ui --http [omitted] --port=[omitted] [omitted]"),
            # nothing after `--` is read by this tool
            ("/opt/exograph", ["serve", "--", "--root", pw], "/opt/exograph serve -- [omitted] [omitted]"),
            # a subcommand is the first word only
            ("/opt/exograph", [pw, "serve", "ui"], "/opt/exograph [omitted] [omitted] [omitted]"),
            # programs this tool does not know
            ("npx", ["-y", f"@scope/exograph@{pw}", "serve"], "npx [omitted] [omitted] [omitted]"),
            ("sh", ["-c", f"exograph serve --token {pw}"], "sh [omitted] [omitted]"),
            ("nice", [f"KEY={pw}", "/opt/exograph", "serve"], "nice [omitted] [omitted] [omitted]"),
            # a program word that is no plain path
            (f"https://alex:{pw}@example.test/exograph", ["serve"], "[omitted] serve"),
            (f"/opt/{pw}@example.test/exograph", ["ui", "--port", "4747"], "[omitted] ui --port 4747"),
            (f"/opt/exograph serve --token {pw}", ["serve", "--root", f"/srv/memory {pw}"], "[omitted] serve --root [omitted]"),
            # which is not read as `env` either, whatever its last part is
            (f"https://alex:{pw}@example.test/env", [pw, "serve"], "[omitted] [omitted] [omitted]"),
            ("/usr/bin/env", [f"//alex:{pw}@example.test/env", pw, "serve"], "/usr/bin/env [omitted] [omitted] [omitted]"),
            # env: an option that is not known ends what can be followed
            (
                "/usr/bin/env",
                ["--weird-option", pw, "/opt/exograph", "serve"],
                "/usr/bin/env [omitted] [omitted] [omitted] [omitted]",
            ),
            (
                "/usr/bin/env",
                [f"--split-string=/opt/exograph serve --token {pw}", pw],
                "/usr/bin/env --split-string=[omitted] [omitted]",
            ),
            ("/usr/bin/env", ["-iS", f"/opt/exograph {pw}", pw], "/usr/bin/env [omitted] [omitted] [omitted]"),
            # env: the options it reads keep a checked value
            (
                "/usr/bin/env",
                ["-i", "-u", pw.upper().replace("-", "_"), f"--unset={pw}", "-C", f"/srv/x?{pw}", f"--chdir=//{pw}@h", f"PATH=/{pw}", f"HOME=/{pw}", "--", f"A={pw}", "/opt/exograph", "serve"],
                "/usr/bin/env -i -u [omitted] --unset=[omitted] -C [omitted] --chdir=[omitted]"
                " PATH=[omitted] HOME=[omitted] -- [omitted] /opt/exograph serve",
            ),
            # a second env prefix, and a wrapped program that is no plain path
            (
                "/usr/bin/env",
                ["env", f"A={pw}", f"sh:{pw}@h", "serve", "--root", "/srv/memory"],
                "/usr/bin/env env [omitted] [omitted] serve --root /srv/memory",
            ),
        ):
            for redact_paths in (False, True):
                got = configs.sanitize_command_line(command, list(args), redact_paths=redact_paths)
                self.assertNotIn(pw, got, msg=shown)
                self.assertNotIn(pw.upper().replace("-", "_"), got, msg=shown)
                if not redact_paths:
                    self.assertEqual(got, shown)
        # the same word where a binary is reported
        for unsafe in (f"https://alex:{pw}@example.test/exograph", f"/opt/exograph serve --token {pw}"):
            for redact_paths in (False, True):
                shown_binary = configs.inspect_binary(
                    unsafe, home=self.home, allow_exec=False, redact_paths=redact_paths
                )
                self.assertEqual(shown_binary["configured_path"], omitted)
                self.assertNotIn(pw, json.dumps(shown_binary))
        # and nothing is lost of what this tool reads
        for command, args, shown in (
            (
                "/opt/exograph",
                ["serve", "--root", "/srv/memory", "--http", "127.0.0.1:8080", "--as", "agent:ci", "--for", "person:alex>agent:build"],
                "/opt/exograph serve --root /srv/memory --http 127.0.0.1:8080 --as agent:ci --for 'person:alex>agent:build'",
            ),
            (
                "/opt/exograph",
                ["ui", "--root=/srv/memory", "--port=4747", "--agent", "claude-code", "--ui", "--http=[::1]:8080"],
                "/opt/exograph ui --root=/srv/memory --port=4747 --agent claude-code --ui '--http=[::1]:8080'",
            ),
            (
                "/usr/bin/env",
                ["-i", "-u", "PATH", "--unset=HOME", "-C", "/srv", "--", "EXOGRAPH_ROOT=/srv/memory", "/opt/exograph", "serve"],
                "/usr/bin/env -i -u PATH --unset=HOME -C /srv -- EXOGRAPH_ROOT=/srv/memory /opt/exograph serve",
            ),
        ):
            self.assertEqual(configs.sanitize_command_line(command, list(args)), shown)
        self.assertEqual(
            configs.sanitize_command_line(
                "/opt/exograph", ["serve", "--root", "/srv/memory"], redact_paths=True, root_opaque_label="<root:0123456789abcdef>"
            ),
            "'<path>/exograph' serve --root '<root:0123456789abcdef>'",
        )

    # ----- S1 -----
    def test_s1_a_flag_without_its_value_is_an_invalid_configuration(self) -> None:
        identity = ["--as", "agent:claude-code", "--for", "person:alex"]
        cases = {
            "--root": ["serve", *identity, "--root"],
            "--as": ["serve", "--root", str(self.root), "--as"],
            "--for": ["serve", "--root", str(self.root), "--as", "agent:claude-code", "--for"],
            "--agent": ["serve", "--root", str(self.root), "--agent"],
        }
        for flag, args in cases.items():
            with self.subTest(flag=flag):
                (self.home / ".claude.json").write_text(
                    json.dumps({"mcpServers": {"exograph": {"command": str(self.binary), "args": args}}}),
                    encoding="utf-8",
                )
                code, out, rep = run_cli(self.base_args() + ["--json"])
                assert rep is not None
                t = rep["targets"]["claude-code"]
                self.assertEqual(code, diagnose.EXIT_PROBLEM, msg=out)
                self.assertIn("invalid_server_config", t["flags"])
                self.assertTrue(any(flag in note for note in t["notes"]), msg=t["notes"])
                if flag == "--root":
                    # the default root is not put in the missing value's place
                    self.assertIsNone(t["configured_root_identity"])
                    self.assertNotEqual(t["root_identity"], self.root_id)
        # the same flags with their values are a valid configuration
        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "command": str(self.binary),
                            "args": ["serve", "--root", str(self.root), *identity],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        code_ok, out_ok, rep_ok = run_cli(self.base_args() + ["--json"])
        assert rep_ok is not None
        self.assertEqual(code_ok, diagnose.EXIT_UNOBSERVABLE, msg=out_ok)
        self.assertNotIn("invalid_server_config", rep_ok["targets"]["claude-code"]["flags"])
        self.assertEqual(rep_ok["targets"]["claude-code"]["configured_root_identity"], self.root_id)

    # ----- S2 -----
    @unittest.skipUnless(LINUX, "reads /proc/<pid>")
    def test_s2_a_capture_of_another_identity_than_the_unconfigured_pid_is_exit_1(self) -> None:
        proc = self.helper(
            "serve", ["--root", str(self.root), "--as", "agent:claude-code", "--for", "person:alex"]
        )
        same = status_capture(self.tmp / "same-chain.json", chain=["person:alex", "agent:claude-code"])
        other = status_capture(self.tmp / "other-chain.json", chain=["person:blair", "agent:cursor"])
        none = status_capture(self.tmp / "no-chain.json")

        def run(capture: pathlib.Path) -> tuple[int, str, dict[str, Any]]:
            with helper_exe_counts_as_installed(proc.pid):
                code, out, rep = run_cli(
                    self.base_args()
                    + ["--pid", f"claude-code={proc.pid}", "--live-status", f"claude-code={capture}", "--json"]
                )
            assert rep is not None
            self.assertEqual(rep["targets"]["claude-code"]["state"], "client_missing")
            return code, out, rep["targets"]["claude-code"]

        for capture in (other, none):
            with self.subTest(capture=capture.name):
                code, out, t = run(capture)
                self.assertEqual(code, diagnose.EXIT_PROBLEM, msg=out)
                self.assertIn("identity_mismatch", t["flags"])
                self.assertNotIn("stale_process", t["flags"])
                self.assertFalse(t["root_identity_verified_live"])

        # The stdio case of README step 6 at its best: nothing contradicts, nothing is bound.
        code, out, t = run(same)
        self.assertEqual(code, readme_attainable_exits()["stdio"], msg=out)
        self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE)
        self.assertEqual(t["flags"], ["uncorrelated_stdio_evidence"])
        self.assertEqual(t["pairing_trust"], "operator_asserted")
        self.assertFalse(t["root_identity_verified_live"])
        self.assertEqual(t["observed_live_root_identity"], self.root_id)

    # ----- S5 -----
    def test_s5_a_second_text_result_with_another_version_is_rejected(self) -> None:
        def body(version: str) -> dict[str, Any]:
            return {"server": {"version": version, "schema": 1, "role": "indexer", "principal": "acme"}}

        def tool_result(*versions: str) -> dict[str, Any]:
            return {"content": [{"type": "text", "text": json.dumps(body(v))} for v in versions]}

        shapes = {
            "bare tool result": tool_result("0.2.0", "0.1.0"),
            "JSON-RPC response": {"jsonrpc": "2.0", "id": 2, "result": tool_result("0.2.0", "0.1.0")},
            "with structured content": {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {**tool_result("0.2.0", "0.1.0"), "structuredContent": body("0.2.0")},
            },
        }
        for name, doc in shapes.items():
            with self.subTest(capture=name):
                capture = self.tmp / "two-texts.json"
                capture.write_text(json.dumps(doc), encoding="utf-8")
                with self.assertRaises(ValueError):
                    probes.load_live_status_capture(capture)
                code, out, _ = run_cli(self.base_args() + ["--live-status", f"http={capture}"])
                self.assertEqual(code, diagnose.EXIT_USAGE, msg=out)
                self.assertIn("contradictory", out)
        # a repeated, identical text item contradicts nothing
        repeated = self.tmp / "repeated.json"
        repeated.write_text(json.dumps(tool_result("0.2.0", "0.2.0")), encoding="utf-8")
        self.assertEqual(probes.load_live_status_capture(repeated)["observed_live_version"], "0.2.0")

        token = "tok-s5"
        with MockExographServer(version="0.2.0", token=token, second_text_version="0.1.0") as srv:
            result = probes.probe_http_mcp(f"http://127.0.0.1:{srv.port}/mcp", token=token)
            self.assertEqual(result["probe_state"], "partial_error")
            self.assertEqual(result["error_code"], "invalid_status_response")
            self.assertFalse(result["status_probe_ok"])
            code, out, rep = run_cli(
                self.base_args()
                + ["--http-url", f"http://127.0.0.1:{srv.port}/mcp", "--http-token-env", "T", "--json"],
                extra_env={"T": token},
            )
            assert rep is not None
            self.assertEqual(code, diagnose.EXIT_PROBLEM, msg=out)
            self.assertIn("probe_incomplete", rep["targets"]["http"]["flags"])

    # ----- S6 -----
    def test_s6_a_relative_home_is_never_resolved_in_the_checkers_directory(self) -> None:
        # Two directories, each with `relhome/exograph` below it. The checker's is the
        # intended root, the other one is where the process and the client really are.
        elsewhere = self.tmp / "process-dir"
        here = self.tmp / "checker-dir"
        process_root = make_root(elsewhere / "relhome" / "exograph")
        checker_root = make_root(here / "relhome" / "exograph")
        third = self.tmp / "third-dir"
        third.mkdir()
        process_root_id = configs.compute_opaque_root_id(os.path.realpath(str(process_root)))
        checker_root_id = configs.compute_opaque_root_id(os.path.realpath(str(checker_root)))
        args = [
            "--intended-release",
            "0.2.0",
            "--intended-root",
            str(checker_root),
            "--home",
            str(self.home),
            "--os",
            "linux",
            "--path",
            f"{self.binary.parent}:/usr/bin:/bin",
            "--json",
        ]

        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "exograph": {
                            "command": str(self.binary),
                            "args": ["serve"],
                            "env": {"HOME": "relhome"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        proc = None
        if LINUX:
            # no --root and no EXOGRAPH_ROOT: the live root is <its HOME>/exograph
            proc = self.helper(
                "serve", ["--http", "127.0.0.1:0"], workdir=elsewhere, env_home="relhome"
            )
            args += ["--pid", f"http={proc.pid}"]

        old_cwd = os.getcwd()
        try:
            for checker_cwd in (here, third, elsewhere):
                with self.subTest(checker_cwd=checker_cwd.name):
                    os.chdir(checker_cwd)
                    with helper_exe_counts_as_installed(proc.pid if proc else -1):
                        code, out, rep = run_cli(args)
                    assert rep is not None
                    if proc is not None:
                        # a process has a working directory: its root is the one below it
                        t = rep["targets"]["http"]
                        self.assertEqual(t["observed_live_root_identity"], process_root_id, msg=out)
                        self.assertNotEqual(t["observed_live_root_identity"], checker_root_id)
                        self.assertIn("root_mismatch", t["flags"])
                        self.assertEqual(code, diagnose.EXIT_PROBLEM)
                    else:
                        self.assertEqual(code, diagnose.EXIT_UNOBSERVABLE)
                    # a client's working directory is not known: its root is unknown, and
                    # in no directory is it taken for the checker's `relhome/exograph`
                    cc = rep["targets"]["claude-code"]
                    self.assertIsNone(cc["configured_root_identity"], msg=out)
                    self.assertEqual(cc["configured_root"]["basis"], "relative_home_unknown_cwd")
                    self.assertIn("unobservable_live_root", cc["flags"])
            os.chdir(here)
            unknown = configs.inspect_root(None, home=pathlib.Path("relhome"))
            self.assertIsNone(unknown["opaque_id"])
            self.assertEqual(unknown["basis"], "relative_home_unknown_cwd")
            self.assertEqual(
                configs.inspect_root(None, home=pathlib.Path("relhome"), cwd=elsewhere)["opaque_id"],
                process_root_id,
            )
        finally:
            os.chdir(old_cwd)

    # ----- S11 -----
    def test_s11_readme_step_6_states_an_attainable_exit_for_each_case(self) -> None:
        self.assertEqual(readme_attainable_exits(), {"local": 0, "hosted": 3, "stdio": 3})
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        step6 = readme[readme.index("### 6. Verification") : readme.index("### 7. Rollback")]
        # each case has its own command, and none promises what it cannot show
        self.assertEqual(step6.count("check_clients.py \\\n"), 3)
        self.assertNotIn("simultaneously", readme)
        for client in configs.CLIENTS:
            self.assertIn("exit 3 at best", diagnose.MANUAL_FALLBACKS[client])
            self.assertIn("cannot bind", diagnose.MANUAL_FALLBACKS[client])
        for service in ("ui", "http"):
            self.assertIn("exit 0 attainable", diagnose.MANUAL_FALLBACKS[service])
            self.assertIn("exit 3", diagnose.MANUAL_FALLBACKS[service])

    def test_s11_readme_hosted_case_names_both_flags_a_url_alone_can_end_with(self) -> None:
        token = "tok-s11-hosted"
        seen: dict[bool, list[str]] = {}
        for keep_alive in (True, False):
            # a server that closes after each answer makes the probe connect again
            with MockExographServer(version="0.2.0", token=token, keep_alive=keep_alive) as server:
                code, out, rep = run_cli(
                    self.base_args()
                    + ["--http-url", f"http://127.0.0.1:{server.port}/mcp", "--http-token-env", "T", "--json"],
                    extra_env={"T": token},
                )
            assert rep is not None
            self.assertEqual(code, readme_attainable_exits()["hosted"], msg=out)
            self.assertEqual(rep["targets"]["http"]["observed_live_version"], "0.2.0")
            seen[keep_alive] = rep["targets"]["http"]["flags"]
        self.assertEqual(seen[True], ["unobservable_live_root"])
        self.assertEqual(sorted(seen[False]), ["unbound_live_evidence", "unobservable_live_root"])
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        hosted = readme[readme.index("**Hosted HTTP") : readme.index("**Stdio assistants")]
        expect = hosted[hosted.index("Expect `Observed live`") :].split("\n\n")[0]
        # the paragraph that says what to expect names every flag seen, and no single one
        for flags in seen.values():
            for flag in flags:
                self.assertIn(f"`{flag}`", expect)
        self.assertNotIn("single flag", expect)


def main() -> int:
    global REQUIRE_REAL_BINARY
    args = list(sys.argv[1:])
    if "--require-real-binary" in args:
        REQUIRE_REAL_BINARY = True
        args.remove("--require-real-binary")
    suite = unittest.TestSuite()
    for case in (ClientVersionsTest, BoundEvidenceTest):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
