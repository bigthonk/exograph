"""What can go wrong between a worker and the server, on purpose.

Python standard library only. A `Relay` stands where the TLS proxy of a hosted deployment
stands. It passes each request on, and does one thing wrong with the next `note_append` when
it was told to (`arm`). Its address stays the same when the server behind it is restarted.
"""

import socket
import threading
import time

GATEWAY = (b"HTTP/1.1 504 Gateway Timeout\r\nContent-Type: text/plain\r\nContent-Length: 0\r\n"
           b"Connection: close\r\n\r\n")
# name -> (whether the server gets the request, what the client gets of the answer)
FAULTS = {
    "answer lost": (True, "nothing"),
    "answer cut": (True, "half"),
    "504 after the server answered": (True, "504"),
    "answer held back": (True, "never"),
    "request lost": (False, "nothing"),
    "504 and never passed on": (False, "504"),
    "request held back": (True, "later"),
}


class Relay:
    def __init__(self, upstream):
        self.upstream = upstream        # (host, port), or None; change it after a restart
        self.silent = False             # takes every request and never answers
        self.mute = 0                   # so many reads to come get no answer, and the client gives up
        self.then = 0                   # what `mute` becomes when the armed request comes
        self.armed = None
        self.kept = []      # (request, the server's whole answer, when it was passed on), of all there were
        self.answer = b""               # what the server said to the last armed request
        self.release = threading.Event()        # ends the holding back
        self.passed = threading.Event()         # the server has answered the armed request
        self.done = threading.Event()           # the armed fault is over
        self.forwarded = threading.Event()      # a `note_append` was sent on to the server, whole
        self.received = threading.Event()       # the first write has reached this relay
        self.wait_for = None                    # optional gate to force a particular race order
        self.lock = threading.Lock()
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def arm(self, fault, then=0):
        if fault not in FAULTS:
            raise ValueError(fault)
        self.release.clear()
        self.passed.clear()
        self.done.clear()
        self.answer = b""
        self.armed, self.then = fault, then

    def close(self):
        self.release.set()
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()

    def accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def serve(self, client):
        with client:
            try:
                client.settimeout(120)
                request = whole_request(client)
                if self.silent:
                    client.recv(1)      # until the client gives up
                    return
                with self.lock:
                    mute = self.mute > 0 and b'"read"' in request
                    self.mute -= mute
                if mute:
                    self.pass_on(request, lambda _: None)
                    client.recv(1)
                    return
                fault = None
                if b'"note_append"' in request:
                    self.received.set()
                    if self.wait_for is not None and not self.wait_for.wait(30):
                        return
                    with self.lock:
                        fault, self.armed = self.armed, None
                        if fault:
                            self.mute, self.then = self.then, 0
                if fault is None:
                    self.pass_on(request, client.sendall)
                    return
                try:
                    self.spoil(FAULTS[fault], request, client)
                finally:
                    self.done.set()
            except OSError:
                pass        # one side went away

    def spoil(self, how, request, client):
        forward, given = how
        if given == "later":
            self.release.wait(120)
        answer = []
        if forward:
            self.pass_on(request, answer.append)
        self.answer = answer = b"".join(answer)
        self.passed.set()
        if given == "never":
            self.release.wait(120)
        elif given == "504":
            client.sendall(GATEWAY)
        elif given == "half":
            client.sendall(answer[:len(answer) // 2])

    def pass_on(self, request, give):
        """One request and its whole answer. The clients here ask for one per connection."""
        when = time.monotonic()
        try:
            if self.upstream is None:       # nothing is behind this proxy
                raise OSError
            server = socket.create_connection(self.upstream, timeout=120)
        except OSError:
            self.kept.append((request, GATEWAY, when))
            give(GATEWAY)
            return
        whole, client = b"", True
        with server:
            server.sendall(request)
            if b'"note_append"' in request:
                self.forwarded.set()
            while True:
                data = server.recv(65536)
                if not data:
                    break
                whole += data
                try:
                    if client:
                        give(data)
                except OSError:
                    client = False      # it went away; what the server says is kept all the same
        self.kept.append((request, whole, when))


def whole_request(client):
    data = b""
    while b"\r\n\r\n" not in data:
        data += more(client)
    head, _, body = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            length = int(value)
    while len(body) < length:
        body += more(client)
    return head + b"\r\n\r\n" + body


def more(client):
    data = client.recv(65536)
    if not data:
        raise OSError("the client went away")
    return data
