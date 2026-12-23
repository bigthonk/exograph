"""One factory worker: a process of its own, with its own `exograph serve` over stdio, that
has one observation to add to a note others are writing to.

Python standard library only, no model. `run.py` starts seven of these and keeps a
barrier for them. The rule each one follows is `land`:

1. Read the note, then write with the checksum just read as `expected_checksum`.
2. `stale_checksum`: someone else was first and nothing was written. Read the note again
   and write again, with the new checksum.
3. No answer in time, a lost connection, an answer without its fields or an `internal`
   error: the write may have landed or not, so it is uncertain. It is never sent again on
   that alone. The server is ended, so that nothing is still under way, the note is read
   again, and the write is repeated only when the note does not hold the line.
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
READS = 3           # times a read is made before the writer gives up
MAX_LINES = 2000    # the most `read` serves in one answer (docs/contract/tools-v2.json)


class Uncertain(Exception):
    """A call that was sent and has no usable answer. The text says why."""


class Memory:
    """One client of the memory, through one server at a time, that never waits without end.

    `fault` is what the evaluation does to one write: "reply lost" drops the first answer
    that says a write landed; "stalled" stops the server before the first write reaches
    it, so that the deadline passes with nothing written."""

    def __init__(self, task):
        self.task = task        # binary, root, caller, client, deadline; for a writer, also its note
        self.fault = task.get("fault")
        self.server = None
        self.lost_reads = []    # why each read that had no answer had none

    def end(self):
        """Ends the server and waits until it is gone: no write of it is under way then."""
        if self.server:
            self.server.proc.kill()
            self.server.proc.communicate()      # closes the pipes, and waits
            self.server = None

    def close(self):
        """Lets the server end by itself, as a client that is done does."""
        if self.server:
            self.server.close()
            self.server = None

    def call(self, tool, args, seconds=None):
        """(ok, body), or `Uncertain` with the server ended. Starts a server if there is
        none; the time for that counts."""
        late = threading.Event()

        def expire(proc):
            late.set()
            proc.kill()

        new = self.server is None
        if new:
            self.server = mcp.Server(self.task["binary"], self.task["root"], self.task["caller"])
        timer = threading.Timer(seconds or self.task["deadline"], expire, [self.server.proc])
        timer.start()
        try:
            if new:
                self.server.handshake(*self.task["client"])
            ok, body, _ = self.server.call(tool, args)
        except Exception as e:      # whatever is wrong with the answer, there is no usable one
            self.end()
            raise Uncertain("timeout" if late.is_set() else "no answer: %s: %s" % (type(e).__name__, e))
        finally:
            timer.cancel()
        if late.is_set():       # answered just as the time ran out: the answer stands
            self.end()
        return ok, body

    def look(self):
        """The note as it is now: (checksum, text). A read changes nothing, so one without an
        answer is simply made again, up to `READS` times in all."""
        for n in range(1, READS + 1):
            try:
                ok, body = self.call("read", {"vault": self.task["vault"], "note": self.task["note"],
                                              "max_lines": MAX_LINES})
                if self.server is None:     # the time ran out all the same, and took the server
                    raise Uncertain("timeout")
                break
            except Uncertain as e:
                self.lost_reads.append(str(e))
                if n == READS:
                    raise
        if not ok or body["truncated"] or body.get("cut"):
            raise RuntimeError("the note could not be read whole: %r" % body)
        return body["loc"]["checksum"], body["text"]

    def append(self, checksum):
        """One `note_append` of the writer's line: (ok, body), or `Uncertain`."""
        seconds = None
        if self.fault == "stalled":
            self.fault = None
            os.kill(self.server.proc.pid, signal.SIGSTOP)
            seconds = STALLED
        ok, body = self.call("note_append", {
            "vault": self.task["vault"], "note": self.task["note"], "expected_checksum": checksum,
            "observations": [self.task["observation"]]}, seconds)
        if ok and self.fault == "reply lost":
            self.fault = None
            raise Uncertain("the evaluation dropped the answer")
        return ok, body


def attempt(memory, checksum):
    """One try, as it is reported: when, on what, and what came of it. After an uncertain
    one the server is gone, so nothing is still under way when the writer looks."""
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
    except (KeyError, TypeError) as e:
        it.update(outcome="uncertain", why="an answer without its fields: %s: %s" % (type(e).__name__, e))
    if it["outcome"] == "uncertain":
        memory.end()
    it["answered"] = time.monotonic()
    return it


def holds(text, observation, name):
    """Whether the note holds this writer's line: its words, stamped with its name."""
    start = "- [%s] %s #%s (by:%s@" % (observation["category"], observation["text"],
                                       observation["provenance"], name)
    return any(line.startswith(start) for line in text.split("\n"))


def land(memory, holds_mine, retries, meet, tries, blind=False):
    """Lands one line once. Adds each try to `tries` and returns how it ended: `landed` (the server said
    so), `found` (a reread did; `checks.py` accepts that only after an uncertain write),
    `refused` or `gave up`.

    `meet` is the barrier: passed once before the first try, so that all go at once on one
    checksum, and once after it, so that the first round is over before anyone retries.
    `blind` reads the note again for its checksum, but does not look whether the line is
    there. It is the mistake the evaluation's control makes on purpose."""
    checksum, _ = memory.look()
    meet()
    while True:
        tries.append(attempt(memory, checksum))
        if len(tries) == 1:
            meet()
        if tries[-1]["outcome"] in ("landed", "refused"):
            return tries[-1]["outcome"]
        checksum, text = memory.look()
        if holds_mine(text) and not blind:
            return "found"
        if len(tries) > retries:
            return "gave up"


def meet(pipe, patience):
    """The barrier: says that this writer is there, and waits for the word to go on. `run.py`
    keeps it, over the pipe each writer has of its own, so that a writer that dies while it
    waits leaves no shared lock behind."""
    pipe.send("ready")
    if not pipe.poll(patience) or pipe.recv() != "go":
        raise RuntimeError("the others did not all come to the barrier")


def main(task, pipe):
    """The process. Sends its report through `pipe`, with every try made, whatever stopped it."""
    os.setpgrp()        # so that `run.py` can end this process and its server together
    memory = Memory(task)
    report = {"name": task["name"], "tries": [], "lost_reads": memory.lost_reads}
    try:
        report["end"] = land(memory, lambda text: holds(text, task["observation"], task["name"]), task["retries"],
                             lambda: meet(pipe, task["patience"]), report["tries"], task.get("blind", False))
        memory.close()
    except Exception as e:
        memory.end()
        report.update(end="failed", why="%s: %s" % (type(e).__name__, e))
    pipe.send(report)
    pipe.close()
