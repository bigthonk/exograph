"""Can a returning reader verify the same cited decision after losing a hosted session?"""

import argparse
from copy import copy
import hashlib
import http.client
from pathlib import Path
import select
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "rattle/rust/target/debug/exograph"
sys.path.insert(0, str(ROOT / "examples/hosted-smoke"))
sys.path.insert(0, str(ROOT / "eval/hosted_writers"))
from local_root import CHAINS, CONFIG, STOP, VAULT, LocalRoot  # noqa: E402
from mcp_http import Client, Failure, ToolError, is_service_refusal, until  # noqa: E402
from smoke import PING  # noqa: E402
from wire import Mismatch, Wire, prime, require  # noqa: E402

CASES = ("orderly", "interrupted-read", "incomplete-stream")
NOTE = {"vault": VAULT, "note": "queues.md"}
SOURCE = {"vault": VAULT, "note": "sources/plan.md"}
PLAN = "# Plan\n\nm1 Ada: use the blue queue for the sandpiper export.\n"
PRIVATE = {"vault": "person/ada", "note": "sources/private.md"}
SECRET = "# Private\n\nm1 Ada: keep the amber draft here.\n"
DECISION = "Use the blue queue for the sandpiper export."
APPEND = dict(NOTE, title="Queues", observations=[{
    "category": "decision", "text": DECISION, "provenance": "stated",
    "sources": [{"title": SOURCE["note"], "at": "m1"}]}])


def fixture(host):
    root = Path(host.root)
    root.mkdir(mode=0o700)
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    for loc, text in ((SOURCE, PLAN), (PRIVATE, SECRET)):
        path = root / "vaults" / loc["vault"] / loc["note"]
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    return {label: host.issue(chain) for label, chain in CHAINS.items()}


def verified(wire, label, token, old=None):
    client = Client(label, wire, token, 60)
    start = len(wire.calls)
    client.initialize()
    require(client.session and client.session != old, "reused session")
    server = client.tool("status", {})["server"]
    require(wire.calls[start:] == [("initialize", None), ("notifications/initialized", client.session),
                                   ("status", client.session)], "missing fresh handshake")
    require(server["chain"] == CHAINS[label].split(" > ") and server["identity_trust"] == "credential",
            "wrong credential identity")
    require(VAULT in server["vaults"], "shared vault unavailable")
    if label == "A":
        require(VAULT in server["write_vaults"], "writer cannot append")
    else:
        require(PRIVATE["vault"] not in server["vaults"], "private vault exposed")
    return client


def read(client, target):
    answer = client.tool("read", dict(target, verbosity="detailed"))
    loc = answer["loc"]
    require(answer["truncated"] is False and "next" not in answer and "cut" not in answer
            and "cut" not in loc, "incomplete read")
    if "lines" in loc:
        require(loc["lines"] == [1, len(answer["text"].splitlines())], "incomplete read span")
    checksum = "sha256:" + hashlib.sha256(answer["text"].encode()).hexdigest()
    require(all(loc[k] == v for k, v in dict(target, checksum=checksum).items()),
            "read location or checksum changed")
    return answer


def check_private(reader):
    try:
        read(reader, PRIVATE)
    except ToolError as error:
        require(error.reason == "tool_not_found", "unexpected private read result")
    else:
        raise Mismatch("private source exposed")


def evidence(reader):
    check_private(reader)

    def find():
        answer = reader.tool("search", {"query": "sandpiper", "scope": ["notes"], "path": NOTE["note"]})
        require(answer["more"] is False and not any(answer.get(key) for key in
                ("cut", "partial", "skipped")), "incomplete search")
        if answer["hits"] == [] and answer.get("unindexed") == {"notes": True}:
            return None
        require(not answer.get("unindexed"), "incomplete search")
        return answer["hits"] or None

    hits, _ = until(30, find)
    require(hits and len(hits) == 1, "unknown or ambiguous decision")
    note = read(reader, NOTE)
    require(len(note["lines"]) == 1, "unknown or duplicate decision")
    line = note["lines"][0]
    require(line.get("write_id") and line["category"] == "decision" and line["provenance"] == "stated",
            "incomplete decision")
    author = line["author"]
    chain = CHAINS["A"].split(" > ")
    require(author.get("id") and author["chain"] == chain and author["identity_trust"] == "credential"
            and author["actor"] == hits[0]["by"]["actor"] == chain[-1], "wrong author")
    require(line["sources"] == [{"target": SOURCE["note"], "at": "m1", "resolved": True}]
            and read(reader, SOURCE)["text"] == PLAN, "changed citation")
    loc = line["loc"]
    require(loc == hits[0]["loc"] and all(loc[k] == note["loc"][k] for k in ("vault", "note", "checksum")),
            "search and read disagree")
    first, last = loc["lines"]
    require(1 <= first == last, "invalid decision location")
    text = note["text"].splitlines()[first - 1]
    require(text.startswith("- [decision] " + DECISION + " #stated ")
            and hashlib.sha256(text[2:].rstrip().encode()).hexdigest()[:12] == loc["line_id"],
            "wrong decision or reference")
    return line


def refused(writer, wire):
    with wire.post(PING, 10, writer.token, writer.session, version=writer.version) as answer:
        require(is_service_refusal(answer), "revoked session not refused")
    try:
        Client("A", wire, writer.token, 10).initialize()
    except Failure as error:
        require(error.reason == "token_refused", "revoked credential did not get 401")
    else:
        raise Mismatch("revoked credential opened a session")


def exercise(host, case):
    tokens = fixture(host)
    before = Wire(host.serve())
    writer = verified(before, "A", tokens["A"])
    reader = verified(before, "B", tokens["B"])
    print("  initial status verified")
    require(read(writer, PRIVATE)["text"] == SECRET and read(writer, SOURCE)["text"] == PLAN,
            "missing source fixture")
    # The GET spans several requests, index lag and shutdown. Give only this
    # exchange a longer deadline, leaving the reader's tool timeouts intact.
    listener = copy(reader)
    listener.seconds = 180
    with listener.listen() as stream:
        pending = prime(stream)
        receipt = None
        if case == "incomplete-stream":
            before.interrupt(writer, "note_append", APPEND)
            print("  append unknown, read back without retry")
        else:
            receipt = writer.tool("note_append", APPEND)
        original = evidence(reader)
        if receipt is not None:
            require(receipt["author"] == original["author"] and receipt["write_id"] == original["write_id"]
                    and receipt["checksum"] == original["loc"]["checksum"]
                    and receipt["written"][0]["line_id"] == original["loc"]["line_id"], "wrong receipt")
        print("  cited decision visible")
        subprocess.run([host.binary, "credential", "revoke", "--root", host.root, writer.token.split("_")[1]],
                       env=host.env, capture_output=True, stdin=subprocess.DEVNULL, timeout=30, check=True)
        refused(writer, before)

        def stop():
            # Readability can mean an idle comment or EOF. Only EOF is fatal.
            while select.select([stream.sock], [], [], 0)[0]:
                chunk = stream.chunk()
                require(chunk, "standing stream ended early")
                pending.extend(chunk)
            require(host.process.poll() is None, "server exited early")
            host.process.terminate()
            require(host.process.wait(STOP) == 0, "unclean shutdown")

        if case == "interrupted-read":
            before.interrupt(reader, "read", dict(NOTE, verbosity="detailed"), stop)
            print("  read incomplete, evidence unknown")
        else:
            stop()
        pending.extend(stream.body())  # through EOF, including any split keepalive
        require(not pending.replace(b":\n\n", b""), "unexpected standing stream data")
        print("  standing stream ended")

    after = Wire(host.serve())
    with after.post(PING, 10, reader.token, reader.session, version=reader.version) as answer:
        require(answer.status == 404, "old session still valid")
    print("  old session refused")
    refused(writer, after)
    print("  revoked credential refused")
    fresh = verified(after, "B", reader.token, reader.session)
    print("  fresh status verified")
    recovered = evidence(fresh)
    # A hidden note and a missing note give the reader the same error. Check
    # the disposable fixture separately, without granting the reader access.
    private = Path(host.root) / "vaults" / PRIVATE["vault"] / PRIVATE["note"]
    require(private.is_file() and private.read_bytes() == SECRET.encode(), "lost private fixture")
    require(recovered["author"] == original["author"], "changed author")
    require(recovered == original, "changed evidence")
    fresh.close()
    require(sum(name == "note_append" for name, _ in before.calls + after.calls) == 1, "wrong append count")
    print("  same evidence, one append")


def check(binary, case, exercise=exercise):
    print(case, flush=True)
    try:
        host = LocalRoot(str(Path(binary).resolve()))
        try:
            exercise(host, case)
        finally:
            host.remove()
    except Mismatch as error:
        print("  FAIL", error)
    except Failure as error:
        print("  FAIL unknown outcome", error.reason)
    except (OSError, subprocess.SubprocessError, http.client.HTTPException,
            KeyError, IndexError, ValueError, TypeError, AttributeError) as error:
        print("  FAIL unknown outcome", type(error).__name__)
    else:
        print("  PASS")
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT)
    parser.add_argument("--case", choices=CASES)
    options = parser.parse_args()
    cases = [options.case] if options.case else CASES
    results = [check(options.binary, case) for case in cases]
    return int(not all(results))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
