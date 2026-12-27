"""Exercise a stopped hosted upgrade and a separate restore on synthetic data."""

import argparse
from contextlib import ExitStack, contextmanager
import hashlib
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

WRITER, OWNER, READER, OUTSIDER = "builder", "assistant for alice", "reviewer", "dana"
TEAM, PRIVATE = "team/platform", "person/alice"
NOTE, SOURCE = "retry.md", "sources/review.md"
TOPIC, PROBE, SECRET = "quartzqueue", "locker", "jadeplover"
FIRST = "Give quartzqueue five retries"
CURRENT = "Limit quartzqueue to two retries to prevent duplicate charges"
REVIEW = "# Retry review\n\nm1 Keep the initial policy.\nm2 Limit retries to two to prevent duplicate charges.\n"
VERSIONS = ("0.1.0", "0.2.0")


class Failure(Exception):
    """A fixed diagnostic safe to show without server output or credentials."""


def require(condition, message):
    if not condition:
        raise Failure(message)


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
        require(body["truncated"] is False, "incomplete read")
    return body


def search(session, query):
    page = call(session, "search", query=query, scope=["notes"])
    require(page.get("more") is False and isinstance(page.get("hits"), list)
            and set(page.get("vaults", [])) == session.token.reach
            and not any(page.get(key) for key in ("partial", "unindexed", "match", "skipped", "cursor"))
            and not any(hit.get("cut") for hit in page["hits"]), "incomplete search")
    return page["hits"]


def append(session, vault, category, text, **extra):
    line = dict(category=category, text=text, provenance="stated")
    if category == "supersedes":
        line["sources"] = [dict(title="Retry review", at="m2")]
    else:
        line["unsourced"] = "fixture"
    receipt = call(session, "note_append", vault=vault, note=NOTE, observations=[line], **extra)
    require(not receipt.get("unresolved") and receipt["vault"] == vault and receipt["note"] == NOTE
            and len(receipt["written"]) == 1 and text in receipt["text"][0]
            and not judge.author_problems("", session.token.label, receipt["author"]), "write receipt")
    return receipt


def seed(sessions):
    owner = sessions[OWNER]
    first = append(sessions[WRITER], TEAM, "decision", FIRST, title="Retry policy")
    before = call(owner, "read", vault=TEAM, note=NOTE)
    require(before["loc"]["checksum"] == first["checksum"], "original decision missing")
    target = first["written"][0]["line_id"]
    current = append(owner, TEAM, "supersedes", f"{CURRENT} [[{NOTE}#^{target}]]",
                     expected_checksum=first["checksum"])
    private = append(owner, PRIVATE, "decision", f"Keep the {PROBE} key under {SECRET}", title="Keys")
    # Only the initial writes have to propagate. Never retry a negative access check.
    deadline = time.monotonic() + 30
    while len(search(owner, TOPIC)) < 2 or not search(owner, PROBE):
        require(time.monotonic() < deadline, "writes missing from index")
        time.sleep(0.1)
    return first, current, private


def check_line(note, line, receipt):
    written, = receipt["written"]
    loc = dict(note["loc"], line_id=written["line_id"], lines=[written["line"]] * 2)
    require(note["loc"]["checksum"] == "sha256:" + hashlib.sha256(note["text"].encode()).hexdigest()
            and line["loc"] == loc and line["write_id"] == receipt["write_id"]
            and line["provenance"] == "stated"
            and note["text"].splitlines()[written["line"] - 1] == receipt["text"][0], "saved line")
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
    hits = search(session, TOPIC)
    require(len(hits) == 2, "team search missing a line")
    for line in (old, new):
        hit, = [h for h in hits if h["loc"] == line["loc"]]
        require(hit["line"] == line and hit.get("superseded_by") == line.get("superseded_by")
                and hit["text"] == [note["text"].splitlines()[line["loc"]["lines"][0] - 1]],
                "team search disagrees with read")
    return note, source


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
    owner = sessions[OWNER]
    canary = call(owner, "read", vault=PRIVATE, note=NOTE)
    require(canary["loc"] == dict(vault=PRIVATE, note=NOTE, checksum=private["checksum"]),
            "private control missing")
    line, = canary["lines"]
    check_line(canary, line, private)
    hits = search(owner, PROBE)
    require(len(hits) == 1 and hits[0]["loc"] == line["loc"] and SECRET in hits[0]["text"][0],
            "private control missing from search")
    result = check_team(sessions[READER], first, current)
    require(check_team(owner, first, current) == result, "readers disagree")
    for name in (WRITER, READER, OUTSIDER):
        denied(sessions[name], PRIVATE, PROBE)
    denied(sessions[OUTSIDER], TEAM, TOPIC)
    return result, canary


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
            session = sessions[name] = client.Session(address.group(1).decode(), token)
            cleanup.callback(session.reconnect)
            session.open()
            reply = call(session, "status")
            status, vault = reply["server"], reply["vault"]
            require(status["version"] == version, "unexpected hosted version")
            require(vault["skipped"] == dict(oversize=0, unreadable=0)
                    and vault["rejected_authors"] == 0, "incomplete vault")
            require(status["identity_trust"] == "credential" and status["chain"] == fixture.CALLERS[name]
                    and set(status["vaults"]) == fixture.readable(name)
                    and set(status["write_vaults"]) == fixture.writable(name), "credential reach")
        yield sessions


def drill(work, old, new, versions):
    service = host.Host(str(old), work)
    root = Path(service.root)
    source = root / "vaults" / TEAM / SOURCE
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(REVIEW)
    service.run("sync", "--no-fetch")
    tokens = {name: service.issue(name, fixture.CALLERS[name], "1h").token
              for name in (WRITER, OWNER, READER, OUTSIDER)}
    print("baseline", versions[0])
    with serving(service, old, root, tokens, versions[0]) as sessions:
        receipts = seed(sessions)
        baseline = observe(sessions, receipts)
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
            drill(work, *binaries, versions)
    except Exception as error:
        # Shutdown and recovery can fail while handling an earlier failure.
        # Only our fixed diagnostics are safe to print. Other messages may hold tokens.
        problems = []
        while error is not None:
            problems.append(str(error) if isinstance(error, Failure) else type(error).__name__)
            error = error.__context__
        print("FAIL", " then ".join(reversed(problems)))
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
