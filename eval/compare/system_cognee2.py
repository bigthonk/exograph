"""Cognee on comparison set 2 (cognee/cognee:1.6.11 API server, access control on, one
tenant, a role per team, a dataset per vault), through its own MCP server.

As system_cognee.py (set 1): for each question `cognee-mcp` (image
cognee/cognee-mcp:main-f63e43e) is started over stdio in API mode, inside the API
container's network namespace, authenticated with the asking identity's API key
(`as`). Its advertised tools go to the agent unchanged, except:

- `remember` and `forget` are hidden, and `call_tool` refuses them too.
- Every `recall` gets a fresh `session_id`, replacing any the agent gave (recall is
  stateful per session; and without a session id the MCP client fills in dataset names,
  which the server resolves only among datasets the caller owns).
- New for set 2: `code_search` is sent as the `recall` it is defined as in the MCP server
  (search_type CODE, scope code, code_query {operation, ...arguments}) with a fresh
  session id. In set 1 the asker of every code question owned the code dataset; here the
  code dataset belongs to an admin user that never asks, so without this every
  code_search would be a 404 for everyone.

Cognee has no way to act for someone: a question with `for` is asked with the `as`
identity's key alone (cfg["acting_for"] is ignored).

Settings (run dir settings.json): cognee_keys (keys.json with each identity's key),
cognee_api_container, cognee_mcp_image.
"""
import json, os, subprocess, uuid
from systems import McpStdio
from system_cognee import Cognee

SYSTEM_NAME = "cognee2"


class Cognee2(Cognee):
    def __init__(self, user, cfg):
        key = json.load(open(cfg["cognee_keys"]))[user]["key"]
        self.name = "stage5-cognee-mcp-%s-%s" % (user, uuid.uuid4().hex[:8])
        self.user = user
        argv = ["docker", "run", "-i", "--rm", "--name", self.name,
                "--network", "container:" + cfg["cognee_api_container"],
                "-e", "COGNEE_API_KEY", "-e", "TELEMETRY_DISABLED=1", "-e", "HF_HUB_DISABLE_TELEMETRY=1",
                "-e", "DO_NOT_TRACK=1", "-e", "ENV=local",
                cfg["cognee_mcp_image"], "--no-migration", "--api-url", "http://localhost:8000",
                "--api-auth-scheme", "x-api-key"]
        env = dict(os.environ, COGNEE_API_KEY=key)  # by environment, so it is not on a command line
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.n = 0
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "exograph-eval", "version": "0.1"}})
        self.p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'); self.p.stdin.flush()

    def _session(self, args):
        return dict(args, session_id="stage5-%s-%s" % (self.user, uuid.uuid4().hex))

    @staticmethod
    def _code_as_recall(args):
        a = dict(args or {})
        arguments = a.get("arguments") or {}
        if "operation" in arguments:
            raise ValueError('Select the operation with the "operation" parameter, not in arguments.')
        out = {"query": a.get("query", ""), "search_type": "CODE", "scope": "code",
               "code_query": dict({"operation": a.get("operation")}, **arguments)}
        if a.get("datasets"):
            out["datasets"] = a["datasets"]
        if a.get("top_k") is not None:
            out["top_k"] = a["top_k"]
        return out

    def call(self, name, args):
        if name == "code_search":
            return Cognee.call(self, "recall", self._code_as_recall(args))
        if name == "call_tool" and (args or {}).get("name") == "code_search":
            args = dict(args, name="recall", arguments=self._code_as_recall(args.get("arguments")))
        return Cognee.call(self, name, args)


SYSTEM_CLASS = Cognee2
