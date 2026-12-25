#!/usr/bin/env python3
"""Checks a graph file against the interchange format of README.md, version 1.

    python3 demo/atlas-sample/graph.py [file]      # default: graph.json beside this script

Python 3.9 or later, standard library only. It needs no Exograph and no network. Exits 1
and names every problem when the file does not fit the format.
"""
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH = os.path.join(HERE, "graph.json")
VERSION = 1

# Member: whether it is required. A member that is not listed is refused.
TOP = {"version": True, "fictional": True, "title": True, "summary": True, "clusters": True,
       "nodes": True, "edges": True, "events": True}
CLUSTER = {"id": True, "label": True, "summary": True}
NODE = {"id": True, "label": True, "kind": True, "cluster": True, "summary": True}
EDGE = {"source": True, "target": True, "kind": True}
EVENT = {"id": True, "kind": True, "nodeIds": True, "date": True, "summary": True}
IN_VAULT = {"vault": True, "note": True}

# Node kind: the members it has beside those of NODE, and those of its `ref`.
NODES = {
    "person": ({}, None),
    "agent": ({}, None),
    "note": ({"ref": True}, IN_VAULT),
    "source": ({"date": True, "text": True, "ref": True}, IN_VAULT),
    "line": ({"date": True, "text": True, "provenance": True, "ref": True}, dict(IN_VAULT, line=True)),
    "code": ({"text": True, "ref": True}, {"repo": True, "path": True, "symbol": True, "commit": True}),
}
# The end of an edge that tells of it, in a replay: the edge belongs to the event that first
# shows this node, so the other end must be there by then.
TELLER = {"acts_for": 0, "wrote": 1, "contains": 1, "cites": 0, "points_at": 0, "replaces": 0, "relates": 0, "found": 0}
# Edge kind: the node kinds it may start at, and those it may end at.
EDGES = {
    "acts_for": ({"agent"}, {"person"}),
    "wrote": ({"person", "agent"}, {"line"}),
    "contains": ({"note"}, {"line"}),
    "cites": ({"line"}, {"source"}),
    "points_at": ({"line"}, {"code"}),
    "replaces": ({"line"}, {"line"}),
    "relates": ({"note"}, {"note"}),
    "found": ({"agent"}, {"line"}),
}
EVENTS = ("added", "corrected", "retrieved")
PROVENANCE = ("stated", "inferred", "hunch")

ID = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")
VAULT = re.compile(r"org|(team|person|agent)/[a-z0-9][a-z0-9-]*")
REPO = re.compile(r"example\.test(/[a-z0-9][a-z0-9-]*)+")
COMMIT = re.compile(r"[0-9a-f]{40}")
MONTHS = ("January February March April May June July August September October November "
          "December").split()
DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
WRITTEN_DAY = re.compile(r"\b(?:(%s),? )?(\d{1,2}) (%s) (\d{4})\b" % ("|".join(DAYS), "|".join(MONTHS)))
# Text of this sample never needs one of these, and a leak from a real machine often has one.
# It is a sieve and not a proof: a name that looks like any other word goes through.
FOREIGN = re.compile(r"://|@|\\|~/|(?<![\w.])/\w|\b\d{1,3}(\.\d{1,3}){3}\b|\b[0-9a-f]{12,}\b"
                     r"|([0-9a-f]{0,4}:){2,}|\bwww\."
                     r"|\w\.(local|localhost|internal|lan|home|corp|com|net|org|io|dev|test|example)\b", re.I)


def text_of(graph):
    """The file's one spelling: the same graph is always the same bytes."""
    return json.dumps(graph, indent=2, ensure_ascii=False) + "\n"


def unique(pairs):
    """json keeps the last of two equal members and says nothing; this refuses them."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a member is given twice")
    return found


def parse(text):
    return json.loads(text, object_pairs_hook=unique)


def day(value):
    """The date of a YYYY-MM-DD text, or None. `fromisoformat` alone takes other spellings."""
    try:
        found = datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return found if found.isoformat() == value else None


def written(date):
    """A date the way the summaries say it."""
    return "%d %s %d" % (date.day, MONTHS[date.month - 1], date.year)


class Check:
    def __init__(self):
        self.problems = []
        self.in_order = True        # every object has its members in the order of the format

    def need(self, fits, where, problem):
        if not fits:
            self.problems.append("%s: %s" % (where, problem))
        return bool(fits)

    def members(self, value, allowed, where):
        """An object with every required member and no other one."""
        if not self.need(isinstance(value, dict), where, "is not an object"):
            return False
        for name in sorted(set(value) - set(allowed)):
            self.need(False, where, "%r is not a member of the format" % name)
        lacks = [name for name, required in allowed.items() if required and name not in value]
        for name in lacks:
            self.need(False, where, "%r is missing" % name)
        self.in_order &= list(value) == [name for name in allowed if name in value]
        return not lacks

    def items(self, value, where):
        return value if self.need(isinstance(value, list) and value, where, "is not a list with items") else []

    def words(self, value, where, lines=False):
        """Text a person reads: not empty, nothing foreign, and every weekday right."""
        if not self.need(isinstance(value, str) and value.strip(), where, "is not text"):
            return
        self.need(value.isprintable() or (lines and value.replace("\n", "").isprintable()), where,
                  "holds a character that does not print")
        self.need(not FOREIGN.search(value), where, "holds an address, a path or a long id")
        for name, date, month, year in WRITTEN_DAY.findall(value):
            try:
                found = datetime.date(int(year), MONTHS.index(month) + 1, int(date))
            except ValueError:
                self.need(False, where, "%s %s %s is not a day" % (date, month, year))
                continue
            self.need(not name or DAYS[found.weekday()] == name, where,
                      "%s is a %s, not a %s" % (written(found), DAYS[found.weekday()], name))

    def identity(self, value, seen, where):
        if self.need(isinstance(value, str) and ID.fullmatch(value), where, "is not an id: %r" % (value,)):
            self.need(value not in seen, where, "the id %r is used twice" % value)
            seen.add(value)

    def one_of(self, value, allowed, where):
        return self.need(isinstance(value, str) and value in allowed, where, "%r is unknown" % (value,))

    def ref(self, ref, allowed, where):
        if not self.members(ref, allowed, where):
            return
        for name in ("note", "path"):
            if name in allowed:
                self.need(isinstance(ref[name], str) and re.fullmatch(r"[a-z0-9_-]+(/[a-z0-9_-]+)*\.[a-z]+", ref[name]),
                          where, "%r is not a relative path" % (ref[name],))
        for name, shape in (("vault", VAULT), ("repo", REPO), ("commit", COMMIT), ("symbol", re.compile(r"\w+"))):
            if name in allowed:
                self.need(isinstance(ref[name], str) and shape.fullmatch(ref[name]), where,
                          "%s %r does not fit" % (name, ref[name]))
        if "line" in allowed:
            self.need(type(ref["line"]) is int and ref["line"] > 0, where, "line is not a line number")

    def graph(self, graph):
        if not self.members(graph, TOP, "graph"):
            return
        self.need(type(graph["version"]) is int and graph["version"] == VERSION, "graph",
                  "version is not %d" % VERSION)
        self.need(graph["fictional"] is True, "graph", "fictional is not true")
        self.words(graph["title"], "title")
        self.words(graph["summary"], "summary")

        clusters = set()
        for n, cluster in enumerate(self.items(graph["clusters"], "clusters")):
            where = "clusters[%d]" % n
            if self.members(cluster, CLUSTER, where):
                self.identity(cluster["id"], clusters, where)
                self.words(cluster["label"], where + ".label")
                self.words(cluster["summary"], where + ".summary")

        ids, nodes = set(), {}
        for n, node in enumerate(self.items(graph["nodes"], "nodes")):
            where = "nodes[%d]" % n
            kind = node.get("kind") if isinstance(node, dict) else None
            more, ref = NODES.get(kind, ({}, None)) if isinstance(kind, str) else ({}, None)
            if not self.members(node, dict(NODE, **more), where) or not self.one_of(kind, NODES, where + ".kind"):
                continue
            self.identity(node["id"], ids, where)
            if isinstance(node["id"], str):
                nodes[node["id"]] = node
            self.one_of(node["cluster"], clusters, where + ".cluster")
            self.words(node["label"], where + ".label")
            self.words(node["summary"], where + ".summary")
            if "text" in more:
                self.words(node["text"], where + ".text", lines=True)
            if "date" in more:
                self.need(day(node["date"]), where + ".date", "%r is not a date" % (node["date"],))
            if "provenance" in more:
                self.one_of(node["provenance"], PROVENANCE, where + ".provenance")
            if ref:
                self.ref(node["ref"], ref, where + ".ref")

        self.edges(graph, nodes)
        self.whole(nodes)
        self.events(graph, nodes)
        for name in sorted(clusters):
            mine = {i for i, node in nodes.items() if node["cluster"] == name}
            self.need(mine, "cluster " + name, "has no node")
            self.need(any((e["source"] in mine) != (e["target"] in mine) for e in self.links), "cluster " + name,
                      "is linked to no other cluster")

    def edges(self, graph, nodes):
        self.links, seen = [], set()
        self.ends = {kind: set() for kind in EDGES}         # edge kind: its (source, target) pairs
        for n, edge in enumerate(self.items(graph["edges"], "edges")):
            where = "edges[%d]" % n
            label = {"label": True} if isinstance(edge, dict) and edge.get("kind") == "relates" else {}
            if not self.members(edge, dict(EDGE, **label), where) or not self.one_of(edge["kind"], EDGES, where + ".kind"):
                continue
            if label:
                self.words(edge["label"], where + ".label")
            ends = [edge["source"], edge["target"]]
            known = [self.one_of(end, nodes, "%s.%s" % (where, side)) for end, side in zip(ends, ("source", "target"))]
            if not all(known):
                continue
            for end, kinds, side in zip(ends, EDGES[edge["kind"]], ("source", "target")):
                self.need(nodes[end]["kind"] in kinds, "%s.%s" % (where, side),
                          "%s cannot be a %s here" % (end, nodes[end]["kind"]))
            self.need(ends[0] != ends[1], where, "links %s to itself" % ends[0])
            key = (*ends, edge["kind"])
            self.need(key not in seen, where, "is given twice")
            seen.add(key)
            self.links.append(edge)
            self.ends[edge["kind"]].add((edge["source"], edge["target"]))

    def whole(self, nodes):
        """What a node of each kind is never without, and that no two are the same place."""
        places = {}
        for i, node in nodes.items():
            holders = [a for a, b in self.ends["contains"] if b == i]
            if node["kind"] == "line":
                self.need(len(holders) == 1, "node " + i, "is in %d notes" % len(holders))
                self.need(len([a for a, b in self.ends["wrote"] if b == i]) == 1, "node " + i, "does not have exactly one writer")
                self.need(any(a == i for a, b in self.ends["cites"] | self.ends["points_at"]), "node " + i,
                          "has no evidence")
            if node["kind"] == "agent":
                self.need(len([b for a, b in self.ends["acts_for"] if a == i]) == 1, "node " + i, "does not act for exactly one person")
            ref = node.get("ref")
            if not isinstance(ref, dict):
                continue
            for holder in holders:
                above = nodes[holder].get("ref")
                self.need(isinstance(above, dict) and all(ref.get(name) == above.get(name) for name in IN_VAULT),
                          "node " + i, "names another note than %s, which contains it" % holder)
            if node["kind"] in ("note", "source"):
                self.need(str(ref.get("note")).startswith("sources/") == (node["kind"] == "source"), "node " + i,
                          "is a %s, and only sources are under sources/" % node["kind"])
            place = json.dumps(ref, sort_keys=True)
            self.need(place not in places, "node " + i, "is the same place as %s" % places.get(place))
            places[place] = i

    def events(self, graph, nodes):
        ids, shown, last, told, first = set(), set(), None, set(), {}
        replaces, found = self.ends["replaces"], self.ends["found"]
        for n, event in enumerate(self.items(graph["events"], "events")):
            where = "events[%d]" % n
            if not self.members(event, EVENT, where) or not self.one_of(event["kind"], EVENTS, where + ".kind"):
                continue
            self.identity(event["id"], ids, where)
            self.words(event["summary"], where + ".summary")
            date = day(event["date"])
            if self.need(date, where + ".date", "%r is not a date" % (event["date"],)):
                self.need(last is None or last <= date, where + ".date", "is before the event above it")
                last = date
            about = self.items(event["nodeIds"], where + ".nodeIds")
            if not all([self.one_of(i, nodes, where + ".nodeIds") for i in about]) or not about:
                continue
            self.need(len(set(about)) == len(about), where + ".nodeIds", "names a node twice")
            new = [i for i in about if i not in shown]
            before = set(shown)
            shown.update(about)
            first.update((i, n) for i in new)
            lines = [i for i in new if nodes[i]["kind"] == "line"]
            # What the event may be the first to show. A node that came in with another one
            # would bring its edges too early.
            due = {end for kind in ("contains", "wrote", "cites", "points_at") for ends in self.ends[kind]
                   for end in ends if set(ends) & set(lines)}
            due |= {about[0]} if event["kind"] == "retrieved" else set()
            due |= {person for agent, person in self.ends["acts_for"] if agent in due}
            for i in new:
                self.need(i in due, where, "is the first to show %s, and does not tell of it" % i)
            for pair in self.ends["contains"] | self.ends["wrote"]:
                self.need(pair[1] not in lines or pair[0] in about, where, "shows %s without %s" % pair[::-1])
            for i in new:
                # A source may be older than the event that first cites it. A line is written then.
                own = day(nodes[i].get("date"))
                self.need(own is None or date is None or (own == date if nodes[i]["kind"] == "line" else own <= date),
                          where, "%s is dated %s" % (i, nodes[i].get("date")))
            if event["kind"] != "added":
                told.add(tuple(about[:2]))
            if event["kind"] == "added":
                self.need(new, where, "adds no node")
                self.need(lines and about[1:1 + len(lines)] == lines
                          and all((about[0], line) in self.ends["contains"] for line in lines), where,
                          "does not start with a note and its new lines")
            if event["kind"] == "corrected":
                self.need(about[0] in new and tuple(about[:2]) in replaces and about[1] in before, where,
                          "does not start with a new line and an earlier one that it replaces")
            if event["kind"] == "retrieved":
                self.need(len(about) > 1 and tuple(about[:2]) in found, where,
                          "does not start with an agent and the line it found")
                self.need(not lines, where, "retrieves, and adds a line")
                self.need(about[0] in new, where, "is not the first to show %s, so its find would show too early" % about[0])
                current = about[1] if len(about) > 1 else None
                self.need(not any(b == current and a in shown for a, b in replaces), where,
                          "%s was replaced by then" % current)
                history = [current]
                for line in history:
                    history += [b for a, b in sorted(replaces) if a == line and b not in history]
                named = [i for i in about if nodes[i]["kind"] == "line"]
                self.need(about[1:1 + len(named)] == history, where, "does not name every line that %s replaced" % current)
        for ends in sorted((replaces | found) - told):
            self.need(False, "%s to %s" % ends, "is in no event that corrects or retrieves")
        for kind, teller in TELLER.items():
            for ends in sorted(self.ends[kind]):
                there, needs = ends[teller], ends[1 - teller]
                self.need(first.get(needs, -1) <= first.get(there, len(first)), "%s to %s" % ends,
                          "would show later than %s, which tells of it" % there)
        for line, source in sorted(self.ends["cites"]):
            dates = day(nodes[line].get("date")), day(nodes[source].get("date"))
            self.need(None in dates or dates[1] <= dates[0], "%s to %s" % (line, source), "cites what came later")
        for i in sorted(set(nodes) - shown):
            self.need(False, "node " + i, "is in no event, so a replay never shows it")


def problems(graph):
    """Every way in which the parsed file does not fit the format."""
    check = Check()
    check.graph(graph)
    return check.problems


def check(text):
    """The graph in a file's text, and every problem with it, the spelling included."""
    try:
        graph = parse(text)
        found = Check()
        found.graph(graph)
    except (ValueError, RecursionError) as why:
        return None, ["cannot be read: %s" % why]
    if not found.problems and not (found.in_order and text == text_of(graph)):
        found.problems.append("is not spelled as seed.py writes it")
    return graph, found.problems


def load(path):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except (OSError, ValueError) as why:
        return None, ["cannot be read: %s" % why]
    return check(text)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else GRAPH
    graph, found = load(path)
    for problem in found:
        print("%s: %s" % (path, problem), file=sys.stderr)
    if found:
        return 1
    print("Version %d · %d nodes · %d edges · %d events · %d clusters" % (
        graph["version"], len(graph["nodes"]), len(graph["edges"]), len(graph["events"]), len(graph["clusters"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
