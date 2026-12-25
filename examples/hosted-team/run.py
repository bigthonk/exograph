#!/usr/bin/env python3
"""A person, two builders and a reviewer share one hosted memory; a colleague outside the
team, who has a credential too, shows where it ends.

    python3 examples/hosted-team/run.py [--binary <exograph>] [--keep <new folder>]

The script makes a root with bootstrap.py, issues a credential to each caller, starts
`exograph serve --http` on a loopback port and makes the calls their clients would make. No
model takes part. What each caller must be able to read and write is written out below, from
docs/CONTRACT.md 7.1 and 7.3, and not taken from the server. Exits 1 if anything differs,
above all if somebody is given a line of another person's private vault.

Python 3.11 or later, git and the standard library. No account, and no network beyond this
machine. The root is temporary unless --keep names a folder for it. Tokens are not printed.
"""
import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import bootstrap
from bootstrap import REPO, flags

sys.path.insert(0, os.path.join(REPO, "eval"))
import mcp  # noqa: E402

WAIT = 30           # seconds a line that was written may take to be found
CLIENT = ("simulated-client", "1")

DANA = "person:dana"
ONE = "agent:builder-one"
TWO = "agent:builder-two"
REVIEWER = "agent:reviewer"
FOR_DANA = "person:dana > agent:reviewer"       # the reviewer, working for Dana
OMAR = "person:omar"                            # has a credential, and is not in the team
TEAM = "team/engineering"

# What the operator adds by hand after the root is made, and bootstrap.py must keep.
COLLEAGUE = "\n[people.omar]\n"

# The vaults each caller may read, then those it may write to.
SCOPES = {
    DANA: ({"org", TEAM, "person/dana", "agent/builder-one", "agent/builder-two", "agent/reviewer"},
           {"org", TEAM, "person/dana"}),
    ONE: ({"org", TEAM, "agent/builder-one"},) * 2,
    TWO: ({"org", TEAM, "agent/builder-two"},) * 2,
    REVIEWER: ({"org", TEAM, "agent/reviewer"},) * 2,
    FOR_DANA: ({"org", TEAM},) * 2,
    OMAR: ({"org", "person/omar"},) * 2,
}

# Every line written: the writer, the vault the call names (None: it names none), the vault
# the line must land in, the note and the text. Every text has the word "release".
LINES = {
    "dana's own": (DANA, None, "person/dana", "notes/doubts.md", "Ask for a later release if the tests stay slow"),
    "omar's own": (OMAR, None, "person/omar", "notes/budget.md", "The release party has no budget yet"),
    "the design": (ONE, TEAM, TEAM, "decisions/queue.md", "The release queue keeps one worker per region"),
    "the change": (TWO, TEAM, TEAM, "decisions/queue.md", "The release queue retries a job three times"),
    "the review": (FOR_DANA, TEAM, TEAM, "decisions/queue.md", "Release the queue once the retry test passes"),
    "one's scratch": (ONE, None, "agent/builder-one", "notes/scratch.md", "Look at the release script again tomorrow"),
    "the notice": (TWO, "org", "org", "notices/freeze.md", "No release in the last week of the year"),
}
SHARED = {"the design", "the change", "the review", "the notice"}
SEES = {
    DANA: SHARED | {"dana's own", "one's scratch"},
    ONE: SHARED | {"one's scratch"},
    TWO: SHARED,
    REVIEWER: SHARED,
    FOR_DANA: SHARED,
    OMAR: {"omar's own", "the notice"},
}

# Writes that must be refused and leave no trace: the caller, and the vault (None: it names none).
REFUSED = [
    (ONE, "person/dana"),
    (ONE, "agent/builder-two"),
    (FOR_DANA, "person/dana"),
    (FOR_DANA, None),                   # its ceiling leaves out Dana's vault, where it would go
    (DANA, "agent/builder-one"),        # a member of the team that owns the agent only reads it
    (OMAR, TEAM),
]

OWNER = "team:engineering"              # of every agent


class Hosted:
    """`exograph serve --http` on a port of this machine that the system picks."""

    def __init__(self, binary, root):
        self.proc = subprocess.Popen([binary, "serve", "--root", root, "--http", "127.0.0.1:0"],
                                     stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
        self.said, self.address, named = [], None, threading.Event()

        def listen():       # to its end, or a full pipe would hold the server up
            for line in self.proc.stderr:
                self.said.append(line)
                if " over HTTP at http://" in line and not self.address:
                    self.address = line.split(" over HTTP at http://")[1].split("/")[0]
                    named.set()
            named.set()
        self.listener = threading.Thread(target=listen, daemon=True)
        self.listener.start()
        named.wait(60)
        if not self.address:
            self.stop()
            raise RuntimeError("the server did not start: " + "".join(self.said)[-2000:])

    def stop(self):
        """Stops it as an operator would. It finishes its writes and commits the vaults."""
        self.proc.terminate()
        try:
            code = self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            code = self.proc.wait()
        self.listener.join(10)
        self.proc.stderr.close()
        return code


def post(address, token, message, session=None):
    """One request to /mcp: the status, the session the answer names, and the body."""
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if session:
        headers.update({"Mcp-Session-Id": session, "MCP-Protocol-Version": "2025-06-18"})
    connection = http.client.HTTPConnection(address, timeout=60)
    try:
        connection.request("POST", "/mcp", json.dumps(message), headers)
        answer = connection.getresponse()
        return answer.status, answer.getheader("Mcp-Session-Id"), answer.read().decode()
    finally:
        connection.close()


class Session(mcp.Server):
    """One MCP session of one credential. `call` is the client's of eval/mcp.py."""

    def __init__(self, address, token):
        self.address, self.token, self.session = address, token, None
        self.next_id, self.calls, self.check_shapes = 1, 0, False
        self.handshake(*CLIENT)

    def _post(self, message):
        status, session, body = post(self.address, self.token, message, self.session)
        if status not in (200, 202):
            raise RuntimeError("%s: HTTP %d: %s" % (message["method"], status, body[:300]))
        self.session = self.session or session
        return body

    def request(self, method, params=None):
        ident, self.next_id = self.next_id, self.next_id + 1
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        for line in self._post(message).splitlines():       # JSON, or an event stream that carries it
            line = line.removeprefix("data:").strip()
            if line.startswith("{") and json.loads(line).get("id") == ident:
                return json.loads(line)
        raise RuntimeError("no answer to " + method)

    def notify(self, method):
        self._post({"jsonrpc": "2.0", "method": method})

    def ask(self, tool, **args):
        ok, body, _ = self.call(tool, {k: v for k, v in args.items() if v is not None})
        return ok, body


def issue(binary, root, chain):
    """A credential for one client, as the operator issues it. Returns its token."""
    return bootstrap.ask(binary, "credential", "issue", "--root", root, *flags(chain), "--expires", "1h")[0]["token"]


def write(session, vault, note, text, there):
    """Adds a line to a note: a new one, or the one at `there` (its vault), read first."""
    args = {"vault": vault, "note": note, "observations": [
        {"category": "decision", "text": text, "provenance": "stated", "unsourced": "invented for this example"}]}
    if there:
        ok, body = session.ask("read", vault=there, note=note)
        if not ok:
            return ok, body
        args["expected_checksum"] = body["loc"]["checksum"]
    else:
        args["title"] = os.path.basename(note)[:-3].capitalize()
    return session.ask("note_append", **args)


def given(answer, ids):
    """The known lines in an answer, by their text or, as a concise one has no text, by their id."""
    text = json.dumps(answer)
    return {name for name, line in LINES.items() if line[4] in text or ids.get(name, line[4]) in text}


def leaked(chain, answer, ids):
    """What an answer must not hold: a line this caller may not see, the path of a note that has
    only such lines, or a vault out of reach."""
    text, (reads, _) = json.dumps(answer), SCOPES[chain]
    paths = {line[3] for line in LINES.values()} - {LINES[name][3] for name in SEES[chain]}
    vaults = set().union(*(reads for reads, _ in SCOPES.values())) - reads
    return (given(answer, ids) - SEES[chain]) | {x for x in paths | vaults if '"%s"' % x in text}


def search(session, verbosity):
    ok, body = session.ask("search", query="release", scope=["notes"], limit=50, verbosity=verbosity)
    return body if ok else {}           # a new root may have no index yet


WAYS = ("concise search: ", "detailed search: ", "read by vault: ", "read by path: ")


def look(session, chain, ids):
    """What a caller is given by searches and by reads of every note, and what it must not have."""
    found, wrong = set(), set()
    for verbosity in ("concise", "detailed"):
        body = search(session, verbosity)
        found |= {verbosity + " search: " + name for name in given(body, ids)}
        wrong |= leaked(chain, body, ids)
    for vault, note in sorted({line[2:4] for line in LINES.values()}):
        here = {name for name, line in LINES.items() if line[2:4] == (vault, note)}
        for how, place in (("read by vault: ", vault), ("read by path: ", None)):
            ok, body = session.ask("read", vault=place, note=note, verbosity="detailed")
            if ok:
                found |= {how + name for name in here if LINES[name][4] in body["text"]}
                wrong |= leaked(chain, body, ids)
                continue
            # What is out of reach must read as what does not exist: the two differ in the asked place only.
            nobody = session.ask("read", vault="team/nobody" if place else None, note="notes/nobody.md", verbosity="detailed")[1]
            same = json.loads(json.dumps(nobody).replace("team/nobody", vault).replace("notes/nobody.md", note))
            if body != same or body["error"]["code"] != "not_found":
                wrong.add("%s in %s, told apart from a note that does not exist" % (note, vault))
    return found, wrong


KEPT = ("exograph.toml", "vaults", "credentials")     # what bootstrap.py must never change


def tree(root, parts=KEPT):
    """The folder itself and all that is below some parts of it (None: below all), with modes
    and bytes. Not git's own folders: the server commits to them on a timer of its own."""
    found = {}
    for folder, folders, names in os.walk(root):
        if folder == root and parts:
            folders[:] = [name for name in folders if name in parts]
            names = [name for name in names if name in parts]
        folders[:] = [name for name in folders if name != ".git"]
        found[os.path.relpath(folder, root)] = os.stat(folder).st_mode, b""
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, root)] = os.stat(path).st_mode, f.read()
    return found


def changed(before, now):
    return [path for path in sorted(set(before) | set(now)) if before.get(path) != now.get(path)]


def run(binary, root, say=print):
    """Plays the example on a folder that is missing or empty. Returns what went wrong."""
    problems, ids = [], {}

    def check(what, got, wanted):
        if got != wanted:
            show = [", ".join(sorted(x)) or "nothing" if isinstance(x, set) else repr(x) for x in (got, wanted)]
            problems.append("%s: got %s, expected %s" % (what, *show))
        return got == wanted

    with open(bootstrap.SAMPLE, "rb") as f:
        sample = f.read()

    def make():
        """All that `bootstrap.py --root` does, but for the printing. True when it made the root."""
        return bootstrap.report(binary, root, sample, lambda _: None)


    say("1. The root")
    check("a new root", make(), True)
    with open(os.path.join(root, bootstrap.NAME), "a") as f:
        f.write(COLLEAGUE)
    before = tree(root)
    check("the root is made again", make(), False)
    same = check("what the second bootstrap changed", changed(before, tree(root)), [])
    check("the repositories", bootstrap.ask(binary, "repo", "list", "--root", root)[0]["repos"], [])
    say("  made from the sample; then a person was added by hand, and a second bootstrap %s"
        % ("kept that" if same else "CHANGED THE ROOT"))

    tokens = {chain: issue(binary, root, chain) for chain in SCOPES}
    server = Hosted(binary, root)
    try:
        say("\n2. Who may read and write what, by the hosted status")
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for what, token in (("no token", None), ("a wrong token", "exg_%s_%s" % ("0" * 12, "0" * 64))):
            check("the answer to " + what, post(server.address, token, ping)[0], 401)
        sessions, rows = {chain: Session(server.address, token) for chain, token in tokens.items()}, []
        for chain, (reads, writes) in SCOPES.items():
            me = sessions[chain].ask("status")[1]["server"]
            check("%s: who it is" % chain, me["chain"], chain.split(" > "))
            check("%s: how that is known" % chain, me["identity_trust"], "credential")
            check("%s: the vaults it may read" % chain, set(me["vaults"]), reads)
            check("%s: the vaults it may write to" % chain, set(me["write_vaults"]), writes)
            rows.append((chain, me["vaults"], me["write_vaults"]))
        bootstrap.show_scopes(rows, say)

        say("\n3. What each writes")
        written = set()
        for name, (chain, vault, lands, note, text) in LINES.items():
            ok, body = write(sessions[chain], vault, note, text, lands if (lands, note) in written else None)
            if not ok:
                problems.append("%s: not written: %s" % (name, body["error"]["message"]))
                continue
            written.add((lands, note))
            ids[name] = body["written"][0]["line_id"]
            check("%s: the vault" % name, body["vault"], lands)
            say("  %-14s %-29s %-12s -> %s" % (name, chain, "vault given" if vault else "no vault", body["vault"]))
        before = tree(root)
        for chain, vault in REFUSED:
            what = "%s: a write to %s" % (chain, vault or "no vault")
            ok, body = write(sessions[chain], vault, "notes/refused.md", "A release", None)
            check(what, "written" if ok else body["error"]["code"], "refused")
            if vault and not ok:
                other = write(sessions[chain], "team/nobody", "notes/refused.md", "A release", None)[1]
                check(what + ", told apart from a vault that does not exist",
                      body["error"]["message"].replace(vault, "team/nobody"), other.get("error", {}).get("message"))
            say("  %-14s %-29s %-12s -> %s" % ("WRITTEN" if ok else body["error"]["code"], chain,
                                               "vault given" if vault else "no vault", vault or "nowhere"))
        check("what the refused writes changed", changed(before, tree(root)), [])

        say("\n4. What each reads")
        # Every line can be found by somebody before anybody is said not to find it.
        deadline = time.monotonic() + WAIT
        for chain, sees in SEES.items():
            while not sees <= given(search(sessions[chain], "detailed"), ids) and time.monotonic() < deadline:
                time.sleep(0.2)
        for chain, sees in SEES.items():
            found, wrong = look(sessions[chain], chain, ids)
            check(chain + ": what it is given", found, {how + name for name in sees for how in WAYS})
            if wrong:
                problems.append("%s was given what it must not see: %s" % (chain, ", ".join(sorted(wrong))))
            say("  %-29s %s" % (chain, "LEAK: " + ", ".join(sorted(wrong)) if wrong else
                                ", ".join(n for n in LINES if "read by vault: " + n in found) or "nothing"))

        say("\n5. Who wrote the team's note, as builder-two reads it")
        say("  %-19s %-17s %-12s %s" % ("author", "its owner", "working for", "line"))
        note = sessions[TWO].ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")[1]
        for name in ("the design", "the change", "the review"):
            chain, text = LINES[name][0], LINES[name][4]
            by = [line["author"] for line in note.get("lines", [])
                  if text in note["text"].splitlines()[line["loc"]["lines"][0] - 1]]
            actor = chain.split(" > ")[-1]
            check(name + ": its author", [{k: a.get(k) for k in ("actor", "chain", "owners", "identity_trust")} for a in by],
                  [{"actor": actor, "chain": chain.split(" > "), "owners": {actor: OWNER}, "identity_trust": "credential"}])
            for a in by:
                say("  %-19s %-17s %-12s %s" % (a["actor"], a["owners"].get(a["actor"]),
                                                a["chain"][0] if len(a["chain"]) > 1 else "nobody", text))

        say("\n6. The same root again")
        good = len(problems)
        before = tree(root)
        check("the root is made again", make(), False)
        check("what a bootstrap beside the server changed", changed(before, tree(root)), [])
    finally:
        code = server.stop()
    check("how the server ended", code, 0)
    before = tree(root)
    check("the root is made again", make(), False)
    check("what a bootstrap of the used root changed", changed(before, tree(root)), [])
    check("files that hold a token", [path for path, (_, data) in tree(root, None).items()
                                      if any(token.encode() in data for token in tokens.values())], [])
    server = Hosted(binary, root)
    try:
        found, wrong = look(Session(server.address, tokens[ONE]), ONE, ids)
        check("builder-one after a restart, by the same credential", found, {how + name for name in SEES[ONE] for how in WAYS})
        check("builder-one after a restart: what it must not see", wrong, set())
    finally:
        code = server.stop()
    check("how the restarted server ended", code, 0)
    say("  config, notes and credentials unchanged; after a restart the same credential reads the same"
        if len(problems) == good else "  NOT AS BEFORE, see below")
    return problems


def main():
    parser = argparse.ArgumentParser(description="A hosted memory for a person and three agents, played and checked.")
    parser.add_argument("--binary", default=bootstrap.BINARY, help="default: the release build in rattle/rust")
    parser.add_argument("--keep", metavar="FOLDER", help="make the root here, a folder that does not exist, and leave it")
    args = parser.parse_args()
    if not os.path.isfile(args.binary):
        sys.exit("no exograph at %s: build it as README.md says, or give --binary" % args.binary)
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        del os.environ[name]            # a git hook's repository is not the server's
    try:
        if args.keep:
            os.mkdir(args.keep, 0o700)
            problems = run(args.binary, args.keep)
        else:
            with tempfile.TemporaryDirectory() as folder:
                problems = run(args.binary, os.path.join(folder, "shared"))
    except (bootstrap.Refused, RuntimeError, OSError, subprocess.SubprocessError, http.client.HTTPException) as why:
        problems = ["it stopped: %s" % why]
    print("\n%s" % ("FAIL\n" + "\n".join(problems) if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
