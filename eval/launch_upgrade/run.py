#!/usr/bin/env python3
"""A returning user goes from the published 0.1.0 to a packaged candidate, and back.

    python3 eval/launch_upgrade/run.py --release DIR --name NAME --original DIR [--browser DIR] [--out FILE]

README.md says what is checked. All of it happens in a temporary directory, with a home,
clients and repositories made for it. There is no option that names a home or a memory.
"""
import argparse
import collections
import concurrent.futures
import contextlib
import json
import os
import pathlib
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clients  # noqa: E402
import home as made  # noqa: E402
from home import CODE, DEADLINE, FERRY, MEETING, PLAN, VAULT, differences, digest, install, require, tree  # noqa: E402

# install.sh as it was published with 0.1.0, by its line in that release's SHA256SUMS.
ORIGINAL_INSTALLER = "dc220a59e89c88a2ebe871e11c386a829ff13ed12f57ebd6f8a99e8f2565bacb"
RECIPE = HERE / "recipe.md"
# What the two programs keep for themselves. The rest of a root is the user's.
NEW_INDEX = r"exograph/index/(rattle-v1(/.*)?|events-v1\..*)"
OLD_INDEX = r"exograph/index/(catalog-v1\.sqlite.*|lease\.lock|shards(/.*)?)"
SIDECARS = r"exograph/index/.*\.sqlite-(shm|wal)"        # which 0.1.0 makes even to read
PROGRAM = r"\.local/bin/exograph"
KILLS = 12              # of the first index, each on its own copy
TRIES = 20              # at least, and for DEADLINE seconds, before a point counts as out of reach
WRITES = 12             # that are cut off while the first index is made
TAGS = 20000            # of the repository whose refs are being written at a kill
AIMED = 20              # tries to kill it just then


# ---- the recipe ----

def blocks(text):
    """{step: its commands}: the `sh` block of each numbered section, and `settings`."""
    found = {}
    for section in re.split(r"(?m)^## ", text):
        number = re.match(r"(\d+)\. ", section)
        for info, body in re.findall(r"(?ms)^```sh ?(\w*)\n(.*?)^```$", section):
            key = info or (int(number[1]) if number else None)
            require(key is not None and key not in found, "a block of the recipe that no step has:", body)
            found[key] = body
    require(set(found) == {"settings", 1, 2, 3, 4, 5}, "the recipe has the steps", list(found))
    return found


def follow(home, step, ok=True, me="alice"):
    """Pastes this step of the recipe into a new terminal, and returns what it said. Nothing
    but the step itself stops at a command that fails."""
    said = blocks(RECIPE.read_text(encoding="utf-8"))
    script = said["settings"].replace("ME=alice", "ME=" + me) + said[step]
    done = subprocess.run(["sh", "-c", script], env=home.env, cwd=home.home, capture_output=True, text=True,
                          timeout=DEADLINE)
    require((done.returncode == 0) == ok, "step", step, "ended with", done.returncode, "\n" + done.stdout + done.stderr)
    return done.stdout + done.stderr


def interrupt_installer(home):
    # The recipe pipes the installer into sh. Make mv a function in that
    # shell so the installer kills only itself, even if its caller exits.
    shell = home.stubs / "sh"
    shell.write_text("""#!/bin/sh
if [ "$#" -gt 0 ]; then exec /bin/sh "$@"; fi
{ echo 'mv() { [ "$$" -gt 1 ] && kill -9 "$$"; }'; cat; } | /bin/sh
""", encoding="utf-8")
    shell.chmod(0o755)
    try:
        return follow(home, 2, ok=False)
    finally:
        shell.unlink()


# ---- answers ----

def plain(answer):
    """An answer without what may differ between two programs or two runs: scores, cursors,
    times of a check, and which process has the lease."""
    if isinstance(answer, list):
        return [plain(x) for x in answer]
    if not isinstance(answer, dict):
        return answer
    skip = {"score", "cursor", "checked_at", "indexed_at", "role", "version"}
    return {k: plain(v) for k, v in answer.items() if k not in skip}


def where(got, want, path="answer"):
    """The first place at which two answers differ."""
    if isinstance(got, dict) and isinstance(want, dict):
        for k in sorted(set(got) | set(want)):
            if got.get(k) != want.get(k):
                return where(got.get(k), want.get(k), "%s.%s" % (path, k))
    if isinstance(got, list) and isinstance(want, list):
        for i, (a, b) in enumerate(zip(got, want)):
            if a != b:
                return where(a, b, "%s[%d]" % (path, i))
        return "%s has %d items and should have %d" % (path, len(got), len(want))
    return "%s is %s and should be %s" % (path, json.dumps(got)[:300], json.dumps(want)[:300])


def same(label, got, want, only=None):
    """Every answer of `want`, or those whose names `only` takes, is in `got` as well."""
    names = [n for n in want if only is None or only(n)]
    require(names, label, "compared nothing")
    wrong = [n for n in names if plain(got[n]) != plain(want[n])]
    require(not wrong, label, "- other answers:", *("\n  %s: %s" % (n, where(plain(got[n]), plain(want[n]))) for n in wrong))
    return len(names)


# Answers that say nothing of the code, so a missing code index changes nothing in them.
WITHOUT_CODE = ("search org", "read plan", "read source", "read notices", "links in", "links of the old line")


def check_story(answers, old, first):
    """What the user knows of their own memory, held against the answers and against no program."""
    def by(line):
        return line["author"]["actor"], line["author"]["chain"], line["author"]["identity_trust"]

    def cites(line):
        return [(s["target"], s.get("at"), s["resolved"]) for s in line["sources"]]

    ferry = answers["read ferry"]
    require(len(ferry.get("lines", [])) == 3, "the note should have three lines:", ferry)
    nine, hour, ten = ferry["lines"]
    require((nine["category"], nine["provenance"], by(nine), cites(nine)) == (
        "decision", "stated", ("agent:claude-code", ["person:alice", "agent:claude-code"], "local"),
        [("Harbour meeting", "m1", True)]), "the decision:", nine)
    require((hour["category"], hour["provenance"], by(hour), cites(hour)) == (
        "fact", "inferred", ("agent:codex", ["person:alice", "agent:codex"], "local"),
        [("Harbour meeting", "m1", True)]), "the inference:", hour)
    require([(a["anchor"], a["drift"]) for a in hour["anchors"]] ==
            [("code://%s/ferry.py#departure@%s" % (CODE, first), "changed")], "its code:", hour)
    require((ten["category"], ten["provenance"], by(ten), cites(ten)) == (
        "supersedes", "stated", ("person:alice", ["person:alice"], "local"),
        [("Harbour meeting", "m2", True)]), "the correction:", ten)
    require([s["line_id"] for s in nine.get("superseded_by", [])] == [ten["loc"]["line_id"]]
            and [(p["type"], p["line_id"], p["resolved"]) for p in ten["pointers"]] == [("supersedes", old, True)]
            and not hour.get("superseded_by") and not ten.get("superseded_by"), "what replaced what:", ferry)
    require(len({line["write_id"] for line in ferry["lines"]}) == 3, "each line has a write of its own")

    hits = {h["loc"].get("line_id"): h for h in answers["search notes"]["hits"] if h["loc"]["note"] == FERRY}
    require(set(hits) == {None, old, hour["loc"]["line_id"], ten["loc"]["line_id"]},
            "search finds the title and each line of the ferry once:", list(hits))
    require([s["line_id"] for s in hits[old]["superseded_by"]] == [ten["loc"]["line_id"]],
            "search says that the old line was replaced:", hits[old])

    def edges(name):
        return {(e["kind"], e["from"]["note"], e["to"].get("note") or e["to"].get("path")) for e in answers[name]["edges"]}
    require(edges("links out") >= {("relation", FERRY, PLAN), ("relation", FERRY, MEETING), ("anchor", FERRY, "ferry.py"),
                                   ("evidence", FERRY, MEETING), ("evidence", FERRY, "ferry.py")},
            "links from the note:", edges("links out"))
    require(("relation", PLAN, FERRY) in edges("links in"), "links to the note:", edges("links in"))
    require("return 9" in json.dumps(answers["code: pinned"]) and "return 10" in json.dumps(answers["code: now"]),
            "the code then and now")
    require([h["loc"]["path"] for h in answers["code: search"]["hits"]] == ["ferry.py"], "code:", answers["code: search"])
    require(len(answers["code: log"]["commits"]) == 2, "the two commits:", answers["code: log"])
    counts = answers["status"]["vault"]
    require((counts["notes"], counts["lines"], counts["drifted"]) == (5, 6, 1), "counts:", counts)


# The vault in the answer to a write is a known difference, listed in eval/session.py. The
# contract has `sync_error` (docs/CONTRACT.md, amendment 106), and eval/mcp.py does not yet.
KNOWN = ("note_append: unknown field 'vault'", "status.repos[0]: unknown field 'sync_error'")
RETRIED = []        # what `status` said of a sync that failed and was tried again


def settle(session, asked):
    """The answers once the program has indexed the repository by itself, as a user would wait.
    A sync that fails is tried again by the program, after the `poll_seconds` of home.py: the report says so."""
    start = time.monotonic()
    until, seen = start + DEADLINE, None
    while True:
        repos = session.get("status", verbosity="detailed")["repos"]
        seen = next((r["sync_error"]["message"] for r in repos if r.get("sync_error")), seen)
        if repos and all(r.get("indexed") and r.get("indexed") == r.get("remote") for r in repos):
            break
        require(time.monotonic() < until, "the repository was not indexed:", repos)
        time.sleep(0.05)
    if seen:
        RETRIED.append("%s (indexed after %.0f s)" % (seen, time.monotonic() - start))
    answers = made.ask(session, asked)
    broken = [v for v in session.violations if not v.endswith(KNOWN)]
    require(not broken, "answers that the contract does not allow:", broken[:5])
    return answers


# A line of the note once `remark("Told while it was indexing")` is written to it.
TOLD = re.compile(r"- \[note\] Told while it was indexing #inferred \(by:claude-code@[0-9a-f]+ \d{4}-\d\d-\d\d\) "
                  r"src:\[\[Harbour meeting\]\] @m1 \(\d{4}-\d\d-\d\d\)")


def remark(text):
    return {"category": "note", "text": text, "provenance": "inferred", "sources": [{"title": "Harbour meeting", "at": "m1"}]}


# ---- the drill ----

class Drill:
    def __init__(self, base, old, new, browser=None):
        self.home = made.Home(base / "machine", {old.name: old, "latest": new})
        self.root, self.old, self.new, self.browser = self.home.root, old, new, browser
        self.programs = {"old": old.binary(), "new": new.binary()}
        require(self.programs["old"] != self.programs["new"], "the candidate is the original's executable")
        self.report = collections.OrderedDict()
        self.log = []           # what was reached, for the reader of a failure

    def reached(self, *said):
        self.log.append(" ".join(str(s) for s in said))

    def runs(self, which):
        require(digest(self.home.bin) == self.programs[which], "the", which, "program is not the one installed")
        self.home.archive = getattr(self, which).files / getattr(self, which).archive     # for `web_ui`

    def notes(self):
        return clients.notes(self.root)

    def unchanged(self, before, *may):
        """Nothing in the home differs from `before` but what `may` match."""
        found = [p for p in differences(before, tree(self.home.home)) if not any(re.fullmatch(m, p) for m in may)]
        require(not found, "changed, and should not have:", found)

    def download(self):
        """The second step of the recipe, without its `sync`: what a user has who stops there."""
        step = blocks(RECIPE.read_text(encoding="utf-8"))[2]
        require(step.count("  exograph sync\n") == 1, "step 2 has no sync to leave out:", step)
        self.home.run("sh", "-c", step.replace("  exograph sync\n", ""))
        self.runs("new")

    # -- 1. the old memory, and the way up --

    def before(self):
        self.home.install(self.old)
        self.old_line, self.first = made.fill(self.home)
        self.asked = made.questions(self.old_line, self.first)
        with self.home.client("codex") as codex:
            self.answers = settle(codex, self.asked)
        check_story(self.answers, self.old_line, self.first)
        self.registered = clients.registrations(self.home.home)
        self.written = self.notes()
        self.home.index()       # 0.1.0 leaves git's FETCH_HEAD empty when a client closes during its first fetch
        self.home.save("old")
        self.report["old root"] = dict(notes=len(self.written), answers=len(self.answers),
                                       clients=sum(bool(r["server"]) for r in self.registered.values()))

    def upgrade(self):
        """The recipe, steps 1 to 3, each held to change only what it says."""
        home = tree(self.home.home)
        follow(self.home, 1)
        self.unchanged(home, r"exograph-backup(/.*)?", SIDECARS)
        kept = tree(self.home.home / "exograph-backup/root")
        lost = differences(tree(self.root, [r"index/.*-(shm|wal)"]), {k: v for k, v in kept.items()
                                                                       if not re.fullmatch(r"index/.*-(shm|wal)", k)})
        require(not lost, "the backup differs from the memory in", lost)
        self.home.save("backed up")
        home = tree(self.home.home)
        self.download()
        self.unchanged(home, PROGRAM)
        self.home.save("installed")

        # Notes are there at once, and the first client to open indexes the code by itself.
        note = made.ask_one(self.home, self.asked, WITHOUT_CODE)
        same("notes before any index", note, self.answers, lambda n: n in WITHOUT_CODE)
        with self.home.client("codex") as codex:
            answers = settle(codex, self.asked)
        count = same("after the upgrade", answers, self.answers)
        check_story(answers, self.old_line, self.first)
        self.unchanged(home, PROGRAM, NEW_INDEX, r"exograph/index")

        self.home.load("installed")
        follow(self.home, 2)
        self.unchanged(home, PROGRAM, NEW_INDEX, r"exograph/index")
        home = tree(self.home.home)
        said = follow(self.home, 3)
        self.unchanged(home)
        require(clients.registrations(self.home.home) == self.registered, "a registration changed")
        with self.home.client("codex") as codex:
            same("after the recipe", settle(codex, self.asked), self.answers)
        self.home.save("upgraded")
        self.report["upgrade"] = dict(equal_answers=count, recipe_steps=[1, 2, 3], init=self.outcomes(said))

    def outcomes(self, said):
        """What `init` says it did with each client."""
        found = dict(re.findall(r"(?m)^  (Claude Code|Claude Desktop|Cursor|Codex) +(.*?)(?: \(.*)?$", said))
        require(len(found) == 4, "init names the four clients:", said)
        return found

    def every_client(self):
        """Each client starts the new program as itself, from the entry that 0.1.0 made or the
        user changed, all four at once. Each writes, and no line is lost or doubled."""
        self.home.load("upgraded")
        receipts = []
        with contextlib.ExitStack() as stack:
            sessions = {c: stack.enter_context(self.home.client(c)) for c in clients.NAMES}
            for client, session in sessions.items():
                server = session.get("status")["server"]
                require(server["chain"] == ["person:alice", "agent:" + client], client, "acts as", server["chain"])
                same(client, settle(session, self.asked), self.answers, lambda n: n != "status")
            for client, session in sessions.items():
                seen = session.get("read", vault=VAULT, note=FERRY)["loc"]["checksum"]
                receipts.append(session.get("note_append", vault=VAULT, note=FERRY, expected_checksum=seen, observations=[
                    remark("%s came back" % client)]))
                receipts.append(session.get("note_append", note="clients/%s.md" % client, title="From " + client,
                                            observations=[remark("New since the upgrade")]))
        require((self.home.home / "exograph.log").exists(), "the user's own wrapper was not run")
        found = clients.changed_notes(self.written, self.notes(), receipts)
        require(not found, "after four clients wrote:", found)
        require(clients.registrations(self.home.home) == self.registered, "a registration changed")
        self.receipts = receipts
        self.report["clients"] = dict(started=len(clients.NAMES), lines_written=len(receipts))

    def correct_again(self):
        """A correction by the new program, of the line that 0.1.0 had made current."""
        ten = self.home.alice("read", vault=VAULT, note=FERRY)
        line = ten["lines"][2]["loc"]["line_id"]
        self.receipts.append(self.home.alice(
            "note_append", vault=VAULT, note=FERRY, expected_checksum=ten["loc"]["checksum"], observations=[
                {"category": "supersedes", "text": "The ferry sails at eleven [[Ferry#^%s]]" % line,
                 "provenance": "stated", "unsourced": "Alice, after the upgrade"}]))
        found = clients.changed_notes(self.written, self.notes(), self.receipts)
        require(not found, "after another correction:", found)
        self.home.index()
        with self.home.client("codex") as codex:
            self.later = settle(codex, self.asked)
        lines = self.later["read ferry"]["lines"]
        require([bool(x.get("superseded_by")) for x in lines[:3]] == [True, False, True]
                and lines[2]["superseded_by"][0]["line_id"] == lines[-1]["loc"]["line_id"], "the newest is current:", lines)
        self.home.save("used")

    def left_open(self):
        """A client of 0.1.0 that stays open through the upgrade, against the recipe."""
        self.home.load("backed up")
        receipts = []
        with self.home.client("claude-code") as late:
            self.download()
            with self.home.client("codex") as codex:
                settle(codex, self.asked)
                for n in range(3):
                    for session in (late, codex):
                        seen = session.get("read", vault=VAULT, note=FERRY)["loc"]["checksum"]
                        receipts.append(session.get("note_append", vault=VAULT, note=FERRY, expected_checksum=seen,
                                                    observations=[remark("Round %d" % n)]))
        found = clients.changed_notes(self.written, self.notes(), receipts)
        require(not found, "with one client of each program:", found)
        self.report["a client of 0.1.0 left open"] = dict(lines_written=len(receipts))

    # -- 2. init, again and again --

    def init(self, *flags, code=0):
        # Give the stub a stable way to identify this init, even after reparenting.
        done = subprocess.run(["exograph", "init", *flags], env=self.home.env, cwd=self.home.home,
                              capture_output=True, text=True, timeout=DEADLINE, start_new_session=True)
        require(done.returncode == code, "init", flags, "ended with", done.returncode, "\n" + done.stdout + done.stderr)
        return done.stdout

    def commands(self):
        """The `mcp` commands that init gave the clients since the last look."""
        log = self.home.base / "calls.jsonl"
        said = [json.loads(line)[:3] for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        log.write_text("", encoding="utf-8")
        return [" ".join(c) for c in said]

    def write_entries(self, entries):
        """Puts these in the clients' files as their server `exograph`, in place of what is there."""
        paths = clients.files(self.home.home)
        for client in ("claude-code", "claude-desktop", "cursor"):
            doc = json.loads(paths[client].read_text(encoding="utf-8"))
            doc["mcpServers"].pop("exograph", None)
            if entries.get(client):
                doc["mcpServers"]["exograph"] = entries[client]
            paths[client].write_text(json.dumps(doc), encoding="utf-8")
        parts = clients.stub.tables(paths["codex"].read_text(encoding="utf-8"))
        text = "".join(t for h, t in parts if not (h and h.startswith("[mcp_servers.exograph")))
        paths["codex"].write_text(text.rstrip("\n") + "\n\n" + entries.get("codex", ""), encoding="utf-8")

    def repeated_init(self):
        self.home.load("upgraded")
        start = tree(self.home.home)
        self.commands()
        for flags in [(), (), ("--name", "alice"), ("--client", "cursor", "--client", "codex")]:
            self.init(*flags)
            self.unchanged(start)
        require("codex mcp add" not in self.commands(), "init added a server that Codex has")

        # Entries of the user's own: another memory, an address, one turned off, a bare command.
        own = {"claude-code": {"type": "stdio", "command": "/opt/mine/exograph", "args": ["serve", "--root", "/srv/other"], "env": {"A": "b"}},
               "claude-desktop": {"url": "https://memory.example.test/mcp", "headers": {"X-Mine": "1"}},
               "cursor": {"command": "exograph", "disabled": True},
               "codex": '[mcp_servers.exograph]\ncommand = "exograph"\nargs = ["serve"]\nenabled = false\n'}
        self.write_entries(own)
        mine = tree(self.home.home)
        for _ in range(2):
            said = self.outcomes(self.init())
            require(all(x.startswith("already has a server named exograph, left as it is") for x in said.values()), "init:", said)
            self.unchanged(mine)
        require("codex mcp add" not in self.commands(), "init added a server that Codex has")

        # A file that is not plain JSON is left alone, and init says that it failed.
        self.write_entries({})
        cursor = clients.files(self.home.home)["cursor"]
        cursor.write_text('{\n  // mine\n  "mcpServers": {}\n}\n', encoding="utf-8")
        before, kept = clients.registrations(self.home.home), cursor.read_bytes()
        said = self.outcomes(self.init(code=1))
        require(said["Cursor"].startswith("not registered") and cursor.read_bytes() == kept, "a file with a comment:", said)
        found = clients.changed_clients(before, clients.registrations(self.home.home),
                                        may_add=("claude-code", "claude-desktop", "codex"))
        require(not found, "init on clients without a server:", found)

        # An init that is killed after three clients, and the one after it.
        cursor.write_text(made.CURSOR, encoding="utf-8")
        self.write_entries({})
        before = clients.registrations(self.home.home)
        (self.home.base / "die-at").write_text("codex mcp get", encoding="utf-8")
        self.init(code=-signal.SIGKILL)
        half = clients.registrations(self.home.home)
        require([c for c in clients.NAMES if half[c]["server"]] == clients.NAMES[:3], "killed half way:", half)
        said = self.outcomes(self.init())
        require([said[x].partition(" (")[0] for x in ("Claude Code", "Claude Desktop", "Cursor", "Codex")] ==
                ["already registered"] * 3 + ["registered"], "init after one that was killed:", said)
        after = clients.registrations(self.home.home)
        found = clients.changed_clients(before, after, may_add=clients.NAMES) + clients.changed_clients(half, after, may_add=["codex"])
        require(not found, "after an init that was killed:", found)
        for client in clients.NAMES:
            with self.home.client(client) as session:
                require(session.get("status")["server"]["chain"][-1] == "agent:" + client, client, "acts as another")
        require(clients.changed_notes(self.written, self.notes()) == [], "init changed a note")
        self.report["init"] = dict(repeated=4, own_entries_left=4, killed_after=3)

    def old_init_overwrites(self):
        """The control for the detector, and a limit of the recipe: 0.1.0 replaces Codex's entry."""
        self.home.load("old")
        self.init()
        found = clients.changed_clients(self.registered, clients.registrations(self.home.home))
        require(found == ["codex: registration overwritten"], "init of 0.1.0 should replace Codex's entry alone:", found)
        self.report["control: init of 0.1.0"] = found

    def linked_settings(self):
        """A limit of both programs: a settings file that is a link becomes a file of its own."""
        self.home.load("upgraded")
        self.write_entries({})
        cursor = clients.files(self.home.home)["cursor"]
        kept = self.home.home / "dotfiles/mcp.json"
        kept.parent.mkdir()
        cursor.rename(kept)
        cursor.symlink_to(kept)
        before, text = clients.registrations(self.home.home), kept.read_bytes()
        self.init("--client", "cursor")
        found = clients.changed_clients(before, clients.registrations(self.home.home), may_add=["cursor"])
        require(not found, "through a link:", found)
        require(not cursor.is_symlink() and kept.read_bytes() == text,
                "init now keeps a link: take that limit out of recipe.md and this check with it")
        self.report["limit: linked settings file"] = "replaced by a file, the linked one unchanged"

    # -- 3. stopped half way --

    def stopped_installer(self):
        """The installer is killed right before it puts the new program in place."""
        self.home.load("backed up")
        start = tree(self.home.home)
        interrupt_installer(self.home)
        self.runs("old")
        self.unchanged(start, r"\.local/bin/\.exograph\.\d+")
        left = [p for p in self.home.bin.parent.iterdir() if p != self.home.bin]
        require(len(left) == 1, "the recipe says that one file can be left:", left)
        same("0.1.0 after a stopped installer", made.ask_one(self.home, self.asked, WITHOUT_CODE), self.answers,
             lambda n: n in WITHOUT_CODE)
        follow(self.home, 2)
        self.runs("new")
        with self.home.client("codex") as codex:
            same("after the installer ran again", settle(codex, self.asked), self.answers)
        self.report["stopped installer"] = "0.1.0 still worked; the second run upgraded"

    def failed_sync(self):
        """The repository cannot be read for a while. The recipe's command says why, and the open
        client gets there by itself once it can be."""
        self.home.load("installed")
        config = self.root / "exograph.toml"
        text = config.read_text(encoding="utf-8")
        require(text.count("poll_seconds = 30\n") == 1, "poll_seconds of home.py")
        config.write_text(text.replace("poll_seconds = 30\n", "poll_seconds = 2\n"), encoding="utf-8")
        recipe = RECIPE.read_text(encoding="utf-8")
        command = 'exograph call --as "person:$ME" status'
        require("`%s` gives the reason" % command in recipe, "the recipe has another command")
        git, broken = self.home.stubs / "git", self.home.base / "git-is-broken"
        git.write_text('#!/bin/sh\ncase "$*" in *ls-remote*) if [ -e "%s" ]; then exit 128; fi ;; esac\nexec "%s" "$@"\n'
                       % (broken, shutil.which("git", path=self.home.env["PATH"])), encoding="utf-8")
        git.chmod(0o755)
        broken.touch()
        known = len(RETRIED)
        try:
            with self.home.client("codex") as codex:
                until = time.monotonic() + DEADLINE
                while not codex.get("status", verbosity="detailed")["repos"][0].get("sync_error"):
                    require(time.monotonic() < until, "status does not say that the sync failed")
                    time.sleep(0.05)
                said = json.loads(self.home.run("sh", "-c", blocks(recipe)["settings"] + command))["repos"][0]
                require("ls-remote" in said["sync_error"]["message"] and "indexed" not in said, "the recipe's status:", said)
                _, code = codex.ask("symbol", **self.asked["code: definition"][1])
                require(code.get("error", {}).get("code") == "not_indexed", "code without an index:", code)
                broken.unlink()
                same("after a sync that failed", settle(codex, self.asked), self.answers)
        finally:
            git.unlink()
            del RETRIED[known:]         # planted, so no news for the report
        self.report["a sync that failed"] = "the recipe's command said why; the open client tried again"

    def facts(self):
        return sum(len(files) for _, _, files in os.walk(self.root / "index/rattle-v1/repos" / CODE / "facts"))

    def stage(self):
        """How far the first index is, from the files on disk."""
        top = self.root / "index/rattle-v1"
        repo = top / "repos" / CODE
        parts = [name for name, there in [
            ("graph", any(repo.glob("refs/*/graph-*"))), ("history", any(repo.glob("refs/*/history-*"))),
            ("text", any(repo.glob("refs/*/text-*"))), ("state", (repo / "state").exists()),
            ("notes", (top / "vault/index").exists()), ("stamp", (top / "vault/stamp").exists())] if there]
        return self.facts(), parts

    def start_indexing(self, server):
        """The first index, made by `sync` or by the server that a client starts."""
        if server:
            argv, added = clients.launch(self.home.home, "claude-code")
        else:
            argv, added = [str(self.home.bin), "sync"], {}
        return subprocess.Popen(argv, env={**self.home.env, **added}, cwd=self.home.home, stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def at(self, goal):
        """Whether the first index is this far, or further."""
        what, count = goal
        top = self.root / "index/rattle-v1"
        repo = top / "repos" / CODE
        if what == "facts":
            return self.facts() >= count
        return {"refs": repo / "refs", "state": repo / "state", "vault": top / "vault", "lock": top / "sync.lock"}[what].exists()

    def hold(self, process):
        """Stops the process, waits until it stands still or has ended, and returns its status."""
        until = time.monotonic() + DEADLINE
        while True:
            os.kill(process.pid, signal.SIGSTOP)
            again = time.monotonic() + 1
            while True:
                pid, status = os.waitpid(process.pid, os.WUNTRACED | os.WNOHANG)
                if pid:
                    return status
                if time.monotonic() > again:
                    break
                time.sleep(0.0001)
            require(time.monotonic() < until, "the program does not stand still, at", self.words())
            self.reached("a signal was lost, and is sent again")
            os.kill(process.pid, signal.SIGCONT)        # it may be the one that was lost

    def stop_at(self, goal, process):
        """Lets the process run in short turns, looks at the files while it stands still, and kills
        it where it stands. False when a turn went past the goal, to the end of the index: on a slow
        or busy computer a turn can take longer than asked for. Anything else is a fault."""
        def said():
            return "at %s, on the way to %s" % (self.words(), goal)

        top = self.root / "index/rattle-v1"
        state, stamp = top / "repos" / CODE / "state", top / "vault/stamp"
        until = time.monotonic() + DEADLINE
        while True:
            os.kill(process.pid, signal.SIGCONT)
            time.sleep(0.00002 if state.exists() else 0.002)        # from `vault` to `stamp` is 0.2 ms
            status = self.hold(process)
            if not os.WIFSTOPPED(status):
                process.returncode = os.waitstatus_to_exitcode(status)
                require(process.returncode == 0 and process.args[1:] == ["sync"] and stamp.exists(),
                        "the program ended by itself with", process.returncode, said())
                return False
            if self.at(goal) or stamp.exists():
                made.kill(process)
                return not stamp.exists()
            require(time.monotonic() < until, "the program is still, after", DEADLINE, "seconds,", said())

    def words(self):
        facts, parts = self.stage()
        return "%d files%s" % (facts, "".join(", " + p for p in parts))

    def stopped_index(self):
        """The first index is killed at many points, each on a copy of the just upgraded home.
        Then a client opens, and the user types nothing."""
        self.home.load("installed")
        self.home.index()
        total, parts = self.stage()
        require(total > made.BULK and len(parts) == 6, "a whole index has", total, parts)
        goals = [("facts", max(1, total * n // 8)) for n in range(1, 9)] + [("refs", 0), ("state", 0), ("vault", 0), ("lock", 0)]
        require(len(goals) == KILLS, "goals")
        stages, tries = [], []
        for n, goal in enumerate(goals):
            tries.append(0)
            begun, stopped = time.monotonic(), False
            while not stopped:
                spent = time.monotonic() - begun
                require(tries[n] < TRIES or spent < DEADLINE, "no try was killed before the index was whole:", goal,
                        "in %d tries and %.0f s" % (tries[n], spent))
                tries[n] += 1
                self.home.load("installed")
                start = tree(self.home.home)
                process = self.start_indexing(server=n % 2)
                try:
                    stopped = self.stop_at(goal, process)
                finally:
                    made.kill(process)
                    process.stdin.close()
            stages.append(self.words())
            self.reached("killed %s, for %s %d, in try %d: %s" % (
                "the server" if n % 2 else "sync", *goal, tries[n], stages[-1]))
            self.unchanged(start, NEW_INDEX, r"exograph/index")
            same("notes on a half made index", made.ask_one(self.home, self.asked, WITHOUT_CODE), self.answers,
                 lambda name: name in WITHOUT_CODE)
            back = n % 4 == 0           # 0.1.0 does not mind what was left, either
            if back:
                self.home.save("half made %d" % n)
            with self.home.client("codex") as codex:
                same("after a kill at " + stages[-1], settle(codex, self.asked), self.answers)
            self.unchanged(start, NEW_INDEX, r"exograph/index")
            if back:
                self.home.load("half made %d" % n)
                follow(self.home, 4)
                self.runs("old")
                with self.home.client("codex") as codex:
                    same("0.1.0 after a kill", settle(codex, self.asked), self.answers)
        require(sum("state" not in s for s in stages) >= 6 and len(set(stages)) >= 6, "too few different stages:", stages)
        self.report["killed first index"] = stages
        self.report["tries it took to kill it there"] = tries

    def stopped_writes(self):
        """A client is killed around a write while the first index is made. The next session
        reads the note and writes again only when the line is not there, as the recipe says.

        The answer can take longer than the whole index: on GitHub's arm64 Linux machine it came
        205 and 478 ms after the start in 2 of 150 tries, and an index took 107 to 141. Such a
        write is checked as well, but it is not the one meant, so another try is made."""
        ends, tries = collections.Counter(), []
        for n in range(WRITES):
            tries.append(0)
            begun, whole = time.monotonic(), True
            while whole:
                spent = time.monotonic() - begun
                require(tries[n] < TRIES or spent < DEADLINE, "no try cut write", n, "off before the index was whole:",
                        "%d tries, %.0f s" % (tries[n], spent))
                tries[n] += 1
                whole, end = self.stopped_write(n)
            ends[end] += 1
        self.report["killed writes"] = dict(ends)
        self.report["tries it took to cut them off there"] = tries

    def stopped_write(self, n):
        """One of them, on a copy of the just upgraded home: whether the index was whole at the
        kill, and what became of the line."""
        self.home.load("installed")
        receipts = []
        session = made.Session(*self.launched("claude-code"))
        try:
            seen = session.get("read", vault=VAULT, note=FERRY)["loc"]["checksum"]
            write = dict(vault=VAULT, note=FERRY, expected_checksum=seen, observations=[
                remark("Told while it was indexing")])
            if n % 3 == 0:          # answered, then killed
                receipts.append(session.get("note_append", **write))
            else:                   # killed without an answer, a little later each time
                session.send("note_append", write)
                time.sleep(n * 0.0004)
            # A signal of somebody else between these two cannot be told from this one.
            ended = session.proc.poll()
            session.kill()
            require(ended is None and session.proc.returncode == -signal.SIGKILL, "the server ended by itself with",
                    session.proc.returncode)
        finally:
            session.end()
        whole = "stamp" in self.stage()[1]
        left = sorted(str(p.relative_to(self.root)) for p in (self.root / "mirrors").rglob("*.lock"))
        self.reached("write %d, killed %s: %s%s" % (n, "after its answer" if receipts else "%.1f ms after it was sent" % (n * 0.4),
                                                    self.words(), "".join(", left " + p for p in left)))
        with self.home.client("claude-code") as again:
            note = again.get("read", vault=VAULT, note=FERRY)
            if note["text"].count("Told while it was indexing"):
                end = "landed"
                line, = [x for x in clients.bullets(note["text"]) if "Told while" in x]
                receipts = receipts or [dict(vault=VAULT, note=FERRY, text=[line])]
            else:
                end = "not there, written again"
                require(not receipts, "a write that was answered is lost")
                write["expected_checksum"] = note["loc"]["checksum"]
                receipts.append(again.get("note_append", **write))
            settle(again, self.asked)
        # An unanswered write has no other receipt than what was read, so that is held to what was asked.
        receipt, = receipts[-1]["text"]
        require(TOLD.fullmatch(receipt), "a write that was cut off is not what was asked for:", receipt)
        found = clients.changed_notes(self.written, self.notes(), receipts)
        require(not found, "after a write that was cut off:", found)
        return whole, end

    def stopped_refs(self):
        """The program is killed while it writes the refs of its copy of the repository, which every
        sync does. That leaves git's lock on them, and `sync` and an open client must each get over it."""
        self.home.load("upgraded")
        # Enough tags that writing them takes a while.
        code = self.home.home / "timetable"
        head = self.home.run("git", "-C", code, "rev-parse", "HEAD").strip()
        with (code / ".git/packed-refs").open("a", encoding="utf-8") as f:
            f.writelines("%s refs/tags/sailing-%05d\n" % (head, n) for n in range(TAGS))
        refs = self.root / "mirrors" / (CODE + ".git") / "packed-refs"
        lock = refs.with_name("packed-refs.lock")
        self.home.index()
        self.home.save("many tags")
        ends = {}
        for server in (False, True):
            by = "a client" if server else "sync"
            for n in range(AIMED):
                self.home.load("many tags")
                written = refs.stat().st_ino
                process = self.start_indexing(server)
                until = time.monotonic() + DEADLINE
                while not lock.exists() and refs.stat().st_ino == written:      # a new file: it went past
                    require(time.monotonic() < until, by, "does not write the refs")
                made.kill(process)
                process.stdin.close()
                if lock.exists():
                    ends[by] = "killed with %d bytes in it, in try %d" % (lock.stat().st_size, n + 1)
                    break
            else:           # too quick for this computer: the file as the killed one leaves it
                lock.touch()
                ends[by] = "put there, after %d tries" % AIMED
            self.reached(by, ends[by])
            if server:
                with self.home.client("codex") as codex:
                    until = time.monotonic() + DEADLINE
                    while lock.exists():        # the index is whole, so nothing else tells of a sync
                        require(time.monotonic() < until, "an open client does not get over the lock that a killed one left:",
                                codex.get("status", verbosity="detailed")["repos"])
                        time.sleep(0.05)
                    same("after a kill among the refs", settle(codex, self.asked), self.answers)
            self.home.index()
            require(not lock.exists(), "the lock is still there:", lock)
        self.report["killed while writing the refs"] = ends

    def launched(self, client):
        argv, added = clients.launch(self.home.home, client)
        return argv, {**self.home.env, **added}, self.home.home

    # -- 4. back --

    def go_back(self):
        """Step 4 on the memory that the new program wrote to, then up again."""
        self.home.load("used")
        start, written = tree(self.home.home), self.notes()
        follow(self.home, 4)
        self.runs("old")
        self.unchanged(start, PROGRAM, OLD_INDEX)
        with self.home.client("codex") as codex:
            answers = settle(codex, self.asked)
            count = same("0.1.0 on what the new program wrote", answers, self.later)
            late = [codex.get("note_append", note="late.md", title="Late", observations=[
                remark("Written by 0.1.0 again")])]
        for client in clients.NAMES:
            with self.home.client(client) as session:
                require(session.get("status")["server"]["chain"][-1] == "agent:" + client, client, "acts as another")
        with self.home.client("codex") as codex:
            answers = settle(codex, self.asked)
        require(clients.changed_notes(written, self.notes(), late) == [], "0.1.0 lost or doubled a line")
        require(clients.registrations(self.home.home) == self.registered, "a registration changed")
        follow(self.home, 2)
        self.runs("new")
        with self.home.client("codex") as codex:
            same("up again", settle(codex, self.asked), answers)
        require(clients.changed_notes(written, self.notes(), late) == [], "going up again lost or doubled a line")
        self.report["back to 0.1.0, everything kept"] = dict(equal_answers=count)

    def out_of_order(self):
        """Steps that are typed twice, too early, offline or with a wrong name stop, say why, and
        change nothing."""
        self.home.load("old")
        start = tree(self.home.home)
        follow(self.home, 1, ok=False, me="nobody")
        self.unchanged(start, SIDECARS)
        require("There is no backup" in follow(self.home, 5, ok=False), "step 5 does not see that there is no backup")
        follow(self.home, 4, ok=False)
        self.unchanged(start, SIDECARS)
        self.home.load("backed up")
        start = tree(self.home.home)
        curl = self.home.stubs / "curl"
        kept = curl.read_bytes()
        curl.write_text("#!/bin/sh\necho 'curl: (6) Could not resolve host' >&2\nexit 6\n", encoding="utf-8")
        require("resolve host" in follow(self.home, 2, ok=False), "step 2 does not say that the download failed")
        curl.write_bytes(kept)
        self.runs("old")
        self.unchanged(start, SIDECARS)
        require("still the old program" in follow(self.home, 3, ok=False), "step 3 does not see the old program")
        follow(self.home, 1, ok=False)
        self.unchanged(start, SIDECARS)
        follow(self.home, 5)
        start = tree(self.home.home)
        require("set-aside away first" in follow(self.home, 5, ok=False), "step 5 twice does not say what is in the way")
        self.unchanged(start, SIDECARS)
        self.home.load("upgraded")
        ferry = self.root / "vaults" / VAULT / FERRY
        ferry.write_text("".join(x for x in ferry.read_text(encoding="utf-8").splitlines(True)
                                 if "ferry sails at nine" not in x), encoding="utf-8")
        require("< - [decision]" in follow(self.home, 3, ok=False), "step 3 does not show a line that was lost")
        self.report["recipe out of order"] = "stopped, and nothing changed"

    def linked_memory(self):
        """The whole recipe on a memory that is kept elsewhere, behind a link, and named with a
        slash at its end."""
        self.home.load("old")
        self.home.env["EXOGRAPH_ROOT"] = str(self.root) + "/"
        kept = self.home.home / "elsewhere/memory"
        kept.parent.mkdir()
        self.root.rename(kept)
        self.root.symlink_to(kept)
        for step in (1, 2, 3):
            follow(self.home, step)
        with self.home.client("codex") as codex:
            same("behind a link", settle(codex, self.asked), self.answers)
            late = [codex.get("note_append", note="late.md", title="Late", observations=[remark("Kept elsewhere")])]
        follow(self.home, 4)
        require(clients.changed_notes(self.written, self.notes(), late) == [], "step 4 behind a link lost a line")
        follow(self.home, 5)
        require(self.notes() == self.written, "step 5 behind a link")
        require(clients.changed_notes(self.written, clients.notes(kept), late) == [], "what was set aside is not whole")
        del self.home.env["EXOGRAPH_ROOT"]
        self.report["memory behind a link"] = "all five steps"

    def put_back(self):
        """Step 5: the memory as it was, and what was written since beside it."""
        self.home.load("used")
        follow(self.home, 5)
        self.runs("new")
        with self.home.client("codex") as codex:
            same("the new program on the backup", settle(codex, self.asked), self.answers)
        self.home.load("used")
        written = self.notes()
        follow(self.home, 4)
        follow(self.home, 5)
        backup = tree(self.home.home / "exograph-backup/root", [r"index/.*"])
        require(not differences(backup, tree(self.root, [r"index/.*"])), "the memory is not the backup's")
        self.home.save("put back")
        with self.home.client("codex") as codex:
            count = same("0.1.0 on the backup", settle(codex, self.asked), self.answers)
        lost = clients.changed_notes(written, self.notes())
        require(sum("lost" in x for x in lost) >= len(self.receipts), "the backup should not have what came later:", lost)
        aside = clients.notes(self.root.with_name("exograph.set-aside"))
        require(clients.changed_notes(self.written, aside, self.receipts) == [], "what was set aside is not whole")
        self.report["backup put back"] = dict(equal_answers=count, later_lines_only_in_the_copy_set_aside=len(self.receipts))

    # -- 5. the browser --

    @contextlib.contextmanager
    def ui(self):
        server = subprocess.Popen(["exograph", "ui", "--port", "0"], env=self.home.env, cwd=self.home.home, text=True,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        timer = threading.Timer(DEADLINE, made.kill, [server])
        timer.start()
        try:
            link = None
            while link is None:
                line = server.stderr.readline()
                require(line, "exograph ui gave no link")
                link = re.search(r"open this link to use the UI: (http://127\.0\.0\.1:\d+)/#token=(\S+)", line)
            threading.Thread(target=server.stderr.read, daemon=True).start()
            yield link[1], link[2]
        finally:
            timer.cancel()
            made.kill(server)

    def pages(self):
        """The new program's web UI on the old memory: its pages, its answers and, when asked
        for, what a real browser shows."""
        self.home.load("upgraded")
        self.home.web_ui()          # of packaging/test_install.py: the pages and their files
        written = tree(self.root / "vaults")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.ui() as (origin, token):
            def ask(path, body=None):
                request = urllib.request.Request(origin + path, headers={"Authorization": "Bearer " + token,
                                                                         "Content-Type": "application/json"},
                                                 data=None if body is None else json.dumps(body).encode())
                with opener.open(request, timeout=30) as r:
                    return json.loads(r.read())
            for name in ("read ferry", "links out", "links in", "search notes"):
                tool, arguments = self.asked[name]
                same("the UI", {name: ask("/api/" + tool, arguments)}, self.answers, lambda n: n == name)
            graph = ask("/api/graph?vault=person%2Falice")
            vault, = graph["vaults"]
            dots = {n["path"]: n for f in vault["folders"] for n in f["notes"]}
            require({k: (v["lines"], v["superseded"], v["drifted"]) for k, v in dots.items()} ==
                    {FERRY: (3, 1, 1), PLAN: (1, 0, 0), "projects/kestrel.md": (1, 0, 0)}, "the map's notes:", dots)
            ends = {(e["kind"], e["from"]["note"], e["to"].get("note") or e["to"].get("repo")) for e in graph["edges"]}
            require(ends >= {("relation", FERRY, PLAN), ("relation", PLAN, FERRY), ("citation", FERRY, MEETING),
                             ("anchor", FERRY, CODE)}, "the map's links:", ends)
            shown = None
            if self.browser:
                done = subprocess.run(["node", str(HERE / "browser.mjs"), str(self.browser)], capture_output=True, text=True,
                                      timeout=DEADLINE, env={**os.environ, "UI_LINK": "%s/#token=%s" % (origin, token)})
                require(done.returncode == 0, "browser.mjs:\n" + (done.stdout + done.stderr).replace(token, "<token>"))
                shown = json.loads(done.stdout)
        require(tree(self.root / "vaults") == written, "looking at the notes changed the vaults")
        self.report["web UI"] = dict(notes_on_the_map=len(dots), links=len(ends), browser=shown or "not asked for")

    # Phases that can run beside each other, each group on a machine of its own. All start with
    # an old memory made anew and the recipe followed on it.
    GROUPS = [["every_client", "correct_again", "go_back", "put_back"],
              ["left_open", "pages", "old_init_overwrites", "linked_settings", "repeated_init"],
              ["stopped_installer", "failed_sync", "stopped_writes"], ["out_of_order", "linked_memory", "stopped_refs"], ["stopped_index"]]

    def run(self, phases):
        for phase in ["before", "upgrade", *phases]:
            start = time.monotonic()
            self.reached(phase + ":")
            getattr(self, phase)()
            self.reached("ok, %.1f s" % (time.monotonic() - start))
            print("ok   %-20s %5.1f s" % (phase, time.monotonic() - start), file=sys.stderr, flush=True)
        return self.report


def releases(base, args):
    old = install.original_release(base / "old", args.original)
    published = args.original / "install.sh"
    if published.exists():
        require(digest(published) == ORIGINAL_INSTALLER, published, "is not the one published with 0.1.0")
        shutil.copy(published, old.files / "install.sh")
    version = re.fullmatch(r"v(\d+\.\d+\.\d+)(?:-[0-9A-Za-z.-]+)?", args.name)
    require(version, "--name is a release's name, such as v0.2.0")
    new = install.Release(base / "new", args.name, version[1])
    new.files.mkdir(parents=True)
    for name in (new.archive, "install.sh", "SHA256SUMS"):
        shutil.copy(args.release / name, new.files / name)
    return old, new


def group(base, old, new, browser, phases):
    """The report of these phases, or the text of what was reached and what then went wrong."""
    drill = None
    try:
        RETRIED.clear()
        drill = Drill(base, old, new, browser)
        found = dict(drill.run(phases))
        return {**found, "syncs that failed and were tried again: " + ", ".join(phases): list(RETRIED)} if RETRIED else found
    except (Exception, SystemExit):         # `check` of test_install.py exits
        log = drill.log + ["a sync that failed and was tried again: " + x for x in RETRIED] if drill else []
        return "Reached:\n%s\n%s" % ("\n".join("  " + x for x in log), traceback.format_exc())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", type=pathlib.Path, required=True, help="directory with the candidate's archive, install.sh and SHA256SUMS")
    ap.add_argument("--name", required=True, help="the candidate's name, such as v0.2.0")
    ap.add_argument("--original", type=pathlib.Path, required=True, help="directory with the published archive of 0.1.0")
    ap.add_argument("--browser", type=pathlib.Path, metavar="DIR", help="also open the UI in Chromium, and put a picture there")
    ap.add_argument("--out", type=pathlib.Path, help="write the report here as well")
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="launch-upgrade-") as tmp:
        base = pathlib.Path(tmp).resolve()
        old, new = releases(base, args)
        browser = args.browser and args.browser.resolve()
        with concurrent.futures.ProcessPoolExecutor(len(Drill.GROUPS)) as pool:
            running = [pool.submit(group, base / str(n), old, new, browser, phases) for n, phases in enumerate(Drill.GROUPS)]
            done = [r.result() for r in running]
        failed = [d for d in done if isinstance(d, str)]
        if failed:
            sys.exit("%s\nFAIL: %d of %d groups" % ("\n".join(failed), len(failed), len(done)))
        report = dict(result="PASS", target=install.this_target(), system=platform.platform(terse=True),
                      original=dict(name=old.name, sha256=old.binary()),
                      candidate=dict(name=new.name, sha256=new.binary()), 
                      **{k: v for part in done for k, v in part.items()})
    text = json.dumps(report, indent=1, ensure_ascii=False)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
