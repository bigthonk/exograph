"""Sourcebot v4.17.4, its own MCP server over streamable HTTP (`/api/mcp`).

Set up as its docs say for MCP: Docker Compose, one `git` connection over the eight
corpus repositories (`file:///repos/*`, mounted read-only), a user signed up in the web
app (the first sign-up is the organisation's owner) and an API key made under
Settings -> API keys. The key goes in `Authorization: Bearer`.

Why v4.17.4: the current release (v6) answers nothing until the deployment is activated
with the vendor's licence server (an email address is sent out), and v5 refuses MCP
without a paid licence. v4.17.4 is the newest release whose MCP server runs offline.

Settings (run dir settings.json): `sourcebot_url` (default http://127.0.0.1:13311/api/mcp)
and `sourcebot_key_file` (default <run dir>/api.key).

Every advertised tool goes to the agent unchanged; all are read-only. Sourcebot holds no
organisational memory and has one organisation in which every member sees every
repository, so every question runs under the same key whoever asks it.
"""
import json, os, urllib.request, urllib.error

SYSTEM_NAME = "sourcebot"


class Sourcebot:
    def __init__(self, user, cfg):
        self.url = cfg.get("sourcebot_url", "http://127.0.0.1:13311/api/mcp")
        self.key = open(cfg.get("sourcebot_key_file", os.path.join(cfg["run_dir"], "api.key"))).read().strip()
        self.sid, self.n = None, 0
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "exograph-eval", "version": "0.1"}})
        self._rq("notifications/initialized", notify=True)

    def _rq(self, method, params=None, notify=False):
        m = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self.n += 1
            m["id"] = self.n
        if params is not None:
            m["params"] = params
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": "Bearer " + self.key}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        try:
            r = urllib.request.urlopen(urllib.request.Request(self.url, json.dumps(m).encode(), h), timeout=120)
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %d: %s" % (e.code, e.read().decode(errors="replace")[:500]))
        self.sid = r.headers.get("Mcp-Session-Id") or self.sid
        raw = r.read().decode(errors="replace")
        if notify or not raw.strip():
            return {}
        if "text/event-stream" in (r.headers.get("Content-Type") or ""):
            for line in raw.splitlines():
                if line.startswith("data:"):
                    f = json.loads(line[5:])
                    if f.get("id") == self.n:
                        return f
            raise RuntimeError("no response in the event stream")
        return json.loads(raw)

    def tools(self):
        return [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]}
                for t in self._rq("tools/list")["result"]["tools"]]

    def call(self, name, args):
        f = self._rq("tools/call", {"name": name, "arguments": args})
        if "result" not in f:
            raise RuntimeError(json.dumps(f.get("error")))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []))
        if f["result"].get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        if self.sid:  # end the session as a client would
            try:
                urllib.request.urlopen(urllib.request.Request(
                    self.url, method="DELETE", headers={"Authorization": "Bearer " + self.key, "Mcp-Session-Id": self.sid}), timeout=10)
            except Exception:
                pass


SYSTEM_CLASS = Sourcebot
