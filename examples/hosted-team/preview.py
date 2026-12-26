#!/usr/bin/env python3
"""Preview a teammate's access on a disposable copy of the hosted-team example."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

import bootstrap
from run import COLLEAGUE, DANA, LINES, OMAR, SCOPES, TEAM, Hosted, Session, issue, post, write

# Selected vaults, in column order. Each has one known note, separate from the write probes.
NOTES = {
    "person/dana": LINES["dana's own"][3:],
    "person/omar": LINES["omar's own"][3:],
    "agent/builder-one": LINES["one's scratch"][3:],
    "agent/builder-two": ("notes/estimate.md", "Allow an hour for the release"),
    TEAM: LINES["the design"][3:],
    "org": LINES["the notice"][3:],
}
CODE = {"repo": "example.test/acme/queue", "path": "queue.py"}
PROGRAM = "workers_per_region = 1\n"
JOINED = COLLEAGUE + 'teams = ["engineering"]\n'
MEMBER = ((SCOPES[DANA][0] - {"person/dana"}) | {"person/omar"}, {"person/omar", TEAM, "org"})
JOINED_SCOPES = {**SCOPES, OMAR: MEMBER}
REMOVED = OMAR + " after removal"


def add_code(binary, root):
    """Index a local Git fixture, without fetching from any external remote."""
    repo = root.parent / "code"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                        *args], cwd=repo, check=True, capture_output=True, timeout=60)

    git("init", "-q")
    (repo / CODE["path"]).write_text(PROGRAM)
    git("add", CODE["path"])
    git("commit", "-qm", "Limit workers per region")
    bootstrap.ask(binary, "repo", "add", "--root", root, repo.as_uri(), "--id", CODE["repo"])
    bootstrap.ask(binary, "sync", "--root", root)


def seed(sessions):
    """Dana reads two notes in the session that writes the team's decision (contract 7.5)."""
    receipts = {}

    def create(author, vault):
        note, text = NOTES[vault]
        ok, receipt = write(sessions[author], vault, note, text, None)
        if not ok or receipt["vault"] != vault or receipt["note"] != note:
            raise RuntimeError("missing fixture")
        receipts[vault] = receipt

    for vault in NOTES:
        if vault != TEAM:
            create(DANA if vault == "org" else vault.replace("/", ":"), vault)
    for source in ("person/dana", "org"):
        if read(sessions[DANA], source, receipts[source]) != "R":
            raise RuntimeError("missing source")
    create(DANA, TEAM)
    return receipts


def read(session, vault, receipt):
    note, text = NOTES[vault]
    ok, body = session.ask("read", vault=vault, note=note)
    if not ok:
        return "-" if body["error"]["code"] == "not_found" else "?"
    expected = {"vault": vault, "note": note, "checksum": receipt["checksum"]}
    return "R" if body["loc"] == expected and text in body["text"] else "?"


def append(session, vault, number):
    note = f"probes/check-{number}.md"
    ok, body = write(session, vault, note, "Disposable write probe", None)
    if not ok:
        return "-" if body["error"]["code"] == "refused" else "?"
    if body["vault"] != vault or body["note"] != note:
        return "?"
    ok, check = session.ask("read", vault=vault, note=note)
    expected = {"vault": vault, "note": note, "checksum": body["checksum"]}
    return "W" if ok and check["loc"] == expected and "Disposable write probe" in check["text"] else "?"


def evidence(session, receipts, reads):
    """Only count an edge to the exact note version this same credential could read."""
    decision = receipts[TEAM]
    line_id = decision["written"][0]["line_id"]
    ok, body = session.ask("links", vault=TEAM, note=decision["note"], line_id=line_id,
                           direction="out", kind=["evidence"])
    if not ok:
        return "n/a" if reads[TEAM] == "-" and body["error"]["code"] == "not_found" else "?"
    if reads[TEAM] != "R" or body["more"] or reads["org"] != "R" or reads["person/dana"] == "?":
        return "?"
    targets = ["org"]
    if reads["person/dana"] == "R":
        targets.append("person/dana")
    expected = [{key: receipts[vault][key] for key in ("vault", "note", "checksum")} for vault in targets]
    seen = []
    for edge in body["edges"]:
        origin = edge["from"]
        if edge["kind"] != "evidence" or origin["line_id"] != line_id:
            return "?"
        if any(origin[key] != decision[key] for key in ("vault", "note", "checksum")):
            return "?"
        seen.append(edge["to"])
    if len(seen) != len(expected) or any(target not in seen for target in expected):
        return "?"
    return "org+private" if len(targets) == 2 else "org"


def columns(cells):
    return " ".join(f"{cell:4}" for cell in cells).rstrip()


def intent(scopes):
    reads, writes = scopes
    return columns(("R" if v in reads else "-") + ("W" if v in writes else "-") for v in NOTES)


def check_identity(session, chain, scopes):
    ok, body = session.ask("status")
    if not ok or body["server"]["identity_trust"] != "credential" or body["server"]["chain"] != chain.split(" > "):
        raise RuntimeError("credential mismatch")
    server = body["server"]
    return (set(server["vaults"]), set(server["write_vaults"])) == scopes


def observe(label, session, scopes, receipts, number):
    reads = {v: read(session, v, receipts[v]) for v in NOTES}
    # not_found alone cannot distinguish a hidden note from a missing one.
    for vault in scopes[0].intersection(NOTES):
        if reads[vault] == "-":
            reads[vault] = "?"
    links = evidence(session, receipts, reads)
    ok, body = session.ask("read", **CODE)
    code = "yes" if ok and body["text"] == PROGRAM else "?"
    cells = columns(reads[v] + append(session, v, number) for v in NOTES)
    print(f"{label:32} {cells}  {links:11} {code}")
    return cells == intent(scopes) and links != "?" and code == "yes"


def matrix(binary, root, address):
    header = f"{'caller':32} " + columns(["Dana", "Omar", "One", "Two", "Team", "Org"])
    print("Configured intent for selected vaults (sample with Omar joining, then leaving)")
    print(header)
    for label, scopes in {**JOINED_SCOPES, REMOVED: SCOPES[OMAR]}.items():
        print(f"{label:32} {intent(scopes)}")

    sessions = {chain: Session(address, issue(binary, root, chain)) for chain in SCOPES}
    passed = True
    for chain, scopes in JOINED_SCOPES.items():
        if not check_identity(sessions[chain], chain, scopes):
            print(f"Unexpected hosted scopes for {chain}")
            passed = False
    receipts = seed(sessions)
    print("\nObserved with credentials (read / write)")
    print(header + " evidence    code")
    for number, (chain, scopes) in enumerate(JOINED_SCOPES.items()):
        if not observe(chain, sessions[chain], scopes, receipts, number):
            passed = False

    # Keep the same credential and MCP session through both changes.
    omar = sessions[OMAR]
    config = root / bootstrap.NAME
    updated = config.with_suffix(".new")
    updated.write_text(config.read_text().replace(JOINED, COLLEAGUE))
    updated.chmod(0o600)
    updated.replace(config)
    if not check_identity(omar, OMAR, SCOPES[OMAR]):
        print("Unexpected hosted scopes after removal")
        passed = False
    if not observe(REMOVED, omar, SCOPES[OMAR], receipts, len(sessions)):
        passed = False

    bootstrap.ask(binary, "credential", "revoke", "--root", root, omar.token.split("_")[1])
    status, _, _ = post(address, omar.token, {"jsonrpc": "2.0", "id": omar.next_id, "method": "ping"}, omar.session)
    print(f"{OMAR} after revocation  HTTP {status}")
    return passed and status == 401


def preview(binary, folder):
    root = folder / "shared"
    sample = Path(bootstrap.SAMPLE).read_text()
    if tomllib.loads(sample).get("repo"):
        raise RuntimeError("expected a sample without repositories")
    bootstrap.make(binary, root, (sample + JOINED).encode())
    add_code(binary, root)
    server = Hosted(binary, root)
    try:
        passed = matrix(binary, root, server.address)
    finally:
        code = server.stop()
    return passed and code == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=bootstrap.BINARY, help="default: the release build in rattle/rust")
    args = parser.parse_args(argv)
    # Isolate the example's subprocesses from the operator's home, Git settings and root.
    original = os.environ.copy()
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ.clear()
            os.environ.update(HOME=folder, PATH=original.get("PATH", os.defpath), GIT_CONFIG_NOSYSTEM="1")
            passed = preview(args.binary, Path(folder).resolve())
    except Exception:
        # Tool errors and subprocess diagnostics can include private data. Never echo them.
        print("FAIL: preview incomplete. Check the release binary, Git and the sample config.")
        return 1
    finally:
        os.environ.clear()
        os.environ.update(original)
    print("\nPASS" if passed else "\nFAIL: unexpected or incomplete results")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
