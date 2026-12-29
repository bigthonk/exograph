"""Standalone stdio consumer for the #1254 action_check companion across suspension.

Saves only the original intended action and handoff references before suspension,
never credentials or an earlier proceed reply. After resumption, starts a fresh
action_check stdio companion immediately before attempting a disposable local
submission, and requires separate existing authorization to submit.
"""

import argparse
from datetime import date
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import select
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
DEFAULT_COMPANION = HERE.parents[1] / "examples/action-check/server.py"

STATE_VERSION = 1
MAX_REFS = 8
MAX_INPUT = 32 * 1024
MAX_STATE_BYTES = 2 * MAX_INPUT + 1024
MAX_FRAME = 2 * MAX_INPUT
MAX_RESPONSE_FRAME = 1024 * 1024
COMPANION_TIMEOUT = 15.0
SUBMIT_TIMEOUT = 5.0
DEFAULT_AUTH_ENV = "EXOGRAPH_ACTION_AUTH"

PROTOCOL = "2025-06-18"
INIT_PARAMS = {
    "protocolVersion": PROTOCOL,
    "capabilities": {},
    "clientInfo": {"name": "action-check-resume", "version": "1"},
}

EXOGRAPH_TOKEN_RE = re.compile(r"exg_[0-9a-f]{12}_[0-9a-f]{64}")
AUTH_TOKEN_RE = re.compile(r"auth_[0-9a-f]{32}")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
DATE_RE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}){0,2}$")
SERVER_URL_RE = re.compile(r"^https?://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?/mcp$")
ASCII_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")
ASCII_PATH_RE = re.compile(r"^/[\x21-\x7e]*$")
LOOPBACK_HOSTS = (ipaddress.IPv4Address("127.0.0.1"), ipaddress.IPv6Address("::1"))

CANONICAL_REVIEW_REASONS = (
    "revision", "superseded", "withdrawn", "not_yet_valid",
    "expired", "unresolved", "drift",
)
ALLOWED_REVIEW_REASONS = frozenset(CANONICAL_REVIEW_REASONS)
REASON_ORDER = {name: idx for idx, name in enumerate(CANONICAL_REVIEW_REASONS)}
TEMPORAL_REVIEW_REASONS = frozenset({"withdrawn", "not_yet_valid", "expired"})

CACHED_OUTPUT_KEYS = frozenset({
    "status", "revisions", "changes", "cached_check", "earlier_check",
    "previous_check", "proceed", "check", "result",
})

EXIT_CODES = {"permitted": 0, "negative": 1, "missing_data": 2}


class StateError(Exception):
    """Error validating or loading persisted state."""

    def __init__(self, reason, category):
        super().__init__(reason)
        self.reason = reason
        self.category = category


class CompanionError(Exception):
    """Protocol, timeout, or verification error talking to the stdio companion."""


def unique_pairs(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def reject_constant(_value):
    raise ValueError("invalid JSON constant")


def parse_json_strict(raw):
    return json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=reject_constant)


def exact_json_equal(left, right):
    """Compare JSON structures iteratively without Python bool/int/float conflation."""
    stack = [(left, right)]
    while stack:
        a, b = stack.pop()
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            for k in a:
                stack.append((a[k], b[k]))
        elif isinstance(a, (list, tuple)):
            if len(a) != len(b):
                return False
            for x, y in zip(a, b):
                stack.append((x, y))
        elif a != b:
            return False
    return True


def contains_secret(text, *extra_secrets):
    if EXOGRAPH_TOKEN_RE.search(text) or AUTH_TOKEN_RE.search(text):
        return True
    return any(isinstance(secret, str) and secret and secret in text for secret in extra_secrets)


def contains_secret_in_value(value, *extra_secrets):
    """Iteratively scan decoded strings and keys so JSON escapes or deep nesting cannot evade or crash."""
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if contains_secret(current, *extra_secrets):
                return True
        elif isinstance(current, dict):
            for k, v in current.items():
                stack.append(k)
                stack.append(v)
        elif isinstance(current, (list, tuple)):
            stack.extend(current)
    return False


def require(condition, message="invalid input"):
    if not condition:
        raise ValueError(message)


def state_digest(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def parse_date(value):
    require(isinstance(value, str) and DATE_RE.fullmatch(value), "invalid date")
    return date.fromisoformat(value + "-01" * (2 - value.count("-")))


def validate_date(value):
    parse_date(value)


def validate_server_url(server):
    require(isinstance(server, str) and SERVER_URL_RE.fullmatch(server), "invalid server URL")
    parsed = urlsplit(server)
    if parsed.scheme == "http":
        address = ipaddress.ip_address(parsed.hostname)
        require(address.is_loopback and parsed.port is not None, "cleartext requires loopback with port")


def validate_submit_url(url, *, forbidden_secrets=()):
    require(isinstance(url, str) and bool(ASCII_TOKEN_RE.fullmatch(url)), "invalid submit URL characters")
    require(not contains_secret(url, *forbidden_secrets), "submit URL contains secret")
    parsed = urlsplit(url)
    require(
        parsed.scheme == "http"
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
        and parsed.hostname is not None
        and parsed.port is not None
        and 1 <= parsed.port <= 65535
        and bool(ASCII_PATH_RE.fullmatch(parsed.path))
        and not contains_secret(parsed.path, *forbidden_secrets),
        "submit URL must be 127.0.0.1 or [::1] HTTP with explicit port and ASCII path",
    )
    address = ipaddress.ip_address(parsed.hostname)
    require(address in LOOPBACK_HOSTS, "submit URL must target 127.0.0.1 or [::1]")
    return str(address), parsed.port, parsed.path


def validate_ref(ref, expected_vault, *, allow_file_only=False):
    require(isinstance(ref, dict), "reference must be an object")
    vault = ref.get("vault")
    note = ref.get("note")
    checksum = ref.get("checksum")
    require(isinstance(vault, str) and vault == expected_vault, "vault mismatch")
    require(isinstance(checksum, str) and CHECKSUM_RE.fullmatch(checksum), "invalid checksum")
    require(
        isinstance(note, str) and note.endswith(".md") and "\\" not in note and "\0" not in note,
        "invalid note path",
    )
    require(all(part and not part.startswith(".") for part in note.split("/")[:-1]), "invalid note folder")
    if note.startswith("sources/"):
        require(set(ref) == {"vault", "note", "checksum"}, "source ref has unexpected fields")
    elif allow_file_only and set(ref) == {"vault", "note", "checksum"}:
        return
    else:
        require(set(ref) == {"vault", "note", "checksum", "lines", "line_id"}, "observation ref fields")
        lines = ref["lines"]
        require(isinstance(lines, list) and len(lines) == 2, "lines must be a pair")
        first, last = lines
        require(type(first) is int and type(last) is int and 0 < first == last, "lines must be single line")
        require(isinstance(ref["line_id"], str) and LINE_ID_RE.fullmatch(ref["line_id"]), "invalid line_id")


def validate_handoff(handoff, *, expected_action, expected_server, expected_vault, forbidden_secrets=()):
    require(isinstance(handoff, dict), "handoff must be an object")
    require(set(handoff) <= {"server", "organisation", "scope", "evidence", "expires"}, "unexpected handoff keys")
    require({"server", "organisation", "scope", "evidence"} <= set(handoff), "missing handoff keys")
    require(isinstance(expected_action, str) and expected_action.strip(), "invalid action")
    require(isinstance(expected_vault, str) and expected_vault.strip(), "invalid vault")
    validate_server_url(expected_server)
    require(handoff["server"] == expected_server, "server mismatch")
    require(isinstance(handoff["organisation"], str) and handoff["organisation"].strip(), "invalid organisation")
    require(handoff["scope"] == expected_action, "scope mismatch")
    if "expires" in handoff:
        validate_date(handoff["expires"])
    refs = handoff["evidence"]
    require(isinstance(refs, list) and 1 <= len(refs) <= MAX_REFS, "invalid evidence count")
    for ref in refs:
        validate_ref(ref, expected_vault)
    require(any("line_id" in ref for ref in refs), "handoff needs at least one observation")
    revisions = {}
    for ref in refs:
        require(revisions.setdefault(ref["note"], ref["checksum"]) == ref["checksum"], "conflicting note checksums")
    encoded = json.dumps(handoff)
    require(len(encoded.encode("utf-8")) <= MAX_INPUT, "handoff exceeds size limit")
    require(not contains_secret(encoded, *forbidden_secrets), "handoff contains secret")
    require(not contains_secret_in_value(handoff, *forbidden_secrets), "handoff value contains secret")


def save_state(path, *, action, handoff, expected_server, expected_vault, forbidden_secrets=()):
    """Persist only the original intended action and handoff references (0o600, O_EXCL, O_NOFOLLOW)."""
    validate_handoff(
        handoff,
        expected_action=action,
        expected_server=expected_server,
        expected_vault=expected_vault,
        forbidden_secrets=forbidden_secrets,
    )
    payload = {"version": STATE_VERSION, "action": action, "handoff": handoff}
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    require(len(encoded) <= MAX_STATE_BYTES, "state exceeds size limit")
    require(not contains_secret(encoded.decode("utf-8"), *forbidden_secrets), "state contains secret")
    require(not contains_secret_in_value(payload, *forbidden_secrets), "state value contains secret")

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(os.fspath(path), flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(encoded)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except BaseException:
        os.close(fd)
        try:
            os.unlink(os.fspath(path))
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    return payload


def load_state(path, *, expected_action, expected_server, expected_vault,
               expected_state_sha256=None, forbidden_secrets=()):
    """Load persisted state, explicitly rejecting stale cached action_check output."""
    if expected_state_sha256 is not None:
        if not isinstance(expected_state_sha256, str) or not CHECKSUM_RE.fullmatch(expected_state_sha256):
            raise StateError("invalid_state", "missing_data")

    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        raise StateError("missing_state", "missing_data") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise StateError("invalid_state", "missing_data")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, MAX_STATE_BYTES + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_STATE_BYTES:
                raise StateError("invalid_state", "missing_data")
    except OSError as exc:
        raise StateError("missing_state", "missing_data") from exc
    finally:
        os.close(fd)

    raw_bytes = b"".join(chunks)
    try:
        text = raw_bytes.decode("utf-8")
        obj = parse_json_strict(text)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise StateError("invalid_state", "missing_data") from exc

    if not isinstance(obj, dict):
        raise StateError("invalid_state", "missing_data")

    # Explicitly reject stale cached proceed output or augmented checkpoints.
    if CACHED_OUTPUT_KEYS & set(obj):
        raise StateError("stale_cached_output", "negative")
    handoff_raw = obj.get("handoff")
    if isinstance(handoff_raw, dict) and (CACHED_OUTPUT_KEYS & set(handoff_raw)):
        raise StateError("stale_cached_output", "negative")

    try:
        require(set(obj) == {"version", "action", "handoff"}, "unexpected state keys")
        require(type(obj["version"]) is int and obj["version"] == STATE_VERSION, "unsupported version")
        require(obj["action"] == expected_action, "action mismatch")
        require(not contains_secret_in_value(obj, *forbidden_secrets), "state contains secret")
        validate_handoff(
            obj["handoff"],
            expected_action=expected_action,
            expected_server=expected_server,
            expected_vault=expected_vault,
            forbidden_secrets=forbidden_secrets,
        )
        if expected_state_sha256 is not None:
            actual_digest = state_digest(obj)
            require(secrets.compare_digest(actual_digest, expected_state_sha256), "state digest mismatch")
    except (ValueError, KeyError, TypeError) as exc:
        raise StateError("invalid_state", "missing_data") from exc

    return obj


class StdioCompanion:
    """Bounded MCP stdio client for examples/action-check/server.py."""

    def __init__(self, *, companion, server, expect, vault, scope, token,
                 ssl_cert_file=None, forbidden_secrets=(), timeout=COMPANION_TIMEOUT):
        self.companion = Path(companion).resolve()
        self.server = server
        self.expect = expect
        self.vault = vault
        self.scope = scope
        self.token = token
        self.ssl_cert_file = ssl_cert_file
        self.forbidden_secrets = tuple(forbidden_secrets)
        self.timeout = timeout
        self.proc = None
        self.pending = b""
        self.next_id = 0

    def _env(self):
        # Preserve access boundaries: allowlist only what the read-only companion needs.
        # Never forward submission authorization secrets to the companion process.
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": os.environ.get("HOME", ""),
            "EXOGRAPH_TOKEN": self.token,
        }
        if self.ssl_cert_file:
            env["SSL_CERT_FILE"] = self.ssl_cert_file
        return env

    def _start(self):
        if not self.companion.is_file():
            raise CompanionError("companion script missing")
        cmd = [
            sys.executable, str(self.companion),
            "--server", self.server,
            "--expect", self.expect,
            "--vault", self.vault,
            "--scope", self.scope,
        ]
        try:
            self.proc = subprocess.Popen(
                cmd,
                env=self._env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            os.set_blocking(self.proc.stdin.fileno(), False)
            os.set_blocking(self.proc.stdout.fileno(), False)
            os.set_blocking(self.proc.stderr.fileno(), False)
        except OSError as exc:
            raise CompanionError("failed to launch companion") from exc

    def _read_line(self, deadline):
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.pending:
            if len(self.pending) > MAX_RESPONSE_FRAME:
                raise CompanionError("oversize companion frame")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CompanionError("companion timed out")
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                raise CompanionError("companion timed out")
            try:
                chunk = os.read(fd, MAX_RESPONSE_FRAME + 1 - len(self.pending))
            except BlockingIOError:
                continue
            if not chunk:
                raise CompanionError("companion closed stdout early")
            self.pending += chunk
            if len(self.pending.split(b"\n", 1)[0]) > MAX_RESPONSE_FRAME:
                raise CompanionError("oversize companion frame")
        line, self.pending = self.pending.split(b"\n", 1)
        if len(line) > MAX_RESPONSE_FRAME:
            raise CompanionError("oversize companion frame")
        return line

    def _send(self, message, deadline):
        data = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        fd = self.proc.stdin.fileno()
        view = memoryview(data)
        while view:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CompanionError("companion write timed out")
            _, writable, _ = select.select([], [fd], [], remaining)
            if not writable:
                raise CompanionError("companion write timed out")
            try:
                written = os.write(fd, view)
            except BlockingIOError:
                continue
            except OSError as exc:
                raise CompanionError("failed writing to companion") from exc
            if written <= 0:
                raise CompanionError("failed writing to companion")
            view = view[written:]

    def _request(self, method, params, deadline):
        # Reject any unsolicited output received before this request is sent.
        if self.pending or self._poll_nonblocking(self.proc.stdout):
            raise CompanionError("unsolicited companion output before request")
        req_id = secrets.token_hex(16)
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg, deadline)
        raw = self._read_line(deadline)
        # Reject extra frames piggybacked onto a single reply write.
        if self.pending:
            raise CompanionError("unsolicited buffered companion frame")
        try:
            text = raw.decode("utf-8")
            if contains_secret(text, self.token, *self.forbidden_secrets):
                raise CompanionError("companion output leaked secret")
            reply = parse_json_strict(text)
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise CompanionError("malformed companion reply") from exc
        if contains_secret_in_value(reply, self.token, *self.forbidden_secrets):
            raise CompanionError("companion reply value leaked secret")
        if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0"
                or reply.get("id") != req_id or "error" in reply
                or not isinstance(reply.get("result"), dict)):
            raise CompanionError("invalid JSON-RPC result")
        return reply["result"]

    def _poll_nonblocking(self, stream):
        if stream is None or stream.closed:
            return b""
        fd = stream.fileno()
        ready, _, _ = select.select([fd], [], [], 0)
        if not ready:
            return b""
        try:
            return os.read(fd, 1024)
        except (BlockingIOError, OSError):
            return b""

    def _close(self, deadline):
        if self.proc is None:
            return
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.proc.kill()
                self.proc.wait(timeout=5)
                raise CompanionError("companion timed out before exit")
            try:
                self.proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
                raise CompanionError("companion did not exit cleanly")
            # Non-blocking check only: never hang if a descendant inherited a pipe FD.
            err = self._poll_nonblocking(self.proc.stderr)
            trailing = self.pending or self._poll_nonblocking(self.proc.stdout)
            if self.proc.returncode != 0 or err or trailing:
                raise CompanionError("companion exited abnormally")
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                if stream and not stream.closed:
                    stream.close()
            self.proc = None

    def check(self, *, action, handoff):
        """Run one fresh action_check call in a dedicated companion process."""
        deadline = time.monotonic() + self.timeout
        self._start()
        try:
            init = self._request("initialize", INIT_PARAMS, deadline)
            caps = init.get("capabilities")
            if (init.get("protocolVersion") != PROTOCOL
                    or not isinstance(caps, dict)
                    or not isinstance(caps.get("tools"), dict)):
                raise CompanionError("unexpected initialize response")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, deadline)

            listed = self._request("tools/list", {}, deadline)
            if "nextCursor" in listed:
                raise CompanionError("unexpected tools/list pagination")
            tools = listed.get("tools")
            if (not isinstance(tools, list) or len(tools) != 1
                    or not isinstance(tools[0], dict)
                    or tools[0].get("name") != "action_check"
                    or not isinstance(tools[0].get("annotations"), dict)
                    or tools[0]["annotations"].get("readOnlyHint") is not True):
                raise CompanionError("unexpected companion tools/list")

            result = self._request(
                "tools/call",
                {"name": "action_check", "arguments": {"action": action, "handoff": handoff}},
                deadline,
            )
            if "isError" in result:
                if type(result["isError"]) is not bool or result["isError"] is True:
                    raise CompanionError("companion returned error or invalid isError")
            content = result.get("content")
            structured = result.get("structuredContent")
            if (not isinstance(structured, dict) or not isinstance(content, list)
                    or len(content) != 1 or not isinstance(content[0], dict)
                    or content[0].get("type") != "text"
                    or not isinstance(content[0].get("text"), str)):
                raise CompanionError("invalid tool content shape")
            try:
                parsed_text = parse_json_strict(content[0]["text"])
            except (ValueError, RecursionError) as exc:
                raise CompanionError("invalid tool text JSON") from exc
            if not exact_json_equal(parsed_text, structured):
                raise CompanionError("tool text and structuredContent disagree")
            validated = validate_companion_answer(structured, action=action, handoff=handoff)
            self._close(deadline)
            return validated
        except BaseException:
            if self.proc is not None:
                if self.proc.poll() is None:
                    self.proc.kill()
                    self.proc.wait()
                for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                    if stream and not stream.closed:
                        stream.close()
                self.proc = None
            raise


def validate_review_change(change, *, handoff, vault):
    if not isinstance(change, dict):
        raise CompanionError("change entry must be an object")
    reasons = change.get("reasons")
    if (not isinstance(reasons, list) or not reasons
            or not all(isinstance(r, str) and r for r in reasons)
            or len(set(reasons)) != len(reasons)):
        raise CompanionError("change has invalid reasons")
    if set(change) == {"reasons"}:
        if reasons != ["handoff_expired"] or "expires" not in handoff:
            raise CompanionError("unexpected handoff-wide change")
        try:
            expires_day = parse_date(handoff["expires"])
        except ValueError as exc:
            raise CompanionError("invalid handoff expires") from exc
        if date.today() < expires_day:
            raise CompanionError("handoff is not expired today")
        return None
    if not (set(change) <= {"ref", "reasons", "checksum", "superseded_by"} and "ref" in change):
        raise CompanionError("unexpected change fields")
    if not set(reasons) <= ALLOWED_REVIEW_REASONS:
        raise CompanionError("unknown review reason")
    orders = [REASON_ORDER[r] for r in reasons]
    if orders != sorted(orders):
        raise CompanionError("review reasons out of canonical companion order")
    ref = change["ref"]
    try:
        validate_ref(ref, vault)
    except ValueError as exc:
        raise CompanionError("invalid change ref") from exc
    matching_indices = [idx for idx, orig in enumerate(handoff["evidence"]) if exact_json_equal(ref, orig)]
    if not matching_indices:
        raise CompanionError("change ref not in original handoff")
    if "line_id" not in ref:
        # Source-file pins can only report a file revision.
        if reasons != ["revision"]:
            raise CompanionError("invalid review reason for source reference")
    elif len(TEMPORAL_REVIEW_REASONS & set(reasons)) > 1:
        raise CompanionError("mutually exclusive temporal review reasons")
    if ("revision" in reasons) != ("checksum" in change):
        raise CompanionError("revision reason and checksum disagree")
    if "checksum" in change:
        if (not isinstance(change["checksum"], str)
                or not CHECKSUM_RE.fullmatch(change["checksum"])
                or change["checksum"] == ref["checksum"]):
            raise CompanionError("invalid change checksum")
    if ("superseded" in reasons) != ("superseded_by" in change):
        raise CompanionError("superseded reason and superseded_by disagree")
    if "superseded_by" in change:
        if "line_id" not in ref:
            raise CompanionError("source ref cannot be superseded")
        superseded = change["superseded_by"]
        if not isinstance(superseded, list) or not (1 <= len(superseded) <= MAX_REFS):
            raise CompanionError("invalid superseded_by list")
        for loc in superseded:
            try:
                validate_ref(loc, vault)
            except ValueError as exc:
                raise CompanionError("invalid superseded_by ref") from exc
            if "line_id" not in loc:
                raise CompanionError("superseded_by entry must be an observation")
    return matching_indices


def validate_companion_answer(answer, *, action, handoff):
    if not isinstance(answer, dict):
        raise CompanionError("answer must be an object")
    evidence = handoff["evidence"]
    vault = evidence[0]["vault"]
    handoff_expired_today = False
    if "expires" in handoff:
        try:
            handoff_expired_today = date.today() >= parse_date(handoff["expires"])
        except ValueError as exc:
            raise CompanionError("invalid handoff expires") from exc
    status = answer.get("status")
    if status == "unavailable":
        if answer.get("changes") != []:
            raise CompanionError("malformed unavailable answer")
        return {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
    if status == "proceed":
        if handoff_expired_today:
            raise CompanionError("proceed contradicts expired handoff")
        if (set(answer) != {"status", "action", "changes", "revisions"}
                or answer["action"] != action
                or answer["changes"] != []
                or not isinstance(answer["revisions"], list)
                or len(answer["revisions"]) != len(evidence)):
            raise CompanionError("proceed answer did not match intended action and references")
        for rev in answer["revisions"]:
            try:
                validate_ref(rev, vault)
            except ValueError as exc:
                raise CompanionError("invalid proceed revision ref") from exc
        if not exact_json_equal(answer["revisions"], evidence):
            raise CompanionError("proceed revisions did not match original handoff")
        return answer
    if status == "review":
        changes = answer.get("changes")
        revisions = answer.get("revisions")
        if (set(answer) != {"status", "action", "changes", "revisions"}
                or answer["action"] != action
                or not isinstance(changes, list) or not changes
                or not isinstance(revisions, list) or len(revisions) != len(evidence)):
            raise CompanionError("malformed review answer")
        changed_notes = {}
        saw_handoff_expired = False
        last_pin_index = -1
        for idx, change in enumerate(changes):
            matching_indices = validate_review_change(change, handoff=handoff, vault=vault)
            if matching_indices is None:
                if idx != 0 or saw_handoff_expired:
                    raise CompanionError("duplicate or misplaced handoff_expired change")
                saw_handoff_expired = True
                continue
            next_indices = [i for i in matching_indices if i > last_pin_index]
            if not next_indices:
                raise CompanionError("duplicate or out-of-order pin change in review")
            last_pin_index = next_indices[0]
            if "checksum" in change:
                note = change["ref"]["note"]
                prev = changed_notes.setdefault(note, change["checksum"])
                if prev != change["checksum"]:
                    raise CompanionError("conflicting checksums in review changes")
        if handoff_expired_today and not saw_handoff_expired:
            raise CompanionError("expired handoff review missing handoff_expired")
        expected_revisions = [
            {"vault": ref["vault"], "note": ref["note"], "checksum": changed_notes[ref["note"]]}
            if ref["note"] in changed_notes else ref
            for ref in evidence
        ]
        if not exact_json_equal(revisions, expected_revisions):
            raise CompanionError("review revisions do not match reported changes")
        return answer
    raise CompanionError("unknown action_check status")


def submit_action(submit_url, *, auth_token, action, revisions, exograph_token="", timeout=SUBMIT_TIMEOUT):
    """Submit to a disposable local loopback target using separate existing authorization."""
    forbidden = tuple(s for s in (exograph_token, auth_token) if isinstance(s, str) and s)
    try:
        host, port, path = validate_submit_url(submit_url, forbidden_secrets=forbidden)
    except ValueError:
        return "missing_data", "invalid_submit_url", None
    if (not isinstance(auth_token, str)
            or not ASCII_TOKEN_RE.fullmatch(auth_token)
            or EXOGRAPH_TOKEN_RE.search(auth_token)
            or (exograph_token and secrets.compare_digest(auth_token, exograph_token))):
        return "negative", "invalid_authority", None
    payload = json.dumps({"action": action, "revisions": revisions}, separators=(",", ":")).encode("utf-8")
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {auth_token}",
            "Connection": "close",
        }
        conn.request("POST", path, body=payload, headers=headers)
        resp = conn.getresponse()
        body = resp.read(MAX_FRAME + 1)
        declared_length = resp.getheader("Content-Length")
        remaining_length = resp.length
    except (OSError, http.client.HTTPException, UnicodeEncodeError):
        return "missing_data", "submission_unavailable", None
    finally:
        conn.close()

    if resp.status in (401, 403):
        return "negative", "authority_refused", None
    if resp.status != 200 or len(body) > MAX_FRAME:
        return "missing_data", "submission_unavailable", None
    # Verify HTTP response framing completeness (reject truncated bodies).
    if remaining_length not in (None, 0):
        return "missing_data", "submission_unavailable", None
    if declared_length is not None:
        try:
            if int(declared_length.strip()) != len(body):
                return "missing_data", "submission_unavailable", None
        except ValueError:
            return "missing_data", "submission_unavailable", None
    try:
        text = body.decode("utf-8")
        if contains_secret(text, auth_token, exograph_token):
            return "missing_data", "submission_unavailable", None
        parsed = parse_json_strict(text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "missing_data", "submission_unavailable", None
    if contains_secret_in_value(parsed, auth_token, exograph_token):
        return "missing_data", "submission_unavailable", None

    if (isinstance(parsed, dict)
            and parsed.get("accepted") is True
            and parsed.get("action") == action
            and isinstance(parsed.get("receipt"), str)
            and re.fullmatch(r"[0-9a-f]{64}", parsed["receipt"])):
        return "permitted", "submitted", parsed["receipt"]
    return "missing_data", "submission_unavailable", None


def _safe_report(report, forbidden_secrets):
    if (contains_secret_in_value(report, *forbidden_secrets)
            or contains_secret(json.dumps(report), *forbidden_secrets)):
        return {
            "decision": "stop",
            "category": "missing_data",
            "check_status": "unavailable",
            "reason": "redacted_secret",
        }
    return report


def resume_and_submit(*, state_path, server, expect, vault, action, companion,
                      submit_url, exograph_token, action_auth,
                      expected_state_sha256=None, ssl_cert_file=None, timeout=COMPANION_TIMEOUT):
    """Load persisted state, run fresh action_check, and submit only with separate authority."""
    forbidden = tuple(s for s in (exograph_token, action_auth) if isinstance(s, str) and s)
    safe_action = action if (isinstance(action, str) and not contains_secret(action, *forbidden)) else None
    if safe_action is None:
        return {
            "decision": "stop",
            "category": "missing_data",
            "check_status": "not_run",
            "reason": "invalid_action",
        }

    try:
        validate_submit_url(submit_url, forbidden_secrets=forbidden)
    except ValueError:
        return _safe_report({
            "decision": "stop",
            "category": "missing_data",
            "check_status": "not_run",
            "reason": "invalid_submit_url",
            "action": safe_action,
        }, forbidden)
    try:
        state = load_state(
            state_path,
            expected_action=safe_action,
            expected_server=server,
            expected_vault=vault,
            expected_state_sha256=expected_state_sha256,
            forbidden_secrets=forbidden,
        )
    except StateError as exc:
        return _safe_report({
            "decision": "stop",
            "category": exc.category,
            "check_status": "not_run",
            "reason": exc.reason,
            "action": safe_action,
        }, forbidden)

    handoff = state["handoff"]
    client = StdioCompanion(
        companion=companion,
        server=server,
        expect=expect,
        vault=vault,
        scope=safe_action,
        token=exograph_token,
        ssl_cert_file=ssl_cert_file,
        forbidden_secrets=forbidden,
        timeout=timeout,
    )
    try:
        answer = client.check(action=safe_action, handoff=handoff)
    except CompanionError:
        return _safe_report({
            "decision": "stop",
            "category": "missing_data",
            "check_status": "unavailable",
            "reason": "companion_error",
            "action": safe_action,
        }, forbidden)

    if answer["status"] == "review":
        return _safe_report({
            "decision": "stop",
            "category": "negative",
            "check_status": "review",
            "reason": "review",
            "action": safe_action,
            "changes": answer["changes"],
            "revisions": answer["revisions"],
        }, forbidden)

    if answer["status"] != "proceed":
        return _safe_report({
            "decision": "stop",
            "category": "missing_data",
            "check_status": "unavailable",
            "reason": "unavailable",
            "action": safe_action,
        }, forbidden)

    # Proceed confirms only the supplied evidence. Submission requires separate existing authority.
    if not action_auth or not isinstance(action_auth, str) or not action_auth.strip():
        return _safe_report({
            "decision": "stop",
            "category": "negative",
            "check_status": "proceed",
            "reason": "missing_authority",
            "action": safe_action,
            "revisions": answer["revisions"],
        }, forbidden)
    if (not ASCII_TOKEN_RE.fullmatch(action_auth)
            or EXOGRAPH_TOKEN_RE.search(action_auth)
            or (exograph_token and secrets.compare_digest(action_auth, exograph_token))):
        return _safe_report({
            "decision": "stop",
            "category": "negative",
            "check_status": "proceed",
            "reason": "invalid_authority",
            "action": safe_action,
            "revisions": answer["revisions"],
        }, forbidden)

    category, reason, receipt = submit_action(
        submit_url,
        auth_token=action_auth,
        action=safe_action,
        revisions=answer["revisions"],
        exograph_token=exograph_token,
    )
    if category == "permitted":
        return _safe_report({
            "decision": "submitted",
            "category": "permitted",
            "check_status": "proceed",
            "reason": "submitted",
            "action": safe_action,
            "revisions": answer["revisions"],
            "receipt": receipt,
        }, forbidden)
    return _safe_report({
        "decision": "stop",
        "category": category,
        "check_status": "proceed",
        "reason": reason,
        "action": safe_action,
        "revisions": answer["revisions"],
    }, forbidden)


def cmd_save(args):
    exograph_token = os.environ.get("EXOGRAPH_TOKEN", "")
    action_auth = os.environ.get(args.auth_env, "")
    forbidden = tuple(s for s in (exograph_token, action_auth) if s)

    if contains_secret(args.action, *forbidden):
        print(json.dumps({"saved": False, "category": "missing_data", "reason": "invalid_handoff"}))
        return EXIT_CODES["missing_data"]

    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        print(json.dumps({"saved": False, "category": "missing_data", "reason": "invalid_handoff"}))
        return EXIT_CODES["missing_data"]
    try:
        handoff = parse_json_strict(raw.decode("utf-8"))
        validate_handoff(
            handoff,
            expected_action=args.action,
            expected_server=args.server,
            expected_vault=args.vault,
            forbidden_secrets=forbidden,
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        print(json.dumps({"saved": False, "category": "missing_data", "reason": "invalid_handoff"}))
        return EXIT_CODES["missing_data"]

    check_reply = None
    if args.check_before_suspend:
        client = StdioCompanion(
            companion=args.companion,
            server=args.server,
            expect=args.expect,
            vault=args.vault,
            scope=args.action,
            token=exograph_token,
            ssl_cert_file=os.environ.get("SSL_CERT_FILE"),
            forbidden_secrets=forbidden,
        )
        try:
            check_reply = client.check(action=args.action, handoff=handoff)
        except CompanionError:
            print(json.dumps({
                "saved": False,
                "category": "missing_data",
                "check_status": "unavailable",
                "reason": "companion_error",
            }))
            return EXIT_CODES["missing_data"]
        if check_reply["status"] == "review":
            print(json.dumps({
                "saved": False,
                "category": "negative",
                "check_status": "review",
                "reason": "review",
                "changes": check_reply["changes"],
            }))
            return EXIT_CODES["negative"]
        if check_reply["status"] != "proceed":
            print(json.dumps({
                "saved": False,
                "category": "missing_data",
                "check_status": "unavailable",
                "reason": "unavailable",
            }))
            return EXIT_CODES["missing_data"]

    try:
        saved = save_state(
            args.state,
            action=args.action,
            handoff=handoff,
            expected_server=args.server,
            expected_vault=args.vault,
            forbidden_secrets=forbidden,
        )
    except (OSError, ValueError):
        print(json.dumps({"saved": False, "category": "missing_data", "reason": "save_failed"}))
        return EXIT_CODES["missing_data"]

    report = {
        "saved": True,
        "category": "permitted",
        "action": args.action,
        "state_sha256": state_digest(saved),
    }
    if check_reply is not None:
        report["initial_check"] = check_reply
    if contains_secret_in_value(report, *forbidden) or contains_secret(json.dumps(report), *forbidden):
        print(json.dumps({"saved": False, "category": "missing_data", "reason": "redacted_secret"}))
        return EXIT_CODES["missing_data"]
    print(json.dumps(report))
    return EXIT_CODES["permitted"]


def cmd_resume(args):
    report = resume_and_submit(
        state_path=args.state,
        server=args.server,
        expect=args.expect,
        vault=args.vault,
        action=args.action,
        companion=args.companion,
        submit_url=args.submit_url,
        exograph_token=os.environ.get("EXOGRAPH_TOKEN", ""),
        action_auth=os.environ.get(args.auth_env, ""),
        expected_state_sha256=args.expect_state_sha256,
        ssl_cert_file=os.environ.get("SSL_CERT_FILE"),
    )
    print(json.dumps(report))
    return EXIT_CODES[report["category"]]


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("save", "resume"):
        p = sub.add_parser(name, allow_abbrev=False)
        p.add_argument("--state", required=True, help="path for persisted original action and handoff")
        p.add_argument("--server", required=True, help="trusted Exograph MCP URL")
        p.add_argument("--expect", required=True, help="expected receiver credential chain")
        p.add_argument("--vault", required=True, help="expected vault")
        p.add_argument("--action", required=True, help="intended action / scope")
        p.add_argument("--companion", default=str(DEFAULT_COMPANION),
                       help="trusted path to examples/action-check/server.py")
        p.add_argument("--auth-env", default=DEFAULT_AUTH_ENV,
                       help="environment variable holding separate existing action authorization")
        if name == "save":
            p.add_argument("--check-before-suspend", action="store_true",
                           help="run an initial live action_check before persisting (result is not saved)")
        else:
            p.add_argument("--submit-url", required=True,
                           help="loopback HTTP URL (127.0.0.1 or [::1]) for local submission")
            p.add_argument("--expect-state-sha256", default=None,
                           help="expected sha256:<hex> digest of persisted state to prevent substitution")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "save":
        return cmd_save(args)
    return cmd_resume(args)


if __name__ == "__main__":
    raise SystemExit(main())
