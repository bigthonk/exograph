"""The systems under test. Each gives the agent its tools for one user.

To add a system: a class with `__init__(self, user, cfg)`, `tools()`, `call(name, args)`
and `close()`, registered in SYSTEMS. `cfg` is the run directory's settings.
"""
import json, os, re, subprocess, tempfile
import gitenv  # noqa: F401 (git without the user's variables and configuration)

class Baseline:
    """A plain agent: grep, file reads, directory listings and read-only git over the
    checkouts and a folder of notes. No index and no access control."""
    GIT_OK = {"log", "show", "blame", "diff", "ls-tree", "ls-files", "rev-list", "rev-parse", "tag", "shortlog", "cat-file", "grep", "describe", "branch"}

    def __init__(self, user, cfg):
        self.root = os.path.realpath(cfg["workspace"])
        # set 2 (seed2.py) makes the notes folder a git repository and adds the roster
        self.notes_git = os.path.isdir(os.path.join(self.root, "notes", ".git"))
        self.roster = os.path.exists(os.path.join(self.root, "organisation.toml"))

    def _path(self, p):
        full = os.path.realpath(os.path.join(self.root, p or "."))
        ok = full == self.root or full.startswith(self.root + os.sep) or any(
            full.startswith(os.path.realpath(os.path.join(self.root, "repos", r))) for r in os.listdir(os.path.join(self.root, "repos")))
        if not ok:
            raise ValueError("path is outside the workspace")
        return full

    def tools(self):
        s = lambda **p: {"type": "object", "properties": p, "required": [k for k in p if k not in ("glob", "start", "end", "path", "max")]}
        where = "The workspace holds repos/<name> (the code checkouts) and notes/ (the organisation's notes)."
        if self.notes_git:
            where = ("The workspace holds repos/<name> (the code checkouts) and notes/ (the organisation's notes, "
                     "at notes/<vault>/<path>; notes/ is itself a git repository with one commit per write, by its writer).")
        if self.roster:
            where += " organisation.toml lists the organisation's people, teams and agents."
        git_repo = "Run a read-only git command in one repository"
        if self.notes_git:
            git_repo += " (or in the notes folder, with repo \"notes\")"
        return [
            {"name": "list_dir", "description": "List a directory of the workspace. " + where,
             "input_schema": s(path={"type": "string"})},
            {"name": "grep", "description": "Search file contents with an extended regular expression under a workspace path. Returns path:line:text.",
             "input_schema": s(pattern={"type": "string"}, path={"type": "string"}, glob={"type": "string", "description": "optional file glob, e.g. *.go"})},
            {"name": "read_file", "description": "Read a file of the workspace, optionally a line range.",
             "input_schema": s(path={"type": "string"}, start={"type": "integer"}, end={"type": "integer"})},
            {"name": "git", "description": git_repo + ", e.g. args [\"log\", \"-3\", \"--format=%H %an\", \"--\", \"flag.go\"]. Allowed: " + ", ".join(sorted(self.GIT_OK)) + ".",
             "input_schema": s(repo={"type": "string"}, args={"type": "array", "items": {"type": "string"}})},
        ]

    def call(self, name, a):
        if name == "list_dir":
            d = self._path(a.get("path", "."))
            return "\n".join(sorted(e + ("/" if os.path.isdir(os.path.join(d, e)) else "") for e in os.listdir(d) if e != ".git"))
        if name == "grep":
            cmd = ["grep", "-rnIE", "--exclude-dir=.git"]
            if a.get("glob"):
                cmd.append("--include=" + a["glob"])
            cmd += ["-e", a["pattern"], self._path(a.get("path", "."))]
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=60)
            return (r.stdout.replace(self.root + "/", "") or "(no matches)")
        if name == "read_file":
            lines = open(self._path(a["path"]), errors="replace").read().split("\n")
            lo, hi = int(a.get("start") or 1), int(a.get("end") or len(lines))
            return "\n".join("%d\t%s" % (i, l) for i, l in enumerate(lines[lo - 1:hi], lo))
        if name == "git":
            args = [str(x) for x in a["args"]]
            if not args or args[0] not in self.GIT_OK or any(x.startswith(("--output", "-o", "--exec")) for x in args):
                raise ValueError("git subcommand not allowed")
            where = os.path.join(self.root, "notes") if self.notes_git and a["repo"] == "notes" else self._path(os.path.join("repos", a["repo"]))
            r = subprocess.run(["git", "--no-pager", "-C", where] + args,
                               capture_output=True, text=True, errors="replace", timeout=120)
            return r.stdout if r.returncode == 0 else "git failed: " + r.stderr[:500]
        raise ValueError("no such tool")

    def close(self):
        pass


class McpStdio:
    """Any MCP server over stdio: its tools are passed to the agent as they are."""
    def __init__(self, argv, stderr=subprocess.DEVNULL):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
        self.n = 0
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "exograph-eval", "version": "0.1"}})
        self.p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'); self.p.stdin.flush()

    def _rq(self, method, params=None):
        self.n += 1
        m = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            m["params"] = params
        self.p.stdin.write((json.dumps(m) + "\n").encode()); self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise ServerClosed("the server closed its output")
            f = json.loads(line)
            if f.get("id") == self.n:
                return f

    def tools(self):
        return [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]}
                for t in self._rq("tools/list")["result"]["tools"] if t["name"] not in getattr(self, "HIDE", ())]

    def call(self, name, args):
        f = self._rq("tools/call", {"name": name, "arguments": args})
        if "result" not in f:
            raise RuntimeError(json.dumps(f.get("error")))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []))
        if f["result"].get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        try:
            self.p.stdin.close(); self.p.wait(5)
        except Exception:
            self.p.kill()


class ServerClosed(RuntimeError):
    """Transport failure, distinct from a tool returning an error."""


class ExographV2(McpStdio):
    """`exograph serve` started as contract version 2 says (section 7.4): `--as` the
    asking identity and `--for` the person an agent acts for. Identities are written
    `<kind>:<name>`, the kind taken from <run dir>/org.json (orggen.py). Needs a server
    that implements version 2 and a root seeded by `seed2.py --v2`."""
    HIDE = ("note_append",)
    def __init__(self, user, cfg):
        with open(os.path.join(cfg["run_dir"], "org.json")) as f:
            org = json.load(f)["org"]
        ident = lambda n: ("person:" if n in org["people"] else "agent:") + n
        argv = [cfg["exograph"], "serve", "--root", cfg.get("exograph_root_v2", os.path.join(cfg["run_dir"], "exo-root-v2")),
                "--as", ident(user)]
        # `for` names one identity, or (set 3) a chain written "a > b > c": one --for each
        for x in (cfg.get("acting_for") or "").split(" > "):
            if x:
                argv += ["--for", ident(x)]
        if cfg.get("acts"):
            self.HIDE = ()  # set 3 vault-role questions ask the agent to write
        self.refused = None
        # A refused chain (contract 7.3) can close stdin before the first flush
        # or stdout before the first reply. A crash or a bad root can do either
        # too. Only the server's explicit identity refusal gets the status tool.
        # A file avoids blocking a healthy server on an unread stderr pipe.
        with tempfile.TemporaryFile() as errors:
            try:
                McpStdio.__init__(self, argv, stderr=errors)
            except (BrokenPipeError, ServerClosed) as exc:
                try:
                    self.p.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    self.p.kill()
                    self.p.communicate()
                    raise
                errors.seek(0)
                prefix = ("exograph: cannot start as %s: " % ident(user)).encode()
                if self.p.returncode != 1 or not errors.readline(4096).startswith(prefix):
                    raise RuntimeError("exograph failed to initialize the evaluation session") from exc
                self.refused = "the memory server refused to open a session for this identity"

    def tools(self):
        if self.refused:
            return [{"name": "status", "description": "Report whether a memory session is available.",
                     "input_schema": {"type": "object", "properties": {}}}]
        return McpStdio.tools(self)

    def call(self, name, args):
        if self.refused:
            return self.refused
        return McpStdio.call(self, name, args)

    def close(self):
        if not self.refused:
            McpStdio.close(self)


# The set-1 adapter `exograph` started the server on a schema-1 root, which the binary
# no longer reads (docs/decisions/2026-12-11-schema-1-withdrawn.md). It is in the tree of
# commit cd019a2, with the half of seed.py that planted that root.
SYSTEMS = {"baseline": Baseline, "exograph2": ExographV2}


# Adapters for other systems live in system_<name>.py beside this file, each defining
# SYSTEM_NAME and SYSTEM_CLASS. They are loaded when present.
import glob as _glob, importlib as _importlib
for _f in sorted(_glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "system_*.py"))):
    _m = _importlib.import_module(os.path.basename(_f)[:-3])
    SYSTEMS[_m.SYSTEM_NAME] = _m.SYSTEM_CLASS
