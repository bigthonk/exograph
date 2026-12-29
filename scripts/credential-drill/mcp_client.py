"""Secret-safe Streamable HTTP MCP client and disposable root helper for credential drills.

Python 3.9+ standard library only. Never acts on a real service or prints raw tokens.
"""

from datetime import datetime, timezone
import errno
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time

PROTOCOL = "2025-11-25"
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MAX_ANSWER_BYTES = 4 * 1024 * 1024
MAX_TOKEN_FILE_BYTES = 4096
MAX_CRED_META_BYTES = 65536
JSON_CT = "application/json"
EVENTS_CT = "text/event-stream"

TOKEN_RE = re.compile(r"exg_([0-9a-f]{12})_([0-9a-f]{64})")
ANY_TOKEN_RE = re.compile(r"exg_[0-9a-fA-F]{12}_[0-9a-fA-F]{16,}")
SESSION_ID_RE = re.compile(r"[\x21-\x7e]{1,256}")
SERVING_RE = re.compile(r"over HTTP at http://127\.0\.0\.1:(\d+)(/\S*)\n")
# The release answers every refused request with exactly `WWW-Authenticate: Bearer`
# (docs/CONTRACT.md §7.4): one header, the bare scheme, no parameters.
RELEASE_BEARER_CHALLENGE = "Bearer"
RFC3339_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[Tt](\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(?:([Zz])|([+-])(\d{2}):(\d{2}))$"
)

START_TIMEOUT_S = 30.0
STOP_TIMEOUT_S = 45.0
CMD_TIMEOUT_S = 30.0

COMPLETENESS_FLAGS = ("cut", "partial", "unindexed", "truncated")
MISSING_DATA_TOOL_ERRORS = frozenset({"not_indexed", "cursor_expired", "internal"})
KNOWN_TOOL_ERRORS = frozenset({
    "refused", "not_indexed", "cursor_expired", "internal",
    "invalid_argument", "not_found", "ambiguous", "stale_checksum", "invalid_line",
})

O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)


class DrillFailure(Exception):
    """Structured failure separating negative results from missing/incomplete data.

    `outcome_class` is either:
    - "negative": a complete, trustworthy check disproved the requirement (exit 1)
    - "missing_data": missing, truncated, unindexed, or unavailable evidence (exit 3)
    """

    def __init__(self, outcome_class, kind, reason, detail, client=None, **evidence):
        super().__init__(detail)
        if outcome_class not in ("negative", "missing_data"):
            raise ValueError("unexpected outcome_class")
        self.outcome_class = outcome_class
        self.kind = kind
        self.reason = reason
        self.detail = detail
        self.client = client
        self.evidence = evidence

    def to_dict(self):
        out = {
            "outcome_class": self.outcome_class,
            "kind": self.kind,
            "reason": self.reason,
            "detail": self.detail,
        }
        if self.client:
            out["client"] = self.client
        out.update(self.evidence)
        return out


class ToolCallError(DrillFailure):
    """Error body returned by an Exograph MCP tool call."""

    def __init__(self, code, body, client=None):
        if code in MISSING_DATA_TOOL_ERRORS:
            outcome = "missing_data"
            kind = "missing_data"
            reason = "tool_" + code
        elif code in KNOWN_TOOL_ERRORS:
            outcome = "negative"
            kind = "tool_error"
            reason = "tool_" + code
        else:
            outcome = "missing_data"
            kind = "wrong_answer"
            reason = "unknown_tool_error"
        super().__init__(outcome, kind, reason, "tool call returned error code " + (code or "unknown"),
                         client=client, tool_error_code=code or "unknown")
        self.code = code
        self.body = body


def dig(value, *keys):
    """Return nested dict member at `keys`, or None if absent or wrong shape."""
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def check_complete_body(body, client_role=None):
    """Raise missing_data DrillFailure if `body` is not a dict or has incomplete/non-bool flags."""
    if not isinstance(body, dict):
        raise DrillFailure("missing_data", "wrong_answer", "incomplete_response",
                           "tool answer was not a JSON object", client=client_role)
    for flag in COMPLETENESS_FLAGS:
        if flag in body:
            val = body[flag]
            if val is True:
                raise DrillFailure("missing_data", "missing_data", "incomplete_response",
                                   "tool answer was incomplete (%s=true)" % flag,
                                   client=client_role, incomplete_flag=flag)
            if val is not False:
                raise DrillFailure("missing_data", "wrong_answer", "malformed_completeness_flag",
                                   "tool answer carried non-boolean completeness indicator %s" % flag,
                                   client=client_role, incomplete_flag=flag)


def has_incomplete_flag(body):
    """Return True if any completeness indicator is present and not literally False."""
    if not isinstance(body, dict):
        return True
    for flag in COMPLETENESS_FLAGS:
        if flag in body and body[flag] is not False:
            return True
    return False


def decoded_leak(scanner, value, nested=2):
    """True if `scanner` matches any string (key or value) anywhere in decoded JSON `value`.

    A string that itself holds JSON (the text content of a tool result) is decoded and
    walked too, so an escape inside it cannot hide a secret. Iterative: depth is no limit.
    """
    stack = [(value, nested)]
    while stack:
        item, left = stack.pop()
        if isinstance(item, str):
            if scanner(item):
                return True
            if left > 0 and item[:1] in ("{", "[", '"'):
                try:
                    stack.append((json.loads(item), left - 1))
                except (ValueError, RecursionError):
                    pass
        elif isinstance(item, dict):
            for key, member in item.items():
                stack.append((key, left))
                stack.append((member, left))
        elif isinstance(item, list):
            stack.extend((member, left) for member in item)
    return False


def parse_tool_result(result, client_role=None):
    """Validate the shape and completeness of one decoded `tools/call` result.

    Returns `(body, is_error)`. Raises a missing_data DrillFailure when the result is not
    a complete tool answer, so that no caller classifies a malformed or partial one.
    """
    body = result.get("structuredContent") if isinstance(result, dict) else None
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(body, dict) or not isinstance(content, list) or len(content) != 1:
        raise DrillFailure("missing_data", "wrong_answer", "not_tool_result",
                           "tool response did not carry structuredContent and one content item",
                           client=client_role)
    text = dig(content[0], "text")
    if not isinstance(text, str):
        raise DrillFailure("missing_data", "wrong_answer", "not_tool_result",
                           "tool content item was not text", client=client_role)
    try:
        parsed_text = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise DrillFailure("missing_data", "wrong_answer", "not_tool_result",
                           "tool text content was not valid JSON", client=client_role) from exc
    if parsed_text != body:
        raise DrillFailure("missing_data", "wrong_answer", "not_tool_result",
                           "tool structuredContent and text content differed", client=client_role)
    is_error = result.get("isError", False)
    if not isinstance(is_error, bool):
        raise DrillFailure("missing_data", "wrong_answer", "not_tool_result",
                           "tool response carried a non-boolean isError", client=client_role)
    # Validate completeness BEFORE classifying either success or tool error bodies.
    check_complete_body(body, client_role)
    return body, is_error


def parse_rfc3339(text):
    """Strictly parse an RFC 3339 timestamp string into a UTC datetime, or None."""
    if not isinstance(text, str) or not text:
        return None
    match = RFC3339_RE.fullmatch(text)
    if match is None:
        return None
    date_part, time_part, frac_part, z_part, sign_part, off_h, off_m = match.groups()
    if z_part is not None:
        tz_part = "+00:00"
    else:
        if int(off_h) > 23 or int(off_m) > 59:
            return None
        tz_part = "%s%s:%s" % (sign_part, off_h, off_m)
    if frac_part is not None:
        # Normalize fractional seconds to 6 digits so Python 3.9/3.10 fromisoformat accepts them.
        frac_norm = "." + (frac_part[:6].ljust(6, "0"))
    else:
        frac_norm = ""
    iso_text = "%sT%s%s%s" % (date_part, time_part, frac_norm, tz_part)
    try:
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def expires_in_seconds(expires_text, now=None):
    """Whole seconds remaining until `expires_text`, or None if unparseable."""
    dt = parse_rfc3339(expires_text)
    if dt is None:
        return None
    ref = now if now is not None else datetime.now(timezone.utc)
    return int((dt - ref).total_seconds())


class PrivateTokenFile:
    """A private 0600 temporary file storing one bearer token, bound by inode and exact-file SHA-256.

    Every later operation goes through a descriptor of the directory the file was created
    in, never through the directory's path again: if that path is later replaced (for
    example by a symbolic link to another directory), reading and cleanup still reach the
    original directory and touch nothing in the substitute.
    """

    def __init__(self, path, expected_raw_sha256, dev, ino, dir_fd):
        self.path = path
        self.name = os.path.basename(path)
        self.expected_raw_sha256 = expected_raw_sha256
        self.dev = dev
        self.ino = ino
        self.dir_fd = dir_fd
        self.shredded = False
        self.removed = False

    @classmethod
    def create(cls, directory, filename, token):
        """Write `token + '\\n'` to a brand-new 0600 regular file inside `directory`."""
        if not isinstance(token, str) or not token or any(ord(c) < 0x21 or ord(c) > 0x7E for c in token):
            raise DrillFailure("missing_data", "internal", "invalid_token_value",
                               "refusing to write a malformed token to disk")
        raw_bytes = (token + "\n").encode("ascii")
        if len(raw_bytes) > MAX_TOKEN_FILE_BYTES:
            raise DrillFailure("missing_data", "internal", "invalid_token_value",
                               "token exceeded maximum private token file size")
        if (not isinstance(filename, str) or filename in ("", ".", "..")
                or os.sep in filename or (os.altsep and os.altsep in filename) or "\x00" in filename):
            raise DrillFailure("missing_data", "internal", "token_file_create_failed",
                               "private temporary token file name was not a single path component")
        digest = hashlib.sha256(raw_bytes).hexdigest()
        path = os.path.join(directory, filename)
        try:
            dir_fd = os.open(directory, os.O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
        except OSError as exc:
            raise DrillFailure("missing_data", "internal", "token_file_create_failed",
                               "could not open the private token directory") from exc
        fd = -1
        created = False
        try:
            dir_st = os.fstat(dir_fd)
            if not stat.S_ISDIR(dir_st.st_mode) or dir_st.st_uid != os.geteuid():
                raise DrillFailure("negative", "permission", "insecure_token_file",
                                   "private token directory was not a directory owned by the current user")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW
            try:
                fd = os.open(filename, flags, 0o600, dir_fd=dir_fd)
            except (OSError, NotImplementedError) as exc:
                raise DrillFailure("missing_data", "internal", "token_file_create_failed",
                                   "could not create private temporary token file") from exc
            created = True
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or (st.st_mode & 0o077):
                raise DrillFailure("negative", "permission", "insecure_token_file",
                                   "temporary token file did not have owner-only 0600 permissions")
            dev, ino = st.st_dev, st.st_ino
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(raw_bytes)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            if fd >= 0:
                os.close(fd)
            if created:
                try:
                    os.unlink(filename, dir_fd=dir_fd)
                except OSError:
                    pass
            os.close(dir_fd)
            raise
        return cls(path, digest, dev, ino, dir_fd)

    def read(self):
        """Read and return the token after non-blocking open and exact-bytes SHA-256 verification."""
        if self.dir_fd is None:
            raise DrillFailure("missing_data", "internal", "token_file_unreadable",
                               "private temporary token file was already cleaned up")
        flags = os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK
        try:
            fd = os.open(self.name, flags, dir_fd=self.dir_fd)
        except OSError as exc:
            raise DrillFailure("missing_data", "internal", "token_file_unreadable",
                               "private temporary token file could not be opened") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise DrillFailure("negative", "permission", "insecure_token_file",
                                   "token path is not a regular file")
            if st.st_uid != os.geteuid():
                raise DrillFailure("negative", "permission", "insecure_token_file",
                                   "token file is not owned by the current user")
            if st.st_mode & 0o077:
                raise DrillFailure("negative", "permission", "insecure_token_file",
                                   "token file is accessible to group or others; expected mode 0600")
            if st.st_dev != self.dev or st.st_ino != self.ino or st.st_nlink != 1:
                raise DrillFailure("missing_data", "internal", "token_file_modified",
                                   "private temporary token file identity or link count changed unexpectedly")
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                raw = handle.read(MAX_TOKEN_FILE_BYTES + 1)
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw) > MAX_TOKEN_FILE_BYTES:
            raise DrillFailure("missing_data", "internal", "token_file_modified",
                               "private temporary token file grew past expected size")
        if hashlib.sha256(raw).hexdigest() != self.expected_raw_sha256:
            raise DrillFailure("missing_data", "internal", "token_file_modified",
                               "private temporary token file bytes changed unexpectedly during the drill")
        if not raw.endswith(b"\n"):
            raise DrillFailure("missing_data", "internal", "token_file_modified",
                               "private temporary token file lacked its single terminating newline")
        try:
            text = raw[:-1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise DrillFailure("missing_data", "internal", "invalid_token_value",
                               "token file did not contain valid ASCII") from exc
        if not text or any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in text):
            raise DrillFailure("missing_data", "internal", "invalid_token_value",
                               "token file did not contain one single-line bearer token")
        return text

    def _entry_exists(self):
        try:
            os.stat(self.name, dir_fd=self.dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return True

    def shred_and_unlink(self):
        """Non-blocking shred of the original single-link regular token file, then unlink.

        Works only inside the directory the file was created in, through its descriptor.
        Sets `removed = True` ONLY when that directory no longer has the entry AND the
        original single-link file was shredded (so an external hard link retaining the
        secret, or a directory that was taken away, flags incomplete cleanup).
        """
        if self.dir_fd is None:
            # Cleaned up by an earlier call: the outcome recorded then stands.
            return
        try:
            try:
                # O_NONBLOCK prevents hanging if the entry was replaced by a readerless FIFO.
                fd = os.open(self.name, os.O_WRONLY | O_NOFOLLOW | O_NONBLOCK, dir_fd=self.dir_fd)
                try:
                    st = os.fstat(fd)
                    # Never overwrite a non-regular file, substituted inode, or hard-linked file.
                    if (stat.S_ISREG(st.st_mode) and st.st_dev == self.dev
                            and st.st_ino == self.ino and st.st_nlink == 1):
                        if st.st_size > 0:
                            os.write(fd, b"\x00" * st.st_size)
                            os.fsync(fd)
                        self.shredded = True
                finally:
                    os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(self.name, dir_fd=self.dir_fd)
            except OSError:
                pass
            self.removed = (not self._entry_exists()) and self.shredded
        finally:
            try:
                os.close(self.dir_fd)
            except OSError:
                pass
            self.dir_fd = None


class HttpResponse:
    """Buffered HTTP response with bounded body and parsed SSE events."""

    def __init__(self, status, headers, body_bytes):
        self.status = status
        self.header_items = [(k.lower(), v) for k, v in headers]
        self.headers = dict(self.header_items)
        self.body_bytes = body_bytes

    def header(self, name):
        return self.headers.get(name.lower(), "")

    def header_values(self, name):
        """Every value sent for header `name`, one per header line."""
        wanted = name.lower()
        return [value for key, value in self.header_items if key == wanted]

    def media_type(self):
        return self.header("content-type").split(";")[0].strip().lower()

    def parse_json(self):
        try:
            return json.loads(self.body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise DrillFailure("missing_data", "wrong_answer", "not_json",
                               "server response was not valid JSON",
                               http_status=self.status) from exc

    def sse_events(self):
        """Yield raw data payloads from a text/event-stream body."""
        data = []
        for raw_line in self.body_bytes.splitlines():
            line = raw_line.rstrip(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].lstrip(b" "))
            elif not line and data:
                yield b"\n".join(data)
                data = []
        if data:
            yield b"\n".join(data)

    def error_code(self):
        try:
            parsed = self.parse_json()
        except DrillFailure:
            return None
        code = dig(parsed, "error", "code")
        return code if isinstance(code, str) and code in KNOWN_TOOL_ERRORS else None

    def is_service_refusal(self):
        """True iff this is a complete Exograph 401 Bearer refusal per docs/CONTRACT.md §7.4."""
        if self.status != 401:
            return False
        # Exactly the release challenge: a second header, parameters or other text after the
        # scheme are not what the release sends, so such an answer proves no refusal.
        challenges = self.header_values("www-authenticate")
        if len(challenges) != 1 or challenges[0].strip(" \t") != RELEASE_BEARER_CHALLENGE:
            return False
        try:
            parsed = self.parse_json()
        except DrillFailure:
            return False
        if has_incomplete_flag(parsed):
            return False
        return dig(parsed, "error", "code") == "refused"


class LoopbackEndpoint:
    """Loopback-only HTTP endpoint at the address the spawned disposable server printed.

    Requests stop once that process is seen to have exited. Nothing here checks that the
    listening socket belongs to the process (see README, Limitations).
    """

    def __init__(self, host, port, path, process=None):
        if host != "127.0.0.1":
            raise DrillFailure("negative", "configuration", "non_loopback_endpoint",
                               "credential drill only permits loopback 127.0.0.1 endpoints")
        self.host = host
        self.port = port
        self.path = path
        self.process = process
        self.authority = "%s:%d" % (host, port)

    def is_server_alive(self):
        return self.process is None or self.process.poll() is None

    def request(self, method, seconds, token_file=None, session=None, version=None, message=None):
        if not self.is_server_alive():
            raise DrillFailure("missing_data", "unavailable", "server_exited",
                               "disposable loopback server exited before the request could be sent")
        headers = [
            ("Host", self.authority),
            ("User-Agent", "exograph-credential-drill"),
            ("Accept", EVENTS_CT if method == "GET" else JSON_CT + ", " + EVENTS_CT),
            ("Connection", "close"),
        ]
        body = None
        if message is not None:
            body = json.dumps(message).encode("utf-8")
            headers.append(("Content-Type", JSON_CT))
            headers.append(("Content-Length", str(len(body))))
        if token_file is not None:
            headers.append(("Authorization", "Bearer " + token_file.read()))
        if session:
            headers.append(("Mcp-Session-Id", session))
        if version:
            headers.append(("MCP-Protocol-Version", version))

        expired = False
        sock = None
        timer = None
        response = None
        try:
            sock = socket.create_connection((self.host, self.port), timeout=seconds)
            if not self.is_server_alive():
                raise DrillFailure("missing_data", "unavailable", "server_exited",
                                   "disposable loopback server exited before sending headers")

            def on_timeout():
                nonlocal expired
                expired = True
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = threading.Timer(seconds, on_timeout)
            timer.daemon = True
            timer.start()

            conn = http.client.HTTPConnection(self.host, self.port)
            conn.sock = sock
            conn.putrequest(method, self.path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders(body)
            response = conn.getresponse()

            parts = []
            taken = 0
            while True:
                chunk = response.read1(65536)
                if expired:
                    raise DrillFailure("missing_data", "transport", "timeout",
                                       "no complete answer within %g seconds" % seconds)
                if not chunk:
                    if response.length:
                        raise DrillFailure("missing_data", "transport", "connection_lost",
                                           "connection ended before the full answer arrived")
                    break
                taken += len(chunk)
                if taken > MAX_ANSWER_BYTES:
                    raise DrillFailure("missing_data", "wrong_answer", "answer_too_large",
                                       "server answer exceeded 4 MiB limit")
                parts.append(chunk)
            return HttpResponse(response.status, response.getheaders(), b"".join(parts))
        except DrillFailure:
            raise
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if expired or isinstance(exc, (socket.timeout, TimeoutError)):
                raise DrillFailure("missing_data", "transport", "timeout",
                                   "no complete answer within %g seconds" % seconds) from None
            raise DrillFailure("missing_data", "transport", "connection_failed",
                               "loopback HTTP request failed before a complete answer arrived") from None
        finally:
            if timer is not None:
                timer.cancel()
            if response is not None:
                response.close()
            if sock is not None:
                sock.close()


class McpClient:
    """One MCP client over Streamable HTTP backed by a PrivateTokenFile."""

    def __init__(self, role, endpoint, token_file, timeout=10.0, secret_scanner=None):
        self.role = role
        self.endpoint = endpoint
        self.token_file = token_file
        self.timeout = timeout
        self.secret_scanner = secret_scanner
        self.session = None
        self.version = None
        self._next_id = 0

    def _next_request_id(self):
        self._next_id += 1
        return self._next_id

    def raw_post(self, message, timeout=None, session_override=None, include_session=True):
        session = session_override if session_override is not None else (self.session if include_session else None)
        answer = self.endpoint.request(
            "POST", timeout or self.timeout, token_file=self.token_file,
            session=session, version=self.version if session else None, message=message,
        )
        self._guard_answer(answer)
        return answer

    def _breach(self):
        return DrillFailure("negative", "boundary", "boundary_breach",
                            "unauthorized client received a response containing private canary or secret material",
                            client=self.role)

    def _guard_answer(self, answer):
        """Scan one whole HTTP answer for secret/canary disclosure before anything reads it.

        Runs on every status and before any shape or completeness check: a disclosure is a
        confirmed negative result whatever else is wrong with the answer that carries it.
        """
        if self.secret_scanner is None:
            return
        texts = [answer.body_bytes.decode("utf-8", errors="replace")]
        texts.extend(value for _name, value in answer.header_items)
        if any(self.secret_scanner(text) for text in texts):
            raise self._breach()
        payloads = list(answer.sse_events()) if answer.media_type() == EVENTS_CT else [answer.body_bytes]
        for payload in payloads:
            try:
                decoded = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                continue
            if decoded_leak(self.secret_scanner, decoded):
                raise self._breach()

    def _http_error(self, answer, default_refused_reason="token_refused"):
        status = answer.status
        if status == 401:
            if answer.is_service_refusal():
                return DrillFailure("negative", "permission", default_refused_reason,
                                    "credential was refused by the server (HTTP 401)",
                                    client=self.role, http_status=401)
            return DrillFailure("missing_data", "wrong_answer", "incomplete_auth_refusal",
                                "HTTP 401 response was not a complete Exograph Bearer refusal",
                                client=self.role, http_status=401)
        if status == 403:
            return DrillFailure("negative", "permission", "forbidden",
                                "request was forbidden by the server (HTTP 403)",
                                client=self.role, http_status=403)
        if status == 404 and self.session:
            return DrillFailure("negative", "continuity", "session_not_found",
                                "server did not recognise the open MCP session (HTTP 404)",
                                client=self.role, http_status=404)
        if status == 429 or status >= 500:
            return DrillFailure("missing_data", "unavailable", "http_%d" % status,
                                "server could not serve the request (HTTP %d)" % status,
                                client=self.role, http_status=status)
        return DrillFailure("missing_data", "wrong_answer", "unexpected_status",
                            "unexpected HTTP status %d from MCP endpoint" % status,
                            client=self.role, http_status=status)

    def extract_reply(self, answer, expected_id):
        media = answer.media_type()
        if media == EVENTS_CT:
            messages = []
            for payload in answer.sse_events():
                if payload.strip():
                    try:
                        messages.append(json.loads(payload.decode("utf-8")))
                    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
                        raise DrillFailure("missing_data", "wrong_answer", "not_json",
                                           "event stream carried invalid JSON",
                                           client=self.role) from exc
        elif media == JSON_CT:
            messages = [answer.parse_json()]
        else:
            raise DrillFailure("missing_data", "wrong_answer", "not_mcp",
                               "MCP answer was neither JSON nor an event stream",
                               client=self.role)

        for message in messages:
            if (isinstance(message, dict) and message.get("jsonrpc") == "2.0"
                    and type(message.get("id")) is int and message["id"] == expected_id
                    and "method" not in message):
                return message
        raise DrillFailure("missing_data", "transport", "incomplete_response",
                           "response ended without the matching JSON-RPC reply",
                           client=self.role)

    def request(self, method, params=None, timeout=None, refused_reason="token_refused"):
        req_id = self._next_request_id()
        message = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            message["params"] = params
        answer = self.raw_post(message, timeout=timeout)
        if answer.status != 200:
            raise self._http_error(answer, default_refused_reason=refused_reason)
        if method == "initialize":
            session_id = answer.header("mcp-session-id")
            if not SESSION_ID_RE.fullmatch(session_id):
                raise DrillFailure("missing_data", "wrong_answer", "no_session",
                                   "initialize returned no usable Mcp-Session-Id",
                                   client=self.role)
            self.session = session_id
        reply = self.extract_reply(answer, req_id)
        if "error" in reply:
            raise DrillFailure("missing_data", "wrong_answer", "rpc_error",
                               "server answered with a JSON-RPC error", client=self.role)
        result = reply.get("result")
        if not isinstance(result, dict):
            raise DrillFailure("missing_data", "wrong_answer", "not_mcp",
                               "JSON-RPC reply lacked a result object", client=self.role)
        return result

    def initialize(self, refused_reason="token_refused"):
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "credential-drill-" + self.role, "version": "1"},
            },
            refused_reason=refused_reason,
        )
        version = result.get("protocolVersion")
        if version not in PROTOCOLS:
            raise DrillFailure("missing_data", "wrong_answer", "protocol_version",
                               "server selected an unsupported MCP protocol version",
                               client=self.role)
        if dig(result, "serverInfo", "name") != "exograph" or not isinstance(
            dig(result, "capabilities", "tools"), dict
        ):
            raise DrillFailure("missing_data", "wrong_answer", "not_exograph",
                               "endpoint did not identify itself as Exograph with tools",
                               client=self.role)
        self.version = version
        answer = self.raw_post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if answer.status != 202:
            raise self._http_error(answer, default_refused_reason=refused_reason)
        return result

    def ping(self, refused_reason="token_refused"):
        if self.request("ping", refused_reason=refused_reason) != {}:
            raise DrillFailure("missing_data", "wrong_answer", "bad_ping",
                               "ping returned a non-empty result", client=self.role)

    def tool(self, name, arguments, timeout=None, refused_reason="token_refused"):
        result = self.request(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=timeout,
            refused_reason=refused_reason,
        )
        # Scan the whole decoded result (structuredContent, content, `_meta` and any other
        # member) BEFORE validating it: a malformed or partial answer that discloses the
        # canary is a breach, not missing data, and a member outside the checked shape
        # must not carry it past the scan.
        if self.secret_scanner is not None and decoded_leak(self.secret_scanner, result):
            raise self._breach()
        body, is_error = parse_tool_result(result, self.role)
        if is_error:
            code = dig(body, "error", "code")
            raise ToolCallError(code if isinstance(code, str) else "", body, client=self.role)
        return body

    def close(self):
        if not self.session:
            return False
        if not self.endpoint.is_server_alive():
            self.session = None
            return False
        session = self.session
        answer = self.endpoint.request(
            "DELETE", self.timeout, token_file=self.token_file,
            session=session, version=self.version,
        )
        self.session = None
        return answer.status in (200, 202, 204)


class DisposableRoot:
    """An isolated disposable Exograph root with 0700 workspace and 0600 token files."""

    def __init__(self, binary, config_toml):
        self.binary = os.path.abspath(binary)
        self.config_toml = config_toml
        self.workspace = tempfile.mkdtemp(prefix="exograph-credential-drill-")
        os.chmod(self.workspace, 0o700)
        self.root = os.path.join(self.workspace, "root")
        self.tokens_dir = os.path.join(self.workspace, "tokens")
        self.log_path = os.path.join(self.workspace, "server.log")
        self.process = None
        self.token_files = []
        self.secrets = set()
        self.cleaned = False
        # Isolate HOME and strip GIT_* variables so no real user state takes part.
        self.env = {
            "HOME": self.workspace,
            "LANG": "C.UTF-8",
            "PATH": os.environ.get("PATH", os.defpath),
        }

    def is_server_alive(self):
        return self.process is not None and self.process.poll() is None

    def prepare(self):
        os.mkdir(self.root, 0o700)
        os.mkdir(self.tokens_dir, 0o700)
        self.write_config(self.config_toml)

    def write_config(self, config_toml):
        path = os.path.join(self.root, "exograph.toml")
        tmp_path = path + ".tmp"
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(config_toml.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        except BaseException:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def register_secret(self, value):
        """Record a secret or canary that must never appear in drill output."""
        if not value:
            return
        self.secrets.add(value)
        match = TOKEN_RE.fullmatch(value)
        if match:
            # Also track the 64-hex random suffix alone so partial leaks are caught.
            self.secrets.add(match.group(2))

    def _run_cli(self, *args):
        try:
            done = subprocess.run(
                [self.binary, *args],
                env=self.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=CMD_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            raise DrillFailure("missing_data", "unavailable", "cli_timeout",
                               "exograph command timed out") from exc
        except OSError as exc:
            raise DrillFailure("missing_data", "unavailable", "cli_exec_failed",
                               "could not run the exograph binary") from exc
        stdout = done.stdout.decode("utf-8", errors="replace")
        stderr = done.stderr.decode("utf-8", errors="replace")
        return done.returncode, stdout, stderr

    def _verify_credential_metadata_file(self, cred_id, role):
        """Require root/credentials/<id>.json to exist with owner-only 0600 mode, <=64 KiB, and no raw token."""
        creds_dir = os.path.join(self.root, "credentials")
        try:
            dir_st = os.lstat(creds_dir)
        except OSError as exc:
            raise DrillFailure("missing_data", "missing_data", "missing_credential_metadata_file",
                               "root credentials directory was not present after issuance",
                               client=role) from exc
        if (not stat.S_ISDIR(dir_st.st_mode) or dir_st.st_uid != os.geteuid()
                or stat.S_IMODE(dir_st.st_mode) != 0o700):
            raise DrillFailure("negative", "permission", "insecure_credential_file",
                               "root credentials directory did not have owner-only 0700 mode",
                               client=role)

        cred_file = os.path.join(creds_dir, cred_id + ".json")
        try:
            lst = os.lstat(cred_file)
        except FileNotFoundError as exc:
            raise DrillFailure("missing_data", "missing_data", "missing_credential_metadata_file",
                               "expected root credential metadata file was absent after issuance",
                               client=role) from exc
        except OSError as exc:
            raise DrillFailure("missing_data", "missing_data", "missing_credential_metadata_file",
                               "expected root credential metadata file could not be inspected",
                               client=role) from exc
        if not stat.S_ISREG(lst.st_mode):
            raise DrillFailure("negative", "permission", "insecure_credential_file",
                               "root credential metadata path is not a regular file",
                               client=role)
        try:
            fd = os.open(cred_file, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise DrillFailure("negative", "permission", "insecure_credential_file",
                                   "root credential metadata path is a symbolic link",
                                   client=role) from exc
            raise DrillFailure("missing_data", "missing_data", "missing_credential_metadata_file",
                               "expected root credential metadata file could not be opened",
                               client=role) from exc
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
                    or stat.S_IMODE(st.st_mode) != 0o600):
                raise DrillFailure("negative", "permission", "insecure_credential_file",
                                   "root credential metadata file did not have owner-only 0600 mode",
                                   client=role)
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                raw = handle.read(MAX_CRED_META_BYTES + 1)
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw) > MAX_CRED_META_BYTES:
            raise DrillFailure("missing_data", "wrong_answer", "oversized_credential_metadata_file",
                               "root credential metadata file exceeded 64 KiB scan bound",
                               client=role)
        content = raw.decode("utf-8", errors="replace")
        if self.contains_secret(content):
            raise DrillFailure("negative", "secret_leak", "credential_file_stored_token",
                               "root credential metadata file stored raw token material",
                               client=role)

    def issue_credential(self, role, as_identity, for_identities=(), expires="1h"):
        expected_chain = [*for_identities, as_identity]
        args = ["credential", "issue", "--root", self.root, "--as", as_identity]
        for who in for_identities:
            args.extend(["--for", who])
        if expires is not None:
            args.extend(["--expires", expires])
        rc, stdout, stderr = self._run_cli(*args)
        # Scan stderr unconditionally (and stdout on failure) before checking return code.
        if self.contains_secret(stderr) or (rc != 0 and self.contains_secret(stdout)):
            raise DrillFailure("negative", "secret_leak", "credential_issue_leaked_secret",
                               "exograph credential issue leaked secret material in diagnostics",
                               client=role)
        if rc < 0:
            raise DrillFailure("missing_data", "unavailable", "cli_terminated_by_signal",
                               "exograph credential issue was terminated by a signal", client=role)
        if rc != 0:
            if stderr.lstrip().startswith("exograph:"):
                raise DrillFailure("negative", "permission", "credential_issue_failed",
                                   "exograph credential issue refused the request for " + role, client=role)
            raise DrillFailure("missing_data", "unavailable", "credential_issue_unavailable",
                               "exograph credential issue exited abnormally for " + role, client=role)
        try:
            data = json.loads(stdout)
        except ValueError as exc:
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential issue did not return JSON", client=role) from exc
        if not isinstance(data, dict):
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential issue did not return a JSON object", client=role)
        token = data.pop("token", None)
        token_match = TOKEN_RE.fullmatch(token) if isinstance(token, str) else None
        if token_match is None:
            raise DrillFailure("missing_data", "wrong_answer", "missing_issued_token",
                               "exograph credential issue did not return a valid token", client=role)
        cred_id = data.get("id")
        if not isinstance(cred_id, str) or not re.fullmatch(r"[0-9a-f]{12}", cred_id):
            raise DrillFailure("missing_data", "wrong_answer", "invalid_credential_id",
                               "exograph credential issue did not return a valid credential id",
                               client=role)
        if token_match.group(1) != cred_id:
            raise DrillFailure("negative", "identity", "token_id_mismatch",
                               "issued token prefix did not match the reported credential id",
                               client=role)
        # Register the newly issued token and its 64-hex suffix, then re-scan stderr and
        # non-token metadata so suffix-only leaks during issuance are also caught.
        self.register_secret(token)
        if self.contains_secret(stderr) or self.contains_secret(json.dumps(data)):
            raise DrillFailure("negative", "secret_leak", "credential_issue_leaked_secret",
                               "exograph credential issue leaked the new token or its suffix",
                               client=role)
        chain = data.get("chain")
        if not isinstance(chain, list) or not chain or not all(isinstance(x, str) for x in chain):
            raise DrillFailure("missing_data", "wrong_answer", "missing_chain",
                               "exograph credential issue omitted a valid chain list", client=role)
        if chain != expected_chain:
            raise DrillFailure("negative", "identity", "wrong_identity",
                               "exograph credential issue returned a different chain than requested",
                               client=role)
        self._verify_credential_metadata_file(cred_id, role)
        token_file = PrivateTokenFile.create(self.tokens_dir, "%s-%s.token" % (role, cred_id), token)
        self.token_files.append(token_file)
        record = {
            "role": role,
            "id": cred_id,
            "ref": data.get("ref"),
            "chain": chain,
            "state": data.get("state"),
            "created": data.get("created"),
            "expires": data.get("expires"),
            "revoked": data.get("revoked"),
            "parent": data.get("parent"),
        }
        return record, token_file

    def list_credentials(self):
        rc, stdout, stderr = self._run_cli("credential", "list", "--root", self.root)
        # Scan captured output for secrets regardless of exit status.
        if self.contains_secret(stdout) or self.contains_secret(stderr):
            raise DrillFailure("negative", "secret_leak", "credential_list_leaked_secret",
                               "exograph credential list output contained a secret token")
        if rc < 0:
            raise DrillFailure("missing_data", "unavailable", "cli_terminated_by_signal",
                               "exograph credential list was terminated by a signal")
        if rc != 0:
            raise DrillFailure("missing_data", "unavailable", "credential_list_failed",
                               "exograph credential list failed")
        if "skipped:" in stderr:
            raise DrillFailure("missing_data", "missing_data", "unreadable_credential_file",
                               "credential list skipped one or more unreadable credential files")
        try:
            items = json.loads(stdout)
        except ValueError as exc:
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential list did not return JSON") from exc
        if not isinstance(items, list):
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential list did not return a JSON array")
        return items

    def revoke_credential(self, cred_id):
        rc, stdout, stderr = self._run_cli("credential", "revoke", "--root", self.root, cred_id)
        # Scan captured output for secrets regardless of exit status.
        if self.contains_secret(stdout) or self.contains_secret(stderr):
            raise DrillFailure("negative", "secret_leak", "credential_revoke_leaked_secret",
                               "exograph credential revoke output contained a secret token")
        if rc < 0:
            raise DrillFailure("missing_data", "unavailable", "cli_terminated_by_signal",
                               "exograph credential revoke was terminated by a signal")
        if rc != 0:
            if stderr.lstrip().startswith("exograph:"):
                raise DrillFailure("negative", "revocation", "credential_revoke_failed",
                                   "exograph credential revoke refused the request")
            raise DrillFailure("missing_data", "unavailable", "credential_revoke_unavailable",
                               "exograph credential revoke exited abnormally")
        try:
            data = json.loads(stdout)
        except ValueError as exc:
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential revoke did not return JSON") from exc
        if not isinstance(data, dict):
            raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                               "exograph credential revoke did not return a JSON object")
        return data

    def start_server(self):
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as log_handle:
            self.process = subprocess.Popen(
                [self.binary, "serve", "--root", self.root, "--http", "127.0.0.1:0"],
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=log_handle,
                start_new_session=True,
            )
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                with open(self.log_path, "r", encoding="utf-8", errors="replace") as handle:
                    match = SERVING_RE.search(handle.read())
            except OSError:
                match = None
            if match:
                return LoopbackEndpoint("127.0.0.1", int(match.group(1)), match.group(2),
                                        process=self.process)
            time.sleep(0.05)
        raise DrillFailure("missing_data", "unavailable", "server_did_not_start",
                           "disposable loopback server did not start within %gs" % START_TIMEOUT_S)

    def contains_secret(self, text):
        if not text:
            return False
        if ANY_TOKEN_RE.search(text):
            return True
        return any(secret in text for secret in self.secrets)

    def cleanup(self):
        """Stop server, shred every token file, and delete workspace with isolated error guards."""
        server_stopped = True
        server_exit_code = None
        if self.process is not None:
            try:
                if self.process.poll() is None:
                    try:
                        self.process.send_signal(signal.SIGTERM)
                    except OSError:
                        pass
                    try:
                        self.process.wait(timeout=STOP_TIMEOUT_S)
                    except subprocess.TimeoutExpired:
                        try:
                            self.process.kill()
                        except OSError:
                            pass
                        try:
                            self.process.wait(timeout=10)
                        except (subprocess.TimeoutExpired, OSError):
                            pass
                server_exit_code = self.process.returncode
                server_stopped = self.process.poll() is not None
            except Exception:
                server_stopped = False

        removed_tokens = 0
        retained_tokens = []
        for tf in self.token_files:
            try:
                tf.shred_and_unlink()
            except Exception:
                pass
            if tf.removed:
                removed_tokens += 1
            else:
                retained_tokens.append({"file": tf.name, "inode": tf.ino})

        try:
            if os.path.lexists(self.workspace):
                shutil.rmtree(self.workspace, ignore_errors=True)
        except Exception:
            pass
        temp_removed = not os.path.lexists(self.workspace)
        self.cleaned = server_stopped and temp_removed and (removed_tokens == len(self.token_files))
        info = {
            "server_stopped": server_stopped,
            "server_exit_code": server_exit_code,
            "token_files_removed": removed_tokens,
            "token_files_total": len(self.token_files),
            "token_files_retained": retained_tokens,
            "temp_removed": temp_removed,
        }
        # What an operator needs to finish a cleanup that failed, and only then.
        if not server_stopped and self.process is not None:
            info["server_pid"] = self.process.pid
        if not temp_removed:
            info["temp_path"] = self.workspace
        return info
