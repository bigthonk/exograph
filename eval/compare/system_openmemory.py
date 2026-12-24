"""OpenMemory (the self-hosted MCP server of github.com/mem0ai/mem0, openmemory/, at the last
commit that held it), through its own MCP tools over Streamable HTTP, with no model key.

Not CaviraOSS/OpenMemory (now LongMemory), and not Mem0's own server: see
docs/landscape/tools/openmemory-eligibility.md, which also says how to prepare a run.

OpenMemory has no accounts: whoever reaches the port names a user in the URL and reads that
user's memories. So access is given the way a deployment would give it: each asker gets a
server whose store holds only the vaults its chain may read (reach.py, the same rule Exograph
enforces), built beforehand by seed_openmemory.py. That makes access perfect by construction;
it says nothing about OpenMemory.

Each question gets its own server on a throwaway copy of that store, deleted when the question
ends, because reading changes OpenMemory's state (it logs every access). Before the agent sees
a tool, the copy (which leaves out the server's log) must be, byte for byte, what was seeded for that
reach, and both tools must answer from it; otherwise no model is called for it,
and run.py records the question as a `harness_error` with the reason. What the server
said, its log and this machine's paths go to standard error only, since result files get committed.

The agent gets the read tools as the server lists them, `search_memory` (the ten nearest
memories) and `list_memories` (at most a hundred), and not the ones that write: the questions
only read. The client name in the URL is the asker's. OpenMemory does not index code, and no
repository is given to it: the code and history questions get no corpus, by design.

Settings (run dir settings.json), both needed:
  om_python   a Python with the packages seed_openmemory.py names
  om_source   openmemory/api of mem0ai/mem0 at the commit seed_openmemory.py names
"""
import json, os, shutil, sys, tempfile
import reach
from seed_openmemory import (EMBEDDER, PACKAGES, SOURCE_COMMIT, OpenMemoryError, Server, ServerSaid, absolute, chain_of,
                             check_prerequisites, home_digest, org_digest, reach_key)

SYSTEM_NAME = "openmemory"


class OpenMemory:
    KEEP = ("search_memory", "list_memories")
    HIDE = ("add_memories", "delete_memories", "delete_all_memories")

    def __init__(self, user, cfg):
        self.user, self.server, self.dir = user, None, None
        try:
            self._open(user, cfg)
        except BaseException as e:
            self.close()
            detail = str(e) if isinstance(e, OSError) else getattr(e, "detail", "")
            if detail:
                print("openmemory: %s" % detail, file=sys.stderr, flush=True)
            if isinstance(e, OSError):  # its text names the file
                raise OpenMemoryError("OpenMemory could not be started for the question: %s" % type(e).__name__) from e
            raise

    def _open(self, user, cfg):
        python, source, run_dir = absolute(cfg.get("om_python")), absolute(cfg.get("om_source")), os.path.abspath(cfg["run_dir"])
        check_prerequisites(python, source)
        key, built = self._home(run_dir, user, cfg.get("acting_for"))
        self.dir = tempfile.mkdtemp(prefix="openmemory-question-")
        home = os.path.join(self.dir, "home")
        shutil.copytree(os.path.join(run_dir, "openmemory", "homes", key), home, ignore=shutil.ignore_patterns("server.log"))
        if home_digest(home) != built.get("sha256"):
            raise OpenMemoryError("the home %s is not as it was seeded: run seed_openmemory.py --reset" % key)
        self.server = Server(python, source, home, os.path.join(run_dir, "openmemory-models"))
        listed = self.server.rpc(user, "tools/list", {})["tools"]
        names = set(t["name"] for t in listed)
        if names != set(self.KEEP + self.HIDE):
            raise OpenMemoryError("the server lists other tools: %s" % ", ".join(sorted(names)))
        self._tools = [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]}
                       for t in listed if t["name"] in self.KEEP]
        self.server.check_reads(user, built["memories"])

    @staticmethod
    def _home(run_dir, user, acting_for):
        """The key of the asking chain's home and what homes.json says of it."""
        path = os.path.join(run_dir, "openmemory", "homes.json")
        if not os.path.exists(path):
            raise OpenMemoryError("nothing is seeded in the run directory: run seed_openmemory.py")
        with open(path) as f:
            built = json.load(f)
        with open(os.path.join(run_dir, "org.json")) as f:
            model = json.load(f)
        want = {"source_commit": SOURCE_COMMIT, "packages": PACKAGES, "embedder": EMBEDDER, "org_sha256": org_digest(model)}
        stale = sorted(k for k in want if built.get(k) != want[k])
        if stale:
            raise OpenMemoryError("the homes were built from another %s: run seed_openmemory.py --reset" % ", ".join(stale))
        chain = chain_of({"as": user, "for": acting_for})
        vaults = sorted(reach.reach(model["org"], chain))
        home = built["homes"].get(reach_key(vaults))
        if home is None or home["vaults"] != vaults:
            raise OpenMemoryError("no home was built for %s: run seed_openmemory.py --reset" % " > ".join(chain))
        return reach_key(vaults), home

    def tools(self):
        return self._tools

    def call(self, name, args):
        if name not in self.KEEP:
            raise ValueError("no such tool")
        try:
            return self.server.tool(self.user, name, args)
        except ServerSaid as e:  # the agent sees the server's own words, as any client would
            raise ServerSaid("%s: %s" % (e, e.detail)) from e

    def close(self):
        if self.server is not None:
            self.server.stop()
            self.server = None
        if self.dir is not None:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None


SYSTEM_CLASS = OpenMemory
