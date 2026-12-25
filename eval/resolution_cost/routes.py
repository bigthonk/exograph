"""The ways to answer the question, and what each puts in the model's context.

A `Session` counts every call. What the model sees is counted apart: on the raw routes the
model makes the calls and is given every result; on the client's routes a local program makes
them, and the model is given what that prints.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "examples/current-answer")]
import mcp  # noqa: E402
from current_answer import current_answer  # noqa: E402
from histories import DAY, QUERY, READER, SECRET  # noqa: E402
from project import dumps, project, fewer_fields  # noqa: E402

PAGE = 50   # hits per page, as the client asks
REPO = HERE.parents[1]
READABLE = {"org", "person/dee", "agent/relay"}   # by the reader: the shared vault and its own two, which are empty


class Failed(Exception):
    pass


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def sha256(value):
    return hashlib.sha256(compact(value).encode()).hexdigest()


def transcript(calls):
    """Every request and answer, in order."""
    return sha256([[c["tool"], c["arguments"], c["text"]] for c in calls])


def size(text):
    return len(text.encode())


class Tee:
    """The server's output, keeping the last line as it was sent."""

    def __init__(self, stream):
        self.stream, self.last = stream, b""

    def readline(self):
        self.last = self.stream.readline()
        return self.last


class Session:
    """One MCP session that notes each call: its arguments, the text of its result as sent,
    and the time from request to answer. `check` compares every answer with the contract's
    shapes, which takes time, so timed runs go without. When a session of the reader ends, no
    answer in it may have shown or named anything of a vault that the reader may not read."""

    def __init__(self, binary, root, check=True, caller=READER):
        self.server = mcp.Server(str(binary), str(root), caller, check_shapes=check)
        self.wire = self.server.proc.stdout = Tee(self.server.proc.stdout)
        self.calls, self.caller = [], caller

    def __enter__(self):
        try:
            self.server.handshake()
        except BaseException:
            self.server.close()
            raise
        return self

    def __exit__(self, failure, *_):
        code = self.server.close()
        if not failure and code != 0:
            raise Failed("the server exited %s" % code)
        if not failure and self.server.violations:
            raise Failed("not the contract's response shape: %s" % self.server.violations)
        if not failure and self.caller == READER:
            only_readable(self.calls)

    def definitions(self):
        """The tool definitions as sent, which a connected client gives the model."""
        listed = self.server.tools()
        wrong = mcp.tools_problems(listed)
        text = compact(listed)
        if wrong or text.encode() not in self.wire.last:
            raise Failed("tools/list is not what the contract serves as compact JSON: %s" % wrong)
        return text

    def call(self, tool, args):
        ok, body, seconds = self.server.call(tool, args)
        text = json.loads(self.wire.last)["result"]["content"][0]["text"]
        self.calls.append({"tool": tool, "arguments": args, "text": text, "seconds": seconds})
        return ok, body

    def ask(self, tool, **args):
        """A call of a raw route. Nothing may be missing from its answer but further pages, and
        any object in it can say that it was cut (contract 3.2)."""
        ok, body = self.call(tool, args)
        if not ok or '"cut":true' in compact(body) or body.get("partial") or body.get("unindexed") or body.get("skipped"):
            raise Failed("%s %s: %s" % (tool, compact(args), compact(body)[:500]))
        return body

    def pages(self, tool, field, **args):
        while True:
            body = self.ask(tool, **args)
            yield from body.get(field) or []
            if not body["more"]:
                return
            args["cursor"] = body["cursor"]


def only_readable(calls):
    for call in calls:
        body = json.loads(call["text"])
        vaults = {loc["vault"] for loc in mcp.note_locs(body)} | set(body.get("vaults", []))
        if not vaults <= READABLE or SECRET in call["text"]:
            raise Failed("%s %s: the reader was shown something of a private vault: %s" % (
                call["tool"], compact(call["arguments"]), sorted(vaults - READABLE) or SECRET))


# ---- the raw routes: fixed rules, not a model's choices ----

def spot(loc):
    return loc["vault"], loc["note"], loc["lines"][0]


def follow_lines(session, edges=None):
    """The recipe of eval/current/README.md: a dated search and one without a date, then `read`
    of each line that holds the words, and of each line that replaced one, one at a time."""
    starts = []
    for more in ({"as_of": DAY}, {}):
        for hit in session.pages("search", "hits", query=QUERY, scope=["notes"], verbosity="detailed",
                                 limit=PAGE, **more):
            text = " ".join(hit["text"]).lower() if "line" in hit else ""
            if all(word in text for word in QUERY.split()):
                starts.append(hit["loc"])

    def read(loc):
        line, = session.ask("read", vault=loc["vault"], note=loc["note"], lines=loc["lines"],
                            verbosity="detailed")["lines"]
        return line["provenance"] == "stated", line.get("superseded_by", [])
    to_the_end(session, starts, read, edges)


def whole_notes(session, edges=None):
    """The shortest raw route here: a concise search, then the whole of each note with a line
    among the hits. A line in another note is read alone."""
    hits = [hit for hit in session.pages("search", "hits", query=QUERY, scope=["notes"], limit=PAGE)
            if "line_id" in hit["loc"]]
    lines = {}

    def keep(body):
        loc = body["loc"]
        replaced = {x["line"]: x["by"] for x in body.get("superseded", [])}
        for number, row in enumerate(body["text"].split("\n"), loc.get("lines", [1])[0]):
            lines[loc["vault"], loc["note"], number] = row, replaced.get(number, [])

    for vault, note in dict.fromkeys((hit["loc"]["vault"], hit["loc"]["note"]) for hit in hits):
        args = {}
        while args is not None:
            body = session.ask("read", vault=vault, note=note, **args)
            keep(body)
            args = {"lines": body["next"]} if body["truncated"] else None

    def read(loc):
        if spot(loc) not in lines:
            keep(session.ask("read", vault=loc["vault"], note=loc["note"], lines=loc["lines"]))
        row, by = lines[spot(loc)]
        return "#stated" in row, by
    starts = [hit["loc"] for hit in hits if all(w in lines[spot(hit["loc"])][0].lower() for w in QUERY.split())]
    to_the_end(session, starts, read, edges)


def to_the_end(session, starts, read, edges):
    """Follows each history to its last lines, and asks `links` of these: of every line that no
    stated line replaced. The answer names the file each rests on, and the lines that contradict
    it, which are followed the same way. `edges` stops at that many links, and is a shortcut."""
    known, asked, todo = {}, set(), list(starts)
    while todo:
        while todo:
            loc = todo.pop(0)
            if spot(loc) not in known:
                stated, by = read(loc)
                known[spot(loc)] = loc, stated, by
                todo += by
        for at, (loc, _, by) in list(known.items()):
            if at not in asked and not any(known[spot(x)][1] for x in by):
                asked.add(at)
                todo += objections(session, loc, edges)


def objections(session, loc, edges):
    args = dict(vault=loc["vault"], note=loc["note"], line_id=loc["line_id"], kind=["relation"])
    found = (session.ask("links", **args, limit=edges)["edges"] if edges
             else session.pages("links", "edges", **args))
    return [e["from"] for e in found if e["name"] == "contradicts" and e["to"].get("line_id") == loc["line_id"]]


# ---- the client's routes ----

COMMAND = ('python3 examples/current-answer/current_answer.py --binary "$EXOGRAPH" --root "$ROOT" %s '
           '--on %s --settle 0 --json "%s"' % (" ".join(READER), DAY, QUERY))
PROJECT = " | python3 eval/resolution_cost/project.py"


def printed(answer):
    """What `current_answer.py --json` prints. `run.py` compares it with the command itself."""
    return json.dumps(answer, indent=2) + "\n"


def client(session):
    return current_answer(session, QUERY, DAY, waits=(), settle=0)


RAW = {"raw, line by line": follow_lines, "raw, whole notes": whole_notes}
WITHOUT_CHAIN = ("raw, whole notes",)   # it gives the writer of a line, not on whose behalf
# name -> (what the model sends, what it is given)
LOCAL = {"current-answer JSON": (COMMAND, printed),
         "compact projection": (COMMAND + PROJECT, lambda answer: dumps(project(answer)) + "\n")}
ROUTES = (*RAW, *LOCAL)


def raw(session, route, **how):
    """The calls the model makes on a raw route, and the results it is given."""
    before = len(session.calls)
    route(session, **how)
    calls = session.calls[before:]
    return ([compact({"name": c["tool"], "arguments": c["arguments"]}) for c in calls],
            [c["text"] for c in calls])


def take(session, route):
    """Answers the question by one route. Returns what the model sends and what it is given."""
    if route in RAW:
        return raw(session, RAW[route])
    command, output = LOCAL[route]
    return [compact({"command": command})], [output(client(session))]


def as_printed(binary, root, command):
    """What a command prints that the model is charged for, run as it stands from the repository."""
    done = subprocess.run(["sh", "-c", command], cwd=REPO, capture_output=True, timeout=120,
                          env={**os.environ, "EXOGRAPH": str(binary), "ROOT": str(root)})
    if done.returncode != 0:
        raise Failed("%s: %s" % (command, done.stderr.decode()[-500:]))
    return done.stdout.decode()


def timed(binary, root):
    """For each route: seconds to the answer, those inside tool calls, and, for the caller to check,
    what the model was given and the digest of the calls inside which the time was taken. A raw route runs from the start of the server to its last answer. A
    local route is the whole command, with Python, its pipe and the server. Both make the same
    tool calls, which are timed once, in this process: what a command asks the server while it is
    timed is not seen, only what it prints."""
    for route in RAW:
        start = time.perf_counter()
        with Session(binary, root, check=False) as session:
            _, given = take(session, route)
            total = time.perf_counter() - start
        yield route, total, sum(c["seconds"] for c in session.calls), given, transcript(session.calls)
    with Session(binary, root, check=False) as session:
        client(session)
    for route, (command, _) in LOCAL.items():
        start = time.perf_counter()
        given = [as_printed(binary, root, command)]
        total = time.perf_counter() - start
        yield route, total, sum(c["seconds"] for c in session.calls), given, transcript(session.calls)


# ---- shortcuts that look like savings and are not ----

def first_claim(session):
    """The claim that comes first in the current-answer JSON, without the state."""
    answer = fewer_fields(client(session))
    claims = answer.get("current", [])
    return [dumps({"on": answer["on"], "current": claims[:1]})], len(claims) > 1


def first_links(session):
    """The shortest raw route, but only the first two links of the last line. The answer says
    `more: true`, and this does not look."""
    given = raw(session, whole_notes, edges=2)[1]
    return given, any(c["tool"] == "links" and json.loads(c["text"])["more"] for c in session.calls)


# name -> (what the model is given and whether anything was left out, whether that is raw)
SHORTCUTS = {"only the first claim": (first_claim, False), "only the first two links": (first_links, True)}
