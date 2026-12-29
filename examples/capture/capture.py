#!/usr/bin/env python3
"""Save one decision from the terminal: look, confirm, write, read back.

    python3 examples/capture/capture.py --root <root> --as person:<you> \\
        --note decisions/launch.md --title "Juniper launch" \\
        --i-decided "planning call, 21 December" The Juniper launch moves to Friday

The client starts `exograph serve` and calls `status`, `read` and `note_append` as they
are. It shows who is writing, where the line goes, its category, what it rests on and
the line itself, and writes only after a typed `yes`. Then a second server process
reads the line back. README.md says what each step is for.

    python3 examples/capture/capture.py --root <root> --as person:<you> --recover

looks again for the writes nobody could confirm, and writes nothing.

Python 3.9 or later, standard library only.
"""
import argparse
import datetime
import difflib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

try:
    import termios
except ImportError:         # not a POSIX terminal: nothing typed ahead can be discarded
    termios = None

import pending

CLIENT = {"name": "capture-example", "version": "1"}
REVIEWS = ("supersedes", "superseded", "endorsed", "contradiction")   # they point at a line someone wrote
PAGE = 400          # lines of a note asked for at once: `read`'s own default
SETTLE = 2          # seconds a server that has just started is given to count the files it cannot serve
# The codes of contract 3.3 that refuse a call, with nothing written. `internal` does not say
# that, and neither does an error without a code or with one not known here.
REFUSALS = ("invalid_argument", "not_found", "not_indexed", "ambiguous", "cursor_expired", "stale_checksum",
            "refused", "invalid_line")


class Stop(Exception):
    """This client did not write, and says why."""


class NoAnswer(Exception):
    """The server gave no usable answer: it ended, hung, or sent something else."""


class Session:
    """One MCP session with `exograph serve` over stdio, as one person. A request with no
    answer within `timeout` seconds stops the server."""

    def __init__(self, binary, root, who, timeout):
        self.timeout, self.last_id = timeout, 0
        # Held by whoever signals the server's group, and by whoever reaps the server. The call
        # that stops a late server runs in a thread of its own, and a process id that was
        # reaped can be another's the moment after.
        self.ending = threading.Lock()
        self.errors = tempfile.TemporaryFile()
        try:
            # An argument array: no shell reads the root, the name or anything else.
            # A process group of its own, where there are such: stopping it stops what it started.
            self.proc = subprocess.Popen([binary, "serve", "--root", root, "--as", who],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors,
                                         start_new_session=hasattr(os, "killpg"))
        except OSError as why:
            self.errors.close()
            raise NoAnswer("cannot start %s: %s" % (binary, why)) from None
        try:
            self._request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": CLIENT})
            self._send({"method": "notifications/initialized"})
        except BaseException:
            self.stop()
            raise

    def _send(self, message):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        self.proc.stdin.flush()

    def _request(self, method, params):
        self.last_id += 1
        late = threading.Event()
        timer = threading.Timer(self.timeout, lambda: (late.set(), self._kill()))
        timer.start()
        try:
            self._send({"id": self.last_id, "method": method, "params": params})
            for line in iter(self.proc.stdout.readline, b""):
                answer = json.loads(line)
                if isinstance(answer, dict) and answer.get("id") == self.last_id and "method" not in answer:
                    if not isinstance(answer.get("result"), dict):
                        raise NoAnswer("%s: %s" % (method, json.dumps(answer.get("error"))))
                    return answer["result"]
        except ValueError as why:
            if not late.is_set():       # else it was stopped in the middle of a line
                raise NoAnswer("%s: %s" % (method, why)) from None
        except OSError:
            pass            # its input is closed: it has ended, and may have said why
        finally:
            timer.cancel()
        # Its pipes closed, so it has ended and has said what it had to say. Whatever it
        # started is stopped before it is reaped, while its process group is still its own.
        self._kill()
        self._reap()
        if late.is_set():
            raise NoAnswer("no answer to %s within %g seconds, so the server was stopped" % (method, self.timeout))
        self.errors.seek(0)
        said = self.errors.read().decode(errors="replace").strip().splitlines()
        raise NoAnswer("exograph serve ended%s" % (": " + said[-1] if said else ""))

    def call(self, tool, **args):
        """(ok, body): the tool's structured answer, never its text."""
        result = self._request("tools/call", {"name": tool, "arguments": args})
        body, ok = result.get("structuredContent"), not result.get("isError", False)
        if not isinstance(body, dict) or (not ok and not isinstance(body.get("error"), dict)):
            raise NoAnswer("%s: an answer with no structured content" % tool)
        return ok, body

    def close(self):
        """Ends the session as a client does, by closing the server's input. Only for a
        session whose calls were all answered: `stop` is for the others."""
        try:
            self.proc.stdin.close()
            self._reap(5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self.stop()

    def _kill(self):
        # From the look at whether it was reaped to the end of the signal, nobody reaps it.
        with self.ending:
            if self.proc.returncode is not None:
                return          # ended and reaped: its process id is no longer its own
            try:
                if hasattr(os, "killpg"):
                    os.killpg(self.proc.pid, signal.SIGKILL)
                else:
                    self.proc.kill()
            except OSError:
                pass            # it has ended already

    def _reap(self, timeout=None):
        """Waits for the server to end and takes its exit code, which frees its process id. The
        one place that does: no signal is under way then, and one that comes later is not sent."""
        with self.ending:
            self.proc.wait(timeout=timeout)

    def stop(self):
        """Ends the server now, with the processes of its group. Nothing it was doing goes on."""
        self._kill()
        self._reap()
        for pipe in (self.proc.stdin, self.proc.stdout, self.errors):
            try:
                pipe.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        # After an error or an interrupt the server is not waited for.
        self.close() if kind is None else self.stop()


def read(session, wait, **args):
    """One `read`. None when there is no such note. A root's first index takes a moment."""
    deadline = time.monotonic() + wait
    while True:
        ok, body = session.call("read", **args)
        if ok:
            return body
        error = body["error"]
        if error.get("code") == "not_found":
            return None
        if error.get("code") != "not_indexed" or time.monotonic() > deadline:
            raise Stop("read %s: %s" % (args["note"], error.get("message")))
        time.sleep(0.2)


def lines_of(text):
    """The lines of a text as the server numbers them: ended by a line feed, nothing else."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def whole(session, wait, vault, note):
    """A whole note: its path, checksum and text by line. None if there is none. The text
    is asked for alone, page by page, and in smaller pages when one comes shortened."""
    args, text, size, end, checksum = {"note": note}, [], PAGE, None, None
    while True:
        body = read(session, wait, vault=vault, **args)
        if body is None and checksum is None:
            return None
        if body is None or checksum not in (None, body["loc"]["checksum"]):
            raise Stop("%s changed while it was being read; try again" % note)
        path, checksum = body["loc"]["note"], body["loc"]["checksum"]
        if body.get("cut"):
            size //= 2
            if size == 0:
                raise Stop("line %d of %s is too long for this client to read" % (len(text) + 1, path))
        else:
            text += lines_of(body["text"])
            if body["truncated"]:
                end = body["next"][1]
            served = body["loc"].get("lines")       # absent when the answer is the whole note
            if served and len(text) != served[1]:
                raise Stop("%s did not come line by line as its numbers say" % path)
            if end is None or len(text) >= end:
                return {"path": path, "vault": body["loc"]["vault"], "checksum": checksum, "text": text}
        # Until an answer says where the note ends, it is asked for from the top in fewer lines.
        args = {"note": path, "max_lines": size} if end is None else {
            "note": path, "lines": [len(text) + 1, min(len(text) + size, end)]}


def typed(session, wait, note, number):
    """The typed line at one line number of a note that was just read, or None."""
    if not 1 <= number <= len(note["text"]):
        return None
    body = read(session, wait, vault=note["vault"], note=note["path"], lines=[number, number], verbosity="detailed")
    if body is None or body["loc"]["checksum"] != note["checksum"]:
        return None
    for line in body.get("lines") or []:
        if line["loc"]["lines"][0] == number:
            return dict(line, text=note["text"][number - 1])
    return None


def note_at(session, wait, vault, path):
    """The note at exactly this path, or None. `read` also takes titles; a path is asked for."""
    note = whole(session, wait, vault, path)
    return note if note and note["path"] == path and note["vault"] == vault else None


# ---- what the person is shown before anything is written


def identify(session, who):
    """Who the server says is writing, and where they may write."""
    ok, body = session.call("status", verbosity="detailed")
    if not ok:
        raise Stop("status: %s" % body["error"].get("message"))
    server, author = body["server"], body.get("author") or {}
    if server.get("chain") != [who] or author.get("chain") != [who] or author.get("kind") != "human":
        raise Stop("the server says this session is %s, not %s alone"
                   % (" > ".join(server.get("chain") or ["nobody"]), who))
    skipped = (body.get("vault") or {}).get("skipped") or {}
    return {"author": author, "write_vaults": server.get("write_vaults") or [],
            "read_vaults": server.get("vaults") or [], "skipped": sum(skipped.values())}


def destination(me, who, asked):
    """The vault to write to: the person's own unless they named another."""
    vault = asked or "person/" + who.split(":")[1]
    if vault not in me["write_vaults"]:
        raise Stop("%s cannot write to %s. Vaults you can write to: %s"
                   % (who, vault, ", ".join(me["write_vaults"]) or "none"))
    return vault


def shared_with(vault):
    kind = vault.split("/")[0]
    if kind == "person":
        return "your private vault"
    return "SHARED with %s" % ("the whole organisation" if kind == "org" else "everyone who reads %s" % vault)


def evidence(session, wait, vault, args):
    """What the line rests on: a source of that vault, read now, or the person's own word."""
    if args.i_decided is not None:
        return {"unsourced": args.i_decided}
    deadline = time.monotonic() + wait
    while True:
        source = whole(session, wait, vault, args.source)
        # A title is looked up in the index, which a new root is still building. A path is not.
        if source is not None or args.source.endswith(".md") or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    if source is None:
        raise Stop("no source %r in %s. A source is a file under sources/ of the vault the line goes to"
                   % (args.source, vault))
    if not source["path"].startswith("sources/"):
        raise Stop("%s is a note, not a source: a source is a file under sources/, which nothing edits"
                   % source["path"])
    said = [l for l in source["text"] if args.at and re.match(re.escape(args.at) + r"\b", l)]
    if args.at and not said:
        raise Stop("%s has no line that starts with %s" % (source["path"], args.at))
    return {"source": {"title": args.source, **({"at": args.at} if args.at else {})}, "path": source["path"],
            "said": said or [l for l in source["text"] if l.strip()][:1], "length": len(source["text"])}


def rendered(author, plan, day=None):
    """The line as contract 4.2 writes it; the server's own copy is compared with it afterwards.
    Without a day, the stamp has neither the author id nor the day, which are the server's to choose."""
    name = author["actor"].split(":")[1]
    stamp = "(by:%s@%s %s)" % (name, author["id"], day) if day else "(by:%s)" % name
    if "unsourced" in plan["evidence"]:
        proof = " (unsourced - owner fiat, %s)" % plan["evidence"]["unsourced"]
    else:
        source = plan["evidence"]["source"]
        proof = " src:[[%s]]%s" % (source["title"], " @" + source["at"] if "at" in source else "")
    return "- [%s] %s #stated %s%s (%s)" % (plan["category"], plan["text"], stamp, proof, plan["date"])


def show(say, who, me, plan, note, title):
    author, proof = me["author"], plan["evidence"]
    say("")
    say("  Acting as    %s (%s), author id %s" % (who, author["kind"], author["id"]))
    say("               The server takes this name from --as on this machine: identity %s, no login."
        % author["identity_trust"])
    say("  Destination  %s, %s" % (plan["vault"], shared_with(plan["vault"])))
    if note is None:
        say("  Note         %s, a new note titled \"%s\"" % (plan["note"], title))
    else:
        say("  Note         %s, an existing note of %d lines (%s)" % (plan["note"], len(note["text"]), note["checksum"][:19]))
        say("               The line is added to its observations. No existing line changes.")
        if title:
            say("               --title is not used: the note is already there.")
    say("  Category     %s" % plan["category"])
    if "unsourced" in proof:
        say("  Source       none: your own decision, on your word. Said at: %s" % proof["unsourced"])
    else:
        at = proof["source"].get("at")
        say("  Source       %s in %s%s" % (proof["path"], plan["vault"], ", at %s:" % at if at else
                                           ", all %d lines of it: no message cited. It starts:" % proof["length"]))
        for line in proof["said"]:
            say("               %s" % line)
    say("  Line         %s" % plan["line"])
    say("")


def show_change(say, path, before, after):
    """What is in the note now that was not there when the person said yes."""
    say("")
    say("%s changed after you were shown it. Nothing was written." % path)
    if after is None:
        say("It is no longer there.")
        return
    # Without the two lines that name the files and the lines that number the changes.
    diff = [l for l in list(difflib.unified_diff(before["text"] if before else [], after["text"], n=0, lineterm=""))[2:]
            if not l.startswith("@@")]
    say("It is there now, with these lines:" if before is None else "What changed ('+' added, '-' removed):")
    if not diff:
        say("  (no line reads differently: only line ends or the end of the file changed)")
    for line in diff:       # all of it: the next yes is for the note as it is now
        say("  %s %s" % (line[0], line[1:]))


def confirmed(say, question):
    """True only for a `yes` typed after the question. The end of the input is not a yes."""
    if sys.stdin is None:       # closed: nobody can answer
        return False
    if termios and sys.stdin.isatty():
        # What was typed before this question was not an answer to it.
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    say("%s Type yes to write it, anything else to cancel: " % question, end="")
    return sys.stdin.readline().strip() == "yes"


# ---- the write, and the look afterwards


def request(plan, note, title):
    line = {"category": plan["category"], "text": plan["text"], "provenance": "stated", "date": plan["date"]}
    if "unsourced" in plan["evidence"]:
        line["unsourced"] = plan["evidence"]["unsourced"]
    else:
        line["sources"] = [plan["evidence"]["source"]]
    args = {"vault": plan["vault"], "note": plan["note"], "observations": [line], "verbosity": "detailed"}
    # The checksum is that of the note the person was shown: a note changed since then is refused.
    args.update({"title": title} if note is None else {"expected_checksum": note["checksum"]})
    return args


def moved(error, note):
    """Whether a refusal says the note is not as it was shown: changed, made meanwhile, or gone."""
    code = error.get("code")
    return (code == "stale_checksum" or (note is None and code == "invalid_argument" and error.get("field") == "title")
            or (note is not None and code == "not_found"))


def unstamped(line):
    """A line without the author id and the day of its stamp, to compare with `rendered` without
    a day. Its stamp is the first: the server refuses one in the words before it. The title of
    a source comes after it, and what looks like a stamp there is left as it is."""
    return re.sub(r"\(by:([a-z0-9-]+)@[0-9a-f]{8} \d{4}-\d\d-\d\d\)", r"(by:\1)", line, count=1)


def read_back(args, plan, answer):
    """The line the server answered with, as a second client finds it, typed and with its
    text: another server process as the same person, started after the first one ended.
    Stops when it does not find it. A line has no write id until the indexer has seen it,
    which may be another open server, so it is waited for."""
    number, line_id = answer["written"][0]["line"], answer["written"][0]["line_id"]
    deadline = time.monotonic() + args.wait
    while True:
        with Session(args.binary, args.root, args.who, args.timeout) as second:
            after = note_at(second, args.wait, plan["vault"], plan["note"])
            line = typed(second, args.wait, after, number) if after and isinstance(number, int) else None
        late = time.monotonic() > deadline
        if line and line["loc"].get("line_id") == line_id and (line.get("write_id") or late):
            return line
        if late:
            raise Stop("it finds no line %s in %s with the id the server answered with" % (number, plan["note"]))
        time.sleep(0.5)


# ---- a write that got no answer, now or in an earlier run


def absent(session, who, vault, path):
    """Whether there is no such note, as far as a server can tell. False when it is there after
    all. Stops when a file may be there that the server cannot serve: that is no answer."""
    ok, body = session.call("read", vault=vault, note=path, max_lines=1)
    if ok and (body["loc"]["vault"], body["loc"]["note"]) == (vault, path):
        return False
    # The server says so when the file is over 8 MiB. Any answer but the plain one may be such a
    # reason. (An answer with another note is as plain: the path is that one's title.)
    said = "" if ok else str(body["error"].get("message"))
    if not ok and (body["error"].get("code") != "not_found" or not said.startswith("no note in vault ")):
        raise Stop("read %s: %s" % (path, said))
    # Of other files it only counts how many it cannot serve, and it may still be counting.
    deadline = time.monotonic() + SETTLE
    while True:
        skipped = identify(session, who)["skipped"]
        if skipped:
            raise Stop("the server serves no note %s, but it skips %d files it cannot serve, and this may "
                       "be one" % (path, skipped))
        if time.monotonic() > deadline:
            return True
        time.sleep(0.2)


def observe(session, wait, who, attempt):
    """What the note shows now of a write that nobody confirmed: (outcome, reason, more).

    - `confirmed`: a line reads as the one sent and carries the write id the server answered
      this very write with.
    - `ambiguous`: lines that are, or may be, new read as the one sent, and nothing says
      which write they are of. The same words by the same person are no proof: another
      session can have written them.
    - `unobserved`: the whole note was read and no new line reads so.

    Stops when it cannot look. That is missing data, and says nothing about the write."""
    facts, deadline = attempt.facts, time.monotonic() + wait
    vault, path, wrote = facts["vault"], facts["note"], facts.get("write_id")
    me = identify(session, who)
    if vault not in me["read_vaults"]:
        raise Stop("%s cannot read %s now" % (who, vault))
    while True:
        note = note_at(session, wait, vault, path)
        if note is None:
            if facts["before"] is not None or wrote:
                raise Stop("%s is not there to be read, and it was: moved, deleted, or grown over 8 MiB" % path)
            if not absent(session, who, vault, path):
                continue            # it was made just now
            return "unobserved", ("the server finds no note %s, as before the write. A file it cannot read and has "
                                  "not counted yet would look the same" % path), {"absent": True}
        unchanged = note["checksum"] == facts["before"]
        if unchanged and not wrote:
            return "unobserved", "the note is exactly as it was before the write", {"unchanged": True}
        found, lines = [], {}
        for number, text in enumerate(note["text"], 1):
            if attempt.fits(unstamped(text)):
                line = lines[number] = typed(session, wait, note, number) or {"loc": {}}
                found.append({"vault": vault, "note": path, "line": number, "line_id": line["loc"].get("line_id"),
                              "write_id": line.get("write_id"), "author": line.get("author"), "text": text,
                              "checksum": note["checksum"]})
        # A line has no write id until the indexer has seen it, and one typed by hand never gets one.
        ids = [match["write_id"] for match in found]
        if all(ids) or (wrote and wrote in ids) or time.monotonic() > deadline:
            break
        time.sleep(0.5)
    proven = [match for match in found if wrote and match["write_id"] == wrote]
    if proven:
        line, author, differs = lines[proven[0]["line"]], proven[0]["author"] or {}, []
        if author.get("chain") != [who] or author.get("id") != facts["author"]:
            differs.append("its author is not the one you were shown, %s (%s)" % (who, facts["author"]))
        if facts.get("line_id") != proven[0]["line_id"]:
            differs.append("its line id is not the one the server answered with, %s" % facts.get("line_id"))
        if line.get("provenance") != "stated":
            differs.append("it does not read as a stated line")
        if not all(source.get("resolved") for source in line.get("sources") or []):
            differs.append("its source does not resolve to a note under sources/")
        if facts.get("differs"):
            differs.append("when it was written, the server's answer was not all as you were shown")
        why = "the line carries the write id the server answered with"
        return "confirmed", why, {"matches": proven, "differs": differs, "unchanged": unchanged}
    same = [ident for ident in facts["same"] if ident]
    new = [match for match in found if match["write_id"] not in same]
    # Lines from before that cannot be told from these: they had no write id then, or one that no
    # line shows now while some line shows none.
    unsure = len(facts["same"]) - len(same)
    if any(match["write_id"] is None for match in new):
        unsure += len(set(same) - set(ids))
    told = "the server answered that it wrote the line, as write %s; " % wrote if wrote else ""
    if not new:
        why = "%sno new line like yours is in %s, " % (told, path)
        why += ("and the note is as it was before the write" if unchanged
                else "but the note is not as you were shown it")
        if found:
            why += "; lines that read the same and were there before the write: %d" % len(found)
        return "unobserved", why, {"unchanged": unchanged}
    if unsure:
        why = ["lines that read like yours: %d. Before the write there were %d that cannot be told from "
               "them, so which are new is not known" % (len(new), unsure)]
    else:
        why = ["%d new lines read like yours" % len(new) if len(new) > 1 else "one new line reads like yours"]
    if any(match["write_id"] is None for match in new):
        why.append("a line without a write id was typed or changed by hand, or is not indexed yet")
    if any((match["author"] or {}).get("id") != facts["author"] for match in new):
        why.append("an author id is not the one you wrote with")
    why.append("the same words are no proof that this write made it, since another session of yours can have "
               "written them")
    return "ambiguous", told + "; ".join(why), {"matches": new, "unchanged": unchanged}


def settled(attempt, look):
    """What `look` finds of an attempt, as one object. What stops it is told as such."""
    try:
        outcome, reason, more = look()
        looked = True
    except Exception as why:
        reason = str(why) if isinstance(why, (Stop, NoAnswer)) else "an answer out of its contract (%r)" % why
        outcome, looked, more = "unobserved", False, {}
    return dict({"attempt": attempt.id, "outcome": outcome, "looked": looked, "reason": reason, "running": attempt.running,
                 "started": attempt.facts["started"], "vault": attempt.facts["vault"], "note": attempt.facts["note"],
                 "matches": [], "differs": [], "unchanged": False, "absent": False}, **more)


def sure(found):
    """Whether nothing is left to look at: the write is proven, and the line is as it was shown."""
    return found["outcome"] == "confirmed" and not found["differs"]


def reopen(args, attempt):
    """The same through a server started for it: nothing an earlier session held is reused."""
    def look():
        with Session(args.binary, args.root, args.who, args.timeout) as fresh:
            return observe(fresh, args.wait, args.who, attempt)
    return settled(attempt, look)


def show_found(say, found):
    say("")
    say("  Write %s, begun %s, to %s in %s" % (found["attempt"], found["started"], found["note"], found["vault"]))
    name = found["outcome"].upper() if found["looked"] else "COULD NOT LOOK"
    say("  %s: %s." % (name, found["reason"]))
    for match in found["matches"]:
        author = match["author"] or {}
        say("    %s in %s, line %d, line id %s, write id %s, by %s (author id %s)" % (
            match["note"], match["vault"], match["line"], match["line_id"] or "none", match["write_id"] or "none",
            " > ".join(author.get("chain") or ["unknown"]), author.get("id")))
        say("    %s" % match["text"])
    for difference in found["differs"]:
        say("  DIFFERENT: %s." % difference)
    if found["running"]:
        say("  Another capture has this write open now, so it may still land.")
    if found["outcome"] == "confirmed":
        say("  It is recorded, and there is nothing to write again.")
    elif found["outcome"] == "ambiguous":
        say("  If a line above is your decision, it is recorded: do not write it again.")
    elif found["absent"]:
        say("  This is no proof that the line is not there. To write it, give the whole command again: it asks first.")
    elif found["looked"]:
        say("  No new line like yours is there now. To write it, give the whole command again: it asks first.")
    else:
        say("  This does not say whether the line was written. Look again when the note can be read.")


def settle(say, attempt):
    """Drops the record of a write that is settled. One that cannot be removed is named."""
    if not attempt.close():
        say("The record of write %s could not be removed, so it will be looked for again: %s" % (attempt.id, attempt.path))


def command(args, *more):
    """How to call this client again, for the same root and person."""
    words = ["python3", sys.argv[0], "--root", args.root, "--as", args.who]
    words += ["--binary", args.binary] if args.binary != "exograph" else []
    words += ["--state", args.state] if args.state != pending.default_folder() else []
    return " ".join(map(shlex.quote, words + list(more)))


def waiting(args):
    """`pending.find` for this root and person."""
    try:
        return pending.find(args.state, args.root, args.who)
    except OSError as why:
        raise Stop("the records of earlier writes in %s cannot be read (%s). Give another folder with --state"
                   % (args.state, why.strerror)) from None


def recover(args, say, progress):
    """Looks for every write of this person in this root that is not settled. Writes nothing
    to a vault, and forgets only the ones it confirms."""
    mine, others, unreadable = waiting(args)
    if not mine and not unreadable:
        say("No write of %s in this root is waiting to be settled." % args.who)
    out = []
    for attempt in mine:
        found = reopen(args, attempt)
        show_found(say, found)
        out.append(found)
        if sure(found):
            progress["done"].append(attempt)
        else:
            say("  Once it is settled for you: %s" % command(args, "--forget", attempt.id))
    if others:
        say("\n%d more in %s, of another root or another person." % (others, args.state))
    for path in unreadable:
        say("\nThis record cannot be read, so whose it is and what it was about are not known: %s" % path)
    say("\nNothing was written.")
    return (0 if all(map(sure, out)) and not unreadable else 3), {
        "outcome": "looked", "writes": out, "others": others, "unreadable": unreadable}


def forget(args, say):
    mine, _, unreadable = waiting(args)
    for path in unreadable:
        if os.path.basename(path) == args.forget + ".json":
            raise Stop("this record cannot be read, so whose it is and what it was about are not known. Remove "
                       "the file yourself if you do not need it: %s" % path)
    for attempt in mine:
        if attempt.id == args.forget:
            if attempt.running:
                raise Stop("another capture has write %s open now" % attempt.id)
            if not attempt.close():
                raise Stop("the record of write %s could not be removed: %s" % (attempt.id, attempt.path))
            say("The record of write %s is gone. No vault was touched." % attempt.id)
            return 0, {"outcome": "forgotten", "attempt": attempt.id}
    raise Stop("%s has no write %s waiting in this root" % (args.who, args.forget))


def show_earlier(say, args, plan, progress):
    """The unsettled writes to the same note, or of the same words, as they look now. The
    person sees them before they are asked. They are looked for through servers of their own:
    the log of a write names what its session read. Returns whether there were any with these
    words, and the attempts that a new write of them to this note settles."""
    again, replaced = False, []
    mine, _, progress["unreadable"] = waiting(args)
    for path in progress["unreadable"]:
        say("\nBefore you decide: this record of an earlier write cannot be read, so it may have been this "
            "line: %s" % path)
    for attempt in mine:
        alike = attempt.same_words(plan["category"], plan["text"])
        here = (attempt.facts["vault"], attempt.facts["note"]) == (plan["vault"], plan["note"])
        if not alike and not here:
            attempt.release()
            continue
        if not progress["earlier"]:
            say("\nBefore you decide: what became of an earlier write is not settled.")
        found = reopen(args, attempt)
        progress["earlier"].append(dict(found, same_words=alike))
        show_found(say, found)
        again = again or alike
        if sure(found):         # whatever is answered to the question
            progress["done"].append(attempt)
        elif alike and here and found["looked"] and found["outcome"] != "confirmed":
            replaced.append(attempt)
        else:
            attempt.release()
    return again, replaced


def receipt(args, plan, author, line, answer):
    """What was written, from the second client's reading, and how it differs from what
    the server answered and from what the person confirmed."""
    loc = line["loc"]
    out = {"outcome": "written", "answered": answer is not None, "vault": loc["vault"], "note": loc["note"],
           "line": loc["lines"][0], "line_id": loc["line_id"], "write_id": line.get("write_id"),
           "author": line["author"], "text": line["text"], "read_back": {"as": args.who}}
    differs = []
    if answer is not None:
        told = {"vault": answer.get("vault"), "note": answer.get("note"), "author": answer.get("author"),
                "text": (answer.get("text") or [None])[0], "write_id": answer.get("write_id")}
        differs += ["the %s the server answered with is not the one read back" % k for k, v in told.items() if out[k] != v]
    if (loc["vault"], loc["note"]) != (plan["vault"], plan["note"]):
        differs.append("it is in %s %s, not where you were shown" % (loc["vault"], loc["note"]))
    if line["author"].get("chain") != [args.who] or line["author"].get("id") != author["id"]:
        differs.append("its author is %s (%s), not the one you were shown"
                       % (" > ".join(line["author"].get("chain") or []), line["author"].get("id")))
    if unstamped(line["text"]) != plan["bare"]:
        differs.append("its text is not the line you were shown")
    cited = [plan["evidence"]["source"]] if "source" in plan["evidence"] else []
    if (line.get("category"), line.get("provenance"), line.get("unsourced")) != (
            plan["category"], "stated", plan["evidence"].get("unsourced")):
        differs.append("it does not read as a stated %s with the evidence you were shown" % plan["category"])
    if [dict({"title": s.get("target")}, **({"at": s["at"]} if "at" in s else {})) for s in line.get("sources") or []] != cited:
        differs.append("its sources are not the one you were shown")
    if not all(s.get("resolved") for s in line.get("sources") or []):
        differs.append("its source does not resolve to a note under sources/")
    return dict(out, differs=differs)


def run(args, say, progress):
    who, title = args.who, args.title
    with Session(args.binary, args.root, who, args.timeout) as first:
        me = identify(first, who)
        plan = {"vault": destination(me, who, args.vault), "note": args.note, "category": args.category,
                "text": args.text, "date": args.date or datetime.date.today().isoformat()}
        plan["evidence"] = evidence(first, args.wait, plan["vault"], args)
        note = note_at(first, args.wait, plan["vault"], plan["note"])
        say("Nothing is written until you type yes.")
        # After the note was read: an earlier write that lands from here on changes its checksum.
        before, replaced = show_earlier(say, args, plan, progress)
        again = "You tried to save these words before (above). " if before else ""
        question = again + ("Write this line as well?" if before else "Write this line?")
        while True:
            if note is None and not title:
                raise Stop("the server finds no note %s in %s. Give --title to make it; a note it cannot "
                           "read, such as one over 8 MiB, is not written to" % (plan["note"], plan["vault"]))
            plan["line"] = rendered(me["author"], plan, datetime.date.today().isoformat())
            plan["bare"] = rendered(me["author"], plan)
            show(say, who, me, plan, note, title)
            try:
                if not confirmed(say, question):
                    say("\nCancelled. Nothing was written.")
                    return 1, {"outcome": "cancelled"}
            except KeyboardInterrupt:
                say("\nCancelled. Nothing was written.")
                return 1, {"outcome": "cancelled"}
            answer, lost = None, "no answer to the write"
            same = [(typed(first, args.wait, note, n) or {}).get("write_id")
                    for n, text in enumerate(note["text"] if note else [], 1) if unstamped(text) == plan["bare"]]
            try:
                attempt = progress["attempt"] = pending.start(
                    args.state, args.root, who, plan["category"], plan["text"], plan["bare"], vault=plan["vault"],
                    note=plan["note"], before=note and note["checksum"], author=me["author"]["id"], same=same)
            except OSError as why:
                raise Stop("the record that lets a lost write be looked for cannot be kept in %s (%s). Give "
                           "another folder with --state" % (args.state, why.strerror)) from None
            progress["sent"] = True
            try:
                ok, body = first.call("note_append", **request(plan, note, title))
                if ok and len(body.get("written") or []) != 1:
                    raise NoAnswer("an answer without the one line it wrote")
            except (NoAnswer, KeyboardInterrupt) as why:
                first.stop()        # so that nothing is written after the look below
                say("\nNo answer to the write (%s). Looking at the note with a second client." % (str(why) or "interrupted"))
                break
            if ok:
                answer = body
                # What the answer says otherwise than shown is kept with the write id, at once: a
                # later look compares the line with what was shown, and has no answer to compare.
                author, shown = answer.get("author") or {}, (plan["vault"], plan["note"], [who], me["author"]["id"], plan["bare"])
                told = (answer.get("vault"), answer.get("note"), author.get("chain"), author.get("id"),
                        unstamped((answer.get("text") or [""])[0]))
                try:
                    attempt.add(write_id=answer["write_id"], line_id=answer["written"][0]["line_id"], differs=told != shown)
                except OSError:
                    pass            # without it a later look finds the line and cannot prove whose it is
                break
            if not moved(body["error"], note):
                if body["error"].get("code") not in REFUSALS:
                    first.stop()
                    lost = "the server failed during the write"
                    say("\nThe server failed during the write: %s. Looking at the note with a second client."
                        % (body["error"].get("message") or "it did not say how"))
                    break
                progress["sent"] = False
                raise Stop("you were asked, and the server refused the line: %s" % body["error"].get("message"))
            progress["sent"] = False
            settle(say, attempt)
            progress["attempt"] = None
            was, note = note, note_at(first, args.wait, plan["vault"], plan["note"])
            if (was is None) == (note is None) and (note is None or note["checksum"] == was["checksum"]):
                raise Stop("the server refused the write (%s), but the note reads as it did"
                           % body["error"].get("message"))
            show_change(say, plan["note"], was, note)
            question = again + "Write this line to the note as it is now?"
    if answer is None:
        found = reopen(args, attempt)
        # What was seen, and no more: the server that had the write was stopped, so none is under way.
        if found["unchanged"]:
            progress["done"].append(attempt)
            say("The second client finds the note exactly as you were shown it, with no line added.")
            return 1, {"outcome": "not_written", "reason": "%s, and the note is as it was shown, with no line added" % lost}
        say("\nIt is not known whether the line was written: the write got no answer, and nothing the second "
            "client reads proves it.")
        show_found(say, found)
        say("\nTo look again: %s" % command(args, "--recover"))
        return 3, {"outcome": "unknown", "reason": found["reason"], "answer": None, "recovery": found}
    try:
        line = read_back(args, plan, answer)
    except (Stop, NoAnswer, KeyboardInterrupt) as why:
        say("\nIt is not known whether the line can be read: a second client could not confirm it (%s)."
            % (str(why) or "interrupted"))
        say("The server answered that it wrote line %d of %s in %s, line id %s."
            % (answer["written"][0]["line"], answer.get("note"), answer.get("vault"), answer["written"][0]["line_id"]))
        say("Look again before you write it again: %s" % command(args, "--recover"))
        return 3, {"outcome": "unknown", "reason": str(why) or "interrupted", "answer": answer}
    out = receipt(args, plan, me["author"], line, answer)
    if not out["differs"]:
        progress["done"] += [attempt] + replaced    # what was found of those was shown before this yes
    author = out["author"]
    say("\nWritten, and read back by a second client.")
    say("")
    say("  Author       %s (%s), author id %s, identity %s"
        % (" > ".join(author["chain"]), author["kind"], author["id"], author["identity_trust"]))
    say("  Vault        %s" % out["vault"])
    say("  Note         %s, line %d" % (out["note"], out["line"]))
    say("  Line id      %s" % out["line_id"])
    say("  Write id     %s" % out["write_id"])
    say("  Line         %s" % out["text"])
    say("  Read back    by a new session as %s, by the line id the server answered with" % who)
    for difference in out["differs"]:
        say("  DIFFERENT    %s" % difference)
    return (3 if out["differs"] else 0), out


def arguments(argv):
    p = argparse.ArgumentParser(
        description="Save one decision as yourself: shown first, written only after a typed yes, then read back.",
        epilog="The line is always #stated, by you. Nothing is added to your words.")
    p.add_argument("--root", required=True, help="the Exograph root")
    p.add_argument("--as", dest="who", required=True, metavar="person:<name>", help="who you are, as the root's config names you")
    p.add_argument("--binary", default="exograph", help="the exograph program (default: exograph on PATH)")
    p.add_argument("--vault", help="where the line goes (default: your private vault, person/<name>); "
                                   "a shared vault only if you name it")
    p.add_argument("--note", help="the note's path in the vault, such as decisions/launch.md")
    p.add_argument("--title", help="the title of the note, to make a new one")
    p.add_argument("--category", help="decision (the default), rule, fact, ...")
    proof = p.add_mutually_exclusive_group()
    proof.add_argument("--source", metavar="TITLE", help="a source under sources/ of that vault that says so")
    proof.add_argument("--i-decided", metavar="WHERE", help="it is your own decision or rule, with no source: where you said it")
    p.add_argument("--at", metavar="m<number>", help="the message of the source that says so; it is shown to you")
    p.add_argument("--date", help="when it was said or became true: YYYY-MM-DD, YYYY-MM or YYYY (default: today)")
    p.add_argument("--json", action="store_true", help="print the outcome as one JSON object; what you are shown goes to standard error")
    p.add_argument("--timeout", type=float, default=60, help="seconds to wait for one answer of the server (default: 60)")
    p.add_argument("--wait", type=float, default=10, help="seconds to wait for a new root's index (a source's title is looked up there), and for the line to be read back (default: 10)")
    p.add_argument("--state", metavar="DIR", default=pending.default_folder(),
                   help="where the record of a write that is not confirmed yet is kept (default: %(default)s)")
    later = p.add_mutually_exclusive_group()
    later.add_argument("--recover", action="store_true", help="look again for your writes that were not confirmed; writes nothing")
    later.add_argument("--forget", metavar="ID", help="drop the record of one of them; no vault is touched")
    p.add_argument("text", nargs="*", help="the line, in your words")
    args = p.parse_args(argv)
    args.text = " ".join(args.text).strip()
    # One root for every server of this run, whatever a link in its path points to later.
    args.root = os.path.realpath(args.root)
    for name in ("title", "source", "i_decided"):
        if getattr(args, name) is not None:
            setattr(args, name, getattr(args, name).strip())
    if re.fullmatch(r"person:[a-z0-9][A-Za-z0-9-]*", args.who) and args.who != args.who.lower():
        p.error("--as %s: a name with a capital has a vault no tool call can name (person/<name> is "
                "lowercase there), and this client always names the vault" % args.who)
    if not re.fullmatch(r"person:[a-z0-9][a-z0-9-]*", args.who):
        p.error("--as takes person:<name>: this client writes for a person at the terminal, not for an agent")
    if args.recover or args.forget is not None:
        if args.text or any(getattr(args, name) is not None for name in (
                "vault", "note", "title", "category", "source", "i_decided", "at", "date")):
            p.error("--recover and --forget take no line and nothing about one: they only look")
        return args
    if args.note is None or not args.text:
        p.error("give --note and the line")
    if args.category is None:
        args.category = "decision"
    if args.vault and not re.fullmatch(r"org|(team|person|agent)/[a-z0-9][a-z0-9-]*", args.vault):
        p.error("--vault takes a vault's id: org, team/<name>, person/<name> or agent/<name>")
    parts = args.note.split("/")
    if (not args.note.endswith(".md") or "\\" in args.note or parts[0] == "sources"
            or any(part in ("", ".", "..") or part.startswith((".", "-")) for part in parts)):
        p.error("--note takes a path inside the vault that ends in .md, such as decisions/launch.md, "
                "with no '.', '..' or empty part, and not under sources/")
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", args.category) or args.category == "x":
        p.error("--category takes a lowercase word, such as decision, rule or fact")
    if args.category in REVIEWS:
        p.error("--category %s reviews a line someone wrote, and this client does not say who agrees "
                "with whom. Use note_append itself, or the web UI" % args.category)
    if args.source is None and args.i_decided is None:
        p.error("give --source or --i-decided: a line needs a source that says so, or your word that you decided it")
    if args.i_decided is not None and args.category not in ("decision", "rule"):
        p.error("--i-decided is for a decision or rule of your own; a %s needs a --source" % args.category)
    if args.at and (args.source is None or not re.fullmatch(r"m[0-9]+", args.at)):
        p.error("--at takes m<number>, a message of --source")
    if args.date:
        try:
            if not re.fullmatch(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?", args.date):
                raise ValueError
            datetime.date(*(list(map(int, args.date.split("-"))) + [1, 1])[:3])
        except ValueError:
            p.error("--date takes a real YYYY, YYYY-MM or YYYY-MM-DD")
    if args.i_decided is not None and re.search(r"[()\[\]]", args.i_decided):
        p.error("--i-decided takes where you said it, without brackets")
    for name, value in (("the text", args.text), ("--title", args.title), ("--source", args.source), ("--i-decided", args.i_decided)):
        if value is not None and (not value or "\n" in value or "\r" in value):
            p.error("%s is one line, and not empty" % name)
    return args


def main(argv=None):
    args = arguments(argv)

    # `sent` is true from the moment the write is sent until it is refused. `done` are the writes
    # that this run settles, and `lost` is whether anything of what it said found no reader.
    progress = {"sent": False, "attempt": None, "earlier": [], "unreadable": [], "done": [], "lost": False}

    def put(text, stream, end="\n"):
        """Whether the text was printed. A stream that is closed, or whose reader has gone,
        is not written to again."""
        try:
            if stream is None:
                return False
            # A character the terminal's encoding lacks is shown by its number, not refused.
            encoding = getattr(stream, "encoding", None) or "utf-8"
            print(text.encode(encoding, "backslashreplace").decode(encoding), end=end, file=stream, flush=True)
            return True
        except (OSError, ValueError):
            try:
                nowhere = os.open(os.devnull, os.O_WRONLY)
                os.dup2(nowhere, stream.fileno())
                os.close(nowhere)
            except (OSError, ValueError):
                pass
            return False

    def tell(text, end="\n"):
        # Notes, sources and error messages hold what anyone wrote: nothing in them reaches
        # the terminal as a control or an invisible character.
        text = "".join(c if c.isprintable() or c == "\n" else c.encode("unicode_escape").decode() for c in text)
        shown = put(text, sys.stderr if args.json else sys.stdout, end)
        progress["lost"] = progress["lost"] or not shown
        return shown

    def say(text, end="\n"):
        # What could not be shown cannot be confirmed: before the write is sent, the client
        # stops there. After it, a reader that went away changes nothing.
        if not tell(text, end) and not progress["sent"]:
            raise Stop("what you have to see could not be shown")
    try:
        code, out = (recover(args, say, progress) if args.recover else forget(args, say) if args.forget is not None
                     else run(args, say, progress))
    except (Exception, KeyboardInterrupt) as why:
        progress["done"] = []           # what it settled was not told
        if not isinstance(why, (Stop, NoAnswer, KeyboardInterrupt)):
            why = "this client failed, on an answer out of its contract or an error of its own (%r)" % why
        if progress["sent"]:
            tell("\nStopped after the write was sent (%s). It is not known whether the line was written. "
                 "Look before you try again: %s" % (str(why) or "interrupted", command(args, "--recover")))
            code, out = 3, {"outcome": "unknown", "reason": str(why) or "interrupted"}
        elif isinstance(why, KeyboardInterrupt):
            tell("\nInterrupted. Nothing was written.")
            code, out = 1, {"outcome": "cancelled"}
        elif args.recover or args.forget is not None:
            tell("\nStopped: %s. Nothing was written." % why)
            code, out = 1, {"outcome": "failed", "reason": str(why)}
        else:
            tell("\nNot written: %s. Nothing was written." % why)
            code, out = 1, {"outcome": "not_written", "reason": str(why)}
    if progress["attempt"] and not progress["sent"]:
        settle(tell, progress["attempt"])       # refused, or never sent
    out.update({k: progress[k] for k in ("earlier", "unreadable") if progress[k]})
    told = put(json.dumps(out, indent=1), sys.stdout) if args.json else not progress["lost"]
    # Not before the outcome was told: one that nobody was told of can still be looked for.
    for attempt in progress["done"] if told else []:
        settle(tell, attempt)
    return code


if __name__ == "__main__":
    sys.exit(main())
