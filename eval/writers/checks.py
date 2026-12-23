"""What must be true after the writers are done, judged from the vault's files.

Python standard library only. Nothing here calls a tool. The lines each writer should
have left are predicted from its task and the contract (canonical order 4.2, author id
7.5), and the note, the write log (5.2) and the author records (7.5) are read from disk.
What the writers were told, and what a server says later, is then held against those files.

A problem is (name, text): the writer it is about, or None.
"""

import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import session  # noqa: E402


def checksum(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def line_id(line):
    """4.4: of a line without its `- ` marker."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def author(writer):
    """The author the contract gives this writer: `writer` has `name`, `chain`, `client`
    and, for an agent, `owner`."""
    actor = writer["chain"][-1]
    by = {"kind": "ai" if "owner" in writer else "human", "actor": actor, "chain": writer["chain"],
          "owners": {actor: writer["owner"]} if "owner" in writer else {}, "identity_trust": "local",
          "harness": " ".join(writer["client"]), "harness_trust": "client-reported", "origin": "record"}
    return dict(by, id=session.author_id(by))


def record(by):
    """The fields of the author's record in the vault, without the date it was made."""
    fields = {"type": "author", "id": by["id"], "kind": by["kind"], "actor": by["actor"],
              "chain": " > ".join(by["chain"]), "identity_trust": by["identity_trust"],
              "harness": by["harness"], "harness_trust": by["harness_trust"]}
    if by["owners"]:
        fields["owners"] = "; ".join("%s=%s" % x for x in by["owners"].items())
    return fields


def lines(writer, days):
    """The line this writer should leave, one for each day it can have been stamped on."""
    o = writer["observation"]
    [source] = o["sources"]
    return ["- [%s] %s #%s (by:%s@%s %s) src:[[%s]] @%s (%s)" % (
        o["category"], o["text"], o["provenance"], writer["name"], author(writer)["id"], day,
        source["title"], source["at"], o["date"]) for day in days]


class Vault:
    """A vault's files after the writes."""

    def __init__(self, directory):
        self.directory = directory
        self.log = []
        for base, _, names in sorted(os.walk(os.path.join(directory, ".exograph", "writes"))):
            for name in sorted(names):
                with open(os.path.join(base, name)) as f:
                    self.log += [json.loads(line) for line in f]
        self.log = sorted((e for e in self.log if "id" in e), key=lambda e: e["order"])

    def note(self, path):
        with open(os.path.join(self.directory, path), "rb") as f:
            return f.read()

    def writes(self, path):
        return [e for e in self.log if e["note"] == path]

    def record(self, ident):
        try:
            with open(os.path.join(self.directory, ".exograph", "authors", ident + ".md")) as f:
                return dict(re.findall(r"^(\w+): (.*)$", f.read(), re.M))
        except FileNotFoundError:
            return None


def check_log(vault):
    """Over all notes: the write order has no gap and no number twice, and no id repeats."""
    problems = []
    orders = [e["order"] for e in vault.log]
    if orders != list(range(1, len(orders) + 1)):
        problems.append((None, "the vault's write order is %r" % orders))
    if len({e["id"] for e in vault.log}) != len(vault.log):
        problems.append((None, "a write id is in the log twice"))
    return problems


def check_note(vault, path, start, first, writers, days):
    """The note and its log. `start` is the note's content before the race and `first` who
    wrote it. Each writer's line must be there once, written once, by its own author, on a
    version of the note that its session had read."""
    problems = []
    content, log = vault.note(path), vault.writes(path)

    # Played back in order, the log must give the note, version by version.
    if not log or log[0]["before"] is not None or log[0]["after"] != checksum(start):
        problems.append((None, "%s: the log does not begin with the note the race started from" % path))
    version = start
    for e in log[1:]:
        if e["before"] != checksum(version):
            problems.append((None, "%s: write %s was not made on the version before it" % (path, e["id"])))
        version += "".join(line + "\n" for line in e["lines"]).encode()
        if e["after"] != checksum(version):
            problems.append((None, "%s: write %s did not add its lines and nothing else" % (path, e["id"])))
        if not was_read(e, path):
            problems.append((None, "%s: write %s was made on a version its session never read" % (path, e["id"])))
    if version != content:
        problems.append((None, "%s: the note is not what its log adds up to" % path))

    # Each line once in the note and once in the log, under the right author.
    held = content.decode().split("\n")
    ours = set()
    for w in [first] + writers:
        want, by = lines(w, days), author(w)
        times = sum(held.count(line) for line in want)
        if times != 1:
            problems.append((w["name"], "%s: its observation is in the note %d times" % (path, times)))
        entries = [e for e in log if e["lines"] in [[line] for line in want]]
        ours |= {e["id"] for e in entries}
        if len(entries) != 1:
            problems.append((w["name"], "%s: its observation was written %d times" % (path, len(entries))))
        for e in entries:
            if e["author"] != by["id"]:
                problems.append((w["name"], "%s: write %s is credited to %s, not %s" % (
                    path, e["id"], e["author"], by["id"])))
        kept = vault.record(by["id"])
        if kept is None or {k: v for k, v in kept.items() if k != "created"} != record(by):
            problems.append((w["name"], "%s: its author record is %r" % (path, kept)))
    for e in log:
        if e["id"] not in ours:
            problems.append((None, "%s: write %s holds a line nobody was to write: %r" % (path, e["id"], e["lines"])))
    sessions = [e["session"] for e in log if e["id"] in ours]
    if len(set(sessions)) != len(sessions):
        problems.append((None, "%s: two of its writes share a session" % path))
    return problems


def was_read(entry, path):
    """Whether the server had shown the session the version it wrote on. The server logs
    this itself (`served`, 5.2)."""
    return (path, entry["before"]) in [(n["path"], n["checksum"]) for n in entry["served"]["notes"]]


def later(versions, one, other):
    """Whether the note was at version `one` and after that at `other`."""
    return one in versions and other in versions[versions.index(one) + 1:]


def check_reports(vault, path, start, writers, reports):
    """What each writer was told, against the files."""
    problems = []
    log = vault.writes(path)
    # Every write adds one line at the end of the note, so the nth is n lines below the start.
    by_id = {e["id"]: (start.count(b"\n") + n, e) for n, e in enumerate(log)}
    versions = [e["after"] for e in log]
    for w, r in zip(writers, reports):
        if r["end"] not in ("landed", "found"):
            problems.append((r["name"], "%s: it %s: %s" % (
                path, r["end"], r.get("why") or r["tries"][-1].get("why") or "still stale")))
            continue
        if r["end"] == "found" and r["tries"][-1]["outcome"] != "uncertain":
            problems.append((r["name"], "%s: its line is in the note, but it was told %s" % (
                path, r["tries"][-1]["outcome"])))
        if r["tries"][0]["expected"] != checksum(start):
            problems.append((r["name"], "%s: it did not start from the common version" % path))
        for t in r["tries"]:
            if t["outcome"] == "stale" and not later(versions, t["expected"], t["checksum"]):
                problems.append((r["name"], "%s: a stale answer to %s gave the checksum %s, which is no later version" % (
                    path, t["expected"], t["checksum"])))
            if t["outcome"] == "landed":
                line, e = by_id.get(t["write_id"], (None, None))
                if e is None or (e["before"], e["after"]) != (t["expected"], t["checksum"]):
                    problems.append((r["name"], "%s: it was told of write %s, which the log has as %r" % (
                        path, t["write_id"], e)))
                elif t["written"] != [{"line": line, "line_id": line_id(x)} for x in e["lines"]]:
                    problems.append((r["name"], "%s: it was told that its line is %r, and it is line %d" % (
                        path, t["written"], line)))
                if t["author"] != author(w):
                    problems.append((r["name"], "%s: it was told that its author is %r" % (path, t["author"])))
    return problems


def check_first_round(vault, path, reports):
    """Of the tries made at once on one checksum, one landed and every other was told that
    its checksum is stale, with the checksum the winner left."""
    firsts = [(r["name"], r["tries"][0]) for r in reports if r["tries"]]
    outcomes = [t["outcome"] for _, t in firsts]
    want = ["landed"] + ["stale"] * (len(reports) - 1)
    if sorted(outcomes) != want:
        return [(None, "%s: the first round gave %r, not one success and %d stale answers" % (
            path, outcomes, len(want) - 1))]
    problems = []
    [(winner, won)] = [(n, t) for n, t in firsts if t["outcome"] == "landed"]
    if [e["id"] for e in vault.writes(path)][1:2] != [won["write_id"]]:
        problems.append((winner, "%s: it won the first round but is not the first write in the log" % path))
    problems += [(n, "%s: it was not told the winner's checksum" % path)
                 for n, t in firsts if t["outcome"] == "stale" and t["checksum"] != won["checksum"]]
    return problems


def check_read(vault, path, writers, body):
    """The answer of `read` with `verbosity: detailed`: the note as the file has it, and for
    every line its author and its write record as the log has them."""
    content = vault.note(path)
    problems = []
    if body["text"].encode() != content or body["loc"]["checksum"] != checksum(content):
        problems.append((None, "%s: `read` does not serve the file" % path))
    held = content.decode().split("\n")
    authors = {a["id"]: a for a in map(author, writers)}
    want = [{"line": held.index(line) + 1 if line in held else None, "line_id": line_id(line),
             "write_id": e["id"], "author": authors.get(e["author"])}
            for e in vault.writes(path) for line in e["lines"]]
    got = [{"line": l["loc"]["lines"][0], "line_id": l["loc"]["line_id"], "write_id": l.get("write_id"),
            "author": l["author"]} for l in body["lines"]]
    if len(got) != len(want):
        problems.append((None, "%s: `read` gives %d observations, the log %d" % (path, len(got), len(want))))
    problems += [(None, "%s: `read` gives the observation %s, the files %s" % (path, json.dumps(g), json.dumps(w)))
                 for g, w in zip(got, want) if g != w]
    return problems
