"""Record what a real server answers for an invented harbour project, for captured.test.ts.

Two agents of one person work in sessions of their own: Scout writes three lines, Relay
reads them, uses one, endorses one from a source of its own, and disputes and replaces
one. The answers are those of the routes and tools README.md names, asked as the person,
without the fields of UNUSED, which no rule reads.

    python3 ui/src/activity/value/capture.py <exograph binary> > ui/src/activity/value/captured.json

With `repeated` after the binary it records instead, for repeated.test.ts, what the write
log's snapshot is answered when a decision is written twice to one note in one second and
the note changes between `links` and `read` (REPEATED below says who was served what),
also without the fields of UNREAD.

Python 3.9 or later, no network. Every root is a new temporary folder, and the ids,
checksums and times differ from one run to the next.
"""

import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "eval"))
import mcp  # noqa: E402

VAULT = "org"
CONFIG = """schema = 2
organisation = "harbor"
[people.ada]
[agents.scout]
owner = "person:ada"
[agents.relay]
owner = "person:ada"
"""
SOURCES = {
    "sources/tide-table.md": "# Tide table\n\nm1 Spring tides reach six metres.\n",
    "sources/pilot-log.md": "# Pilot log\n\nm1 Measured six metres at the north quay.\n",
}

UNUSED = {"args_summary", "client", "harness", "harness_trust", "identity_trust", "owners",
          "text", "tools"}


# What the reuse breakdown does not read either: `repeated` leaves these out of all but
# the session.
UNREAD = {"actor", "by", "chain", "date", "depth", "id", "origin", "provenance", "unsourced",
          "valid"}


def used(value, unused=UNUSED):
    if isinstance(value, dict):
        return {key: used(item, unused) for key, item in value.items() if key not in unused}
    return [used(item, unused) for item in value] if isinstance(value, list) else value


def now():
    """The time now, once the server's whole seconds have left the last one behind."""
    time.sleep(1.1)
    t = datetime.datetime.now(datetime.timezone.utc)
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Agent:
    def __init__(self, binary, root, name):
        self.server = mcp.Server(binary, root, ["--as", f"agent:{name}", "--for", "person:ada"])
        self.server.handshake(client=name)

    def call(self, tool, **args):
        ok, body, _ = self.server.call(tool, args)
        if not ok:
            raise RuntimeError(f"{tool}: {body}")
        return body

    def append(self, note, title, category, text, source=None, relations=()):
        """Append one line, creating the note if there is none. Returns the line's id."""
        args = {"vault": VAULT, "note": note}
        ok, found, _ = self.server.call("read", {**args, "max_lines": 1})
        if ok:
            args["expected_checksum"] = found["loc"]["checksum"]
        else:
            args["title"] = title
        line = {"category": category, "text": text, "provenance": "stated"}
        if source:
            line["sources"] = [{"title": source, "at": "m1"}]
        else:
            line["unsourced"] = "harbour meeting"
        args["observations"] = [line]
        if relations:
            args["relations"] = [{"type": t, "target": to} for t, to in relations]
        return self.call("note_append", **args)["written"][0]["line_id"]


class Page:
    """The person's own web UI server, asked as the page asks it."""

    def __init__(self, binary, root):
        self.proc = subprocess.Popen(
            [binary, "ui", "--root", root, "--as", "person:ada", "--port", "0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        for line in self.proc.stderr:
            found = re.search(r"(http://127\.0\.0\.1:\d+)/#token=(\S+)", line)
            if found:
                self.base, self.token = found.groups()
                return
        raise RuntimeError("the server printed no link")

    def ask(self, path, query=None, body=None):
        url = f"{self.base}/api/{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        data = None if body is None else json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        with urllib.request.urlopen(urllib.request.Request(url, data, headers)) as answer:
            return json.load(answer)

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=30)


def graph(binary, root):
    page = Page(binary, root)
    try:
        return page.ask("graph", {"vault": VAULT})
    finally:
        page.close()


def capture(binary, root):
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    for name, text in SOURCES.items():
        path = root / "vaults" / VAULT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)

    scout = Agent(binary, root, "scout")
    berth = scout.append("berths.md", "Berths", "rule", "Tankers berth at the north quay.")
    tide = scout.append("tides.md", "Tides", "fact", "Spring tides reach six metres.",
                        source="Tide table")
    fee = scout.append("fees.md", "Fees", "rule", "A night at the quay costs 40 euros.")
    scout.server.close()

    since = now()
    before = graph(binary, root)
    now()
    relay = Agent(binary, root, "relay")
    for _ in range(2):  # A retry asks the same again.
        relay.call("search", query="quay", vault=[VAULT])
        for note in ("berths.md", "tides.md", "fees.md"):
            relay.call("read", vault=VAULT, note=note)
    relay.append("crane.md", "Crane", "decision",
                 f"The crane stands clear of the tanker berth. [[Berths#^{berth}]]",
                 relations=[("depends_on", "Berths")])
    relay.append("tides.md", "Tides", "endorsed", f"The pilots measured it. [[Tides#^{tide}]]",
                 source="Pilot log")
    relay.append("fees.md", "Fees", "contradiction", f"The office charges 50. [[Fees#^{fee}]]")
    relay.append("fees.md", "Fees", "supersedes", f"A night costs 50 euros. [[Fees#^{fee}]]")
    relay.server.close()

    until = now()
    page = Page(binary, root)
    try:
        after = page.ask("graph", {"vault": VAULT})
        notes = [note["path"] for folder in after["vaults"][0]["folders"]
                 for note in folder["notes"]]
        reads = [page.ask("read", body={"vault": VAULT, "note": note, "verbosity": "detailed"})
                 for note in notes]
        links = [page.ask("links", body={"vault": VAULT, "note": obs["loc"]["note"],
                                         "line_id": obs["loc"]["line_id"], "direction": "out"})
                 for read in reads for obs in read["lines"]]
        sources = {note: page.ask("links", body={"vault": VAULT, "note": note, "direction": "out",
                                                 "kind": ["relation"]})
                   for note in SOURCES}
        return {
            "window": {"since": since, "until": until},
            "session": page.ask("session"),
            "trace": page.ask("trace", {"limit": 100}),
            "activity": page.ask("activity", {"since": since, "until": until}),
            "before": before,
            "after": after,
            "reads": reads,
            "links": links,
            "sources": sources,
        }
    finally:
        page.close()


DECISION = "The crane stands clear of the tanker berth."


def once(binary, root, relay):
    """One session writes the decision twice in a second, and to the rule note between."""
    if relay["served first"]:
        relay["agent"].call("read", vault=VAULT, note="berths.md")
    wait_for_a_second()
    relay["agent"].append("crane.md", "Crane", "decision", DECISION + " [[Berths]]")
    relay["agent"].append("berths.md", "Berths", "rule", "Barges berth at the south quay.")
    relay["agent"].append("crane.md", "Crane", "decision", DECISION + " [[Berths]]")


def tied(binary, root, relay):
    """Two sessions write the decision in one second. Neither names the rule note."""
    other = Agent(binary, root, "relay")
    if relay["served first"]:
        relay["agent"].call("read", vault=VAULT, note="berths.md")
    other.call("read", vault=VAULT, note="berths.md")
    wait_for_a_second()
    relay["agent"].append("crane.md", "Crane", "decision", DECISION)
    other.append("crane.md", "Crane", "decision", DECISION)
    other.server.close()


# The session that writes the decision first: was it served the rule note before?
# In `once` the second writing always was, and by then the session had written to the note.
REPEATED = {
    "once": (once, False),
    "once, first writing served": (once, True),
    "tied, second writer served": (tied, False),
    "tied, both served": (tied, True),
}


def wait_for_a_second():
    """Return just after a second begins, so that the writes that follow share it."""
    while time.time() % 1 > 0.05:
        time.sleep(0.005)


def repeated_case(binary, root, act, served_first):
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    (root / "vaults" / VAULT).mkdir(parents=True)
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)
    scout = Agent(binary, root, "scout")
    scout.append("berths.md", "Berths", "rule", "Tankers berth at the north quay.")
    since = now()
    relay = Agent(binary, root, "relay")
    act(binary, root, {"agent": relay, "served first": served_first})
    relay.server.close()
    until = now()
    page = Page(binary, root)
    try:
        log = page.ask("activity", {"agent": "relay", "since": since[:10], "until": until[:10]})
        places = {(write["note"], line["line_id"]) for write in log["writes"]
                  for line in write["lines"]}

        def links():
            return {f"{note}#{line_id}": page.ask("links", body={
                "vault": VAULT, "note": note, "line_id": line_id, "direction": "out",
                "kind": ["relation", "evidence"], "limit": 100}) for note, line_id in places}

        before = links()
        # The note changes between the two calls: an unrelated line below the decisions.
        scout.append("crane.md", "Crane", "fact", "The crane was inspected in May.")
        scout.server.close()
        return {
            "window": {"since": since, "until": until},
            "session": page.ask("session"),
            "log": log,
            "links": before,
            "reads": {note: page.ask("read", body={"vault": VAULT, "note": note,
                                                   "verbosity": "detailed"})
                      for note in ("berths.md", "crane.md")},
            "links again": links(),
            "activity": page.ask("activity", {"vault": VAULT, "until": until, "limit": 200}),
        }
    finally:
        page.close()


def repeated(binary):
    cases = {}
    for name, (act, served_first) in REPEATED.items():
        for _ in range(8):
            with tempfile.TemporaryDirectory() as directory:
                answers = repeated_case(binary, Path(directory), act, served_first)
            if len({write["t"] for write in answers["log"]["writes"]}) == 1:
                cases[name] = {**used(answers, UNREAD), "session": answers["session"]}
                break
        else:
            raise RuntimeError(f"{name}: the writes never fell into one second")
    return cases


if __name__ == "__main__":
    if sys.argv[2:] == ["repeated"]:
        answers = repeated(sys.argv[1])
    else:
        with tempfile.TemporaryDirectory() as directory:
            answers = capture(sys.argv[1], Path(directory))
    # On one line, which Prettier then breaks where it must.
    indent = None if sys.argv[2:] == ["repeated"] else 1
    json.dump(used(answers), sys.stdout, indent=indent, sort_keys=True)
    print()
