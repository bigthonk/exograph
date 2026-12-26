#!/usr/bin/env python3
"""Can another installed client recover a corrected decision by its old wording?"""
import argparse
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import re
import sys
import tempfile

from clients import Client, Home, REPO, RESOLVER, require

CLIENTS = ("claude-code", "codex")
PROJECT = "example.test/farm/deliveries"
TEAM = "team/farm"
NOTE = "decisions/deliveries.md"
QUERY = "orchard pickup"
OLD = "Schedule the orchard pickup for Monday"
REASON = "the van is available"
NEW = "Collect the crates on Friday"
OTHER = "Collect the crates on Wednesday"
PRIVATE = "locker key"
CANARY = "VioletPine742"
SOURCE = "sources/revision.md"
PASSAGE = f"m2 mira: {NEW} because the cold store opens then."
CAPTURE = REPO / "examples/dev-memory"


@contextmanager
def stage(name):
    try:
        yield
    except Exception as error:
        raise RuntimeError(f"{name} failed: {error}") from error
    print(f"  ok  {name}")


def setup(home, binary, root, writer, reader):
    print(home.run(binary, "--version").strip(), f"Python {sys.version.split()[0]}",
          home.run("git", "--version").strip())
    repo = home.path / "deliveries"
    home.run("git", "init", "-q", "-b", "main", repo)
    (repo / "README.md").write_text("# Farm deliveries\n")
    home.run("git", "-C", repo, "add", "README.md")
    home.run("git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.test",
             "commit", "-qm", "Start deliveries")
    vault = root / "vaults" / TEAM
    (vault / "sources").mkdir(parents=True)
    (vault / "sources/plan.md").write_text(f"# Farm plan\n\nm1 alex: {OLD} because {REASON}.\n")
    (vault / SOURCE).write_text(f"# Revised plan\n\nm1 mira: Cancel the van.\n{PASSAGE}\n")
    (root / "exograph.toml").write_text(f"""schema = 2
organisation = "farm"
[people.alex]
teams = ["farm"]
[people.blair]
teams = ["farm"]
[people.mira]
teams = ["farm"]
[agents.{writer.name}]
owner = "person:alex"
[agents.{reader.name}]
owner = "person:blair"
[[repo]]
url = {json.dumps(repo.as_uri())}
id = "{PROJECT}"
refs = ["main"]
""")
    home.run(binary, "sync", "--root", root)
    for client in writer, reader:
        client.install(binary, root)


def capture(writer, root, binary, shared):
    config = writer.path / ".exograph-dev.json"
    config.write_text(json.dumps(dict(project=PROJECT, root=str(root), binary=str(binary),
                                      person=writer.chain[0], agent=writer.chain[1], capture="ask")))
    claim = dict(category="decision", provenance="stated")
    options = ["--config", config]
    if shared:
        claim.update(text=OLD, because=REASON, sources=[dict(title="Farm plan", at="m1", quote=OLD)])
        options += ["--share", TEAM]
    else:
        claim.update(text=f"Store the {PRIVATE} under {CANARY}", unsourced="private instruction")
    data = json.dumps(dict(note=NOTE, title="Deliveries", claims=[claim]))
    preview = writer.run(sys.executable, CAPTURE / "check.py", *options, data=data)
    codes = re.findall(r"save\.py ([0-9a-f]{16})\b", preview)
    require(len(codes) == 1 and claim["text"] in preview, "no matching preview")
    saved = writer.run(sys.executable, CAPTURE / "save.py", codes[0], *options, data=data)
    require(saved.startswith("Saved, and read back:") and claim["text"] in saved, "capture readback failed")
    line, = re.findall(r" \^([0-9a-f]{12})\n", saved)
    return line


def human(home, binary, root, person, category, action, target):
    line = dict(category=category, text=f"{action} [[{NOTE}#^{target}]]", provenance="stated")
    if category == "supersedes":
        line["sources"] = [dict(title="Revised plan", at="m2")]
    else:
        line["unsourced"] = "loading crew meeting"
    caller = (binary, "call", "--root", root, "--as", person)
    address = dict(note=NOTE, vault=TEAM)
    before = json.loads(home.run(*caller, "read", json.dumps(address)))
    args = dict(address, observations=[line], verbosity="detailed",
                expected_checksum=before["loc"]["checksum"])
    result = json.loads(home.run(*caller, "note_append", json.dumps(args)))
    require(result["author"]["chain"] == [person] and result["author"]["kind"] == "human"
            and not result.get("unresolved"), f"{category} was not recorded as requested")
    written, = result["written"]
    return written, result["text"][0]


def key(line_id):
    return f"{TEAM}:{NOTE}#^{line_id}"


def search(reader, query):
    page = reader.call("search", query=query, scope=["notes"], verbosity="detailed")
    require(page["more"] is False and TEAM in page["vaults"] and "person/blair" in page["vaults"]
            and not any(page.get(k) for k in ("partial", "unindexed", "match", "cut", "skipped")),
            "incomplete search")
    return page["hits"]


def retrieved(reader, old, correction):
    hits = [h for h in search(reader, QUERY) if h["loc"].get("line_id") == old
            and h["loc"]["vault"] == TEAM and h["loc"]["note"] == NOTE]
    require(len(hits) == 1, "old wording did not find the saved line")
    link, = hits[0]["superseded_by"]
    require(link["lines"] == [correction["line"]] * 2
            and link["line_id"] == correction["line_id"] and link["note"] == NOTE
            and link["vault"] == TEAM, "search did not point to the correction")
    return link


def resolved(answer, writer_chain, old, correction):
    require(answer["state"] == "current", f"expected current, got {answer['state']} ({answer['reason']})")
    current, = answer["current"]
    previous, = answer["previous"]
    require(previous["id"] == key(old) and f"{OLD} (reason: {REASON})" in previous["quote"]
            and previous["by"]["chain"] == writer_chain and previous["ended"]["how"] == "replaced"
            and previous["has_source"] and previous["sources"][0]["target"] == "Farm plan",
            "original sourced decision missing from history")
    require(current["id"] == key(correction["line_id"]) and NEW in current["quote"]
            and current["provenance"] == "stated" and current["by"]["chain"] == ["person:mira"]
            and current["by"]["kind"] == "human" and current["replaces"] == [previous["id"]]
            and previous["replaced_by"] == [current["id"]], "wrong action, author or replacement")
    return current


def cite(reader, receipt, link, quote):
    require(receipt["quote"] == quote and receipt["line"] == link["lines"][0]
            and all(receipt[k] == link[k] for k in ("vault", "note", "checksum")),
            "correction location or quote differs from write and search")
    source, = receipt["sources"]
    require(receipt["has_source"] and source["resolved"] and source["target"] == "Revised plan"
            and source["at"] == "m2" and source["file"], "correction lacks a resolved citation")
    loc = source["file"]
    read = reader.call("read", vault=loc["vault"], note=loc["note"])
    require(loc["vault"] == TEAM and loc["note"] == SOURCE and not read["truncated"]
            and all(read["loc"][k] == loc[k] for k in ("vault", "note", "checksum"))
            and PASSAGE in read["text"].splitlines(), "cited passage or version does not match")
    print(f"  {receipt['id']} {receipt['quote']}")
    print(f"  {loc['vault']}/{loc['note']} @{source['at']} - {PASSAGE}")


def journey(base, binary, sender, receiver, broken):
    print(f"{sender} -> {receiver}")
    with stage("setup"):
        home = Home(base / "admin")
        root = base / "memory"
        writer = Client(base, sender, "alex")
        reader = Client(base, receiver, "blair")
        reader.reject = (CANARY, "person/alex")
        setup(home, binary, root, writer, reader)
    with ExitStack() as sender_session:
        with stage("capture"):
            call = sender_session.enter_context(writer.session(RESOLVER))
            old = capture(writer, root, binary, shared=True)
            private = capture(writer, root, binary, shared=False)
            initial = call("resolve", query=QUERY)
            original, = initial["current"]
            require(initial["state"] == "current" and original["id"] == key(old)
                    and OLD in original["quote"], "initial decision missing")
            control = call("resolve", query=PRIVATE)
            secret, = control["current"]
            require(control["state"] == "current" and secret["vault"] == "person/alex"
                    and secret["id"] == f"person/alex:{NOTE}#^{private}" and CANARY in secret["quote"],
                    "owner cannot recover the private canary")
        with stage("human correction"):
            correction, quote = human(home, binary, root, "person:mira", "supersedes", NEW, old)
        with stage("sender shutdown"):
            sender_session.close()
    with stage("retrieval"):
        link = retrieved(reader, old, correction)
    with ExitStack() as receiver_session:
        with stage("resolver launch"):
            if broken:
                reader.break_path()
            resolve = receiver_session.enter_context(reader.session(RESOLVER))
        with stage("resolution"):
            answer = resolve("resolve", query=QUERY)
            current = resolved(answer, writer.chain, old, correction)
            receiver_session.close()
    with stage("citation"):
        cite(reader, current, link, quote)
    with stage("private search"):
        require(search(reader, PRIVATE) == [], "private query returned search hits")
    with stage("privacy"):
        hidden = reader.call("resolve", query=PRIVATE)
        require(hidden["state"] == "unknown" and hidden["reason"] == "no_evidence"
                and not any(hidden[k] for k in ("leads", "current", "previous", "undated",
                                                "unconfirmed", "upcoming")), "private query returned evidence")
    with stage("conflict"):
        rival, objection = human(home, binary, root, "person:alex", "contradiction", OTHER, correction["line_id"])
        answer = reader.call("resolve", query=QUERY)
        require(answer["state"] == "disputed" and answer["reason"] == "contradiction"
                and len(answer["current"]) == 2
                and {row["id"]: row["quote"] for row in answer["current"]}
                == {current["id"]: quote, key(rival["line_id"]): objection},
                "unresolved disagreement did not retain both alternatives")
    for client in writer, reader:
        print(f"  {client.name} ({len(client.calls)} calls) " + ", ".join(client.calls))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--break-client", choices=CLIENTS, help="break this receiver's resolver path")
    args = parser.parse_args()
    try:
        for sender, receiver in (CLIENTS, CLIENTS[::-1]):
            if args.break_client and args.break_client != receiver:
                continue
            with tempfile.TemporaryDirectory() as tmp:
                journey(Path(tmp).resolve(), args.binary.resolve(), sender, receiver, args.break_client)
    except RuntimeError as error:
        sys.exit(f"FAIL {sender} -> {receiver}: {error}")
    print("PASS")


if __name__ == "__main__":
    main()
