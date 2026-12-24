"""Read-only Zep Cloud v4 Context Graph search for set 2. See seed_zep.py.

Each vault has a separate shared graph. The application selects graphs using
reach.py, including delegation. No cloud user, chat thread or personal memory.
"""
import hmac
import http.client
import json
import os
from pathlib import Path
from uuid import UUID

from reach import reach

SYSTEM_NAME = "zep"
CORPUS = Path(__file__).with_name("sets") / "set2-org.json"
SEARCHES = {
    "search_episodes": ("episodes", "Search original notes with their writers and dates.",
                        ("content", "source_description", "reference_time")),
    "search_facts": ("edges", "Search extracted facts with their validity dates.",
                     ("fact", "valid_at", "invalid_at", "expired_at")),
}


class TaskFailed(RuntimeError):
    """A failed or expired indexing or deletion task cannot be polled further."""


class Cloud:
    """Fixed destination. Never follow redirects or return service errors to the model."""

    def __init__(self, run_dir):
        if os.environ.get("EVAL_ZEP_APPROVED") != "1":
            raise RuntimeError("Zep disabled: EVAL_ZEP_APPROVED=1 requires written benchmark "
                               "consent and spend approval (see zep-eligibility.md)")
        self.key = os.environ.get("EVAL_ZEP_API_KEY", "").strip()
        if not self.key:
            raise RuntimeError("set EVAL_ZEP_API_KEY for a disposable Zep project")
        self.path = Path(run_dir) / "zep-state.json"

    def request(self, method, path, body=None):
        conn = http.client.HTTPSConnection("api.getzep.com", timeout=90)
        try:
            headers = {"Authorization": "Api-Key " + self.key, "Content-Type": "application/json"}
            data = None if body is None else json.dumps(body).encode()
            conn.request(method, "/api/v4/" + path, data, headers)
            response = conn.getresponse()
            if method == "DELETE" and response.status == 404:
                # An earlier reset may have lost the reply to this deletion.
                return None
            if path.startswith("tasks/") and response.status == 404:
                raise TaskFailed("Zep task no longer available")
            if not 200 <= response.status < 300:
                raise RuntimeError("Zep HTTP %d" % response.status)
            return json.loads(response.read())
        except (OSError, http.client.HTTPException, ValueError):
            raise RuntimeError("Zep connection or response error") from None
        finally:
            conn.close()

    def signature(self, state):
        # Reject edited graph mappings and use of another project's credentials.
        data = json.dumps(state, sort_keys=True).encode()
        return hmac.digest(self.key.encode(), data, "sha256").hex()

    def load(self):
        if not self.path.is_file():
            raise RuntimeError("no Zep state: run seed_zep.py first")
        record = json.loads(self.path.read_text())
        state = record["state"]
        if not hmac.compare_digest(record["signature"], self.signature(state)):
            raise RuntimeError("Zep state changed or wrong project key")
        return state


class Zep:
    def __init__(self, user, cfg):
        self.cloud = Cloud(cfg["run_dir"])
        state = self.cloud.load()
        if state["status"] != "ready":
            raise RuntimeError("Zep seed incomplete or reset: need a ready run")
        org = json.loads(CORPUS.read_text())["org"]
        chain = [cfg["acting_for"], user] if cfg.get("acting_for") else [user]
        self.graphs = {v: str(UUID(state["graphs"][v])) for v in reach(org, chain)}

    def tools(self):
        return [{"name": name, "description": description,
                 "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                                  "required": ["query"], "additionalProperties": False}}
                for name, (_, description, _) in SEARCHES.items()]

    def call(self, name, args):
        if name not in SEARCHES or set(args) != {"query"}:
            raise ValueError("expected a read-only search with only query")
        query = args["query"]
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be nonempty text")
        resource, _, fields = SEARCHES[name]
        hits = []
        for vault, graph in self.graphs.items():
            path = "graphs/%s/search/%s?page_size=5" % (graph, resource)
            page = self.cloud.request("POST", path, {"query": query})
            for item in (page.get("items") or [])[:5]:
                if item.get("graph_uuid", graph) != graph:
                    raise RuntimeError("Zep returned a result from another graph")
                if not item.get(fields[0]):
                    raise RuntimeError("Zep hit missing %s" % fields[0])
                hits.append({"vault": vault, **{k: item[k] for k in fields if k in item}})
        return json.dumps(hits)

    def close(self):
        self.graphs.clear()


SYSTEM_CLASS = Zep
