#!/usr/bin/env python3
"""Make the two invented roots of the example: `office`, and `van`, copied from it.

    python3 scripts/compare-roots/example_roots.py <new folder>

After the copy each root goes its own way: a different correction of one decision, one note
renamed, one advice recorded twice, and two notes that share only their path. Every byte is
fixed, write logs included, so the snapshots of the example can be made again.
"""

import hashlib
import json
import os
import shutil
import sys

CONFIG = """schema = 2
organisation = "larkspur"

[people.mira]
teams = ["depot", "night"]

[people.jonas]
teams = ["depot"]
"""


def sha256(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def line_id(line):
    """The id of a line written as `- [category] ...` (contract 4.4)."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)


class Vault:
    """A vault's files, written as the server writes them (contract 5.2 and 7.5)."""

    def __init__(self, root, vault, person):
        self.folder, self.person, self.order = os.path.join(root, "vaults", vault), person, 0
        fields = ("exograph-author/2\nkind=human\nchain=person:%s\nowners=\n"
                  "identity_trust=local\nmodel=\nmodel_trust=\nharness=\nharness_trust=\n" % person)
        self.author = hashlib.sha256(fields.encode()).hexdigest()[:8]
        put(self.path(".exograph/authors/%s.md" % self.author),
            "---\ntype: author\nid: %s\nkind: human\nactor: person:%s\nchain: person:%s\n"
            "identity_trust: local\ncreated: 2026-10-05\n---\n" % (self.author, person, person))

    def path(self, name):
        return os.path.join(self.folder, name)

    def source(self, name, title, text):
        put(self.path("sources/" + name), "---\ntitle: %s\n---\n%s\n" % (title, text))

    def write(self, session, count, note, title, date, observations):
        """The session's write number `count`, of `(category, text, tail)` lines. Returns their
        line ids."""
        self.order += 1
        stamp = "#stated (by:%s@%s %s)" % (self.person, self.author, date)
        lines = ["- [%s] %s %s %s (%s)" % (category, text, stamp, tail, date)
                 for category, text, tail in observations]
        before, old = None, "---\ntitle: %s\n---\n# %s\n\n## Observations\n\n" % (title, title)
        if os.path.exists(self.path(note)):
            with open(self.path(note), encoding="utf-8") as file:
                old = file.read()
            before = sha256(old.encode())
        new = old + "".join(line + "\n" for line in lines)
        entry = {"v": 1, "id": "%s.%d" % (session, count), "order": self.order,
                 "time": date + "T09:00:00Z", "session": session, "author": self.author,
                 "note": note, "before": before, "after": sha256(new.encode()), "lines": lines,
                 "served": {"code": [], "commits": [], "notes": [], "tools": {}}}
        put(self.path(note), new)
        log = self.path(".exograph/writes/%s/%s.jsonl" % (date[:7], session))
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a", encoding="utf-8") as file:
            file.write(json.dumps(entry) + "\n")
        return [line_id(line) for line in lines]


def make(folder):
    """Makes `office` and `van` in `folder` and returns their paths."""
    office, van = os.path.join(folder, "office"), os.path.join(folder, "van")
    put(os.path.join(office, "exograph.toml"), CONFIG)
    depot, night = Vault(office, "team/depot", "mira"), Vault(office, "team/night", "mira")
    depot.source("kickoff.md", "Kickoff", "Mira: count the stock on Mondays. Label the crates.")
    depot.source("survey.md", "Road survey", "The coast road stays open in winter.")
    store, routes = "projects/cold-store.md", "projects/routes.md"
    ids = depot.write("a1a1a1a1a1a1", 1, store, "Cold store", "2026-10-05", [
        ("decision", "Count the stock on Mondays", "src:[[Kickoff]] @m1"),
        ("rule", "Keep the batteries at 4 degrees", "src:[[Kickoff]]")])
    depot.write("a1a1a1a1a1a1", 2, routes, "Routes", "2026-10-06", [
        ("decision", "Take the coast road in winter", "src:[[Road survey]]")])
    night.write("a1a1a1a1a1a1", 3, "projects/keys.md", "Keys", "2026-10-06", [
        ("rule", "Two people open the gate", "(unsourced - owner fiat, standup)")])
    shutil.copytree(office, van)

    counted = "[[Cold store#^%s]]" % ids[0]
    depot.write("0ff1ce0ff1ce", 1, store, "Cold store", "2026-11-02", [
        ("supersedes", "Count the stock on Fridays " + counted, "src:[[Kickoff]]"),
        ("rule", "Label every crate with its weight", "src:[[Kickoff]]"),
        ("fact", "The second freezer arrived", "(unsourced - owner fiat, standup)")])
    depot.write("0ff1ce0ff1ce", 2, "projects/radio.md", "Radio", "2026-11-03", [
        ("decision", "Channel 4 is for the yard", "(unsourced - owner fiat, standup)")])

    away = Vault(van, "team/depot", "jonas")
    away.order = 2  # the writes that came with the copy
    os.rename(away.path(routes), away.path("projects/winter-routes.md"))
    away.write("7a47a47a47a4", 1, store, "Cold store", "2026-11-04", [
        ("supersedes", "Count the stock twice a week " + counted, "src:[[Kickoff]]"),
        ("rule", "Label every crate with its weight", "src:[[Kickoff]]")])
    away.write("7a47a47a47a4", 2, "projects/radio.md", "Radio", "2026-11-05", [
        ("decision", "Buy two more handsets", "(unsourced - owner fiat, standup)")])
    return office, van


if __name__ == "__main__":
    if len(sys.argv) != 2 or os.path.exists(sys.argv[1]):
        sys.exit("usage: example_roots.py <new folder>")
    print("\n".join(make(sys.argv[1])))
