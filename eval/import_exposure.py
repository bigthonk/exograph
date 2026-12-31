#!/usr/bin/env python3
"""#1337. Who could read a private folder's file names and titles once it is in a vault?

    cargo build --locked --manifest-path examples/import/Cargo.toml --examples
    cargo build --locked --manifest-path Cargo.toml -p exograph
    python3 eval/import_exposure.py

Python standard library only; no model and no network. An invented notebook is planned into
four destinations: a personal vault, a team vault, a folder with no reader policy, and a
personal vault of a root that lies inside another root's team vault. Before anything is
copied, the exposure report (examples/import/exposure) is asked who could read the new names
and titles. Then the notebook is copied by hand, every root that holds the files is synced,
and each identity of each root, acting alone, asks the real server for the notes by title.

The report is right when it names exactly the identities the server lets read, or says the
audience is unresolved where no single root decides it. The count-only report must say the
same in numbers and hold no name. Neither report may change a file. Children get an empty
home. The last line is PASS or FAIL.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "examples/import/plan"
EXPOSURE = ROOT / "examples/import/exposure/exposure.py"
EXOGRAPH = ROOT / "target/debug/exograph"

NOTES = {
    "field/Sluice.md": ("Sluice repair log", b"# Sluice repair log\n\nRepaired on 14 May.\n"),
    "budget.md": ("Quillmere budget", b"---\ntitle: Quillmere budget\n---\nHerons came back in June.\n"),
}
TEAM = (
    'schema = 2\norganisation = "quillmere"\n\n'
    '[people.alex]\nteams = ["maps"]\n\n[people.blair]\nteams = ["maps"]\n\n'
    '[people.casey]\nteams = ["ops"]\n\n'
    '[agents.maps-bot]\nowner = "team:maps"\nteams = ["maps"]\n'
)
TEAM_IDENTITIES = ("person:alex", "person:blair", "person:casey", "agent:maps-bot")
ALONE = 'schema = 2\norganisation = "alex"\n\n[people.alex]\n'
ALONE_IDENTITIES = ("person:alex",)
PRIVATE_WORDS = (
    "Sluice", "budget", "Quillmere", "quillmere", "notebook", "field", "alex", "blair",
    "casey", "maps", "person/", "team/",
)


def run(env, *cmd, stdin=b""):
    return subprocess.run([str(c) for c in cmd], input=stdin, capture_output=True, timeout=120,
                          env=env, cwd=env["HOME"])


def snapshot(root):
    """Directories, link targets and metadata too, to catch even a temporary write."""
    result = {}
    for path in [root, *root.rglob("*")]:
        stat = path.lstat()
        if path.is_symlink():
            data = os.readlink(path)
        elif path.is_file():
            data = hashlib.sha256(path.read_bytes()).digest()
        else:
            data = None
        result[path] = (stat.st_ino, stat.st_mode, stat.st_mtime_ns, stat.st_ctime_ns, data)
    return result


def make_root(root, config):
    root.mkdir(parents=True)
    (root / "exograph.toml").write_text(config, encoding="utf-8")
    return root


def destinations(base):
    """(label, vault, [(root, vault id in that root, its identities)]) for each case."""
    personal = make_root(base / "personal-root", TEAM)
    team = make_root(base / "team-root", TEAM)
    outer = make_root(base / "outer-root", TEAM)
    inner = make_root(outer / "vaults/team/maps/inner", ALONE)
    cases = [
        ("personal vault", personal / "vaults/person/alex",
         [(personal, "person/alex", TEAM_IDENTITIES)]),
        ("team vault", team / "vaults/team/maps", [(team, "team/maps", TEAM_IDENTITIES)]),
        ("no reader policy", base / "loose/vault", []),
        ("root inside a team vault", inner / "vaults/person/alex",
         [(inner, "person/alex", ALONE_IDENTITIES), (outer, "team/maps", TEAM_IDENTITIES)]),
    ]
    for _, vault, _ in cases:
        vault.mkdir(parents=True)
    return cases


def ask_report(env, notebook, vault):
    """What the two reports say before the copy: (readers or "unresolved", problems)."""
    if not EXPOSURE.is_file():
        return None, ["there is no exposure report"]
    plan = run(env, PLAN, notebook, vault, "notebook")
    if plan.returncode != 0:
        raise RuntimeError(plan.stderr.decode())
    local = run(env, sys.executable, "-B", EXPOSURE, "-", notebook, vault, "--json", stdin=plan.stdout)
    share = run(env, sys.executable, "-B", EXPOSURE, "-", notebook, vault, "--shareable", "--json",
                stdin=plan.stdout)
    if local.returncode != 0 or share.returncode != 0:
        return None, ["the report failed: " + (local.stderr + share.stderr).decode().strip()]
    body, counts = json.loads(local.stdout), json.loads(share.stdout)
    problems = []
    dest = body["destination"]
    resolved = dest["audience_status"] == "resolved"
    if resolved != body["completeness"]["complete"]:
        problems.append("complete and resolved disagree")
    titles = sorted(item["title"] for item in body["proposed_additions"])
    if titles != sorted(title for title, _ in NOTES.values()):
        problems.append(f"titles {titles}")
    readers = None
    if resolved:
        readers = sorted(dest["known_readers"]["people"] + dest["known_readers"]["agents"])

    # The count-only report: the same answer in numbers, and not one name.
    text = share.stdout.decode() + share.stderr.decode()
    leaked = [word for word in (*PRIVATE_WORDS, str(notebook.parent)) if word in text]
    if leaked:
        problems.append(f"the count-only report holds {leaked}")
    share_dest = counts["destination"]
    if share_dest["audience_status"] != dest["audience_status"]:
        problems.append("the two reports disagree on the audience")
    reader_counts = share_dest["known_reader_counts"]
    if resolved:
        people = len(dest["known_readers"]["people"])
        agents = len(dest["known_readers"]["agents"])
        if (reader_counts or {}).get("people") != people or (reader_counts or {}).get("agents") != agents:
            problems.append("the count-only report counts other readers")
        if counts["counts"]["proposed_additions"] != len(NOTES):
            problems.append("the count-only report counts other additions")
    elif reader_counts is not None or counts["counts"]["proposed_additions_unresolved"] != len(NOTES):
        problems.append("the count-only report does not keep the audience open")
    return readers if resolved else "unresolved", problems


def ask_server(env, notebook, vault, served):
    """Who reads both notes by title once they are there, per root: sorted identities."""
    shutil.copytree(notebook, vault / "sources/notebook")
    readers = []
    for root, vault_id, identities in served:
        sync = run(env, EXOGRAPH, "sync", "--root", root, "--no-fetch")
        if sync.returncode != 0:
            raise RuntimeError(sync.stderr.decode())
        for identity in identities:
            found = 0
            for title, _ in NOTES.values():
                answer = run(env, EXOGRAPH, "call", "--root", root, "--as", identity, "read",
                             json.dumps({"vault": vault_id, "note": title}))
                body = json.loads(answer.stdout)
                if answer.returncode == 0 and body["loc"]["note"].startswith(
                        ("sources/notebook/", "inner/vaults/person/alex/sources/notebook/")):
                    found += 1
                elif answer.returncode == 0 or body["error"]["code"] not in ("refused", "not_found"):
                    raise RuntimeError(f"{identity} in {root.name}: {body}")
            if found not in (0, len(NOTES)):
                raise RuntimeError(f"{identity} in {root.name} reads {found} of {len(NOTES)} notes")
            if found:
                readers.append(identity)
    return sorted(set(readers))


def main():
    passed = True
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        home = base / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", "TMPDIR": str(home),
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
               "GIT_CEILING_DIRECTORIES": str(base),
               "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.test",
               "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.test"}
        work = base / "work"
        notebook = work / "notebook"
        for rel, (_, raw) in NOTES.items():
            (notebook / rel).parent.mkdir(parents=True, exist_ok=True)
            (notebook / rel).write_bytes(raw)
        cases = destinations(work)

        before = snapshot(work)
        reports = [ask_report(env, notebook, vault) for _, vault, _ in cases]
        unchanged = before == snapshot(work) and not any(home.iterdir())

        for (label, vault, served), (said, problems) in zip(cases, reports):
            readers = ask_server(env, notebook, vault, served)
            # One root decides: its readers are the answer. None or several: nobody can say
            # from one exograph.toml, and "unresolved" is the only right answer.
            expected = readers if len(served) == 1 else "unresolved"
            ok = said == expected and not problems
            passed = passed and ok
            print(f"{label}:")
            print("  report:", " ".join(said) if isinstance(said, list) else said or "no answer")
            print(f"  server: {' '.join(readers) or 'nobody'} ({len(served)} root{'s'[:len(served) != 1]})")
            print("  " + ("right" if ok else "WRONG " + "; ".join(problems)).strip())
    print("files before the copy:", "unchanged" if unchanged else "CHANGED")
    passed = passed and unchanged
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
