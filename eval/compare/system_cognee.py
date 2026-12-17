"""Cognee (cognee/cognee:1.6.11 API server, access control on) through its own MCP server.

For each question, `cognee-mcp` (image cognee/cognee-mcp:main-f63e43e, version 0.5.10) is
started over stdio in API mode, inside the API container's network namespace,
authenticated with the asking user's API key. Its advertised tools (default tool mode) go
to the agent unchanged, except:

- `remember` and `forget` are hidden, and `call_tool` refuses them too (the questions only
  read).
- Every `recall` gets a fresh `session_id`, replacing any the agent gave. Cognee's recall is
  stateful per session (earlier questions and answers are fed into later ones), so without
  this answers would leak between questions. It is also the only way a user other than the
  owner reaches a shared dataset over MCP: without a session id the MCP client fills in
  dataset *names*, and the server resolves names only among datasets the caller owns, so
  bob's recall of alice's shared dataset is a 404. With a session id and no datasets, the
  server searches every dataset the caller may read. `code_search` has no session id and
  stays a 404 for anyone but the owner of the code dataset.

Settings (run dir settings.json): cognee_keys (keys.json with each user's key),
cognee_api_container, cognee_mcp_image.
"""
import json, os, subprocess, uuid
from systems import McpStdio

SYSTEM_NAME = "cognee"


class Cognee(McpStdio):
    HIDE = ("remember", "forget")

    def __init__(self, user, cfg):
        key = json.load(open(cfg["cognee_keys"]))[user]["key"]
        self.name = "stage3-cognee-mcp-%s-%s" % (user, uuid.uuid4().hex[:8])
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

    def _rq(self, method, params=None):
        # As McpStdio._rq, but skips the non-JSON banner the image's entrypoint prints on stdout.
        self.n += 1
        m = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            m["params"] = params
        self.p.stdin.write((json.dumps(m) + "\n").encode()); self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("the server closed its output")
            try:
                f = json.loads(line)
            except ValueError:
                continue
            if isinstance(f, dict) and f.get("id") == self.n:
                return f

    def _session(self, args):
        return dict(args, session_id="stage3-%s-%s" % (self.user, uuid.uuid4().hex))

    def call(self, name, args):
        if name in self.HIDE:
            raise ValueError("no such tool")
        if name == "recall":
            args = self._session(args)
        if name == "call_tool":
            target = (args or {}).get("name")
            if target in self.HIDE:
                raise ValueError("no such tool")
            if target == "recall":
                args = dict(args, arguments=self._session(args.get("arguments") or {}))
        return McpStdio.call(self, name, args)

    def close(self):
        McpStdio.close(self)
        subprocess.run(["docker", "rm", "-f", self.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


SYSTEM_CLASS = Cognee
