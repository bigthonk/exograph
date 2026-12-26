"""A returning user's home: installed, filled and indexed by the published 0.1.0.

Everything is invented. `Home` is one directory whose absolute path never changes, because the
clients' files hold it: `save` keeps a copy of it, and `load` puts a copy back in its place.
"""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "eval"), str(REPO / "packaging")]
import mcp  # noqa: E402
import test_install as install  # noqa: E402

import clients  # noqa: E402

CODE = "example.test/harbour/timetable"
FERRY, PLAN, MEETING = "projects/ferry.md", "projects/harbour-plan.md", "sources/harbour-meeting.md"
VAULT = "person/alice"
DEADLINE = 120          # seconds that any one step may take
# The files of the made-up repository: enough for a first index that can be stopped half way.
BULK = 600

# What `init` did not write: a comment, a person's own id for a repository, a slower poll.
CONFIG = """
# Mine: the timetable, by the name it has in my notes.
[[repo]]
id = "%s"
url = "%s"
refs = ["HEAD"]

[fetch]
poll_seconds = 30
"""
HAND = """---
title: Harbour plan
type: project
---
# Harbour plan

Typed by Alice in her editor, and in no commit.

## Observations

- [idea] The [[Ferry]] could carry bicycles

## Relations

- needs [[Ferry]]
"""
SOURCE = "# Harbour meeting\n\nm1 Alice: the ferry sails at nine.\nm2 Bob: it cannot berth before ten.\n"

# What the clients' files held before 0.1.0 was installed.
CLAUDE = {"theme": "dark", "mcpServers": {"tides": {"type": "stdio", "command": "tides", "args": [], "env": {"KEY": "é"}}}}
DESKTOP = '{"globalShortcut": "Alt+Space", "scale": 1.25, "mcpServers": {"tides": {"command": "tides"}}}'
CURSOR = '{\n    "mcpServers": {"tides": {"url": "https://tides.example.test/mcp"}},\n    "later": [1, null]\n}\n'
CODEX = 'model = "tide-1"\n\n# Mine.\n[mcp_servers.tides]\ncommand = "tides"\n'


def require(ok, *said):
    if not ok:
        raise AssertionError(" ".join(str(s) for s in said))


def kill(process):
    """Kills the process and waits until it is gone. macOS now and then loses a signal: of those sent
    in a row on macOS Intel, 53 of 33,500 stops and 11 of 8,500 kills. The same signal works again."""
    until = time.monotonic() + DEADLINE
    while True:
        process.kill()
        try:
            return process.wait(1)
        except subprocess.TimeoutExpired:
            require(time.monotonic() < until, "the program cannot be killed")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree(top, without=()):
    """{path: (kind, mode, content)} of all below `top`, but for the paths that `without`, a
    list of regular expressions, matches whole."""
    found = {}
    for directory, names, files in os.walk(top):
        for name in names + files:
            path = pathlib.Path(directory, name)
            key = str(path.relative_to(top))
            if any(re.fullmatch(w, key) for w in without):
                continue
            mode = oct(path.lstat().st_mode & 0o7777)
            if path.is_symlink():
                found[key] = ("link", "", os.readlink(path))
            else:
                found[key] = ("directory", mode, "") if path.is_dir() else ("file", mode, digest(path))
    return found


def differences(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


REAL = ("claude", "codex", "exograph")


def without(folder, copy):
    """A folder of links to all of `folder` but the real programs: /usr/bin can hold one."""
    copy.mkdir(parents=True)
    for name in os.listdir(folder):
        if name not in REAL:
            (copy / name).symlink_to(os.path.join(folder, name))
    return str(copy)


class Home(install.Machine):
    """`install.Machine`, with stub clients, and with no real client or exograph on its PATH."""

    def __init__(self, base, releases):
        super().__init__(base)
        self.base, self.stubs = base, base / "stubs"
        clients.install_stubs(self.stubs)
        system = []
        for n, d in enumerate(d for d in os.environ["PATH"].split(os.pathsep) if os.path.isabs(d) and os.path.isdir(d)):
            if any(os.path.lexists(os.path.join(d, x)) for x in REAL):
                d = without(d, base / "path" / str(n))
            system.append(d)
        self.env["PATH"] = os.pathsep.join([str(self.bin.parent), str(self.stubs), *system])
        for name in ("claude", "codex"):
            require(shutil.which(name, path=self.env["PATH"]) == str(self.stubs / name), name, "is not the stub")
        self.serve_releases(releases, shutil.which("curl", path=self.env["PATH"]))

    def serve_releases(self, releases, curl):
        """A `curl` that answers GitHub's release addresses from local files, and no other: the
        recipe's own command line runs, without the network. `releases` is {tag or "latest": Release}."""
        require(curl, "this needs curl")
        site = install.ORIGINAL_URL.rpartition("/download/")[0]
        folders = {"latest/download" if tag == "latest" else "download/" + tag: r for tag, r in releases.items()}
        folders["download/" + releases["latest"].name] = releases["latest"]
        cases = "".join('    "%s/%s/"*) set -- "$@" "%s/${a##*/}" ;;\n' % (site, folder, r.files.as_uri())
                        for folder, r in folders.items())
        (self.stubs / "curl").write_text(
            '#!/bin/sh\nn=$#\nfor a in "$@"; do\n    case "$a" in\n%s'
            '    http*) echo "curl: no network in this drill: $a" >&2; exit 97 ;;\n'
            '    *) set -- "$@" "$a" ;;\n    esac\ndone\nshift "$n"\nexec "%s" "$@"\n' % (cases, curl), encoding="utf-8")
        (self.stubs / "curl").chmod(0o755)

    # -- copies --

    def save(self, name):
        shutil.copytree(self.home, self.base / "saved" / name, symlinks=True)

    def load(self, name):
        shutil.rmtree(self.home)
        shutil.copytree(self.base / "saved" / name, self.home, symlinks=True)

    # -- sessions --

    @contextlib.contextmanager
    def client(self, name):
        """A session as this client starts it: the command line in the client's own file."""
        argv, added = clients.launch(self.home, name)
        session = Session(argv, {**self.env, **added}, self.home)
        try:
            yield session
        finally:
            session.end()

    def alice(self, tool, **arguments):
        """A call as the person, from her shell."""
        return self.call(tool, verbosity="detailed", **arguments)

    def index(self):
        """`exograph sync`, which has to index the repository as it is at its remote."""
        report = json.loads(self.run("exograph", "sync"))
        require(report["ok"] and [r["error"] for r in report["repos"]] == [None], "sync:", report)


class Session(mcp.Server):
    """A stdio session that is killed when a call takes too long."""

    def __init__(self, argv, env, cwd):
        self.proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        self.next_id, self.calls, self.check_shapes, self.violations = 1, 0, True, []
        try:
            self.within(self.handshake)
        except BaseException:
            self.kill()
            self.end()
            raise

    def within(self, act, *args):
        timer = threading.Timer(DEADLINE, self.kill)
        timer.start()
        try:
            return act(*args)
        except BrokenPipeError:         # the same end, seen while asking and not while reading
            raise RuntimeError("the server closed its output") from None
        finally:
            timer.cancel()

    def ask(self, tool, **arguments):
        if tool == "note_append":       # the lines themselves are in the detailed answer
            arguments.setdefault("verbosity", "detailed")
        ok, body, _ = self.within(self.call, tool, arguments)
        return ok, body

    def get(self, tool, **arguments):
        ok, body = self.ask(tool, **arguments)
        require(ok, tool, arguments, "failed:", body)
        if tool == "note_append":       # the answer is a receipt, so it is held to what was asked
            for name in {"vault", "note"} & set(arguments):
                require(body[name] == arguments[name], "a write to", arguments[name], "went to", body[name])
        return body

    def send(self, tool, arguments):
        """Asks, and does not wait for the answer."""
        message = {"jsonrpc": "2.0", "id": 10 ** 6, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def kill(self):
        kill(self.proc)

    def end(self):
        if self.proc.poll() is None:
            self.within(self.close)
        for pipe in (self.proc.stdin, self.proc.stdout):
            with contextlib.suppress(BrokenPipeError):
                pipe.close()


# ---- what the returning user has ----

def write_code(home):
    """Two commits: the second changes the function that a note cites as of the first."""
    code = home.home / "timetable"
    (code / "berths").mkdir(parents=True)
    (code / "ferry.py").write_text("def departure():\n    return 9\n", encoding="utf-8")
    for i in range(BULK):
        (code / "berths" / ("berth_%04d.py" % i)).write_text(
            "def berth_%04d(tide):\n    depth = tide + %d\n    return depth\n" % (i, i), encoding="utf-8")
    home.git(code, "init", "--quiet", "--initial-branch=main")
    home.git(code, "add", ".")
    home.git(code, "commit", "--quiet", "--message=Add the timetable")
    first = home.run("git", "-C", code, "rev-parse", "HEAD").strip()
    (code / "ferry.py").write_text("def departure():\n    return 10\n", encoding="utf-8")
    home.git(code, "commit", "--quiet", "--all", "--message=Sail at ten")
    return first


def write_clients(home):
    """The clients as they were before Exograph."""
    paths = clients.files(home.home)
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    paths["claude-code"].write_text(json.dumps(CLAUDE), encoding="utf-8")
    paths["claude-desktop"].write_text(DESKTOP, encoding="utf-8")
    paths["cursor"].write_text(CURSOR, encoding="utf-8")
    paths["codex"].write_text(CODEX, encoding="utf-8")


def customise(home):
    """What the user made of the registrations since: an environment, limits and a wrapper."""
    paths = clients.files(home.home)
    cursor = json.loads(paths["cursor"].read_text(encoding="utf-8"))
    cursor["mcpServers"]["exograph"].update(env={"TZ": "UTC"}, autoApprove=["search"])
    paths["cursor"].write_text(json.dumps(cursor, indent=4), encoding="utf-8")
    with paths["codex"].open("a", encoding="utf-8") as f:
        f.write('startup_timeout_sec = 40\n\n[mcp_servers.exograph.env]\nTZ = "UTC"\n')
    wrapper = home.home / "bin/logged-exograph"
    wrapper.parent.mkdir()
    wrapper.write_text('#!/bin/sh\necho started >> "$HOME/exograph.log"\nexec "%s" "$@"\n' % home.bin, encoding="utf-8")
    wrapper.chmod(0o755)
    desktop = json.loads(paths["claude-desktop"].read_text(encoding="utf-8"))
    desktop["mcpServers"]["exograph"]["command"] = str(wrapper)
    paths["claude-desktop"].write_text(json.dumps(desktop), encoding="utf-8")


def fill(home):
    """Notes, links, evidence and a correction, each written by the program that is installed.
    Returns the id of the corrected line and the commit that the notes cite."""
    first = write_code(home)
    write_clients(home)
    home.run("exograph", "init", "--name", "alice")
    customise(home)
    # The first thing told to a client. Exograph makes the vault, a git repository, for it.
    with home.client("claude-code") as claude:
        claude.get("note_append", note="projects/kestrel.md", title="Kestrel",
                   observations=[{"category": "fact", "text": "Kestrel launches on Thursday 2027-06-03",
                                  "provenance": "stated", "unsourced": "Alice, in the first prompt"}])
    # The repository comes after that session: 0.1.0 would begin to clone it, and the next `sync`
    # would find a clone that the closing session had left half made.
    with (home.root / "exograph.toml").open("a", encoding="utf-8") as f:
        f.write(CONFIG % (CODE, home.home / "timetable"))
    vault = home.root / "vaults" / VAULT
    for path, text in ((PLAN, HAND), (MEETING, SOURCE)):
        (vault / path).parent.mkdir(parents=True, exist_ok=True)
        (vault / path).write_text(text, encoding="utf-8")
    home.index()
    anchor = "code://%s/ferry.py#departure@%s" % (CODE, first)
    with home.client("claude-code") as claude:
        nine = claude.get("note_append", vault=VAULT, note=FERRY, title="Ferry", type="project",
                          observations=[{"category": "decision", "text": "The ferry sails at nine",
                                         "provenance": "stated", "sources": [{"title": "Harbour meeting", "at": "m1"}]}],
                          relations=[{"type": "part_of", "target": "Harbour plan"}])
    with home.client("codex") as codex:
        codex.get("read", anchor=anchor)
        codex.get("read", vault=VAULT, note=MEETING)
        seen = codex.get("read", vault=VAULT, note=FERRY)
        codex.get("note_append", vault=VAULT, note=FERRY, expected_checksum=seen["loc"]["checksum"],
                  observations=[{"category": "fact", "text": "The timetable has the hour at " + anchor,
                                 "provenance": "inferred", "sources": [{"title": "Harbour meeting", "at": "m1"}]}])
        codex.get("note_append", vault="org", note="notices.md", title="Notices",
                  observations=[{"category": "rule", "text": "Notices go up at noon", "provenance": "stated",
                                 "unsourced": "Alice, at the desk"}])
    home.git(vault, "add", ".")
    home.git(vault, "commit", "--quiet", "--message=Notes so far")
    # The correction is Alice's own, and stays out of git.
    old = nine["written"][0]["line_id"]
    seen = home.alice("read", vault=VAULT, note=FERRY)
    home.alice("note_append", vault=VAULT, note=FERRY, expected_checksum=seen["loc"]["checksum"],
               observations=[{"category": "supersedes", "text": "The ferry sails at ten, not at nine [[Ferry#^%s]]" % old,
                              "provenance": "stated", "sources": [{"title": "Harbour meeting", "at": "m2"}]}])
    home.index()
    return old, first


# ---- what they ask ----

def questions(old, first):
    note = {"vault": VAULT, "note": FERRY}
    return {
        "status": ("status", {"verbosity": "detailed"}),
        "search notes": ("search", {"query": "ferry", "scope": ["notes"], "verbosity": "detailed"}),
        "search org": ("search", {"query": "noon", "scope": ["notes"]}),
        "read ferry": ("read", dict(note, verbosity="detailed")),
        "read plan": ("read", {"vault": VAULT, "note": PLAN, "verbosity": "detailed"}),
        "read source": ("read", {"vault": VAULT, "note": MEETING}),
        "read notices": ("read", {"vault": "org", "note": "notices.md", "verbosity": "detailed"}),
        "links out": ("links", dict(note, direction="out", verbosity="detailed")),
        "links in": ("links", dict(note, direction="in", verbosity="detailed")),
        "links of the old line": ("links", dict(note, line_id=old, verbosity="detailed")),
        "code: search": ("search", {"query": "departure", "scope": ["code"], "verbosity": "detailed"}),
        "code: pinned": ("read", {"anchor": "code://%s/ferry.py#departure@%s" % (CODE, first)}),
        "code: now": ("read", {"repo": CODE, "path": "ferry.py"}),
        "code: definition": ("symbol", {"op": "definitions", "name": "berth_0500", "verbosity": "detailed"}),
        "code: log": ("history", {"op": "log", "repo": [CODE], "path": "ferry.py", "verbosity": "detailed"}),
        "code: cited by": ("links", {"repo": CODE, "path": "ferry.py", "kind": ["anchor"], "verbosity": "detailed"}),
    }


def ask(session, asked):
    """{name: the answer}, an error included."""
    return {name: session.ask(tool, **arguments)[1] for name, (tool, arguments) in asked.items()}


def ask_one(home, asked, names):
    """The same from `exograph call`, which starts no server and indexes nothing."""
    answers = {}
    for name in names:
        tool, arguments = asked[name]
        answers[name] = json.loads(home.run("exograph", "call", "--as", "agent:codex", "--for", "person:alice",
                                            tool, json.dumps(arguments)))
    return answers
