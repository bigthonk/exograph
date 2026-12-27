#!/usr/bin/env python3
"""Replays one task as two identities, against a real `exograph serve`.

    python3 examples/memory-workflow/replay.py [--binary <exograph>] [--json]
    python3 examples/memory-workflow/replay.py --seed <new folder>   # only make the team's root

The client here is SIMULATED: it follows WORKFLOW.md by fixed rules, with no model. It
shows what the server does with those calls, not how well an assistant follows the text.
After a dropped connection, the replay can resume through the verified local CLI. It
reads back uncertain appends without repeating them and reports use of the fallback.
For an existing note, remember(item, recovery=directory) opts into reconcile-append
capture and check. A new verified session can call recover(item, directory) read-only.

The same script (`ask` and `remember` in script.json) runs four times: as Alice's and as
Bob's assistant on a team's memory, then as two of Alice's assistants on the empty root
that `exograph init` makes. Each run is its own server process, given only its identity.
Then the answers, and the text of every note and source in the vaults, read from the
files, are compared with `memory` and `expect` in script.json. The author ids and days the
server stamps are left out, and so are its own records under `.exograph/`. Exits 1 if
anything differs.

Python 3.9 or later, standard library only. Temporary roots, removed at the end; no
network, no account, no client settings touched.
"""
import argparse
import copy
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "eval"))
import mcp  # noqa: E402

LIMIT = 5       # hits asked for: a page to read, not a dump of the memory
PAGES = 3       # of one search
READS = 20      # lines and sources opened for one question
START_WAIT = 10  # seconds a new root may answer `not_indexed`
SESSION = 60    # seconds before a server that does not answer is killed
MANUAL = "inspect the whole approved note manually after verifying access, no retry"


class Stop(Exception):
    """The client may not go on. An interrupted write may have landed."""


class Uncertain(Stop):
    """Lost the reply to an append. Do not send it again."""

    def __str__(self):
        return "save unverified, lost reply to append"


def binding(binary, root):
    """Pin the local launch before starting MCP. Status cannot identify a directory."""
    try:
        if not os.path.isabs(binary) or not os.path.isabs(root):
            raise Stop("verification needs explicit absolute binary and root paths")
        result = []
        for path in (binary, root, os.path.join(root, "exograph.toml")):
            stat = os.stat(path)
            result.append((os.path.realpath(path), stat.st_dev, stat.st_ino))
        return result
    except (OSError, TypeError, ValueError):
        raise Stop("cannot verify local binary and root") from None


def private_file(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o077


@dataclass(frozen=True)
class Project:
    """The visible instruction, and separately the destination the user intends."""
    policy: dict
    root: str
    vault: str
    note: str

    def check(self, client, scope):
        policy = self.policy
        if not isinstance(policy, dict) or policy.get("mode") not in ("connection-only", "ask", "private"):
            raise Stop("project policy unverified")
        if policy["mode"] == "connection-only":
            raise Stop("connection only, no consent for project capture")
        if (set(policy) != {"mode", "root", "chain", "vault", "note"} or scope is None
                or not policy["chain"] or not policy["vault"] or not policy["note"]
                or not self.vault or not self.note):
            raise Stop("project policy or caller unverified")
        for label, path in (("launch", client.root), ("intended", self.root), ("policy", policy["root"])):
            try:
                current = binding(client.binary, path)
            except Stop:
                raise Stop("%s root unverified" % label) from None
            if current != client.launch:
                raise Stop("%s root conflicts with the original launch" % label)
        chain = scope["chain"]
        if chain != policy["chain"] or not chain[0].startswith("person:"):
            raise Stop("project policy conflicts with the active caller")
        private = chain[0].replace(":", "/")
        if (not isinstance(self.note, str) or not re.fullmatch(r"projects/[a-z0-9-]{1,64}\.md", self.note)
                or self.note != policy["note"] or self.vault != policy["vault"] or self.vault != private):
            raise Stop("project policy conflicts with the intended private vault or note")
        if scope["write_vaults"][:1] != [private] or private not in scope["vaults"]:
            raise Stop("private project vault is not the verified writable default")


def words(text):
    return set(re.findall(r"[^\W_]+", text.lower()))


def own_words(line):
    """The words of a line itself: not of its links, its stamp or the notes it cites."""
    return words(re.sub(r"\[\[.*?\]\]|\(by:[^)]*\)|\(unsourced[^)]*\)", " ", line))


class Incomplete(Exception):
    """An answer came shortened, or a question used up what it may open."""


def later(date):
    """Whether a date of a line (a year, a month or a day) is still to come."""
    return date > datetime.date.today().isoformat()[:len(date)]


def ended(line):
    """Whether a line no longer holds, replaced or not. One replaced from a later day does."""
    valid = line.get("valid") or {}
    return "to" in valid and not later(valid["to"])


class Client:
    """One simulated assistant session, following WORKFLOW.md."""

    def __init__(self, binary, root, chain, *, fallback_root=None, project=None):
        self.chain = list(chain)
        self.binary, self.root, self.fallback_root = binary, root, fallback_root
        self.project = project
        self.launch = binding(binary, root) if project is not None or fallback_root is not None else None
        self.scope = None
        self.local = False
        self.flags = ["--as", chain[-1]] + [x for who in chain[:-1] for x in ("--for", who)]
        self.server = mcp.Server(binary, root, self.flags)
        self.timer = threading.Timer(SESSION, self.server.proc.kill)
        self.timer.start()
        self.log = []
        self.reads = READS

    def __enter__(self):
        self.server.handshake("simulated-client", "1")
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()
        self.timer.cancel()

    def check_binding(self):
        if (binding(self.binary, self.root) != self.launch
                or binding(self.binary, self.fallback_root) != self.launch):
            raise Stop("cannot verify the same local root and executable")

    def cli(self, tool, args):
        """One local tool call, never relying on PATH, the current directory or a default root."""
        self.check_binding()
        command = [self.binary, "call", "--root", self.fallback_root, *self.flags, tool, json.dumps(args)]
        try:
            run = subprocess.run(command, capture_output=True, timeout=SESSION)
            body = json.loads(run.stdout)
            ok = run.returncode == 0
            # Some binaries add vault to the contract's append result. Check
            # it if present. The read-back always verifies the actual vault.
            if not isinstance(body, dict):
                raise ValueError
            checked = body.copy()
            if ok and tool == "note_append":
                if (checked.pop("vault", args["vault"]) != args["vault"] or body["note"] != args["note"]
                        or len(body["written"]) != len(args["observations"])):
                    raise ValueError
            if run.returncode not in (0, 1) or mcp.check(tool, args, ok, checked):
                raise ValueError
        except (OSError, subprocess.TimeoutExpired, KeyError, ValueError, TypeError):
            if tool == "note_append":
                raise Uncertain from None
            raise Stop("local %s failed or returned an invalid reply" % tool) from None
        return ok, body

    def check_local(self):
        if self.scope is None or self.fallback_root is None:
            raise Stop("connection closed without a verified local fallback")
        # Each CLI invocation opens the root afresh. Check before sending task data.
        ok, status = self.cli("status", {})
        if not ok or status.get("cut") or self.access(status["server"]) != self.scope:
            raise Stop("local principal, chain or vault access differs")

    def local_call(self, tool, args):
        self.check_local()
        if tool == "note_append" and args.get("vault") not in self.scope["write_vaults"]:
            raise Stop("no verified writable vault")
        ok, body = self.cli(tool, args)
        if ok and tool in ("search", "read"):
            expected = args.get("vault", self.scope["vaults"])
            if body.get("vaults") != ([expected] if isinstance(expected, str) else expected):
                raise Stop("local %s covered different vaults" % tool)
        return ok, body

    def call(self, tool, *, recovery=None, **args):
        if self.project is not None and tool == "note_append":
            self.check_project(args)
        elif self.project is not None and tool != "status":
            expected = [self.project.vault] if tool == "search" else self.project.vault
            if tool == "search":
                args.setdefault("vault", expected)
            if tool not in ("search", "read") or args.get("vault") != expected:
                raise Stop("outside the private project vault")
            self.check_project()
        if tool == "note_append" and recovery is not None:
            self.capture(args, recovery)
        if not self.local:
            try:
                ok, body, _ = self.server.call(tool, args)
            except (EOFError, ConnectionError, RuntimeError, json.JSONDecodeError, UnicodeDecodeError) as error:
                # eval/mcp.py reports EOF as RuntimeError. A truncated append
                # reply is uncertain too. Never replay a refusal or protocol error.
                if isinstance(error, RuntimeError) and str(error) != "the server closed its output":
                    raise
                if isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)):
                    # A partial frame can end mid-character. Require a closed
                    # server too, so an invalid live reply cannot trigger fallback.
                    try:
                        self.server.proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        raise Stop("invalid MCP reply, result unverified") from None
                self.local = True
                if tool == "note_append":
                    raise Uncertain from None
        if self.local:
            ok, body = self.local_call(tool, args)
        if (self.project is not None and ok and tool in ("search", "read")
                and (mcp.check(tool, args, ok, body) or body.get("vaults") != [self.project.vault])):
            raise Stop("private project lookup unverified")
        text = json.dumps(body)     # the log has a copy: nothing the client does to an answer reaches it
        self.log.append({"tool": tool, "args": args, "ok": ok, "body": json.loads(text), "bytes": len(text)})
        return ok, body

    def call_when_ready(self, tool, **args):
        """A call on a memory whose first index may still be in the making."""
        deadline = time.monotonic() + START_WAIT
        while True:
            ok, body = self.call(tool, **args)
            if ok or body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                return ok, body
            time.sleep(0.2)

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        return body

    # ---- when a task starts

    @staticmethod
    def access(me):
        fields = ("principal", "identity_trust", "chain", "vaults", "write_vaults")
        if (me.get("cut") or me.get("identity_trust") != "local" or not me.get("principal")
                or not me.get("chain") or any(k not in me for k in fields)):
            raise Stop("cannot verify local identity and vaults")
        return {key: me[key] for key in fields}

    def project_status(self):
        ok, status = self.call("status")
        if not ok or mcp.check("status", {}, True, status) or status.get("cut"):
            raise Stop("active caller and grants unverified")
        return status["server"]

    def identify(self, expected):
        if self.project is not None:
            me = self.project_status()
        else:
            status = self.must("status")
            if status.get("cut") or mcp.check("status", {}, True, status):
                raise Stop("cannot verify original status")
            me = status["server"]
        if me.get("chain") != expected or expected != self.chain:
            if self.project is not None:
                raise Stop("active caller differs from expected launch")
            raise Stop("connected as %s, not %s" % (" > ".join(me.get("chain") or []), " > ".join(expected)))
        scope = self.access(me)
        if self.project is not None:
            self.project.check(self, scope)
        self.scope = scope
        self.write_vaults = list(me["write_vaults"])

    def check_project(self, item=None):
        """Repeat the check before a lookup, proposal or append."""
        self.project.check(self, self.scope)
        if item is not None and (item.get("vault") != self.project.vault or item.get("note") != self.project.note):
            raise Stop("draft conflicts with the intended private vault or note")
        if self.access(self.project_status()) != self.scope:
            raise Stop("active caller or grants changed or unverified")

    def search(self, query, cursor=None, vault=None):
        """One page: its hits, the cursor of the next page, and whether these pages are all."""
        args = {"query": query, "scope": ["notes"], "limit": LIMIT, "verbosity": "detailed"}
        if cursor:
            args["cursor"] = cursor
        if vault:
            args["vault"] = [vault]
        ok, body = self.call_when_ready("search", **args)
        if not ok:
            raise Stop("search: %s" % body["error"]["message"])
        whole = not (body.get("partial") or body.get("unindexed") or body.get("cut")
                     or any(h.get("cut") for h in body["hits"])
                     or (body["more"] and not body.get("cursor")))
        return [h for h in body["hits"] if "line_id" in h["loc"]], body.get("cursor"), whole

    def open(self, **args):
        """A `read` that counts against the limit. None when there is no such note."""
        if self.reads == 0:
            raise Incomplete("nothing more may be opened")
        self.reads -= 1
        ok, body = self.call_when_ready("read", **args)
        if not ok and body["error"]["code"] == "not_found":
            return None
        if not ok:
            raise Stop("read: %s" % body["error"]["message"])
        if body.get("cut"):
            raise Incomplete("the text came shortened")
        return body

    def whole(self, vault, note):
        """A whole note: its checksum, its text by line number, and its typed lines."""
        body = self.open(vault=vault, note=note, verbosity="detailed")
        if body is None:
            return None
        checksum, text, typed = body["loc"]["checksum"], body["text"].splitlines(), body.get("lines") or []
        while body["truncated"]:
            body = self.open(vault=vault, note=note, verbosity="detailed", lines=body["next"])
            if body is None or body["loc"]["checksum"] != checksum:
                raise Incomplete("the note changed while it was read")
            text, typed = text + body["text"].splitlines(), typed + (body.get("lines") or [])
        return {"checksum": checksum, "text": text, "lines": typed}

    def read_line(self, loc, *, strict=False):
        args = dict(vault=loc["vault"], note=loc["note"], lines=loc["lines"], verbosity="detailed")
        body = self.open(**args)
        if strict and (not body or mcp.check("read", args, True, body)
                       or body.get("vaults") != [loc["vault"]] or len(body.get("lines", [])) != 1
                       or any(body["loc"].get(k) != loc[k] for k in ("vault", "note", "lines"))):
            raise Stop("unverified read-back")
        if body and body["truncated"]:
            raise Incomplete("the line came shortened")
        for line in (body or {}).get("lines") or []:
            if line["loc"]["line_id"] == loc["line_id"]:
                text = body["text"].strip()
                digest = hashlib.sha256(text.removeprefix("- ").encode()).hexdigest()[:12]
                if digest != loc["line_id"] or any(line["loc"][k] != loc[k] for k in ("vault", "note", "lines")):
                    raise Stop("the line did not match its location and ID")
                return dict(line, text=text)
        raise Stop("the line %s is no longer there" % loc["line_id"])

    def holds_now(self, loc):
        """The lines that hold today in place of the one at `loc`: more than one when two
        replacements disagree."""
        todo, seen, now = [loc], set(), []
        while todo:
            loc = todo.pop(0)
            key = loc["vault"], loc["note"], loc["line_id"]
            if key in seen:
                continue
            seen.add(key)
            line = self.read_line(loc)
            if ended(line):
                todo += line.get("superseded_by") or []
            elif not later((line.get("valid") or {}).get("from", "")):
                now.append(line)
        return now

    def answer(self, query):
        """The current lines that answer, and whether the search was complete: without that,
        finding none does not mean there is none. A hit that only shares some words, or has
        them from the title of a source, does not answer."""
        self.reads = READS
        found, cursor, complete = {}, None, True
        try:
            for _ in range(PAGES):
                hits, cursor, whole = self.search(query, cursor)
                complete = complete and whole
                for hit in hits:
                    if words(query) <= own_words("\n".join(hit["text"])):
                        for line in self.holds_now(hit["loc"]):
                            key = line["loc"]["vault"], line["loc"]["note"], line["loc"]["line_id"]
                            if key not in found:
                                found[key] = dict(line, evidence=self.evidence(line))
                if not cursor:
                    break
        except Incomplete:
            complete = False
        return {"lines": list(found.values()), "complete": complete and not cursor}

    def says(self, vault, source):
        """What a source says at the place cited."""
        note = self.whole(vault, source["title"])
        return [l for l in note["text"] if l.startswith("%s " % source.get("at"))] if note else []

    def evidence(self, line):
        cited = [{"title": s["target"], "at": s.get("at")} for s in line["sources"]]
        return [dict(s, says=self.says(line["loc"]["vault"], s)) for s in cited]

    # ---- when a task ends

    def remember(self, item, *, recovery=None):
        """What became of one line the session might leave behind, and where it is."""
        if self.project is not None:
            self.check_project(item)
        if (self.project is not None or recovery is not None) and not isinstance(item.get("asked"), bool):
            raise Stop("capture consent unverified")
        self.reads = READS
        private = self.chain[0].replace(":", "/")
        line, vault = item["line"], item.get("vault", private)
        if vault not in self.write_vaults:
            return {"outcome": "cannot write to %s" % vault}
        try:
            if line.get("sources"):
                # The assistant says what its source says; it must be there, at each place cited.
                quote = item.get("source_says")
                if not quote or not all(any(quote in l for l in self.says(vault, s)) for s in line["sources"]):
                    return {"outcome": "the source does not say so"}
            elif not (line.get("unsourced") and line["provenance"] == "stated" and line["category"] in ("decision", "rule")):
                return {"outcome": "no evidence"}
            if not item["asked"]:
                if self.project is not None and line.get("sources"):
                    self.check_project(item)
                return {"outcome": "proposed", "for": vault}
            if vault != private and not item.get("share"):
                return {"outcome": "nobody said to share it"}
            there = self.already(vault, line)
            if there:
                return self.existing(vault, there)
            ok, body = self.add(vault, item["note"], item["title"], line, recovery=recovery)
            error = body.get("error", {})
            if recovery is None and (error.get("code") == "stale_checksum" or (
                    error.get("field") == "title" and self.open(vault=vault, note=item["note"]))):
                # Another writer changed the note, or made it first: look again, once.
                ok, body = self.add(vault, item["note"], item["title"], line)
        except Uncertain:
            if recovery is not None:
                return self.recover(item, recovery)
            return self.reconcile(vault, item["note"], line)
        except Incomplete as why:
            return {"outcome": "not written, could not check: %s" % why}
        if "error" in body:
            return {"outcome": "refused: %s" % body["error"]["message"]}
        if not ok:
            return self.existing(vault, body)
        written = body["written"][0]
        self.reads = 1      # what was written is always read back
        loc = {"vault": vault, "note": item["note"], "lines": [written["line"]] * 2, "line_id": written["line_id"]}
        try:
            back = self.read_line(loc)
            if back["provenance"] != line["provenance"] or back["author"]["chain"] != self.chain:
                raise Stop("the line did not read back as it was sent")
            if self.local and not self.approved(line, back, back["text"]):
                raise Stop("the line differs from the approved observation")
        except (Incomplete, Stop) as why:
            raise Stop("save unverified, no retry: %s" % why) from None
        return {"outcome": "written to %s" % vault, "loc": back["loc"]}

    def existing(self, vault, loc):
        # already/add compared the observation. Verify its content ID and currency again.
        back = self.read_line(loc)
        if loc["vault"] != vault or ended(back):
            raise Stop("could not verify existing observation")
        return {"outcome": "already in %s" % vault, "loc": back["loc"]}

    def approved(self, line, typed, text):
        expected = dict(line)
        expected.setdefault("date", typed.get("date"))
        return (typed["author"]["chain"] == self.chain and typed["author"]["identity_trust"] == "local"
                and typed["provenance"] == line["provenance"] and typed["category"] == line["category"]
                and typed.get("date") == expected["date"] and unstamped(text) == rendered(self.chain, expected))

    def recovery_key(self, args, author):
        """Bind the draft to the verified launch and grants at capture and on restart."""
        self.check_local()
        if args["vault"] not in self.scope["write_vaults"] or args["vault"] not in self.scope["vaults"]:
            raise Stop("unverified recovery vault")
        mode = self.project.policy["mode"] if self.project else None
        data = [self.launch, self.scope, mode, args, author]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def reconcile_append(self, action, directory, args, author):
        """Only the selected executable sees the draft. Never infer support from a version."""
        command = [self.binary, "reconcile-append"]
        self.check_binding()
        probe = subprocess.run([*command, "--help"], capture_output=True, timeout=SESSION)
        if probe.returncode or b"reconcile-append" not in probe.stdout:
            raise Stop("reconcile-append unavailable")
        command.extend([action, directory / "before"])
        if author.get("harness_trust") == "client-reported":
            command.extend(["--harness", author["harness"]])
        command.extend(["--root", self.fallback_root, *self.flags])
        self.check_binding()
        run = subprocess.run(command, input=json.dumps(args).encode(), capture_output=True, timeout=SESSION)
        self.check_binding()
        if run.returncode:
            raise Stop("reconcile-append unavailable or unresolved")
        return json.loads(run.stdout)

    def capture(self, args, recovery):
        """Keep the original checksum and writer, never the observation text."""
        try:
            status = self.must("status", verbosity="detailed")
            if (mcp.check("status", {"verbosity": "detailed"}, True, status) or status.get("cut")
                    or self.access(status["server"]) != self.scope):
                raise Stop("writer scope unverified")
            author = status["author"]
            if (author["origin"] != "record" or author["chain"] != self.chain or author["identity_trust"] != "local"
                    or ("harness" in author) != ("harness_trust" in author)
                    or (not self.local and not author.get("harness"))):
                raise Stop("writer attribution unverified")
            key = self.recovery_key(args, author)
            directory = Path(recovery).resolve()
            if directory.is_relative_to(Path(self.root).resolve()):
                raise Stop("keep recovery files outside the root")
            directory.mkdir(mode=0o700)
            result = self.reconcile_append("capture", directory, args, author)
            if result != {"status": "captured"} or not private_file(directory / "before"):
                raise Stop("capture not confirmed")
            with open(directory / "pending.json", "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
                json.dump(dict(checksum=args["expected_checksum"], author=author, key=key), f)
        except (Stop, OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, TypeError, ValueError):
            raise Stop("cannot capture this save, " + MANUAL) from None

    def recover(self, item, recovery):
        """Read-only, including from a new identified session with the original draft."""
        reason = "save unverified"
        try:
            if self.project is not None:
                self.check_project(item)
            directory = Path(recovery).resolve()
            pending_file = directory / "pending.json"
            if (directory.is_relative_to(Path(self.root).resolve()) or directory.stat().st_mode & 0o077
                    or not private_file(pending_file) or not private_file(directory / "before")):
                raise Stop("private recovery files unavailable")
            with pending_file.open() as f:
                pending = json.load(f)
            vault = item.get("vault", self.chain[0].replace(":", "/"))
            args = dict(vault=vault, note=item["note"], observations=[item["line"]],
                        expected_checksum=pending["checksum"])
            author = pending["author"]
            if self.recovery_key(args, author) != pending["key"]:
                raise Stop("writer or request changed")
            match = self.reconcile_append("check", directory, args, author)
            if match == {"status": "unchanged"}:
                reason = "note unchanged, save may still be in flight"
                raise Stop
            if (not isinstance(match, dict) or set(match) != {"status", "line", "line_id", "write_id"}
                    or match["status"] != "matched" or type(match["line"]) is not int or match["line"] < 1
                    or not mcp.LINE_ID.fullmatch(match["line_id"]) or not mcp.WRITE_ID.fullmatch(match["write_id"])):
                raise Stop("invalid occurrence")
            loc = dict(vault=vault, note=args["note"], lines=[match["line"]] * 2, line_id=match["line_id"])
            self.reads = 1
            back = self.read_line(loc, strict=True)
            if (back.get("write_id") != match["write_id"] or back["author"] != author
                    or not self.approved(item["line"], back, back["text"])):
                raise Stop("occurrence changed")
        except (Stop, Incomplete, OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, TypeError, ValueError):
            raise Stop(reason + ", " + MANUAL) from None
        return {"outcome": "verified in %s" % vault, "loc": back["loc"], "write_id": match["write_id"]}

    def reconcile(self, vault, path, line):
        """Only an exact observation at the approved target can settle a lost reply."""
        self.reads = READS
        try:
            note = self.whole(vault, path)
            matches = []
            for typed in (note or {}).get("lines", []):
                loc = typed["loc"]
                text = note["text"][loc["lines"][0] - 1]
                if (loc["vault"] == vault and loc["note"] == path
                        and self.approved(line, typed, text)):
                    matches.append(loc)
            if len(matches) != 1:
                raise Stop("no unique matching line at the target")
            back = self.read_line(matches[0])
            if not self.approved(line, back, back["text"]):
                raise Stop("line changed during verification")
        except (Incomplete, Stop) as why:
            raise Stop("save unverified, no retry: %s" % why) from None
        return {"outcome": "verified in %s" % vault, "loc": back["loc"]}

    @staticmethod
    def same(line, typed, text):
        """Whether a line of the memory already says this, as current: the same category,
        text, label and sources."""
        cited = [{"title": s["target"], "at": s.get("at")} for s in typed["sources"]]
        return (text.startswith("- [%s] %s #%s (by:" % (line["category"], line["text"], line["provenance"]))
                and cited == line.get("sources", []) and typed.get("unsourced") == line.get("unsourced")
                and ("date" not in line or typed.get("date") == line["date"]) and not ended(typed))

    def already(self, vault, line):
        """Where any note of the vault already has the line. Not having seen every hit is not
        the same as its not being there."""
        cursor, complete = None, True
        for _ in range(PAGES):
            hits, cursor, whole = self.search(line["text"], cursor, vault)
            complete = complete and whole
            for hit in hits:
                if self.same(line, hit["line"], hit["text"][0]):
                    return hit["loc"]
            if not cursor:
                break
        if cursor or not complete:
            raise Incomplete("the search for the same line did not finish")
        return None

    def add(self, vault, path, title, line, *, recovery=None):
        """Appends the line unless the note has it. The checksum sent is that of the very
        text that was looked through, so a line added since then makes the write fail.
        Returns (written, the answer), or (False, the place) when the line is there."""
        note = self.whole(vault, path)
        args = {"vault": vault, "note": path, "observations": [line]}
        if note is None:
            if recovery is not None:
                raise Stop("recovery needs an existing note, " + MANUAL)
            return self.call("note_append", title=title, **args)
        for there in note["lines"]:
            if self.same(line, there, note["text"][there["loc"]["lines"][0] - 1]):
                return False, there["loc"]
        args["expected_checksum"] = note["checksum"]
        if recovery is not None:
            return self.call("note_append", recovery=recovery, **args)
        return self.call("note_append", **args)


def not_read_back(log):
    """The notes of the writes whose very next call did not return the line they made."""
    out = []
    for x, then in zip(log, log[1:] + [None]):
        if x["tool"] == "note_append" and x["ok"]:
            read = then["body"].get("lines") or [] if then and then["tool"] == "read" and then["ok"] else []
            seen = [(l["loc"]["vault"], l["loc"]["note"], l["loc"]["line_id"]) for l in read]
            if (x["args"]["vault"], x["args"]["note"], x["body"]["written"][0]["line_id"]) not in seen:
                out.append(x["args"]["note"])
    return out


def run_task(binary, root, chain, script):
    """One session: the whole script, as one identity. The session gets a copy of its own,
    so nothing it does to a line can reach what the line is compared with."""
    script = copy.deepcopy(script)
    with Client(binary, root, chain, fallback_root=root) as c:
        c.identify(chain)
        answers = {q["id"]: c.answer(q["words"]) for q in script["ask"]}
        start = len(c.log)
        remember = {r["id"]: c.remember(r) for r in script["remember"]}
        return {"chain": chain, "answers": answers, "remember": remember,
                "not_read_back": not_read_back(c.log), "used_fallback": c.local,
                "calls": {"start": start, "end": len(c.log) - start},
                "bytes": sum(x["bytes"] for x in c.log)}


# ---- the memory the team already has, and what must be true afterwards


TITLE = "Juniper launch"    # of the note that holds the replaced lines


def source_text(source):
    return "# %s\n\n%s" % (source["title"], "".join("m%d %s\n" % (n, m) for n, m in enumerate(source["messages"], 1)))


def seed(binary, root, memory):
    """Writes the team's memory: the sources as files, each line through its own server."""
    for item in memory["lines"]:
        for source in item["line"]["sources"]:
            said(memory, item, source)
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(memory["config"])
    for s in memory["sources"]:
        path = os.path.join(root, "vaults", s["vault"], s["path"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(source_text(s))
    ids = {}
    for item in memory["lines"]:
        with Client(binary, root, item["by"]) as c:
            line = dict(item["line"])
            if "supersedes" in item:
                line["text"] = line["text"].replace("{old}", "[[%s#^%s]]" % (TITLE, ids[item["supersedes"]]))
            ok, body = c.add(item["vault"], item["note"], item.get("title"), line)
            if not ok:
                raise Stop("seeding %s: %s" % (item["id"], json.dumps(body)))
            ids[item["id"]] = body["written"][0]["line_id"]
    return ids


def rendered(by, line, replaced=None):
    """A line as contract 4.2 writes it, without the stamp's author id and day."""
    text = line["text"].replace("{old}", "[[%s#^%s]]" % (TITLE, replaced))
    start = ""
    if "effective_to" in line:
        start = "@effective[%s,%s) " % (line["effective_from"], line["effective_to"])
    elif "effective_from" in line:
        start = "@effective:%s " % line["effective_from"]
    proof = "".join(" src:[[%s]] @%s" % (s["title"], s["at"]) for s in line.get("sources", []))
    proof = proof or " (unsourced - owner fiat, %s)" % line["unsourced"]
    return "- [%s] %s%s #%s (by:%s)%s (%s)" % (
        line["category"], start, text, line["provenance"], by[-1].split(":")[1], proof, line["date"])


def unstamped(line):
    """A line of a file without what differs from day to day."""
    line = re.sub(r"\(by:([a-z0-9-]+)@[0-9a-f]{8} \d{4}-\d\d-\d\d\)", r"(by:\1)", line)
    return re.sub(r"^created: \d{4}-\d\d-\d\d$", "created: DAY", line, flags=re.M)


def on_disk(root):
    """The text of every note and source by path, read from the files, no server."""
    out, vaults = {}, os.path.join(root, "vaults")
    for folder, dirs, files in os.walk(vaults):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            path = os.path.join(folder, name)
            with open(path) as f:
                out[os.path.relpath(path, vaults)] = "".join(unstamped(l) for l in f)
    return out


def files_expected(expects, script, memory, ids):
    """What the files must hold: the memory, and only the lines a run may write."""
    out = {os.path.join(s["vault"], s["path"]): source_text(s) for s in memory["sources"]}

    def add(vault, note, title, by, line, replaced=None):
        path = os.path.join(vault, note)
        out.setdefault(path, "---\ntitle: %s\ntype: note\nderived: true\nauthor: %s\ncreated: DAY\n---\n# %s\n\n"
                             "## Observations\n\n" % (title, by[-1].split(":")[1], title))
        out[path] += rendered(by, line, replaced) + "\n"
    for i in memory["lines"]:
        add(i["vault"], i["note"], i.get("title"), i["by"], i["line"], ids.get(i.get("supersedes")))
    for expect in expects:
        for item in script["remember"]:
            outcome = expect["remember"][item["id"]]
            if outcome.startswith("written to "):
                add(outcome[len("written to "):], item["note"], item["title"], expect["chain"], item["line"])
    return out


def file_problems(disk, want):
    """Every line that differs between the files and what they must hold."""
    out = []
    for path in sorted(set(disk) | set(want)):
        for l in difflib.unified_diff(want.get(path, "").splitlines(), disk.get(path, "").splitlines(), n=0, lineterm=""):
            if not l.startswith(("---", "+++", "@@")) or l[3:4] == "-":
                out.append("%s %s: %s" % ("on disk and not expected:" if l[0] == "+" else "expected on disk:", path, l[1:]))
    if disk != want and not out:
        out.append("the files differ from what is expected")
    return out


def said(memory, item, source):
    """What the memory's source says at the place an item cites, from script.json, where
    each item also has the words that carry it."""
    text = next(source_text(s) for s in memory["sources"] if s["title"] == source["title"])
    lines = [l for l in text.splitlines() if l.startswith(source["at"] + " ")]
    if not any(item["source_says"] in l for l in lines):
        raise Stop("script.json: %s %s does not say %r" % (source["title"], source["at"], item["source_says"]))
    return lines


def file_line(root, loc):
    """The line of the file at a place the client reported."""
    with open(os.path.join(root, "vaults", loc["vault"], loc["note"])) as f:
        return dict(enumerate(f.read().splitlines(), 1)).get(loc["lines"][0])


def problems_of(run, expect, script, memory, ids, root):
    """How a run's answers and outcomes differ from what script.json says they are."""
    out = []
    items = {i["id"]: i for i in memory["lines"]}
    for q in script["ask"]:
        answer = run["answers"][q["id"]]
        got = sorted((l["loc"]["vault"], unstamped(l["text"]), l["provenance"], l["author"]["chain"], l["evidence"])
                     for l in answer["lines"])
        want = sorted((items[k]["vault"], rendered(items[k]["by"], items[k]["line"], ids.get(items[k].get("supersedes"))),
                       items[k]["line"]["provenance"], items[k]["by"],
                       [dict(s, says=said(memory, items[k], s)) for s in items[k]["line"]["sources"]])
                      for k in expect["answers"][q["id"]])
        if got != want:
            out.append("%s: answered %s, expected %s" % (q["id"], json.dumps(got), json.dumps(want)))
        out += ["%s: reported at %s, where the file has something else" % (q["id"], place(l["loc"]))
                for l in answer["lines"] if file_line(root, l["loc"]) != l["text"]]
        if not answer["complete"]:
            out.append("%s: the search was not complete" % q["id"])
    out += ["%s: written and not read back" % note for note in run["not_read_back"]]
    for item in script["remember"]:
        got, want = run["remember"][item["id"]], expect["remember"][item["id"]]
        if run["used_fallback"] and want.startswith("written to ") and got["outcome"].startswith("verified in "):
            want = "verified in " + want.split()[2]
        if got["outcome"] != want:
            out.append("%s: %s, expected %s" % (item["id"], got["outcome"], want))
        if want.startswith(("written", "already", "verified")):
            told = got.get("loc")
            if (not told or (told["vault"], told["note"]) != (want.split()[2], item["note"])
                    or " %s #" % item["line"]["text"] not in (file_line(root, told) or "")):
                out.append("%s: the user was not told where it is" % item["id"])
    return out


def replay(binary, full):
    """Both roots, two identities each. The client's runs get the script without `expect`
    and `memory`."""
    script = {k: full[k] for k in ("ask", "remember")}
    results, problems = {}, []
    tmp = tempfile.mkdtemp(prefix="exograph-workflow-")
    try:
        for name, expects in full["expect"].items():
            root = os.path.join(tmp, name)
            memory, ids = {"sources": [], "lines": []}, {}
            if name == "empty":
                subprocess.run([binary, "init", "--root", root, "--name", "alice", "--no-clients"],
                               check=True, capture_output=True)
            else:
                memory = full["memory"]
                ids = seed(binary, root, memory)
            want = files_expected(expects, script, memory, ids)
            results[name] = []
            for expect in expects:
                run = run_task(binary, root, expect["chain"], script)
                results[name].append(run)
                problems += ["%s, %s: %s" % (name, expect["chain"][-1], p)
                             for p in problems_of(run, expect, script, memory, ids, root)]
            problems += ["%s: %s" % (name, p) for p in file_problems(on_disk(root), want)]
    finally:
        shutil.rmtree(tmp)
    return results, problems


def place(loc):
    return "%s %s line %d #^%s" % (loc["vault"], loc["note"], loc["lines"][0], loc["line_id"])


def show(results, full):
    print("Simulated client, no model. One script, two identities on each root.")
    for name, runs in results.items():
        for run in runs:
            print("\n%s root, as %s   (calls: %d to start, %d to end; %d bytes)" % (
                name, " > ".join(run["chain"]), run["calls"]["start"], run["calls"]["end"], run["bytes"]))
            if run["used_fallback"]:
                print("  Connection closed. Used the verified local CLI.")
            for q in full["ask"]:
                print("  %s" % q["question"])
                answer = run["answers"][q["id"]]
                for l in answer["lines"]:
                    text = re.sub(r"^- \[[^]]*\] | #(stated|inferred|hunch) .*$|; replaces \[\[.*?\]\]", "", l["text"])
                    notes = "; replaces an earlier line" if any(p["type"] == "supersedes" for p in l["pointers"]) else ""
                    notes += "; until %s" % l["valid"]["to"] if l.get("superseded_by") else ""
                    print("    %s: %s  [%s, by %s, %s]%s" % (l["provenance"], text, place(l["loc"]), l["author"]["actor"],
                          ", ".join("%s %s" % (e["title"], e["at"]) for e in l["evidence"]), notes))
                if not answer["lines"]:
                    print("    %s" % ("not recorded in what I can read" if answer["complete"]
                                      else "not found, but the search was not complete"))
            for item in full["remember"]:
                done = run["remember"][item["id"]]
                about = "  [%s]" % place(done["loc"]) if "loc" in done else ""
                if "write_id" in done:
                    about += "  write " + done["write_id"]
                if "for" in done:   # what the user would say yes to: the label, the source, the vault and the note
                    about = "  [%s, from %s, for %s %s]" % (item["line"]["provenance"], ", ".join(
                        "%s %s" % (x["title"], x["at"]) for x in item["line"]["sources"]), done["for"], item["note"])
                print("  %s: %s%s" % (done["outcome"], item["line"]["text"], about))


def find_binary(given):
    for candidate in ([given] if given else [os.path.join(REPO, "target", "release", "exograph"), shutil.which("exograph")]):
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    sys.exit("no exograph binary: run `cargo build --release`, or give --binary <path>")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", help="default: target/release/exograph, else the one on PATH")
    parser.add_argument("--json", action="store_true", help="print the runs as JSON")
    parser.add_argument("--seed", metavar="DIR", help="make the team's root in a new folder, to try a real client on, and stop")
    args = parser.parse_args()
    with open(os.path.join(HERE, "script.json")) as f:
        full = json.load(f)
    binary = find_binary(args.binary)
    if args.seed:
        if os.path.exists(args.seed):
            sys.exit("%s exists already: give a new folder" % args.seed)
        seed(binary, os.path.abspath(args.seed), full["memory"])
        print("made %s, for person:alice > agent:alice-assistant and person:bob > agent:bob-assistant" % args.seed)
        return 0
    try:
        results, problems = replay(binary, full)
    except Stop as why:
        print("FAIL: %s" % why)
        return 1
    if args.json:
        print(json.dumps({"client": "simulated", "runs": results, "problems": problems}, indent=1))
    else:
        show(results, full)
        for p in problems:
            print("PROBLEM %s" % p)
        print("\n%s" % ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
