"""An HTTP client for a hosted Exograph: bearer tokens, MCP sessions and event streams.

Python standard library only. Two things set it apart from a client that is used for real:

- Every answer keeps its HTTP status and the wall-clock times at which its request was
  begun and its answer was read. Expiry and revocation are judged by those times, so a
  slow machine makes an answer say less and never makes it wrong.
- A token lives in a `Token`, which prints as its label. Nothing here puts one anywhere
  but in the `Authorization` header, and every answer is searched for all of them.
"""

import http.client
import json
import re
import socket
import threading
import time

PROTOCOL = "2025-06-18"
CLIENT = ("exograph-eval-hosted-identity", "1")
DEADLINE = 60  # seconds for one request; far more than one needs
IDLE = 5       # seconds. The server closes a connection that is idle for 10.


TOKEN = re.compile(r"(exg_[0-9a-f]{12}_)[0-9a-f]{8,}")
EXCHANGE = "/credential/exchange"   # the one route that answers with a token
known = []                          # every Token made
leaked = []                         # what answered with a token, or half of one, all the same
readers = []                        # called with (what, token, status, sent, received) for all that comes back
shapes = {}                         # by route and status: the headers that its answers had
VARYING = {"connection", "content-length", "date", "mcp-session-id", "retry-after"}
HEADERS = VARYING | {"cache-control", "content-type", "referrer-policy", "transfer-encoding", "www-authenticate",
                     "x-accel-buffering", "x-content-type-options"}


def parse(text):
    """JSON in which no object has a member twice: the one that a parser drops could
    hold what nobody looks at."""
    def members(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("an object has a member twice")
        return dict(pairs)
    return json.loads(text, object_pairs_hook=members)


def uneven():
    """Headers that no hosted Exograph is known to send, and routes whose answers of one
    status differ in a header that should not vary. Such a difference tells something."""
    names = {name for seen in shapes.values() for shape in seen for name, _ in shape}
    return ["the header " + name for name in sorted(names - HEADERS)] + [
        "HTTP %d of %s with different headers" % (status, what)
        for (what, status), seen in sorted(shapes.items()) if len(seen) > 1]


def redact(text):
    """`text` with nothing in it that is or could be a secret: no long run of hex digits."""
    return re.sub(r"[0-9a-f]{24,}", "<redacted>", text)


def has_token(text):
    """Whether `text` holds a token, or either half of the secret of one that was issued."""
    return bool(TOKEN.search(text)) or any(half in text for token in known for half in token.halves)


def safe(error):
    """What an exception says."""
    return redact("%s: %s" % (type(error).__name__, error))[:400]


def look(what, text, headers=()):
    """Notes `what` when the answer it gave holds a token."""
    if has_token(text) or any(has_token(name + value) for name, value in headers):
        leaked.append(what)


def look_beside(what, text, headers=(), beside=""):
    """The same for an answer that has to hold one new token, as the member `token`.
    `beside` is what else came with it."""
    body = parse(text)
    token = body.pop("token")
    rest = json.dumps([body, list(headers), beside])
    if text.count(token) != 1 or any(half in rest for half in halves(token)):
        leaked.append(what)
    look(what, rest)


def halves(token):
    secret = token.rsplit("_", 1)[1]
    return secret[:len(secret) // 2], secret[len(secret) // 2:]


def hand(what, token, status, sent, text, headers):
    """Shows what somebody was sent, all of it, to whoever watches. `token` is what the
    request came with, a Token or not."""
    if headers:
        # A refused token gets one answer, wherever it is tried.
        shapes.setdefault(("any route" if status == 401 else what, status), set()).add(tuple(sorted(
            (name.lower(), value) for name, value in headers if name.lower() not in VARYING)))
    for reader in readers:
        reader(what, token if isinstance(token, Token) else None, status, sent, text + json.dumps(headers))


class Token:
    """A bearer token. `text` is the secret; printing the object shows only the label."""

    def __init__(self, text, label):
        self.text, self.label = text, label
        self.halves = halves(text)
        self.reach = None       # the vaults it reads, once somebody says so
        known.append(self)

    def __repr__(self):
        return "<token of %s>" % self.label

    __str__ = __repr__


class Answer:
    """One HTTP answer. `began` and `ended` are Unix times around the whole exchange, and
    `told` the one at which its status was known. `took` is the seconds until then, by a
    clock that nobody sets."""

    def __init__(self, status, headers, body, began, ended, took, told=None):
        self.status, self.headers, self.body = status, headers, body
        self.began, self.ended, self.took = began, ended, took
        self.told = ended if told is None else told

    def json(self):
        return parse(self.body)

    def __repr__(self):
        return "HTTP %d %s" % (self.status, redact(self.body)[:300])


class Refused(Exception):
    """An answer that is not the one a working call gets."""

    def __init__(self, answer):
        super().__init__(repr(answer))
        self.answer = answer


class Response(http.client.HTTPResponse):
    """Notes when the status line was there. The other headers may come later."""

    def _read_status(self):
        line = super()._read_status()
        self.told, self.at = time.monotonic(), time.time()
        return line


def connect(address):
    connection = http.client.HTTPConnection(address, timeout=DEADLINE)
    connection.response_class = Response
    return connection


def send_on(connection, method, path, token, body=None, headers=None, about=""):
    """One request on an open connection. `token` is a Token, a whole `Authorization`
    value as text, or None for no header at all. `about` is what the caller said earlier
    and may be told again."""
    send = dict(headers or {})
    if isinstance(token, Token):
        send["Authorization"] = "Bearer " + token.text
    elif token is not None:
        send["Authorization"] = token
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        send.setdefault("Content-Type", "application/json")
    began, clock = time.time(), time.monotonic()
    connection.request(method, path, data, send)
    response = connection.getresponse()
    took = response.told - clock
    # A stream that is served may have no end. That it is served is the answer.
    endless = response.status == 200 and method == "GET" and path == "/mcp" and "Last-Event-ID" not in send
    text = "" if endless else response.read().decode("utf-8")
    ended = time.time()
    search = look_beside if path == EXCHANGE and response.status == 200 else look
    what = "%s %s" % (method, path.split("?")[0])
    search(what, text, response.getheaders())
    hand(what, token, response.status, about + path + (data or b"").decode(), text, response.getheaders())
    return Answer(response.status, {k.lower(): v for k, v in response.getheaders()}, text, began, ended, took,
                  response.at)


def request(address, method, path, token, body=None, headers=None, about=""):
    """One request on a connection of its own."""
    connection = connect(address)
    try:
        return send_on(connection, method, path, token, body, headers, about)
    finally:
        connection.close()


def frames(text):
    """The events of a server-sent stream, as (event, id, data) with data as text."""
    out, event, ident, data = [], None, None, []
    for line in text.splitlines() + [""]:
        if not line:
            if event or ident or data:
                out.append((event, ident, "\n".join(data)))
            event, ident, data = None, None, []
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "id":
            ident = value
        elif field == "data":
            data.append(value)
    return out


class Session:
    """One MCP session over streamable HTTP. It keeps one TCP connection open between
    calls, as a real client does, until `reconnect` drops it or it was idle for long."""

    def __init__(self, address, token):
        self.address, self.token = address, token
        self.id, self.number = None, 0
        self.connection = connect(address)
        self.last_event, self.used = None, 0

    def open(self):
        """Sends `initialize`. Raises Refused when the server does not open a session."""
        answer = self.post(self.message("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": CLIENT[0], "version": CLIENT[1]}}))
        if answer.status != 200 or "mcp-session-id" not in answer.headers:
            raise Refused(answer)
        self.id = answer.headers["mcp-session-id"]
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def message(self, method, params):
        self.number += 1
        return {"jsonrpc": "2.0", "id": self.number, "method": method, "params": params}

    def headers(self):
        send = {"Accept": "application/json, text/event-stream"}
        if self.id:
            send.update({"Mcp-Session-Id": self.id, "MCP-Protocol-Version": PROTOCOL})
        return send

    def post(self, message, token=None):
        if time.monotonic() - self.used > IDLE:
            self.reconnect()
        self.used = time.monotonic()
        return send_on(self.connection, "POST", "/mcp", token or self.token, message, self.headers())

    def raw(self, tool, args, token=None):
        """The HTTP answer to one tool call, whatever it is."""
        return self.post(self.message("tools/call", {"name": tool, "arguments": args}), token)

    def call(self, tool, args):
        """(ok, body) of one tool call. Raises Refused when HTTP refuses it."""
        return self.result(self.raw(tool, args))

    def result(self, answer, number=None):
        """(ok, body) of the answer to request `number`, the last one if not given."""
        number = number or self.number
        if answer.status != 200:
            raise Refused(answer)
        # An event that only opens the stream, and one with the answer. No more.
        said = [(event, ident, parse(data)) for event, ident, data in frames(answer.body) if data]
        if len(said) != 1 or said[0][0] is not None or set(said[0][2]) != {"jsonrpc", "id", "result"} \
                or said[0][2]["id"] != number or said[0][2]["jsonrpc"] != "2.0":
            raise Refused(answer)
        _, self.last_event, message = said[0]
        return not message["result"].get("isError", False), self.told(message["result"])

    @staticmethod
    def told(result):
        """What a client is given: `structuredContent`, and the same JSON as text. A
        result with anything beside them could say what nobody looks at."""
        body, content = result.get("structuredContent"), result.get("content")
        if set(result) - {"content", "structuredContent", "isError"} or len(content or []) != 1 \
                or set(content[0]) != {"type", "text"} or content[0]["type"] != "text" \
                or json.dumps(parse(content[0]["text"]), sort_keys=True) != json.dumps(body, sort_keys=True):
            raise ValueError("a tool result whose parts do not say the same")
        return body

    def resume(self, token=None):
        """`GET /mcp` with `Last-Event-ID`: asks for the last answer again, as a client
        that lost its connection does. The server ends that stream by itself."""
        return request(self.address, "GET", "/mcp", token or self.token,
                       headers=dict(self.headers(), Accept="text/event-stream",
                                    **{"Last-Event-ID": self.last_event}))

    def reconnect(self):
        """Drops the TCP connection. The session stays."""
        self.connection.close()

    def end(self):
        self.reconnect()
        answer = send_on(self.connection, "DELETE", "/mcp", self.token, headers=self.headers())
        self.connection.close()
        return answer


class Stream:
    """A standing event stream, read on a thread of its own. `events` holds (time, event,
    data), `ended` the time the server closed it, and `broken` what else ended the reading."""

    def __init__(self, address, path, token, headers=None, about=""):
        self.connection = connect(address)
        send = {"Authorization": "Bearer " + token.text, "Accept": "text/event-stream"}
        send.update(headers or {})
        self.connection.request("GET", path, headers=send)
        # The response takes the socket over when the server says it will close.
        self.socket = self.connection.sock
        self.response = self.connection.getresponse()
        self.status = self.response.status
        self.token, self.sent = token, about + path
        look("GET %s" % path.split("?")[0], "", self.response.getheaders())
        hand("a stream of " + path.split("?")[0], token, self.status, self.sent, "", self.response.getheaders())
        self.events, self.ended, self.broken = [], None, None
        self.changed = threading.Condition()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        event, data, trouble = None, [], None
        try:
            while True:
                line = self.response.readline().decode("utf-8")
                if not line:
                    break
                look("a stream", line)
                line = line.rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                # Who is told `denied` is refused, whatever the stream began as.
                hand("a stream", self.token, 401 if event == "denied" else self.status, self.sent, line, [])
                if line.startswith("event:"):
                    pass
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line and (event or data):
                    with self.changed:
                        self.events.append((time.time(), event, "\n".join(data)))
                        self.changed.notify_all()
                    event, data = None, []
        except (OSError, ValueError, AttributeError, http.client.HTTPException) as e:
            trouble = type(e).__name__      # closed by `close`, silent past the deadline, or no stream of events
        with self.changed:
            self.ended, self.broken = None if trouble else time.time(), trouble
            self.changed.notify_all()

    def wait(self, test, seconds):
        """The first event for which `test(event, data)` holds, or None."""
        until = time.monotonic() + seconds
        with self.changed:
            while True:
                for item in self.events:
                    if test(item[1], item[2]):
                        return item
                left = until - time.monotonic()
                if left <= 0 or self.ended or self.broken:
                    return None
                self.changed.wait(left)

    def closed_within(self, seconds):
        until = time.monotonic() + seconds
        with self.changed:
            while not self.ended and not self.broken and time.monotonic() < until:
                self.changed.wait(max(0, until - time.monotonic()))
            return self.ended is not None

    def close(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.thread.join(10)
        self.connection.close()


class HeldCall:
    """A tool call whose head is sent and whose body is held back, as a slow upload
    does. The server looks at the credential when it has the head."""

    def __init__(self, session, tool, args):
        self.session = session
        self.body = json.dumps(session.message("tools/call", {"name": tool, "arguments": args})).encode()
        self.number = session.number
        self.connection = connect(session.address)
        self.connection.putrequest("POST", "/mcp")
        for name, value in session.headers().items():
            self.connection.putheader(name, value)
        self.connection.putheader("Authorization", "Bearer " + session.token.text)
        self.connection.putheader("Content-Type", "application/json")
        self.connection.putheader("Content-Length", str(len(self.body)))
        self.clock = time.monotonic()
        self.connection.endheaders()
        self.connection.send(self.body[:1])

    def finish(self):
        """Sends the rest. The answer's `began` is now, and `took` counts from the head."""
        began = time.time()
        self.connection.send(self.body[1:])
        response = self.connection.getresponse()
        took = response.told - self.clock
        text = response.read().decode("utf-8")
        ended = time.time()
        self.connection.close()
        look("a held call", text, response.getheaders())
        hand("a held call", self.session.token, response.status, self.body.decode(), text, response.getheaders())
        return Answer(response.status, {k.lower(): v for k, v in response.getheaders()}, text, began, ended, took,
                      response.at)
