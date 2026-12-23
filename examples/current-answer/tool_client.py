"""Ways to call Exograph's tools: a live server, or responses recorded from one.

Each has `call(tool, args) -> (ok, body)`, where `body` is the tool's `structuredContent`
and `ok` is false for an error answer. Python standard library only.
"""

import contextlib
import json
import subprocess

READ_ONLY = ("search", "read", "links")


class Session:
    """One MCP session with `exograph serve`, over stdio, limited to the reading tools."""

    def __init__(self, binary, root, who):
        self.proc = subprocess.Popen(
            [binary, "serve", "--root", root] + list(who),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.last_id = 0
        try:
            self._request("initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "current-answer-example", "version": "1"}})
            self._send({"method": "notifications/initialized"})
        except BaseException:   # then nobody has the session, to close it
            self.close()
            raise

    def _send(self, message):
        try:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.proc.stdin.flush()
        except BrokenPipeError:   # it ended before it read this
            raise self._ended() from None

    def _ended(self):
        self._hang_up()
        return RuntimeError("exograph serve ended (exit code %s)" % self.proc.wait())

    def _request(self, method, params):
        self.last_id += 1
        self._send({"id": self.last_id, "method": method, "params": params})
        for line in self.proc.stdout:
            answer = json.loads(line)
            if answer.get("id") == self.last_id and "method" not in answer:
                if "error" in answer:
                    raise RuntimeError("%s: %s" % (method, answer["error"]))
                return answer["result"]
        raise self._ended()

    def call(self, tool, args):
        if tool not in READ_ONLY:
            raise ValueError("%s is not one of %s" % (tool, ", ".join(READ_ONLY)))
        result = self._request("tools/call", {"name": tool, "arguments": args})
        return not result.get("isError", False), result["structuredContent"]

    def _hang_up(self):
        with contextlib.suppress(BrokenPipeError):   # what was not sent yet
            self.proc.stdin.close()

    def close(self):
        self._hang_up()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _key(tool, args):
    return tool + " " + json.dumps(args, sort_keys=True)


class Recorder:
    """Passes calls to another client and keeps each response once."""

    def __init__(self, client):
        self.client = client
        self.responses = {}

    def call(self, tool, args):
        ok, body = self.client.call(tool, args)
        row = {"tool": tool, "args": args, "ok": ok, "body": body}
        if self.responses.setdefault(_key(tool, args), row) != row:
            raise RuntimeError("two different responses to %s" % _key(tool, args))
        return ok, body

    def save(self, path):
        rows = [json.dumps(self.responses[k], sort_keys=True) for k in sorted(self.responses)]
        with open(path, "w", encoding="utf-8") as f:
            f.write("[\n" + ",\n".join(rows) + "\n]\n")


class Replay:
    """Answers from recorded responses. A call that was not recorded is an error."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            self.responses = {_key(r["tool"], r["args"]): r for r in json.load(f)}

    def call(self, tool, args):
        row = self.responses.get(_key(tool, args))
        if row is None:
            raise LookupError("no recorded response for %s" % _key(tool, args))
        return row["ok"], json.loads(json.dumps(row["body"]))
