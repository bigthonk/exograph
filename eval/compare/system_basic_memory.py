"""Basic Memory 1.0.0 (Markdown notes plus a SQLite index, MCP over stdio, no model key),
through its own MCP tools, in Docker.

Locally Basic Memory has no users and no access control: a project is a named folder, and
whoever starts the server decides which folders it lists. So access is given the way a
deployment would give it: each asker gets a server whose home lists only the projects its
chain may read (eval/compare/reach.py, the same rule Exograph enforces), with only those
folders mounted, read-only. A chain that reaches nothing gets a server with no project.
Each question starts a fresh `basic-memory mcp` container (`--network none`) on the
pre-built home for its reach (seed_basic_memory.py); there is no notion of an agent acting
for a person beyond that choice of folders.

The agent gets the tools the server lists, passed through unchanged, except the ones that
change notes (`bm_write`, `bm_edit`, `bm_move`, `bm_delete`): the questions only read, and
the folders are mounted read-only anyway. The server's MCP `instructions` are not passed on
(as for every MCP system here). Basic Memory does not index code, and no repository is
mounted: the code and history questions get no corpus, by design.

Settings (run dir settings.json, all optional):
  bm_image   default stage5-basic-memory:1.0.0
The run dir holds org.json, bm-homes.json, homes/ and vaults/ from seed_basic_memory.py.
"""
import json, os, subprocess
from systems import McpStdio
import reach
from seed_basic_memory import IMAGE, chain_of, docker_argv, project_of, reach_key

SYSTEM_NAME = "basic-memory"


class BasicMemory(McpStdio):
    HIDE = ("bm_write", "bm_edit", "bm_move", "bm_delete")

    def __init__(self, user, cfg):
        run_dir = cfg["run_dir"]
        org = json.load(open(os.path.join(run_dir, "org.json")))["org"]
        chain = chain_of({"as": user, "for": cfg.get("acting_for")})
        projects = sorted(project_of(v) for v in reach.reach(org, chain))
        key = reach_key(projects)
        homes = json.load(open(os.path.join(run_dir, "bm-homes.json")))
        assert homes.get(key) == projects, "no home built for %s; run seed_basic_memory.py --homes-only" % chain
        self.name = "stage5-basic-memory-q-%d" % os.getpid()
        McpStdio.__init__(self, docker_argv(run_dir, self.name, key, projects, cfg.get("bm_image", IMAGE)))

    def call(self, name, args):
        if name in self.HIDE:
            raise ValueError("no such tool")
        return McpStdio.call(self, name, args)

    def close(self):
        McpStdio.close(self)
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)


SYSTEM_CLASS = BasicMemory
