"""mcp-memory-service (13.2.1, sqlite-vec, local ONNX embeddings; HTTP server in Docker, OAuth on)
through its own MCP tools.

The server speaks MCP JSON-RPC at <url>/mcp. Each asking identity is an OAuth client registered
by the seeder (seed2_mms.py) through gated dynamic registration; the adapter exchanges its
client_id and secret for a client_credentials token per question. The token's scope is
`read:<store>` for each store (one per vault) the identity reaches on its own, and the server
enforces it: a call that names another store, `store: "all"` or no store at all is refused.

The agent gets the four tools a per-store grant can use (the server refuses every other tool
without the global `read` scope): `memory_search`, `memory_list`, `memory_explore`,
`memory_detail`, with names, descriptions and schemas as the server lists them. One thing is
added: the description of the `store` parameter of each tool ends with the scope string the
token endpoint returned (e.g. "read:org read:team-data"), since no tool tells a caller which
stores it holds. The server's MCP `instructions` are not passed on (as for every MCP system).

The tool has no notion of acting for someone: a question with `for` runs with the credential of
its `as` identity alone. No X-Agent-ID header is sent: on /mcp the server turns that header into
an implicit filter to the caller's own writes, which would hide every other writer's memories.

Settings (run dir settings.json):
  mms_url    e.g. http://127.0.0.1:18490
  mms_creds  directory holding <identity>.json (client_id, client_secret, scope)
"""
import json, os, urllib.parse, urllib.request, urllib.error

SYSTEM_NAME = "mms"
KEEP = ("memory_search", "memory_list", "memory_explore", "memory_detail")


class Mms:
    def __init__(self, user, cfg):
        self.url = cfg["mms_url"].rstrip("/")
        self.user = user
        c = json.load(open(os.path.join(cfg["mms_creds"], user + ".json")))
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": c["client_id"],
                                       "client_secret": c["client_secret"]}).encode()
        req = urllib.request.Request(self.url + "/oauth/token", data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        t = json.loads(urllib.request.urlopen(req, timeout=60).read())
        self.token, self.scope = t["access_token"], t.get("scope", "")
        self.n = 0

    def _rq(self, method, params=None):
        self.n += 1
        body = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            body["params"] = params
        h = {"Content-Type": "application/json", "Accept": "application/json",
             "Authorization": "Bearer " + self.token}
        req = urllib.request.Request(self.url + "/mcp", data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            raw = urllib.request.urlopen(req, timeout=300).read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")  # a refused scope comes back as 403 with a JSON-RPC error
        return json.loads(raw)

    def tools(self):
        out = []
        for t in self._rq("tools/list", {})["result"]["tools"]:
            if t["name"] not in KEEP:
                continue
            schema = json.loads(json.dumps(t["inputSchema"]))
            st = schema.get("properties", {}).get("store")
            if st is not None:
                st["description"] = st.get("description", "") + \
                    " Your credential's scope (from the token endpoint): %s" % self.scope
            out.append({"name": t["name"], "description": t.get("description", ""), "input_schema": schema})
        return out

    def call(self, name, args):
        if name not in KEEP:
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


SYSTEM_CLASS = Mms
