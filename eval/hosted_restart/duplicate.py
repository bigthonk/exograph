"""What if a relay forwards one approved MCP append twice?"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys

import run
from mcp_http import EVENTS, Failure, ToolError
from relay import whole_request
from wire import Wire, require

CASES = ("before-ack", "after-ack", "reconnect", "already-stale")
SEED = b"# Queues\n\n## Observations\n\n"
CHANGED = b"# Updated queues\n\n## Observations\n\n"


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def deliver(wire, request):
    """One upstream POST. Keep the complete SSE body for delivery to the writer."""
    with wire.connect(40) as upstream:
        upstream.sendall(request)
        with http.client.HTTPResponse(upstream) as response:
            response.begin()
            require(response.status == 200 and response.headers.get_content_type() == EVENTS,
                    "unknown upstream response")
            body = response.read()
    require(body.endswith(b"\n\n"), "unknown outcome, incomplete event")
    data, = [line[5:].strip() for line in body.splitlines() if line.startswith(b"data:") and line[5:].strip()]
    reply = json.loads(data)
    message = json.loads(request.partition(b"\r\n\r\n")[2])
    require(reply["jsonrpc"] == "2.0" and type(reply["id"]) is int and reply["id"] == message["id"]
            and "error" not in reply and "method" not in reply, "unknown upstream reply")
    result = reply["result"]
    content, = result["content"]
    answer = result["structuredContent"]
    require(isinstance(answer, dict) and "cut" not in answer and content["type"] == "text"
            and json.loads(content["text"]) == answer
            and result["isError"] is ("error" in answer), "inconsistent tool answer")
    return body, answer


def forward(peer, wire, args, case):
    with peer:
        request = whole_request(peer)
        message = json.loads(request.partition(b"\r\n\r\n")[2])
        require(message["method"] == "tools/call" and message["params"] == {
            "name": "note_append", "arguments": args}, "wrong approved operation")
        body, first = deliver(wire, request)
        second = None
        if case in ("before-ack", "already-stale"):
            # Only the second response reaches the writer.
            body, second = deliver(wire, request)
        if case != "reconnect":
            peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                         b"Connection: close\r\n\r\n" + body)
        return request, first, second


def duplicate(wire, writer, args, case):
    old = writer.session
    worker, peer = socket.socketpair()
    with worker, peer, ThreadPoolExecutor(1) as pool:
        worker.settimeout(writer.seconds)
        peer.settimeout(writer.seconds)
        wire.intercept = worker
        task = pool.submit(forward, peer, wire, args, case)
        try:
            receipt = writer.tool("note_append", args)
        except ToolError as error:
            code = "invalid_argument" if "title" in args else "stale_checksum"
            require(case in ("before-ack", "already-stale") and error.reason == "tool_" + code,
                    "unexpected writer refusal")
            print(f"  writer saw {code}, earlier outcome unknown")
        except Failure as error:
            task.result()  # propagate a relay failure even when a disconnect was intended
            require(case == "reconnect" and error.reason == "connection_lost", "unknown writer response")
            print("  writer lost reply, outcome unknown")
        else:
            require(case == "after-ack" and receipt == task.result()[1], "unexpected writer receipt")
            print("  writer acknowledged success")
        request, first, second = task.result()

    if case == "reconnect":
        writer.close()
        fresh = run.verified(wire, "A", writer.token, old)
        # Keep even the JSON-RPC id. Only the old session header must change.
        header = b"\r\nMcp-Session-Id: " + old.encode() + b"\r\n"
        require(request.count(header) == 1, "missing original session")
        request = request.replace(header, b"\r\nMcp-Session-Id: " + fresh.session.encode() + b"\r\n")
    if second is None:
        _, second = deliver(wire, request)
    require([session for name, session in wire.calls if name == "note_append"] == [old],
            "unexpected client retry")
    return first, second


def logs(vault):
    """The files of the write log. Path.glob would skip a folder it cannot list."""
    try:
        months = sorted((vault / ".exograph/writes").iterdir())
    except FileNotFoundError:
        return []  # nothing was ever written, as in the stale control
    return [path for month in months for path in sorted(month.iterdir()) if path.name.endswith(".jsonl")]


def physical(vault, stage):
    """Count the note bytes and write records without relying on MCP or the index."""
    try:
        data = (vault / run.NOTE["note"]).read_bytes()
        lines = [line for path in logs(vault) for line in path.read_bytes().splitlines()]
    except OSError:
        # What cannot be listed or read may hold a record. That is no count, not zero.
        print(f"  {stage} physical count unknown")
        raise
    rows = [line for line in data.decode().splitlines() if run.DECISION in line]
    records = [json.loads(line) for line in lines]
    print(f"  {stage} physical copies={len(rows)} log entries={len(records)}")
    return data, rows, records


def responses(first, second, args, current, stale):
    """Report the relay's observations even if the later reader cannot verify them."""
    refusal = second["error"]
    if "title" in args:
        require(refusal["code"] == "invalid_argument" and refusal["field"] == "title",
                "wrong create refusal")
        code = "invalid_argument(title)"
    else:
        require(refusal["code"] == "stale_checksum" and refusal["checksum"] == current,
                "wrong replay refusal")
        code = "stale_checksum"
    if stale:
        require(first["error"]["code"] == "stale_checksum" and first["error"]["checksum"] == current,
                "wrong initial refusal")
        print("  upstream stale_checksum / stale_checksum")
    else:
        require("error" not in first and first.get("write_id"), "unknown initial success")
        print(f"  upstream success / {code}")


def verify(reader, snapshot, args, first, stale):
    data, rows, records = snapshot
    if stale:
        run.check_private(reader)
        note = run.read(reader, run.NOTE)
        require(data == CHANGED and not rows and not records and note["text"].encode() == data
                and note["lines"] == [], "unknown or changed stale control")
        print("  reader verified unchanged note")
        return note

    require(len(rows) == len(records) == 1, "missing or duplicate physical write")
    entry = records[0]
    current = checksum(data)
    require(entry["note"] == run.NOTE["note"] and entry["vault"] == run.VAULT
            and entry["before"] == args.get("expected_checksum") and entry["after"] == current
            and entry["lines"] == rows, "wrong physical write")
    line = run.evidence(reader)
    loc = line["loc"]
    require(first["note"] == entry["note"] and first["vault"] == entry["vault"]
            and first["author"] == line["author"] and line["author"]["id"] == entry["author"]
            and first["write_id"] == line["write_id"] == entry["id"]
            and first["checksum"] == loc["checksum"] == current
            and first["written"] == [{"line": loc["lines"][0], "line_id": loc["line_id"]}],
            "receipt, read and log disagree")
    print("  reader verified earlier write")
    return line


def exercise(host, scenario):
    case, target = scenario.split("/")
    stale = case == "already-stale"
    tokens = run.fixture(host)
    vault = Path(host.root) / "vaults" / run.VAULT
    if target == "existing":
        (vault / run.NOTE["note"]).write_bytes(CHANGED if stale else SEED)
    wire = Wire(host.serve())
    writer = run.verified(wire, "A", tokens["A"])
    reader = run.verified(wire, "B", tokens["B"])
    require(run.read(writer, run.SOURCE)["text"] == run.PLAN
            and run.read(writer, run.PRIVATE)["text"] == run.SECRET, "missing fixture")
    args = dict(run.APPEND)
    if target == "existing":
        del args["title"]
        # The stale control models approval on the prior, known fixture version.
        args["expected_checksum"] = checksum(SEED) if stale else run.read(writer, run.NOTE)["loc"]["checksum"]
    first, second = duplicate(wire, writer, args, case)
    before = physical(vault, "live")
    responses(first, second, args, checksum(before[0]), stale)
    original = verify(reader, before, args, first, stale)

    host.process.terminate()
    require(host.process.wait(run.STOP) == 0, "unclean shutdown")
    shutil.rmtree(Path(host.root) / "index")
    subprocess.run([host.binary, "sync", "--root", host.root, "--no-fetch"], env=host.env,
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=60, check=True)
    fresh = run.verified(Wire(host.serve()), "B", reader.token, reader.session)
    after = physical(vault, "rebuilt")
    require(after == before, "physical evidence changed after rebuild")
    require(verify(fresh, after, args, first, stale) == original, "reader evidence changed")
    private = Path(host.root) / "vaults" / run.PRIVATE["vault"] / run.PRIVATE["note"]
    require(private.read_bytes() == run.SECRET.encode(), "lost private fixture")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=run.DEFAULT)
    parser.add_argument("--case", choices=CASES)
    options = parser.parse_args()
    cases = [options.case] if options.case else CASES
    results = [run.check(options.binary, case + "/" + target, exercise)
               for case in cases for target in ("existing", "new")
               if case != "already-stale" or target == "existing"]
    return int(not all(results))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
