"""One read-only MCP session with `exograph serve` over stdio. Python standard library only."""

import json
import subprocess
import tempfile
import threading

READ_ONLY = ("search", "read", "links", "history", "status")


class Unavailable(Exception):
    """The server did not start, ended early or took too long."""


class ToolError(Exception):
    def __init__(self, tool, error):
        super().__init__("%s: %s" % (tool, error["message"]))
        self.code = error["code"]


class Session:
    """`calls` and `received` count the tool calls and the bytes of their answers. What the
    server says on standard error is told only when it fails, and not at all if `quiet`."""

    def __init__(self, binary, root, caller, quiet=False, seconds=60):
        self.calls = self.received = self.last_id = 0
        self.log = None if quiet else tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(
                [str(binary), "serve", "--root", str(root), *caller], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self.log or subprocess.DEVNULL)
        except OSError as error:
            raise Unavailable("cannot start %s" % binary) from error
        self.timer = threading.Timer(seconds, self.proc.kill)
        self.timer.daemon = True
        self.timer.start()
        try:
            self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "project-brief", "version": "1"}})
            self.send({"method": "notifications/initialized"})
        except BaseException:   # nobody else holds the session to close it
            self.close()
            raise

    def send(self, message):
        try:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.proc.stdin.flush()
        except OSError as error:
            raise self.failed("the server ended") from error

    def failed(self, reason):
        if self.log:
            self.proc.kill()
            self.proc.wait()
            self.log.seek(0)
            reason += ". It said: " + self.log.read()[-2000:].decode("utf-8", "replace").strip()
        return Unavailable(reason)

    def request(self, method, params):
        self.last_id += 1
        self.send({"id": self.last_id, "method": method, "params": params})
        for line in self.proc.stdout:
            answer = json.loads(line)
            if answer.get("id") == self.last_id and "method" not in answer:
                if "error" in answer:
                    raise self.failed("the server refused %s" % method)
                return answer["result"]
        raise self.failed("the server ended before it answered")

    def call(self, tool, **args):
        if tool not in READ_ONLY:
            raise ValueError("%s is not a reading tool" % tool)
        result = self.request("tools/call", {"name": tool, "arguments": args})
        body = result["structuredContent"]
        self.calls += 1
        self.received += len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
        if result.get("isError"):
            raise ToolError(tool, body["error"])
        return body

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.timer.cancel()
        self.proc.stdout.close()
        if self.log:
            self.log.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
