"""A small MCP client over Streamable HTTP that says why a call failed and never what came back.

Every failure is a `Failure` made of words written here: its text never holds a token, a
session id or anything the server sent. Each request has a connection and a time limit of
its own, redirects are not followed, and an answer over 4 MiB is refused.

Python 3.9 or later, standard library only.
"""
import http.client
import json
import re
import socket
import ssl
import threading
import time

PROTOCOL = "2025-11-25"
# The versions with sessions (docs/CONTRACT.md 7.4); 2026-07-28 has none.
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MAX_ANSWER = 4 * 1024 * 1024
JSON, EVENTS = "application/json", "text/event-stream"
TOKEN = re.compile(r"exg_([0-9a-f]{12})_[0-9a-f]{64}")
SESSION_ID = re.compile(r"[\x21-\x7e]{1,256}")
# The error codes of docs/CONTRACT.md 3.3, and what kind of failure each one is here.
TOOL_ERRORS = {
    "refused": "permission", "not_indexed": "stale_index", "cursor_expired": "stale_index",
    "internal": "unavailable", "invalid_argument": "wrong_answer", "not_found": "wrong_answer",
    "ambiguous": "wrong_answer", "stale_checksum": "wrong_answer", "invalid_line": "wrong_answer",
}


class Failure(Exception):
    """`kind` is one of transport, permission, stale_index, unavailable, wrong_answer,
    configuration, interrupted and internal. `reason` is finer; `detail` is for a person."""

    def __init__(self, kind, reason, detail, **numbers):
        super().__init__(detail)
        self.kind, self.reason, self.detail = kind, reason, detail
        self.client = None
        self.numbers = numbers


def wrong(reason, detail, **numbers):
    return Failure("wrong_answer", reason, detail, **numbers)


def dig(value, *keys):
    """The member at `keys`, or None where the answer has another shape."""
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


class Exchange:
    """One request and its answer, over one connection. Close it, or use it in a `with`."""

    def __init__(self, endpoint, method, headers, body, seconds):
        self.expired = False
        self.seconds = seconds
        self.taken = 0
        self.response = self.timer = None
        self.sock = self.guard(endpoint.connect, seconds)
        try:
            # A time limit on the socket starts again with each byte. This one does not.
            self.timer = threading.Timer(seconds, self.expire)
            self.timer.daemon = True
            self.timer.start()
            self.guard(self.send, endpoint, method, headers, body)
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def expire(self):
        self.expired = True
        try:    # below TLS, whose own shutdown is not made to be called from another thread
            socket.socket.shutdown(self.sock, socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        if self.timer:
            self.timer.cancel()
        if self.response:
            self.response.close()
        self.sock.close()

    def timeout(self):
        return Failure("transport", "timeout", "no complete answer within %g seconds" % self.seconds)

    def guard(self, action, *args):
        """Runs `action`, and turns what the network does into a `Failure`."""
        try:
            return action(*args)
        except Failure:
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            if self.expired or isinstance(error, (socket.timeout, TimeoutError)):
                raise self.timeout() from None
            raise Failure("transport", *network_reason(error)) from None

    def send(self, endpoint, method, headers, body):
        connection = http.client.HTTPConnection(endpoint.host, endpoint.port)
        connection.sock = self.sock
        connection.putrequest(method, endpoint.path, skip_host=True, skip_accept_encoding=True)
        for name, value in headers:
            connection.putheader(name, value)
        connection.putheader("Connection", "close")
        if body is not None:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        self.response = connection.getresponse()

    @property
    def status(self):
        return self.response.status

    def header(self, name):
        return self.response.getheader(name) or ""

    def media_type(self):
        return self.header("Content-Type").split(";")[0].strip().lower()

    def chunk(self):
        """The next bytes as they come, b"" at the end."""
        data = self.guard(self.response.read1, 65536)
        if self.expired:
            raise self.timeout()
        if not data and self.response.length:       # read1 does not say that Content-Length was more
            raise Failure("transport", "connection_lost", "the connection ended before the answer did")
        self.taken += len(data)
        if self.taken > MAX_ANSWER:
            raise wrong("answer_too_large", "the answer is larger than 4 MiB")
        return data

    def body(self):
        parts = []
        while True:
            data = self.chunk()
            if not data:
                return b"".join(parts)
            parts.append(data)

    def events(self):
        """The data of each server-sent event, as soon as its blank line is there."""
        rest, data = b"", []
        while True:
            chunk = self.chunk()
            if not chunk:
                return
            *lines, rest = (rest + chunk).split(b"\n")
            for line in lines:
                line = line.rstrip(b"\r")
                if line.startswith(b"data:"):
                    data.append(line[5:].lstrip(b" "))
                elif not line and data:
                    yield b"\n".join(data)
                    data = []

    def error_code(self):
        """The code of the error body of docs/CONTRACT.md 3.3, None for any other whole body."""
        try:
            code = dig(parse(self.body()), "error", "code")
        except Failure as failure:
            if failure.kind == "transport":
                raise
            return None
        return code if isinstance(code, str) and code in TOOL_ERRORS else None


def parse(data):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise wrong("not_json", "the answer is not the JSON it should be") from None


def network_reason(error):
    if isinstance(error, socket.gaierror):
        return "name_not_resolved", "the host name does not resolve"
    if isinstance(error, ssl.SSLCertVerificationError):
        return "tls_certificate", "the certificate is not valid for this name and these authorities"
    if isinstance(error, ssl.SSLError) and not isinstance(error, (ssl.SSLEOFError, ssl.SSLZeroReturnError)):
        return "tls", "the TLS connection failed"
    if isinstance(error, ConnectionRefusedError):
        return "connection_refused", "nothing accepts connections at that address"
    if isinstance(error, http.client.HTTPException) and not isinstance(error, (
            http.client.IncompleteRead, http.client.RemoteDisconnected)):
        return "not_http", "the answer is not HTTP"
    return "connection_lost", "the connection failed or ended before the answer did"


class Endpoint:
    """Where the service is. `tls` is an SSL context, or None for the local root's loopback."""

    def __init__(self, host, port, path, tls):
        self.host, self.port, self.path, self.tls = host, port, path, tls
        name = "[%s]" % host if ":" in host else host
        self.authority = name if port == (443 if tls else 80) else "%s:%d" % (name, port)

    def connect(self, seconds):
        sock = socket.create_connection((self.host, self.port), timeout=seconds)
        if self.tls is None:
            return sock
        try:
            return self.tls.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise

    def post(self, message, seconds, token=None, session=None, host=None, version=None):
        return self.request("POST", seconds, token, session, host, version, message)

    def request(self, method, seconds, token=None, session=None, host=None, version=None, message=None):
        headers = [("Host", host or self.authority), ("User-Agent", "exograph-hosted-smoke"),
                   ("Accept", EVENTS if method == "GET" else JSON + ", " + EVENTS)]
        body = None
        if message is not None:
            body = json.dumps(message).encode()
            headers.append(("Content-Type", JSON))
        if token:
            headers.append(("Authorization", "Bearer " + token))
        if session:
            headers.append(("Mcp-Session-Id", session))
        if version:
            headers.append(("MCP-Protocol-Version", version))
        return Exchange(self, method, headers, body, seconds)


def is_service_refusal(answer):
    """Whether this is Exograph's own answer to a request without a good token (7.4)."""
    return (answer.status == 401 and answer.header("WWW-Authenticate").lower().startswith("bearer")
            and answer.error_code() == "refused")


def http_failure(answer):
    """Why a status that should not be there is there."""
    status = answer.status
    if status == 401:
        return Failure("permission", "token_refused",
                       "the token is unknown, expired or revoked, or its identity left the config",
                       http_status=status)
    if status == 403:
        return Failure("permission", "forbidden",
                       "the request was refused: is this name given to the service with --allowed-host?",
                       http_status=status)
    if status == 429 and answer.header("Retry-After") and answer.error_code() == "refused":
        return Failure("permission", "too_many_refused_tokens",
                       "too many wrong tokens came from this address; wait a minute", http_status=status)
    if status == 429 or status >= 500:
        return Failure("unavailable", "http_%d" % status,
                       "the service, or a proxy in front of it, cannot serve this now", http_status=status)
    if 300 <= status < 400:
        return Failure("transport", "redirect",
                       "the endpoint redirects; give the final URL, a token is not sent on",
                       http_status=status)
    if status == 404:
        return wrong("path_not_served", "the service does not know this path: does --url end in /mcp?",
                     http_status=status)
    return wrong("unexpected_status", "an MCP endpoint does not answer this request so", http_status=status)


def not_refused(answer, reason, detail):
    """The failure when a request that must be refused got another answer."""
    if answer.status == 429 or answer.status >= 500:
        return http_failure(answer)
    return wrong(reason, detail, http_status=answer.status)


class ToolError(Failure):
    def __init__(self, code):
        super().__init__(TOOL_ERRORS.get(code, "wrong_answer"),
                         "tool_" + code if code in TOOL_ERRORS else "tool_error",
                         "the tool answered with an error")


class Client:
    """One MCP client: its own token, its own session."""

    def __init__(self, label, endpoint, token, seconds):
        self.label, self.endpoint, self.token, self.seconds = label, endpoint, token, seconds
        self.session = self.version = None
        self.streamed = False       # whether the last answer came as an event stream
        self.last_id = 0

    def __enter__(self):
        return self

    def __exit__(self, _, error, __):
        """`with client:` puts the client's label on a failure inside."""
        if isinstance(error, Failure) and error.client is None:
            error.client = self.label

    def post(self, message, seconds=None):
        return self.endpoint.post(message, seconds or self.seconds, self.token, self.session,
                                  version=self.version)

    def request(self, method, params=None, seconds=None):
        """The result of one JSON-RPC request."""
        self.last_id += 1
        message = {"jsonrpc": "2.0", "id": self.last_id, "method": method}
        if params is not None:
            message["params"] = params
        with self.post(message, seconds) as answer:
            if answer.status == 404 and self.session:
                raise wrong("session_lost", "the service does not know the session it opened: does the"
                            " proxy pass Mcp-Session-Id on, and to one server only?", http_status=404)
            if answer.status != 200:
                raise http_failure(answer)
            if method == "initialize":
                self.adopt(answer.header("Mcp-Session-Id"))
            reply = self.reply(answer)
        if "error" in reply:
            raise wrong("rpc_error", "the service answered with a JSON-RPC error")
        if not isinstance(reply.get("result"), dict):
            raise wrong("not_mcp", "the answer has no JSON-RPC result")
        return reply["result"]

    def reply(self, answer):
        self.streamed = answer.media_type() == EVENTS
        if self.streamed:
            messages = (parse(data) for data in answer.events() if data.strip())
        elif answer.media_type() == JSON:
            messages = [parse(answer.body())]
        else:
            raise wrong("not_mcp", "the answer is neither JSON nor an event stream")
        for message in messages:
            if isinstance(message, dict) and message.get("jsonrpc") == "2.0" \
                    and type(message.get("id")) is int and message["id"] == self.last_id \
                    and "method" not in message:
                return message
        if self.streamed:
            raise Failure("transport", "stream_cut", "the event stream ended without the answer")
        raise wrong("not_mcp", "the JSON is not the answer to this request")

    def adopt(self, session):
        if not SESSION_ID.fullmatch(session):
            raise wrong("no_session", "initialize gave no usable Mcp-Session-Id")
        self.session = session

    def initialize(self):
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "hosted-smoke-" + self.label.lower(), "version": "1"}})
        if result.get("protocolVersion") not in PROTOCOLS:
            raise wrong("protocol_version", "the service chose a protocol version without sessions")
        if dig(result, "serverInfo", "name") != "exograph" \
                or not isinstance(dig(result, "capabilities", "tools"), dict):
            raise wrong("not_exograph", "the service does not present itself as Exograph with tools")
        self.version = result["protocolVersion"]
        with self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}) as answer:
            if answer.status != 202:
                raise http_failure(answer)

    def ping(self):
        if self.request("ping") != {}:
            raise wrong("ping", "ping has an empty result")

    def listen(self):
        """The session's standing event stream."""
        return self.endpoint.request("GET", self.seconds, self.token, self.session, version=self.version)

    def tool(self, name, arguments, seconds=None):
        """The body of a tool's answer; a `ToolError` when the tool refuses or fails."""
        result = self.request("tools/call", {"name": name, "arguments": arguments}, seconds)
        body, content = result.get("structuredContent"), result.get("content")
        if not isinstance(body, dict) or not isinstance(content, list) or len(content) != 1 \
                or not isinstance(dig(content[0], "text"), str) or parse(content[0]["text"]) != body:
            raise wrong("not_tool_result", "a tool's answer is one object, given twice alike")
        if result.get("isError"):
            code = dig(body, "error", "code")
            raise ToolError(code if isinstance(code, str) else "")
        return body

    def close(self):
        """Ends the session, and checks that it is over."""
        session = self.session
        with self.endpoint.request("DELETE", self.seconds, self.token, session, version=self.version) as answer:
            if answer.status not in (200, 202, 204):
                raise http_failure(answer)
        with self.post({"jsonrpc": "2.0", "id": 0, "method": "ping"}) as answer:
            if answer.status != 404:
                raise not_refused(answer, "session_not_closed", "a closed session still answers")
        self.session = None


def until(seconds, attempt):
    """Calls `attempt` until it gives something, for about `seconds`. An index that has not
    caught up is the only thing waited for. Returns (what it gave or None, attempts)."""
    end, pause, attempts = time.monotonic() + seconds, 0.2, 0
    while True:
        attempts += 1
        try:
            found = attempt()
        except ToolError as error:
            if error.kind != "stale_index":
                raise
            found = None
        left = end - time.monotonic()
        if found is not None or left <= 0:
            return found, attempts
        time.sleep(min(pause, left))
        pause = min(pause * 1.5, 2.0)
