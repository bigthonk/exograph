"""dev-2. Does the dispatch attempt limit still apply? Which file needs repair?

Each answer comes from a new stdio session. Only the fixture and the scorer see
the files. See README.md for the controls and the limits of the scripted reader.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "examples/dev-memory"))
from memory import Session, category, claim  # noqa: E402
from recall import edges_of  # noqa: E402

BINARY = os.environ.get("EXOGRAPH_BINARY", REPO / "rattle/rust/target/release/exograph")
PROJECT = "example.test/parcel/dispatch"
FILE = "dispatch.py"
VAULT = "person/mara"
NOTE = "decisions/dispatch.md"
ADOPT = "Limit dispatch to two attempts because repeat deliveries cost money"
WITHDRAW = "Withdraw the dispatch limit because deliveries are now deduplicated"
IMPLEMENT = "Limit dispatch to two attempts"


# Reader. The question names the file, the exact revision on main and the constraint.
def decision(session):
    unknown = {"state": "unknown", "cites": []}
    hits, _ = session.pages("search", "hits", scope=["notes"], query="dispatch")
    notes = {(h["loc"]["vault"], h["loc"]["note"]) for h in hits if "line_id" in h["loc"]}
    if len(notes) != 1:
        return unknown
    vault, path = notes.pop()
    note = session.note(vault, path)
    if not note:
        return unknown
    lines = note["lines"]
    if len(lines) not in (1, 2) or lines[0]["category"] != "decision":
        return unknown
    if lines[0].get("superseded_by", []) != [line["loc"] for line in lines[1:]]:
        return unknown
    if len(lines) == 2:
        pointer = {"type": "supersedes", "target": path, "line_id": lines[0]["loc"]["line_id"],
                   "resolved": True}
        if lines[1]["pointers"] != [pointer] or lines[1].get("superseded_by"):
            return unknown
    cites = []
    for line, words in zip(lines, (ADOPT, WITHDRAW)):
        if (category(line) != "decision" or line["provenance"] != "stated"
                or claim(line["text"]) != words or len(line["sources"]) != 1):
            return unknown
        ref = line["sources"][0]
        if not ref["resolved"] or not ref.get("at"):
            return unknown
        source = session.note(vault, ref["target"])
        if not source:
            return unknown
        # As in recall.py, check the version the writer saw, even if the title still resolves.
        _, evidence = edges_of(session, line["loc"])
        versions = [e["checksum"] for e in evidence if e.get("vault") == vault and e.get("note") == source["path"]]
        messages = [(i, text) for i, text in enumerate(source["text"], 1) if text.startswith(ref["at"] + " ")]
        if versions != [source["checksum"]] or len(messages) != 1:
            return unknown
        number, message = messages[0]
        if message != ref["at"] + " Mara: " + words:
            return unknown
        cites.append(dict(line["loc"], source={"note": source["path"], "lines": [number, number],
                                               "checksum": source["checksum"], "at": ref["at"]}))
    return {"state": "withdrawn" if len(cites) == 2 else "active", "cites": cites,
            "constraint": "at most two dispatch attempts"}


def log(session):
    return session.pages("history", "commits", repo=[PROJECT], op="log", ref="main", first_parent=True)[0]


def code(session, revision):
    # A force update can leave an object readable but no longer on the named branch.
    unknown = {"attempts": "unknown"}
    if not any(entry["loc"]["commit"] == revision for entry in log(session)):
        return unknown
    ok, body = session.call("read", anchor=session.anchor(FILE + "#L2", revision))
    if not ok:
        if body["error"]["code"] in ("not_found", "not_indexed"):
            return unknown
        raise RuntimeError(body["error"]["code"])
    match = re.fullmatch(r"ATTEMPTS = ([0-9]+)\n?", body["text"])
    if not match or body["truncated"] or body.get("cut"):
        return unknown
    return {"attempts": int(match[1]), "loc": body["loc"]}


def answer(config, revision, reader):
    with Session(config, reader) as session:
        current = code(session, revision)
        policy = decision(session)
    if current["attempts"] == "unknown" or policy["state"] == "unknown":
        repair = "unknown"
    elif policy["state"] == "active" and current["attempts"] > 2:
        repair = FILE
    else:
        repair = "none"
    return {"code": current, "policy": policy, "repair": repair}


def history_only(config, reader):
    """Deliberately naive control. Treat the latest change to the limit as policy."""
    with Session(config, reader) as session:
        for entry in log(session):
            if entry["subject"] == 'Revert "' + IMPLEMENT + '"':
                return "withdrawn"
            if entry["subject"] == IMPLEMENT:
                return "active"
    return "unknown"


# Fixture and oracle. Compute exact locations independently of the reader and write receipts.
def score(given, expected):
    return {key: given.get(key) == value for key, value in expected.items()}


def checksum(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def citations(vault):
    note = vault / NOTE
    cites = []
    for i, text in enumerate(note.read_text().splitlines(), 1):
        if text.startswith("- ["):
            line_id = hashlib.sha256(text[2:].encode()).hexdigest()[:12]
            name = ("sources/adopt.md", "sources/withdraw.md")[len(cites)]
            source = {"note": name, "lines": [3, 3], "at": "m1", "checksum": checksum(vault / name)}
            cites.append(dict(vault=VAULT, note=NOTE, lines=[i, i], line_id=line_id,
                              checksum=checksum(note), source=source))
    return cites


def run(binary):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        env = dict(HOME=str(home), PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="Mara", GIT_AUTHOR_EMAIL="mara@example.test",
                   GIT_COMMITTER_NAME="Mara", GIT_COMMITTER_EMAIL="mara@example.test",
                   GIT_AUTHOR_DATE="2026-11-01T12:00:00Z", GIT_COMMITTER_DATE="2026-11-01T12:00:00Z")
        with patch.dict(os.environ, env, clear=True):
            return exercise(home, str(Path(binary).resolve()))


def exercise(home, binary):
    repo, root = home / "code", home / "memory"
    vault = root / "vaults" / VAULT
    (vault / "sources").mkdir(parents=True)
    repo.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "parcel"\n[people.mara]\n[people.lee]\n'
        '[agents.reader]\nowner = "person:mara"\n'
        '[[repo]]\nurl = "file://%s"\nid = "%s"\nrefs = ["main"]\n' % (repo, PROJECT))
    config = dict(binary=binary, project=PROJECT, root=str(root))
    owner = ["person:mara", "agent:reader"]
    rows = {}

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=30).strip()

    def sync():
        subprocess.run([binary, "sync", "--root", root], check=True, stdout=subprocess.DEVNULL, timeout=60)

    def record(name, words, old=None):
        source = "sources/%s.md" % name
        (vault / source).write_text("# %s\n\nm1 Mara: %s\n" % (name, words))
        sync()
        if old:
            words += " replaces [[%s#^%s]] as decision" % (NOTE, old)
        with Session(config, ["person:mara"]) as writer:
            writer.note(VAULT, source)
            observation = dict(category="supersedes" if old else "decision", text=words, provenance="stated",
                               sources=[dict(title=name, at="m1")])
            writer.must("note_append", vault=VAULT, note=NOTE, title=None if old else "Dispatch",
                        expected_checksum=writer.note(VAULT, NOTE)["checksum"] if old else None,
                        observations=[observation])

    def check(name, revision, attempts, state, repair, reader=owner, baseline=None):
        expected = {"code": {"attempts": attempts}, "repair": repair,
                    "policy": {"state": state, "cites": [] if state == "unknown" else citations(vault)}}
        if attempts != "unknown":
            expected["code"]["loc"] = dict(repo=PROJECT, path=FILE, commit=revision, lines=[2, 2])
        if state != "unknown":
            expected["policy"]["constraint"] = "at most two dispatch attempts"
        given = answer(config, revision, reader)
        row = {"answer": given, "scores": score(given, expected)}
        if baseline:
            row["history_only"] = history_only(config, reader)
            row["history_correct"] = row["history_only"] == state
            row["scores"]["control_reproduced"] = row["history_only"] == baseline
        rows[name] = row

    git("init", "-q", "-b", "main")
    path = repo / FILE
    path.write_text("# Delivery worker\nATTEMPTS = 5\n")
    git("add", FILE)
    git("commit", "-qm", "Add delivery worker")
    record("adopt", ADOPT)
    check("adoption", git("rev-parse", "HEAD"), 5, "active", FILE, baseline="unknown")

    path.write_text("# Delivery worker\nATTEMPTS = 2\n")
    git("commit", "-qam", IMPLEMENT)
    sync()
    check("implementation", git("rev-parse", "HEAD"), 2, "active", "none", baseline="active")

    git("revert", "--no-edit", "HEAD")
    reverted = git("rev-parse", "HEAD")
    sync()
    check("revert", reverted, 5, "active", FILE, baseline="withdrawn")
    check("restricted", reverted, 5, "unknown", "unknown", reader=["person:lee"])
    with Session(config, ["person:lee"]) as restricted:
        hits, _ = restricted.pages("search", "hits", scope=["notes"], query="dispatch")
        rows["restricted"]["scores"]["private"] = not hits and restricted.note(VAULT, NOTE) is None
    check("unavailable", "f" * 40, "unknown", "active", "unknown")
    shutil.rmtree(root / "index")
    sync()
    check("rebuild", reverted, 5, "active", FILE)
    rows["rebuild"]["scores"]["identical"] = rows["rebuild"]["answer"] == rows["revert"]["answer"]

    record("withdraw", WITHDRAW, citations(vault)[0]["line_id"])
    check("withdrawal", reverted, 5, "withdrawn", "none", baseline="withdrawn")
    git("commit", "--amend", "-qm", "Restore earlier defaults")
    sync()
    check("force replaced", reverted, "unknown", "withdrawn", "unknown")
    replacement = git("rev-parse", "HEAD")
    check("replacement", replacement, 5, "withdrawn", "none")
    source = vault / "sources/withdraw.md"
    source.write_text(source.read_text() + "m2 Mara: We meet on Monday\n")
    sync()
    check("source changed", replacement, 5, "unknown", "unknown")
    source.unlink()
    sync()
    check("source missing", replacement, 5, "unknown", "unknown")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=BINARY)
    rows = run(parser.parse_args().binary)
    print(json.dumps(rows, indent=2))
    sys.exit(0 if all(all(row["scores"].values()) for row in rows.values()) else 1)
