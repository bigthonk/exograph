"""One factory worker: a process of its own, with its own `exograph serve` over stdio, that
has one observation to add to a note others are writing to.

Python standard library only, no model. `run.py` starts seven of these and gives each a
barrier. The rule each one follows is `land`:

1. Read the note, then write with the checksum just read as `expected_checksum`.
2. `stale_checksum`: someone else was first and nothing was written. Read the note again
   and write again, with the new checksum.
3. No answer in time, a lost connection or an `internal` error: the write may have landed
   or not, so it is uncertain. It is never sent again on that alone. The server is ended,
   so that nothing is still under way, the note is read again, and the write is repeated
   only when the note does not hold the line.
4. Any other error: the request itself is wrong, and sending it again would not help.

A writer sends its line at most `1 + retries` times. When every writer adds one line, a
stale answer means that one of the others landed since the last read, so `writers - 1`
retries are enough for stale answers alone. Each uncertain write may need one more.
"""

import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp  # noqa: E402

STALLED = 1.0       # seconds a writer waits for the server the evaluation has stopped
MAX_LINES = 2000    # the most `read` serves in one answer (docs/contract/tools-v2.json)


class Uncertain(Exception):
    """A call that was sent and has no usable answer. The text says why."""


class Memory:
    """What a writer sees of the memory: one note, through one server at a time.

    `fault` is what the evaluation does to one write: "reply lost" drops the first answer
    that says a write landed; "stalled" stops the server before the first write reaches
    it, so that the deadline passes with nothing written."""

    def __init__(self, task):
        self.task = task
        self.fault = task.get("fault")
        self.server = None

    def connect(self):
        self.server = mcp.Server(self.task["binary"], self.task["root"], self.task["caller"])
        self.server.handshake(*self.task["client"])

    def end(self):
        """Ends the server and waits until it is gone: no write of it is under way then."""
        if self.server:
            self.server.proc.kill()
            self.server.proc.wait()
            self.server = None

    def call(self, tool, args, seconds):
        """(ok, body), or `Uncertain` with the server ended."""
        late = threading.Event()

        def expire(proc):
            late.set()
            proc.kill()

        if self.server is None:
            self.connect()
        timer = threading.Timer(seconds, expire, [self.server.proc])
        timer.start()
        try:
            ok, body, _ = self.server.call(tool, args)
        except (RuntimeError, OSError, ValueError) as e:
            timer.cancel()
            self.end()
            raise Uncertain("timeout" if late.is_set() else "no answer: %s" % e)
        timer.cancel()
        if late.is_set():       # answered just as the time ran out: the answer stands
            self.end()
        return ok, body

    def look(self):
        """The note as it is now: (checksum, text)."""
        ok, body = self.call("read", {"vault": self.task["vault"], "note": self.task["note"],
                                      "max_lines": MAX_LINES}, self.task["deadline"])
        if not ok or body["truncated"] or body.get("cut"):
            raise RuntimeError("the note could not be read whole: %r" % body)
        return body["loc"]["checksum"], body["text"]

    def append(self, checksum):
        """One `note_append` of the writer's line: (ok, body), or `Uncertain`."""
        seconds = self.task["deadline"]
        if self.fault == "stalled":
            self.fault = None
            os.kill(self.server.proc.pid, signal.SIGSTOP)
            seconds = STALLED
        ok, body = self.call("note_append", {
            "vault": self.task["vault"], "note": self.task["note"], "expected_checksum": checksum,
            "observations": [self.task["observation"]]}, seconds)
        if ok and self.fault == "reply lost":
            self.fault = None
            self.end()
            raise Uncertain("timeout")      # all the writer would see of it
        return ok, body


def attempt(memory, checksum):
    """One try, as it is reported: when, on what, and what came of it."""
    it = {"expected": checksum, "sent": time.monotonic()}
    try:
        ok, body = memory.append(checksum)
        error = {} if ok else body["error"]
        if ok:
            it.update(outcome="landed", checksum=body["checksum"], write_id=body["write_id"],
                      author=body["author"], written=body["written"])
        elif error["code"] == "stale_checksum":
            it.update(outcome="stale", checksum=error["checksum"])
        elif error["code"] == "internal":
            it.update(outcome="uncertain", why="internal: %s" % error["message"])
        else:
            it.update(outcome="refused", why="%s: %s" % (error["code"], error["message"]))
    except Uncertain as e:
        it.update(outcome="uncertain", why=str(e))
    it["answered"] = time.monotonic()
    return it


def holds(text, observation, name):
    """Whether the note holds this writer's line: its words, stamped with its name."""
    start = "- [%s] %s #%s (by:%s@" % (observation["category"], observation["text"],
                                       observation["provenance"], name)
    return any(line.startswith(start) for line in text.split("\n"))


def land(memory, holds_mine, retries, meet, blind=False):
    """Lands one line once. Returns the tries and how it ended: `landed` (the server said
    so), `found` (a reread did, after an uncertain write), `refused` or `gave up`.

    `meet` is the barrier: passed once before the first try, so that all go at once on one
    checksum, and once after it, so that the first round is over before anyone retries.
    `blind` leaves out the look for the line after an uncertain write. It is the mistake
    the evaluation's control makes on purpose."""
    checksum, _ = memory.look()
    meet()
    tries = []
    while True:
        tries.append(attempt(memory, checksum))
        if len(tries) == 1:
            meet()
        if tries[-1]["outcome"] in ("landed", "refused"):
            return tries, tries[-1]["outcome"]
        checksum, text = memory.look()
        if holds_mine(text) and not blind:
            return tries, "found"
        if len(tries) > retries:
            return tries, "gave up"


def main(task, barrier, pipe):
    """The process. Sends its report, or what stopped it, through `pipe`."""
    memory = Memory(task)
    try:
        tries, end = land(memory, lambda text: holds(text, task["observation"], task["name"]),
                          task["retries"], lambda: barrier.wait(task["patience"]), task.get("blind", False))
        report = {"name": task["name"], "tries": tries, "end": end}
    except Exception as e:
        barrier.abort()     # the others stop waiting for this one
        report = {"name": task["name"], "tries": [], "end": "failed", "why": "%s: %s" % (type(e).__name__, e)}
    try:
        if memory.server:
            memory.server.close()
    finally:
        pipe.send(report)
        pipe.close()
