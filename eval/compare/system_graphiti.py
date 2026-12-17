"""Graphiti (graphiti-core 0.32.1, reference MCP server 1.1.5 from its mcp_server/) on set 2,
through the server's own MCP tools over Streamable HTTP.

Graphiti is a temporal knowledge graph: every written episode is read by an LLM (here Claude
Haiku through Graphiti's AnthropicClient, its default Anthropic model) that extracts entities and
fact edges with valid_at/invalid_at times and invalidates contradicted facts. Embeddings come from
a keyless local Ollama (nomic-embed-text) through Graphiti's OpenAI-compatible embedder; the
database is FalkorDB, one graph per group_id. Seeding (seed_graphiti.py) wrote each of set 2's
529 events as one episode with its date as reference_time, its writer and chain in
source_description, and its vault as group_id (org, team-<t>, person-<p>, agent-<a>).

Graphiti has no users, no authentication and no access control: any caller can name any
group_id. Its documented model is that the application picks the group_ids for a caller. This
adapter plays that application: it removes `group_ids`/`group_id` from the tool schemas and sends
the groups the asking identity (`as`) may read (org; its teams; its own person group; the agent
groups of agents it is, or owns as a person or through an owning team; the same mapping as
Krimto's). A question with `for` runs as `as` alone (Graphiti has no acting-for). The write and
delete tools (add_memory, add_triplet, delete_entity_edge, delete_episode, clear_graph,
build_communities, summarize_saga) are hidden. The server's MCP instructions are not passed on (as
for every MCP system here).

Settings (run dir settings.json):
  graphiti_url   e.g. http://127.0.0.1:18890/mcp
  graphiti_org   path of org.json (identities, teams, agent owners) for the group mapping
"""
import copy, json, urllib.request, urllib.error

SYSTEM_NAME = "graphiti"
HIDE = ("add_memory", "add_triplet", "delete_entity_edge", "delete_episode", "clear_graph",
        "build_communities", "summarize_saga")
MULTI = ("search_nodes", "search_memory_facts", "get_episodes")  # take group_ids (a list)
SINGLE = ("get_entity_edge", "get_episode_entities")             # take one group_id


def group_of(vault):
    """Set 2 vault -> Graphiti group_id (only [A-Za-z0-9_-] is allowed)."""
    return vault.replace("/", "-")


def readable_groups(user, org):
    people, agents = org["people"], org["agents"]
    me = people.get(user) or agents.get(user) or {}
    groups = ["org"] + ["team-" + t for t in me.get("teams", [])]
    if user in people:
        groups.append("person-" + user)
    for a, d in sorted(agents.items()):
        kind, owner = d["owner"].split(":", 1)
        if a == user or (user in people and ((kind == "person" and owner == user) or
                                             (kind == "team" and owner in people[user].get("teams", [])))):
            groups.append("agent-" + a)
    return groups


class McpHttp:
    """Minimal MCP Streamable HTTP client (session id kept from initialize)."""

    def __init__(self, url, timeout=180):
        self.url, self.timeout, self.sid, self.n = url, timeout, None, 0
        self.rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "exograph-eval", "version": "0.1"}})
        self.rq("notifications/initialized", notify=True)

    def rq(self, method, params=None, notify=False):
        body = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self.n += 1
            body["id"] = self.n
        if params is not None:
            body["params"] = params
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            r = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %d: %s" % (e.code, e.read().decode(errors="replace")[:500]))
        self.sid = r.headers.get("Mcp-Session-Id") or self.sid
        raw = r.read().decode(errors="replace")
        if notify or not raw.strip():
            return {}
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        for line in raw.splitlines():
            if line.startswith("data:"):
                try:
                    m = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if m.get("id") == self.n:
                    return m
        raise RuntimeError("no response in the event stream")

    def call(self, name, args):
        f = self.rq("tools/call", {"name": name, "arguments": args})
        if "result" not in f:
            raise RuntimeError(json.dumps(f.get("error")))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []) if c.get("type") == "text")
        if f["result"].get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        if self.sid:
            try:
                req = urllib.request.Request(self.url, headers={"Mcp-Session-Id": self.sid}, method="DELETE")
                urllib.request.urlopen(req, timeout=10).read()
            except Exception:
                pass


def _empty(text):
    """An error, or a provenance lookup that found nothing (try the next group)."""
    try:
        d = json.loads(text)
    except ValueError:
        return False
    if not isinstance(d, dict):
        return False
    return "error" in d or (d.get("nodes") == [] and d.get("edges") == [])


class Graphiti:
    def __init__(self, user, cfg):
        org = json.load(open(cfg["graphiti_org"]))
        self.groups = readable_groups(user, org.get("org", org))
        self.mcp = McpHttp(cfg["graphiti_url"])

    def tools(self):
        out = []
        for t in self.mcp.rq("tools/list", {})["result"]["tools"]:
            if t["name"] in HIDE:
                continue
            schema = copy.deepcopy(t.get("inputSchema") or {"type": "object", "properties": {}})
            for p in ("group_ids", "group_id"):
                schema.get("properties", {}).pop(p, None)
                if p in schema.get("required", []):
                    schema["required"].remove(p)
            out.append({"name": t["name"], "description": t.get("description", ""), "input_schema": schema})
        return out

    def call(self, name, args):
        if name in HIDE:
            raise ValueError("no such tool")
        args = {k: v for k, v in (args or {}).items() if k not in ("group_ids", "group_id")}
        if name in MULTI:
            return self.mcp.call(name, dict(args, group_ids=self.groups))
        if name in SINGLE:  # one group per call: try each readable group in turn
            text = ""
            for g in self.groups:
                text = self.mcp.call(name, dict(args, group_id=g))
                if not _empty(text):
                    return text
            return text
        return self.mcp.call(name, args)

    def close(self):
        self.mcp.close()


SYSTEM_CLASS = Graphiti
