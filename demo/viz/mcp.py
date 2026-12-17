"""A minimal stdio MCP client for one `exograph serve` child.

    c = Client([exograph, "serve", "--root", R, "--as", "person:dario"])
    c.call("status", {})          # structuredContent, or raises ToolError / ChildError
    c.close()

Python standard library only, 3.9 or later.
"""
import collections
import json
import os
import queue
import subprocess
import threading
import time

PROTOCOL = "2025-06-18"
# check.py sets this to record every tools/call this process makes, so that the arguments
# the viz really sends are checked against docs/contract/tools-v2.json.
ARGLOG = os.environ.get("EXOGRAPH_VIZ_ARGLOG")
_arglog_lock = threading.Lock()


class ChildError(Exception):
    """The child could not start, died, or did not answer in time."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


class ToolError(Exception):
    """A tool answered with an error result (structuredContent.error)."""

    def __init__(self, body):
        err = (body or {}).get("error") or {}
        super().__init__("%s: %s" % (err.get("code"), err.get("message")))
        self.code, self.message, self.body = err.get("code"), err.get("message"), body


class Client:
    def __init__(self, argv, timeout=10.0, name="exograph-viz"):
        self.argv = list(argv)
        self.timeout = timeout
        self.frames = queue.Queue()
        self.stderr_tail = collections.deque(maxlen=20)
        self.next_id = 1
        self.lock = threading.Lock()
        self.server_info = None
        try:
            self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE)
        except OSError as e:
            raise ChildError("start_failed", "cannot start %s: %s" % (self.argv[0], e))
        threading.Thread(target=self._pump_out, daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()
        try:
            init = self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                                "clientInfo": {"name": name, "version": "1"}})
        except ChildError as e:
            self.kill()
            raise ChildError("start_failed", self.last_stderr() or e.message)
        if "error" in init:
            self.kill()
            raise ChildError("start_failed", json.dumps(init["error"]))
        self.server_info = (init.get("result") or {}).get("serverInfo")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _pump_out(self):
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self.frames.put(json.loads(line))
            except ValueError:
                pass
        self.frames.put(None)

    def _pump_err(self):
        for line in self.proc.stderr:
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                self.stderr_tail.append(text)

    def last_stderr(self):
        # Give the stderr pump a moment to catch the child's last words.
        for _ in range(20):
            if self.proc.poll() is not None:
                break
            time.sleep(0.01)
        time.sleep(0.02)
        return self.stderr_tail[-1] if self.stderr_tail else ""

    def alive(self):
        return self.proc.poll() is None

    def _send(self, msg):
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise ChildError("child_failed", "the exograph child is gone (%s)" % e)

    def _request(self, method, params, timeout=None):
        ident = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ChildError("timeout", "no answer from exograph within %.0f s" % (timeout or self.timeout))
            try:
                frame = self.frames.get(timeout=left)
            except queue.Empty:
                continue
            if frame is None:
                self.frames.put(None)
                raise ChildError("child_failed", "the exograph child closed its output: " + self.last_stderr())
            if isinstance(frame, dict) and frame.get("id") == ident and "method" not in frame:
                return frame

    def call_raw(self, tool, args, timeout=None):
        """The tools/call result object (structuredContent, isError, content)."""
        if ARGLOG:
            with _arglog_lock, open(ARGLOG, "a") as f:
                f.write(json.dumps({"tool": tool, "args": args or {}}) + "\n")
        with self.lock:
            frame = self._request("tools/call", {"name": tool, "arguments": args or {}}, timeout)
        if "error" in frame:
            raise ChildError("rpc_error", json.dumps(frame["error"]))
        return frame.get("result") or {}

    def call(self, tool, args=None, timeout=None):
        r = self.call_raw(tool, args, timeout)
        body = r.get("structuredContent")
        if body is None:
            try:
                body = json.loads(r["content"][0]["text"])
            except Exception:
                body = {}
        if r.get("isError") or (isinstance(body, dict) and isinstance(body.get("error"), dict)):
            raise ToolError(body)
        return body

    def kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            pass

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=3)
        except Exception:
            self.kill()
