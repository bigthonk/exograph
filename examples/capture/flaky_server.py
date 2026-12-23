#!/usr/bin/env python3
"""A stand-in for the exograph program, for test_capture.py: the server stops answering
at the write.

It starts the real program (CAPTURE_REAL_BINARY) with its own arguments and passes
every message on, except at `note_append`, where CAPTURE_DROP says what happens:

    before             it ends without passing the write on
    after              it passes the write on, waits for it to finish, and ends without answering
    after-then-blind   the same, and every later start ends at once (CAPTURE_MARK is the file that says so)
    hang               it passes the write on and then answers nothing
    other-id           it answers with another line id than the server gave
    other-vault        it answers with another vault than the server wrote to
"""
import json
import os
import subprocess
import sys
import time

drop, mark = os.environ.get("CAPTURE_DROP"), os.environ.get("CAPTURE_MARK")
if mark and os.path.exists(mark):
    sys.exit(1)
real = subprocess.Popen([os.environ["CAPTURE_REAL_BINARY"]] + sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
for line in sys.stdin.buffer:
    message = json.loads(line)
    write = message.get("method") == "tools/call" and message["params"]["name"] == "note_append"
    if write and drop == "before":
        break
    real.stdin.write(line)
    real.stdin.flush()
    if "id" not in message:
        continue
    answer = real.stdout.readline()
    while json.loads(answer).get("id") != message["id"]:
        answer = real.stdout.readline()
    if write and drop == "hang":
        time.sleep(3600)
    if write and drop in ("after", "after-then-blind"):
        if mark:
            open(mark, "w").close()
        break
    if write and drop in ("other-id", "other-vault"):
        answer = json.loads(answer)
        body = answer["result"]["structuredContent"]
        if drop == "other-id":
            body["written"][0]["line_id"] = "0" * 12
        else:
            body["vault"] = "org"
        answer["result"]["content"][0]["text"] = json.dumps(body)
        answer = json.dumps(answer).encode() + b"\n"
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()
real.stdin.close()
real.wait()
sys.exit(1 if drop else 0)
