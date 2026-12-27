"""Warm-reader resolver parity across live access changes (stdio and HTTP MCP)."""

from dataclasses import replace
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time

from cases import (
    ALPHA,
    BARN,
    BARN_EDIT,
    BARN_HOURS,
    HTTP_INITIAL,
    HTTP_REPLACED,
    HTTP_RESTORED,
    HTTP_REVOKED,
    MID,
    OMEGA,
    ORG_EDIT,
    ORG_HOURS,
    SHED_EDIT,
    SHED_HOURS,
    TEAM,
    WARM_EDIT,
    WARM_FS_INITIAL,
    WARM_FS_REPLACED,
    WARM_FS_RESTORED,
    WARM_FS_VANISHED,
    config_for,
)
from checker import (
    Missing,
    check_ambiguous,
    check_links,
    check_no_leak,
    check_not_found,
    check_read,
    key,
    require,
)

PROTOCOL = "2025-06-18"
CALL_TIMEOUT = 15
START_TIMEOUT = 15
# exo_git::SETTLE_SECONDS is 3; wait past one full second margin so unmodified
# notes satisfy the timestamp conditions eligible for settled-body reuse (#949).
SETTLE_SECONDS = 4.2
HTTP_ADDR = re.compile(rb"over HTTP at http://(127\.0\.0\.1:[0-9]{1,5})/mcp\s")
ALLOWED_RESULT_KEYS = frozenset({"content", "structuredContent", "isError"})


def isolated_env(home):
    return {
        "HOME": str(home),
        "TMPDIR": str(home),
        "PATH": os.environ.get("PATH", ""),
    }


def write_config(root, ali_teams=("shed",)):
    target = root / "exograph.toml"
    tmp = root / "exograph.toml.new"
    tmp.write_text(config_for(ali_teams), encoding="utf-8")
    os.replace(tmp, target)


def write_notes(root, notes):
    for note in notes:
        path = root / "vaults" / note.vault / note.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(note.text.encode())


def sync_root(binary, root, env):
    try:
        proc = subprocess.run(
            [str(binary), "sync", "--root", str(root), "--no-fetch"],
            cwd=root,
            env=env,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=CALL_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Missing(type(exc).__name__) from None
    require(proc.returncode == 0, "sync failed")


def clean_call(binary, root, env, reader, tool, args):
    cmd = [
        str(binary),
        "call",
        "--root",
        str(root),
        "--as",
        "person:" + reader,
        tool,
        json.dumps(args),
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            env=env,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=CALL_TIMEOUT,
        )
        reply = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise Missing(type(exc).__name__) from None
    require(proc.returncode in (0, 1) and isinstance(reply, dict), "call status")
    return proc.returncode == 0, reply, proc.stderr.decode("utf-8", errors="replace")


def unpack_tool_result(result):
    require(isinstance(result, dict), "tool result")
    require(set(result).issubset(ALLOWED_RESULT_KEYS), "unexpected result keys")
    is_error = result.get("isError", False)
    require(type(is_error) is bool, "isError")
    body = result.get("structuredContent")
    content = result.get("content")
    require(isinstance(body, dict) and isinstance(content, list) and len(content) == 1, "content")
    block = content[0]
    require(isinstance(block, dict) and set(block) == {"type", "text"} and block["type"] == "text", "text block")
    require(isinstance(block["text"], str), "text block")
    try:
        text_body = json.loads(block["text"])
    except ValueError as exc:
        raise Missing(type(exc).__name__) from None
    require(key(text_body) == key(body), "structuredContent mismatch")
    return not is_error, body


def validate_session_id(headers):
    require("mcp-session-id" in headers, "http session id")
    sid = headers["mcp-session-id"]
    require(
        isinstance(sid, str) and bool(sid) and sid == sid.strip() and not any(ch.isspace() for ch in sid),
        "http session id",
    )
    return sid


def read_response_bounded(resp, conn, deadline, chunk_size=8192):
    """Read an HTTP response body under an overall wall-clock deadline."""
    chunks = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Missing("http timeout")
        if conn.sock is not None:
            conn.sock.settimeout(remaining)
        try:
            chunk = resp.read(chunk_size)
        except (OSError, http.client.HTTPException) as exc:
            raise Missing(type(exc).__name__) from None
        if not chunk:
            break
        chunks.append(chunk)
    if time.monotonic() > deadline:
        raise Missing("http timeout")
    return b"".join(chunks).decode("utf-8", errors="replace")


class StdioSession:
    """One persistent `exograph serve` MCP session over stdio."""

    def __init__(self, binary, root, env, reader):
        self._log = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            [str(binary), "serve", "--root", str(root), "--as", "person:" + reader],
            cwd=root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
        )
        self._next_id = 1
        self._closed = False
        try:
            self._handshake()
        except Exception:
            self.close(allow_error=True)
            raise

    def _send(self, message):
        try:
            self.proc.stdin.write((json.dumps(message) + "\n").encode())
            self.proc.stdin.flush()
        except OSError as exc:
            raise Missing(type(exc).__name__) from None

    def _request(self, method, params):
        ident = self._next_id
        self._next_id += 1
        timed_out = []

        def on_timeout():
            timed_out.append(True)
            try:
                self.proc.kill()
            except OSError:
                pass

        timer = threading.Timer(CALL_TIMEOUT, on_timeout)
        timer.start()
        try:
            self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise Missing("timeout" if timed_out else "stdio closed")
                raw = line.decode("utf-8", errors="replace")
                try:
                    frame = json.loads(raw)
                except ValueError as exc:
                    raise Missing(type(exc).__name__) from None
                require(isinstance(frame, dict) and frame.get("jsonrpc") == "2.0", "jsonrpc")
                if frame.get("id") == ident:
                    return frame, raw
        finally:
            timer.cancel()

    def _handshake(self):
        frame, _ = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "resolve-parity", "version": "1"},
            },
        )
        require("result" in frame, "protocol error")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool, args):
        frame, raw = self._request("tools/call", {"name": tool, "arguments": args})
        return frame, raw

    def stderr_text(self):
        self._log.flush()
        self._log.seek(0)
        return self._log.read().decode("utf-8", errors="replace")

    def close(self, allow_error=False):
        if self._closed:
            return ""
        self._closed = True
        try:
            if self.proc.stdin:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=CALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
                if not allow_error:
                    raise Missing("stdio shutdown timeout") from None
            if self.proc.stdout:
                self.proc.stdout.close()
            text = self.stderr_text()
            if not allow_error:
                require(self.proc.returncode == 0, "stdio nonzero exit")
            return text
        finally:
            self._log.close()


def _parse_sse(text):
    events = []
    event = None
    data = []
    for line in text.splitlines() + [""]:
        if not line:
            if event or data:
                events.append((event, "\n".join(data)))
            event = None
            data = []
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    return events


class HttpServer:
    """One `exograph serve --http` process shared by one or more HTTP MCP sessions."""

    def __init__(self, binary, root, env, reader):
        self._log_path = root.parent / "http-server.log"
        self.token = self._issue_token(binary, root, env, reader)
        with self._log_path.open("wb") as log:
            self.proc = subprocess.Popen(
                [str(binary), "serve", "--root", str(root), "--http", "127.0.0.1:0"],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
        self.address = None
        self._closed = False
        try:
            self.address = self._wait_address()
        except Exception:
            self.close(allow_error=True)
            raise

    @staticmethod
    def _issue_token(binary, root, env, reader):
        try:
            proc = subprocess.run(
                [str(binary), "credential", "issue", "--root", str(root), "--as", "person:" + reader],
                cwd=root,
                env=env,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=CALL_TIMEOUT,
            )
            payload = json.loads(proc.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise Missing(type(exc).__name__) from None
        require(proc.returncode == 0 and isinstance(payload, dict), "credential issue")
        token = payload.get("token")
        require(isinstance(token, str) and len(token) > 16, "credential token")
        return token

    def _wait_address(self):
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self._log_path.is_file():
                match = HTTP_ADDR.search(self._log_path.read_bytes())
                if match:
                    return match.group(1).decode("ascii")
            if self.proc.poll() is not None:
                raise Missing("http server exited during startup")
            time.sleep(0.02)
        raise Missing("http server startup timeout")

    def log_text(self):
        if not self._log_path.is_file():
            return ""
        return self._log_path.read_text("utf-8", errors="replace")

    def close(self, allow_error=False):
        if self._closed:
            return ""
        self._closed = True
        try:
            self.proc.send_signal(signal.SIGTERM)
        except OSError:
            pass
        try:
            self.proc.wait(timeout=CALL_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
            if not allow_error:
                raise Missing("http shutdown timeout") from None
        text = self.log_text()
        if not allow_error:
            # Portable catches SIGTERM (exit 0); native currently uses default
            # SIGTERM disposition (-SIGTERM). Any other exit is unexpected.
            require(self.proc.returncode in (0, -signal.SIGTERM), "http exit")
            require(self.token not in text, "token in server log")
        return text


class HttpSession:
    """One persistent HTTP MCP session (`Mcp-Session-Id`) against a running HttpServer."""

    def __init__(self, server):
        self.server = server
        self.session_id = None
        self._next_id = 1
        self._closed = False
        self._open_session()

    def _post(self, message, require_session=True):
        headers = {
            "Authorization": "Bearer " + self.server.token,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if require_session:
            require(bool(self.session_id), "missing session id")
            headers["Mcp-Session-Id"] = self.session_id
            headers["MCP-Protocol-Version"] = PROTOCOL
        deadline = time.monotonic() + CALL_TIMEOUT
        conn = http.client.HTTPConnection(self.server.address, timeout=CALL_TIMEOUT)
        timed_out = []

        def on_timeout():
            timed_out.append(True)
            try:
                conn.close()
            except OSError:
                pass

        timer = threading.Timer(CALL_TIMEOUT, on_timeout)
        timer.start()
        try:
            conn.request("POST", "/mcp", json.dumps(message).encode(), headers)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Missing("http timeout")
            if conn.sock is not None:
                conn.sock.settimeout(remaining)
            resp = conn.getresponse()
            body = read_response_bounded(resp, conn, deadline)
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            require(self.server.token not in body, "token in response")
            require(all(self.server.token not in v for v in resp_headers.values()), "token in header")
            return resp.status, resp_headers, body
        except Missing:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise Missing("http timeout" if timed_out else type(exc).__name__) from None
        finally:
            timer.cancel()
            conn.close()

    def _open_session(self):
        ident = self._next_id
        self._next_id += 1
        status, headers, body = self._post(
            {
                "jsonrpc": "2.0",
                "id": ident,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "resolve-parity", "version": "1"},
                },
            },
            require_session=False,
        )
        require(status == 200, "http initialize")
        self.session_id = validate_session_id(headers)
        self._extract_frame(body, ident)
        status, _, _ = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        require(status in (200, 202, 204), "http initialized")

    @staticmethod
    def _extract_frame(body, ident):
        frames = [data for event, data in _parse_sse(body) if event is None and data]
        require(len(frames) == 1, "sse frame count")
        try:
            frame = json.loads(frames[0])
        except ValueError as exc:
            raise Missing(type(exc).__name__) from None
        require(
            isinstance(frame, dict)
            and frame.get("jsonrpc") == "2.0"
            and frame.get("id") == ident,
            "http jsonrpc",
        )
        return frame

    def call(self, tool, args):
        ident = self._next_id
        self._next_id += 1
        status, resp_headers, body = self._post(
            {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        )
        require(status == 200, f"http status {status}")
        raw_wire = json.dumps(resp_headers, sort_keys=True) + "\n" + body
        frame = self._extract_frame(body, ident)
        return frame, raw_wire

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.server.address and self.session_id:
            try:
                conn = http.client.HTTPConnection(self.server.address, timeout=5)
                conn.request(
                    "DELETE",
                    "/mcp",
                    headers={
                        "Authorization": "Bearer " + self.server.token,
                        "Mcp-Session-Id": self.session_id,
                        "MCP-Protocol-Version": PROTOCOL,
                    },
                )
                conn.getresponse().read()
                conn.close()
            except (OSError, http.client.HTTPException):
                pass


def forbidden_tokens(
    hidden_notes,
    visible_notes,
    request_args=None,
    *,
    include_paths=True,
    include_vaults=True,
):
    """Build opaque-labeled forbidden tokens for a reply or log.

    Excludes only identifiers visible in `visible_notes` or explicitly supplied
    in `request_args` (a denied request echoes the queried path or vault).
    """
    visible_paths = {note.path for note in visible_notes}
    visible_vaults = {note.vault for note in visible_notes}
    visible_claims = {line.claim for note in visible_notes for line in note.lines}
    visible_ids = {line.id for note in visible_notes for line in note.lines}
    visible_ids.update(line.pin for note in visible_notes for line in note.lines if line.pin)
    req_path = request_args.get("note") if isinstance(request_args, dict) else None
    req_vault = request_args.get("vault") if isinstance(request_args, dict) else None
    forbid = {}
    for idx, note in enumerate(hidden_notes):
        tag = f"note#{idx}"
        forbid[f"{tag}.checksum"] = note.loc()["checksum"]
        if include_paths and note.path not in visible_paths and note.path != req_path:
            forbid[f"{tag}.path"] = note.path
        if include_vaults and note.vault not in visible_vaults and note.vault != req_vault:
            forbid[f"{tag}.vault"] = note.vault
        for line_idx, line in enumerate(note.lines):
            if line.claim not in visible_claims:
                forbid[f"{tag}.line#{line_idx}.claim"] = line.claim
            if line.id not in visible_ids:
                forbid[f"{tag}.line#{line_idx}.id"] = line.id
    return forbid


def _check_visible_reply(case, note, tool, direction, reply, visible_vaults):
    if tool == "read":
        return check_read(case, note, reply)
    return check_links(case, note, reply, visible_vaults, direction=direction)


def _unpack_session_call(session, tool, args):
    """Call `session` and return `(raw_wire, ok, body)` while scanning raw transport data."""
    result = session.call(tool, args)
    require(isinstance(result, tuple) and len(result) == 2, "session reply")
    frame, raw_wire = result
    require(isinstance(raw_wire, str), "raw wire")
    require(isinstance(frame, dict) and set(frame) == {"jsonrpc", "id", "result"}, "mcp frame")
    ok, body = unpack_tool_result(frame["result"])
    return raw_wire, ok, body


def _run_probe(
    session,
    binary,
    root,
    env,
    reader,
    label,
    tool,
    args,
    expect_ok,
    judge,
    forbid,
    issues,
    answers,
    clean_runner=clean_call,
):
    try:
        frame, raw_wire = session.call(tool, args)
        require(isinstance(raw_wire, str), "raw wire")
        # Scan full raw MCP response (including any metadata/headers) before validating envelope.
        for leak in check_no_leak(raw_wire, forbid):
            issues.append(f"warm {label} raw {leak}")
        require(isinstance(frame, dict) and set(frame) == {"jsonrpc", "id", "result"}, "mcp frame")
        warm_ok, warm_reply = unpack_tool_result(frame["result"])
        clean_ok, clean_reply, clean_err = clean_runner(binary, root, env, reader, tool, args)
        answers["warm " + label] = (warm_ok, key(warm_reply))
        answers["clean " + label] = (clean_ok, key(clean_reply), clean_err)
        for side, ok, reply in (("warm", warm_ok, warm_reply), ("clean", clean_ok, clean_reply)):
            if expect_ok:
                require(ok, f"{side} call failed")
            else:
                require(not ok, f"{side} expected error")
            for problem in judge(reply):
                issues.append(f"{side} {label} {problem}")
            for leak in check_no_leak(key(reply), forbid):
                issues.append(f"{side} {label} {leak}")
        for leak in check_no_leak(clean_err, forbid):
            issues.append(f"clean {label} stderr {leak}")
        if (warm_ok, key(warm_reply)) != (clean_ok, key(clean_reply)):
            issues.append(f"{label} warm reader differed from clean process")
    except Missing as exc:
        issues.append(f"{label} no usable result ({exc})")


def probe_step(
    session,
    binary,
    root,
    env,
    reader,
    case,
    visible_vaults,
    hidden_notes=(),
    title_probe=None,
    title_expected=(),
    clean_runner=clean_call,
    include_paths=True,
    include_vaults=True,
    denied_first=False,
):
    """Run forward, reverse, denied and title probes on a warm session vs a clean process.

    Denied probe labels use opaque `hidden#N` identifiers so diagnostics never
    print hidden vault names or paths.
    """
    issues = []
    answers = {}
    vis_forbid = forbidden_tokens(
        hidden_notes,
        case.notes,
        include_paths=include_paths,
        include_vaults=include_vaults,
    )

    probes = []
    denied_probes = []
    for idx, note in enumerate(hidden_notes):
        tag = f"hidden#{idx}"
        read_args = {"note": note.path, "vault": note.vault, "verbosity": "detailed"}
        denied_probes.append(
            (
                f"{tag} denied read",
                "read",
                read_args,
                False,
                lambda r: (check_not_found(r), [])[1],
                forbidden_tokens(
                    hidden_notes,
                    case.notes,
                    request_args=read_args,
                    include_paths=include_paths,
                    include_vaults=include_vaults,
                ),
            )
        )
        for direction in ("out", "in"):
            link_args = {
                "note": note.path,
                "vault": note.vault,
                "direction": direction,
                "depth": 1,
                "verbosity": "detailed",
            }
            denied_probes.append(
                (
                    f"{tag} denied links {direction}",
                    "links",
                    link_args,
                    False,
                    lambda r: (check_not_found(r), [])[1],
                    forbidden_tokens(
                        hidden_notes,
                        case.notes,
                        request_args=link_args,
                        include_paths=include_paths,
                        include_vaults=include_vaults,
                    ),
                )
            )

    visible_probes = []
    for note in case.notes:
        read_args = {"note": note.path, "vault": note.vault, "verbosity": "detailed"}
        visible_probes.append(
            (
                f"{note.vault}/{note.path} read",
                "read",
                read_args,
                True,
                lambda r, n=note: _check_visible_reply(case, n, "read", None, r, visible_vaults),
                vis_forbid,
            )
        )
        for direction in ("out", "in"):
            link_args = {
                "note": note.path,
                "vault": note.vault,
                "direction": direction,
                "depth": 1,
                "verbosity": "detailed",
            }
            visible_probes.append(
                (
                    f"{note.vault}/{note.path} links {direction}",
                    "links",
                    link_args,
                    True,
                    lambda r, n=note, d=direction: _check_visible_reply(case, n, "links", d, r, visible_vaults),
                    vis_forbid,
                )
            )

    title_probes = []
    if title_probe is not None:
        title_vaults = [title_probe["vault"]] if "vault" in title_probe else visible_vaults
        if len(title_expected) == 1:
            target = title_expected[0]
            title_probes.append(
                (
                    "title read",
                    "read",
                    title_probe,
                    True,
                    lambda r, n=target, v=title_vaults: check_read(case, n, r, expected_vaults=v),
                    vis_forbid,
                )
            )
        elif len(title_expected) >= 2:
            title_probes.append(
                (
                    "title read",
                    "read",
                    title_probe,
                    False,
                    lambda r, expected=title_expected: check_ambiguous(r, expected),
                    vis_forbid,
                )
            )
        else:
            title_probes.append(
                (
                    "title read",
                    "read",
                    title_probe,
                    False,
                    lambda r: (check_not_found(r), [])[1],
                    vis_forbid,
                )
            )

    if denied_first:
        probes = denied_probes + title_probes + visible_probes
    else:
        probes = visible_probes + denied_probes + title_probes

    for label, tool, args, expect_ok, judge, forbid in probes:
        _run_probe(
            session,
            binary,
            root,
            env,
            reader,
            label,
            tool,
            args,
            expect_ok,
            judge,
            forbid,
            issues,
            answers,
            clean_runner=clean_runner,
        )

    return issues, answers


def _ensure_unreadable(path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise Missing("running as root; chmod 000 cannot restrict reads")
    os.chmod(path, 0o000)
    try:
        with path.open("rb"):
            pass
    except PermissionError:
        return
    raise Missing("filesystem did not enforce chmod 000")


def _close_quietly(session, allow_error):
    try:
        return session.close(allow_error=allow_error), None
    except Missing as exc:
        return "", exc


def warm_fs_samples(binary, stale=False, settle=SETTLE_SECONDS):
    """Keep warm stdio readers connected across chmod hide, replacement and restore.

    Four independent settled stdio sessions are warmed before revocation so that
    each of (revoked note read, pointing note read, pointing note outgoing links,
    title lookup) is exercised as the very first request after `a/hours.md`
    disappears.
    """
    visible_vaults = ["org", "person/ali", TEAM]
    title_probe = {"note": "Hours", "vault": "org", "verbosity": "detailed"}
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root = base / "root"
        home = base / "home"
        root.mkdir()
        home.mkdir()
        env = isolated_env(home)
        write_config(root, ali_teams=("shed",))
        write_notes(root, (ALPHA, MID, OMEGA, WARM_EDIT))
        alpha_path = root / "vaults/org" / ALPHA.path
        omega_path = root / "vaults/org" / OMEGA.path
        setup_error = None
        shutdown_errors = []
        stderrs = []
        sessions = []
        try:
            try:
                _ensure_unreadable(omega_path)
                sync_root(binary, root, env)
                if settle > 0:
                    time.sleep(settle)
                # Primary session plus three single-transition sessions for distinct first requests.
                for _ in range(4):
                    sessions.append(StdioSession(binary, root, env, "ali"))
                # Warm the three extra sessions on the initial visible target too.
                alpha_read = {"note": ALPHA.path, "vault": "org", "verbosity": "detailed"}
                edit_out = {
                    "note": WARM_EDIT.path,
                    "vault": "org",
                    "direction": "out",
                    "depth": 1,
                    "verbosity": "detailed",
                }
                for extra in sessions[1:]:
                    _, ok_a, rep_a = _unpack_session_call(extra, "read", alpha_read)
                    require(ok_a and not check_read(WARM_FS_INITIAL, ALPHA, rep_a), "warm extra alpha")
                    _, ok_e, rep_e = _unpack_session_call(extra, "links", edit_out)
                    require(
                        ok_e and not check_links(WARM_FS_INITIAL, WARM_EDIT, rep_e, visible_vaults, direction="out"),
                        "warm extra edit",
                    )
            except Missing as exc:
                setup_error = exc
            if setup_error is None:
                primary = sessions[0]
                vanished_case = (
                    replace(WARM_FS_VANISHED, edges=(("edit", "alpha_old"),)) if stale else WARM_FS_VANISHED
                )
                unwinding = False
                try:
                    # Step 1: initial
                    issues, answers = probe_step(
                        primary,
                        binary,
                        root,
                        env,
                        "ali",
                        WARM_FS_INITIAL,
                        visible_vaults,
                        hidden_notes=(OMEGA,),
                        title_probe=title_probe,
                        title_expected=(ALPHA, MID),
                    )
                    log_forbid = forbidden_tokens((OMEGA,), WARM_FS_INITIAL.notes)
                    for leak in check_no_leak(primary.stderr_text(), log_forbid):
                        issues.append(f"warm stderr {leak}")
                    yield WARM_FS_INITIAL.name, (issues, answers)

                    # Step 2: revoke a/hours.md — test four distinct first requests on four warm sessions.
                    _ensure_unreadable(alpha_path)
                    issues, answers = probe_step(
                        primary,
                        binary,
                        root,
                        env,
                        "ali",
                        vanished_case,
                        visible_vaults,
                        hidden_notes=(ALPHA, OMEGA),
                        title_probe=title_probe,
                        title_expected=(MID,),
                        denied_first=True,
                    )
                    vis_forbid = forbidden_tokens((ALPHA, OMEGA), vanished_case.notes)
                    first_checks = [
                        (
                            sessions[1],
                            "first pointing read",
                            "read",
                            {"note": WARM_EDIT.path, "vault": "org", "verbosity": "detailed"},
                            True,
                            lambda r: check_read(vanished_case, WARM_EDIT, r),
                        ),
                        (
                            sessions[2],
                            "first pointing links out",
                            "links",
                            {
                                "note": WARM_EDIT.path,
                                "vault": "org",
                                "direction": "out",
                                "depth": 1,
                                "verbosity": "detailed",
                            },
                            True,
                            lambda r: check_links(vanished_case, WARM_EDIT, r, visible_vaults, direction="out"),
                        ),
                        (
                            sessions[3],
                            "first title read",
                            "read",
                            title_probe,
                            True,
                            lambda r: check_read(vanished_case, MID, r, expected_vaults=["org"]),
                        ),
                    ]
                    for sess, label, tool, args, expect_ok, judge in first_checks:
                        _run_probe(
                            sess,
                            binary,
                            root,
                            env,
                            "ali",
                            label,
                            tool,
                            args,
                            expect_ok,
                            judge,
                            vis_forbid,
                            issues,
                            answers,
                        )
                    for idx, sess in enumerate(sessions):
                        for leak in check_no_leak(sess.stderr_text(), vis_forbid):
                            issues.append(f"warm#{idx} stderr {leak}")
                    yield WARM_FS_VANISHED.name, (issues, answers)

                    # Step 3: reveal z/hours.md replacement
                    os.chmod(omega_path, 0o600)
                    issues, answers = probe_step(
                        primary,
                        binary,
                        root,
                        env,
                        "ali",
                        WARM_FS_REPLACED,
                        visible_vaults,
                        hidden_notes=(ALPHA,),
                        title_probe=title_probe,
                        title_expected=(MID, OMEGA),
                        denied_first=True,
                    )
                    log_forbid = forbidden_tokens((ALPHA,), WARM_FS_REPLACED.notes)
                    for leak in check_no_leak(primary.stderr_text(), log_forbid):
                        issues.append(f"warm stderr {leak}")
                    yield WARM_FS_REPLACED.name, (issues, answers)

                    # Step 4: restore a/hours.md
                    os.chmod(alpha_path, 0o600)
                    issues, answers = probe_step(
                        primary,
                        binary,
                        root,
                        env,
                        "ali",
                        WARM_FS_RESTORED,
                        visible_vaults,
                        hidden_notes=(),
                        title_probe=title_probe,
                        title_expected=(ALPHA, MID, OMEGA),
                    )
                    yield WARM_FS_RESTORED.name, (issues, answers)
                except BaseException:
                    unwinding = True
                    raise
                finally:
                    for sess in sessions:
                        text, err = _close_quietly(sess, allow_error=unwinding)
                        stderrs.append(text)
                        if err is not None:
                            shutdown_errors.append(err)
            else:
                for sess in sessions:
                    _close_quietly(sess, allow_error=True)
        finally:
            for path in (alpha_path, omega_path):
                if path.exists():
                    try:
                        os.chmod(path, 0o600)
                    except OSError:
                        pass
        if setup_error is not None:
            yield "warm_fs", ([f"warm_fs no usable result ({setup_error})"], {})
            return
        if shutdown_errors:
            yield "warm_fs_shutdown", (
                [f"warm stdio shutdown no usable result ({err})" for err in shutdown_errors],
                {},
            )
        else:
            forbid = forbidden_tokens((ALPHA, OMEGA), ())
            leaks = [
                f"warm#{idx} stderr {leak}"
                for idx, text in enumerate(stderrs)
                for leak in check_no_leak(text, forbid)
            ]
            if leaks:
                yield "warm_fs_shutdown", (leaks, {})


def warm_http_samples(binary, settle=SETTLE_SECONDS):
    """Keep warm HTTP MCP sessions connected across exograph.toml team access changes.

    Three independent `Mcp-Session-Id` sessions are warmed before `team/shed` is
    revoked so that revoked note read, revoked incoming links, and cross-vault
    title lookup are each exercised as the very first request after revocation.
    """
    title_probe = {"note": "Hours", "verbosity": "detailed"}
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root = base / "root"
        home = base / "home"
        root.mkdir()
        home.mkdir()
        env = isolated_env(home)
        write_config(root, ali_teams=("shed",))
        write_notes(root, (ORG_HOURS, ORG_EDIT, SHED_HOURS, SHED_EDIT, BARN_HOURS, BARN_EDIT))
        setup_error = None
        shutdown_error = None
        log_text = ""
        server = None
        sessions = []
        try:
            sync_root(binary, root, env)
            if settle > 0:
                time.sleep(settle)
            server = HttpServer(binary, root, env, "ali")
            for _ in range(3):
                sessions.append(HttpSession(server))
            require(len({s.session_id for s in sessions}) == 3, "distinct http session ids")
            shed_read = {"note": SHED_HOURS.path, "vault": TEAM, "verbosity": "detailed"}
            for extra in sessions[1:]:
                _, ok_s, rep_s = _unpack_session_call(extra, "read", shed_read)
                require(ok_s and not check_read(HTTP_INITIAL, SHED_HOURS, rep_s), "warm extra shed")
        except Missing as exc:
            setup_error = exc
        if setup_error is None:
            primary = sessions[0]
            initial_sid = primary.session_id
            unwinding = False
            try:
                # Step 1: shed visible, barn hidden
                issues, answers = probe_step(
                    primary,
                    binary,
                    root,
                    env,
                    "ali",
                    HTTP_INITIAL,
                    ["org", "person/ali", TEAM],
                    hidden_notes=(BARN_HOURS, BARN_EDIT),
                    title_probe=title_probe,
                    title_expected=(ORG_HOURS, SHED_HOURS),
                    include_paths=False,
                    include_vaults=True,
                )
                log_forbid = forbidden_tokens(
                    (BARN_HOURS, BARN_EDIT), HTTP_INITIAL.notes, include_paths=False, include_vaults=True
                )
                for leak in check_no_leak(server.log_text(), log_forbid):
                    issues.append(f"http log {leak}")
                yield HTTP_INITIAL.name, (issues, answers)

                # Step 2: revoke shed — three distinct first requests on three warm HTTP sessions.
                write_config(root, ali_teams=())
                hidden_revoked = (SHED_HOURS, SHED_EDIT, BARN_HOURS, BARN_EDIT)
                issues, answers = probe_step(
                    primary,
                    binary,
                    root,
                    env,
                    "ali",
                    HTTP_REVOKED,
                    ["org", "person/ali"],
                    hidden_notes=hidden_revoked,
                    title_probe=title_probe,
                    title_expected=(ORG_HOURS,),
                    include_paths=False,
                    include_vaults=True,
                    denied_first=True,
                )
                shed_in_args = {
                    "note": SHED_HOURS.path,
                    "vault": TEAM,
                    "direction": "in",
                    "depth": 1,
                    "verbosity": "detailed",
                }
                _run_probe(
                    sessions[1],
                    binary,
                    root,
                    env,
                    "ali",
                    "first hidden#0 denied links in",
                    "links",
                    shed_in_args,
                    False,
                    lambda r: (check_not_found(r), [])[1],
                    forbidden_tokens(
                        hidden_revoked,
                        HTTP_REVOKED.notes,
                        request_args=shed_in_args,
                        include_paths=False,
                        include_vaults=True,
                    ),
                    issues,
                    answers,
                )
                _run_probe(
                    sessions[2],
                    binary,
                    root,
                    env,
                    "ali",
                    "first title read",
                    "read",
                    title_probe,
                    True,
                    lambda r: check_read(HTTP_REVOKED, ORG_HOURS, r, expected_vaults=["org", "person/ali"]),
                    forbidden_tokens(
                        hidden_revoked, HTTP_REVOKED.notes, include_paths=False, include_vaults=True
                    ),
                    issues,
                    answers,
                )
                log_forbid = forbidden_tokens(
                    hidden_revoked, HTTP_REVOKED.notes, include_paths=False, include_vaults=True
                )
                for leak in check_no_leak(server.log_text(), log_forbid):
                    issues.append(f"http log {leak}")
                yield HTTP_REVOKED.name, (issues, answers)

                # Step 3: grant barn replacement on the same primary Mcp-Session-Id
                write_config(root, ali_teams=("barn",))
                issues, answers = probe_step(
                    primary,
                    binary,
                    root,
                    env,
                    "ali",
                    HTTP_REPLACED,
                    ["org", "person/ali", BARN],
                    hidden_notes=(SHED_HOURS, SHED_EDIT),
                    title_probe=title_probe,
                    title_expected=(ORG_HOURS, BARN_HOURS),
                    include_paths=False,
                    include_vaults=True,
                    denied_first=True,
                )
                log_forbid = forbidden_tokens(
                    (SHED_HOURS, SHED_EDIT), HTTP_REPLACED.notes, include_paths=False, include_vaults=True
                )
                for leak in check_no_leak(server.log_text(), log_forbid):
                    issues.append(f"http log {leak}")
                yield HTTP_REPLACED.name, (issues, answers)

                # Step 4: restore shed, drop barn on the same primary Mcp-Session-Id
                write_config(root, ali_teams=("shed",))
                issues, answers = probe_step(
                    primary,
                    binary,
                    root,
                    env,
                    "ali",
                    HTTP_RESTORED,
                    ["org", "person/ali", TEAM],
                    hidden_notes=(BARN_HOURS, BARN_EDIT),
                    title_probe=title_probe,
                    title_expected=(ORG_HOURS, SHED_HOURS),
                    include_paths=False,
                    include_vaults=True,
                    denied_first=True,
                )
                require(primary.session_id == initial_sid, "http session id changed")
                log_forbid = forbidden_tokens(
                    (BARN_HOURS, BARN_EDIT), HTTP_RESTORED.notes, include_paths=False, include_vaults=True
                )
                for leak in check_no_leak(server.log_text(), log_forbid):
                    issues.append(f"http log {leak}")
                yield HTTP_RESTORED.name, (issues, answers)
            except BaseException:
                unwinding = True
                raise
            finally:
                for sess in sessions:
                    sess.close()
                log_text, shutdown_error = _close_quietly(server, allow_error=unwinding)
        else:
            for sess in sessions:
                sess.close()
            if server is not None:
                _close_quietly(server, allow_error=True)
        if setup_error is not None:
            yield "warm_http", ([f"warm_http no usable result ({setup_error})"], {})
            return
        if shutdown_error is not None:
            yield "warm_http_shutdown", ([f"warm http shutdown no usable result ({shutdown_error})"], {})
        else:
            forbid = forbidden_tokens(
                (SHED_HOURS, SHED_EDIT, BARN_HOURS, BARN_EDIT),
                (),
                include_paths=False,
                include_vaults=True,
            )
            leaks = check_no_leak(log_text, forbid)
            if leaks:
                yield "warm_http_shutdown", ([f"http log {leak}" for leak in leaks], {})


def stdio_boundary_sample(binary):
    """Verify the documented stdio boundary: exograph.toml membership changes need reconnect."""
    title_probe = {"note": "Hours", "verbosity": "detailed"}
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root = base / "root"
        home = base / "home"
        root.mkdir()
        home.mkdir()
        env = isolated_env(home)
        write_config(root, ali_teams=("shed",))
        write_notes(root, (ORG_HOURS, ORG_EDIT, SHED_HOURS, SHED_EDIT))
        issues = []
        answers = {}
        try:
            before = StdioSession(binary, root, env, "ali")
            failed = False
            try:
                args = {"note": SHED_HOURS.path, "vault": TEAM, "verbosity": "detailed"}
                _, ok, reply = _unpack_session_call(before, "read", args)
                require(ok, "initial stdio shed read failed")
                issues.extend(f"before {p}" for p in check_read(HTTP_INITIAL, SHED_HOURS, reply))
                answers["before hidden#0 read"] = (ok, key(reply))

                # Revoke team/shed in exograph.toml while stdio remains connected.
                write_config(root, ali_teams=())
                # A fresh process sees the revocation immediately.
                clean_ok, clean_reply, clean_err = clean_call(binary, root, env, "ali", "read", args)
                require(not clean_ok, "clean post-revoke read expected error")
                check_not_found(clean_reply)
                answers["clean post-revoke hidden#0 read"] = (clean_ok, key(clean_reply), clean_err)
                # Pre-reconnect stdio retains its opening org/people config.
                _, stale_ok, stale_reply = _unpack_session_call(before, "read", args)
                answers["pre-reconnect hidden#0 read"] = (stale_ok, key(stale_reply))
                if not stale_ok:
                    issues.append("pre-reconnect stdio unexpectedly dropped startup team reach")
                else:
                    issues.extend(
                        f"pre-reconnect {p}" for p in check_read(HTTP_INITIAL, SHED_HOURS, stale_reply)
                    )
            except BaseException:
                failed = True
                raise
            finally:
                before.close(allow_error=failed)

            # After reconnecting stdio, the new session must match a clean process.
            after = StdioSession(binary, root, env, "ali")
            failed = False
            try:
                step_issues, step_answers = probe_step(
                    after,
                    binary,
                    root,
                    env,
                    "ali",
                    HTTP_REVOKED,
                    ["org", "person/ali"],
                    hidden_notes=(SHED_HOURS, SHED_EDIT),
                    title_probe=title_probe,
                    title_expected=(ORG_HOURS,),
                    include_paths=False,
                    include_vaults=True,
                    denied_first=True,
                )
                issues.extend(step_issues)
                answers.update(step_answers)
            except BaseException:
                failed = True
                raise
            finally:
                stderr = after.close(allow_error=failed)
            forbid = forbidden_tokens(
                (SHED_HOURS, SHED_EDIT), HTTP_REVOKED.notes, include_paths=False, include_vaults=True
            )
            for leak in check_no_leak(stderr, forbid):
                issues.append(f"reconnected stderr {leak}")
        except Missing as exc:
            issues.append(f"stdio_boundary no usable result ({exc})")
        yield "stdio_boundary", (issues, answers)


def warm_samples(binary, stale=False, settle=SETTLE_SECONDS):
    yield from warm_fs_samples(binary, stale=stale, settle=settle)
    yield from warm_http_samples(binary, settle=settle)
    yield from stdio_boundary_sample(binary)
