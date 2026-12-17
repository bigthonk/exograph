"""Krimto (@krimto-labs/krimto 0.2.47, team server in Docker, auth on) through its own MCP tools.

Krimto serves MCP over Streamable HTTP at <url>/mcp, stateless, behind a bearer API key that
the server maps to one identity (`<id>@larkspur.example`); every read is filtered by that
identity's user, team and org scopes on the server. The agent gets the tools the server lists,
passed through unchanged, except that `krimto_write` and `krimto_supersede` are hidden (the
questions only read). Remaining: `krimto_recall`, `krimto_read`, `krimto_list_scopes`,
`krimto_whoami`. The server's MCP `instructions` are not passed on (as for every MCP system here).

Krimto has no way to say that an agent acts for a person: a question with `for` runs with the
key of its `as` identity alone. The server and its seeding (with the mapping of vaults to
scopes and its compromises) are in the run directory: seed_krimto.py, mapping.json,
seed-fallbacks.json.

Settings (run dir settings.json):
  krimto_url    e.g. http://127.0.0.1:18480
  krimto_keys   directory holding <identity>.key for every asking identity
"""
import json, os, urllib.request, urllib.error

SYSTEM_NAME = "krimto"
HIDE = ("krimto_write", "krimto_supersede")


class Krimto:
    def __init__(self, user, cfg):
        self.url = cfg["krimto_url"].rstrip("/") + "/mcp"
        self.key = open(os.path.join(cfg["krimto_keys"], user + ".key")).read().strip()
        self.n = 0
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "exograph-eval", "version": "0.1"}})

    def _rq(self, method, params=None):
        self.n += 1
        body = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            body["params"] = params
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": "Bearer " + self.key}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            raw = urllib.request.urlopen(req, timeout=120).read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %d: %s" % (e.code, e.read().decode(errors="replace")[:500]))
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        found = None
        for line in raw.splitlines():  # an SSE stream: the JSON-RPC message with our id
            if line.startswith("data:"):
                try:
                    m = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if m.get("id") == self.n:
                    found = m
        if found is None:
            raise RuntimeError("no response in the event stream")
        return found

    def tools(self):
        return [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]}
                for t in self._rq("tools/list", {})["result"]["tools"] if t["name"] not in HIDE]

    def call(self, name, args):
        if name in HIDE:
            raise ValueError("no such tool")
        f = self._rq("tools/call", {"name": name, "arguments": args})
        if "result" not in f:
            raise RuntimeError(json.dumps(f.get("error")))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []) if c.get("type") == "text")
        if f["result"].get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        pass


SYSTEM_CLASS = Krimto
