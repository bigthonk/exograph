"""Warm-reader resolver parity across live access changes (stdio and HTTP MCP)."""

from dataclasses import replace
import http.client
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import signal
import socket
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
LOOPBACK = str(IPv4Address(socket.INADDR_LOOPBACK))
HTTP_ADDR = re.compile(rb"over HTTP at http://(" + re.escape(LOOPBACK.encode()) + rb":[0-9]{1,5})/mcp\s")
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
    """Run a fresh one-shot `exograph call`, preserving raw stderr bytes for parity."""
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
    return proc.returncode == 0, reply, proc.stderr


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


def _session_id_values(header_pairs):
    return [value for name, value in header_pairs if name.lower() == "mcp-session-id"]


def _visible_ascii(sid):
    return isinstance(sid, str) and bool(sid) and all("!" <= ch <= "~" for ch in sid)


def validate_session_id(header_pairs):
    """Require exactly one non-empty visible ASCII Mcp-Session-Id header."""
    sids = _session_id_values(header_pairs)
    require(len(sids) == 1 and _visible_ascii(sids[0]), "http session id")
    return sids[0]


def verify_session_header(header_pairs, expected_sid):
    """If the server echoes Mcp-Session-Id on a later response, reject any conflict."""
    if _session_id_values(header_pairs):
        require(validate_session_id(header_pairs) == expected_sid, "http session id mismatch")


def _interrupt_socket(sock):
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def read_response_bounded(resp, deadline, chunk_size=8192):
    """Read an HTTP response body under an interruptible overall wall-clock deadline."""
    chunks = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Missing("http timeout")
        try:
            chunk = resp.read1(chunk_size)
        except (OSError, http.client.HTTPException) as exc:
            raise Missing("http timeout" if time.monotonic() >= deadline else type(exc).__name__) from None
        if time.monotonic() > deadline:
            raise Missing("http timeout")
        if not chunk:
            require(not getattr(resp, "length", None), "incomplete http response")
            break
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8", errors="replace")


class StdioSession:
    """One persistent `exograph serve` MCP session over stdio."""

    def __init__(self, binary, root, env, reader):
        self._log = tempfile.TemporaryFile()
        self._log_offset = 0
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
        received = []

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
                received.append(raw)
                try:
                    frame = json.loads(raw)
                except ValueError as exc:
                    raise Missing(type(exc).__name__) from None
                require(isinstance(frame, dict) and frame.get("jsonrpc") == "2.0", "jsonrpc")
                # Include decoded notifications so JSON escapes cannot hide a marker.
                received.append(key(frame))
                if key(frame.get("id")) == key(ident):
                    return frame, "".join(received)
        finally:
            timer.cancel()

    def _handshake(self):
        frame, self._startup = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "resolve-parity", "version": "1"},
            },
        )
        require(isinstance(frame.get("result"), dict) and "error" not in frame, "protocol error")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool, args):
        return self._request("tools/call", {"name": tool, "arguments": args})

    def drain_log(self):
        # pread leaves the subprocess's shared write offset alone.
        startup, self._startup = self._startup, ""
        size = os.fstat(self._log.fileno()).st_size - self._log_offset
        data = os.pread(self._log.fileno(), size, self._log_offset)
        self._log_offset += len(data)
        return startup + data.decode("utf-8", errors="replace")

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
            tail = self.proc.stdout.read()
            self.proc.stdout.close()
            text = self.drain_log()
            if not allow_error:
                require(not tail.strip(), "unexpected stdio output at shutdown")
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
    """One `exograph serve --http` process."""

    def __init__(self, binary, root, env, token, log_name="http-server.log"):
        self._log_path = root.parent / log_name
        self._log_offset = 0
        self.token = token
        with self._log_path.open("wb") as log:
            self.proc = subprocess.Popen(
                [str(binary), "serve", "--root", str(root), "--http", LOOPBACK + ":0"],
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
    def issue_token(binary, root, env, reader):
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
        require(_visible_ascii(token) and len(token) > 16, "credential token")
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

    def drain_log(self):
        """Return only log text written since the previous drain."""
        with self._log_path.open("rb") as log:
            log.seek(self._log_offset)
            data = log.read()
        self._log_offset += len(data)
        return data.decode("utf-8", errors="replace")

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
        text = self.drain_log()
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
        self._startup = ""
        try:
            self._open_session()
        except BaseException:
            server.close(allow_error=True)
            raise

    def _exchange(self, method, headers, body_bytes=None, timeout=CALL_TIMEOUT):
        deadline = time.monotonic() + timeout
        conn = http.client.HTTPConnection(self.server.address, timeout=timeout)
        active_sock = None
        timed_out = []

        def on_timeout():
            timed_out.append(True)
            _interrupt_socket(active_sock or conn.sock)

        timer = threading.Timer(timeout, on_timeout)
        timer.start()
        try:
            conn.request(method, "/mcp", body_bytes, headers)
            # Keep the socket even if getresponse detaches it on Connection: close.
            active_sock = conn.sock
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Missing("http timeout")
            if conn.sock is not None:
                conn.sock.settimeout(remaining)
            resp = conn.getresponse()
            with resp:
                body = read_response_bounded(resp, deadline)
            header_pairs = list(resp.getheaders())
            require(self.server.token not in body, "token in response")
            require(
                all(self.server.token not in k and self.server.token not in v for k, v in header_pairs),
                "token in header",
            )
            return resp.status, header_pairs, body
        except Missing:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise Missing("http timeout" if timed_out else type(exc).__name__) from None
        finally:
            timer.cancel()
            conn.close()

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
        status, header_pairs, body = self._exchange("POST", headers, json.dumps(message).encode())
        if require_session:
            verify_session_header(header_pairs, self.session_id)
        return status, header_pairs, body

    def _open_session(self):
        ident = self._next_id
        self._next_id += 1
        status, header_pairs, body = self._post(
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
        self.session_id = validate_session_id(header_pairs)
        frame = self._extract_frame(body, ident)
        require(isinstance(frame.get("result"), dict) and "error" not in frame, "http initialize result")
        self._startup = key(header_pairs) + body + key(frame)
        status, headers, body = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._startup += key(headers) + body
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
            and key(frame.get("id")) == key(ident),
            "http jsonrpc",
        )
        return frame

    def call(self, tool, args):
        ident = self._next_id
        self._next_id += 1
        status, header_pairs, body = self._post(
            {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        )
        require(status == 200, f"http status {status}")
        raw_wire = json.dumps(header_pairs) + "\n" + body
        frame = self._extract_frame(body, ident)
        return frame, raw_wire

    def drain_log(self):
        startup, self._startup = self._startup, ""
        log = self.server.drain_log()
        require(self.server.token not in log, "token in server log")
        return startup + log

    def close(self, allow_error=False):
        if self._closed:
            return ""
        self._closed = True
        try:
            status, headers, body = self._exchange(
                "DELETE",
                {
                    "Authorization": "Bearer " + self.server.token,
                    "Mcp-Session-Id": self.session_id,
                    "MCP-Protocol-Version": PROTOCOL,
                },
                timeout=5,
            )
            verify_session_header(headers, self.session_id)
            require(status == 202, "http delete")
        finally:
            tail = self.server.close(allow_error=allow_error)
        return self._startup + key(headers) + body + tail


def forbidden_tokens(
    hidden_notes,
    visible_notes,
    request_args=None,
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
        if note.path not in visible_paths and note.path != req_path:
            forbid[f"{tag}.path"] = note.path
        if note.vault not in visible_vaults and note.vault != req_vault:
            forbid[f"{tag}.vault"] = note.vault
        for line_idx, line in enumerate(note.lines):
            if line.claim not in visible_claims:
                forbid[f"{tag}.line#{line_idx}.claim"] = line.claim
            if line.id not in visible_ids:
                forbid[f"{tag}.line#{line_idx}.id"] = line.id
    return forbid


def _checked_session_call(session, tool, args, forbid, issues, label):
    """Scan even out-of-band frames before validating the MCP result."""
    result = session.call(tool, args)
    require(isinstance(result, tuple) and len(result) == 2, "session reply")
    frame, raw_wire = result
    require(isinstance(raw_wire, str), "raw wire")
    issues.extend(f"{label} raw {leak}" for leak in check_no_leak(raw_wire, forbid))
    require(isinstance(frame, dict) and set(frame) == {"jsonrpc", "id", "result"}, "mcp frame")
    ok, body = unpack_tool_result(frame["result"])
    issues.extend(f"{label} {leak}" for leak in check_no_leak(key(body), forbid))
    return ok, body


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
        warm_ok, warm_reply = _checked_session_call(session, tool, args, forbid, issues, "warm " + label)
        clean_ok, clean_reply, clean_err_bytes = clean_runner(binary, root, env, reader, tool, args)
        require(isinstance(clean_err_bytes, bytes), "clean stderr bytes")
        clean_err_text = clean_err_bytes.decode("utf-8", errors="replace")
        answers["warm " + label] = (warm_ok, key(warm_reply))
        answers["clean " + label] = (clean_ok, key(clean_reply), clean_err_bytes)
        for side, ok, reply in (("warm", warm_ok, warm_reply), ("clean", clean_ok, clean_reply)):
            if expect_ok:
                require(ok, f"{side} call failed")
            else:
                require(not ok, f"{side} expected error")
            for problem in judge(reply):
                issues.append(f"{side} {label} {problem}")
        for leak in check_no_leak(key(clean_reply), forbid):
            issues.append(f"clean {label} {leak}")
        for leak in check_no_leak(clean_err_text, forbid):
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
    denied_first=False,
    only=None,
):
    """Run forward, reverse, denied and title probes on a warm session vs a clean process.

    Denied probe labels use opaque `hidden#N` identifiers so diagnostics never
    print hidden vault names or paths.
    """
    issues = []
    answers = {}

    def probe(note, direction, label, args, ok, judge):
        if only is not None and only != (note, direction):
            return
        tool = "links" if direction else "read"
        forbid = forbidden_tokens(hidden_notes, case.notes, request_args=args)
        _run_probe(session, binary, root, env, reader, label, tool, args, ok, judge,
                   forbid, issues, answers, clean_runner)

    def denied(reply):
        check_not_found(reply)
        return []

    def notes(group, visible):
        for index, note in enumerate(group):
            tag = f"{note.vault}/{note.path}" if visible else f"hidden#{index} denied"
            args = dict(note=note.path, vault=note.vault, verbosity="detailed")
            probe(note, None, tag + " read", args, visible,
                  (lambda r: check_read(case, note, r)) if visible else denied)
            for direction in ("out", "in"):
                def links(reply):
                    return check_links(case, note, reply, visible_vaults, direction=direction)

                probe(note, direction, f"{tag} links {direction}",
                      dict(args, direction=direction, depth=1), visible, links if visible else denied)

    if denied_first:
        notes(hidden_notes, False)
    notes(case.notes, True)
    if not denied_first:
        notes(hidden_notes, False)

    if title_probe is not None:
        title_vaults = [title_probe["vault"]] if "vault" in title_probe else visible_vaults

        def title(reply):
            if len(title_expected) == 1:
                return check_read(case, title_expected[0], reply, expected_vaults=title_vaults)
            if title_expected:
                return check_ambiguous(reply, title_expected)
            return denied(reply)

        probe(None, None, "title read", title_probe, len(title_expected) == 1, title)
    if only is not None and not answers and not issues:
        raise Missing("first request not exercised")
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


def _sequence(binary, root, env, steps, title, extra_queries, open_reader):
    """Keep every reader connected across all views.

    The primary checks the full graph. Each extra reader runs exactly one
    fixed query per view so no intervening call can refresh its cached answer.
    """
    readers = []
    issues = []
    forbidden = {}

    def finish(index):
        session = readers.pop()
        try:
            tail = session.close()
            issues.extend(f"reader#{index} shutdown {p}" for p in check_no_leak(tail, forbidden))
        except (Missing, OSError, subprocess.TimeoutExpired) as exc:
            issues.append(f"reader#{index} shutdown no usable result ({_reason(exc)})")

    try:
        for step, (case, change, hidden, teams, expected) in enumerate(steps):
            issues, answers = [], {}
            change()
            forbidden = forbidden_tokens(hidden, case.notes)
            if step == 0:
                for index in range(len(extra_queries) + 1):
                    readers.append(open_reader(index))
            for index, session in enumerate(readers):
                query = extra_queries[index - 1] if index else None
                problems, replies = probe_step(
                    session, binary, root, env, "ali", case, ["org", "person/ali", *teams],
                    hidden_notes=hidden, title_probe=title, title_expected=expected,
                    denied_first=step > 0, only=query,
                )
                prefix = f"reader#{index} "
                issues.extend(prefix + problem for problem in problems)
                answers.update((prefix + label, value) for label, value in replies.items())
                issues.extend(prefix + problem for problem in check_no_leak(session.drain_log(), forbidden))

            if step == len(steps) - 1:
                while readers:
                    finish(len(readers) - 1)
            yield case.name, (issues, answers)
    finally:
        while readers:
            finish(len(readers) - 1)


def _reason(exc):
    # OS and subprocess errors may contain command arguments or local paths.
    return str(exc) if isinstance(exc, Missing) else type(exc).__name__


def warm_fs_samples(binary, stale=False, settle=SETTLE_SECONDS):
    """Keep stdio open while removing, replacing and restoring a readable target."""
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root, home = base / "root", base / "home"
        root.mkdir()
        home.mkdir()
        env = isolated_env(home)
        write_config(root)
        write_notes(root, (ALPHA, MID, OMEGA, WARM_EDIT))
        alpha = root / "vaults/org" / ALPHA.path
        omega = root / "vaults/org" / OMEGA.path
        vanished = WARM_FS_VANISHED
        if stale:
            vanished = replace(vanished, edges=(("edit", "alpha_old"),))
        # Each row gives the expected graph, mutation, hidden files, reachable
        # teams and the path-ordered title candidates.
        steps = (
            (WARM_FS_INITIAL, lambda: None, (OMEGA,), (TEAM,), (ALPHA, MID)),
            (vanished, lambda: _ensure_unreadable(alpha), (ALPHA, OMEGA), (TEAM,), (MID,)),
            (WARM_FS_REPLACED, lambda: omega.chmod(0o600), (ALPHA,), (TEAM,), (MID, OMEGA)),
            (WARM_FS_RESTORED, lambda: alpha.chmod(0o600), (), (TEAM,), (ALPHA, MID, OMEGA)),
        )
        _ensure_unreadable(omega)
        sync_root(binary, root, env)
        time.sleep(settle)
        yield from _sequence(
            binary, root, env, steps, dict(note="Hours", vault="org", verbosity="detailed"),
            ((WARM_EDIT, None), (WARM_EDIT, "out"), (None, None),
             (ALPHA, "in"), (MID, "in"), (OMEGA, "in"), (OMEGA, None)),
            lambda _: StdioSession(binary, root, env, "ali"),
        )


def warm_http_samples(binary, settle=SETTLE_SECONDS):
    """Use a separate HTTP server for each ordering of the first request after an access change."""
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root, home = base / "root", base / "home"
        root.mkdir()
        home.mkdir()
        env = isolated_env(home)
        write_config(root)
        shed = (SHED_HOURS, SHED_EDIT)
        barn = (BARN_HOURS, BARN_EDIT)
        write_notes(root, (ORG_HOURS, ORG_EDIT, *shed, *barn))
        steps = (
            (HTTP_INITIAL, lambda: None, barn, (TEAM,), (ORG_HOURS, SHED_HOURS)),
            (HTTP_REVOKED, lambda: write_config(root, ()), shed + barn, (), (ORG_HOURS,)),
            (HTTP_REPLACED, lambda: write_config(root, ("barn",)), shed, (BARN,), (ORG_HOURS, BARN_HOURS)),
            (HTTP_RESTORED, lambda: write_config(root, ("shed",)), barn, (TEAM,), (ORG_HOURS, SHED_HOURS)),
        )
        sync_root(binary, root, env)
        time.sleep(settle)
        token = HttpServer.issue_token(binary, root, env, "ali")

        def open_reader(index):
            return HttpSession(HttpServer(binary, root, env, token, log_name=f"http-server-{index}.log"))

        yield from _sequence(
            binary, root, env, steps, dict(note="Hours", verbosity="detailed"),
            ((None, None), (SHED_HOURS, None), (SHED_HOURS, "in"),
             (SHED_EDIT, None), (SHED_EDIT, "out"), (BARN_HOURS, None),
             (BARN_HOURS, "in"), (BARN_EDIT, None), (BARN_EDIT, "out")),
            open_reader,
        )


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
                ok, reply = _checked_session_call(before, "read", args, {}, issues, "before")
                require(ok, "initial stdio shed read failed")
                issues.extend(f"before {p}" for p in check_read(HTTP_INITIAL, SHED_HOURS, reply))
                answers["initial authorized read"] = (ok, key(reply))

                # Revoke team/shed in exograph.toml while stdio remains connected.
                write_config(root, ali_teams=())
                # A fresh process sees the revocation immediately and must not leak hidden content.
                clean_forbid = forbidden_tokens(
                    (SHED_HOURS, SHED_EDIT),
                    HTTP_REVOKED.notes,
                    request_args=args,
                )
                clean_ok, clean_reply, clean_err_bytes = clean_call(binary, root, env, "ali", "read", args)
                require(not clean_ok, "clean post-revoke read expected error")
                check_not_found(clean_reply)
                for leak in check_no_leak(key(clean_reply), clean_forbid):
                    issues.append(f"clean post-revoke hidden#0 read {leak}")
                for leak in check_no_leak(clean_err_bytes.decode("utf-8", errors="replace"), clean_forbid):
                    issues.append(f"clean post-revoke hidden#0 stderr {leak}")
                answers["clean post-revoke hidden#0 read"] = (clean_ok, key(clean_reply), clean_err_bytes)
                # Pre-reconnect stdio retains its opening org/people config.
                stale_ok, stale_reply = _checked_session_call(before, "read", args, {}, issues, "pre-reconnect")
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
            after_forbid = forbidden_tokens(
                (SHED_HOURS, SHED_EDIT), HTTP_REVOKED.notes
            )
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
                    denied_first=True,
                )
                issues.extend(step_issues)
                answers.update(step_answers)
                for leak in check_no_leak(after.drain_log(), after_forbid):
                    issues.append(f"reconnected stderr {leak}")
            except BaseException:
                failed = True
                raise
            finally:
                tail = after.close(allow_error=failed)
            for leak in check_no_leak(tail, after_forbid):
                issues.append(f"reconnected stderr {leak}")
        except Missing as exc:
            issues.append(f"stdio_boundary no usable result ({exc})")
        yield "stdio_boundary", (issues, answers)


def warm_samples(binary, stale=False, settle=SETTLE_SECONDS):
    for name, samples in (
        ("warm_fs", warm_fs_samples(binary, stale=stale, settle=settle)),
        ("warm_http", warm_http_samples(binary, settle=settle)),
        ("stdio_boundary", stdio_boundary_sample(binary)),
    ):
        try:
            yield from samples
        except (Missing, OSError, subprocess.TimeoutExpired) as exc:
            yield name, ([f"{name} no usable result ({_reason(exc)})"], {})
