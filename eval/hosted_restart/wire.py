"""Observe POSTs and cut a single real response on its way to the smoke client."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import socket

from mcp_http import EVENTS, Endpoint, Failure, dig
from relay import whole_request


class Mismatch(Exception):
    """Only fixed diagnostic strings, never a request or response."""


def require(condition, reason):
    if not condition:
        raise Mismatch(reason)


def prime(stream):
    """Consume the portable GET's empty priming event, retaining any later bytes."""
    require(stream.status == 200 and stream.media_type() == EVENTS, "expected standing stream")
    pending = bytearray()
    while b"\n\n" not in pending:
        chunk = stream.chunk()
        require(chunk, "standing stream ended before priming")
        pending.extend(chunk)
    event, _, rest = pending.partition(b"\n\n")
    data = [line[5:].lstrip(b" ") for line in event.splitlines() if line.startswith(b"data:")]
    require(data == [b""], "unexpected priming event")
    return rest


class Wire(Endpoint):
    def __init__(self, local):
        super().__init__(local.host, local.port, local.path, local.tls)
        self.calls = []
        self.intercept = None

    def post(self, message, seconds, token=None, session=None, host=None, version=None):
        name = dig(message, "params", "name") or message["method"]
        self.calls.append((name, session))
        return super().post(message, seconds, token, session, host, version)

    def connect(self, seconds):
        if self.intercept is None:
            return super().connect(seconds)
        client, self.intercept = self.intercept, None
        return client

    def interrupt(self, client, name, args, stop=None):
        # No listening proxy or additional port. Only the next connection takes
        # the socket pair. Any retry still goes through post() and is counted.
        worker, relay = socket.socketpair()
        with worker, relay, ThreadPoolExecutor(1) as pool:
            worker.settimeout(client.seconds)
            relay.settimeout(client.seconds)
            self.intercept = worker
            task = pool.submit(self.forward_prefix, relay, name, stop)
            try:
                client.tool(name, args)
            except Failure as error:
                require(error.reason == "stream_cut", "unexpected stream failure")
            else:
                raise Mismatch("accepted incomplete stream")
            task.result()

    def forward_prefix(self, relay, name, stop):
        with relay:
            request = whole_request(relay)
            message = json.loads(request.partition(b"\r\n\r\n")[2])
            require(message["params"]["name"] == name, "wrong request intercepted")
            with super().connect(40) as upstream:
                upstream.sendall(request)
                with http.client.HTTPResponse(upstream) as response:
                    response.begin()
                    require(response.status == 200 and response.getheader("Content-Type").startswith(EVENTS),
                            "expected event stream")
                    body = response.read()
            # The test knows the server finished. The worker gets only a prefix.
            prime, separator, event = body.partition(b"\n\n")
            data, _, rest = event.partition(b"\n")
            require(separator and data.startswith(b"data: {") and rest.endswith(b"\n\n"),
                    "no complete upstream event")
            reply = json.loads(data[6:])
            require(reply["id"] == message["id"] and not reply["result"].get("isError")
                    and reply["result"]["structuredContent"], "upstream tool failed")
            relay.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                          b"Connection: close\r\n\r\n" + prime + separator)
            if stop:
                relay.sendall(data[:len(data) // 2])
                stop()  # reader still waiting for the rest when the server goes down
            else:
                # Even valid JSON is not an SSE event until the blank line.
                relay.sendall(data + b"\n")
