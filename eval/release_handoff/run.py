#!/usr/bin/env python3
"""Release check for one native install and an upgrade from the original."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Barrier, Timer
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "eval"), str(REPO / "packaging")]
import mcp  # noqa: E402
import test_install as install  # noqa: E402

REPLAY = REPO / "demo/memory/replay-v1.json"
TEAM = "team/events"
CONFIG = """
[people.bob]
teams = ["events"]
[people.carol]
teams = ["events"]
[agents.scout]
owner = "person:alice"
[agents.relay]
owner = "person:alice"
"""
TEAM_EVENT = dict(actor="person:bob", kind="human", category="decision", provenance="stated",
                  text="The marigold launch is Tuesday.", unsourced="team meeting")
OTHER = dict(actor="agent:scout", kind="ai", category="fact", provenance="stated",
             text="The launch invitations are ready.", unsourced="inbox")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def replay(path):
    story = json.loads(path.read_text(encoding="utf-8"))
    require(story["version"] == 1 and story["vault"] == "person/alice"
            and story["note"] == "projects/launch.md" and story["source"]["note"] == "sources/checklist.md",
            "expected the v1 launch replay")
    first, reason, change = story["events"]
    require(story["client_label"] == "Simulated clients" and story["owner"] == "person:alice"
            and story["writer"] == "agent:scout" and story["reader"] == "agent:relay"
            and first["actor"] == change["actor"] == story["owner"] and reason["actor"] == story["writer"]
            and first["provenance"] == change["provenance"] == "stated" and reason["provenance"] == "inferred"
            and "Thursday" in first["text"] and "Friday" in change["text"], "unexpected v1 story")
    require(change["supersedes"] == first["id"] and len({e["id"] for e in story["events"]}) == 3,
            "invalid event IDs or correction")
    require(story["expected"] == {
        "handoff": dict(current=change["id"], history=[first["id"]], unconfirmed=[reason["id"]]),
        "without_correction": dict(current=first["id"], history=[], unconfirmed=[reason["id"]]),
    }, "missing or inconsistent answer keys")
    return story


def demo(machine, story):
    scratch = Path(machine.env["TMPDIR"])
    before = set(scratch.iterdir())
    for flags in [[], ["--same-client"], ["--without-correction"]]:
        want = dict(story)
        keys = want.pop("expected")
        if "--same-client" in flags:
            want["reader"] = want["writer"]
        if "--without-correction" in flags:
            want["events"] = want["events"][:-1]
            want["answer"] = keys["without_correction"]
        else:
            want["answer"] = keys["handoff"]
        got = json.loads(machine.run(machine.bin, "demo", "--json", *flags))
        require(got == want, f"installed demo {flags} disagrees with replay-v1.json")
        require(set(scratch.iterdir()) == before, f"installed demo {flags} left temporary data")


@contextmanager
def client(machine, actor):
    flags = ["--as", actor]
    if actor.startswith("agent:"):
        flags += ["--for", "person:alice"]
    # Only the child inherits the disposable install's environment. All clients
    # are started on the main thread before any concurrent calls.
    with patch.dict(os.environ, machine.env, clear=True):
        server = mcp.Server(machine.bin, machine.root, flags)
    timeout = Timer(60, server.proc.kill)
    timeout.start()
    try:
        server.handshake()
        yield server
    finally:
        code = server.close()
        timeout.cancel()
        server.proc.stdout.close()
    require(code == 0, f"{actor} server failed or timed out ({code})")


def call(server, tool, args, error=None):
    ok, body, _ = server.call(tool, args)
    require(ok if error is None else not ok and body["error"]["code"] == error,
            f"{tool} expected {error or 'success'}, got {body}")
    return body


def append(note, event, **options):
    obs = {k: event[k] for k in ("category", "text", "provenance", "sources", "unsourced") if k in event}
    return dict(note, observations=[obs], verbosity="detailed", **options)


def sync(machine):
    report = json.loads(machine.run(machine.bin, "sync", "--root", machine.root, "--no-fetch"))
    require(report["ok"] and not report["repos"], "offline sync failed or unexpected repository")


def seed(machine, story, note):
    machine.run(machine.bin, "init", "--name", "alice", "--no-clients")
    with (machine.root / "exograph.toml").open("a", encoding="utf-8") as f:
        f.write(CONFIG)
    first, reason, _ = story["events"]
    with client(machine, first["actor"]) as alice:
        thursday = call(alice, "note_append", append(note, first, title=story["title"]))
    source = story["source"]
    path = machine.root / "vaults" / note["vault"] / source["note"]
    path.parent.mkdir(exist_ok=True)
    path.write_text(source["text"], encoding="utf-8")
    with client(machine, story["writer"]) as scout:
        plan = call(scout, "read", note)
        call(scout, "read", dict(note, note=source["note"]))
        inference = call(scout, "note_append", append(note, reason, expected_checksum=plan["loc"]["checksum"]))
    with client(machine, TEAM_EVENT["actor"]) as bob:
        team = call(bob, "note_append", append(dict(note, vault=TEAM), TEAM_EVENT, title=story["title"]))
    sync(machine)
    return [thursday, inference], team


def race(machine, note, story, receipts):
    """Two independent servers, one checksum. Only a definite stale reply permits a retry."""
    first = receipts[0]["written"][0]["line_id"]
    change = story["events"][2]
    correction = dict(change, text=change["text"] + f" [[{story['title']}#^{first}]]")
    barrier = Barrier(2)

    def write(pair):
        server, event = pair
        barrier.wait(timeout=10)
        return server.call("note_append", append(note, event, expected_checksum=checksum))

    with client(machine, change["actor"]) as alice, client(machine, OTHER["actor"]) as scout:
        pairs = [(alice, correction), (scout, OTHER)]
        checksum = receipts[-1]["checksum"]
        for server, _ in pairs:
            require(call(server, "read", note)["loc"]["checksum"] == checksum, "writers disagree before race")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, pairs))
        require(sum(ok for ok, _, _ in results) == 1, f"expected one race winner, got {results}")
        winner = next(body for ok, body, _ in results if ok)
        for (server, event), (ok, body, _) in zip(pairs, results):
            if not ok:
                error = body["error"]
                require(error["code"] == "stale_checksum" and error["checksum"] == winner["checksum"],
                        f"unexpected write failure {error}")
                current = call(server, "read", note)
                require(current["loc"]["checksum"] == winner["checksum"] and event["text"] not in current["text"],
                        "stale edit already present or note changed again")
                body = call(server, "note_append", append(note, event, expected_checksum=current["loc"]["checksum"]))
            receipts.append(body)


def check_lines(root, note, read, hits, events, receipts, title):
    """Check both tools against the file and every intended write, independent of rank."""
    data = (root / "vaults" / note["vault"] / note["note"]).read_bytes()
    loc = dict(note, checksum="sha256:" + hashlib.sha256(data).hexdigest())
    require(read["loc"] == loc and read["text"].encode() == data, "read disagrees with vault")
    lines = read["lines"]
    require(len(lines) == len(events) == len(receipts), "lost or duplicate observation")
    require(len([h for h in hits if "line_id" in h["loc"]]) == len(events), "wrong search hit count")
    require(len({line["write_id"] for line in lines}) == len(lines), "duplicate write ID")
    observed = []
    for event, receipt in zip(events, receipts):
        written, = receipt["written"]
        number = written["line"]
        text = read["text"].splitlines()[number - 1]
        line_id = hashlib.sha256(text[2:].encode()).hexdigest()[:12]
        place = dict(loc, lines=[number, number], line_id=line_id)
        line, = [item for item in lines if item["loc"] == place]
        author = line["author"]
        actor = event["actor"]
        chain = ["person:alice", actor] if actor.startswith("agent:") else [actor]
        sentence = event["text"]
        if "supersedes" in event:
            sentence += f" [[{title}#^{observed[0]['loc']['line_id']}]]"
        require(line_id == written["line_id"] and line["write_id"] and line["write_id"] == receipt["write_id"]
                and author == receipt["author"] and author["origin"] == "record"
                and author["actor"] == actor and author["kind"] == event["kind"] and author["chain"] == chain
                and line["category"] == event["category"] and line["provenance"] == event["provenance"]
                and receipt["text"] == [text]
                and text.startswith(f"- [{event['category']}] {sentence} #{event['provenance']} "),
                f"bad citation for {event}")
        hit, = [h for h in hits if h["loc"] == place]
        require(hit["line"] == line and hit["text"] == [text]
                and hit.get("superseded_by", []) == line.get("superseded_by", [])
                and hit["by"] == dict(actor=event["actor"], kind=event["kind"]), "search disagrees with read")
        observed.append(line)
    return observed


def check_scope(actor, hidden, answers, denied):
    require(hidden not in json.dumps(answers), f"hidden vault exposed to {actor}")
    # The not_found message may echo the vault explicitly named in the request.
    forbidden = (["marigold", "tuesday"] if hidden == TEAM
                 else ["thursday", "friday", "accessibility", "invitations", "checklist"])
    text = json.dumps([answers, denied]).casefold()
    require(not any(word in text for word in forbidden), f"scope leak to {actor}")


def recall(machine, story, note, receipts, team):
    """Fresh clients get a query, no earlier session or line IDs."""
    snapshots = []
    for actor, visible, hidden, events, writes in [
        ("person:carol", TEAM, note["vault"], [TEAM_EVENT], [team]),
        (story["reader"], note["vault"], TEAM, (story["events"] + [OTHER])[:len(receipts)], receipts),
    ]:
        with client(machine, actor) as reader:
            search = call(reader, "search", dict(query="launch", scope=["notes"], verbosity="detailed"))
            hits = search["hits"]
            require(hits and not search["more"] and visible in search["vaults"]
                    and all(h["loc"]["vault"] == visible and h["loc"]["note"] == note["note"] for h in hits),
                    f"wrong search scope for {actor}")
            found = dict(vault=hits[0]["loc"]["vault"], note=hits[0]["loc"]["note"])
            read = call(reader, "read", dict(found, verbosity="detailed"))
            denied = call(reader, "read", dict(note, vault=hidden), error="not_found")
            probe = "accessibility" if visible == TEAM else "marigold"
            private = call(reader, "search", dict(scope=["notes"], query=probe))
            require(private["hits"] == [] and not private["more"], f"scope leak to {actor} for {probe}")
            links = call(reader, "links", dict(found, direction="out", kind=["evidence"], verbosity="detailed"))
            answers = [search, private, read, links]
            check_scope(actor, hidden, answers, denied)
            lines = check_lines(machine.root, found, read, hits, events, writes, story["title"])
            snapshots.append(answers)
            if visible == TEAM:
                continue
            first, reason = lines[:2]
            expected = [lines[2]["loc"]] if len(lines) > 2 else []
            summary = [dict(line=first["loc"]["lines"][0], by=expected)] if expected else []
            require(first.get("superseded_by", []) == expected
                    and read.get("superseded", []) == summary
                    and not any(line.get("superseded_by") for line in lines[1:]), "wrong current decision")
            if expected:
                require(lines[2]["pointers"] == [dict(type="supersedes", resolved=True, target=story["title"],
                                                       line_id=first["loc"]["line_id"])], "wrong correction target")
            source = story["source"]
            require(reason["sources"] == [dict(target=source["title"], resolved=True)], "unresolved inference")
            evidence = call(reader, "read", dict(found, note=reason["sources"][0]["target"]))
            check_scope(actor, hidden, [evidence], denied)
            checksum = "sha256:" + hashlib.sha256(source["text"].encode()).hexdigest()
            require(evidence["text"] == source["text"]
                    and evidence["loc"] == dict(vault=visible, note=source["note"], checksum=checksum) and any(
                        e["from"] == reason["loc"] and e["to"] == evidence["loc"] for e in links["edges"]),
                    "missing checklist evidence")
            answers.append(evidence)
    return snapshots


def exercise(machine, story, new, old=None):
    machine.install(old or new)
    note = dict(vault=story["vault"], note=story["note"])
    receipts, team = seed(machine, story, note)
    control = recall(machine, story, note, receipts, team)
    if old:
        original = machine.digest()
        machine.install(new)
        require(machine.digest() != original, "still running the original")
        sync(machine)
        require(recall(machine, story, note, receipts, team) == control, "changed citations on upgrade")
    race(machine, note, story, receipts)
    sync(machine)
    before = recall(machine, story, note, receipts, team)

    # All processes stopped. Restore the entire working trees, including
    # uncommitted files and both author and write records, into an empty root.
    root = machine.root
    restored = root.with_name("restored")
    restored.mkdir()
    shutil.copy2(root / "exograph.toml", restored)
    shutil.copytree(root / "vaults", restored / "vaults")
    shutil.rmtree(root)
    machine.root = restored
    sync(machine)
    require(recall(machine, story, note, receipts, team) == before, "changed citations on restore")


def check_target(machine, target):
    # A runnable but mislabeled archive (e.g. under Rosetta) is no evidence
    # for the native build. Linux releases also promise static linking.
    info = machine.run("file", "-b", machine.bin)
    if target.endswith("-musl"):
        arch = "x86-64" if target.startswith("x86_64") else "aarch64"
        require(info.startswith("ELF ") and arch in info
                and ("statically linked" in info or "static-pie linked" in info), f"{target}: {info}")
    else:
        arch = "x86_64" if target.startswith("x86_64") else "arm64"
        require(info.startswith("Mach-O ") and arch in info, f"{target}: {info}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True, help="directory with archive, install.sh and SHA256SUMS")
    ap.add_argument("--original", type=Path, required=True, help="directory with the v0.1.0 archive")
    ap.add_argument("--name", required=True, help="release name from packaging/version.sh --name")
    ap.add_argument("--target", required=True, choices=sorted(install.ORIGINAL_SUMS))
    args = ap.parse_args()
    require(args.target == install.this_target(), "release target does not match this machine")
    story = replay(REPLAY)
    version = REPO / "packaging/version.sh"
    subprocess.run([version, "--check", args.name], check=True)
    with tempfile.TemporaryDirectory(prefix="release-handoff-") as tmp:
        base = Path(tmp).resolve()
        old = install.original_release(base / "old", args.original)
        new = install.Release(base / "new", args.name, subprocess.check_output([version], text=True).strip())
        new.files.mkdir(parents=True)
        for name in [new.archive, "install.sh", "SHA256SUMS"]:
            shutil.copyfile(args.release / name, new.files / name)
        require(f'SCRIPT_VERSION="{args.name}"' in (new.files / "install.sh").read_text().splitlines(),
                "expected the versioned release installer")
        fresh = install.Machine(base / "fresh")
        exercise(fresh, story, new)
        check_target(fresh, args.target)
        exercise(install.Machine(base / "upgrade"), story, new, old)
        demo(fresh, story)
        digest = fresh.digest()
    print(json.dumps(dict(result="PASS", target=args.target, release=args.name,
                          binary_sha256=digest, original=install.ORIGINAL, replay=story["version"])))


if __name__ == "__main__":
    main()
