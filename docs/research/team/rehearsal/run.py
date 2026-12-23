#!/usr/bin/env python3
"""The team pilot, rehearsed on one machine with invented people and invented notes.

    python3 docs/research/team/rehearsal/run.py --binary <exograph> [--report <file>]

It plays the four parts of the pilot (membership, handoff, departure, recovery) against
a real hosted server on a loopback address, in a temporary root, and then holds the
pilot's counting script (../measure.py) against what it knows it wrote. Python standard
library, git and an Exograph binary; no network beyond the loopback address, no model,
no key.

**A run of this is a rehearsal, never a result.** No person takes part. It shows that
the steps of the kit can be carried out and what the server does at each; it says
nothing about whether a team would keep using Exograph. README.md, beside this file,
records a run.

The people: Mina leads the team `harbour` and leaves; Tomas stays; Priya joins; Ivo is
in the organisation and not in the team. Everything they write is made up here.
"""

import argparse
import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import measure  # noqa: E402  (the pilot's counting script, beside this folder)

RELEASE, FREEZE = "decisions/release.md", "decisions/freeze.md"
TEAM = "team/harbour"
COMMIT_WITHIN = 30      # seconds a hosted commit may take here, at `commit_seconds = 1`
NINTH = "The Juniper beta opens on Tuesday 9 March 2027"
ELEVENTH = "The Juniper beta opens on Thursday 11 March 2027"


class Failed(Exception):
    """A step did not go as the kit says it does."""


def expect(got, want, what):
    if got != want:
        raise Failed(f"{what}: expected {want!r}, got {got!r}")


def eventually(probe, what, seconds=60):
    """Wait for something the server does in the background: indexing, or a commit. What
    a probe finds counts only if the probe came back within the limit."""
    deadline = time.monotonic() + seconds
    while True:
        got = probe()
        if time.monotonic() > deadline:
            raise Failed(f"{what}: not within {seconds} s")
        if got:
            return got
        time.sleep(0.2)


def config(people, agents, commit_seconds):
    """An `exograph.toml` of schema 2. `people` maps a name to its teams, `agents` a name
    to its owner and teams."""
    text = ['schema       = 2', 'organisation = "harbour-works"', '']
    for name, teams in people.items():
        text += [f"[people.{name}]", f"teams = {json.dumps(teams)}", ""]
    for name, (owner, teams) in agents.items():
        text += [f"[agents.{name}]", f'owner = "{owner}"', f"teams = {json.dumps(teams)}", ""]
    text += ["[hosted]", f"commit_seconds = {commit_seconds}", ""]
    return "\n".join(text)


class Host:
    """What the person who runs the server does: the root, its config, its credentials."""

    def __init__(self, binary, root):
        self.binary, self.root = binary, str(root)

    def run(self, *args, check=True):
        done = subprocess.run([self.binary, *args], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=300)
        if check and done.returncode != 0:
            raise Failed(f"exograph {' '.join(args[:2])} failed: {done.stderr.strip()[-500:]}")
        return done

    def configure(self, people, agents, commit_seconds=1):
        with open(os.path.join(self.root, "exograph.toml"), "w", encoding="utf-8") as file:
            file.write(config(people, agents, commit_seconds))

    def issue(self, *chain, check=True):
        """A credential for the chain: `--as` the last identity, `--for` each one before."""
        flags = ["--as", chain[-1]]
        for identity in chain[:-1]:
            flags += ["--for", identity]
        done = self.run("credential", "issue", "--root", self.root, *flags, check=check)
        return json.loads(done.stdout) if done.returncode == 0 else None

    def revoke(self, credential):
        self.run("credential", "revoke", "--root", self.root, credential["id"])

    def state_of(self, credential):
        listed = json.loads(self.run("credential", "list", "--root", self.root).stdout)
        return next(item["state"] for item in listed if item["id"] == credential["id"])

    def sync(self):
        self.run("sync", "--root", self.root, "--no-fetch")

    def ask(self, identity, tool, args):
        """One call with no server, as the host can make it on a stopped root: the answer,
        or the error's code. The identity is taken on trust (`local`), so this is for
        checking a root, not for anyone's daily use."""
        done = self.run("call", "--root", self.root, "--as", identity, tool, json.dumps(args),
                        check=False)
        try:
            body = json.loads(done.stdout)
        except ValueError:
            raise Failed(f"call {tool} as {identity}: {done.stderr.strip()[-300:]}") from None
        return body["error"]["code"] if "error" in body else body



class Server:
    """One `exograph serve --http` on a loopback port the system picks."""

    def __init__(self, host, command=None, patience=60):
        self.said = []
        self.address = None
        self.proc = subprocess.Popen(
            command or [host.binary, "serve", "--root", host.root, "--http", "127.0.0.1:0"],
            stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
        # Standard error is read on a thread of its own, from the first line on, so that
        # the server never waits on a full pipe and this never waits on a silent one: not
        # on a server that says nothing, nor on one whose pipe a child of it holds open.
        named = threading.Event()
        self.reader = threading.Thread(target=self._read, args=(named,), daemon=True)
        self.reader.start()
        if not named.wait(patience) or self.address is None:
            self.proc.kill()
            self.proc.wait(timeout=30)
            self._close(patience=2)
            raise Failed("the server named no address: " + "".join(self.said)[-800:])

    def _read(self, named):
        try:
            for line in self.proc.stderr:
                self.said.append(line)
                if self.address is None and " over HTTP at http://" in line:
                    self.address = line.split(" over HTTP at http://")[1].split("/")[0]
                    named.set()
        except ValueError:      # the pipe was closed under the read
            pass
        named.set()             # the end of the output, address or not

    def stop(self):
        """SIGTERM: the graceful stop of contract 7.4. Returns the exit status."""
        self.proc.send_signal(signal.SIGTERM)
        status = self.proc.wait(timeout=90)
        self._close()
        return status

    def kill(self):
        """SIGKILL: the host dies, with no chance to commit."""
        self.proc.kill()
        self.proc.wait(timeout=30)
        self._close()

    def _close(self, patience=10):
        """Close the pipe once its reader is done. A reader still held by a pipe that
        something else keeps open is left to end with it: closing under it would wait."""
        self.reader.join(timeout=patience)
        if not self.reader.is_alive():
            self.proc.stderr.close()


class Refused(Exception):
    """An HTTP answer that is not 200: `status`, and the body's error code if any."""

    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status


def post(address, path, message, token=None, headers=None):
    send = {"Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"}
    if token:
        send["Authorization"] = "Bearer " + token
    send.update(headers or {})
    connection = http.client.HTTPConnection(address, timeout=60)
    try:
        connection.request("POST", path, json.dumps(message), send)
        response = connection.getresponse()
        return response.status, response.read().decode(), response.getheader("Mcp-Session-Id")
    finally:
        connection.close()


class Client:
    """One MCP session of one credential: what a member's assistant holds open."""

    def __init__(self, server, credential):
        self.address, self.token = server.address, credential["token"]
        self.session, self.next_id = None, 1
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "rehearsal", "version": "1"}})
        self.request("notifications/initialized", answer=False)

    def request(self, method, params=None, answer=True):
        message = {"jsonrpc": "2.0", "method": method}
        if answer:
            message["id"], self.next_id = self.next_id, self.next_id + 1
        if params is not None:
            message["params"] = params
        headers = {"Mcp-Session-Id": self.session,
                   "MCP-Protocol-Version": "2025-06-18"} if self.session else {}
        status, body, session = post(self.address, "/mcp", message, self.token, headers)
        if status not in (200, 202):
            raise Refused(status, body)
        self.session = self.session or session
        if not answer:
            return None
        # The answer is one JSON object, or server-sent events with one on a data line.
        for line in body.splitlines():
            line = line.removeprefix("data:").strip()
            if line.startswith("{"):
                frame = json.loads(line)
                if frame.get("id") == message["id"]:
                    return frame
        raise Failed(f"no answer to {method}: {body[:300]}")

    def call(self, tool, args):
        """The tool's answer, or its error code as a string."""
        frame = self.request("tools/call", {"name": tool, "arguments": args})
        if "error" in frame:
            raise Failed(f"{tool}: {frame['error']}")
        result = frame["result"]
        body = result.get("structuredContent")
        if body is None:
            body = json.loads(result["content"][0]["text"])
        return body["error"]["code"] if "error" in body else body


def refusal(action):
    """The HTTP status an action is refused with, or None when it is served."""
    try:
        action()
    except Refused as refused:
        return refused.status
    return None


def tree(folder, skip=(), git=True):
    """Every file under a folder with its mode and its bytes' SHA-256, leaving out the
    named top-level entries: what a copy has to reproduce. Each vault's `.git` is part
    of it, unless `git` is false: a running server commits on its own."""
    found = {}
    for parent, folders, files in os.walk(folder):
        relative = os.path.relpath(parent, folder)
        folders[:] = sorted(name for name in folders if (git or name != ".git")
                            and not (relative == "." and name in skip))
        for name in files:
            if relative == "." and name in skip:
                continue
            path = os.path.join(parent, name)
            if os.path.islink(path):
                found[os.path.relpath(path, folder)] = ("link", os.readlink(path))
                continue
            with open(path, "rb") as file:
                found[os.path.relpath(path, folder)] = (
                    stat.S_IMODE(os.stat(path).st_mode), hashlib.sha256(file.read()).hexdigest())
    return found


def git(vault_dir, *args):
    done = subprocess.run(["git", "-C", vault_dir, *args], capture_output=True,
                          encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:
        raise Failed(f"git {args[0]} in {vault_dir}: {done.stderr.strip()[-300:]}")
    return done.stdout


def commits(vault_dir):
    """The vault's commits, newest first: (subject, the write ids of its `Exograph-Write:`
    trailers)."""
    if not os.path.isdir(os.path.join(vault_dir, ".git")):
        return []
    done = subprocess.run(["git", "-C", vault_dir, "log", "-z", "--format=%s%n%b"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:      # a vault with no commit yet
        return []
    found = []
    for message in filter(None, (part.strip("\n") for part in done.stdout.split("\0"))):
        lines = message.splitlines()
        found.append((lines[0], [line.split(": ", 1)[1].strip() for line in lines[1:]
                                 if line.startswith("Exograph-Write: ")]))
    return found


def committed_writes(vault_dir):
    """The write ids the vault's commits name, one `Exograph-Write:` trailer each."""
    return [write for _, writes in commits(vault_dir) for write in writes]


def hosted_commits(vault_dir, what):
    """Every commit of the vault is one the hosted server made as contract 7.7 says: its
    subject counts the writes its trailers name."""
    for subject, writes in commits(vault_dir):
        expect(subject, f"exograph: {len(writes)} write" + ("s" if len(writes) != 1 else ""),
               f"the subject of a commit of {what}")


def back_up(root, backup):
    """The copy the kit asks for: the config and every vault whole, with its `.git` and
    `.exograph`. Never `credentials/` or `index/`. The destination must be new."""
    os.mkdir(backup, 0o700)
    shutil.copy2(os.path.join(root, "exograph.toml"), backup)
    for name in ("vaults", "mirrors"):
        if os.path.isdir(os.path.join(root, name)):
            shutil.copytree(os.path.join(root, name), os.path.join(backup, name), symlinks=True)


def restore(backup, destination):
    """A backup put into a destination that does not exist yet. An existing one is left
    exactly as it is: `os.mkdir` fails first."""
    os.mkdir(destination, 0o700)
    shutil.copy2(os.path.join(backup, "exograph.toml"), destination)
    for name in ("vaults", "mirrors"):
        if os.path.isdir(os.path.join(backup, name)):
            shutil.copytree(os.path.join(backup, name), os.path.join(destination, name),
                            symlinks=True)


def holds(folder, needles, named=""):
    """Which of the byte strings occur in any file under the folder, `.git` included, or
    only in the files whose names start with `named`. A file that a running server
    takes away while this reads is passed over."""
    found = set()
    for parent, _, files in os.walk(folder):
        for name in files:
            if not name.startswith(named):
                continue
            try:
                with open(os.path.join(parent, name), "rb") as file:
                    data = file.read()
            except FileNotFoundError:
                continue
            found |= {needle for needle in needles if needle.encode() in data}
    return found


class Rehearsal:
    def __init__(self, binary, work):
        self.work = work
        self.host = Host(binary, os.path.join(work, "root"))
        os.mkdir(self.host.root, 0o700)
        self.people = {"mina": ["harbour"], "tomas": ["harbour"], "ivo": []}
        self.agents = {"mina-assistant": ("person:mina", []),
                       "harbour-bot": ("team:harbour", ["harbour"])}
        self.keys = {}          # who holds which credential
        self.checksums = {}     # the checksum each note had after its last write
        self.writes = []        # every write made: vault, write id, line id, who really wrote it
        self.servers = []       # every server started, so that none outlives the run
        self.log = []           # (stage, what was checked), in order
        self.stage = None
        self.seen = {}          # things one stage keeps for a later one
        self.record = os.path.join(work, "removals.txt")   # the host's, outside the root
        self.timings = {}       # what the run timed, for the report: never a field result

    def checked(self, what):
        self.log.append((self.stage, what))

    def serve(self, host):
        self.servers.append(Server(host))
        return self.servers[-1]

    def removed(self, vault):
        """The host writes down that a vault leaves the root, before taking it out."""
        with open(self.record, "a", encoding="utf-8") as file:
            file.write(vault + "\n")

    def reconcile(self, host):
        """After a restore, before a server starts: every removal the host's record holds
        is done again, whatever the age of the backup. One the backup already reflects
        changes nothing."""
        if not os.path.isfile(self.record):
            return
        with open(self.record, encoding="utf-8") as file:
            for vault in file.read().split():
                folder = os.path.join(host.root, "vaults", *vault.split("/"))
                if os.path.isdir(folder):
                    shutil.rmtree(folder)

    def close(self):
        """Stop whatever a failed step left running."""
        for server in self.servers:
            if server.proc.poll() is None:
                server.kill()

    def write(self, client, really, note, text, vault=None, category="decision",
              provenance="stated", title=None):
        """One observation through `note_append`. `really` is the person who made the
        write, whatever credential it was made with."""
        args = {"note": note, "observations": [{"category": category, "text": text,
                                                "provenance": provenance,
                                                "unsourced": "invented for the rehearsal"}]}
        if vault:
            args["vault"] = vault
        key = (vault or "private:" + really, note)
        if key in self.checksums:
            args["expected_checksum"] = self.checksums[key]
        else:
            args["title"] = title or note
        before = datetime.datetime.now(datetime.timezone.utc).date()
        answer = client.call("note_append", args)
        if not isinstance(answer, dict):
            raise Failed(f"the write of {text!r} was refused: {answer}")
        self.checksums[key] = answer["checksum"]
        after = datetime.datetime.now(datetime.timezone.utc).date()
        self.writes.append({"vault": answer["vault"], "id": answer["write_id"],
                            "line_id": answer["written"][0]["line_id"], "really": really,
                            "for": answer["author"]["chain"][0],
                            # The UTC day of the write, or None when midnight passed in it.
                            "day": before if before == after else None})
        return answer

    def lines_of(self, reader, vault, note, count=None):
        """The observation lines a caller reads in a note, or the error code. `reader` is a
        client of the running server, or an identity for a one-shot call on a stopped root.
        With `count`, it waits until the server has indexed that many lines."""
        args = {"vault": vault, "note": note, "verbosity": "detailed"}

        def read():
            answer = (self.host.ask(reader, "read", args) if isinstance(reader, str)
                      else reader.call("read", args))
            return answer if isinstance(answer, str) else answer["lines"]

        if count is None:
            return read()
        return eventually(lambda: [lines for lines in [read()] if len(lines) == count],
                          f"{count} lines in {vault}/{note}")[0]

    # ---- readiness ----

    def readiness(self):
        self.stage = "readiness"
        host = self.host
        host.configure(self.people, self.agents)
        for name, chain in (("mina", ["person:mina"]),
                            ("mina-assistant", ["person:mina", "agent:mina-assistant"]),
                            ("mina-assistant alone", ["agent:mina-assistant"]),
                            ("tomas", ["person:tomas"]), ("ivo", ["person:ivo"])):
            self.keys[name] = host.issue(*chain)
        folder = os.path.join(host.root, "credentials")
        expect(stat.S_IMODE(os.stat(folder).st_mode), 0o700, "mode of credentials/")
        expect({stat.S_IMODE(os.stat(os.path.join(folder, name)).st_mode)
                for name in os.listdir(folder)}, {0o600}, "modes of the credential files")
        tokens = [key["token"] for key in self.keys.values()]
        expect(holds(host.root, tokens), set(), "tokens kept in the root")
        listed = host.run("credential", "list", "--root", host.root).stdout
        # How many tokens, not which: a failure here must not print one.
        expect((sorted(key["id"] for key in self.keys.values()),
                sum(token in listed for token in tokens), "token" in listed),
               (sorted(item["id"] for item in json.loads(listed)), 0, False),
               "the credentials `credential list` shows, and any token in it")
        self.checked("credential files are private, and the root keeps no token")

        self.server = self.serve(host)
        expect(self.server.address.startswith("127.0.0.1:"), True, "a loopback address")
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        address, good = self.server.address, self.keys["tomas"]["token"]
        expect(post(address, "/mcp", ping)[0], 401, "a request with no token")
        expect(post(address, "/mcp", ping, good[:-1] + ("0" if good[-1] != "0" else "1"))[0],
               401, "a request with a wrong token")
        expect(post(address, "/mcp", ping, good, {"Host": "memory.example"})[0], 403,
               "a request for a Host the server was not given")
        expect(post(address, "/mcp", ping, good, {"Origin": "http://" + address})[0], 403,
               "a request from a browser page")
        self.checked("no token and a wrong token are 401; another Host or an Origin is 403")

        tomas = Client(self.server, self.keys["tomas"])
        caller = tomas.call("status", {})["server"]
        expect((caller["chain"], caller["identity_trust"]), (["person:tomas"], "credential"),
               "who the server says Tomas is")
        expect(caller["write_vaults"][0], "person/tomas", "where Tomas writes by default")
        self.checked("the server takes the caller from the credential (`identity_trust: "
                     "credential`)")

    # ---- membership ----

    def membership(self):
        self.stage = "membership"
        host, server = self.host, self.server
        assistant = Client(server, self.keys["mina-assistant"])
        first = self.write(assistant, "person:mina", RELEASE, NINTH, vault=TEAM,
                           title="Release day")
        expect((first["author"]["actor"], first["author"]["chain"], first["author"]["owners"],
                first["author"]["identity_trust"]),
               ("agent:mina-assistant", ["person:mina", "agent:mina-assistant"],
                {"agent:mina-assistant": "person:mina"}, "credential"),
               "the author of the team's first decision")
        written = time.monotonic()
        team = os.path.join(host.root, "vaults", "team", "harbour")
        eventually(lambda: first["write_id"] in committed_writes(team),
                   "a commit of the team's first write", COMMIT_WITHIN)
        self.timings["first_commit_seconds"] = round(time.monotonic() - written, 1)
        hosted_commits(team, "the team's vault")
        mina = Client(server, self.keys["mina"])
        expect("failed_commits" in mina.call("status", {})["vault"], False,
               "`vault.failed_commits` in `status`")
        self.checked(f"the first write is committed within {COMMIT_WITHIN} s at "
                     "`commit_seconds = 1`, under the subject `exograph: <n> write(s)`, "
                     "and `status` reports no failed commit")
        private = self.write(mina, "person:mina", "notes/handover.md",
                             "Ask Tomas about the staging freeze", title="Handover")
        expect(private["vault"], "person/mina", "where a write with no vault goes")

        tomas, ivo = Client(server, self.keys["tomas"]), Client(server, self.keys["ivo"])
        hit = eventually(lambda: tomas.call("search", {"query": "Juniper beta",
                                                       "verbosity": "detailed"})["hits"],
                         "Tomas finds the decision")
        expect([(h["loc"]["vault"], h["loc"]["note"], h["line"]["author"]) for h in hit],
               [(TEAM, RELEASE, first["author"])], "what Tomas finds, and by whom")
        expect(self.lines_of(tomas, "person/mina", "notes/handover.md"), "not_found",
               "Tomas reading Mina's private note")
        self.checked("a member finds the team's decision with its whole author record, and "
                     "not a colleague's private note")

        found = ivo.call("search", {"query": "Juniper beta"})
        expect((found["hits"], TEAM in found["vaults"]), ([], False),
               "what someone outside the team finds")
        expect(self.lines_of(ivo, TEAM, RELEASE), "not_found", "an outsider reading by path")
        self.checked("someone in the organisation but not the team finds nothing, and is "
                     "told `not_found`")

        # Ivo never writes, so no write log names him. His search is on the host's disk
        # all the same: the server keeps recent tool calls for its live view (7.8 row 100).
        words = "where is the harbour wifi password"
        ivo.call("search", {"query": words})
        index = os.path.join(host.root, "index")
        eventually(lambda: holds(index, [words], named="events-v1"),
                   "the words of a search in the record of calls under index/")
        expect(holds(os.path.join(host.root, "vaults"), [words]), set(),
               "the words of a search in any vault")
        expect(holds(index, [NINTH], named="events-v1"), set(),
               "the text of a note in the record of calls")
        self.checked("a search that wrote nothing is in no vault and no write log, but its "
                     "words are in the server's record of recent calls (`index/events-v1*`), "
                     "which the host can read; the text of the note it was served is not")

        # Priya is not a member yet: there is nothing to issue a credential for.
        expect(host.issue("person:priya", check=False), None,
               "a credential for someone the config does not name")
        self.people["priya"] = ["harbour"]
        self.agents["priya-assistant"] = ("person:priya", [])
        host.configure(self.people, self.agents)      # the server is not restarted
        self.keys["priya-assistant"] = host.issue("person:priya", "agent:priya-assistant")
        priya = Client(server, self.keys["priya-assistant"])
        expect([line["author"] for line in self.lines_of(priya, TEAM, RELEASE)],
               [first["author"]], "what a new member reads of the decision")
        self.checked("a person added to the config of a running server joins with her first "
                     "request, and reads who wrote what was there before her")

        own = self.write(priya, "person:priya", "notes/first.md",
                         "Read the release notes in the first week", title="First week")
        expect(own["vault"], "person/priya", "where a new member's write goes by default")
        expect(self.lines_of(tomas, "person/priya", "notes/first.md"), "not_found",
               "a colleague reading the new member's private note")
        self.write(priya, "person:priya", "notes/kickoff.md", "Kick-off: a line for the team",
                   vault=TEAM, title="Kick-off")
        self.lines_of(tomas, TEAM, "notes/kickoff.md", count=1)
        self.checked("sharing is opt-in: a write goes to the writer's own vault unless it "
                     "names the team's")

    # ---- handoff ----

    def handoff(self):
        self.stage = "handoff"
        server = self.server
        mina = Client(server, self.keys["mina"])
        self.write(mina, "person:mina", RELEASE, "Priya takes over the Juniper release from Mina",
                   vault=TEAM, category="status")

        # Priya's assistant starts with no conversation to go on: only the memory.
        priya = Client(server, self.keys["priya-assistant"])
        old = self.lines_of(priya, TEAM, RELEASE, count=2)[0]
        expect((old["author"]["chain"][0], old["provenance"], NINTH in self.text(priya, old)),
               ("person:mina", "stated", True), "what Priya learns of the decision she takes on")
        moved = self.write(priya, "person:priya", RELEASE,
                           f"{ELEVENTH} [[Release day#^{old['loc']['line_id']}]]",
                           vault=TEAM, category="supersedes")

        # Tomas works through the team's agent, with a credential exchanged from his own.
        status, body, _ = post(server.address, "/credential/exchange", {"agent": "harbour-bot"},
                               self.keys["tomas"]["token"])
        expect(status, 200, "exchanging Tomas's credential for the team agent")
        self.keys["tomas via harbour-bot"] = json.loads(body)
        bot = Client(server, self.keys["tomas via harbour-bot"])
        current = eventually(
            lambda: [hit for hit in bot.call("search", {"query": "Juniper beta opens",
                                                        "verbosity": "detailed"})["hits"]
                     if hit["loc"]["line_id"] == moved["written"][0]["line_id"]],
            "the team agent finds the new date")[0]
        expect(current["line"]["author"]["chain"], ["person:priya", "agent:priya-assistant"],
               "who moved the date")
        lines = self.lines_of(bot, TEAM, RELEASE, count=3)
        expect([line["loc"]["line_id"] for line in lines if line.get("superseded_by")],
               [old["loc"]["line_id"]], "the line that is marked as replaced")
        expect(lines[0]["author"], old["author"], "the author of the replaced line")
        self.checked("the person taking over reads the decision and who stated it, replaces "
                     "it by line id, and the first line stays with its author")

        freeze = self.write(bot, "person:tomas", FREEZE,
                            "Staging freezes two days before the Juniper beta opens",
                            vault=TEAM, provenance="inferred", title="Staging freeze")
        expect((freeze["author"]["chain"], freeze["author"]["owners"]),
               (["person:tomas", "agent:harbour-bot"], {"agent:harbour-bot": "team:harbour"}),
               "the author of a line written through the team's agent")
        self.checked("a line written through the team's agent names the member it acted for "
                     "and the team that owns it")

        # A token passed to a colleague. The record cannot show this; only people can.
        borrowed = Client(server, self.keys["priya-assistant"])
        slip = self.write(borrowed, "person:tomas", FREEZE,
                          "The freeze covers the mobile build too", vault=TEAM)
        expect(slip["author"]["chain"][0], "person:priya",
               "whose name a line written with a borrowed token carries")
        self.checked("a line written with a colleague's token carries the colleague's name: "
                     "the files cannot show it, so the sample has to")

    def text(self, reader, line):
        """The text of one line of a note as the caller reads it."""
        note = reader.call("read", {"vault": line["loc"]["vault"], "note": line["loc"]["note"]})
        return note["text"].split("\n")[line["loc"]["lines"][0] - 1]

    # ---- departure ----

    def departure(self):
        self.stage = "departure"
        host, server = self.host, self.server
        tomas = Client(server, self.keys["tomas"])
        priya = Client(server, self.keys["priya-assistant"])
        mina = Client(server, self.keys["mina"])           # a session open when she leaves
        shared_before = {RELEASE: self.lines_of(tomas, TEAM, RELEASE, count=3),
                         FREEZE: self.lines_of(tomas, TEAM, FREEZE, count=2)}
        files_before = tree(os.path.join(host.root, "vaults"), git=False)

        del self.people["mina"]
        host.configure(self.people, self.agents)          # the server is not restarted
        expect(refusal(lambda: mina.call("status", {})), 401,
               "the next request of a session Mina had open")
        for name in ("mina", "mina-assistant", "mina-assistant alone"):
            expect(refusal(lambda name=name: Client(server, self.keys[name])), 401,
                   f"a new session with the credential of {name}")
        self.checked("removing a person from the config refuses her credentials, her open "
                     "session and her personal agent at the next request, with no restart")

        expect({note: self.lines_of(tomas, TEAM, note) for note in (RELEASE, FREEZE)},
               shared_before, "the team's notes after Mina left")
        expect(tree(os.path.join(host.root, "vaults"), git=False), files_before,
               "the vaults' files")
        for reader in (tomas, priya):
            expect(self.lines_of(reader, "person/mina", "notes/handover.md"), "not_found",
                   "a colleague reading the private note of someone who left")
            expect("person/mina" in reader.call("status", {})["server"]["vaults"], False,
                   "her vault among a colleague's")
        self.checked("what she shared stays, byte for byte and with her author record; her "
                     "private vault is in nobody's reach")

        # Her credentials are refused, but nothing has revoked them.
        expect(host.state_of(self.keys["mina"]), "live",
               "`credential list` on the credential of someone who left")
        self.people["mina"] = []                          # the same name, given to someone new
        host.configure(self.people, self.agents)
        revived = Client(server, self.keys["mina"])
        expect(isinstance(self.lines_of(revived, "person/mina", "notes/handover.md"), list), True,
               "the old token reading that name's private vault, once the name is back")
        for name in ("mina", "mina-assistant", "mina-assistant alone"):
            host.revoke(self.keys[name])
        expect(refusal(lambda: Client(server, self.keys["mina"])), 401,
               "the old token after it is revoked")
        expect(host.state_of(self.keys["mina"]), "revoked", "`credential list` after revoking")
        del self.people["mina"]
        host.configure(self.people, self.agents)
        self.checked("an unrevoked credential works again when its name returns to the "
                     "config: departure is removing the person and revoking, both")

        after = self.write(priya, "person:priya", RELEASE,
                           "Release questions go to Priya now", vault=TEAM, category="status")
        lines = self.lines_of(tomas, TEAM, RELEASE, count=4)
        expect([line["author"] for line in lines[:3]],
               [line["author"] for line in shared_before[RELEASE]],
               "the authors of the earlier lines once someone has written after them")
        expect(lines[3]["write_id"], after["write_id"], "the write id of the newest line")
        self.checked("a write after the departure changes no earlier author")

    # ---- recovery ----

    def answers(self, root_host):
        """What each remaining caller is told, by one-shot calls on a stopped root."""
        told = {}
        for who in ("person:tomas", "person:priya", "person:ivo"):
            told[who] = {
                "vaults": root_host.ask(who, "status", {})["server"]["vaults"],
                "search": root_host.ask(who, "search", {"query": "Juniper beta freeze",
                                                        "verbosity": "detailed", "limit": 20}),
                "reads": {f"{vault}/{note}": root_host.ask(
                    who, "read", {"vault": vault, "note": note, "verbosity": "detailed"})
                    for vault, note in ((TEAM, RELEASE), (TEAM, FREEZE),
                                        (TEAM, "notes/kickoff.md"),
                                        ("person/priya", "notes/first.md"),
                                        ("person/mina", "notes/handover.md"))},
            }
        return told

    def recovery(self):
        self.stage = "recovery"
        host = self.host
        vaults = os.path.join(host.root, "vaults")

        # A graceful stop commits what is pending.
        expect(self.server.stop(), 0, "the exit status after SIGTERM")
        for vault in sorted({write["vault"] for write in self.writes}):
            folder = os.path.join(vaults, *vault.split("/"))
            expect(sorted(committed_writes(folder)),
                   sorted(write["id"] for write in self.writes if write["vault"] == vault),
                   f"the writes the commits of {vault} name")
            expect(git(folder, "status", "--porcelain"), "", f"uncommitted files in {vault}")
            hosted_commits(folder, vault)
        self.checked("after SIGTERM every write is in a commit of its vault, named once by "
                     "an `Exograph-Write:` trailer, and nothing is left uncommitted")

        host.sync()
        self.seen["use before"] = measure.use(host.root, self.start, 1)
        self.seen["writes before"] = list(self.writes)
        # Last week's backup, made while her private vault was still on the host.
        early = os.path.join(self.work, "backup-early")
        back_up(host.root, early)

        # Mina asks for her private notes and for their removal from the host.
        told = self.answers(host)
        export = os.path.join(self.work, "export-mina")
        os.mkdir(export, 0o700)
        self.removed("person/mina")       # written down first: a loss in between is safe
        shutil.move(os.path.join(vaults, "person", "mina"), export)
        host.sync()
        expect(self.answers(host), told, "what the others are told once her vault is gone")
        self.seen["told at the stop"] = told
        expect(os.path.isfile(os.path.join(export, "mina", "notes", "handover.md")), True,
               "her note in the copy she is given")
        self.checked("with the server stopped, her private vault can be handed to her and "
                     "removed; nobody else's answers change")

        # The host dies with a write that no commit holds yet.
        host.configure(self.people, self.agents, commit_seconds=3600)
        server = self.serve(host)
        tomas = Client(server, self.keys["tomas"])
        last = self.write(tomas, "person:tomas", FREEZE,
                          "Written minutes before the host died", vault=TEAM, category="status")
        server.kill()
        team = os.path.join(vaults, "team", "harbour")
        expect(last["write_id"] in committed_writes(team), False,
               "a commit for the write made just before the kill")
        host.sync()
        told = self.answers(host)
        expect([line["write_id"] for line in told["person:tomas"]["reads"][f"{TEAM}/{FREEZE}"]
                ["lines"]][-1], last["write_id"], "the last write, read from the files")

        # The backup: the config and the vaults, whole. Then the original is gone.
        backup, clone = os.path.join(self.work, "backup"), os.path.join(self.work, "clone")
        back_up(host.root, backup)
        backed_up = time.monotonic()
        expect(sorted(os.listdir(backup)), ["exograph.toml", "vaults"], "what the backup holds")
        secrets = [key["token"] for key in self.keys.values()]
        for name in os.listdir(os.path.join(host.root, "credentials")):
            with open(os.path.join(host.root, "credentials", name), encoding="utf-8") as file:
                secrets.append(json.load(file)["token_sha256"])
        expect(holds(backup, secrets), set(), "tokens or their hashes in the backup")
        git(self.work, "clone", "--quiet", team, clone)
        with open(os.path.join(clone, *FREEZE.split("/")), encoding="utf-8") as file:
            expect("Written minutes before the host died" in file.read(), False,
                   "the uncommitted line in a `git clone` of the vault")
        files = tree(host.root, skip=("credentials", "index", ".lock"))
        shutil.rmtree(host.root)
        lost = time.monotonic()
        self.checked("a kill leaves the last write in the files but in no commit: a copy of "
                     "the working trees keeps it, a `git clone` of the vault does not")

        # Restore into a destination that does not exist yet.
        restored = Host(host.binary, os.path.join(self.work, "restored"))
        restore(backup, restored.root)
        expect(tree(restored.root), files, "the files of the restored root")
        self.reconcile(restored)
        restored.sync()
        expect(tree(restored.root, skip=("index", ".lock")), files,
               "the files of the restored root once it is indexed")
        expect(self.answers(restored), told, "what each caller is told from the restored root")
        self.checked("restored into an empty destination and indexed again, the root has the "
                     "same files, modes and git history, and gives each caller the same "
                     "answers: text, authors, write ids, and refusals")

        # Credentials are not in the backup: the old tokens are dead, and new ones are issued.
        restored.configure(self.people, self.agents, commit_seconds=1)
        server = self.serve(restored)
        expect(refusal(lambda: Client(server, self.keys["tomas"])), 401,
               "a token of the lost host, on the restored one")
        priya = Client(server, restored.issue("person:priya", "agent:priya-assistant"))
        expect(self.lines_of(priya, TEAM, FREEZE)[-1]["write_id"], last["write_id"],
               "the last write, read by a member with a new credential")
        # From the loss to a member reading her team's last line from the restored server.
        self.timings["recovery_seconds"] = round(time.monotonic() - lost, 1)
        self.timings["backup_age_seconds"] = round(lost - backed_up, 1)
        restored_team = os.path.join(restored.root, "vaults", "team", "harbour")
        eventually(lambda: last["write_id"] in committed_writes(restored_team),
                   "the restored server commits the write the kill left pending", COMMIT_WITHIN)
        expect(server.stop(), 0, "the exit status of the restored server")
        hosted_commits(restored_team, "the restored vault")
        expect(sorted(committed_writes(restored_team)),
               sorted(write["id"] for write in self.writes if write["vault"] == TEAM),
               "the writes the restored vault's commits name")
        self.checked("the old tokens are refused, a member with a new credential reads the "
                     "last write, and the restored server commits it with its trailer. The "
                     "time from the loss to that read, and the age of the backup, are in "
                     "the report")
        self.host = restored

        # An older backup brings back what left the host since: the removal is done again.
        older = Host(host.binary, os.path.join(self.work, "restored-early"))
        restore(early, older.root)
        gone = os.path.join(older.root, "vaults", "person", "mina")
        expect(os.path.isdir(gone), True,
               "the private vault of someone who left, in a restore of an older backup")
        self.reconcile(older)
        older.sync()
        expect(os.path.isdir(gone), False, "her private vault once the removal is done again")
        expect(self.answers(older), self.seen["told at the stop"],
               "what each caller is told from the older backup, once reconciled")
        expect(holds(older.root, ["Ask Tomas about the staging freeze"]), set(),
               "a line of her private vault anywhere in the reconciled root")
        self.checked("a restore of a backup made before her vault was removed has the vault "
                     "again; doing every removal of the host's record again, before any "
                     "server starts, leaves none of it and changes nobody else's answers")

    # ---- the measures ----

    def measures(self):
        self.stage = "measures"
        root = self.host.root
        row = lambda who, writes, shared, notes: {  # noqa: E731
            "who": who, "week": 1, "writes": writes, "shared_writes": shared,
            "colleague_notes": notes}

        def counts(result, writes, removed=()):
            for found in result["rows"]:
                expect(found.pop("write_days") in write_days(writes, found["who"], removed),
                       True, f"the days with a write for {found['who']}")
            expect((result["skipped"]["rejected_authors"], result["skipped"]["damaged"],
                    result["skipped"]["unknown_author"]), (0, 0, 0),
                   "author records or log lines the script could not take")
            expect(result["pair_counts"], {"from_week": 1, "people": 3, "distinct": 3,
                                           "possible": 6}, "the pairs of people")
            return result["rows"], result["pairs"]

        # Priya counts three times: her first session was served the team's decision before
        # its two writes, one of them private, and her replacement of the date again.
        pairs = [{"week": 1, "reader": "person:priya", "author": "person:mina", "writes": 3},
                 {"week": 1, "reader": "person:tomas", "author": "person:mina", "writes": 1},
                 {"week": 1, "reader": "person:tomas", "author": "person:priya", "writes": 1}]
        expect(counts(self.seen["use before"], self.seen["writes before"]),
               ([row("person:mina", 3, 2, 0), row("person:priya", 5, 4, 3),
                 row("person:tomas", 1, 1, 1)], pairs),
               "the counts of use before the stop")
        expect(counts(measure.use(root, self.start, 1), self.writes, removed=("person/mina",)),
               ([row("person:mina", 2, 2, 0), row("person:priya", 5, 4, 3),
                 row("person:tomas", 2, 2, 1)], pairs),
               "the counts of use on the restored root")
        # Every day of this run counted as a day with a supervised session: nothing is use.
        days = {self.start, self.start + datetime.timedelta(days=1)}
        asked = measure.use(root, self.start, 1, session_days=days)
        expect((asked["rows"], asked["skipped"]["session_day"]), ([], 9),
               "the counts of use with the days of the run left out")
        # What goes to the supervisor: codes, and no word of who was served whose note.
        codes = {"person:mina": "M01", "person:priya": "M02", "person:tomas": "M03",
                 "person:ivo": "M04", "agent:harbour-bot": "A01"}
        sent = json.dumps(measure.use(root, self.start, 1, codes))
        expect([word for word in ("mina", "tomas", "priya", "ivo", "harbour", "pairs\"")
                if word in sent], [], "names, or who read whom, in the supervisor's counts")
        # Someone who had their counts deleted: no row, no pair, and no number left over.
        without = measure.use(root, self.start, 1, dict(codes, **{"person:mina": "-"}))
        expect(([found["who"] for found in without["rows"]], without["pair_counts"]["distinct"],
                sorted(without["skipped"])),
               (["A01", "M02", "M03", "M04"], 1, sorted(asked["skipped"])),
               "the counts once someone asked to be left out")
        self.checked("the counting script gives the numbers the rehearsal wrote, on the "
                     "restored root too, where a write of the private vault that was "
                     "removed is gone; the borrowed token counts for the wrong person")

        clean = measure.census(root)["counts"]
        expect(clean, dict.fromkeys(clean, 0) | {"lines": 8, "clean": 8},
               "the census of the shared vaults")

        # The team judges a sample. Here the script answers for the people it played.
        rows, total = measure.sample(root, self.start, 1, "rehearsal", 50)
        expect((len(rows), total), (8, 8), "the lines the sample is drawn from")
        really = {write["line_id"]: write["really"] for write in self.writes}
        for line in rows:
            wrong = really[line["line_id"]] != line["chain"].split(" > ")[0]
            line.update(judged_by="self", code="wrong_actor" if wrong else "ok",
                        cause="shared_token" if wrong else "")
        sheet, stripped = os.path.join(self.work, "team.csv"), os.path.join(self.work, "out.csv")
        with open(sheet, "w", encoding="utf-8", newline="") as file:
            measure.write_sheet(rows, measure.TEAM_SHEET, file)
        with open(stripped, "w", encoding="utf-8", newline="") as file:
            measure.write_sheet(measure.strip(sheet, "rehearsal"), measure.SHEET, file)
        with open(stripped, encoding="utf-8") as file:
            sent = file.read()
        expect([word for word in ("mina", "tomas", "priya", "harbour", "Juniper", "decisions")
                if word in sent], [], "names, paths or text in the supervisor's sheet")
        result = measure.rate([stripped])
        expect((result["judged"], result["errors"], result["causes"]["shared_token"],
                result["weeks"][0]["week_lines"]), (8, 1, 1, 8), "the judged sample")
        self.checked("judged against who really wrote each line, the sample has the one "
                     "error the files could not show, and the sheet that leaves the team "
                     "holds no name, path or text")

        # A line typed into a note by hand, as an editor on the host would.
        note = os.path.join(root, "vaults", "team", "harbour", *RELEASE.split("/"))
        with open(note, "a", encoding="utf-8") as file:
            file.write("- [decision] The beta is postponed to April #stated\n")
        found = measure.census(root)["counts"]
        expect(found, dict.fromkeys(found, 0) | {"lines": 9, "clean": 8, "unstamped": 1,
                                                 "unlogged": 1},
               "the census after a hand edit")
        self.host.sync()
        typed = self.lines_of("person:tomas", TEAM, RELEASE)[-1]["author"]
        expect((typed["actor"], typed["origin"]), ("agent:mina-assistant", "implicit"),
               "who a line typed by hand is given to")
        self.checked("a line typed into a note is given to the note's first author, here "
                     "the agent of someone who left; the census counts it")

    def run(self):
        self.start = datetime.datetime.now(datetime.timezone.utc).date()
        for stage in (self.readiness, self.membership, self.handoff, self.departure,
                      self.recovery, self.measures):
            stage()
        return self.log


def write_days(writes, who, removed=()):
    """The numbers of days a count may give `who`, from the days this script saw a write
    made for them, up to the moment the count was taken: `writes` is the list as it was
    then. A write made across midnight has no known day, and then one more may count."""
    days = [write["day"] for write in writes
            if write["for"] == who and write["vault"] not in removed]
    known = len({day for day in days if day})
    return range(known or 1, known + 1 + days.count(None))


def describe(binary):
    with open(binary, "rb") as file:
        digest = hashlib.sha256(file.read()).hexdigest()
    version = subprocess.run([binary, "--version"], capture_output=True, encoding="utf-8",
                             timeout=60).stdout.strip()
    return {"version": version, "sha256": digest}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join("rattle", "rust", "target", "debug",
                                                         "exograph"))
    parser.add_argument("--report", help="write what was checked to this file, as JSON")
    parser.add_argument("--keep", help="an empty or new directory to run in, kept afterwards")
    args = parser.parse_args(argv)
    binary = os.path.abspath(args.binary)
    if not os.path.isfile(binary):
        print(f"run.py: no Exograph binary at {binary}; build one or pass --binary",
              file=sys.stderr)
        return 2
    if args.keep:
        os.makedirs(args.keep, exist_ok=True)
        if os.listdir(args.keep):
            print(f"run.py: {args.keep} is not empty", file=sys.stderr)
            return 2
    work = args.keep or tempfile.mkdtemp(prefix="exograph-team-rehearsal-")
    rehearsal = Rehearsal(binary, work)
    try:
        log = rehearsal.run()
        rehearsal.stage = "report"
        if args.report:
            # Before the last line: a run whose report could not be written did not pass.
            with open(args.report, "w", encoding="utf-8") as file:
                json.dump({"kind": "rehearsal", "people": "none: every caller is this script",
                           "exograph": describe(binary), "timings": rehearsal.timings,
                           "checks": [{"stage": stage, "checked": what}
                                      for stage, what in log]}, file, indent=2)
                file.write("\n")
    except (Failed, Refused) as failed:
        print(f"FAIL  {rehearsal.stage}: {failed}", file=sys.stderr)
        return 1
    except (OSError, http.client.HTTPException, subprocess.SubprocessError) as broke:
        # A server that stops answering, a command that hangs, a file that is not there.
        print(f"FAIL  {rehearsal.stage}: {type(broke).__name__}: {broke}", file=sys.stderr)
        return 1
    finally:
        rehearsal.close()
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    for stage, what in log:
        print(f"{stage:<11} {what}")
    print(f"PASS  {len(log)} checks. A rehearsal with invented people on one machine: "
          "not a field result.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
