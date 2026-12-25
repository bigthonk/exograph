"""How a worker hands one finding to a hosted Exograph, once, when answers can get lost.

Python standard library only. `Delivery` is the rule that this evaluation tests:

1. Read the whole note. Look for this attempt's marker at the end of a line's words.
2. The line is there, once, with these words and by this identity: done. The marker stands
   on any other line: stop, a person decides.
3. It is not there: write, with the checksum of the very read that did not have it.
4. Whatever comes back that is not the server's own answer to the write (a timeout, a lost
   connection, a status from a proxy, `internal`) says nothing about it. Go to 1.

Step 3 is what makes this safe, and it is the client's part. The server compares checksums
and knows no attempts: it takes the same marker twice when it is given a fresh checksum.

A repeat of step 3 on an unchanged note is the same call again. Only one of the two can land.
Once the note has moved on without the marker, a write that is still on its way can never land.
"""

import os
import random
import re
import sys
import time
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "examples", "hosted-smoke"))
import mcp_http  # noqa: E402
from mcp_http import Failure  # noqa: E402

MARKER = re.compile(r"attempt:[0-9a-f]{16}")
# An observation as the server writes it, up to its stamp (contract 4.2). A text that holds
# the start of a stamp is refused, so the first one is the server's.
LINE = re.compile(r"- \[([^\]]+)\] (.*?) #(stated|inferred|hunch) \(by:")
MAX_LINES = 2000        # the most `read` serves in one answer (docs/contract/tools-v2.json)


@dataclass(frozen=True)
class Policy:
    """How long a worker waits. Everything it does ends within `total` seconds, or at worst one
    more connection attempt later."""
    total: float = 120      # for the whole delivery
    call: float = 40        # for one answer: a write may wait 30 seconds for its turn (7.4)
    writes: int = 10        # calls of `note_append`; a stale answer means somebody else landed
    pause: float = 0.1      # before looking again after no answer; doubles, with jitter
    longest: float = 5


@dataclass(frozen=True)
class Handoff:
    """One finding of one worker. `attempt` stays the same over every retry and restart."""
    vault: str
    note: str
    title: str              # for the first line of a new note
    chain: tuple            # the worker's identity, as its credential gives it
    text: str
    attempt: str
    unsourced: str = "synthetic"        # why the line names no source of the vault
    category: str = "fact"
    date: str = "2026-12-01"

    def __post_init__(self):
        if not MARKER.fullmatch(self.attempt):
            raise ValueError("a marker is `attempt:` and 16 hex digits")

    @property
    def words(self):
        return "%s %s" % (self.text, self.attempt)

    def call(self, version):
        """The arguments of `note_append` on this version of the note; None creates it."""
        return dict(
            {"title": self.title, "type": "log"} if version is None else {"expected_checksum": version},
            vault=self.vault, note=self.note, observations=[{
                "category": self.category, "text": self.words, "provenance": "stated", "date": self.date,
                "unsourced": self.unsourced}])


@dataclass
class Outcome:
    """`state` is one of:

    - `written`: the server answered that the line is in the note.
    - `found`: no answer said so, and a later read shows the line.
    - `not written`: it is not there, and nothing sent can still put it there, by this delivery
      or by an earlier one of the same attempt. Another that runs at the same time is not counted.
    - `unknown`: nothing rules out that it is there, or that a write under way still lands. So it
      is too when the worker may not look: a vault out of reach reads as one without the note.
    - `refused`: the call itself is wrong, and the server will never take it as it is.
    - `conflict`: the note says something else about this attempt. A person decides."""
    state: str
    why: str = ""
    write_id: str = None
    tries: list = field(default_factory=list)
    lost_reads: list = field(default_factory=list)
    seconds: float = 0


class Session(mcp_http.Client):
    """One MCP session that never waits past `until`."""
    until = None

    def within(self, seconds):
        left = seconds if self.until is None else self.until - time.monotonic()
        if left <= 0:
            raise Over("the time is over")
        return min(seconds, left)

    def post(self, message, seconds=None):
        return super().post(message, self.within(seconds or self.seconds))

    def leave(self):
        """Ends the session. A call of it that still runs or waits is done all the same."""
        with self.endpoint.request("DELETE", self.within(self.seconds), self.token, self.session,
                                   version=self.version):
            pass

    def call(self, tool, arguments):
        """(ok, body) as the tool answered. No answer of the tool's own is a `Failure`."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        body = result.get("structuredContent")
        ok = not result.get("isError")
        if not isinstance(body, dict) or not ok and not isinstance(mcp_http.dig(body, "error", "code"), str):
            raise mcp_http.wrong("not_tool_result", "the answer is not one of the tool's")
        return ok, body


class Over(Exception):
    """The time or the tries are used up."""


class Stop(Exception):
    """An answer after which there is nothing more to try."""

    def __init__(self, state, why):
        super().__init__(why)
        self.state = state


def locate(body, handoff):
    """The line of this handoff in the answer of a detailed `read`, or None when no line ends
    its words with the marker. Raises `Stop` for anything between the two."""
    if body["truncated"] or body.get("cut"):
        raise Stop("conflict", "the note is too long to be read whole, so nothing can be said to be missing")
    text, holders = body["text"].split("\n"), []
    for line in body["lines"]:
        parts = LINE.match(text[line["loc"]["lines"][0] - 1])
        if parts and parts[2].split(" ")[-1] == handoff.attempt:
            holders.append((line, parts))
    if not holders:
        return None
    if len(holders) > 1:
        raise Stop("conflict", "%d lines carry this attempt" % len(holders))
    [(line, parts)] = holders
    author = line["author"]
    if tuple(author["chain"]) != tuple(handoff.chain) or author["identity_trust"] != "credential":
        raise Stop("conflict", "the line of this attempt is by %s" % " > ".join(author["chain"]))
    if parts.groups() != (handoff.category, handoff.words, "stated"):
        raise Stop("conflict", "the line of this attempt has other words")
    return line


NONE_OPEN = object()
NOT_SEEN = object()


class Delivery:
    """`connect(until)` opens a session, which is ended at the end: a request that has not come to
    the server by then is answered 404 and can never land. `meet` is called before the first write,
    and `stay` leaves the session open; both are for the evaluation."""

    def __init__(self, connect, handoff, policy=Policy(), meet=lambda: None, stay=False):
        self.connect, self.handoff, self.policy, self.meet = connect, handoff, policy, meet
        self.session, self.stay = None, stay
        self.tries, self.lost_reads = [], []
        self.open = NONE_OPEN       # the version that a write without an answer was sent on
        # An earlier delivery of this attempt may have left a write under way, sent on the version
        # seen first here or on an older one. So this rules it out: a later version without the line.
        self.first = self.last = NOT_SEEN

    def run(self):
        began = time.monotonic()
        self.until = began + self.policy.total
        try:
            outcome = self.settle()
        except Over as e:
            last = (self.lost_reads or [""])[-1]
            outcome = Outcome("not written", "%s%s" % (e, last and "; the last read: " + last))
        except Stop as e:
            outcome = Outcome(e.state, str(e))
        if outcome.state == "not written" and self.first == self.last or \
                self.open is not NONE_OPEN and outcome.state in ("not written", "refused"):
            outcome.state = "unknown"
        if not self.stay:
            self.leave()
        outcome.tries, outcome.lost_reads = self.tries, self.lost_reads
        outcome.seconds = time.monotonic() - began
        return outcome

    def leave(self):
        """Ends the session, if there is time. Else the server does, after five idle minutes."""
        if self.session is not None:
            try:
                self.session.leave()
            except (Failure, Over):
                pass

    def settle(self):
        there, nothing_heard = False, 0
        while True:
            body = self.look()
            line = body and locate(body, self.handoff)
            if line:
                return Outcome("found", write_id=line.get("write_id"))
            if there and not body:      # deleted, or the vault is out of reach since
                raise Stop("unknown", "the note is there or was, and `read` does not find it")
            there = bool(body)
            version = self.last = body["loc"]["checksum"] if body else None
            if self.first in (NOT_SEEN, None):      # None may only mean that the vault was out of reach
                self.first = version
            if self.open is not NONE_OPEN and self.open != version:
                self.open = NONE_OPEN       # the note has moved on: that write can never land
            if len(self.tries) == self.policy.writes:
                raise Over("%d writes, and others were first each time or no answer came" % len(self.tries))
            if not self.tries:
                self.meet()
            outcome, answer = self.write(version)
            if outcome == "written":
                self.open = NONE_OPEN
                return Outcome("written", write_id=answer["write_id"])
            if outcome == "uncertain":
                self.wait(nothing_heard)
                nothing_heard += 1
            there = there or outcome == "stale"     # a note that could not be created exists

    def opened(self):
        """The session. It stays the same after a timeout: its calls run one at a time (7.4), so
        a read in it is answered after a write that reached the server before it."""
        if self.session is None:
            try:
                self.session = self.connect(self.until)
            except Failure as e:
                e.step = "session"
                raise
        return self.session

    def call(self, tool, arguments):
        try:
            return self.opened().call(tool, arguments)
        except Failure as e:
            if e.reason == "session_lost":      # the server was restarted, or closed it
                self.session = None
            # A 429 is one session too many for this credential. That passes.
            if e.kind in ("permission", "configuration") and e.numbers.get("http_status") != 429:
                raise Stop("unknown", "%s: %s" % (e.reason, e.detail))      # nobody may look
            raise

    def look(self):
        """The note, or None when there is none. A read changes nothing and is simply repeated."""
        turn = 0
        while True:
            try:
                ok, body = self.call("read", {"vault": self.handoff.vault, "note": self.handoff.note,
                                              "verbosity": "detailed", "max_lines": MAX_LINES})
                if ok:
                    return body
                code = body["error"]["code"]
                if code == "not_found":
                    if "8 MiB" in body["error"].get("message", ""):     # it is there (3.3)
                        raise Stop("conflict", "the note is too large to be read")
                    return None
                if code not in ("internal", "not_indexed"):
                    raise Stop("unknown", "read: %s: %s" % (code, body["error"].get("message")))
                self.lost_reads.append("read: " + code)
            except Failure as e:
                self.lost_reads.append("%s: %s" % (getattr(e, "step", "read"), e.reason))
            self.wait(turn)
            turn += 1

    def write(self, version):
        """One `note_append`: (what is known of it, the answer)."""
        it = {"expected": version, "sent": time.monotonic(), "outcome": "uncertain"}
        self.tries.append(it)
        try:
            ok, body = self.call("note_append", self.handoff.call(version))
            if ok:
                if isinstance(body.get("write_id"), str) and isinstance(body.get("checksum"), str):
                    it.update(outcome="written", answer=body)
                else:
                    it["why"] = "an answer without its fields"
                return it["outcome"], body
            error = body["error"]
            it["why"] = error["code"]
            if error["code"] in ("stale_checksum", "not_found") or \
                    version is None and (error["code"], error.get("field")) == ("invalid_argument", "title"):
                # Not what this call was made for: changed, gone, or created by someone else.
                it.update(outcome="stale", answer=body)
            elif error["code"] != "internal":
                it.update(outcome="refused", answer=body)
                # `refused` can mean that the vault is out of reach just now, and then nobody may look.
                blind = error["code"] == "refused"
                raise Stop("unknown" if blind else "refused", "%s: %s" % (error["code"], error.get("message")))
            return it["outcome"], body
        except Failure as e:
            it["why"] = e.reason
            return "uncertain", None
        except Over:
            it["outcome"] = "not sent"
            raise
        except Stop:
            it["outcome"] = "refused"
            raise
        finally:
            it["answered"] = time.monotonic()
            if it["outcome"] == "uncertain":
                self.open = version

    def wait(self, turn):
        pause = min(self.policy.longest, self.policy.pause * 2 ** min(turn, 20)) * random.uniform(0.5, 1)
        left = self.until - time.monotonic()
        if left <= pause:
            raise Over("the time is over")
        time.sleep(pause)
