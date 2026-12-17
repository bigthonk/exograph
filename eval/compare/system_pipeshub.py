"""PipesHub (pipeshubai/pipeshub-ai, self-hosted in Docker) as a system under test.

PipesHub's MCP server is built into the app and spoken over Streamable HTTP at <url>/mcp
(the pipeshub-ai/mcp-server repository is client setup for that endpoint, not a separate
process). The agent gets the tools that endpoint lists for the user it acts for, authenticated
with that user's own token, passed through unchanged except that tools which write, upload,
delete or change data are hidden. `pipeshub_chat` (PipesHub's own assistant) is kept.

Settings (run dir settings.json):
  pipeshub_url          e.g. http://127.0.0.1:13000
  pipeshub_tokens       {"alice": "<path to token file>", ...}
  pipeshub_call_log     optional JSONL file: one line per tool call (user, tool, seconds),
                        so chat calls can be matched to PipesHub's own LLM usage afterwards
"""
import json, os, time, urllib.request, urllib.error

SYSTEM_NAME = "pipeshub"

# Read-only tools are kept; anything else is hidden unless listed here.
KEEP_ANYWAY = ("pipeshub_chat",)
WRITE_WORDS = ("upload", "create", "delete", "remove", "update", "write", "rename", "move", "reindex", "sync")


class PipesHub:
    def __init__(self, user, cfg):
        self.user = user
        self.url = cfg["pipeshub_url"].rstrip("/") + "/mcp"
        self.token = open(cfg["pipeshub_tokens"][user]).read().strip()
        self.log = cfg.get("pipeshub_call_log")
        self.sid = None
        self.n = 0
        self.hidden = []
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "exograph-eval", "version": "0.1"}})
        self._rq("notifications/initialized", notify=True)

    def _rq(self, method, params=None, notify=False, timeout=600):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self.n += 1
            body["id"] = self.n
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": "Bearer " + self.token}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            r = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %d: %s" % (e.code, e.read().decode(errors="replace")[:500]))
        self.sid = r.headers.get("Mcp-Session-Id") or self.sid
        raw = r.read().decode(errors="replace")
        if notify or not raw.strip():
            return None
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        found = None
        for line in raw.splitlines():  # an SSE stream: the last JSON-RPC message with our id
            if line.startswith("data:"):
                try:
                    m = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if m.get("id") == body.get("id"):
                    found = m
        if found is None:
            raise RuntimeError("no response in the event stream")
        return found

    @staticmethod
    def _writes(t):
        if t["name"] in KEEP_ANYWAY:
            return False
        a = t.get("annotations") or {}
        if a.get("readOnlyHint") is not True or a.get("destructiveHint") is True:
            return True
        return any(w in t["name"].lower() for w in WRITE_WORDS)

    def tools(self):
        out, cursor = [], None
        while True:
            f = self._rq("tools/list", {"cursor": cursor} if cursor else {})
            res = f.get("result") or {}
            for t in res.get("tools", []):
                if self._writes(t):
                    self.hidden.append(t["name"])
                    continue
                out.append({"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]})
            cursor = res.get("nextCursor")
            if not cursor:
                return out

    def call(self, name, args):
        if name in self.hidden:
            raise ValueError("no such tool")
        t0 = time.time()
        f = self._rq("tools/call", {"name": name, "arguments": args})
        if self.log:
            with open(self.log, "a") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "user": self.user,
                                     "tool": name, "seconds": round(time.time() - t0, 2)}) + "\n")
        if "result" not in f:
            raise RuntimeError(json.dumps(f.get("error")))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []) if c.get("type") == "text")
        if f["result"].get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        if self.sid:  # end the MCP session; failures here do not matter
            try:
                h = {"Authorization": "Bearer " + self.token, "Mcp-Session-Id": self.sid}
                urllib.request.urlopen(urllib.request.Request(self.url, headers=h, method="DELETE"), timeout=10)
            except Exception:
                pass


SYSTEM_CLASS = PipesHub
