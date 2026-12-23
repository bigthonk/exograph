#!/usr/bin/env python3
"""A stand-in for the exograph program, for test_capture.py: a server that stops
answering at the write, or answers something else than it did.

It starts the real program (CAPTURE_REAL_BINARY) with its own arguments and passes
every message on, except where CAPTURE_DROP says otherwise. At `note_append`:

    before             it ends without passing the write on
    after              it passes the write on, waits for it to finish, and ends without answering
    after-then-blind   the same, and every later start ends at once (CAPTURE_MARK is the file that says so)
    after-then-gone    the same as after, and the note is removed before it ends
    after-second       the same as after, at the second `note_append` of the session
    hang               it passes the write on and then answers nothing
    late               a process it starts passes the write on six seconds later, and it answers nothing
    late-and-gone      the same, and it ends at once
    internal-before    it answers `internal` without passing the write on
    internal-after     it passes the write on and answers `internal`
    other-id           it answers with another line id than the server gave
    other-vault        it answers with another vault than the server wrote to

and at `status`:

    other-author       it answers with another author id than the server's
"""
import json
import os
import subprocess
import sys
import time

drop, mark = os.environ.get("CAPTURE_DROP", ""), os.environ.get("CAPTURE_MARK")
if mark and os.path.exists(mark):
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


writes = 0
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
    if write and drop == "before":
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
        break
    body = answer.get("result", {}).get("structuredContent")
    if write and drop == "internal-after":
        answer = with_body(answer, {"error": {"code": "internal", "message": "internal: made up"}}, True)
    if write and drop == "other-id":
        body["written"][0]["line_id"] = "0" * 12
        answer = with_body(answer, body)
    if write and drop == "other-vault":
        body["vault"] = "org"
        answer = with_body(answer, body)
    if tool == "status" and drop == "other-author":
        body["author"]["id"] = "0" * 8
        answer = with_body(answer, body)
    sys.stdout.buffer.write(json.dumps(answer).encode() + b"\n")
    sys.stdout.buffer.flush()
real.stdin.close()
real.wait()
sys.exit(1 if drop else 0)
