#!/usr/bin/env python3
"""A stand-in for the exograph program, for test_capture.py: a server that stops
answering at the write, or answers something else than it did.

It starts the real program (CAPTURE_REAL_BINARY) with its own arguments and passes
every message on, except where CAPTURE_DROP says otherwise. At `note_append`:

    before             it ends without passing the write on
    after              it passes the write on, waits for it to finish, and ends without answering
    after-then-blind   the same, and every later start ends at once (CAPTURE_MARK is the file that says so)
    after-then-gone    the same as after, and the note is removed before it ends
    after-then-kill    it passes the write on, waits for it to finish, and says that the client can be killed
    before-then-kill   the same, without passing the write on
    answered-then-blind   it passes the write on and answers, and every later start ends at once
    answered-then-kill    the same, but the next start says that the client can be killed
    answered-otherwise-then-kill    the same, and the answer names another vault than the server wrote to
    after-second       the same as after, at the second `note_append` of the session
    hang               it passes the write on and then answers nothing
    late               a process it starts passes the write on six seconds later, and it answers nothing
    late-and-gone      the same, and it ends at once
    internal-before    it answers `internal` without passing the write on
    internal-after     it passes the write on and answers `internal`
    no-code-after      it passes the write on and answers with an error that has no code
    other-id           it answers with another line id than the server gave
    other-vault        it answers with another vault than the server wrote to

and at `status`:

    other-author       it answers with another author id than the server's
    counting           for its first second it says that it skips no file, as while it still counts them
    never-counted      it always says so

and at `read`:

    unindexed          no line has a write id, as before the indexer has seen the note

It sends no signal. Where the client is to be killed, it makes the file CAPTURE_STOP and
answers nothing more, and the test kills the client, which is a child of its own. A parent
looked up here could be another process by then: a client that is gone leaves its server to
the init process or to the person's service manager, and with that one all they run ends.
"""
import json
import os
import subprocess
import sys
import time

drop, mark = os.environ.get("CAPTURE_DROP", ""), os.environ.get("CAPTURE_MARK")


def wait_for_the_end():
    """Says that the client can be killed, and waits until it is: its end closes this input."""
    open(os.environ["CAPTURE_STOP"], "w").close()
    while sys.stdin.buffer.read(65536):
        pass


if mark and os.path.exists(mark):
    if drop.endswith("-then-kill"):
        wait_for_the_end()
    sys.exit(1)
real = subprocess.Popen([os.environ["CAPTURE_REAL_BINARY"]] + sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def answer_to(line, message):
    real.stdin.write(line)
    real.stdin.flush()
    answer = json.loads(real.stdout.readline())
    while answer.get("id") != message["id"]:
        answer = json.loads(real.stdout.readline())
    return answer


def with_body(answer, body, error=False):
    answer["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}], "isError": error}
    return answer


writes, cut, begun = 0, False, time.monotonic()
for line in sys.stdin.buffer:
    message = json.loads(line)
    if "id" not in message:
        real.stdin.write(line)
        real.stdin.flush()
        continue
    tool = message["params"].get("name") if message.get("method") == "tools/call" else None
    write = tool == "note_append"
    writes += write
    if write and drop == "after-second":
        write = writes == 2
    if write and drop in ("before", "before-then-kill"):
        cut = True
        break
    if write and drop in ("late", "late-and-gone"):
        # The helper outlives this process unless the whole group is stopped.
        subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(6); sys.stdout.buffer.write(sys.argv[1].encode())",
                          line.decode()], stdout=real.stdin)
        if drop == "late-and-gone":
            os._exit(1)
        time.sleep(3600)
    if write and drop == "internal-before":
        answer = with_body({"jsonrpc": "2.0", "id": message["id"]}, {"error": {"code": "internal", "message": "internal: made up"}}, True)
    else:
        answer = answer_to(line, message)
    if write and drop == "hang":
        time.sleep(3600)
    if write and drop.startswith("after"):
        if drop == "after-then-blind":
            open(mark, "w").close()
        if drop == "after-then-gone":
            args = message["params"]["arguments"]
            os.remove(os.path.join(sys.argv[sys.argv.index("--root") + 1], "vaults", args["vault"], args["note"]))
        cut = True
        break
    body = answer.get("result", {}).get("structuredContent")
    if write and drop.startswith("answered-"):
        open(mark, "w").close()
    if write and drop == "internal-after":
        answer = with_body(answer, {"error": {"code": "internal", "message": "internal: made up"}}, True)
    if write and drop == "no-code-after":
        answer = with_body(answer, {"error": {"message": "made up"}}, True)
    if write and drop == "other-id":
        body["written"][0]["line_id"] = "0" * 12
        answer = with_body(answer, body)
    if write and drop in ("other-vault", "answered-otherwise-then-kill"):
        body["vault"] = "org"
        answer = with_body(answer, body)
    if tool == "status" and drop == "other-author":
        body["author"]["id"] = "0" * 8
        answer = with_body(answer, body)
    if tool == "status" and (drop == "never-counted" or drop == "counting" and time.monotonic() < begun + 1):
        body["vault"]["skipped"] = {"oversize": 0, "unreadable": 0}
        answer = with_body(answer, body)
    if tool == "read" and drop == "unindexed":
        for typed in body.get("lines") or []:
            typed.pop("write_id", None)
        answer = with_body(answer, body)
    sys.stdout.buffer.write(json.dumps(answer).encode() + b"\n")
    sys.stdout.buffer.flush()
real.stdin.close()
real.wait()
if cut and drop.endswith("-then-kill"):
    wait_for_the_end()          # last, so that nothing of this capture runs on
sys.exit(1 if drop else 0)
