"""Replay an accepted duplicate-save finding on disposable hosted roots."""

import argparse
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import fcntl
import hashlib
import http.client
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

import investigate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hosted-smoke"))
from local_root import CHAINS, LocalRoot, STOP, VAULT  # noqa: E402
from mcp_http import Client, Exchange, Failure  # noqa: E402

NOTE = {"vault": VAULT, "note": "decisions/berth.md"}
DECISION = "Assign the ferry to berth nine."
WAIT = 15
EXPECTED = {
    "blind": ("duplicate", [1, 2, 2]),
    "lost": ("found", [1, 1, 1]),
    "before": ("saved", [0, 1, 1]),
    "identical": ("found", [2, 2, 2]),
    "ambiguous": ("abstain", [2, 2, 2]),
    "denied": ("abstain", [1, 1, 1]),
}


def require(condition):
    if not condition:
        raise ValueError("unverified fixture")


def evidence(args):
    # Read the same build- and snapshot-bound ledger as investigate read.
    with (args.state / ".lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        view = investigate.cycle(args, None)
    require(view["status"] == "human review")
    last = view["observations"][-1]
    require(last["result"]["outcome"] == "supported" and last["counts"] == [1, 2, 2])
    attempt = last["result"]["attempt_id"]
    require(attempt == f"{view['proposal']}:{len(view['observations'])}")
    return attempt


@contextmanager
def session(endpoint, tokens, label):
    client = Client(label, endpoint, tokens[label], WAIT)
    client.initialize()
    try:
        server = client.tool("status", {})["server"]
        require(server["identity_trust"] == "credential"
                and server["chain"] == CHAINS[label].split(" > "))
        yield client, server
    finally:
        client.close()


def append(text, **fields):
    observation = dict(category="decision", provenance="stated", text=text,
                       unsourced="Synthetic investigation")
    return dict(NOTE, observations=[observation], **fields)


def citation(answer):
    [line] = answer["written"]
    require(all(answer[k] == v for k, v in NOTE.items())
            and line["line_id"] and answer["write_id"])
    return dict(NOTE, line_id=line["line_id"], write_id=answer["write_id"])


def forward(writer, incoming, message, before):
    """Relay exactly the expected POST, or cut it before it reaches the service."""
    require(incoming.readline() == f"POST {writer.endpoint.path} HTTP/1.1\r\n".encode())
    headers = http.client.parse_headers(incoming)
    body = incoming.read(int(headers["Content-Length"]))
    require(json.loads(body) == message)
    if before:
        return None
    del headers["Content-Length"]  # Exchange supplies framing
    with Exchange(writer.endpoint, "POST", headers.items(), body, WAIT) as answer:
        require(answer.status == 200)
        reply = writer.reply(answer)
        require("error" not in reply and not reply["result"].get("isError"))
        result = reply["result"]["structuredContent"]
        require(result["checksum"] != message["params"]["arguments"]["expected_checksum"])
        return citation(result)


def disconnect(writer, request, before):
    """One HTTP POST through a private relay to A's loopback MCP session.

    The downstream socket receives no bytes. Only the fixture sees the upstream
    receipt, and it must validate it before closing the downstream connection.
    """
    writer.last_id += 1
    message = {"jsonrpc": "2.0", "id": writer.last_id, "method": "tools/call",
               "params": {"name": "note_append", "arguments": request}}
    headers = {"Host": writer.endpoint.authority, "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream",
               "Authorization": "Bearer " + writer.token, "Mcp-Session-Id": writer.session,
               "MCP-Protocol-Version": writer.version}
    with (socket.create_server((writer.endpoint.host, 0)) as listener,
          closing(http.client.HTTPConnection(*listener.getsockname(), timeout=WAIT)) as downstream):
        listener.settimeout(WAIT)
        downstream.connect()
        relay, peer = listener.accept()
        with relay, relay.makefile("rb") as incoming:
            require(peer == downstream.sock.getsockname())
            relay.settimeout(WAIT)
            downstream.request("POST", writer.endpoint.path, json.dumps(message), headers)
            receipt = forward(writer, incoming, message, before)
        try:
            downstream.getresponse()
        except http.client.RemoteDisconnected:
            return receipt
        raise ValueError("reply reached sender")


def inspect(client, finding):
    """Only the tiny complete fixture is interpretable. Match every line to its text."""
    body = client.tool("read", dict(NOTE, verbosity="detailed"))
    text, loc = body["text"], body["loc"]
    checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    require(body["truncated"] is False and not any(body.get(k) for k in ("more", "next", "cut"))
            and loc == dict(NOTE, checksum=checksum) and body["vaults"] == [VAULT])
    bullets = [(i, line) for i, line in enumerate(text.splitlines(), 1) if line.startswith("- ")]
    require(bullets and len(bullets) == len(body["lines"]))
    rows = []
    for (number, raw), row in zip(bullets, body["lines"]):
        line_id = hashlib.sha256(raw[2:].encode()).hexdigest()[:12]
        author = row["author"]
        session_id = row["write_id"].partition(".")[0]
        writer = not rows or session_id == rows[0]["write_id"].partition(".")[0]
        chain = CHAINS["A" if writer else "B"].split(" > ")
        require(author["chain"] == chain and author["actor"] == chain[-1])
        actor = author["actor"].removeprefix("agent:")
        expected = DECISION if rows else finding
        require(raw == f"- [decision] {expected} #stated (by:{actor}@{author['id']} {row['written']}) "
                       f"(unsourced - owner fiat, Synthetic investigation) ({row['date']})"
                and not row.get("superseded_by") and author["identity_trust"] == "credential"
                and row["loc"] == dict(loc, lines=[number, number], line_id=line_id)
                and re.fullmatch(r"[0-9a-f]{12}\.[1-9][0-9]*", row["write_id"]))
        rows.append(dict(NOTE, line_id=line_id, write_id=row["write_id"]))
    require(len({row["write_id"] for row in rows}) == len(rows))
    return checksum, rows


def recover(client, prior, blind):
    """B knows the pre-send snapshot, never the relay's receipt or fault mode."""
    try:
        if blind:
            loc = client.tool("read", NOTE)["loc"]
            require(all(loc[k] == v for k, v in NOTE.items()))
            checksum = loc["checksum"]
            action = "duplicate"
        else:
            checksum, rows = inspect(client, prior["finding"])
            old = prior["rows"]
            require(rows[:len(old)] == old)
            new = rows[len(old):]
            if new:
                # Only A writes in this interval. An earlier answer pins its write session.
                prefix, sequence = old[-1]["write_id"].split(".")
                require(len(new) == 1 and checksum != prior["checksum"]
                        and all(row["write_id"].startswith(prefix + ".") for row in old)
                        and new[0]["write_id"] == f"{prefix}.{int(sequence) + 1}")
                return "found", new[0]
            require(checksum == prior["checksum"])
            action = "saved"
        answer = client.tool("note_append", append(DECISION, expected_checksum=checksum))
        return action, citation(answer)
    except (Failure, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return "abstain", None


def stop(root):
    root.process.terminate()
    require(root.process.wait(STOP) == 0)


def rebuild(root):
    stop(root)
    shutil.rmtree(Path(root.root, "index"))
    subprocess.run([root.binary, "sync", "--root", root.root, "--no-fetch"],
                   env=root.env, capture_output=True, check=True, timeout=WAIT)
    return root.serve()


def scenario(binary, case, finding):
    root = LocalRoot(str(binary))
    try:
        endpoint, tokens = root.start()
        with session(endpoint, tokens, "A") as (writer, _):
            seed = writer.tool("note_append", append(finding, title="Berth assignment"))
            if case == "identical":
                writer.tool("note_append", append(DECISION, expected_checksum=seed["checksum"]))
            checksum, old = inspect(writer, finding)
            require(old[0] == citation(seed) and len(old) == (2 if case == "identical" else 1))
            prior = {"finding": finding, "checksum": checksum, "rows": old}
            receipt = disconnect(writer, append(DECISION, expected_checksum=checksum), case == "before")
            if case == "ambiguous":
                current = writer.tool("read", NOTE)["loc"]["checksum"]
                writer.tool("note_append", append(DECISION, expected_checksum=current))

        if case == "denied":
            stop(root)
            config = Path(root.root, "exograph.toml")
            config.write_text(config.read_text().replace(
                '[people.ben]\nteams = ["smoke"]', '[people.ben]\nteams = []'))
            endpoint = root.serve()

        # Only the fixture sees the measurements. Do not give B a handoff out of scope.
        with session(endpoint, tokens, "A") as (observer, _):
            _, initial = inspect(observer, finding)
        with session(endpoint, tokens, "B") as (receiver, scope):
            allowed = VAULT in scope["vaults"] and VAULT in scope["write_vaults"]
            if case == "denied":
                require(VAULT not in scope["vaults"])
            action, ref = recover(receiver, prior, case == "blind") if allowed else ("abstain", None)
        with session(endpoint, tokens, "A") as (observer, _):
            after, recovered = inspect(observer, finding)
        with session(rebuild(root), tokens, "A") as (reader, _):
            rebuilt_checksum, rebuilt = inspect(reader, finding)
            require((rebuilt_checksum, rebuilt) == (after, recovered))

        require(initial[:len(old)] == old)
        if receipt:
            require(initial[len(old)] == receipt)
        else:
            require(initial == old)
        require(recovered == (initial + [ref] if action in ("saved", "duplicate") else initial))
        if action == "found":
            require(ref == receipt and initial == old + [ref])
        if action == "saved":
            require(receipt is None)
        report = {"counts": [len(rows) - 1 for rows in (initial, recovered, rebuilt)],
                  "action": action, "citation": ref}
        if len(old) > 1:
            report["prior"] = old[-1]
        return report
    finally:
        root.remove()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--records", type=Path, default=Path(__file__).with_name("records.json"))
    parser.set_defaults(command="read")
    args = parser.parse_args()
    try:
        attempt = evidence(args)
        finding = f"Investigation {attempt} counted 1, 2, 2. Check before retrying."
        report = {"evidence": attempt}
        for case, expected in EXPECTED.items():
            day = datetime.now(UTC).date()
            row = scenario(args.binary.resolve(), case, finding)
            if case == "identical" and day != datetime.now(UTC).date():
                # The server stamps each line with its UTC day. Repeat on a new root.
                row = scenario(args.binary.resolve(), case, finding)
            require((row["action"], row["counts"]) == expected)
            require((row["citation"] is None) == (row["action"] == "abstain"))
            if case == "identical":
                require(row["prior"]["line_id"] == row["citation"]["line_id"]
                        and row["prior"]["write_id"] != row["citation"]["write_id"])
            report[case] = row
        print(json.dumps(report, indent=2))
    except (Failure, OSError, ValueError, KeyError, TypeError, IndexError,
            AttributeError, subprocess.SubprocessError, http.client.HTTPException):
        parser.exit(1, "Inconclusive. Check the accepted investigation and disposable hosted fixture.\n")


if __name__ == "__main__":
    main()
