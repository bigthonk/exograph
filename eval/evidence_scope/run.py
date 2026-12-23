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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

REPO = "example.test/garden/pump"
SCOUT = ["--as", "agent:scout", "--for", "person:alice"]
CAP = 256 * 1024  # contract 3.2, "Cuts"
BEDS = 40
LOG_LINES = 1000

PUMP = "LIMIT = 40\n\n\ndef water_beds(minutes):\n    return min(minutes, LIMIT)\n"
NOTES = {
    "org/sources/walk.md": "# Garden walk\n\nm1 Ines: water the beds before eight.\n",
    "org/sources/party.md": "# Summer party\n\nm1 Tom: bring water balloons and a towel.\n",
    "org/sources/frost.md": "# Frost log\n\nm1 Ines: cover the seedlings below two degrees.\n",
    "person/alice/pool.md": "# Pool\n\n- [fact] Water test strips are in the shed. #stated "
                            "src:[[Frost log]] (2026-02-01)\n",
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
    git(upstream, "init", "-q", "-b", "main")
    (upstream / "pump.py").write_text(PUMP)
    (upstream / "gauge.log").write_text(
        "".join(f"{n:04} {'x' * 300}\n" for n in range(1, LOG_LINES + 1)))
    git(upstream, "add", "-A")
    git(upstream, "commit", "-qm", "Water the beds from the pump")
    commit = git(upstream, "rev-parse", "HEAD")

    # The mirror is made here because the dialect build does not clone local paths.
    mirror = root / "mirrors" / f"{REPO}.git"
    mirror.parent.mkdir(parents=True)
    git(work, "clone", "-q", "--bare", upstream, mirror)
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "garden"\n[people.alice]\n[people.bob]\n'
        '[agents.scout]\nowner = "person:alice"\n'
        f'[[repo]]\nid = "{REPO}"\nurl = "{upstream}"\nrefs = ["main"]\n')

    code = f"code://{REPO}/pump.py"
    # Many anchors make a detailed hit too long for all the beds to fit one answer.
    anchors = " ".join([f"{code}#L1@{commit}"] * 60)
    beds = {f"org/bed-{n:02}.md": f"# Bed {n:02}\n\n- [fact] Mulch bed {n:02} {anchors} "
                                  "#stated src:[[Garden walk]] (2026-02-01)\n"
            for n in range(BEDS)}
    files = {**NOTES, **beds}
    for path, text in files.items():
        target = root / "vaults" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    sync(binary, root)

    note = {path: note_key(path, checksum(text)) for path, text in files.items()}
    return root, {
        "walk": note["org/sources/walk.md"],
        "party": note["org/sources/party.md"],
        "frost": note["org/sources/frost.md"],
        "pool": note["person/alice/pool.md"],
        "commit": f"code://{REPO}@{commit}",
        "symbol": f"{code}#water_beds@{commit}",
        "limit": f"{code}#L1@{commit}",
        "gauge": f"code://{REPO}/gauge.log@{commit}",
        "gauge part": f"code://{REPO}/gauge.log#L1-L20@{commit}",
        "beds": {note[path] for path in beds},
    }


def sync(binary, root):
    result = subprocess.run([binary, "sync", "--root", str(root), "--no-fetch"],
                            stdout=subprocess.PIPE, text=True)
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


def stdio(binary, root, caller):
    server = mcp.Server(binary, str(root), caller)
    server.handshake()
    return server


def ask(server, tool, args, error=None):
    ok, body, _ = server.call(tool, args)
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


def logged(root, vault, write_id):
    session = write_id.split(".")[0]
    path, = (root / "vaults" / vault / ".exograph/writes").glob(f"*/{session}.jsonl")
    entry, = [e for e in map(json.loads, path.read_text().splitlines())
              if e.get("id") == write_id]
    return entry


# ---- the reviewer: what the public tools say of one line ----

def review(server, note, line_id=None):
    """The places a line cites and those its session was served. The second is None
    when the line has no write id: nothing recorded what its author was served."""
    answer = ask(server, "read", {"vault": "org", "note": note, "verbosity": "detailed"})
    line, = [x for x in answer["lines"] if line_id in (None, x["loc"]["line_id"])]
    cited = {a["anchor"] for a in line["anchors"]}
    for source in line["sources"]:
        path = SOURCES[source["target"]]
        cited.add(note_key(path, checksum(NOTES[path])))

    def ends(kind):
        edges, _ = mcp.paged(server, "links", {
            "vault": "org", "note": note, "line_id": line["loc"]["line_id"],
            "direction": "out", "kind": [kind], "limit": 200}, "edges")
        return [loc_key(edge["to"]) for edge in edges]

    expect(set(ends("anchor") + ends("relation")), cited, "links and read agree on citations")
    served = ends("evidence")
    expect(len(served), len(set(served)), "places listed once")
    if "write_id" not in line:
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
        expect({loc_key(hit["loc"]) for hit in hits["hits"]}, broad,
               "hits of the broad search")
        expect([hit for hit in hits["hits"] if "text" in hit], [], "concise hits with text")
        # Neither of these serves a place. Only the one that succeeds is counted.
        expect(ask(session, "search", {"query": "zeppelin", "scope": ["notes"]})["hits"], [],
               "a search without hits")
        ask(session, "read", {"vault": "org", "note": "missing.md"}, error="not_found")

        first = write(session, "watering.md", "Water the beds before eight.", "Garden walk")
        check_served(first, broad, {"search": 2}, "first write")

        ask(session, "read", {"repo": REPO, "path": "pump.py", "lines": [1, 1]})
        second = write(session, "watering.md", f"Forty minutes at most {at['limit']}",
                       "Frost log", before=first["checksum"])
        # The session keeps what it was served; its own first line is not among it.
        check_served(second, broad | {at["limit"]},
                     {"search": 2, "read": 1, "note_append": 1}, "second write")
    finally:
        session.close()

    # The log keeps the counts, and holds the private note back from the shared vault.
    for answer in (first, second):
        entry = logged(root, "org", answer["write_id"])["served"]
        expect(entry["tools"], answer["served"]["tools"], "counts in the log")
        expect(entry["redacted"], 1, "private notes held back from the log")
        expect(served_keys(entry), served_keys(answer["served"]) - {at["pool"]}, "logged")
    return first, second


def fresh_session(binary, root, first, second):
    """Another process for the same caller. It looks up what the first line's session was
    served, and that is not served to it: only the line it asked about is."""
    session = stdio(binary, root, SCOUT)
    try:
        edges, _ = mcp.paged(session, "links", {
            "vault": "org", "note": "watering.md", "line_id": first["written"][0]["line_id"],
            "direction": "out", "kind": ["evidence"]}, "edges")
        expect({loc_key(edge["to"]) for edge in edges}, served_keys(first["served"]),
               "evidence edges of the first line")
        fresh = write(session, "morning.md", "Start with the far bed.", "Garden walk")
        check_served(fresh, {note_key("org/watering.md", second["checksum"])}, {"links": 1},
                     "fresh session")
        return fresh
    finally:
        session.close()


def sessions_of_one_server(binary, root, at):
    """Two sessions of one process and one credential, the second opened after the first
    was served and used before the first writes."""
    issued = json.loads(subprocess.run(
        [binary, "credential", "issue", "--root", str(root), *SCOUT],
        check=True, capture_output=True, text=True).stdout)
    server = subprocess.Popen([binary, "serve", "--root", str(root), "--http", "127.0.0.1:0"],
                              stderr=subprocess.PIPE, text=True)
    try:
        for line in server.stderr:
            if " over HTTP at http://" in line:
                address = line.split(" over HTTP at http://")[1].split("/")[0]
                break
        else:
            raise RuntimeError("the HTTP server did not start")
        old, new = (HttpSession(address, issued["token"]) for _ in range(2))
        old.handshake()
        ask(old, "search", {"query": "balloons", "scope": ["notes"]})
        new.handshake()
        expect(old.session != new.session, True, "two sessions")
        beside = write(new, "beside.md", "Rinse the can.", "Garden walk")
        check_served(beside, [], {}, "session opened beside another")
        searched = write(old, "searched.md", "Fill the can.", "Garden walk")
        check_served(searched, [at["party"]], {"search": 1}, "session that searched")
        # A call of its own must add its own place and no other session's.
        ask(new, "read", {"vault": "org", "note": "sources/frost.md"})
        later = write(new, "beside.md", "Dry the can.", "Garden walk", before=beside["checksum"])
        check_served(later, [at["frost"]], {"read": 1, "note_append": 1}, "its second write")
        return searched, beside, later
    finally:
        server.terminate()
        server.communicate(timeout=60)


def size(body):
    return len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())


def cut_answers(binary, root, at):
    """What the size limit takes out of an answer was not served. Returns the hits that
    were kept and the writes that followed."""
    beds = at["beds"]
    query = {"query": "mulch", "scope": ["notes"], "limit": BEDS}
    session = stdio(binary, root, SCOUT)
    try:
        cut = ask(session, "search", dict(query, verbosity="detailed"))
        kept = {loc_key(hit["loc"]) for hit in cut["hits"]}
        expect((cut["cut"], size(cut) <= CAP), (True, True), "the detailed answer is cut")
        expect(kept < beds and len(kept) > 0, True, f"{len(kept)} of {BEDS} hits kept")
        # A hit that stays is served though its text is shortened.
        expect({hit.get("cut") for hit in cut["hits"]}, {True}, "shortened hits")
        first = write(session, "cut.md", "Straw in March.", "Garden walk")
        check_served(first, kept, {"search": 1}, "after the cut answer")

        whole = ask(session, "search", query)
        expect((len(whole["hits"]), "cut" in whole), (BEDS, False), "the concise answer")
        second = write(session, "cut.md", "Straw again in May.", "Garden walk",
                       before=first["checksum"])
        check_served(second, beds, {"search": 2, "note_append": 1}, "after the concise answer")
    finally:
        session.close()

    # A text cut in bytes still names its whole file; one cut by `max_lines` its lines.
    session = stdio(binary, root, SCOUT)
    try:
        gauge = {"repo": REPO, "path": "gauge.log"}
        part = ask(session, "read", dict(gauge, max_lines=20))
        expect((part["truncated"], "cut" in part), (True, False), "the first 20 lines")
        text = ask(session, "read", dict(gauge, max_lines=2000))
        expect((text["cut"], size(text) <= CAP), (True, True), "the file is cut")
        expect(f"\n{LOG_LINES:04} " in text["text"], False, "the last line was sent")
        answer = write(session, "gauge.md", "Read the gauge weekly.", "Garden walk")
        check_served(answer, [at["gauge part"], at["gauge"]], {"read": 2}, "cut texts")
    finally:
        session.close()
    return kept, (first, second), answer


# What a reviewer must find: the places each line cites, and those its session was served.
BROAD = {"walk", "party", "pool", "commit", "symbol"}
EXPECTED = {
    "First write": ({"walk"}, BROAD),
    "Second write": ({"frost", "limit"}, BROAD | {"limit"}),
    "Fresh session": ({"walk"}, {"watering"}),
    "By hand": ({"frost"}, None),
    "First write, to Bob": ({"walk"}, BROAD - {"pool"}),
    "Searched": ({"walk"}, {"party"}),
    "Opened beside it": ({"walk"}, set()),
    "Its second write": ({"walk"}, {"frost"}),
    "After the cut answer": ({"walk"}, {"kept"}),
    "After the concise one": ({"walk"}, {"kept", "dropped"}),
    "Read a file and its start": ({"walk"}, {"gauge", "gauge part"}),
}


def reviews(binary, root, at, writes):
    """What a reviewer finds of each line, by the names of EXPECTED. Alice may read all
    of it; Bob may not read her private vault."""
    alice = stdio(binary, root, ["--as", "person:alice"])
    bob = stdio(binary, root, ["--as", "person:bob"])
    try:
        found = {"By hand": review(alice, "rules.md")}
        for title, answer in writes.items():
            line = answer["note"], answer["written"][0]["line_id"]
            found[title] = review(alice, *line)
        found["First write, to Bob"] = review(
            bob, "watering.md", writes["First write"]["written"][0]["line_id"])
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
        return "> `" + re.sub(r"@[0-9a-f]{40}", "@<commit>", text) + "`"

    main = ["First write", "Second write", "Fresh session", "By hand", "First write, to Bob"]
    beside = ["Searched", "Opened beside it", "Its second write"]
    cut = ["After the cut answer", "After the concise one"]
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

A fresh session of the same caller asks `links` what the first line's session was served,
then writes.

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

{table(found, at, cut, {"kept": "hits the cut answer kept, their text shortened",
                        "dropped": "hits it dropped"}, [calls(writes[t]) for t in cut])}
Another session reads the first 20 lines of a long file, then all of it. The second text is
cut before its end. The record still names the whole file.

{table(found, at, ["Read a file and its start"],
       {"gauge part": "`gauge.log#L1-L20`", "gauge": "`gauge.log`"},
       [calls(writes["Read a file and its start"])])}"""


def run(binary, work):
    root, at = seed(binary, work)
    first, second = one_session(binary, root, at)
    fresh = fresh_session(binary, root, first, second)
    searched, beside, later = sessions_of_one_server(binary, root, at)
    kept, (after_cut, after_concise), gauge = cut_answers(binary, root, at)
    writes = {
        "First write": first, "Second write": second, "Fresh session": fresh,
        "Searched": searched, "Opened beside it": beside, "Its second write": later,
        "After the cut answer": after_cut, "After the concise one": after_concise,
        "Read a file and its start": gauge,
    }
    at.update({"kept": kept, "dropped": at["beds"] - kept,
               "watering": note_key("org/watering.md", second["checksum"])})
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
        text, kept = run(str(args.binary.resolve()), Path(tmp).resolve())
    print(text, end="")
    committed = (HERE / "transcript.md").read_text()
    if text != committed:
        sys.stderr.writelines(difflib.unified_diff(
            committed.splitlines(True), text.splitlines(True), "transcript.md", "this run"))
        sys.exit("FAIL  this run is not transcript.md")
    print(f"PASS  Served, cited and unknown told apart. The cut answer served {kept} of its "
          f"{BEDS} hits. No session took over another's read-set.", file=sys.stderr)


if __name__ == "__main__":
    main()
