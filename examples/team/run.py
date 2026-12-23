#!/usr/bin/env python3
"""Two people, a team and two agents share one memory, and then one person leaves.

    python3 examples/team/run.py [--binary <exograph>] [--keep <new folder>]

No model takes part: the script makes the calls an assistant would make, against a real
`exograph serve`. Every session is a server process of its own that knows only the identity
it was started with. Between the three stages the script changes nothing but exograph.toml
(config/1-alone.toml, 2-team.toml, 3-alice-left.toml).

What each identity must see is written out below, from docs/CONTRACT.md 7.1 and 7.3 (and
7.8 rows 36 and 37 for refused writes), and not taken from the server. Exits 1 if anything differs.

Python 3.9 or later, standard library only. No network and no account. The root is
temporary unless --keep names a folder for it.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "eval"))
import mcp  # noqa: E402

START_WAIT = 10     # seconds a new root may answer `not_indexed`
SESSION = 60        # seconds before a server that does not answer is killed

# The callers: who the work is for, then who does it (contract 7.3).
ALICE = "person:alice"
ALICES = "person:alice > agent:alice-assistant"
SCRATCH = "agent:alice-assistant"               # the same agent, started without --for
BOB = "person:bob"
BOT = "agent:release-bot"
BOT_FOR_ALICE = "person:alice > agent:release-bot"
BOT_FOR_BOB = "person:bob > agent:release-bot"
WRONG = "person:bob > agent:alice-assistant"    # Bob with Alice's own assistant

# Every line written: the stage, the writer, the vault the call names (None: it names none),
# the vault the line must land in, the note, and the text.
LINES = {
    "alice's own": (1, ALICES, None, "person/alice", "notes/plans.md", "Ask Bob before proposing a day for deploys"),
    "bob's own": (2, BOB, None, "person/bob", "notes/plans.md", "Keep a checklist of my own for deploys"),
    "the decision": (2, ALICES, "team/platform", "team/platform", "decisions/deploys.md", "Deploys happen on Thursdays"),
    "bob's addition": (2, BOB, "team/platform", "team/platform", "decisions/deploys.md", "Deploys stop in the last week of a quarter"),
    "the bot's own": (2, BOT, None, "agent/release-bot", "notes/plans.md", "List the deploys of the week on Mondays"),
    "the bot for bob": (2, BOT_FOR_BOB, None, "person/bob", "notes/reminder.md", "Remind Bob of deploys on Wednesdays"),
    "assistant's own": (2, SCRATCH, None, "agent/alice-assistant", "notes/plans.md", "Check the calendar before suggesting deploys"),
    "bob's replacement": (4, BOB, "team/platform", "team/platform", "decisions/deploys.md", "Deploys move to Tuesdays"),
}

ALICE_READS = {"alice's own", "the decision", "bob's addition", "the bot's own", "assistant's own"}
BOB_READS = {"bob's own", "the bot for bob", "the decision", "bob's addition", "the bot's own"}
BOT_READS = {"the decision", "bob's addition", "the bot's own"}

NO_ALICE = "person:alice is not under [people]"
NO_BOB = "person:bob is not under [people]"
NO_BOT = 'agent "release-bot" is not listed under [agents]'
SUSPENDED = "agent:alice-assistant is suspended"

# What each caller sees when Alice is alone, with the team, and after she has left: a set of
# lines, or the reason its server does not start.
SEES = {
    ALICE: ({"alice's own"}, ALICE_READS, NO_ALICE),
    ALICES: ({"alice's own"}, ALICE_READS, NO_ALICE),
    SCRATCH: (set(), {"assistant's own"}, SUSPENDED),
    BOB: (NO_BOB, BOB_READS, BOB_READS),
    BOT: (NO_BOT, BOT_READS, BOT_READS),
    BOT_FOR_ALICE: (NO_BOT, ALICE_READS, NO_ALICE),
    BOT_FOR_BOB: (NO_BOB, BOB_READS, BOB_READS),
    WRONG: (NO_BOB, "an agent owned by a person acts only for that person", SUSPENDED),
}

# The vaults each caller may read, by the first in its chain, at the same three stages.
REACH = {
    ALICE: ({"person/alice", "org", "agent/alice-assistant"},
            {"person/alice", "org", "agent/alice-assistant", "team/platform", "agent/release-bot"}, None),
    SCRATCH: ({"agent/alice-assistant", "org"}, {"agent/alice-assistant", "org"}, None),
    BOB: (None,) + ({"person/bob", "org", "team/platform", "agent/release-bot"},) * 2,
    BOT: (None,) + ({"agent/release-bot", "org", "team/platform"},) * 2,
}

# Writes that must be refused and leave no trace: the stage, the caller and the vault.
REFUSED = [
    (1, ALICES, "team/platform"),           # there is no team yet
    (2, BOB, "person/alice"),
    (2, BOB, "agent/release-bot"),          # a member of the team that owns it reads it only
    (2, SCRATCH, "team/platform"),          # without --for it is not Alice's
    (3, BOB, "person/alice"),
    (3, BOT, "agent/alice-assistant"),
]

OWNERS = {"agent:alice-assistant": "person:alice", "agent:release-bot": "team:platform"}
CLIENT = ("simulated-client", "1")



def own_vault(chain):
    """Where a write goes that names no vault: to the first in the chain."""
    return chain.split(" > ")[0].replace(":", "/")


def flags(chain):
    """How `exograph serve` is told who is calling."""
    *earlier, actor = chain.split(" > ")
    return ["--as", actor] + [x for who in earlier for x in ("--for", who)]


class Session:
    """One server process, started as one caller."""

    def __init__(self, binary, root, chain):
        self.server = mcp.Server(binary, root, flags(chain))
        self.timer = threading.Timer(SESSION, self.server.proc.kill)
        self.timer.start()

    def __enter__(self):
        try:
            self.server.handshake(*CLIENT)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()
        self.timer.cancel()

    def call(self, tool, **args):
        deadline = time.monotonic() + START_WAIT
        while True:
            ok, body, _ = self.server.call(tool, args)
            if ok or body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                return ok, body
            time.sleep(0.1)

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok:
            raise RuntimeError("%s %s: %s" % (tool, args, body["error"]["message"]))
        return body


def refusal(binary, root, chain):
    """Why the server does not start for a caller. None when it does."""
    done = subprocess.run([binary, "serve", "--root", root] + flags(chain), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=SESSION)
    return done.stderr.strip() if done.returncode else None


def write(session, chain, vault, note, text, category="decision"):
    """Adds one line to a note, making the note if this caller finds none there."""
    entry = {"category": category, "text": text, "provenance": "stated", "unsourced": "invented for this example"}
    args = {"note": note, "observations": [entry]}
    if vault:
        args["vault"] = vault
    ok, there = session.call("read", note=note, vault=vault or own_vault(chain))
    if ok:
        args["expected_checksum"] = there["loc"]["checksum"]
    else:
        args["title"] = os.path.basename(note)[:-3].capitalize()
    return session.call("note_append", **args)


def names(place, answer):
    """The known lines that are anywhere in an answer about a vault's note. One that belongs
    elsewhere goes by both places, and so is no key of LINES."""
    text = json.dumps(answer)
    return {name if known[3:5] == place else "%s, at %s in %s" % (name, place[1], place[0])
            for name, known in LINES.items() if known[5] in text}


def told(place, answer, text):
    """What an answer about a note gives: the note's own lines, from its text alone, and the
    lines that belong elsewhere, from any of its fields. So a line of the note that is only
    quoted in another field does not count as given."""
    return names(place, text) & set(LINES), names(place, answer) - set(LINES)


def searched(session, detail, known):
    """The lines that one search of all a caller may read gives, and the vaults it names.
    `known` keeps which line each place is, for a concise search, which gives no text."""
    body = session.must("search", query="deploys", scope=["notes"], limit=50, verbosity=detail)
    if body["more"] or body.get("partial") or body.get("unindexed") or body.get("cut"):
        raise RuntimeError("the search was not complete")
    found, titles = set(), set()
    for hit in body["hits"]:
        loc = hit["loc"]
        place = loc["vault"], loc["note"]
        here, leaked = told(place, hit, hit.get("text"))
        found |= leaked
        if "line_id" not in loc:
            titles.add(place)
            continue
        if detail == "detailed":
            known[place, loc["line_id"]] = here
        else:
            here = known.get((place, loc["line_id"]), set())
        found |= here if len(here) == 1 else {"%s in %s" % place[::-1]}      # a hit is one line
    # A hit on a title alone is right only where the caller finds a line as well.
    found |= {"%s in %s" % place[::-1] for place in titles - {LINES[n][3:5] for n in found if n in LINES}}
    return found, set(body["vaults"])


def opened(session, detail):
    """The lines a caller reads by asking for each note by its vault and path."""
    found = set()
    for vault, note in {known[3:5] for known in LINES.values()}:
        ok, body = session.call("read", vault=vault, note=note, verbosity=detail)
        if ok:
            lines, leaked = told((vault, note), body, body["text"])
            found |= lines | leaked
            if not lines or body["loc"]["vault"] != vault or body["vaults"] != [vault]:
                found.add("%s in %s" % (note, vault))
            continue
        # Refused: as for a vault that is not there, and with nobody's line in it.
        nobody = vault.split("/")[0] + "/nobody"
        other = session.call("read", vault=nobody, note=note, verbosity=detail)[1]
        if names((vault, note), body) or body["error"]["code"] != "not_found" or json.loads(json.dumps(body).replace(vault, nobody)) != other:
            found.add("%s in %s (%s)" % (note, vault, body["error"]["message"]))
    return found


def seen(session):
    """What a caller sees, in each of the two forms of an answer: the lines it finds by a
    search, the vaults the search names, and the lines it reads. Whatever is wrong with an
    answer is among the lines, by its place, so that they differ from the expected."""
    known = {}
    return {detail: searched(session, detail, known) + (opened(session, detail),) for detail in ("detailed", "concise")}


def line(session, name="the decision"):
    """A line as a caller reads it, with its author's whole record. None when it is not where
    it should be, or when the answer has a line that belongs elsewhere."""
    _, _, _, vault, note, text = LINES[name]
    body = session.must("read", vault=vault, note=note, verbosity="detailed")
    here = [l for l in body["lines"] if text in body["text"].splitlines()[l["loc"]["lines"][0] - 1]]
    return here[0] if len(here) == 1 and names((vault, note), body) <= set(LINES) else None


def author(chain):
    """The record the server must keep of a writer, and its id (contract 7.5)."""
    actor = chain.split(" > ")[-1]
    kind = "ai" if actor.startswith("agent:") else "human"
    owners = {a: OWNERS[a] for a in chain.split(" > ") if a in OWNERS}
    harness = " ".join(CLIENT)
    fields = ["exograph-author/2", "kind=" + kind, "chain=" + chain,
              "owners=" + "; ".join("%s=%s" % pair for pair in owners.items()), "identity_trust=local",
              "model=", "model_trust=", "harness=" + harness, "harness_trust=client-reported"]
    ident = hashlib.sha256("".join(f + "\n" for f in fields).encode()).hexdigest()[:8]
    return {"id": ident, "kind": kind, "actor": actor, "chain": chain.split(" > "), "owners": owners,
            "identity_trust": "local", "harness": harness, "harness_trust": "client-reported", "origin": "record"}


def record_file(chain):
    """The file of a writer's record, but for the day it was made (contract 7.5)."""
    who = author(chain)
    return "\n".join(["---", "type: author", "id: " + who["id"], "kind: " + who["kind"], "actor: " + who["actor"],
                      "chain: " + chain, "owners: " + "; ".join("%s=%s" % pair for pair in who["owners"].items()),
                      "identity_trust: local", "harness: " + who["harness"], "harness_trust: client-reported",
                      "created: DAY", "---", ""])


def on_disk(root):
    """Every folder and file of every vault but git's own, the server's records included."""
    files = {}
    for folder, folders, names in os.walk(os.path.join(root, "vaults")):
        if ".git" in folders:
            folders.remove(".git")
        files[os.path.relpath(folder, os.path.join(root, "vaults")) + "/"] = b""
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, os.path.join(root, "vaults"))] = f.read()
    return files


def changed(before, now):
    return [p for p in sorted(set(before) | set(now)) if before.get(p) != now.get(p)]


def configure(root, name):
    shutil.copyfile(os.path.join(HERE, "config", name), os.path.join(root, "exograph.toml"))


def show(found):
    return ", ".join([n for n in LINES if n in found] + sorted(found - set(LINES))) or "nothing"


def run(binary, root, say=print):
    """Plays the three stages on an empty folder. Returns what differs from the expected."""
    problems = []

    def check(what, got, expected):
        if got != expected:
            problems.append("%s: got %s, expected %s" % (what, show(got), show(expected)) if isinstance(expected, set)
                            else "%s: got %r, expected %r" % (what, got, expected))

    def check_seen(what, forms, expected, vaults):
        for detail, (found, named, read) in forms.items():
            check("%s: what a %s search gives" % (what, detail), found, expected)
            check("%s: the vaults a %s search names" % (what, detail), named, vaults)
            check("%s: what a %s read gives" % (what, detail), read, expected)

    def write_stage(number):
        for name, (stage, chain, vault, lands, note, text) in LINES.items():
            if stage != number:
                continue
            with Session(binary, root, chain) as s:
                ok, body = write(s, chain, vault, note, text)
            if not ok:
                problems.append("%s: not written: %s" % (name, body["error"]["message"]))
                continue
            check("%s: the vault" % name, body["vault"], lands)
            check("%s: the author" % name, body["author"], author(chain))
            say("  %-16s %-38s %-12s -> %s" % (name, chain, "vault given" if vault else "no vault", body["vault"]))

    def refuse_stage(number):
        for stage, chain, vault in REFUSED:
            if stage != number:
                continue
            files, answers = on_disk(root), []
            nobody = vault.split("/")[0] + "/nobody"        # a vault that is not there at all
            with Session(binary, root, chain) as s:
                for target in (vault, nobody):
                    ok, body = s.call("note_append", vault=target, note="notes/refused.md", title="Refused", observations=[
                        {"category": "decision", "text": "Deploys", "provenance": "stated", "unsourced": "invented"}])
                    answers.append(("written", "") if ok else (body["error"]["code"], body["error"]["message"].replace(target, "VAULT")))
            code = answers[0][0]
            check("%s: a write to %s" % (chain, vault), code, "refused")
            check("%s: the refusal for %s and for a vault that is not there" % (chain, vault), answers[0], answers[1])
            check("%s: files changed by the write to %s" % (chain, vault), changed(files, on_disk(root)), [])
            say("  %-16s %-38s %-12s -> %s" % (code, chain, "vault given", vault))

    def look(stage):
        """Every caller in turn, each with a server of its own."""
        say("  %-38s sees" % "caller")
        for chain, stages in SEES.items():
            expected, why = stages[stage - 1], refusal(binary, root, chain)
            if isinstance(expected, str):
                if expected not in (why or ""):
                    problems.append("%s: must not start (%s), got %s" % (chain, expected, why or "a running server"))
                say("  %-38s %s" % (chain, "refused: " + expected if why else "STARTED"))
                continue
            if why:
                problems.append("%s: did not start: %s" % (chain, why))
                say("  %-38s refused" % chain)
                continue
            with Session(binary, root, chain) as s:
                me = s.must("status")["server"]
                found = seen(s)
            first, own = chain.split(" > ")[0], own_vault(chain)
            reach = REACH[first][stage - 1]
            check("%s: who it is" % chain, me["chain"], chain.split(" > "))
            check("%s: trust" % chain, me["identity_trust"], "local")
            check("%s: the vaults it may read" % chain, set(me["vaults"]), reach)
            check("%s: where a write goes" % chain, me["write_vaults"][0], own)
            check("%s: the vaults it may write to" % chain, set(me["write_vaults"]),
                  {v for v in reach if v == own or not v.startswith("agent/")})
            check_seen(chain, found, expected, reach)
            say("  %-38s %s" % (chain, show(found["detailed"][0])))

    say("1. Alice alone")
    configure(root, "1-alone.toml")
    write_stage(1)
    refuse_stage(1)
    say("")
    look(1)

    say("\n2. Bob, the team and its agent are added; every server is started again")
    configure(root, "2-team.toml")
    write_stage(2)
    refuse_stage(2)
    say("")
    look(2)

    say("\n3. Alice leaves")
    before = on_disk(root)
    record = "team/platform/.exograph/authors/%s.md" % author(ALICES)["id"]
    kept = re.sub(r"(?m)^created: \d{4}-\d\d-\d\d$", "created: DAY", before.get(record, b"").decode())
    kept = re.sub(r'(?m)^id: "(.*)"$', r"id: \1", kept)      # quoted when YAML would take it for a number
    check("her author record on disk", kept, record_file(ALICES))
    with Session(binary, root, BOB) as s:
        shared = line(s)
    if not shared:
        return problems + ["the decision is not in the team's note, or not as it should be: the rest was not run"]
    check("the decision's author", shared["author"], author(ALICES))
    with Session(binary, root, ALICES) as s:
        configure(root, "3-alice-left.toml")
        still = seen(s)
    check_seen("a server started before she left", still, ALICE_READS, REACH[ALICE][1])
    say("  a server started before she left, until it is closed:")
    say("  %-38s %s" % (ALICES, show(still["detailed"][0])))
    say("  every server is started again:")
    look(3)
    refuse_stage(3)
    with Session(binary, root, BOB) as s:
        after = line(s)
    check("the decision after she left", after, shared)
    check("files changed by her leaving", changed(before, on_disk(root)), [])
    if not after:
        return problems

    say("\n4. Bob replaces the decision")
    _, _, vault, _, note, text = LINES["bob's replacement"]
    with Session(binary, root, BOB) as s:
        ok, body = write(s, BOB, vault, note, "%s; replaces [[Deploys#^%s]]" % (text, shared["loc"]["line_id"]), "supersedes")
    if not ok:
        return problems + ["bob cannot replace the decision: %s" % body["error"]["message"]]
    check("the replacement's author", body["author"], author(BOB))
    with Session(binary, root, BOT) as s:
        old, new = line(s), line(s, "bob's replacement")
        check_seen(BOT, seen(s), BOT_READS | {"bob's replacement"}, REACH[BOT][2])
    if not old or not new:
        return problems + ["the decision or its replacement does not read as it should"]
    check("the replaced decision's author", old["author"], author(ALICES))
    check("the replaced decision's line", old["loc"]["line_id"], shared["loc"]["line_id"])
    check("what replaces it", [l["line_id"] for l in old.get("superseded_by") or []], [new["loc"]["line_id"]])
    check("the replacement's line", body["written"][0]["line_id"], new["loc"]["line_id"])
    check("the file of her author record", on_disk(root).get(record), before.get(record))
    say("  the old line is still there, by %s, owned by %s" % (" > ".join(old["author"]["chain"]),
                                                              ", ".join(old["author"]["owners"].values())))
    return problems


def find_binary(given=None):
    path = given or os.path.join(REPO, "target", "release", "exograph")
    if not os.path.isfile(path):
        sys.exit("no exograph at %s: run `cargo build --release`, or give --binary" % path)
    return os.path.abspath(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", help="default: target/release/exograph of this checkout")
    parser.add_argument("--keep", metavar="FOLDER", help="make the root here, a folder that does not exist, and leave it")
    args = parser.parse_args()
    binary = find_binary(args.binary)
    if args.keep:
        os.mkdir(args.keep)
        problems = run(binary, os.path.abspath(args.keep))
    else:
        with tempfile.TemporaryDirectory() as root:
            problems = run(binary, root)
    print("\n%s" % ("FAIL\n" + "\n".join(problems) if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
