"""Exercise a stopped hosted upgrade and a separate restore on synthetic data."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from copy import copy
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hosted_identity"))
import client
import fixture
import host
import judge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hosted_writers"))
from relay import whole_request

WRITER, OWNER, READER, OUTSIDER = "builder", "assistant for alice", "reviewer", "dana"
TEAM, PRIVATE = "team/platform", "person/alice"
NOTE, SOURCE = "retry.md", "sources/review.md"
TOPIC, PROBE, SECRET = "quartzqueue", "locker", "jadeplover"
FIRST = "Give quartzqueue five retries"
CURRENT = "Limit quartzqueue to two retries to prevent duplicate charges"
REVIEW = "# Retry review\n\nm1 Keep the initial policy.\nm2 Limit retries to two to prevent duplicate charges.\n"
VERSIONS = ("0.1.0", "0.2.0", "0.3.0")
MATCH = "matches receipt"
HISTORICAL = "PAUSE historical decision, acknowledged correction missing"


class Failure(Exception):
    """A fixed diagnostic safe to show without server output or credentials."""


class Unsupported(Failure):
    """A complete tools/list did not advertise a required operation."""


def require(condition, message):
    if not condition:
        raise Failure(message)


class Session(client.Session):
    def __init__(self, address, token):
        super().__init__(address, token)
        self.attempts = 0
        self.read_only = False

    def post(self, message, token=None):
        if message.get("params", {}).get("name") == "note_append":
            self.attempts += 1  # even a refused retry counts
            require(not self.read_only, "write on recovery copy")
        answer = super().post(message, token)
        if answer.status == 200 and message["method"] in ("tools/list", "tools/call"):
            require(answer.body.endswith("\n\n"), "incomplete event stream")
        return answer

    def check_tools(self):
        answer = self.post(self.message("tools/list", {}))
        require(answer.status == 200, "incomplete tool list")
        reply, = [client.parse(data) for _, _, data in client.frames(answer.body) if data]
        require(reply["jsonrpc"] == "2.0" and reply["id"] == self.number and "error" not in reply
                and "nextCursor" not in reply["result"] and isinstance(reply["result"]["tools"], list),
                "incomplete tool list")
        names = {tool["name"] for tool in reply["result"]["tools"]}
        require(names and all(isinstance(name, str) and name for name in names), "invalid tool list")
        for tool in ("status", "read", "search", "note_append"):
            if tool not in names:
                raise Unsupported("missing operation " + tool)


def intercept(peer, oracle):
    """Forward one POST unchanged. Only the test oracle sees the finished reply."""
    with peer:
        request = whole_request(peer)
        message = client.parse(request.partition(b"\r\n\r\n")[2])
        require(message["params"]["name"] == "note_append", "wrong request intercepted")
        connection = client.connect(oracle.address)
        try:
            connection.connect()
            connection.sock.sendall(request)
            with http.client.HTTPResponse(connection.sock) as response:
                response.begin()
                body = response.read().decode()
                client.look("intercepted append", body, response.getheaders())
                require(response.headers.get_content_type() == "text/event-stream"
                        and body.endswith("\n\n"), "incomplete upstream acknowledgement")
                answer = client.Answer(response.status, {}, body, 0, 0, 0)
                ok, receipt = oracle.result(answer, message["id"])
                require(ok and not receipt.get("cut"), "append not accepted")
                return receipt
        finally:
            connection.close()


def interrupted_append(session, args):
    session.reconnect()
    writer, peer = socket.socketpair()
    with writer, peer, ThreadPoolExecutor(1) as pool:
        writer.settimeout(client.DEADLINE)
        peer.settimeout(client.DEADLINE)
        session.connection.sock = writer
        session.used = time.monotonic()
        task = pool.submit(intercept, peer, copy(session))
        try:
            session.call("note_append", dict(args, verbosity="detailed"))
        except http.client.RemoteDisconnected:
            pass
        else:
            raise Failure("writer received acknowledgement")
        receipt = task.result()
    print("accepted, writer outcome unknown")
    return receipt


def check_wire(route, token, status, sent, received):
    # Include headers, initialization and protocol errors in the canary check.
    if token and token.label != OWNER:
        require(SECRET not in received.lower(), "private canary on the wire")


def call(session, tool, **args):
    ok, body = session.call(tool, dict(args, verbosity="detailed"))
    if session.token.label != OWNER:
        text = json.dumps(body).lower()
        require(SECRET not in text and (PRIVATE not in text or args.get("vault") == PRIVATE)
                and (session.token.label != OUTSIDER or TOPIC not in text),
                "private data in reply")
    require(not body.get("cut"), "cut reply")
    if tool == "read" and args["vault"] not in session.token.reach:
        require(not ok and body.get("error", {}).get("code") == "not_found", "wrong denial")
        return body
    require(ok, tool + " failed")
    if tool == "read":
        require(body["truncated"] is False and "next" not in body, "incomplete read")
    return body


def search(session, query):
    page = call(session, "search", query=query, scope=["notes"])
    require(page.get("more") is False and isinstance(page.get("hits"), list)
            and set(page.get("vaults", [])) == session.token.reach
            and not any(page.get(key) for key in ("partial", "unindexed", "match", "skipped", "cursor"))
            and not any(hit.get("cut") for hit in page["hits"]), "incomplete search")
    if session.token.label == OUTSIDER:
        require(set(page) == {"more", "hits", "vaults"}, "restricted search metadata")
    return page["hits"]


def append(session, vault, category, text, interrupt=False, **extra):
    line = dict(category=category, text=text, provenance="stated")
    if category == "supersedes":
        line["sources"] = [dict(title="Retry review", at="m2")]
    else:
        line["unsourced"] = "fixture"
    args = dict(vault=vault, note=NOTE, observations=[line], **extra)
    receipt = interrupted_append(session, args) if interrupt else call(session, "note_append", **args)
    require(not receipt.get("unresolved") and receipt["vault"] == vault and receipt["note"] == NOTE
            and re.fullmatch(r"[a-f0-9]{12}\.[1-9][0-9]*", receipt["write_id"])
            and len(receipt["written"]) == len(receipt["text"]) == 1 and text in receipt["text"][0]
            and not judge.author_problems("", session.token.label, receipt["author"]), "write receipt")
    return receipt


def seed_baseline(sessions):
    owner = sessions[OWNER]
    first = append(sessions[WRITER], TEAM, "decision", FIRST, title="Retry policy")
    before = call(owner, "read", vault=TEAM, note=NOTE)
    require(before["loc"]["checksum"] == first["checksum"], "original decision missing")
    private = append(owner, PRIVATE, "decision", f"Keep the {PROBE} key under {SECRET}", title="Keys")
    return first, private


def correct(owner, first, interrupt=False):
    target = first["written"][0]["line_id"]
    current = append(owner, TEAM, "supersedes", f"{CURRENT} [[{NOTE}#^{target}]]",
                     interrupt=interrupt, expected_checksum=first["checksum"])
    if interrupt:
        return current  # no read-back on the old service
    # Only the initial writes have to propagate. Never retry a negative access check.
    deadline = time.monotonic() + 30
    while len(search(owner, TOPIC)) < 2 or not search(owner, PROBE):
        require(time.monotonic() < deadline, "writes missing from index")
        time.sleep(0.1)
    return current


def seed(sessions, interrupt=False):
    first, private = seed_baseline(sessions)
    return first, correct(sessions[OWNER], first, interrupt), private


def check_line(note, line, receipt):
    written, = receipt["written"]
    loc = dict(note["loc"], line_id=written["line_id"], lines=[written["line"]] * 2)
    text, = receipt["text"]
    require(note["loc"]["checksum"] == "sha256:" + hashlib.sha256(note["text"].encode()).hexdigest()
            and line["loc"] == loc and line["write_id"] == receipt["write_id"]
            and line["provenance"] == "stated" and written["line"] > 0
            and text.startswith("- ") and note["text"].splitlines()[written["line"] - 1] == text
            and hashlib.sha256(text[2:].rstrip().encode()).hexdigest()[:12] == loc["line_id"], "saved line")
    require(line["author"] == receipt["author"], "saved author chain")


def check_team(session, first, current):
    note = call(session, "read", vault=TEAM, note=NOTE)
    require(note["loc"] == dict(vault=TEAM, note=NOTE, checksum=current["checksum"]), "team location")
    old, new = note["lines"]
    check_line(note, old, first)
    check_line(note, new, current)
    pointer = dict(type="supersedes", target=NOTE, line_id=old["loc"]["line_id"], resolved=True)
    require(old["category"] == "decision" and old["superseded_by"] == [new["loc"]]
            and note["superseded"] == [dict(line=old["loc"]["lines"][0], by=[new["loc"]])]
            and new["category"] == "supersedes" and new["pointers"] == [pointer]
            and not new.get("superseded_by"), "replacement links")
    citation, = new["sources"]
    require(citation == dict(target="Retry review", at="m2", resolved=True), "citation target")
    source = call(session, "read", vault=TEAM, note=citation["target"])
    checksum = "sha256:" + hashlib.sha256(REVIEW.encode()).hexdigest()
    require(source["loc"] == dict(vault=TEAM, note=SOURCE, checksum=checksum)
            and source["text"] == REVIEW, "citation passage")
    check_hits(session, note)
    return note, source


def check_hits(session, note):
    hits = search(session, TOPIC)
    require(len(hits) == len(note["lines"]), "team search missing a line")
    for line in note["lines"]:
        hit, = [h for h in hits if h["loc"] == line["loc"]]
        require(hit["line"] == line and hit.get("superseded_by") == line.get("superseded_by")
                and hit["text"] == [note["text"].splitlines()[line["loc"]["lines"][0] - 1]],
                "team search disagrees with read")


def denied(session, vault, query):
    real = call(session, "read", vault=vault, note=NOTE)
    absent = fixture.absent_vault(vault)
    control = call(session, "read", vault=absent, note=NOTE)
    require(json.dumps(real, sort_keys=True).replace(vault, absent) == json.dumps(control, sort_keys=True),
            "denial differs from absent note")
    require(search(session, query) == [], "restricted search hit")


def observe(sessions, receipts):
    # Keep the authenticated MCP sessions, but make every reader reconnect over TCP.
    for session in sessions.values():
        session.reconnect()
    first, current, private = receipts
    result = check_team(sessions[READER], first, current)
    require(check_team(sessions[OWNER], first, current) == result, "readers disagree")
    return result, check_access(sessions, private)


def check_access(sessions, private):
    owner = sessions[OWNER]
    canary = call(owner, "read", vault=PRIVATE, note=NOTE)
    require(canary["loc"] == dict(vault=PRIVATE, note=NOTE, checksum=private["checksum"]),
            "private control missing")
    line, = canary["lines"]
    check_line(canary, line, private)
    hits = search(owner, PROBE)
    require(len(hits) == 1 and hits[0]["loc"] == line["loc"] and SECRET in hits[0]["text"][0],
            "private control missing from search")
    for name in (WRITER, READER, OUTSIDER):
        denied(sessions[name], PRIVATE, PROBE)
    denied(sessions[OUTSIDER], TEAM, TOPIC)
    return canary


@contextmanager
def serving(service, binary, root, tokens, version):
    # The identity harness normally adds --ui, which the first release lacks.
    loopback = socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big"))
    log = Path(service.log_path)
    sessions = {}

    def stop():
        exit_code = service.stop()
        require(not client.leaked and not client.has_token(log.read_text()), "credential disclosure")
        require(exit_code == 0, "server shutdown")

    with ExitStack() as cleanup:
        with log.open("wb") as output:
            service.process = subprocess.Popen(
                [binary, "serve", "--root", root, "--http", loopback + ":0"],
                stdin=subprocess.DEVNULL, stdout=output, stderr=output, env=service.env, cwd=service.env["HOME"])
            cleanup.callback(stop)
        client.readers.append(check_wire)
        cleanup.callback(client.readers.remove, check_wire)
        deadline = time.monotonic() + host.START
        while not (address := re.search(host.ADDRESS, log.read_bytes())):
            require(service.process.poll() is None and time.monotonic() < deadline, "server startup")
            time.sleep(0.02)
        for name, token in tokens.items():
            session = sessions[name] = Session(address.group(1).decode(), token)
            cleanup.callback(session.reconnect)
            session.open()
            session.check_tools()
            reply = call(session, "status")
            status, vault = reply["server"], reply["vault"]
            require(status["version"] == version, "unexpected hosted version")
            if name == OUTSIDER:
                require(vault["lines"] == vault["notes"] == 0, "hidden counts")
            require(vault["skipped"] == dict(oversize=0, unreadable=0)
                    and vault["rejected_authors"] == 0, "incomplete vault")
            require(status["identity_trust"] == "credential" and status["chain"] == fixture.CALLERS[name]
                    and set(status["vaults"]) == fixture.readable(name)
                    and set(status["write_vaults"]) == fixture.writable(name),
                    "PAUSE changed authority (credential reach)")
        yield sessions


def durable(root, receipts, token):
    """Count the correction in both stores, independently of the serving index."""
    first, current, _ = receipts
    vaults = root / "vaults"
    note = (vaults / TEAM / NOTE).read_bytes()
    copies = sum(path.read_bytes().count(CURRENT.encode()) for path in vaults.rglob("*.md"))
    entries = []
    for path in vaults.glob("**/.exograph/writes/*/*.jsonl"):
        for line in path.read_bytes().splitlines():
            entry = client.parse(line)
            if entry.get("id") == current["write_id"] or any(CURRENT in text for text in entry.get("lines", [])):
                entries.append((path, entry))
    print("  durable copies: note", copies, "log", len(entries))
    require(copies == len(entries) == 1, "missing or duplicate correction")
    path, entry = entries[0]
    require(path.parent.parent == vaults / TEAM / ".exograph/writes"
            and entry["vault"] == TEAM and entry["note"] == NOTE
            and entry["id"] == current["write_id"] and entry["author"] == current["author"]["id"]
            and entry["credential"] == judge.reference(token.text)
            and entry["before"] == first["checksum"] and entry["lines"] == current["text"]
            and entry["after"] == current["checksum"] == "sha256:" + hashlib.sha256(note).hexdigest(),
            "durable write identity")


@contextmanager
def guard_identities(receipts):
    def hidden(route, token, status, sent, received):
        for receipt in receipts:
            if token and receipt["vault"] not in token.reach:
                for value in (receipt["write_id"], receipt["written"][0]["line_id"], receipt["checksum"]):
                    require(value not in received, "hidden write identity")

    client.readers.append(hidden)
    try:
        yield
    finally:
        client.readers.remove(hidden)


def recover(work, service, old, new, versions, tokens, receipts):
    original = Path(service.root)
    backup = shutil.copytree(original, work / "backup")

    def verify(phase, binary, version, root):
        print(phase, version)
        with serving(service, binary, root, tokens, version) as sessions:
            evidence = observe(sessions, receipts)
            require(not any(s.attempts for s in sessions.values()), "unexpected retry")
        durable(root, receipts, tokens[OWNER])
        return evidence

    recovered = None
    with guard_identities(receipts):
        try:
            durable(original, receipts, tokens[OWNER])
            replacement = shutil.copytree(original, work / "replacement")
            recovered = verify("replacement", new, versions[1], replacement)
            shutil.rmtree(replacement / "index")
            sync = subprocess.run([new, "sync", "--root", replacement, "--no-fetch"],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                                  env=service.env, cwd=service.env["HOME"], check=True)
            client.look("rebuild", (sync.stdout + sync.stderr).decode())
            require(verify("rebuilt", new, versions[1], replacement) == recovered, "changed after rebuild")
            print("replacement OK, no retry")
        finally:
            restored = shutil.copytree(backup, work / "restored")
            rollback = verify("rollback", old, versions[0], restored)
            require(recovered is None or rollback == recovered, "changed after rollback")
            print("rollback OK")


def read_evidence(session, path):
    try:
        note = call(session, "read", vault=TEAM, note=path)
        require(note.get("loc") and note.get("text") and (path != NOTE or note.get("lines")),
                "missing decision evidence")
        return note
    except Exception as error:
        raise Failure("PAUSE decision evidence unavailable") from error


@dataclass(frozen=True)
class DecisionReceipt:
    """Verified detailed reads held by the harness, outside every server root."""
    historical: dict
    latest: dict
    source: dict

    def compare(self, session):
        # No search, polling or fallback to a more privileged reader before this read.
        note = read_evidence(session, NOTE)
        if note == self.latest:
            source = read_evidence(session, "Retry review")
            require(source == self.source, "PAUSE changed authority in citation")
            state = MATCH
        elif note == self.historical:
            state = HISTORICAL
        else:
            raise Failure("PAUSE changed authority")
        check_hits(session, note)
        return state


def stale_rollback(work, service, old, new, versions, tokens):
    root = Path(service.root)
    with serving(service, old, root, tokens, versions[0]) as sessions:
        first, private = seed_baseline(sessions)
        historical = call(sessions[READER], "read", vault=TEAM, note=NOTE)
        line, = historical["lines"]
        check_line(historical, line, first)
        require(historical["loc"] == dict(vault=TEAM, note=NOTE, checksum=first["checksum"])
                and line["category"] == "decision" and not line.get("superseded_by")
                and not historical.get("superseded"), "invalid baseline")
    backup = shutil.copytree(root, work / "backup")
    print("baseline OK, stopped and backed up")

    with serving(service, old, root, tokens, versions[0]) as sessions:
        current = correct(sessions[OWNER], first)
        receipts = first, current, private
        with guard_identities(receipts):
            (latest, source), canary = observe(sessions, receipts)
        receipt = DecisionReceipt(historical, latest, source)
    print("correction acknowledged and observed after backup")

    def verify(phase, binary, version, copy_root, expected):
        with serving(service, binary, copy_root, tokens, version) as sessions:
            print(phase, "status OK", version)
            for session in sessions.values():
                session.read_only = True
                session.reconnect()
            state = receipt.compare(sessions[READER])
            print(phase, state)
            require(state == expected, "unexpected decision revision")
            require(receipt.compare(sessions[OWNER]) == state, "readers disagree")
            require(check_access(sessions, private) == canary, "private control changed")
            print(phase, "restricted reader PAUSE denied")

    with guard_identities(receipts):
        replacement = shutil.copytree(root, work / "replacement")
        verify("replacement", new, versions[1], replacement, MATCH)
        restored = shutil.copytree(backup, work / "restored")
        verify("rollback", old, versions[0], restored, HISTORICAL)
        verify("recovery", new, versions[1], replacement, MATCH)


def drill(work, old, new, versions, interrupt=False, stale=False):
    service = host.Host(str(old), work)
    root = Path(service.root)
    source = root / "vaults" / TEAM / SOURCE
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(REVIEW)
    service.run("sync", "--no-fetch")
    tokens = {name: service.issue(name, fixture.CALLERS[name], "1h").token
              for name in (WRITER, OWNER, READER, OUTSIDER)}
    print("baseline", versions[0])
    if stale:
        return stale_rollback(work, service, old, new, versions, tokens)
    with serving(service, old, root, tokens, versions[0]) as sessions:
        receipts = seed(sessions, interrupt)
        require(sum(s.attempts for s in sessions.values()) == 3, "unexpected retry")
        if not interrupt:
            baseline = observe(sessions, receipts)
    if interrupt:
        return recover(work, service, old, new, versions, tokens, receipts)
    backup = shutil.copytree(root, work / "backup")
    print("baseline OK, stopped and backed up")
    try:
        print("replacement", versions[1])
        with serving(service, new, root, tokens, versions[1]) as sessions:
            require(observe(sessions, receipts) == baseline, "changed after upgrade")
        print("replacement OK")
    finally:
        print("rollback", versions[0])
        restored = shutil.copytree(backup, work / "restored")
        with serving(service, old, restored, tokens, versions[0]) as sessions:
            require(observe(sessions, receipts) == baseline, "changed after rollback")
        print("rollback OK")


def version(binary, home):
    probe = subprocess.run([binary, "--version"], cwd=home, env={"HOME": str(home), "PATH": os.defpath},
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=15, check=True)
    name, _, release = probe.stdout.decode().strip().partition(" ")
    return release if name == "exograph" else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, type=Path)
    parser.add_argument("--new", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--interrupt", action="store_true", help="lose the accepted correction's reply")
    mode.add_argument("--stale-rollback", action="store_true", help="restore a backup from before the correction")
    args = parser.parse_args(argv)
    try:
        binaries = (args.old.resolve(), args.new.resolve())
        for label, path in zip(("old", "new"), binaries):
            if not path.is_file() or not os.access(path, os.X_OK):
                print("MISSING or non-executable", label, "binary")
                return 2
        with tempfile.TemporaryDirectory(prefix="hosted-upgrade-") as folder:
            work = Path(folder)
            versions = tuple(version(binary, work) for binary in binaries)
            before, after = versions
            if (before not in VERSIONS or after not in VERSIONS
                    or VERSIONS.index(before) > VERSIONS.index(after)):
                print("UNSUPPORTED release combination")
                return 3
            print("CONTROL" if before == after else "UPGRADE", *versions)
            known = len(client.known)
            try:
                drill(work, *binaries, versions, args.interrupt, args.stale_rollback)
            finally:
                del client.known[known:]
    except Exception as error:
        # Shutdown and recovery can fail while handling an earlier failure.
        # Only our fixed diagnostics are safe to print. Other messages may hold tokens.
        problems = []
        unsupported = True
        while error is not None:
            unsupported = unsupported and isinstance(error, Unsupported)
            problems.append(str(error) if isinstance(error, Failure) else type(error).__name__)
            error = error.__context__
        if unsupported:
            print("UNSUPPORTED", " then ".join(reversed(problems)))
            return 3
        print("FAIL", " then ".join(reversed(problems)))
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
