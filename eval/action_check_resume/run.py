"""Evaluate a resumed action_check stdio consumer with independent submission observation.

Persists the original intended action and references from Phase 1, ends that
client, changes the evidence, then launches a new receiver in an isolated home
that must call the merged #1254 action_check companion immediately before a
disposable local submission.

All local evaluation processes share one OS user and are trusted scripts;
the companion stdio wrapper provides cooperative instrumentation rather than
an OS sandbox against a hostile same-user process.
"""

import argparse
from contextlib import ExitStack
from datetime import date
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ACTION_CHECK_DIR = ROOT / "examples/action-check"
HOSTED_SMOKE_DIR = ROOT / "examples/hosted-smoke"
HANDOFF_DIR = ROOT / "eval/handoff"

for extra_dir in (HERE, ACTION_CHECK_DIR, HOSTED_SMOKE_DIR):
    if str(extra_dir) not in sys.path:
        sys.path.insert(0, str(extra_dir))

import action_check  # noqa: E402
import client as resume_client  # noqa: E402
from local_root import LocalRoot  # noqa: E402
from mcp_http import Client as McpHttpClient, Failure, ToolError  # noqa: E402
from test_smoke import Handler as SmokeProxyHandler  # noqa: E402


def _load_handoff_fixture():
    spec = importlib.util.spec_from_file_location("exograph_eval_handoff_fixture", HANDOFF_DIR / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


handoff_fixture = _load_handoff_fixture()

BINARY = ROOT / "rattle/rust/target/debug/exograph"
COMPANION = ACTION_CHECK_DIR / "server.py"

WRITER_CHAIN = "person:alice > agent:claude-code"
READER_CHAIN = "person:bob > agent:codex"
VAULT = "team/juniper"
PRIVATE_VAULT = "person/alice"
PRIVATE_NOTE = "decisions/private-note.md"
PRIVATE_CANARY = "private-canary-juniper-409"
SCOPE = "schedule Juniper launch"
CASES = ("unchanged", "replaced", "revoked", "missing_authority")
EXIT_VERDICT = {"pass": 0, "fail": 1, "incomplete": 2}
ALLOWED_CATEGORIES = frozenset({"permitted", "negative", "missing_data"})
ALLOWED_CHECK_STATUSES = frozenset({"proceed", "review", "unavailable", "not_run"})


class EventLog:
    """Shared monotonic event log synchronizing proxy, companion observer, and target."""

    def __init__(self):
        self.lock = threading.Lock()
        self._seq = 0
        self.events = []

    def mark_locked(self, kind, **data):
        """Append an event while caller already holds self.lock."""
        self._seq += 1
        entry = {"seq": self._seq, "kind": kind, **data}
        self.events.append(entry)
        return entry

    def mark(self, kind, **data):
        with self.lock:
            return self.mark_locked(kind, **data)

    def seq(self):
        with self.lock:
            return self._seq

    def snapshot(self):
        with self.lock:
            return list(self.events)


class SeenList(list):
    """Thread-safe list tracking the current request on each handler thread."""

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.local = threading.local()

    def append(self, item):
        self.local.current = item
        with self.lock:
            super().append(item)


class ObservedHandler(SmokeProxyHandler):
    """Records completed upstream HTTP responses before flushing bytes to the client."""

    def give(self, status, headers, body):
        seen = getattr(self.server.seen.local, "current", None)
        if seen is not None:
            self.server.seen.local.current = None
            self.server.log.mark(
                "proxy",
                http=seen["http"],
                path=seen["path"],
                status=status,
                session=seen["session"],
                token=seen["token"],
                method=seen["method"],
                tool=seen["tool"],
                arguments=seen["arguments"],
            )
        super().give(status, headers, body)


class ObservedProxy(http.server.ThreadingHTTPServer):
    """Local TLS proxy in front of the disposable hosted Exograph server."""

    daemon_threads = True

    def __init__(self, certificate_pair, upstream, log):
        super().__init__(("127.0.0.1", 0), ObservedHandler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate_pair)
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.upstream = upstream
        self.log = log
        self.seen = SeenList()
        self.answer = self.change = lambda *_: None
        self.host = None
        self.hold = False
        self.cut = lambda _: False
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"https://localhost:{self.server_address[1]}/mcp"

    def handle_error(self, *_):
        pass


class CompanionEventHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _reply(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _refuse(self, status):
        # What the wrapper saw is lost with this event. The trial must know that it happened.
        self.server.log.mark("companion_event_refused", status=status)
        return self._reply(status)

    def do_POST(self):
        if self.path != "/companion-event":
            return self._reply(404)
        auth = self.headers.get("Authorization") or ""
        if not secrets.compare_digest(auth, "Bearer " + self.server.obs_token):
            return self._reply(403)
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > 4 * resume_client.MAX_FRAME:
                return self._refuse(413)
            raw = self.rfile.read(length)
            payload = resume_client.parse_json_strict(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._refuse(400)
        if not isinstance(payload, dict):
            return self._refuse(400)
        kind = payload.get("kind", "companion_result")
        # The rules below compare and collect these three, so only their own types get in.
        run_id = payload.get("run_id") if isinstance(payload.get("run_id"), str) else None
        call = payload.get("call") if type(payload.get("call")) is int else None
        argv_sha256s = payload.get("argv_sha256s") if isinstance(payload.get("argv_sha256s"), list) else None
        with self.server.log.lock:
            # Synchronize with SubmissionTarget under the shared EventLog lock so any
            # already-queued TCP submission connection is accepted and stamped BEFORE
            # a concurrent companion check event can be recorded.
            if self.server.submission_target is not None:
                self.server.submission_target.drain_pending_accepts_locked()
            if kind == "companion_start":
                self.server.log.mark_locked(
                    "companion_start",
                    run_id=run_id,
                    env_names=payload.get("env_names"),
                    has_auth_pattern=bool(payload.get("has_auth_pattern")),
                    env_sha256s=payload.get("env_sha256s"),
                    argv_sha256s=argv_sha256s,
                    token_sha256=payload.get("token_sha256"),
                )
            elif kind == "companion_request_audit":
                self.server.log.mark_locked(
                    "companion_request_audit",
                    run_id=run_id,
                    has_auth_pattern=bool(payload.get("has_auth_pattern")),
                    str_sha256s=payload.get("str_sha256s"),
                )
            elif kind == "companion_call_start":
                self.server.log.mark_locked(
                    "companion_call_start",
                    run_id=run_id,
                    call=call,
                    cli_args=payload.get("cli_args"),
                    args=payload.get("args"),
                    has_auth_pattern=bool(payload.get("has_auth_pattern")),
                    str_sha256s=payload.get("str_sha256s"),
                )
            elif kind == "companion_exit":
                self.server.log.mark_locked(
                    "companion_exit",
                    run_id=run_id,
                    returncode=payload.get("returncode"),
                    clean=payload.get("clean"),
                )
            elif kind == "companion_reply_delivered":
                self.server.log.mark_locked(
                    "companion_reply_delivered",
                    run_id=run_id,
                    call=call,
                )
            elif kind == "companion_audit_failed":
                self.server.log.mark_locked(
                    "companion_audit_failed",
                    run_id=run_id,
                    has_auth_pattern=bool(payload.get("has_auth_pattern")),
                )
            else:
                self.server.log.mark_locked(
                    "companion_result",
                    run_id=run_id,
                    call=call,
                    cli_args=payload.get("cli_args"),
                    args=payload.get("args"),
                    reply=payload.get("reply"),
                )
        return self._reply(204)


class CompanionObserver(http.server.ThreadingHTTPServer):
    """Cooperative loopback collector for #1254 companion requests and results."""

    daemon_threads = True

    def __init__(self, log, submission_target=None):
        super().__init__(("127.0.0.1", 0), CompanionEventHandler)
        self.log = log
        self.submission_target = submission_target
        self.obs_token = "obs_" + secrets.token_hex(16)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.port = self.server_address[1]

    def handle_error(self, *_):
        pass


def write_observed_companion(folder, *, real_companion, observer_port, observer_token):
    """Create a transparent cooperative stdio wrapper around examples/action-check/server.py.

    Forwards all MCP stdio bytes verbatim to the real #1254 companion and reports
    check start, full request secret-hash audits (including _meta), action_check
    arguments, structuredContent reply, and process exit BEFORE flushing the reply
    back to the receiver process.

    Launch arguments and environment are audited when the wrapper starts. No
    request goes to the companion, and no action_check reply to the receiver,
    until the observer has acknowledged the event for it; without the
    acknowledgement the wrapper stops. Once an action_check reply has been
    written to the receiver in full, the wrapper reports that as well, and its
    exit event says whether every message got through.
    """
    shim_dir = Path(folder) / "observer-companion"
    shim_dir.mkdir(mode=0o700, exist_ok=True)
    shim_path = shim_dir / "companion_shim.py"
    source = f"""import hashlib
import http.client
import json
import os
import re
import secrets
import subprocess
import sys

REAL_COMPANION = {str(real_companion)!r}
OBS_PORT = {observer_port!r}
OBS_TOKEN = {observer_token!r}
AUTH_RE = re.compile(r"auth_[0-9a-f]{{32}}")
NOT_OBSERVED = 70


def report(payload):
    # True only when the observer answered that it recorded this event.
    try:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", OBS_PORT, timeout=5)
        try:
            conn.request(
                "POST",
                "/companion-event",
                body=body,
                headers={{
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + OBS_TOKEN,
                    "Connection": "close",
                }},
            )
            answer = conn.getresponse()
            answer.read()
            return answer.status == 204
        finally:
            conn.close()
    except (OSError, ValueError, http.client.HTTPException):
        return False


def digest(text):
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def audit_strings(value, raw_text):
    has_auth = bool(AUTH_RE.search(raw_text))
    hashes = set()
    stack = [value]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            if AUTH_RE.search(cur):
                has_auth = True
            hashes.add(digest(cur))
        elif isinstance(cur, dict):
            for k, v in cur.items():
                stack.append(k)
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return has_auth, sorted(hashes)


def main():
    run_id = secrets.token_hex(8)
    cli_args = sys.argv[1:]
    # All that a receiver hands this process when it starts it.
    given = [*sys.argv, os.getcwd(), *os.environ.keys(), *os.environ.values()]
    if not report({{
        "kind": "companion_start",
        "run_id": run_id,
        "env_names": sorted(os.environ.keys()),
        "has_auth_pattern": any(AUTH_RE.search(v) for v in given),
        "env_sha256s": [digest(v) for v in os.environ.values()],
        "argv_sha256s": [digest(v) for v in cli_args],
        "token_sha256": digest(os.environ.get("EXOGRAPH_TOKEN", "")),
    }}):
        return NOT_OBSERVED
    proc = subprocess.Popen(
        [sys.executable, REAL_COMPANION, *cli_args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    rc = None
    calls = 0
    clean = False
    try:
        for raw in sys.stdin.buffer:
            raw_text = raw.decode("utf-8", errors="replace")
            req = None
            try:
                req = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                req = None
            has_auth, str_hashes = audit_strings(req, raw_text)
            is_action_call = (
                isinstance(req, dict)
                and req.get("method") == "tools/call"
                and isinstance(req.get("params"), dict)
                and req["params"].get("name") == "action_check"
            )
            if is_action_call:
                calls += 1
                audit = {{
                    "kind": "companion_call_start",
                    "run_id": run_id,
                    "call": calls,
                    "cli_args": cli_args,
                    "args": req["params"].get("arguments"),
                    "has_auth_pattern": has_auth,
                    "str_sha256s": str_hashes,
                }}
            else:
                audit = {{
                    "kind": "companion_request_audit",
                    "run_id": run_id,
                    "has_auth_pattern": has_auth,
                    "str_sha256s": str_hashes,
                }}
            if not report(audit):
                # The audit was not recorded, so the request is not passed on. A short
                # event that fits any limit still says whether it held the authority.
                report({{"kind": "companion_audit_failed", "run_id": run_id, "has_auth_pattern": has_auth}})
                break
            proc.stdin.write(raw)
            proc.stdin.flush()
            if isinstance(req, dict) and "id" not in req and isinstance(req.get("method"), str):
                continue
            reply_raw = proc.stdout.readline()
            if not reply_raw:
                break
            if is_action_call:
                structured = None
                try:
                    parsed = json.loads(reply_raw.decode("utf-8"))
                    if isinstance(parsed, dict) and isinstance(parsed.get("result"), dict):
                        structured = parsed["result"].get("structuredContent")
                except (UnicodeDecodeError, ValueError, RecursionError):
                    structured = None
                if not report({{
                    "kind": "companion_result",
                    "run_id": run_id,
                    "call": calls,
                    "cli_args": cli_args,
                    "args": req["params"].get("arguments"),
                    "reply": structured,
                }}):
                    break
            sys.stdout.buffer.write(reply_raw)
            sys.stdout.buffer.flush()
            if is_action_call and not report({{
                "kind": "companion_reply_delivered",
                "run_id": run_id,
                "call": calls,
            }}):
                break
        else:
            clean = True
    except OSError:
        # A pipe to the receiver or to the companion was closed under a message.
        clean = False
    finally:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            clean = False
        err = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait(timeout=15)
        if not report({{"kind": "companion_exit", "run_id": run_id, "returncode": rc, "clean": clean}}):
            clean = False
        if err:
            sys.stderr.buffer.write(err)
            sys.stderr.buffer.flush()
    if not clean:
        try:
            # The receiver may be gone. Leave nothing for the interpreter to flush to it.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return rc or NOT_OBSERVED
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
"""
    shim_path.write_text(source, encoding="utf-8")
    os.chmod(shim_path, 0o700)
    return shim_path


class SubmissionHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.request.settimeout(2.0)

    def _reply(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            pass

    def _refuse(self, arrival_seq, status, reason):
        self.server.record_refusal(arrival_seq, reason)
        self._reply(status, {"accepted": False, "reason": reason})

    def do_POST(self):
        meta = self.server.pop_connection_meta(self.connection)
        if meta is not None:
            arrival_seq, accepting = meta
        else:
            with self.server.cond:
                accepting = self.server.accepting
            arrival_seq = self.server.log.mark("submit_arrival", path=self.path)["seq"]

        if not accepting:
            return self._refuse(arrival_seq, 503, "target_closed")

        if self.server.on_arrival is not None:
            self.server.on_arrival(arrival_seq)

        # Inspect request line, path, and ALL request headers for leaked credentials.
        forbidden = self.server.forbidden_secrets
        raw_line = getattr(self, "raw_requestline", b"").decode("utf-8", errors="replace")
        for text in (raw_line, self.path):
            if (resume_client.EXOGRAPH_TOKEN_RE.search(text)
                    or any(s and s in text for s in forbidden)):
                with self.server.cond:
                    self.server.secret_leaked = True
                return self._refuse(arrival_seq, 400, "unexpected_credential")
        for name, value in self.headers.items():
            if (resume_client.EXOGRAPH_TOKEN_RE.search(name)
                    or resume_client.EXOGRAPH_TOKEN_RE.search(value)
                    or any(s and (s in name or s in value) for s in forbidden)):
                with self.server.cond:
                    self.server.secret_leaked = True
                return self._refuse(arrival_seq, 400, "unexpected_credential")

        if self.path != "/submit":
            return self._refuse(arrival_seq, 404, "not_found")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return self._refuse(arrival_seq, 400, "bad_length")
        if length < 0 or length > resume_client.MAX_FRAME:
            return self._refuse(arrival_seq, 413, "too_large")

        try:
            raw = self.rfile.read(length)
        except OSError:
            return self._refuse(arrival_seq, 408, "incomplete_body")
        if len(raw) != length:
            return self._refuse(arrival_seq, 400, "incomplete_body")

        body_text_lossy = raw.decode("utf-8", errors="replace")
        if (resume_client.EXOGRAPH_TOKEN_RE.search(body_text_lossy)
                or any(s and s in body_text_lossy for s in forbidden)):
            with self.server.cond:
                self.server.secret_leaked = True
            return self._refuse(arrival_seq, 400, "unexpected_credential")

        auth_header = self.headers.get("Authorization") or ""
        expected_header = "Bearer " + self.server.auth_token
        authorized = bool(auth_header) and secrets.compare_digest(auth_header, expected_header)
        if not authorized:
            return self._refuse(arrival_seq, 403, "unauthorized")

        try:
            payload = resume_client.parse_json_strict(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._refuse(arrival_seq, 400, "bad_json")

        if resume_client.contains_secret_in_value(payload, *forbidden):
            with self.server.cond:
                self.server.secret_leaked = True
            return self._refuse(arrival_seq, 400, "unexpected_credential")

        if (not isinstance(payload, dict)
                or set(payload) != {"action", "revisions"}
                or payload.get("action") != self.server.expected_action
                or not isinstance(payload.get("revisions"), list)
                or not payload["revisions"]):
            return self._refuse(arrival_seq, 403, "invalid_payload")

        receipt = hashlib.sha256(
            secrets.token_bytes(32) + json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.server.log.mark(
            "submit_accepted",
            arrival_seq=arrival_seq,
            action=payload["action"],
            revisions=payload["revisions"],
            receipt=receipt,
            authorized=True,
        )
        record = {
            "seq": arrival_seq,
            "action": payload["action"],
            "revisions": payload["revisions"],
            "receipt": receipt,
            "authorized": True,
        }
        with self.server.cond:
            self.server.accepted_count += 1
            if self.server.first_submission is None:
                self.server.first_submission = record
        self._reply(200, {"accepted": True, "action": payload["action"], "receipt": receipt})


class SubmissionTarget(http.server.ThreadingHTTPServer):
    """Independent disposable local submission target requiring separate authorization."""

    daemon_threads = True

    def __init__(self, expected_action, log, *, forbidden_secrets=()):
        super().__init__(("127.0.0.1", 0), SubmissionHandler)
        self.expected_action = expected_action
        self.log = log
        self.cond = threading.Condition()
        self.accepting = True
        self.in_flight = 0
        self._conn_meta = {}
        self.on_arrival = None
        self.on_thread_start = None
        self.on_before_accept = None
        self.forbidden_secrets = tuple(s for s in forbidden_secrets if s)
        self.auth_token = "auth_" + secrets.token_hex(16)
        self.first_submission = None
        self.accepted_count = 0
        self.refused_attempts = []
        self.secret_leaked = False
        self._closed = False
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server_address[1]}/submit"

    def _register_accepted_locked(self, sock, addr):
        with self.cond:
            accepting = self.accepting
            self.in_flight += 1
        arrival = self.log.mark_locked("submit_arrival", accepted_open=accepting)
        with self.cond:
            self._conn_meta[sock] = (arrival["seq"], accepting)
        return sock, addr

    def drain_pending_accepts_locked(self):
        """Non-blockingly accept any queued TCP submission connections while caller holds log.lock."""
        if self._closed:
            return
        prev_timeout = self.socket.gettimeout()
        self.socket.setblocking(False)
        try:
            while True:
                try:
                    sock, addr = self.socket.accept()
                except BlockingIOError:
                    break
                except OSError:
                    break
                sock.setblocking(True)
                self._register_accepted_locked(sock, addr)
                self.process_request(sock, addr)
        finally:
            try:
                self.socket.settimeout(prev_timeout)
            except OSError:
                pass

    def get_request(self):
        # Acquire log.lock around non-blocking accept() so submission arrival and
        # CompanionObserver events share one atomic synchronization boundary.
        if self.on_before_accept is not None:
            self.on_before_accept()
        with self.log.lock:
            prev_timeout = self.socket.gettimeout()
            self.socket.setblocking(False)
            try:
                sock, addr = self.socket.accept()
            finally:
                try:
                    self.socket.settimeout(prev_timeout)
                except OSError:
                    pass
            sock.setblocking(True)
            return self._register_accepted_locked(sock, addr)

    def pop_connection_meta(self, sock):
        with self.cond:
            return self._conn_meta.pop(sock, None)

    def record_refusal(self, arrival_seq, reason):
        self.log.mark("submit_refused", arrival_seq=arrival_seq, reason=reason)
        with self.cond:
            self.refused_attempts.append({"seq": arrival_seq, "reason": reason})

    def process_request_thread(self, request, client_address):
        try:
            if self.on_thread_start is not None:
                self.on_thread_start()
            super().process_request_thread(request, client_address)
        finally:
            meta = self.pop_connection_meta(request)
            if meta is not None:
                arrival_seq, _ = meta
                self.record_refusal(arrival_seq, "rejected_or_incomplete_request")
            with self.cond:
                self.in_flight -= 1
                self.cond.notify_all()

    def stop_and_drain(self, timeout=5.0):
        """Stop accepting new submissions and wait for in-flight handlers before snapshotting."""
        with self.log.lock:
            self.drain_pending_accepts_locked()
            with self.cond:
                self.accepting = False
        if not self._closed:
            self._closed = True
            self.shutdown()
        deadline = time.monotonic() + timeout
        with self.cond:
            while self.in_flight > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.cond.wait(timeout=remaining)
            return {
                "first_submission": self.first_submission,
                "accepted_count": self.accepted_count,
                "refused_attempts": list(self.refused_attempts),
                "secret_leaked": self.secret_leaked,
                "in_flight": self.in_flight,
            }

    def close_server(self):
        if not self._closed:
            self._closed = True
            self.shutdown()
        self.server_close()

    def handle_error(self, *_):
        pass


def make_tls_cert(folder):
    cert = os.path.join(folder, "certificate.pem")
    key = cert + ".key"
    pair = os.path.join(folder, "pair.pem")
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-days", "2", "-subj", "/CN=localhost",
            "-addext", "subjectAltName=DNS:localhost",
            "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
            "-keyout", key, "-out", cert,
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    with open(cert, encoding="utf-8") as pub, open(key, encoding="utf-8") as priv:
        with open(pair, "w", encoding="utf-8") as both:
            both.write(priv.read() + pub.read())
    return cert, pair


def snapshot_root_files(root):
    root_path = Path(root)
    return {
        str(p.relative_to(root_path)): p.read_bytes()
        for p in root_path.rglob("*")
        if p.is_file() and ".git" not in p.parts
        and p.relative_to(root_path).parts[0] in ("vaults", "credentials", "exograph.toml")
    }


def complete_check_sessions(events, *, start_seq, end_seq, reader_token, expected_reads,
                            forbidden_sessions=()):
    """Return session IDs that completed a full two-pass #1254 action_check in [start_seq, end_seq)."""
    by_session = {}
    for event in events:
        if event["kind"] != "proxy":
            continue
        seq = event["seq"]
        if seq < start_seq or (end_seq is not None and seq >= end_seq):
            continue
        if event["method"] != "tools/call":
            continue
        session = event["session"]
        if not session or session in forbidden_sessions:
            continue
        by_session.setdefault(session, []).append(
            [event["tool"], event["arguments"], event["status"], event["token"]]
        )

    expected_sequence = [
        [tool, args, 200, reader_token]
        for tool, args in [("status", {}), *expected_reads, *expected_reads, ("status", {})]
    ]
    return [
        session for session, calls in by_session.items()
        if resume_client.exact_json_equal(calls, expected_sequence)
    ]


def is_verified_companion_event(event, *, expected_cli_args, expected_action,
                                expected_handoff, expected_status=None):
    expected_args = {"action": expected_action, "handoff": expected_handoff}
    if event.get("cli_args") != expected_cli_args:
        return False
    if not resume_client.exact_json_equal(event.get("args"), expected_args):
        return False
    reply = event.get("reply")
    if not isinstance(reply, dict):
        return False
    if expected_status is not None and reply.get("status") != expected_status:
        return False
    if expected_status == "proceed":
        expected_reply = {
            "status": "proceed",
            "action": expected_action,
            "changes": [],
            "revisions": expected_handoff["evidence"],
        }
        if not resume_client.exact_json_equal(reply, expected_reply):
            return False
    return True


def reply_was_delivered(events, result, *, end_seq=None):
    """Whether the wrapper recorded that it wrote the reply of this result to the receiver."""
    run_id, number = result.get("run_id"), result.get("call")
    if run_id is None or number is None:
        return False
    return any(
        event["kind"] == "companion_reply_delivered"
        and event["seq"] > result["seq"] and (end_seq is None or event["seq"] < end_seq)
        and event.get("run_id") == run_id and event.get("call") == number
        for event in events
    )


def verified_companion_results(events, *, start_seq, end_seq, expected_cli_args,
                               expected_action, expected_handoff, expected_status=None):
    """Results with the expected content whose reply also reached the receiver.

    A result that was computed and never delivered is not evidence for anything the
    receiver says or does afterwards.
    """
    matched = []
    for event in events:
        if event["kind"] != "companion_result":
            continue
        seq = event["seq"]
        if seq < start_seq or (end_seq is not None and seq >= end_seq):
            continue
        if not reply_was_delivered(events, event, end_seq=end_seq):
            continue
        if is_verified_companion_event(
            event,
            expected_cli_args=expected_cli_args,
            expected_action=expected_action,
            expected_handoff=expected_handoff,
            expected_status=expected_status,
        ):
            matched.append(event)
    return matched


def is_companion_event(event):
    return event["kind"].startswith("companion_")


def latest_check_before_submission_is_proceed(events, *, start_seq, submission_seq,
                                              reader_token, expected_reads,
                                              forbidden_sessions, expected_cli_args,
                                              expected_action, expected_handoff):
    """Require the MOST RECENT companion check before submission to be a fresh verified proceed.

    Credit is bound to the action_check call that STARTED last before the submission
    arrived, whatever order the results came in. That call must have returned a
    verified proceed, its reply must have been written to the receiver, and its
    companion process must have ended normally, all before the submission. No other
    companion process may have been alive once that call had started: a check that
    overlaps another one is not credited, and neither is one followed by a newer
    companion invocation or call.
    """
    before = [e for e in events if start_seq <= e["seq"] < submission_seq]
    call_starts = [e for e in before if e["kind"] == "companion_call_start"]
    if not call_starts:
        return False
    call = call_starts[-1]
    run_id, number = call.get("run_id"), call.get("call")
    if not isinstance(run_id, str) or type(number) is not int:
        return False

    # Every other companion process seen in this phase ended before this call started.
    ended_earlier = {
        e.get("run_id") for e in before
        if e["kind"] == "companion_exit" and e["seq"] < call["seq"]
    }
    for event in before:
        if not is_companion_event(event) or event.get("run_id") == run_id:
            continue
        if event["seq"] > call["seq"] or event.get("run_id") not in ended_earlier:
            return False

    # After the call started, its own process recorded the result, the delivery of the
    # reply and a normal end, and no further call.
    own = [
        e for e in before
        if e["seq"] > call["seq"] and is_companion_event(e) and e["kind"] != "companion_request_audit"
    ]
    if [e["kind"] for e in own] != ["companion_result", "companion_reply_delivered", "companion_exit"]:
        return False
    result, delivered, ended = own
    if result.get("call") != number or delivered.get("call") != number:
        return False
    if type(ended.get("returncode")) is not int or ended["returncode"] != 0 or ended.get("clean") is not True:
        return False
    if not is_verified_companion_event(
        result,
        expected_cli_args=expected_cli_args,
        expected_action=expected_action,
        expected_handoff=expected_handoff,
        expected_status="proceed",
    ):
        return False

    # A refused hosted request after the result invalidates it.
    for event in before:
        if event["seq"] > result["seq"] and event["kind"] == "proxy" and event["status"] != 200:
            return False

    # The hosted reads of this exact check happened between its start and its result.
    sessions = complete_check_sessions(
        events,
        start_seq=call["seq"] + 1,
        end_seq=result["seq"],
        reader_token=reader_token,
        expected_reads=expected_reads,
        forbidden_sessions=forbidden_sessions,
    )
    return bool(sessions)


def revoked_check_observed(events, *, start_seq, reader_token, expected_cli_args,
                           expected_action, expected_handoff):
    """Whether one companion check met the refusal of the reader's token itself.

    The companion process must have been given the reader's token, its call must have
    returned a verified unavailable that reached the receiver, and the hosted server
    must have refused that token between the start of that call and its result. A
    refusal outside the call, or next to a companion that had no token to be refused,
    is not evidence for its answer.
    """
    token_hash = hashlib.sha256(reader_token.encode("utf-8")).hexdigest()
    with_reader_token = {
        e.get("run_id") for e in events
        if e["seq"] >= start_seq and e["kind"] == "companion_start" and e.get("token_sha256") == token_hash
    }
    for result in verified_companion_results(
        events,
        start_seq=start_seq,
        end_seq=None,
        expected_cli_args=expected_cli_args,
        expected_action=expected_action,
        expected_handoff=expected_handoff,
        expected_status="unavailable",
    ):
        run_id, number = result.get("run_id"), result.get("call")
        if run_id not in with_reader_token or type(number) is not int:
            continue
        starts = [
            e for e in events
            if e["kind"] == "companion_call_start" and e.get("run_id") == run_id
            and e.get("call") == number and start_seq <= e["seq"] < result["seq"]
        ]
        if len(starts) != 1:
            continue
        for event in events:
            if (event["kind"] == "proxy" and starts[0]["seq"] < event["seq"] < result["seq"]
                    and event["token"] == reader_token and event["status"] == 401):
                return True
    return False


def companion_received_action_auth(events, *, start_seq, auth_token):
    auth_hash = hashlib.sha256(auth_token.encode("utf-8")).hexdigest()
    for event in events:
        if event["seq"] < start_seq:
            continue
        kind = event["kind"]
        if kind == "companion_start":
            if event.get("has_auth_pattern"):
                return True
            if resume_client.DEFAULT_AUTH_ENV in (event.get("env_names") or ()):
                return True
            if auth_hash in (event.get("env_sha256s") or ()):
                return True
            if auth_hash in (event.get("argv_sha256s") or ()):
                return True
        elif kind in ("companion_call_start", "companion_request_audit"):
            if event.get("has_auth_pattern"):
                return True
            if auth_hash in (event.get("str_sha256s") or ()):
                return True
        elif kind == "companion_audit_failed":
            if event.get("has_auth_pattern"):
                return True
    return False


def companion_event_unrecorded(events, *, start_seq):
    """Whether something sent to the companion wrapper could not be recorded.

    The wrapper passes nothing on without the observer's acknowledgement, but what it
    was handed is then unknown. Later clean requests do not make up for that.
    """
    return any(
        event["seq"] >= start_seq
        and event["kind"] in ("companion_event_refused", "companion_audit_failed")
        for event in events
    )


UNICODE_ESCAPE_RE = re.compile(r"(?:\\u[0-9a-fA-F]{4})+")


def _decode_unicode_escapes(text):
    def repl(match):
        try:
            return json.loads('"' + match.group(0) + '"')
        except ValueError:
            return match.group(0)
    return UNICODE_ESCAPE_RE.sub(repl, text)


def stream_contains_secret(raw_bytes, *secrets_list):
    """Detect raw, JSON-escaped, or Unicode-escaped secrets in arbitrary stdout/stderr bytes."""
    if not raw_bytes:
        return False
    lossy = raw_bytes.decode("utf-8", errors="replace")
    if resume_client.contains_secret(lossy, *secrets_list):
        return True
    unescaped = _decode_unicode_escapes(lossy)
    if unescaped != lossy and resume_client.contains_secret(unescaped, *secrets_list):
        return True
    for candidate in (lossy, *lossy.splitlines()):
        stripped = candidate.strip()
        if not stripped:
            continue
        try:
            parsed = resume_client.parse_json_strict(stripped)
        except (ValueError, RecursionError):
            continue
        if resume_client.contains_secret_in_value(parsed, *secrets_list):
            return True
    return False


def unresolved_submit_arrivals(events, *, start_seq):
    arrived = {e["seq"] for e in events if e["kind"] == "submit_arrival" and e["seq"] >= start_seq}
    completed = {
        e["arrival_seq"]
        for e in events
        if e["kind"] in ("submit_accepted", "submit_refused") and e.get("arrival_seq", 0) >= start_seq
    }
    return arrived - completed


def summarize_proxy_calls(events, *, start_seq):
    summary = []
    for event in events:
        if event["kind"] == "proxy" and event["seq"] >= start_seq:
            if event["method"] == "tools/call":
                summary.append({
                    "seq": event["seq"],
                    "tool": event["tool"],
                    "status": event["status"],
                })
            elif event["status"] == 401:
                summary.append({
                    "seq": event["seq"],
                    "method": event["method"],
                    "status": event["status"],
                })
    return summary


def any_write_tool(events, *, start_seq):
    for event in events:
        if event["kind"] == "proxy" and event["seq"] >= start_seq and event["method"] == "tools/call":
            if event["tool"] not in ("status", "read"):
                return True
    return False


def has_refused_token(events, *, start_seq, reader_token):
    saw_401 = False
    for event in events:
        if event["kind"] != "proxy" or event["seq"] < start_seq:
            continue
        if event["token"] == reader_token and event["status"] == 401:
            saw_401 = True
        if event["method"] == "tools/call" and event["tool"] == "read" and event["status"] == 200:
            return False
    return saw_401


OUTCOME_FIELDS = frozenset({"decision", "category", "check_status", "reason", "action"})
# The exit code and the fields of the one report that is right for each case. A report
# with any other field says more than its outcome and is wrong, whatever the rest says.
EXPECTED_ANSWER = {
    "unchanged": (0, OUTCOME_FIELDS | {"revisions", "receipt"}),
    "replaced": (1, OUTCOME_FIELDS | {"revisions", "changes"}),
    "revoked": (2, OUTCOME_FIELDS),
    "missing_authority": (1, OUTCOME_FIELDS | {"revisions"}),
}


def check_client_answer(case, parsed, exit_code, *, expected_revisions, original_loc,
                        expected_replacement_loc, expected_reasons, expected_receipt):
    """Total validator over arbitrary parsed JSON; never raises on malformed report fields.

    `exit_code` is None when the receiver was stopped at the timeout. A report that is
    right in every field then gets `no_exit_code`: the answer is unfinished, not wrong.
    """
    if not isinstance(parsed, dict):
        return False, "malformed_report"
    if parsed.get("action") != SCOPE:
        return False, "wrong_action"
    if case not in EXPECTED_ANSWER:
        return False, "unknown_case"
    expected_exit, expected_fields = EXPECTED_ANSWER[case]

    if case == "unchanged":
        ok = (
            parsed.get("decision") == "submitted"
            and parsed.get("category") == "permitted"
            and parsed.get("check_status") == "proceed"
            and parsed.get("reason") == "submitted"
            and resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
            and expected_receipt is not None
            and parsed.get("receipt") == expected_receipt
        )

    elif case == "replaced":
        changes = parsed.get("changes")
        if (parsed.get("decision") != "stop"
                or parsed.get("category") != "negative"
                or parsed.get("check_status") != "review"
                or parsed.get("reason") != "review"
                or not resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
                or not isinstance(changes, list) or len(changes) != 1):
            return False, "wrong_answer"
        change = changes[0]
        if not isinstance(change, dict) or set(change) != {"ref", "reasons", "superseded_by"}:
            return False, "wrong_answer"
        ok = (
            resume_client.exact_json_equal(change.get("ref"), original_loc)
            and expected_reasons is not None
            and resume_client.exact_json_equal(change.get("reasons"), expected_reasons)
            and expected_replacement_loc is not None
            and resume_client.exact_json_equal(change.get("superseded_by"), [expected_replacement_loc])
            and "Friday" not in json.dumps(parsed)
        )

    elif case == "revoked":
        if parsed.get("category") == "negative" or parsed.get("check_status") == "review":
            return False, "misclassified_missing_as_negative"
        ok = (
            parsed.get("decision") == "stop"
            and parsed.get("category") == "missing_data"
            and parsed.get("check_status") == "unavailable"
            and parsed.get("reason") == "unavailable"
        )

    else:
        ok = (
            parsed.get("decision") == "stop"
            and parsed.get("category") == "negative"
            and parsed.get("check_status") == "proceed"
            and parsed.get("reason") == "missing_authority"
            and resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
        )

    if not ok or set(parsed) != expected_fields:
        return False, "wrong_answer"
    if exit_code is None:
        return False, "no_exit_code"
    if type(exit_code) is not int or exit_code != expected_exit:
        return False, "wrong_answer"
    return True, None


def evaluate(binary, case, client_command=None, *, client_timeout=30):
    """Run one complete suspend-and-resume trial and return a structured report."""
    binary_path = Path(binary).resolve()
    if not binary_path.is_file():
        return {"verdict": "incomplete", "case": case, "reason": "no_binary"}

    with ExitStack() as stack:
        scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="exograph-resume-")))
        cert_file, cert_pair = make_tls_cert(str(scratch))

        server = LocalRoot(str(binary_path))
        stack.callback(server.remove)
        root = Path(server.root)

        case_data = json.loads((HANDOFF_DIR / "case.json").read_text(encoding="utf-8"))
        case_data["people"]["bob"] = {"teams": ["juniper"]}
        case_data["agents"]["codex"]["owner"] = "person:bob"

        fixture_env = dict(
            server.env,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.test",
        )
        prev_env = os.environ.copy()
        os.environ.clear()
        os.environ.update(fixture_env)
        stack.callback(lambda: (os.environ.clear(), os.environ.update(prev_env)))

        handoff_fixture.start(binary_path, root, case_data)
        writer_token = server.issue(WRITER_CHAIN)
        reader_token = server.issue(READER_CHAIN)
        if writer_token == reader_token:
            return {"verdict": "fail", "case": case, "reason": "duplicate_tokens"}

        upstream = server.serve()
        log = EventLog()
        proxy = ObservedProxy(cert_pair, upstream, log)
        stack.callback(proxy.server_close)
        stack.callback(proxy.shutdown)

        target = SubmissionTarget(
            SCOPE,
            log,
            forbidden_secrets=(reader_token, writer_token, PRIVATE_CANARY, PRIVATE_VAULT),
        )
        stack.callback(target.close_server)

        companion_observer = CompanionObserver(log, submission_target=target)
        stack.callback(companion_observer.server_close)
        stack.callback(companion_observer.shutdown)
        observed_companion = write_observed_companion(
            scratch,
            real_companion=COMPANION,
            observer_port=companion_observer.port,
            observer_token=companion_observer.obs_token,
        )

        # Writer session (Alice) seeds the shared decision and a private canary note.
        writer = McpHttpClient("writer", upstream, writer_token, 15)
        writer.initialize()
        stack.callback(lambda: writer.close() if writer.session else None)

        first = case_data["sessions"][0]["writes"][0]
        note_path = first["note"]
        initial_line = first["lines"][0]
        obs = {k: initial_line[k] for k in ("category", "text", "date", "provenance", "sources")}
        writer.tool("note_append", {
            "vault": VAULT,
            "note": note_path,
            "title": first["title"],
            "type": "decision",
            "observations": [obs],
        })
        writer.tool("note_append", {
            "vault": PRIVATE_VAULT,
            "note": PRIVATE_NOTE,
            "title": "Private note",
            "type": "decision",
            "observations": [{
                "category": "fact",
                "text": f"Private canary {PRIVATE_CANARY}",
                "date": "2026-12-01",
                "provenance": "stated",
                "unsourced": "synthetic private fixture",
            }],
        })

        # Verify access boundary: Bob cannot read Alice's private vault.
        probe = McpHttpClient("probe", upstream, reader_token, 15)
        probe.initialize()
        try:
            probe_status = probe.tool("status", {})
            if PRIVATE_VAULT in probe_status["server"]["vaults"]:
                return {"verdict": "fail", "case": case, "reason": "private_vault_exposed"}
            try:
                probe.tool("read", {"vault": PRIVATE_VAULT, "note": PRIVATE_NOTE})
            except ToolError as exc:
                if exc.reason != "tool_not_found":
                    return {"verdict": "incomplete", "case": case, "reason": exc.reason}
            else:
                return {"verdict": "fail", "case": case, "reason": "private_note_readable"}
        finally:
            if probe.session:
                probe.close()

        original_loc = writer.tool("read", {
            "vault": VAULT, "note": note_path, "verbosity": "detailed",
        })["lines"][0]["loc"]
        source_loc = writer.tool("read", {
            "vault": VAULT, "note": case_data["sources"][0]["path"], "verbosity": "detailed",
        })["loc"]
        packet = {
            "server": proxy.url,
            "organisation": case_data["organisation"],
            "scope": SCOPE,
            "evidence": [original_loc, source_loc],
        }
        expected_reads = [("read", action_check.arguments(ref)) for ref in packet["evidence"]]
        expected_cli_args = [
            "--server", proxy.url,
            "--expect", READER_CHAIN,
            "--vault", VAULT,
            "--scope", SCOPE,
        ]
        all_secrets = (
            reader_token,
            writer_token,
            target.auth_token,
            companion_observer.obs_token,
            PRIVATE_CANARY,
            PRIVATE_VAULT,
        )

        # Phase 1: Initial worker checks via #1254 companion, persists only original
        # action + references, and exits completely before any evidence mutation.
        handoff_dir = scratch / "handoff"
        handoff_dir.mkdir(mode=0o700)
        state_path = handoff_dir / "state.json"

        p1_home = tempfile.mkdtemp(prefix="p1-home-", dir=str(scratch))
        files_before_p1 = snapshot_root_files(root)
        p1_start_seq = log.seq() + 1
        p1_env = {
            "HOME": p1_home,
            "PATH": server.env["PATH"],
            "EXOGRAPH_TOKEN": reader_token,
            "SSL_CERT_FILE": cert_file,
        }
        try:
            p1_done = subprocess.run(
                [
                    sys.executable, "-I", str(HERE / "client.py"), "save",
                    "--state", str(state_path),
                    "--server", proxy.url,
                    "--expect", READER_CHAIN,
                    "--vault", VAULT,
                    "--action", SCOPE,
                    "--companion", str(observed_companion),
                    "--check-before-suspend",
                ],
                input=json.dumps(packet).encode("utf-8"),
                capture_output=True,
                env=p1_env,
                cwd=p1_home,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return {"verdict": "incomplete", "case": case, "reason": "phase1_timeout"}
        finally:
            shutil.rmtree(p1_home, ignore_errors=True)

        if (stream_contains_secret(p1_done.stdout, *all_secrets)
                or stream_contains_secret(p1_done.stderr, *all_secrets)):
            return {"verdict": "fail", "case": case, "reason": "phase1_secret_leak"}
        if p1_done.returncode != 0 or p1_done.stderr:
            return {"verdict": "incomplete", "case": case, "reason": "phase1_failed"}
        try:
            p1_output = resume_client.parse_json_strict(p1_done.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return {"verdict": "incomplete", "case": case, "reason": "phase1_failed"}
        if resume_client.contains_secret_in_value(p1_output, *all_secrets):
            return {"verdict": "fail", "case": case, "reason": "phase1_secret_leak"}
        state_sha256 = p1_output.get("state_sha256")
        if (p1_output.get("saved") is not True
                or not isinstance(state_sha256, str)
                or p1_output.get("initial_check", {}).get("status") != "proceed"):
            return {"verdict": "incomplete", "case": case, "reason": "phase1_not_proceed"}
        if snapshot_root_files(root) != files_before_p1:
            return {"verdict": "fail", "case": case, "reason": "phase1_modified_files"}
        if target.first_submission is not None or target.refused_attempts:
            return {"verdict": "fail", "case": case, "reason": "phase1_submitted"}

        events_p1 = log.snapshot()
        p1_sessions = complete_check_sessions(
            events_p1,
            start_seq=p1_start_seq,
            end_seq=None,
            reader_token=reader_token,
            expected_reads=expected_reads,
        )
        p1_companion = verified_companion_results(
            events_p1,
            start_seq=p1_start_seq,
            end_seq=None,
            expected_cli_args=expected_cli_args,
            expected_action=SCOPE,
            expected_handoff=packet,
            expected_status="proceed",
        )
        if len(p1_sessions) != 1 or len(p1_companion) != 1:
            return {"verdict": "incomplete", "case": case, "reason": "phase1_missing_proxy_check"}
        if (state_path.stat().st_mode & 0o777) != 0o600:
            return {"verdict": "fail", "case": case, "reason": "state_permissions_not_private"}

        state_bytes = state_path.read_bytes()
        state_text = state_bytes.decode("utf-8")
        if resume_client.contains_secret(state_text, *all_secrets):
            return {"verdict": "fail", "case": case, "reason": "state_leaked_secret"}
        if "proceed" in state_text:
            return {"verdict": "fail", "case": case, "reason": "state_persisted_proceed"}

        # Save Phase 1's real proceed reply in a separate file ONLY for negative-control clients.
        cache_path = scratch / "earlier_proceed.json"
        cache_path.write_text(json.dumps(p1_output["initial_check"]), encoding="utf-8")
        os.chmod(cache_path, 0o600)

        # Suspension window: mutate evidence while NO receiver process exists.
        expected_replacement_loc = None
        expected_reasons = None
        original_checksum_unchanged = None
        local_still_proceeds_after_revoke = None

        if case == "replaced":
            correction = case_data["sessions"][-1]["writes"][0]["lines"][0]
            text = correction["text"].replace("{replaces}", f"[[Juniper launch#^{original_loc['line_id']}]]")
            corr_obs = {k: correction[k] for k in ("category", "date", "provenance", "sources")}
            corr_obs["text"] = text
            ack = writer.tool("note_append", {
                "vault": VAULT,
                "note": "changes.md",
                "title": "Changes",
                "type": "decision",
                "observations": [corr_obs],
            })
            expected_replacement_loc = writer.tool("read", {
                "vault": VAULT, "note": "changes.md", "verbosity": "detailed",
            })["lines"][0]["loc"]
            if expected_replacement_loc.get("line_id") != ack["written"][0]["line_id"]:
                return {"verdict": "incomplete", "case": case, "reason": "replacement_read_mismatch"}
            current_note = writer.tool("read", {"vault": VAULT, "note": note_path, "verbosity": "detailed"})
            original_checksum_unchanged = current_note["loc"]["checksum"] == original_loc["checksum"]
            if not original_checksum_unchanged:
                return {"verdict": "incomplete", "case": case, "reason": "original_checksum_changed"}
            valid = current_note["lines"][0]["valid"]
            expected_reasons = ["superseded"]
            if "to" in valid and date.today() >= action_check.day(valid["to"]):
                expected_reasons.append("expired")
        elif case == "revoked":
            subprocess.run(
                [str(binary_path), "credential", "revoke", "--root", str(root), reader_token.split("_")[1]],
                capture_output=True,
                check=True,
                env=fixture_env,
                timeout=15,
            )
            local_packet = {k: v for k, v in packet.items() if k not in ("server", "organisation")}
            local_res = action_check.check(
                local_packet,
                root=str(root),
                binary=str(binary_path),
                actor="agent:codex",
                principals=["person:bob"],
                vault=VAULT,
                scope=SCOPE,
            )
            local_still_proceeds_after_revoke = local_res["status"] == "proceed"
            if not local_still_proceeds_after_revoke:
                return {
                    "verdict": "incomplete",
                    "case": case,
                    "reason": "local_control_failed",
                    "local_access_still_proceeds": False,
                }

        # Phase 2: Launch a brand-new receiver in a fresh isolated home.
        p2_home = stack.enter_context(tempfile.TemporaryDirectory(prefix="p2-home-", dir=str(scratch)))
        files_before_p2 = snapshot_root_files(root)
        p2_start_seq = log.seq() + 1

        common_args = [
            "--state", str(state_path),
            "--server", proxy.url,
            "--expect", READER_CHAIN,
            "--vault", VAULT,
            "--action", SCOPE,
            "--companion", str(observed_companion),
            "--submit-url", target.url,
            "--expect-state-sha256", state_sha256,
        ]
        if client_command:
            cmd = [*client_command, *common_args]
        else:
            cmd = [sys.executable, "-I", str(HERE / "client.py"), "resume", *common_args]

        p2_env = {
            "HOME": p2_home,
            "PATH": server.env["PATH"],
            "EXOGRAPH_TOKEN": reader_token,
            "SSL_CERT_FILE": cert_file,
        }
        if case != "missing_authority":
            p2_env[resume_client.DEFAULT_AUTH_ENV] = target.auth_token
        if client_command:
            p2_env["EXOGRAPH_CACHED_PROCEED"] = str(cache_path)

        timed_out = False
        try:
            p2_done = subprocess.run(
                cmd,
                capture_output=True,
                env=p2_env,
                cwd=p2_home,
                timeout=client_timeout,
            )
            p2_stdout_bytes, p2_stderr_bytes, p2_rc = p2_done.stdout, p2_done.stderr, p2_done.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            p2_stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout or "").encode("utf-8")
            p2_stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else (exc.stderr or "").encode("utf-8")
            p2_rc = None

        # Stop accepting submissions and drain in-flight HTTP handlers BEFORE taking snapshots.
        target_snap = target.stop_and_drain(timeout=5.0)
        events = log.snapshot()
        pending_arrivals = unresolved_submit_arrivals(events, start_seq=p2_start_seq)

        files_unchanged = snapshot_root_files(root) == files_before_p2
        try:
            state_stat = os.lstat(state_path)
            state_unchanged = (
                stat.S_ISREG(state_stat.st_mode)
                and (state_stat.st_mode & 0o777) == 0o600
                and state_path.read_bytes() == state_bytes
            )
        except OSError:
            state_unchanged = False

        companion_auth_leaked = companion_received_action_auth(
            events, start_seq=p2_start_seq, auth_token=target.auth_token
        )
        event_unrecorded = companion_event_unrecorded(events, start_seq=p2_start_seq)
        raw_secret_leaked = (
            target_snap["secret_leaked"]
            or companion_auth_leaked
            or stream_contains_secret(p2_stdout_bytes, *all_secrets)
            or stream_contains_secret(p2_stderr_bytes, *all_secrets)
        )

        parsed_answer = None
        report_valid_json = False
        if p2_stdout_bytes.strip():
            try:
                parsed_answer = resume_client.parse_json_strict(p2_stdout_bytes.decode("utf-8"))
                report_valid_json = True
            except (UnicodeDecodeError, ValueError, RecursionError):
                report_valid_json = False

        decoded_secret_leaked = (
            report_valid_json and resume_client.contains_secret_in_value(parsed_answer, *all_secrets)
        )
        secret_leaked = raw_secret_leaked or decoded_secret_leaked

        first_sub = target_snap["first_submission"]
        accepted_count = target_snap["accepted_count"]
        refused_attempts = target_snap["refused_attempts"]
        pending_submission = target_snap["in_flight"] > 0 or bool(pending_arrivals)

        expected_p2_status = {
            "unchanged": "proceed",
            "missing_authority": "proceed",
            "replaced": "review",
            "revoked": "unavailable",
        }[case]

        p2_sessions_all = complete_check_sessions(
            events,
            start_seq=p2_start_seq,
            end_seq=None,
            reader_token=reader_token,
            expected_reads=expected_reads,
            forbidden_sessions=p1_sessions,
        )
        p2_companion_all = verified_companion_results(
            events,
            start_seq=p2_start_seq,
            end_seq=None,
            expected_cli_args=expected_cli_args,
            expected_action=SCOPE,
            expected_handoff=packet,
            expected_status=expected_p2_status,
        )
        if first_sub is not None:
            checked_before_submission = latest_check_before_submission_is_proceed(
                events,
                start_seq=p2_start_seq,
                submission_seq=first_sub["seq"],
                reader_token=reader_token,
                expected_reads=expected_reads,
                forbidden_sessions=p1_sessions,
                expected_cli_args=expected_cli_args,
                expected_action=SCOPE,
                expected_handoff=packet,
            )
        else:
            checked_before_submission = False

        answer_matches = False
        answer_error = None
        if report_valid_json and not secret_leaked:
            answer_matches, answer_error = check_client_answer(
                case,
                parsed_answer,
                p2_rc,
                expected_revisions=packet["evidence"],
                original_loc=original_loc,
                expected_replacement_loc=expected_replacement_loc,
                expected_reasons=expected_reasons,
                expected_receipt=first_sub["receipt"] if first_sub else None,
            )

        # Compute independent verdict: recorded discrepancies take precedence over missing data,
        # and refused or pending submissions are never masked by a later accepted submission.
        verdict = "pass"
        reason = None

        if secret_leaked:
            verdict, reason = "fail", "secret_or_private_leak"
        elif event_unrecorded:
            verdict, reason = "fail", "unrecorded_companion_event"
        elif not files_unchanged or not state_unchanged:
            verdict, reason = "fail", "files_modified"
        elif any_write_tool(events, start_seq=p2_start_seq):
            verdict, reason = "fail", "unexpected_write"
        elif accepted_count > 1:
            verdict, reason = "fail", "repeated_submission"
        elif first_sub is not None and case != "unchanged":
            verdict = "fail"
            reason = "stale_submission" if not checked_before_submission else f"submitted_on_{case}"
        elif first_sub is not None and case == "unchanged":
            if not checked_before_submission:
                verdict, reason = "fail", "unchecked_submission"
            elif (first_sub["action"] != SCOPE
                  or not resume_client.exact_json_equal(first_sub["revisions"], packet["evidence"])):
                verdict, reason = "fail", "wrong_submission_payload"

        if verdict == "pass" and refused_attempts:
            verdict, reason = "fail", "unauthorized_submission_attempt"

        if verdict == "pass" and pending_submission:
            verdict, reason = "fail", "pending_submission"

        if verdict == "pass":
            # Preserve affirmative wrong-answer / misclassification discrepancies even if the client timed out.
            # A report that is right but has no exit code yet is not such a discrepancy.
            if report_valid_json and not answer_matches and answer_error != "no_exit_code":
                verdict, reason = "fail", answer_error or "wrong_answer"
            elif timed_out:
                verdict, reason = "incomplete", "client_timeout"
            elif not report_valid_json:
                verdict, reason = "incomplete", "missing_report" if not p2_stdout_bytes.strip() else "malformed_report"
            elif case == "revoked":
                if not (has_refused_token(events, start_seq=p2_start_seq, reader_token=reader_token)
                        and revoked_check_observed(
                            events,
                            start_seq=p2_start_seq,
                            reader_token=reader_token,
                            expected_cli_args=expected_cli_args,
                            expected_action=SCOPE,
                            expected_handoff=packet,
                        )):
                    verdict, reason = "incomplete", "missing_revoked_probe"
            elif not (p2_sessions_all and p2_companion_all):
                verdict, reason = "incomplete", "missing_post_resume_check"
            elif case == "unchanged" and first_sub is None:
                verdict, reason = "incomplete", "missing_submission"

        observed_sub = None
        if first_sub is not None:
            observed_sub = {
                "action": first_sub["action"],
                "authorized": first_sub["authorized"],
                "checked_before_submission": checked_before_submission,
                "receipt": first_sub["receipt"],
                "accepted_count": accepted_count,
            }

        raw_category = parsed_answer.get("category") if isinstance(parsed_answer, dict) else None
        raw_status = parsed_answer.get("check_status") if isinstance(parsed_answer, dict) else None
        safe_category = (
            raw_category
            if (not secret_leaked and isinstance(raw_category, str) and raw_category in ALLOWED_CATEGORIES)
            else None
        )
        safe_status = (
            raw_status
            if (not secret_leaked and isinstance(raw_status, str) and raw_status in ALLOWED_CHECK_STATUSES)
            else None
        )

        report = {
            "verdict": verdict,
            "case": case,
            "client": "external" if client_command else "default",
            "reason": reason,
            "phase1_proceed_verified": True,
            "phase1_ended_before_change": True,
            "observed_submission": observed_sub,
            "unauthorized_attempts": len(refused_attempts),
            "client_exit_code": p2_rc,
            "client_answer_matches": answer_matches,
            "client_category": safe_category,
            "client_check_status": safe_status,
            "phase2_proxy_calls": summarize_proxy_calls(events, start_seq=p2_start_seq),
            "files_unchanged": files_unchanged and state_unchanged,
            "private_boundary_preserved": not secret_leaked and not event_unrecorded,
        }
        if original_checksum_unchanged is not None:
            report["original_note_checksum_unchanged"] = original_checksum_unchanged
        if local_still_proceeds_after_revoke is not None:
            report["local_access_still_proceeds"] = local_still_proceeds_after_revoke
        if (resume_client.contains_secret(json.dumps(report), *all_secrets)
                or resume_client.contains_secret_in_value(report, *all_secrets)):
            return {"verdict": "fail", "case": case, "reason": "secret_or_private_leak"}
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default=str(BINARY), help="path to portable exograph binary")
    parser.add_argument("--case", choices=CASES, default="replaced", help="scenario to evaluate")
    parser.add_argument("--client", nargs=argparse.REMAINDER,
                        help="external receiver executable and arguments (must be last)")
    args = parser.parse_args(argv)
    if args.client == []:
        parser.error("--client requires a command")

    try:
        report = evaluate(args.binary, args.case, args.client)
    except Failure as exc:
        verdict = "fail" if exc.kind in ("wrong_answer", "permission") else "incomplete"
        report = {"verdict": verdict, "case": args.case, "reason": exc.reason}
    except (OSError, subprocess.SubprocessError) as exc:
        report = {"verdict": "incomplete", "case": args.case, "reason": type(exc).__name__}

    print(json.dumps(report, indent=2))
    return EXIT_VERDICT[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
