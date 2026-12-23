#!/usr/bin/env python3
"""What did a line cite, what was its session served, and what is unknown?

Runs a real binary on a synthetic root made in a temporary directory: a broad search
with an unrelated hit, one explicit source, a second write, fresh sessions and answers
cut by size. Prints the transcript and compares it with transcript.md. README.md says
what each word means. Python standard library, git and an Exograph binary; no network.
"""

import argparse
import difflib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

REPO = "example.test/garden/pump"
SCOUT = ["--as", "agent:scout", "--for", "person:alice"]
CAP = 256 * 1024  # contract 3.2, "Cuts": the most bytes an answer holds,
KEEPS = 256  # and the fewest a shortened text keeps.
BEDS = 40
GAUGE = [f"{n:04} {'x' * 300}\n" for n in range(1, 1001)]

PUMP = "LIMIT = 40\n\n\ndef water_beds(minutes):\n    return min(minutes, LIMIT)\n"
NOTES = {
    "org/sources/walk.md": "# Garden walk\n\nm1 Ines: water the beds before eight.\n",
    "org/sources/party.md": "# Summer party\n\nm1 Tom: bring water balloons and a towel.\n",
    "org/sources/frost.md": "# Frost log\n\nm1 Ines: cover the seedlings below two degrees.\n",
    "person/alice/pool.md": "# Pool\n\n- [fact] Water test strips are in the shed. #stated "
                            "src:[[Frost log]] (2026-02-01)\n",
    # One path in two vaults: a read that names no vault fails and lists both.
    "org/shed.md": "# Shed\n\nThe rake hangs left of the door.\n",
    "person/alice/shed.md": "# Shed\n\nThe key is under the pot.\n",
    # Written by hand: no write-log entry says what its author was served.
    "org/rules.md": "# Rules\n\n- [rule] Close the greenhouse at dusk. #stated "
                    "src:[[Frost log]] (2026-02-02)\n",
}
SOURCES = {"Garden walk": "org/sources/walk.md", "Frost log": "org/sources/frost.md"}

# The rows of the first table: places a reviewer may ask about.
ROWS = {
    "walk": "`sources/walk.md`, about watering",
    "party": "`sources/party.md`, about balloons",
    "pool": "`pool.md`, Alice's private note",
    "commit": "the commit, \"Water the beds from the pump\"",
    "symbol": "`pump.py#water_beds`",
    "limit": "`pump.py#L1`",
    "frost": "`sources/frost.md`, without \"water\"",
    "watering": "`watering.md`, as the second write left it",
    "hose": "`hose.md`, which cites `pump.py#L1`",
}


def expect(actual, expected, label):
    if actual == expected:
        return
    if isinstance(actual, set) and isinstance(expected, set):
        raise AssertionError(f"{label}:\n  missing    {sorted(expected - actual)}\n"
                             f"  unexpected {sorted(actual - expected)}")
    raise AssertionError(f"{label}:\n  expected {expected!r}\n  got      {actual!r}")


def checksum(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def id_of_line(line):
    """Contract 4.4, for a line that starts with its `- ` marker."""
    return hashlib.sha256(line.removeprefix("- ").rstrip().encode()).hexdigest()[:12]


# ---- the fixture ----

def git(directory, *args):
    env = dict(os.environ, GIT_AUTHOR_DATE="2026-02-03T08:00:00Z",
               GIT_COMMITTER_DATE="2026-02-03T08:00:00Z")
    return subprocess.check_output(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
         "-C", str(directory), *args], text=True, env=env).strip()


def seed(binary, work):
    """Makes the root. Returns it with the key of every place in ROWS."""
    upstream, root = work / "upstream", work / "root"
    upstream.mkdir()
    git(upstream, "init", "-q")
    git(upstream, "symbolic-ref", "HEAD", "refs/heads/main")
    (upstream / "pump.py").write_bytes(PUMP.encode())
    (upstream / "gauge.log").write_bytes("".join(GAUGE).encode())
    git(upstream, "add", "-A")
    git(upstream, "commit", "-qm", "Water the beds from the pump")
    commit = git(upstream, "rev-parse", "HEAD")

    # The mirror is made here because the dialect build does not clone local paths.
    mirror = root / "mirrors" / f"{REPO}.git"
    mirror.parent.mkdir(parents=True)
    git(work, "clone", "-q", "--bare", upstream, mirror)
    # Without escapes for characters outside ASCII, a JSON string is a TOML string.
    url = json.dumps(str(upstream), ensure_ascii=False)
    (root / "exograph.toml").write_bytes((
        'schema = 2\norganisation = "garden"\n[people.alice]\n[people.bob]\n'
        '[agents.scout]\nowner = "person:alice"\n'
        f'[[repo]]\nid = "{REPO}"\nurl = {url}\nrefs = ["main"]\n').encode())

    code = f"code://{REPO}/pump.py"
    # Many anchors make a detailed hit too long for all the beds to fit one answer.
    anchors = " ".join([f"{code}#L1@{commit}"] * 60)
    beds = {f"org/bed-{n:02}.md": f"# Bed {n:02}\n\n- [fact] Mulch bed {n:02} {anchors} "
                                  "#stated src:[[Garden walk]] (2026-02-01)\n"
            for n in range(BEDS)}
    hose = (f"# Hose\n\n- [fact] The hose stops with the pump {code}#L1@{commit} "
            "#stated src:[[Garden walk]] (2026-02-01)\n")
    files = {**NOTES, **beds, "org/hose.md": hose}
    for path, text in files.items():
        target = root / "vaults" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())
    sync(binary, root)

    note = {path: note_key(path, checksum(text)) for path, text in files.items()}
    return root, {
        "walk": note["org/sources/walk.md"],
        "party": note["org/sources/party.md"],
        "frost": note["org/sources/frost.md"],
        "pool": note["person/alice/pool.md"],
        "hose": note["org/hose.md"],
        "hose line": {"vault": "org", "note": "hose.md", "checksum": checksum(hose),
                      "lines": [3, 3], "line_id": id_of_line(hose.splitlines()[2])},
        "sheds": {note["org/shed.md"], note["person/alice/shed.md"]},
        "commit": f"code://{REPO}@{commit}",
        "symbol": f"{code}#water_beds@{commit}",
        "limit": f"{code}#L1@{commit}",
        "gauge": f"code://{REPO}/gauge.log@{commit}",
        "gauge part": f"code://{REPO}/gauge.log#L1-L20@{commit}",
        "beds": {note[path] for path in beds},
        "bed lines": {note[path]: text.splitlines()[2] for path, text in beds.items()},
    }


def sync(binary, root):
    result = subprocess.run([binary, "sync", "--root", str(root), "--no-fetch"],
                            stdout=subprocess.PIPE, encoding="utf-8")
    expect(result.returncode, 0, f"sync {result.stdout}")


# ---- one key per place, however an answer spells it ----

def note_key(path, digest):
    """`path` starts with the vault's id."""
    return f"{path} {digest}"


def loc_key(loc):
    if "note" in loc:
        return note_key(f"{loc['vault']}/{loc['note']}", loc["checksum"])
    path = "/" + loc["path"] if "path" in loc else ""
    part = ""
    if "symbol" in loc:
        part = "#" + loc["symbol"]
    elif "lines" in loc:
        first, last = loc["lines"]
        part = f"#L{first}" if first == last else f"#L{first}-L{last}"
    return f"code://{loc['repo']}{path}{part}@{loc['commit']}"


def served_keys(served):
    """The places of a read-set as `note_append` answers it. None is listed twice."""
    # An anchor with a path belongs under `code`, one without under `commits`.
    expect([a for a in served["code"] if not a.startswith(f"code://{REPO}/")], [], "code")
    expect([a for a in served["commits"] if not a.startswith(f"code://{REPO}@")], [], "commits")
    keys = served["code"] + served["commits"] + [
        note_key(f"{n['vault']}/{n['path']}", n["checksum"]) for n in served["notes"]]
    expect(len(keys), len(set(keys)), "places listed once")
    return set(keys)


# ---- the sessions ----

class HttpSession(mcp.Server):
    """One MCP session of a running `exograph serve --http`."""

    def __init__(self, address, token):
        self.address, self.token = address, token
        self.session = None
        self.next_id, self.calls, self.check_shapes, self.violations = 1, 0, False, []

    def _post(self, message):
        headers = {"Authorization": "Bearer " + self.token,
                   "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.session:
            headers.update({"Mcp-Session-Id": self.session,
                            "MCP-Protocol-Version": "2025-06-18"})
        connection = http.client.HTTPConnection(self.address, timeout=60)
        try:
            connection.request("POST", "/mcp", json.dumps(message), headers)
            response = connection.getresponse()
            body = response.read().decode()
            if response.status not in (200, 202):
                raise RuntimeError(f"HTTP {response.status}: {body[:300]}")
            self.session = self.session or response.getheader("Mcp-Session-Id")
            return body
        finally:
            connection.close()

    def request(self, method, params=None):
        ident, self.next_id = self.next_id, self.next_id + 1
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        body = self._post(message)
        # The answer is one JSON object, or server-sent events with one on a data line.
        for line in body.splitlines():
            line = line.removeprefix("data:").strip()
            if line.startswith("{"):
                frame = json.loads(line)
                if frame.get("id") == ident:
                    return frame
        raise RuntimeError(f"no answer to {method}: {body[:300]}")

    def notify(self, method):
        self._post({"jsonrpc": "2.0", "method": method})


class Reviewer(mcp.Server):
    """A person over stdio. Every answer must have the contract's shape, so that a field
    saying something was held back would fail, and may name only vaults in their reach."""

    # Contract 7.3. Alice owns the agent.
    REACH = {"alice": {"org", "person/alice", "agent/scout"}, "bob": {"org", "person/bob"}}

    def __init__(self, binary, root, name):
        super().__init__(binary, str(root), ["--as", f"person:{name}"], check_shapes=True)
        self.reach = self.REACH[name]
        self.handshake()

    def call(self, tool, args):
        ok, body, took = super().call(tool, args)
        expect(self.violations, [], "the shape of an answer")
        expect('"cut":' in json.dumps(body), False, "a cut in a small answer")
        expect(set(body["vaults"]) - self.reach, set(), "vaults named out of reach")
        return ok, body, took


def stdio(binary, root, caller):
    server = mcp.Server(binary, str(root), caller)
    server.handshake()
    return server


def ask(server, tool, args, error=None):
    ok, body, _ = server.call(tool, args)
    if tool != "note_append":  # mcp.check refuses the `vault` a write answers with.
        expect(mcp.check(tool, args, ok, body), [], f"the shape of {tool} {args}")
    expect(None if ok else body["error"]["code"], error, f"{tool} {args} {str(body)[:300]}")
    return body


def write(server, note, text, source, before=None):
    """Appends one line citing `source`; the answer says what the session was served."""
    args = {"vault": "org", "note": note, "verbosity": "detailed", "observations": [{
        "category": "decision", "text": text, "provenance": "inferred",
        "sources": [{"title": source}], "date": "2026-02-04"}]}
    if before:
        args["expected_checksum"] = before
    else:
        args["title"] = Path(note).stem.capitalize()
    return ask(server, "note_append", args)


def check_served(answer, places, tools, label):
    expect(served_keys(answer["served"]), set(places), f"{label}: served")
    expect(answer["served"]["tools"], tools, f"{label}: calls counted")


def check_log(root, answer, private, label):
    """The log holds the answer's read-set and counts, less the notes in `private`, which
    are only counted: readers of the shared vault may not know them (contract 5.2)."""
    session = answer["write_id"].split(".")[0]
    path, = (root / "vaults/org/.exograph/writes").glob(f"*/{session}.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    (raw, entry), = [(x, json.loads(x)["served"]) for x in lines
                     if json.loads(x).get("id") == answer["write_id"]]
    served = served_keys(answer["served"])
    fields = {"code", "commits", "notes", "tools"} | ({"redacted"} if private & served else set())
    expect(set(entry), fields, f"{label}: fields of the read-set in the log")
    for key in private:
        path, digest = key.split(" ")
        expect([x for x in (path.split("/")[-1], digest) if x in raw], [],
               f"{label}: a private note named in the shared log")
    expect(entry["tools"], answer["served"]["tools"], f"{label}: counts in the log")
    expect(served_keys(entry), served - private, f"{label}: places in the log")
    expect(entry.get("redacted", 0), len(served & private), f"{label}: notes held back")


# ---- the reviewer: what the public tools say of one line ----

def far_ends(server, start, kind, name=None):
    """The far ends of the edges of one kind out of the line at `start`, every page and
    every edge checked."""
    args = {"vault": start["vault"], "note": start["note"], "line_id": start["line_id"],
            "direction": "out", "kind": [kind], "limit": 200}
    keys, cursors = [], set()
    while True:
        page = ask(server, "links", args)
        for edge in page["edges"]:
            expect((edge["kind"], edge.get("name")), (kind, name), "the kind of an edge")
            expect((edge["from"], "by" in edge), (start, True), "where an edge starts, and by whom")
            keys.append(loc_key(edge["to"]))
        if not page["more"]:
            return keys
        expect(page["cursor"] in cursors or len(cursors) == 100, False, "a list without end")
        cursors.add(page["cursor"])
        args["cursor"] = page["cursor"]


def review(server, note, line_id=None, write_id=None):
    """The places a line cites and those its session was served. The second is None
    when the line has no write id: nothing recorded what its author was served."""
    answer = ask(server, "read", {"vault": "org", "note": note, "verbosity": "detailed"})
    line, = [x for x in answer["lines"] if line_id in (None, x["loc"]["line_id"])]
    expect(line.get("write_id"), write_id, "the write of the line")
    anchors = {a["anchor"] for a in line["anchors"]}
    expect([x["resolved"] for x in line["sources"]], [True] * len(line["sources"]), "sources")
    sources = set()
    for source in line["sources"]:
        path = SOURCES[source["target"]]
        sources.add(note_key(path, checksum(NOTES[path])))

    start = line["loc"]
    expect(set(far_ends(server, start, "anchor")), anchors, "links and read agree on anchors")
    expect(set(far_ends(server, start, "relation", "src")), sources,
           "links and read agree on sources")
    cited = anchors | sources
    served = far_ends(server, start, "evidence")
    expect(len(served), len(set(served)), "places listed once")
    if write_id is None:
        expect(served, [], "evidence edges without a write")
        return cited, None
    return cited, set(served)


def word(key, cited, served):
    if served is None:
        return "cited, serving not recorded" if key in cited else "unknown"
    if key in cited:
        return "cited and served" if key in served else "cited, not recorded as served"
    return "served, not cited" if key in served else "unknown"


# ---- the evaluation ----

def one_session(binary, root, at):
    """A broad search, a write with one source, one more read and a second write."""
    session = stdio(binary, root, SCOUT)
    try:
        hits = ask(session, "search", {"query": "water", "scope": ["code", "notes", "commits"]})
        broad = {at[name] for name in ("walk", "party", "pool", "commit", "symbol")}
        expect(sorted(loc_key(hit["loc"]) for hit in hits["hits"]), sorted(broad),
               "hits of the broad search")
        expect([hit for hit in hits["hits"] if "text" in hit], [], "concise hits with text")
        # None of these serves a place, though the last names two. Only the search, which
        # succeeds, is counted.
        expect(ask(session, "search", {"query": "zeppelin", "scope": ["notes"]})["hits"], [],
               "a search without hits")
        ask(session, "read", {"vault": "org", "note": "missing.md"}, error="not_found")
        shed = ask(session, "read", {"note": "shed.md"}, error="ambiguous")
        expect({loc_key(x) for x in shed["error"]["candidates"]}, at["sheds"], "candidates")

        first = write(session, "watering.md", "Water the beds before eight.", "Garden walk")
        check_served(first, broad, {"search": 2}, "first write")

        line = ask(session, "read", {"repo": REPO, "path": "pump.py", "lines": [1, 1]})
        expect((loc_key(line["loc"]), line["text"]),
               (at["limit"], PUMP.splitlines(True)[0]), "the line read")
        second = write(session, "watering.md", f"Forty minutes at most {at['limit']}",
                       "Frost log", before=first["checksum"])
        # The session keeps what it was served; its own first line is not among it.
        check_served(second, broad | {at["limit"]},
                     {"search": 2, "read": 1, "note_append": 1}, "second write")
    finally:
        session.close()

    return first, second


def fresh_session(binary, root, at, first, second):
    """Another process for the same caller. It looks up what the first line's session was
    served and which code a line of another note cites. Neither is served to it by that:
    only the two notes that hold the lines are."""
    session = stdio(binary, root, SCOUT)
    try:
        number, line_id = (first["written"][0][k] for k in ("line", "line_id"))
        line = {"vault": "org", "note": "watering.md", "checksum": second["checksum"],
                "lines": [number, number], "line_id": line_id}
        expect(set(far_ends(session, line, "evidence")), served_keys(first["served"]),
               "evidence edges of the first line")
        expect(far_ends(session, at["hose line"], "anchor"), [at["limit"]],
               "anchor edges of hose.md")
        fresh = write(session, "morning.md", "Start with the far bed.", "Garden walk")
        check_served(fresh, {note_key("org/watering.md", second["checksum"]), at["hose"]},
                     {"links": 2}, "fresh session")
        return fresh
    finally:
        session.close()


def sessions_of_one_server(binary, root, at):
    """Two sessions of one process and one credential, the second opened after the first
    was served and used before the first writes."""
    issued = json.loads(subprocess.run(
        [binary, "credential", "issue", "--root", str(root), *SCOUT],
        check=True, capture_output=True, encoding="utf-8").stdout)
    server = subprocess.Popen([binary, "serve", "--root", str(root), "--http", "127.0.0.1:0"],
                              stderr=subprocess.PIPE, encoding="utf-8",
                              errors="replace")
    # A server that never names its address is stopped, which ends the loop.
    timer = threading.Timer(60, server.kill)
    timer.start()
    try:
        said = []
        for line in server.stderr:
            said.append(line)
            if " over HTTP at http://" in line:
                address = line.split(" over HTTP at http://")[1].split("/")[0]
                break
        else:
            raise RuntimeError("no address from the HTTP server: " + "".join(said)[-2000:])
        timer.cancel()
        old, new = (HttpSession(address, issued["token"]) for _ in range(2))
        old.handshake()
        hits = ask(old, "search", {"query": "balloons", "scope": ["notes"]})["hits"]
        expect([loc_key(hit["loc"]) for hit in hits], [at["party"]], "hits for balloons")
        new.handshake()
        expect(old.session != new.session, True, "two sessions")
        beside = write(new, "beside.md", "Rinse the can.", "Garden walk")
        check_served(beside, [], {}, "session opened beside another")
        searched = write(old, "searched.md", "Fill the can.", "Garden walk")
        check_served(searched, [at["party"]], {"search": 1}, "session that searched")
        # A call of its own must add its own place and no other session's.
        frost = ask(new, "read", {"vault": "org", "note": "sources/frost.md"})
        expect((loc_key(frost["loc"]), frost["text"]),
               (at["frost"], NOTES["org/sources/frost.md"]), "the note read")
        later = write(new, "beside.md", "Dry the can.", "Garden walk", before=beside["checksum"])
        check_served(later, [at["frost"]], {"read": 1, "note_append": 1}, "its second write")
        # Each is a write-log session of its own, which numbers its writes from 1.
        ids = [w["write_id"].split(".") for w in (searched, beside, later)]
        expect([n for _, n in ids], ["1", "1", "2"], "numbers of the writes")
        expect((ids[0][0] != ids[1][0], ids[1][0] == ids[2][0]), (True, True), "log sessions")
        return searched, beside, later
    finally:
        timer.cancel()
        server.terminate()
        server.communicate(timeout=60)


def size(body):
    return len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())


def shortened(text, whole):
    return whole.startswith(text) and KEEPS <= len(text.encode()) < len(whole.encode())


def cut_answers(binary, root, at):
    """What the size limit takes out of an answer was not served. Returns the hits that
    were kept and the writes that followed."""
    beds = at["beds"]
    query = {"query": "mulch", "scope": ["notes"], "limit": BEDS}
    session = stdio(binary, root, SCOUT)
    try:
        cut = ask(session, "search", dict(query, verbosity="detailed"))
        order = [loc_key(hit["loc"]) for hit in cut["hits"]]
        kept = set(order)
        expect((cut["cut"], size(cut) <= CAP), (True, True), "the detailed answer is cut")
        expect(len(order) == len(kept) and set() < kept < beds, True,
               f"{len(order)} of {BEDS} hits kept")
        # A hit that stays is served though its text is shortened.
        for hit in cut["hits"]:
            line, (text,) = at["bed lines"][loc_key(hit["loc"])], hit["text"]
            expect((hit["cut"], shortened(text, line)), (True, True),
                   "a hit's text is the start of its line")
        expect(len({len(hit["text"][0]) for hit in cut["hits"]}), 1, "one length for all")
        first = write(session, "cut.md", "Straw in March.", "Garden walk")
        check_served(first, kept, {"search": 1}, "after the cut answer")

        whole = ask(session, "search", query)
        concise = [loc_key(hit["loc"]) for hit in whole["hits"]]
        expect((len(concise), set(concise)), (BEDS, beds), "the concise answer has every hit")
        expect([hit for hit in whole["hits"] if "text" in hit or "cut" in hit], [],
               "concise hits with text")
        expect(("cut" in whole, concise[:len(order)]), (False, order),
               "the cut answer lost hits from its end")
        second = write(session, "cut.md", "Straw again in May.", "Garden walk",
                       before=first["checksum"])
        check_served(second, beds, {"search": 2, "note_append": 1}, "after the concise answer")
    finally:
        session.close()

    # A text cut in bytes still names its whole file; one cut by `max_lines` its lines.
    session = stdio(binary, root, SCOUT)
    try:
        gauge = {"repo": REPO, "path": "gauge.log"}
        start = ask(session, "read", dict(gauge, max_lines=20))
        expect((loc_key(start["loc"]), start["text"]), (at["gauge part"], "".join(GAUGE[:20])),
               "the first 20 lines")
        expect((start["truncated"], start.get("next")), (True, [21, len(GAUGE)]), "what is left")
        part = write(session, "gauge.md", "Read the gauge weekly.", "Garden walk")
        check_served(part, [at["gauge part"]], {"read": 1}, "after the first 20 lines")

        text = ask(session, "read", dict(gauge, max_lines=2000))
        expect((text["cut"], text["truncated"], "next" in text, loc_key(text["loc"])),
               (True, False, False, at["gauge"]), "the cut file")
        expect(CAP - 1024 < size(text) <= CAP, True, f"{size(text)} bytes fill the limit")
        expect(shortened(text["text"], "".join(GAUGE)), True,
               "the cut text is the start of the file")
        whole = write(session, "gauge.md", "Write the reading down.", "Garden walk",
                      before=part["checksum"])
        check_served(whole, [at["gauge part"], at["gauge"]], {"read": 2, "note_append": 1},
                     "after the cut file")
    finally:
        session.close()
    return kept, {"After the cut answer": first, "After the concise one": second,
                  "After its first 20 lines": part, "After the cut text": whole}


# What a reviewer must find: the places each line cites, and those its session was served.
BROAD = {"walk", "party", "pool", "commit", "symbol"}
EXPECTED = {
    "First write": ({"walk"}, BROAD),
    "Second write": ({"frost", "limit"}, BROAD | {"limit"}),
    "Fresh session": ({"walk"}, {"watering", "hose"}),
    "By hand": ({"frost"}, None),
    "First write, to Bob": ({"walk"}, BROAD - {"pool"}),
    "Searched": ({"walk"}, {"party"}),
    "Opened beside it": ({"walk"}, set()),
    "Its second write": ({"walk"}, {"frost"}),
    "After the cut answer": ({"walk"}, {"kept"}),
    "After the concise one": ({"walk"}, {"kept", "dropped"}),
    "After its first 20 lines": ({"walk"}, {"gauge part"}),
    "After the cut text": ({"walk"}, {"gauge part", "gauge"}),
}


def place(answer):
    """Where `review` finds the line a write added."""
    return answer["note"], answer["written"][0]["line_id"], answer["write_id"]


def reviews(binary, root, at, writes):
    """What a reviewer finds of each line, by the names of EXPECTED. Alice may read all
    of it; Bob may not read her private vault."""
    alice = Reviewer(binary, root, "alice")
    bob = Reviewer(binary, root, "bob")
    try:
        found = {"By hand": review(alice, "rules.md")}
        for title, answer in writes.items():
            found[title] = review(alice, *place(answer))
        found["First write, to Bob"] = review(bob, *place(writes["First write"]))
    finally:
        alice.close()
        bob.close()

    def places(names):
        keys = [at[name] for name in names]
        return set().union(*(k if isinstance(k, set) else {k} for k in keys))

    expect(set(found), set(EXPECTED), "lines reviewed")
    for title, (cited, served) in EXPECTED.items():
        expect(found[title][0], places(cited), f"{title}: cited")
        expect(found[title][1], None if served is None else places(served), f"{title}: served")
    return found


# ---- the transcript ----

def table(found, at, titles, rows, last=None):
    """One row for each place, one column for each line, from what the reviewer found."""
    out = ["| | " + " | ".join(titles) + " |", "|---" * (len(titles) + 1) + "|"]
    for name, label in rows.items():
        keys = at[name] if isinstance(at[name], set) else {at[name]}
        cells = []
        for title in titles:
            cell, = {word(key, *found[title]) for key in keys}
            cells.append(cell)
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    if last:
        out.append("| *calls counted* | " + " | ".join(last) + " |")
    return "\n".join(out) + "\n"


def calls(answer):
    return ", ".join(f"{t} {n}" for t, n in sorted(answer["served"]["tools"].items())) or "none"


def transcript(found, at, writes):
    def line(title):
        """The line as stored, without the author stamp and with the commit shortened."""
        text = re.sub(r" \(by:[^)]*\)", "", writes[title]["text"][0])
        return "> `" + re.sub(r"@(?:[0-9a-f]{64}|[0-9a-f]{40})\b", "@<commit>", text) + "`"

    main = ["First write", "Second write", "Fresh session", "By hand", "First write, to Bob"]
    beside = ["Searched", "Opened beside it", "Its second write"]
    cut = ["After the cut answer", "After the concise one"]
    long_file = ["After its first 20 lines", "After the cut text"]
    walk = {"walk": ROWS["walk"]}
    return f"""# What each line cites, and what its session was served

Printed by `run.py`, which fails when a run differs. `README.md` says what the words mean.
None of them says that a writer read, used or relied on a place.

## One session, then a fresh one

A session searches code, notes and commits for "water". One of the hits is about water
balloons. It writes a line with one source.

{line("First write")}

It reads the first line of `pump.py` and writes again. The source of this line was never
served to it.

{line("Second write")}

A fresh session of the same caller asks `links` what the first line's session was served
and which code `hose.md` cites, then writes.

{line("Fresh session")}

{table(found, at, main, ROWS, [calls(writes[t]) for t in main[:3]]
       + ["no record", "in the log only"])}
"By hand" is a line typed into a note. "To Bob" is the first line again, reviewed by
someone who may not read Alice's vault: her note is missing, and no tool says so.

## Two sessions of one server

Both belong to one credential and are open at once. The first searches for "balloons"
before the second opens. The second writes without a call, reads the frost log and writes
again.

{table(found, at, beside, {name: ROWS[name] for name in ("party", "walk", "frost")},
       [calls(writes[t]) for t in beside])}
## An answer cut by size

{BEDS} notes match "mulch". The detailed answer is over the size limit and loses hits from its
end. The session writes, repeats the search with concise results, which fit and hold no
text, and writes again.

{table(found, at, cut, {**walk, "kept": "hits the cut answer kept, their text shortened",
                        "dropped": "hits it dropped"}, [calls(writes[t]) for t in cut])}
Another session reads the first 20 lines of a long file and writes. It then asks for the
whole file, gets a text cut before its end, and writes again. The record names the whole
file, not the part that was sent.

{table(found, at, long_file, {**walk, "gauge part": "`gauge.log#L1-L20`",
                              "gauge": "`gauge.log`"}, [calls(writes[t]) for t in long_file])}"""


def run(binary, work):
    root, at = seed(binary, work)
    first, second = one_session(binary, root, at)
    fresh = fresh_session(binary, root, at, first, second)
    searched, beside, later = sessions_of_one_server(binary, root, at)
    kept, after = cut_answers(binary, root, at)
    writes = {
        "First write": first, "Second write": second, "Fresh session": fresh,
        "Searched": searched, "Opened beside it": beside, "Its second write": later,
        **after,
    }
    at.update({"kept": kept, "dropped": at["beds"] - kept,
               "watering": note_key("org/watering.md", second["checksum"])})
    for title, answer in writes.items():
        check_log(root, answer, {at["pool"]}, title)
    found = reviews(binary, root, at, writes)

    shutil.rmtree(root / "index")
    sync(binary, root)
    expect(reviews(binary, root, at, writes), found, "the same after the index is rebuilt")
    return transcript(found, at, writes), len(kept)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", type=Path,
                        default=HERE.parents[1] / "target/release/exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        try:
            text, kept = run(str(args.binary.resolve()), Path(tmp).resolve())
        except AssertionError as error:
            sys.exit(f"FAIL  {error}")
    print(text, end="")
    committed = (HERE / "transcript.md").read_text(encoding="utf-8")
    if text != committed:
        sys.stderr.writelines(difflib.unified_diff(
            committed.splitlines(True), text.splitlines(True), "transcript.md", "this run"))
        sys.exit("FAIL  this run is not transcript.md")
    print(f"PASS  Served, cited and unknown told apart. The cut answer served {kept} of its "
          f"{BEDS} hits. No session took over another's read-set.", file=sys.stderr)


if __name__ == "__main__":
    main()
