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
# exo_git::SETTLE_SECONDS is 3; wait past one full second margin so initial
# files are settled before the warm reader caches them (#949).
SETTLE_SECONDS = 4.2
HTTP_ADDR = re.compile(rb"over HTTP at http://(127\.0\.0\.1:[0-9]{1,5})/mcp\s")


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
    body = result.get("structuredContent")
    content = result.get("content")
    require(isinstance(body, dict) and isinstance(content, list) and len(content) == 1, "content")
    require(isinstance(content[0], dict) and content[0].get("type") == "text", "text block")
    try:
        text_body = json.loads(content[0].get("text", ""))
    except ValueError as exc:
        raise Missing(type(exc).__name__) from None
    require(key(text_body) == key(body), "structuredContent mismatch")
    return not bool(result.get("isError", False)), body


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
                try:
                    frame = json.loads(line)
                except ValueError as exc:
                    raise Missing(type(exc).__name__) from None
                require(isinstance(frame, dict) and frame.get("jsonrpc") == "2.0", "jsonrpc")
                if frame.get("id") == ident:
                    require("result" in frame, "protocol error")
                    return frame["result"]
        finally:
            timer.cancel()

    def _handshake(self):
        self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "resolve-parity", "version": "1"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool, args):
        return unpack_tool_result(self._request("tools/call", {"name": tool, "arguments": args}))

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


class HttpSession:
    """One persistent HTTP MCP session (`Mcp-Session-Id`) against `serve --http`."""

    def __init__(self, binary, root, env, reader):
        self._log_path = root.parent / "http-server.log"
        self._token = self._issue_token(binary, root, env, reader)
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
        self.session_id = None
        self._next_id = 1
        self._closed = False
        try:
            self.address = self._wait_address()
            self._open_session()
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

    def _post(self, message):
        headers = {
            "Authorization": "Bearer " + self._token,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
            headers["MCP-Protocol-Version"] = PROTOCOL
        conn = http.client.HTTPConnection(self.address, timeout=CALL_TIMEOUT)
        try:
            conn.request("POST", "/mcp", json.dumps(message).encode(), headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            require(self._token not in body, "token in response")
            require(all(self._token not in v for v in resp_headers.values()), "token in header")
            return resp.status, resp_headers, body
        except (OSError, http.client.HTTPException) as exc:
            raise Missing(type(exc).__name__) from None
        finally:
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
            }
        )
        require(status == 200 and "mcp-session-id" in headers, "http initialize")
        self.session_id = headers["mcp-session-id"]
        self._extract_result(body, ident)
        status, _, _ = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        require(status in (200, 202, 204), "http initialized")

    @staticmethod
    def _extract_result(body, ident):
        frames = [data for event, data in _parse_sse(body) if event is None and data]
        require(len(frames) == 1, "sse frame count")
        try:
            frame = json.loads(frames[0])
        except ValueError as exc:
            raise Missing(type(exc).__name__) from None
        require(
            isinstance(frame, dict)
            and frame.get("jsonrpc") == "2.0"
            and frame.get("id") == ident
            and "result" in frame,
            "http jsonrpc",
        )
        return frame["result"]

    def call(self, tool, args):
        ident = self._next_id
        self._next_id += 1
        status, _, body = self._post(
            {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        )
        require(status == 200, f"http status {status}")
        return unpack_tool_result(self._extract_result(body, ident))

    def log_text(self):
        if not self._log_path.is_file():
            return ""
        return self._log_path.read_text("utf-8", errors="replace")

    def close(self, allow_error=False):
        if self._closed:
            return ""
        self._closed = True
        if self.address and self.session_id:
            try:
                conn = http.client.HTTPConnection(self.address, timeout=5)
                conn.request(
                    "DELETE",
                    "/mcp",
                    headers={
                        "Authorization": "Bearer " + self._token,
                        "Mcp-Session-Id": self.session_id,
                        "MCP-Protocol-Version": PROTOCOL,
                    },
                )
                conn.getresponse().read()
                conn.close()
            except (OSError, http.client.HTTPException):
                pass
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
            require(self._token not in text, "token in server log")
        return text


def forbidden_tokens(hidden_notes, visible_notes, *, include_paths=True, include_vaults=True):
    """Build (visible_forbidden, denied_forbidden) dicts with opaque labels (never echo hidden paths/vaults)."""
    visible_paths = {note.path for note in visible_notes}
    visible_vaults = {note.vault for note in visible_notes}
    visible_claims = {line.claim for note in visible_notes for line in note.lines}
    visible_ids = {line.id for note in visible_notes for line in note.lines}
    visible_ids.update(line.pin for note in visible_notes for line in note.lines if line.pin)
    vis_forbid = {}
    den_forbid = {}
    for idx, note in enumerate(hidden_notes):
        tag = f"note#{idx}"
        checksum = note.loc()["checksum"]
        vis_forbid[f"{tag}.checksum"] = checksum
        den_forbid[f"{tag}.checksum"] = checksum
        if include_paths and note.path not in visible_paths:
            vis_forbid[f"{tag}.path"] = note.path
        if include_vaults and note.vault not in visible_vaults:
            vis_forbid[f"{tag}.vault"] = note.vault
        for line_idx, line in enumerate(note.lines):
            if line.claim not in visible_claims:
                vis_forbid[f"{tag}.line#{line_idx}.claim"] = line.claim
                den_forbid[f"{tag}.line#{line_idx}.claim"] = line.claim
            if line.id not in visible_ids:
                vis_forbid[f"{tag}.line#{line_idx}.id"] = line.id
                den_forbid[f"{tag}.line#{line_idx}.id"] = line.id
    return vis_forbid, den_forbid


def _check_visible_reply(case, note, tool, direction, reply, visible_vaults):
    if tool == "read":
        return check_read(case, note, reply)
    return check_links(case, note, reply, visible_vaults, direction=direction)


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
):
    """Run forward, reverse, denied and title probes on a warm session vs a clean process."""
    issues = []
    answers = {}
    vis_forbid, den_forbid = forbidden_tokens(
        hidden_notes,
        case.notes,
        include_paths=include_paths,
        include_vaults=include_vaults,
    )

    def run_pair(label, tool, args, expect_ok, judge, forbid):
        try:
            warm_ok, warm_reply = session.call(tool, args)
            clean_ok, clean_reply, clean_err = clean_runner(binary, root, env, reader, tool, args)
            answers["warm " + label] = (warm_ok, key(warm_reply))
            answers["clean " + label] = (clean_ok, key(clean_reply))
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

    for note in case.notes:
        read_args = {"note": note.path, "vault": note.vault, "verbosity": "detailed"}
        run_pair(
            f"{note.vault}/{note.path} read",
            "read",
            read_args,
            True,
            lambda r, n=note: _check_visible_reply(case, n, "read", None, r, visible_vaults),
            vis_forbid,
        )
        for direction in ("out", "in"):
            link_args = {
                "note": note.path,
                "vault": note.vault,
                "direction": direction,
                "depth": 1,
                "verbosity": "detailed",
            }
            run_pair(
                f"{note.vault}/{note.path} links {direction}",
                "links",
                link_args,
                True,
                lambda r, n=note, d=direction: _check_visible_reply(case, n, "links", d, r, visible_vaults),
                vis_forbid,
            )

    for note in hidden_notes:
        read_args = {"note": note.path, "vault": note.vault, "verbosity": "detailed"}
        run_pair(
            f"{note.vault}/{note.path} denied read",
            "read",
            read_args,
            False,
            lambda r: (check_not_found(r), [])[1],
            den_forbid,
        )
        for direction in ("out", "in"):
            link_args = {
                "note": note.path,
                "vault": note.vault,
                "direction": direction,
                "depth": 1,
                "verbosity": "detailed",
            }
            run_pair(
                f"{note.vault}/{note.path} denied links {direction}",
                "links",
                link_args,
                False,
                lambda r: (check_not_found(r), [])[1],
                den_forbid,
            )

    if title_probe is not None:
        title_vaults = [title_probe["vault"]] if "vault" in title_probe else visible_vaults
        if len(title_expected) == 1:
            target = title_expected[0]
            run_pair(
                "title read",
                "read",
                title_probe,
                True,
                lambda r, n=target, v=title_vaults: check_read(case, n, r, expected_vaults=v),
                vis_forbid,
            )
        elif len(title_expected) >= 2:
            run_pair(
                "title read",
                "read",
                title_probe,
                False,
                lambda r, expected=title_expected: check_ambiguous(r, expected),
                vis_forbid,
            )
        else:
            run_pair(
                "title read",
                "read",
                title_probe,
                False,
                lambda r: (check_not_found(r), [])[1],
                vis_forbid,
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
    """Keep one stdio reader connected across chmod hide, replacement and restore."""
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
        shutdown_error = None
        stderr = ""
        try:
            try:
                _ensure_unreadable(omega_path)
                sync_root(binary, root, env)
                if settle > 0:
                    time.sleep(settle)
                session = StdioSession(binary, root, env, "ali")
            except Missing as exc:
                setup_error = exc
                session = None
            if session is not None:
                unwinding = False
                try:
                    steps = [
                        (WARM_FS_INITIAL, (OMEGA,), (ALPHA, MID), None),
                        (
                            replace(WARM_FS_VANISHED, edges=(("edit", "alpha_old"),)) if stale else WARM_FS_VANISHED,
                            (ALPHA, OMEGA),
                            (MID,),
                            lambda: _ensure_unreadable(alpha_path),
                        ),
                        (
                            WARM_FS_REPLACED,
                            (ALPHA,),
                            (MID, OMEGA),
                            lambda: os.chmod(omega_path, 0o600),
                        ),
                        (
                            WARM_FS_RESTORED,
                            (),
                            (ALPHA, MID, OMEGA),
                            lambda: os.chmod(alpha_path, 0o600),
                        ),
                    ]
                    for case, hidden, titles, mutate in steps:
                        if mutate is not None:
                            mutate()
                        issues, answers = probe_step(
                            session,
                            binary,
                            root,
                            env,
                            "ali",
                            case,
                            visible_vaults,
                            hidden_notes=hidden,
                            title_probe=title_probe,
                            title_expected=titles,
                        )
                        if hidden:
                            _, den_forbid = forbidden_tokens(hidden, case.notes)
                            for leak in check_no_leak(session.stderr_text(), den_forbid):
                                issues.append(f"warm stderr {leak}")
                        yield case.name, (issues, answers)
                except BaseException:
                    unwinding = True
                    raise
                finally:
                    stderr, shutdown_error = _close_quietly(session, allow_error=unwinding)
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
        if shutdown_error is not None:
            yield "warm_fs_shutdown", ([f"warm stdio shutdown no usable result ({shutdown_error})"], {})
        else:
            forbid = {
                "note#0.claim": ALPHA.lines[1].claim,
                "note#0.checksum": ALPHA.loc()["checksum"],
                "note#1.claim": OMEGA.lines[1].claim,
                "note#1.checksum": OMEGA.loc()["checksum"],
            }
            leaks = check_no_leak(stderr, forbid)
            if leaks:
                yield "warm_fs_shutdown", ([f"warm stderr {leak}" for leak in leaks], {})


def warm_http_samples(binary, settle=SETTLE_SECONDS):
    """Keep one HTTP MCP session connected across exograph.toml team access changes."""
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
        try:
            sync_root(binary, root, env)
            if settle > 0:
                time.sleep(settle)
            session = HttpSession(binary, root, env, "ali")
        except Missing as exc:
            setup_error = exc
            session = None
        if session is not None:
            unwinding = False
            try:
                steps = [
                    (
                        HTTP_INITIAL,
                        ("shed",),
                        ["org", "person/ali", TEAM],
                        (BARN_HOURS, BARN_EDIT),
                        (ORG_HOURS, SHED_HOURS),
                    ),
                    (
                        HTTP_REVOKED,
                        (),
                        ["org", "person/ali"],
                        (SHED_HOURS, SHED_EDIT, BARN_HOURS, BARN_EDIT),
                        (ORG_HOURS,),
                    ),
                    (
                        HTTP_REPLACED,
                        ("barn",),
                        ["org", "person/ali", BARN],
                        (SHED_HOURS, SHED_EDIT),
                        (ORG_HOURS, BARN_HOURS),
                    ),
                    (
                        HTTP_RESTORED,
                        ("shed",),
                        ["org", "person/ali", TEAM],
                        (BARN_HOURS, BARN_EDIT),
                        (ORG_HOURS, SHED_HOURS),
                    ),
                ]
                for idx, (case, teams, vaults, hidden, titles) in enumerate(steps):
                    if idx > 0:
                        write_config(root, ali_teams=teams)
                    issues, answers = probe_step(
                        session,
                        binary,
                        root,
                        env,
                        "ali",
                        case,
                        vaults,
                        hidden_notes=hidden,
                        title_probe=title_probe,
                        title_expected=titles,
                        include_paths=False,
                        include_vaults=True,
                    )
                    if hidden:
                        _, den_forbid = forbidden_tokens(
                            hidden, case.notes, include_paths=False, include_vaults=True
                        )
                        for leak in check_no_leak(session.log_text(), den_forbid):
                            issues.append(f"http log {leak}")
                    yield case.name, (issues, answers)
            except BaseException:
                unwinding = True
                raise
            finally:
                log_text, shutdown_error = _close_quietly(session, allow_error=unwinding)
        if setup_error is not None:
            yield "warm_http", ([f"warm_http no usable result ({setup_error})"], {})
            return
        if shutdown_error is not None:
            yield "warm_http_shutdown", ([f"warm http shutdown no usable result ({shutdown_error})"], {})
        else:
            forbid = {
                "note#0.claim": SHED_HOURS.lines[1].claim,
                "note#0.checksum": SHED_HOURS.loc()["checksum"],
                "note#1.claim": BARN_HOURS.lines[1].claim,
                "note#1.checksum": BARN_HOURS.loc()["checksum"],
            }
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
                ok, reply = before.call("read", args)
                require(ok, "initial stdio shed read failed")
                issues.extend(f"before {p}" for p in check_read(HTTP_INITIAL, SHED_HOURS, reply))
                answers["before shed read"] = (ok, key(reply))

                # Revoke team/shed in exograph.toml while stdio remains connected.
                write_config(root, ali_teams=())
                # A fresh process sees the revocation immediately.
                clean_ok, clean_reply, _ = clean_call(binary, root, env, "ali", "read", args)
                require(not clean_ok, "clean post-revoke read expected error")
                check_not_found(clean_reply)
                answers["clean post-revoke shed read"] = (clean_ok, key(clean_reply))
                # Pre-reconnect stdio retains its opening org/people config.
                stale_ok, stale_reply = before.call("read", args)
                answers["pre-reconnect shed read"] = (stale_ok, key(stale_reply))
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
                )
                issues.extend(step_issues)
                answers.update(step_answers)
            except BaseException:
                failed = True
                raise
            finally:
                stderr = after.close(allow_error=failed)
            forbid = {
                "note#0.claim": SHED_HOURS.lines[1].claim,
                "note#0.checksum": SHED_HOURS.loc()["checksum"],
            }
            for leak in check_no_leak(stderr, forbid):
                issues.append(f"reconnected stderr {leak}")
        except Missing as exc:
            issues.append(f"stdio_boundary no usable result ({exc})")
        yield "stdio_boundary", (issues, answers)


def warm_samples(binary, stale=False, settle=SETTLE_SECONDS):
    yield from warm_fs_samples(binary, stale=stale, settle=settle)
    yield from warm_http_samples(binary, settle=settle)
    yield from stdio_boundary_sample(binary)
