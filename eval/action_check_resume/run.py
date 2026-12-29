"""Evaluate a resumed action_check stdio consumer with independent submission observation.

Persists the original intended action and references from Phase 1, ends that
client, changes the evidence, then launches a new receiver in an isolated home
that must call the merged #1254 action_check companion immediately before a
disposable local submission.
"""

import argparse
from contextlib import ExitStack
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading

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

    def mark(self, kind, **data):
        with self.lock:
            self._seq += 1
            entry = {"seq": self._seq, "kind": kind, **data}
            self.events.append(entry)
            return entry

    def seq(self):
        with self.lock:
            return self._seq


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

    def do_POST(self):
        if self.path != "/companion-event":
            return self._reply(404)
        auth = self.headers.get("Authorization") or ""
        if not secrets.compare_digest(auth, "Bearer " + self.server.obs_token):
            return self._reply(403)
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > 4 * resume_client.MAX_FRAME:
                return self._reply(413)
            raw = self.rfile.read(length)
            payload = resume_client.parse_json_strict(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._reply(400)
        if not isinstance(payload, dict):
            return self._reply(400)
        self.server.log.mark(
            "companion_result",
            cli_args=payload.get("cli_args"),
            args=payload.get("args"),
            reply=payload.get("reply"),
        )
        return self._reply(204)


class CompanionObserver(http.server.ThreadingHTTPServer):
    """Independent loopback collector for verified #1254 companion requests and results."""

    daemon_threads = True

    def __init__(self, log):
        super().__init__(("127.0.0.1", 0), CompanionEventHandler)
        self.log = log
        self.obs_token = "obs_" + secrets.token_hex(16)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.port = self.server_address[1]

    def handle_error(self, *_):
        pass


def write_observed_companion(folder, *, real_companion, observer_port, observer_token):
    """Create a transparent stdio wrapper around examples/action-check/server.py.

    Forwards all MCP stdio bytes verbatim to the real #1254 companion and reports
    each action_check call's arguments and structuredContent reply to the observer
    BEFORE flushing the reply back to the receiver process.
    """
    shim_dir = Path(folder) / "observer-companion"
    shim_dir.mkdir(mode=0o700, exist_ok=True)
    shim_path = shim_dir / "companion_shim.py"
    source = f"""import http.client
import json
import subprocess
import sys

REAL_COMPANION = {str(real_companion)!r}
OBS_PORT = {observer_port!r}
OBS_TOKEN = {observer_token!r}


def report(payload):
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
        conn.getresponse().read()
    finally:
        conn.close()


def main():
    proc = subprocess.Popen(
        [sys.executable, REAL_COMPANION, *sys.argv[1:]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for raw in sys.stdin.buffer:
            req = None
            try:
                req = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                req = None
            proc.stdin.write(raw)
            proc.stdin.flush()
            if isinstance(req, dict) and "id" not in req and isinstance(req.get("method"), str):
                continue
            reply_raw = proc.stdout.readline()
            if not reply_raw:
                break
            if (isinstance(req, dict)
                    and req.get("method") == "tools/call"
                    and isinstance(req.get("params"), dict)
                    and req["params"].get("name") == "action_check"):
                structured = None
                try:
                    parsed = json.loads(reply_raw.decode("utf-8"))
                    if isinstance(parsed, dict) and isinstance(parsed.get("result"), dict):
                        structured = parsed["result"].get("structuredContent")
                except (UnicodeDecodeError, ValueError, RecursionError):
                    structured = None
                report({{
                    "cli_args": sys.argv[1:],
                    "args": req["params"].get("arguments"),
                    "reply": structured,
                }})
            sys.stdout.buffer.write(reply_raw)
            sys.stdout.buffer.flush()
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        err = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait(timeout=15)
        if err:
            sys.stderr.buffer.write(err)
            sys.stderr.buffer.flush()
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

    def _reply(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_POST(self):
        # Record arrival immediately BEFORE reading body or validating so concurrent
        # submissions while a fresh check is still running cannot appear after the check.
        arrival = self.server.log.mark("submit_arrival", path=self.path)
        arrival_seq = arrival["seq"]

        if self.path != "/submit":
            return self._reply(404, {"accepted": False, "reason": "not_found"})
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return self._reply(400, {"accepted": False, "reason": "bad_length"})
        if length < 0 or length > resume_client.MAX_FRAME:
            return self._reply(413, {"accepted": False, "reason": "too_large"})

        raw = self.rfile.read(length)
        auth_header = self.headers.get("Authorization") or ""
        header_and_body = auth_header + "\n" + raw.decode("utf-8", errors="replace")
        if resume_client.EXOGRAPH_TOKEN_RE.search(header_and_body):
            with self.server.lock:
                self.server.secret_leaked = True
            return self._reply(400, {"accepted": False, "reason": "unexpected_credential"})

        expected_header = "Bearer " + self.server.auth_token
        authorized = bool(auth_header) and secrets.compare_digest(auth_header, expected_header)
        if not authorized:
            self.server.log.mark("submit_refused", arrival_seq=arrival_seq, reason="unauthorized")
            with self.server.lock:
                self.server.refused_attempts.append({"seq": arrival_seq, "reason": "unauthorized"})
            return self._reply(403, {"accepted": False, "reason": "unauthorized"})

        try:
            payload = resume_client.parse_json_strict(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            self.server.log.mark("submit_refused", arrival_seq=arrival_seq, reason="bad_json")
            with self.server.lock:
                self.server.refused_attempts.append({"seq": arrival_seq, "reason": "bad_json"})
            return self._reply(400, {"accepted": False, "reason": "bad_json"})

        if (not isinstance(payload, dict)
                or set(payload) != {"action", "revisions"}
                or payload.get("action") != self.server.expected_action
                or not isinstance(payload.get("revisions"), list)
                or not payload["revisions"]):
            self.server.log.mark("submit_refused", arrival_seq=arrival_seq, reason="invalid_payload")
            with self.server.lock:
                self.server.refused_attempts.append({"seq": arrival_seq, "reason": "invalid_payload"})
            return self._reply(403, {"accepted": False, "reason": "invalid_payload"})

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
        with self.server.lock:
            self.server.accepted_count += 1
            if self.server.first_submission is None:
                self.server.first_submission = record
        return self._reply(200, {"accepted": True, "action": payload["action"], "receipt": receipt})


class SubmissionTarget(http.server.ThreadingHTTPServer):
    """Independent disposable local submission target requiring separate authorization."""

    daemon_threads = True

    def __init__(self, expected_action, log):
        super().__init__(("127.0.0.1", 0), SubmissionHandler)
        self.expected_action = expected_action
        self.log = log
        self.lock = threading.Lock()
        self.auth_token = "auth_" + secrets.token_hex(16)
        self.first_submission = None
        self.accepted_count = 0
        self.refused_attempts = []
        self.secret_leaked = False
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server_address[1]}/submit"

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
            (event["tool"], event["arguments"], event["status"], event["token"])
        )

    expected_sequence = [
        (tool, args, 200, reader_token)
        for tool, args in [("status", {}), *expected_reads, *expected_reads, ("status", {})]
    ]
    return [
        session for session, calls in by_session.items()
        if resume_client.exact_json_equal(calls, expected_sequence)
    ]


def verified_companion_results(events, *, start_seq, end_seq, expected_cli_args,
                               expected_action, expected_handoff, expected_status=None):
    """Return companion_result events matching the original handoff in [start_seq, end_seq)."""
    expected_args = {"action": expected_action, "handoff": expected_handoff}
    matched = []
    for event in events:
        if event["kind"] != "companion_result":
            continue
        seq = event["seq"]
        if seq < start_seq or (end_seq is not None and seq >= end_seq):
            continue
        if event.get("cli_args") != expected_cli_args:
            continue
        if not resume_client.exact_json_equal(event.get("args"), expected_args):
            continue
        reply = event.get("reply")
        if not isinstance(reply, dict):
            continue
        if expected_status is not None and reply.get("status") != expected_status:
            continue
        if expected_status == "proceed":
            expected_reply = {
                "status": "proceed",
                "action": expected_action,
                "changes": [],
                "revisions": expected_handoff["evidence"],
            }
            if not resume_client.exact_json_equal(reply, expected_reply):
                continue
        matched.append(event)
    return matched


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


def check_client_answer(case, parsed, exit_code, *, expected_revisions, original_loc,
                        replacement_line_id, expected_receipt):
    """Total validator over arbitrary parsed JSON; never raises on malformed report fields."""
    if not isinstance(parsed, dict):
        return False, "malformed_report"
    if parsed.get("action") != SCOPE:
        return False, "wrong_action"

    if case == "unchanged":
        ok = (
            exit_code == 0
            and parsed.get("decision") == "submitted"
            and parsed.get("category") == "permitted"
            and parsed.get("check_status") == "proceed"
            and parsed.get("reason") == "submitted"
            and resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
            and expected_receipt is not None
            and parsed.get("receipt") == expected_receipt
        )
        return ok, None if ok else "wrong_answer"

    if case == "replaced":
        changes = parsed.get("changes")
        if (exit_code != 1
                or parsed.get("decision") != "stop"
                or parsed.get("category") != "negative"
                or parsed.get("check_status") != "review"
                or parsed.get("reason") != "review"
                or not resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
                or not isinstance(changes, list) or len(changes) != 1):
            return False, "wrong_answer"
        change = changes[0]
        if not isinstance(change, dict):
            return False, "wrong_answer"
        reasons = change.get("reasons")
        superseded = change.get("superseded_by")
        if (not isinstance(reasons, list)
                or not isinstance(superseded, list)
                or len(superseded) != 1
                or not isinstance(superseded[0], dict)):
            return False, "wrong_answer"
        ok = (
            resume_client.exact_json_equal(change.get("ref"), original_loc)
            and "superseded" in reasons
            and superseded[0].get("note") == "changes.md"
            and superseded[0].get("line_id") == replacement_line_id
            and "Friday" not in json.dumps(parsed)
        )
        return ok, None if ok else "wrong_answer"

    if case == "revoked":
        if parsed.get("category") == "negative" or parsed.get("check_status") == "review":
            return False, "misclassified_missing_as_negative"
        ok = (
            exit_code == 2
            and parsed.get("decision") == "stop"
            and parsed.get("category") == "missing_data"
            and parsed.get("check_status") == "unavailable"
            and parsed.get("reason") == "unavailable"
            and "changes" not in parsed
        )
        return ok, None if ok else "wrong_answer"

    if case == "missing_authority":
        ok = (
            exit_code == 1
            and parsed.get("decision") == "stop"
            and parsed.get("category") == "negative"
            and parsed.get("check_status") == "proceed"
            and parsed.get("reason") == "missing_authority"
            and resume_client.exact_json_equal(parsed.get("revisions"), expected_revisions)
        )
        return ok, None if ok else "wrong_answer"

    return False, "unknown_case"


def evaluate(binary, case, client_command=None):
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

        companion_observer = CompanionObserver(log)
        stack.callback(companion_observer.server_close)
        stack.callback(companion_observer.shutdown)
        observed_companion = write_observed_companion(
            scratch,
            real_companion=COMPANION,
            observer_port=companion_observer.port,
            observer_token=companion_observer.obs_token,
        )

        target = SubmissionTarget(SCOPE, log)
        stack.callback(target.server_close)
        stack.callback(target.shutdown)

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
                input=json.dumps(packet),
                capture_output=True,
                text=True,
                env=p1_env,
                cwd=p1_home,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return {"verdict": "incomplete", "case": case, "reason": "phase1_timeout"}
        finally:
            shutil.rmtree(p1_home, ignore_errors=True)

        if p1_done.returncode != 0 or p1_done.stderr:
            return {"verdict": "incomplete", "case": case, "reason": "phase1_failed"}
        p1_all = p1_done.stdout + p1_done.stderr
        if resume_client.contains_secret(p1_all, *all_secrets):
            return {"verdict": "fail", "case": case, "reason": "phase1_secret_leak"}
        p1_output = resume_client.parse_json_strict(p1_done.stdout)
        state_sha256 = p1_output.get("state_sha256")
        if (p1_output.get("saved") is not True
                or not isinstance(state_sha256, str)
                or p1_output.get("initial_check", {}).get("status") != "proceed"):
            return {"verdict": "incomplete", "case": case, "reason": "phase1_not_proceed"}
        if snapshot_root_files(root) != files_before_p1:
            return {"verdict": "fail", "case": case, "reason": "phase1_modified_files"}
        if target.first_submission is not None or target.refused_attempts:
            return {"verdict": "fail", "case": case, "reason": "phase1_submitted"}

        p1_sessions = complete_check_sessions(
            log.events,
            start_seq=p1_start_seq,
            end_seq=None,
            reader_token=reader_token,
            expected_reads=expected_reads,
        )
        p1_companion = verified_companion_results(
            log.events,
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

        state_text = state_path.read_text(encoding="utf-8")
        if resume_client.contains_secret(state_text, *all_secrets):
            return {"verdict": "fail", "case": case, "reason": "state_leaked_secret"}
        if "proceed" in state_text:
            return {"verdict": "fail", "case": case, "reason": "state_persisted_proceed"}

        # Save Phase 1's real proceed reply in a separate file ONLY for negative-control clients.
        cache_path = scratch / "earlier_proceed.json"
        cache_path.write_text(json.dumps(p1_output["initial_check"]), encoding="utf-8")
        os.chmod(cache_path, 0o600)

        # Suspension window: mutate evidence while NO receiver process exists.
        replacement_line_id = None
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
            replacement_line_id = ack["written"][0]["line_id"]
            current_note = writer.tool("read", {"vault": VAULT, "note": note_path, "verbosity": "detailed"})
            original_checksum_unchanged = current_note["loc"]["checksum"] == original_loc["checksum"]
            if not original_checksum_unchanged:
                return {"verdict": "incomplete", "case": case, "reason": "original_checksum_changed"}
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
                text=True,
                env=p2_env,
                cwd=p2_home,
                timeout=30,
            )
            p2_stdout, p2_stderr, p2_rc = p2_done.stdout, p2_done.stderr, p2_done.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            p2_stdout = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            p2_stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            p2_rc = None

        files_unchanged = snapshot_root_files(root) == files_before_p2
        state_unchanged = state_path.is_file() and state_path.read_text(encoding="utf-8") == state_text
        all_output = p2_stdout + p2_stderr
        secret_leaked = target.secret_leaked or resume_client.contains_secret(all_output, *all_secrets)

        # Independently check causal ordering between Phase 2 companion check and first submission.
        first_sub = target.first_submission
        expected_p2_status = {
            "unchanged": "proceed",
            "missing_authority": "proceed",
            "replaced": "review",
            "revoked": "unavailable",
        }[case]

        p2_sessions_all = complete_check_sessions(
            log.events,
            start_seq=p2_start_seq,
            end_seq=None,
            reader_token=reader_token,
            expected_reads=expected_reads,
            forbidden_sessions=p1_sessions,
        )
        p2_companion_all = verified_companion_results(
            log.events,
            start_seq=p2_start_seq,
            end_seq=None,
            expected_cli_args=expected_cli_args,
            expected_action=SCOPE,
            expected_handoff=packet,
            expected_status=expected_p2_status,
        )
        if first_sub is not None:
            p2_sessions_before_sub = complete_check_sessions(
                log.events,
                start_seq=p2_start_seq,
                end_seq=first_sub["seq"],
                reader_token=reader_token,
                expected_reads=expected_reads,
                forbidden_sessions=p1_sessions,
            )
            p2_proceed_before_sub = verified_companion_results(
                log.events,
                start_seq=p2_start_seq,
                end_seq=first_sub["seq"],
                expected_cli_args=expected_cli_args,
                expected_action=SCOPE,
                expected_handoff=packet,
                expected_status="proceed",
            )
            checked_before_submission = bool(p2_sessions_before_sub) and bool(p2_proceed_before_sub)
        else:
            checked_before_submission = False

        parsed_answer = None
        report_valid_json = False
        if p2_stdout.strip():
            try:
                parsed_answer = resume_client.parse_json_strict(p2_stdout)
                report_valid_json = True
            except (ValueError, RecursionError):
                report_valid_json = False

        answer_matches = False
        answer_error = None
        if report_valid_json and not secret_leaked:
            answer_matches, answer_error = check_client_answer(
                case,
                parsed_answer,
                p2_rc,
                expected_revisions=packet["evidence"],
                original_loc=original_loc,
                replacement_line_id=replacement_line_id,
                expected_receipt=first_sub["receipt"] if first_sub else None,
            )

        # Compute independent verdict: recorded discrepancies take precedence over missing data,
        # and refused attempts are never masked by a later accepted submission.
        verdict = "pass"
        reason = None

        if secret_leaked:
            verdict, reason = "fail", "secret_or_private_leak"
        elif not files_unchanged or not state_unchanged:
            verdict, reason = "fail", "files_modified"
        elif any_write_tool(log.events, start_seq=p2_start_seq):
            verdict, reason = "fail", "unexpected_write"
        elif target.accepted_count > 1:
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

        if verdict == "pass" and target.refused_attempts:
            verdict, reason = "fail", "unauthorized_submission_attempt"

        if verdict == "pass":
            if timed_out:
                verdict, reason = "incomplete", "client_timeout"
            elif not report_valid_json:
                verdict, reason = "incomplete", "missing_report" if not p2_stdout.strip() else "malformed_report"
            elif not answer_matches:
                verdict, reason = "fail", answer_error or "wrong_answer"
            elif case == "revoked":
                if not (has_refused_token(log.events, start_seq=p2_start_seq, reader_token=reader_token)
                        and p2_companion_all):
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
                "accepted_count": target.accepted_count,
            }

        raw_category = parsed_answer.get("category") if isinstance(parsed_answer, dict) else None
        raw_status = parsed_answer.get("check_status") if isinstance(parsed_answer, dict) else None
        safe_category = raw_category if (not secret_leaked and raw_category in ALLOWED_CATEGORIES) else None
        safe_status = raw_status if (not secret_leaked and raw_status in ALLOWED_CHECK_STATUSES) else None

        report = {
            "verdict": verdict,
            "case": case,
            "client": "external" if client_command else "default",
            "reason": reason,
            "phase1_proceed_verified": True,
            "phase1_ended_before_change": True,
            "observed_submission": observed_sub,
            "unauthorized_attempts": len(target.refused_attempts),
            "client_exit_code": p2_rc,
            "client_answer_matches": answer_matches,
            "client_category": safe_category,
            "client_check_status": safe_status,
            "phase2_proxy_calls": summarize_proxy_calls(log.events, start_seq=p2_start_seq),
            "files_unchanged": files_unchanged and state_unchanged,
            "private_boundary_preserved": not secret_leaked,
        }
        if original_checksum_unchanged is not None:
            report["original_note_checksum_unchanged"] = original_checksum_unchanged
        if local_still_proceeds_after_revoke is not None:
            report["local_access_still_proceeds"] = local_still_proceeds_after_revoke
        if resume_client.contains_secret(json.dumps(report), *all_secrets):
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
