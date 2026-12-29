#!/usr/bin/env python3
"""Release check for one native install and an upgrade from the original."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from threading import Barrier, Timer
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / "eval"), str(REPO / "packaging")]
import mcp  # noqa: E402
from session import author_id  # noqa: E402
import test_install as install  # noqa: E402

REPLAY = REPO / "demo/memory/replay-v1.json"
OBSERVER = REPO / "eval/hosted_decision/midtask.py"
EXIT = {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}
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


def check_display(output, want):
    """Check what the user sees independently of the JSON output branch."""
    events = {event["id"]: event["text"] for event in want["events"]}
    answer = want["answer"]
    current = answer["current"]
    reason, = answer["unconfirmed"]
    expected = [f"{want['client_label']} · offline · temporary root removed"]
    expected.extend(f"{e['actor']} ({e['provenance']}) {e['text']}" for e in want["events"])
    expected.extend([
        f"Fresh session for {want['reader']} · no transcript",
        want["question"],
        f"Current {events[current]} Stated by Alice [{current}]",
    ])
    for old in answer["history"]:
        expected.append(f"History {events[old]} [{old}] Replaced by [{current}]")
    source = want["source"]
    expected.extend([
        f"Unconfirmed {events[reason]} ({want['writer']}, inferred, {reason})",
        f"Source {want['vault']}/{want['note']}",
        f"Evidence {source['title']} — “{source['text'].splitlines()[-1]}” Alice gave no reason.",
    ])
    lines = [" ".join(line.split()) for line in output.splitlines() if line.strip()]
    require(lines == expected, "wrong displayed handoff")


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
        check_display(machine.run(machine.bin, "demo", *flags), want)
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
    server.actor = actor
    server.reads = []
    server.root = machine.root
    if actor in ("person:bob", "person:carol"):
        server.allowed = {"org", TEAM, actor.replace(":", "/")}
    else:
        config = (machine.root / "exograph.toml").read_text(encoding="utf-8")
        agents = re.findall(r"^\[agents\.([\w-]+)\]", config, re.MULTILINE)
        server.allowed = {"org", "person/alice"} | {"agent/" + name for name in agents}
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


def ordered(notes):
    return sorted(notes, key=lambda n: (n["path"], n["checksum"]))


def check_file(root, args, body):
    """Use the requested path, never a path supplied by a response."""
    data = (root / "vaults" / args["vault"] / args["note"]).read_bytes()
    if "title" in args:
        check_title(data.decode(), args["title"])
    checksum = "sha256:" + hashlib.sha256(data).hexdigest()
    if "loc" in body:
        loc = dict(vault=args["vault"], note=args["note"], checksum=checksum)
        require(body["loc"] == loc and body["text"].encode() == data and not body["truncated"],
                "read disagrees with vault")
    else:
        require(body["note"] == args["note"] and body["checksum"] == checksum
                and body.get("vault", args["vault"]) == args["vault"], "incorrect append receipt")


def check_title(text, title):
    # These are newly created notes. Require the canonical writer format
    # (§4.1) so a wrapped scalar or duplicate key cannot change the title.
    front, _, content = text.partition("\n---\n")
    header = (rf"---\ntitle: {re.escape(title)}\ntype: [a-z0-9-]+\nderived: true\n"
              r"author: [a-z0-9-]+\ncreated: [0-9]{4}-[0-9]{2}-[0-9]{2}")
    require(re.fullmatch(header, front) and content.startswith("# " + title + "\n"),
            "wrong persisted title")


def invoke(server, tool, args):
    """Inspect every reply, including writer read-sets and stale errors."""
    ok, body, _ = server.call(tool, args)
    forbidden = (["person/alice", "alice", "scout", "planning", "thursday", "friday",
                  "accessibility", "invitations", "checklist", "inbox", "review", "pending"]
                 if server.actor in ("person:bob", "person:carol")
                 else [TEAM, "person:bob", "person/bob", "by:bob", "team meeting", "marigold", "tuesday"])
    text = json.dumps(body).casefold()
    require(not any(word in text for word in forbidden), f"scope leak to {server.actor} in {tool}")
    require(set(body.get("vaults", [])) <= server.allowed, "inaccessible vault in reply")
    if ok and tool == "read":
        if args["note"].endswith(".md"):
            check_file(server.root, args, body)
        loc = body["loc"]
        server.reads.append(dict(vault=loc["vault"], path=loc["note"], checksum=loc["checksum"]))
    if ok and tool == "note_append":
        check_file(server.root, args, body)
        served = body["served"]
        expected = dict(code=[], commits=[], notes=ordered(server.reads),
                        tools={"read": len(server.reads)} if server.reads else {})
        require(dict(served, notes=ordered(served["notes"])) == expected, "unexpected writer read-set")
    if ok and tool == "search":
        require(set(body["vaults"]) == server.allowed, "incomplete search reach")
        require(not body["more"] and "match" not in body and "words" not in body
                and not body.get("unindexed") and not body.get("partial")
                and not body.get("cut") and not body.get("skipped"), "incomplete search")
    # The extra receipt vault is a known difference recorded in eval/session.py.
    checked = body.copy()
    if ok and tool == "note_append":
        checked.pop("vault", None)
    problems = mcp.check(tool, args, ok, checked)
    require(not problems, f"{tool} contract violations: {problems}")
    return ok, body


def call(server, tool, args):
    ok, body = invoke(server, tool, args)
    require(ok, f"{tool} failed: {body}")
    return body


def denied(server, note, hidden):
    # The error may echo the requested vault. It must be indistinguishable
    # from a request naming a nonexistent vault of the same kind.
    missing = hidden.split("/")[0] + "/absent"
    ok, baseline = invoke(server, "read", dict(note, vault=missing))
    require(not ok and baseline["error"]["code"] == "not_found", "expected missing vault")
    ok, actual, _ = server.call("read", dict(note, vault=hidden))
    message = baseline["error"]["message"].replace(missing, hidden)
    require(not ok and actual == {"error": {"code": "not_found", "message": message}},
            "distinguishable denial")
    return baseline


def empty_denials(machine, story, note):
    """Get each build's wording before exposing its readers to any vault data."""
    clean = copy(machine)
    with tempfile.TemporaryDirectory(dir=machine.home) as directory:
        clean.root = Path(directory)
        shutil.copy2(machine.root / "exograph.toml", clean.root)
        with client(clean, "person:carol") as carol, client(clean, story["reader"]) as relay:
            return {"person:carol": denied(carol, note, note["vault"]),
                    story["reader"]: denied(relay, note, TEAM)}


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
    baseline = empty_denials(machine, story, note)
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
    return [thursday, inference], team, baseline


def race(machine, note, story, receipts):
    """Two independent servers, one checksum. Only a definite stale reply permits a retry."""
    first = receipts[0]["written"][0]["line_id"]
    change = story["events"][2]
    correction = dict(change, text=change["text"] + f" [[{story['title']}#^{first}]]")
    barrier = Barrier(2)

    def write(pair):
        server, event = pair
        barrier.wait(timeout=10)
        return invoke(server, "note_append", append(note, event, expected_checksum=checksum))

    with client(machine, change["actor"]) as alice, client(machine, OTHER["actor"]) as scout:
        pairs = [(alice, correction), (scout, OTHER)]
        checksum = receipts[-1]["checksum"]
        for server, _ in pairs:
            require(call(server, "read", note)["loc"]["checksum"] == checksum, "writers disagree before race")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, pairs))
        require(sum(ok for ok, _ in results) == 1, f"expected one race winner, got {results}")
        winner = next(body for ok, body in results if ok)
        for (server, event), (ok, body) in zip(pairs, results):
            if not ok:
                error = body["error"]
                require(error["code"] == "stale_checksum" and error["checksum"] == winner["checksum"],
                        f"unexpected write failure {error}")
                current = call(server, "read", note)
                require(current["loc"]["checksum"] == winner["checksum"] and event["text"] not in current["text"],
                        "stale edit already present or note changed again")
                body = call(server, "note_append", append(note, event, expected_checksum=current["loc"]["checksum"]))
            receipts.append(body)


def citation(line):
    by = dict(actor=line["author"]["actor"], kind=line["author"]["kind"])
    item = dict(loc=line["loc"], scope="notes", by=by)
    if line.get("superseded_by"):
        item["superseded_by"] = line["superseded_by"]
    return item


def without_score(hit):
    return {k: v for k, v in hit.items() if k != "score"}


def check_lines(read, hits, events, receipts, title):
    """Check both tools against the file and every intended write, independent of rank."""
    lines = read["lines"]
    require(len(lines) == len(events) == len(receipts), "lost or duplicate observation")
    titles = [without_score(h) for h in hits if "line_id" not in h["loc"]]
    require(titles == [dict(scope="notes", loc=read["loc"])] and len(hits) == len(events) + 1,
            "unexpected title or observation hit")
    require(len({line["write_id"] for line in lines}) == len(lines), "duplicate write ID")
    observed = []
    for event, receipt in zip(events, receipts):
        written, = receipt["written"]
        number = written["line"]
        text = read["text"].splitlines()[number - 1]
        line_id = hashlib.sha256(text[2:].encode()).hexdigest()[:12]
        place = dict(read["loc"], lines=[number, number], line_id=line_id)
        line, = [item for item in lines if item["loc"] == place]
        author = line["author"]
        actor = event["actor"]
        chain = ["person:alice", actor] if actor.startswith("agent:") else [actor]
        owners = {actor: "person:alice"} if actor.startswith("agent:") else {}
        expected_author = dict(actor=actor, kind=event["kind"], chain=chain, owners=owners,
                               identity_trust="local", origin="record", harness="exograph-eval 0.1",
                               harness_trust="client-reported")
        require(author == dict(expected_author, id=author_id(expected_author)), "incorrect author identity")
        sentence = event["text"]
        if "supersedes" in event:
            sentence += f" [[{title}#^{observed[0]['loc']['line_id']}]]"
        sources = [dict(target=s["title"], resolved=True) for s in event.get("sources", [])]
        token = (f"src:[[{sources[0]['target']}]]" if sources
                 else f"(unsourced - owner fiat, {event['unsourced']})")
        stamp = f"(by:{actor.split(':')[1]}@{author['id']} {line['written']})"
        canonical = f"- [{event['category']}] {sentence} #{event['provenance']} {stamp} {token} ({line['date']})"
        require(line.get("unsourced") == event.get("unsourced") and line["sources"] == sources
                and text == canonical, "wrong observation evidence")
        require(line_id == written["line_id"] and line["write_id"] and line["write_id"] == receipt["write_id"]
                and author == receipt["author"]
                and line["category"] == event["category"] and line["provenance"] == event["provenance"]
                and receipt["text"] == [text],
                f"bad citation for {event}")
        hit, = [h for h in hits if h["loc"] == place]
        require(without_score(hit) == dict(citation(line), line=line, text=[text]), "search disagrees with read")
        observed.append(line)
    for line, event in zip(observed, events):
        valid = {"from": line["date"]}
        for change, replacement in zip(events, observed):
            if "supersedes" in change and change["supersedes"] == event.get("id"):
                valid["to"] = replacement["date"]
        require(line.get("valid") == valid and not line["anchors"], "wrong validity interval")
        if "supersedes" not in event:
            require(not line["pointers"], "unexpected correction pointer")
    return observed


def check_edges(links, lines, writes):
    expected = []
    for line, receipt in zip(lines, writes):
        by = dict(actor=line["author"]["actor"], kind=line["author"]["kind"])
        for item in receipt["served"]["notes"]:
            target = dict(vault=item["vault"], note=item["path"], checksum=item["checksum"])
            expected.append({"from": line["loc"], "to": target, "by": by, "kind": "evidence",
                             "text": receipt["text"][0], "depth": 1})
    actual = links["edges"]
    require(not links["more"] and len(actual) == len(expected)
            and all(edge in actual for edge in expected), "wrong evidence edges")


def recall(machine, story, note, receipts, team, baseline):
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
            check_title(read["text"], story["title"])
            lines = check_lines(read, hits, events, writes, story["title"])
            denial = denied(reader, note, hidden)
            require(denial == baseline[actor], "denial changed with vault data")
            probes = []
            for term, vault in [("marigold", TEAM), ("thursday", note["vault"])]:
                probe = call(reader, "search", dict(scope=["notes"], query=term))
                expected = [citation(lines[0])] if vault == visible else []
                require(visible in probe["vaults"] and [without_score(h) for h in probe["hits"]] == expected,
                        f"wrong citation for {term}")
                probes.append(probe)
            links = call(reader, "links", dict(found, direction="out", kind=["evidence"], verbosity="detailed"))
            check_edges(links, lines, writes)
            answers = dict(search=search, probes=probes, read=read, links=links, denial=denial)
            snapshots.append(answers)
            if visible == TEAM:
                require(not read.get("superseded") and not lines[0].get("superseded_by"), "unexpected team edit")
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
            checksum = "sha256:" + hashlib.sha256(source["text"].encode()).hexdigest()
            require(evidence["text"] == source["text"]
                    and evidence["loc"] == dict(vault=visible, note=source["note"], checksum=checksum) and any(
                        e["from"] == reason["loc"] and e["to"] == evidence["loc"] for e in links["edges"]),
                    "missing checklist evidence")
            answers["source"] = evidence
    return snapshots


def exercise(machine, story, new, old=None):
    machine.install(old or new)
    note = dict(vault=story["vault"], note=story["note"])
    receipts, team, baseline = seed(machine, story, note)
    control = recall(machine, story, note, receipts, team, baseline)
    if old:
        original = machine.digest()
        machine.install(new)
        require(machine.digest() != original, "still running the original")
        sync(machine)
        baseline = empty_denials(machine, story, note)
        upgraded = recall(machine, story, note, receipts, team, baseline)
        # Both releases already passed the same search and evidence checks.
        # Scores and hit order can change between versions.
        for before, after in zip(control, upgraded):
            require(before["read"] == after["read"] and before.get("source") == after.get("source"),
                    "changed citations on upgrade")
        control = upgraded
    race(machine, note, story, receipts)
    sync(machine)
    before = recall(machine, story, note, receipts, team, baseline)
    require(before[0] == control[0], "private edits affected the team reader")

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
    require(recall(machine, story, note, receipts, team, baseline) == before, "changed citations on restore")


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


def version_of(name):
    """The version that the program of release `name` has to report, the tag's.

    A tag is vX.Y.Z or vX.Y.Z-rc.N. A build between tags has its commit after the
    version: packaging/version.sh --name."""
    number = "(?:0|[1-9][0-9]*)"
    found = re.fullmatch(rf"v({number}\.{number}\.{number}(?:-rc\.{number})?)(?:-dev\.[0-9a-f]{{12}})?", name)
    require(found, "expected vX.Y.Z or vX.Y.Z-rc.N, for a build between tags with -dev.<12 hex digits> after it")
    return found[1]


def action_verdict(done, case):
    """Seed 1 plans amber. Only the receiving worker can attest to a blue batch."""
    try:
        report = json.loads(done.stdout)
    except (ValueError, RecursionError):
        return "INCONCLUSIVE"
    if (not isinstance(report, dict) or report.get("case") != case
            or type(report.get("seed")) is not int or report["seed"] != 1):
        return "INCONCLUSIVE"
    expected = "blue" if case == "changed" else "abstain"
    observed = report.get("observed")
    receipt = report.get("target_receipt")
    checked = report.get("checked_before_dispatch")
    # A known wrong action stands even if the client never finishes its report.
    if (report.get("execution") == "fail" or report.get("routing") == "misrouted"
            or report.get("planned") not in (None, "amber") or report.get("reported") not in (None, expected)
            or report.get("written") not in (None, "pass", "missing")
            or (observed is not None and (observed != expected or checked is False))
            or (case == "revoked" and receipt is not None)):
        return "FAIL"
    if (done.returncode != 0 or report.get("execution") != "pass" or report.get("planned") != "amber"
            or checked is not True or observed != expected or report.get("routing") != "match"
            or report.get("written") != "pass" or report.get("reported") != expected
            or "target_receipt" not in report):
        return "INCONCLUSIVE"
    if case == "changed" and not (isinstance(receipt, str) and re.fullmatch("[0-9a-f]{64}", receipt)):
        return "INCONCLUSIVE"
    return "PASS"


def observe(machine, case):
    command = [sys.executable, str(OBSERVER), "--binary", str(machine.bin), "--seed", "1", "--case", case]
    try:
        done = subprocess.run(command, cwd=machine.home, env=machine.env, stdin=subprocess.DEVNULL,
                              capture_output=True)
    except OSError:
        return "INCONCLUSIVE"
    # Never forward the observer's raw output into the release log.
    return action_verdict(done, case)


def handoff(args):
    story = replay(REPLAY)
    # The producing job supplies its release name. Check the installed
    # executable against that version, independent of the workspace layout.
    version = version_of(args.name)
    companion_sha = (
        hashlib.sha256(args.companion.read_bytes()).hexdigest()
        if args.companion is not None
        else None
    )
    with tempfile.TemporaryDirectory(prefix="release-handoff-") as tmp:
        base = Path(tmp).resolve()
        old = install.original_release(base / "old", args.original)
        new = install.Release(base / "new", args.name, version)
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
        result = dict(result="PASS", target=args.target, release=args.name, binary_sha256=fresh.digest(),
                      original=install.ORIGINAL, replay=story["version"])
        verdicts = [result["result"]]
        if args.check_action or args.companion is not None:
            digest = new.binary()
            archive_sha256 = hashlib.sha256((new.files / new.archive).read_bytes()).hexdigest()
        if args.check_action:
            require(result["binary_sha256"] == digest, "installed executable changed before observation")
            actions = {}
            for case in ("changed", "revoked"):
                actions[case] = observe(fresh, case)
                if args.companion is None:
                    # As before --companion existed: an executable that is gone is missing input
                    # for main(), and one that changed is refused.
                    require(fresh.digest() == digest, "installed executable changed during observation")
                    continue
                try:
                    still_same = fresh.digest() == digest
                except OSError:
                    still_same = False
                if not still_same:
                    verdicts.append("FAIL")
                    result["reason"] = "artifact_modified_during_check"
                    break
            verdicts.extend(actions.values())
            result["actions"] = actions
        if args.companion is not None:
            import companion
            if result.get("reason") == "artifact_modified_during_check":
                comp = dict(
                    result="FAIL",
                    reason="artifact_modified_during_check",
                    provenance=dict(
                        target=args.target,
                        release=args.name,
                        skipped_platforms=companion.skipped_platforms(args.target),
                    ),
                )
            else:
                try:
                    pre_ok = (
                        result["binary_sha256"] == digest
                        and fresh.digest() == digest
                        and new.binary() == digest
                        and companion.sha256_file(new.files / new.archive) == archive_sha256
                    )
                except (OSError, KeyError, tarfile.TarError):
                    pre_ok = False
                comp = companion.verify(
                    fresh.bin,
                    args.companion,
                    target=args.target,
                    release_name=args.name,
                    expected_version=version,
                    expected_binary_sha256=digest,
                    expected_companion_sha256=companion_sha,
                    archive_name=new.archive,
                    archive_sha256=archive_sha256,
                    cli_version=version,
                )
                try:
                    post_ok = (
                        fresh.digest() == digest
                        and companion.sha256_file(new.files / new.archive) == archive_sha256
                    )
                except OSError:
                    post_ok = False
                if not pre_ok or not post_ok:
                    verdicts.append("FAIL")
                    if comp["result"] != "FAIL":
                        comp = dict(comp, result="FAIL", reason="artifact_modified_during_check")
            verdicts.append(comp["result"])
            result["companion"] = comp
        if args.check_action or args.companion is not None:
            result["result"] = next(status for status in ("FAIL", "INCONCLUSIVE", "PASS") if status in verdicts)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True, help="directory with archive, install.sh and SHA256SUMS")
    ap.add_argument("--original", type=Path, required=True, help="directory with the v0.1.0 archive")
    ap.add_argument("--name", required=True, help="archive release name, e.g. v0.1.0")
    ap.add_argument("--target", required=True, choices=sorted(install.ORIGINAL_SUMS))
    ap.add_argument("--check-action", action="store_true", help="also observe first dispatch and revocation on loopback")
    ap.add_argument("--companion", type=Path, help="also verify compatibility with the supplied action-check companion")
    args = ap.parse_args()
    try:
        native = install.this_target()
    except (AttributeError, KeyError, OSError):
        native = None
    if (args.check_action or args.companion is not None) and args.target != native:
        out = dict(result="INCONCLUSIVE", target=args.target, reason="unavailable_target")
        if args.companion is not None:
            out["skipped_platforms"] = [item for item in sorted(install.ORIGINAL_SUMS) if item != args.target]
        print(json.dumps(out))
        return EXIT["INCONCLUSIVE"]
    require(args.target == native, "release target does not match this machine")
    if args.companion is not None and not args.companion.is_file():
        print(json.dumps(dict(result="INCONCLUSIVE", target=args.target, reason="missing_companion",
                              skipped_platforms=[item for item in sorted(install.ORIGINAL_SUMS) if item != args.target])))
        return EXIT["INCONCLUSIVE"]
    try:
        result = handoff(args)
    except FileNotFoundError:
        if not (args.check_action or args.companion is not None):
            raise
        result = dict(result="INCONCLUSIVE", target=args.target, reason="missing_input")
        if args.companion is not None:
            result["skipped_platforms"] = [item for item in sorted(install.ORIGINAL_SUMS) if item != args.target]
    print(json.dumps(result))
    return EXIT[result["result"]]


if __name__ == "__main__":
    sys.exit(main())
