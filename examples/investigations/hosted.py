"""Replay an accepted duplicate-save finding on disposable hosted roots.

After 'investigate accept' in the README's Try it workflow, add --intervening
to the hosted command with the same build (repeat --records FILE if used):

  python3 -B examples/investigations/hosted.py --state "$work/state" \\
      --binary "$EXOGRAPH_BIN" --intervening

The default runs the README's six controls. With --intervening, six more
insert independent writes between disconnect and B's recovery read:

  busy         A's decision landed, then two other sessions appended other decisions.
  advanced     A's request never arrived, but the note changed.
  copied       Only another writer saved the same text.
  same_author  Only another session of A saved the same text.
  also_copied  A's decision landed and another writer copied it.
  twin         A's decision landed and a separate session of A copied it.

The action 'found' cites A only when the first new line is the sole new
match and has A's next write ID in the sending session. Later unrelated
appends are fine. The 'before' control leaves the note unchanged, so B
can save once with the original checksum. The action 'abstain' requires
review, even with zero copies. Only the deliberately unsafe 'blind'
control retries on a fresh checksum.

Counts include only physical copies of the berth decision before recovery,
after it and after rebuilding the index. Neither the finding nor unrelated
appends count. A missing measurement fails the run. B needs team access
and gets no receipts or counts from the fixture. The 'intervening' entries
identify independent sessions by write ID and label the writer's identity
as A or B. This assumes a complete, append-only synthetic note, a dedicated
sending session and ordered loopback requests. It cannot establish delivery
for arbitrary edits or overlapping requests.
"""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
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
CRANE = "Inspect the crane."
INTERVENING = {
    "busy": [("B", CRANE), ("A", "Close the east gate.")],
    "advanced": [("B", CRANE)],
    "copied": [("B", DECISION)],
    "same_author": [("A", DECISION)],
    "also_copied": [("B", DECISION)],
    "twin": [("A", DECISION)],
}
WAIT = 15
EXPECTED = {
    "blind": ("duplicate", [1, 2, 2]),
    "lost": ("found", [1, 1, 1]),
    "before": ("saved", [0, 1, 1]),
    "identical": ("found", [2, 2, 2]),
    "ambiguous": ("abstain", [2, 2, 2]),
    "denied": ("abstain", [1, 1, 1]),
    "busy": ("found", [1, 1, 1]),
    "advanced": ("abstain", [0, 0, 0]),
    "copied": ("abstain", [1, 1, 1]),
    "same_author": ("abstain", [1, 1, 1]),
    "also_copied": ("abstain", [2, 2, 2]),
    "twin": ("abstain", [2, 2, 2]),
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


@dataclass(frozen=True)
class Row:
    text: str
    writer: str
    ref: dict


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
    writers = {}
    for (number, raw), row in zip(bullets, body["lines"]):
        line_id = hashlib.sha256(raw[2:].encode()).hexdigest()[:12]
        author = row["author"]
        [writer] = [label for label, chain in CHAINS.items() if author["chain"] == chain.split(" > ")]
        require(author["actor"] == author["chain"][-1])
        actor = author["actor"].removeprefix("agent:")
        prefix = "- [decision] "
        suffix = (f" #stated (by:{actor}@{author['id']} {row['written']}) "
                  f"(unsourced - owner fiat, Synthetic investigation) ({row['date']})")
        value = raw.removeprefix(prefix).removesuffix(suffix)
        require(value and raw == prefix + value + suffix
                and row["category"] == "decision" and row["provenance"] == "stated"
                and row["unsourced"] == "Synthetic investigation"
                and not row.get("superseded_by") and author["identity_trust"] == "credential"
                and row["loc"] == dict(loc, lines=[number, number], line_id=line_id)
                and re.fullmatch(r"[0-9a-f]{12}\.[1-9][0-9]*", row["write_id"]))
        require(writers.setdefault(row["write_id"].split(".")[0], writer) == writer)
        rows.append(Row(value, writer, dict(NOTE, line_id=line_id, write_id=row["write_id"])))
    require(rows[0].writer == "A" and rows[0].text == finding)
    require(len({row.ref["write_id"] for row in rows}) == len(rows))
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
            current, rows = inspect(client, prior["finding"])
            checksum = prior["checksum"]
            old = prior["rows"]
            require(rows[:len(old)] == old)
            new = rows[len(old):]
            if new:
                # A's original checksum could only admit the first new append.
                # A different session can have the same author and line ID.
                [match] = [row for row in new if row.text == DECISION]
                prefix, sequence = old[-1].ref["write_id"].split(".")
                require(match == new[0] and current != checksum
                        and all(row.writer == "A" and row.ref["write_id"].startswith(prefix + ".")
                                for row in old)
                        and match.writer == "A"
                        and match.ref["write_id"] == f"{prefix}.{int(sequence) + 1}")
                return "found", match.ref
            require(current == checksum)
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


def intervene(root, endpoint, case):
    """After the relay closes, finish each independent append before B reads."""
    rows = []
    for label, text in INTERVENING.get(case, ()):
        tokens = {label: root.issue(CHAINS[label])}
        with session(endpoint, tokens, label) as (peer, _):
            current = peer.tool("read", NOTE)["loc"]["checksum"]
            answer = peer.tool("note_append", append(text, expected_checksum=current))
            rows.append(Row(text, label, citation(answer)))
    return rows


def observe(root, endpoint, tokens, finding):
    """The fixture alone can compare the authorized read with the file."""
    with session(endpoint, tokens, "A") as (observer, _):
        checksum, rows = inspect(observer, finding)
    physical = Path(root.root, "vaults", VAULT, NOTE["note"]).read_bytes()
    require(checksum == "sha256:" + hashlib.sha256(physical).hexdigest())
    return checksum, rows


def scenario(binary, case, finding):
    root = LocalRoot(str(binary))
    try:
        endpoint, tokens = root.start()
        with session(endpoint, tokens, "A") as (writer, _):
            seed = writer.tool("note_append", append(finding, title="Berth assignment"))
            expected = [Row(finding, "A", citation(seed))]
            if case == "identical":
                earlier = writer.tool("note_append", append(DECISION, expected_checksum=seed["checksum"]))
                expected.append(Row(DECISION, "A", citation(earlier)))
            checksum, old = inspect(writer, finding)
            require(old == expected)
            prior = {"finding": finding, "checksum": checksum, "rows": old}
            before = case in ("before", "advanced", "copied", "same_author")
            receipt = disconnect(writer, append(DECISION, expected_checksum=checksum), before)
            if receipt:
                expected.append(Row(DECISION, "A", receipt))
            if case == "ambiguous":
                current = writer.tool("read", NOTE)["loc"]["checksum"]
                extra = writer.tool("note_append", append(DECISION, expected_checksum=current))
                expected.append(Row(DECISION, "A", citation(extra)))

        peers = intervene(root, endpoint, case)
        expected.extend(peers)
        if case == "denied":
            stop(root)
            config = Path(root.root, "exograph.toml")
            config.write_text(config.read_text().replace(
                '[people.ben]\nteams = ["smoke"]', '[people.ben]\nteams = []'))
            endpoint = root.serve()

        # Only the fixture sees the measurements. Do not give B a handoff out of scope.
        _, initial = observe(root, endpoint, tokens, finding)
        require(initial == expected)
        with session(endpoint, tokens, "B") as (receiver, scope):
            allowed = VAULT in scope["vaults"] and VAULT in scope["write_vaults"]
            if case == "denied":
                require(VAULT not in scope["vaults"])
            else:
                require(allowed)
            action, ref = recover(receiver, prior, case == "blind") if allowed else ("abstain", None)
        after, recovered = observe(root, endpoint, tokens, finding)
        rebuilt_checksum, rebuilt = observe(root, rebuild(root), tokens, finding)
        require((rebuilt_checksum, rebuilt) == (after, recovered))

        if action in ("saved", "duplicate"):
            expected.append(Row(DECISION, "B", ref))
        require(recovered == expected)
        if action == "found":
            require(ref == receipt)
        if action == "saved":
            require(receipt is None)
        report = {"counts": [sum(row.text == DECISION for row in rows[1:])
                             for rows in (initial, recovered, rebuilt)],
                  "action": action, "citation": ref}
        if len(old) > 1:
            report["prior"] = old[-1].ref
        if peers:
            report["intervening"] = [dict(row.ref, writer=row.writer) for row in peers]
        return report
    finally:
        root.remove()


def main():
    outcomes = ["Case           Action      Copies (before, after, rebuilt)"]
    for case, (action, counts) in EXPECTED.items():
        option = "  --intervening" if case in INTERVENING else ""
        outcomes.append(f"{case:14} {action:11} {counts}{option}")
    parser = argparse.ArgumentParser(description=__doc__, epilog="\n".join(outcomes),
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--records", type=Path, default=Path(__file__).with_name("records.json"))
    parser.add_argument("--intervening", action="store_true",
                        help="also run the independent-writer cases (busy through twin)")
    parser.set_defaults(command="read")
    args = parser.parse_args()
    try:
        attempt = evidence(args)
        finding = f"Investigation {attempt} counted 1, 2, 2. Check before retrying."
        report = {"evidence": attempt}
        for case, expected in EXPECTED.items():
            if case in INTERVENING and not args.intervening:
                continue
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
