"""An HTTP client for a hosted Exograph: bearer tokens, MCP sessions and event streams.

Python standard library only. Two things set it apart from a client that is used for real:

- Every answer keeps its HTTP status and the wall-clock times at which its request was
  begun and its answer was read. Expiry and revocation are judged by those times, so a
  slow machine makes an answer say less and never makes it wrong.
- A token lives in a `Token`, which prints as its label. Nothing here puts one anywhere
  but in the `Authorization` header.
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
EXCHANGE = "/credential/exchange"   # the one answer that holds a token
leaked = []                         # requests whose answer held a token all the same


def redact(text):
    return TOKEN.sub(r"\1<redacted>", text)


class Token:
    """A bearer token. `text` is the secret; printing the object shows only the label."""

    def __init__(self, text, label):
        self.text, self.label = text, label

    def __repr__(self):
        return "<token of %s>" % self.label

    __str__ = __repr__


class Answer:
    """One HTTP answer. `began` and `ended` are Unix times around the whole exchange."""

    def __init__(self, status, headers, body, began, ended):
        self.status, self.headers, self.body = status, headers, body
        self.began, self.ended = began, ended

    def json(self):
        return json.loads(self.body)

    def __repr__(self):
        return redact("HTTP %d %s" % (self.status, self.body[:300]))


class Refused(Exception):
    """An answer that is not the one a working call gets."""

    def __init__(self, answer):
        super().__init__(repr(answer))
        self.answer = answer


def send_on(connection, method, path, token, body=None, headers=None):
    """One request on an open connection. `token` is a Token, a whole `Authorization`
    value as text, or None for no header at all."""
    send = dict(headers or {})
    if isinstance(token, Token):
        send["Authorization"] = "Bearer " + token.text
    elif token is not None:
        send["Authorization"] = token
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        send.setdefault("Content-Type", "application/json")
    began = time.time()
    connection.request(method, path, data, send)
    response = connection.getresponse()
    # A stream that is served may have no end. That it is served is the answer.
    endless = response.status == 200 and method == "GET" and path == "/mcp" and "Last-Event-ID" not in send
    text = "" if endless else response.read().decode("utf-8")
    if path != EXCHANGE and TOKEN.search(text + str(response.getheaders())):
        leaked.append("%s %s" % (method, path.split("?")[0]))
    return Answer(response.status, {k.lower(): v for k, v in response.getheaders()},
                  text, began, time.time())


def request(address, method, path, token, body=None, headers=None):
    """One request on a connection of its own."""
    connection = http.client.HTTPConnection(address, timeout=DEADLINE)
    try:
        return send_on(connection, method, path, token, body, headers)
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
        self.connection = http.client.HTTPConnection(address, timeout=DEADLINE)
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
        for _, ident, data in frames(answer.body):
            if data:
                frame = json.loads(data)
                if frame.get("id") == number and "result" in frame:
                    self.last_event = ident
                    result = frame["result"]
                    return not result.get("isError", False), result["structuredContent"]
        raise Refused(answer)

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
    data) and `ended` the time the server closed it."""

    def __init__(self, address, path, token, headers=None):
        self.connection = http.client.HTTPConnection(address, timeout=DEADLINE)
        send = {"Authorization": "Bearer " + token.text, "Accept": "text/event-stream"}
        send.update(headers or {})
        self.connection.request("GET", path, headers=send)
        # The response takes the socket over when the server says it will close.
        self.socket = self.connection.sock
        self.response = self.connection.getresponse()
        self.status = self.response.status
        self.events, self.ended = [], None
        self.changed = threading.Condition()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        event, data = None, []
        try:
            while True:
                line = self.response.readline().decode("utf-8")
                if not line:
                    break
                if TOKEN.search(line):
                    leaked.append("a stream")
                line = line.rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line and (event or data):
                    with self.changed:
                        self.events.append((time.time(), event, "\n".join(data)))
                        self.changed.notify_all()
                    event, data = None, []
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass  # closed by `close`, or a silent stream past the deadline
        with self.changed:
            self.ended = time.time()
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
                if left <= 0 or self.ended is not None:
                    return None
                self.changed.wait(left)

    def closed_within(self, seconds):
        until = time.monotonic() + seconds
        with self.changed:
            while self.ended is None and time.monotonic() < until:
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
        self.connection = http.client.HTTPConnection(session.address, timeout=DEADLINE)
        self.connection.putrequest("POST", "/mcp")
        for name, value in session.headers().items():
            self.connection.putheader(name, value)
        self.connection.putheader("Authorization", "Bearer " + session.token.text)
        self.connection.putheader("Content-Type", "application/json")
        self.connection.putheader("Content-Length", str(len(self.body)))
        self.connection.endheaders()
        self.connection.send(self.body[:1])

    def finish(self):
        began = time.time()
        self.connection.send(self.body[1:])
        response = self.connection.getresponse()
        text = response.read().decode("utf-8")
        self.connection.close()
        if TOKEN.search(text):
            leaked.append("a held call")
        return Answer(response.status, {k.lower(): v for k, v in response.getheaders()},
                      text, began, time.time())
