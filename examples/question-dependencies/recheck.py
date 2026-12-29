"""Recheck the questions that depend on one newly adopted yes/no answer. See README.md."""

import argparse
from collections import Counter, deque
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decision-watch"))
from watch import parse, read_line, record, ref, relations, require, server_scope  # noqa: E402

MARKER = "measurable: "
WITHDRAWN = "withdrawn:"
# A line pointer as it is written, also one that goes on to an alias.
NAMED = re.compile(r"\[\[([^\]\[#]+)#\^([0-9a-f]{12})")
# The lines whose pointers the walk follows back to the line they point at.
FOLLOWED = ("dependency", "contradiction", "supersedes")
MAX_ROWS = 1024
OPPOSITE = {"yes": "no", "no": "yes"}
OUTGOING = {"supersedes": "supersedes", "contradiction": "contradicts"}
INCOMPLETE = dict(coverage="incomplete", adopted=None, questions=None)


class Reader:
    """One-shot tool calls avoid starting an indexer. Never retry as another reader."""

    def __init__(self, args):
        self.chain = args.parents + [args.actor]
        self.command = [args.binary, "call", "--root", args.root, "--as", args.actor]
        for parent in args.parents:
            self.command.extend(["--for", parent])

    def must(self, tool, **args):
        require(tool in ("status", "read", "links"))
        reply = subprocess.run([*self.command, tool, json.dumps(args)], check=True,
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        return json.loads(reply.stdout)


class Graph:
    """Questions, their answers and the dependency lines that name them, each read once."""

    def __init__(self, reader, vault, limit):
        self.reader, self.vault, self.limit = reader, vault, limit
        self.today = date.today()
        self.notes = {}
        self.locations = {}
        self.lines = {}
        self.questions = {}
        self.edges = {}
        self.arrivals = set()
        self.rows = 0

    def remember(self, loc):
        key = record.key_of(loc)
        require(key[0] == self.vault and self.locations.setdefault(key, loc) == loc)
        require(len(self.locations) <= self.limit)
        return key

    def read(self, key):
        require(key[0] == self.vault)
        require(key in self.locations or len(self.locations) < self.limit)
        obs, text = read_line(self.reader, key, self.notes)
        require(self.remember(obs["loc"]) == key)
        require(sum(record.key_of(o["loc"]) == key for o in self.notes[key[1]]["lines"]) == 1)
        return obs, text

    def stated(self, key):
        """A directly stated line that holds today. Any other kind needs review first."""
        obs, text = self.read(key)
        require(obs["provenance"] == "stated" and not obs["anchors"] and not obs["sources"])
        require(not record.EFFECTIVE.match(text))
        require(date.fromisoformat(obs["valid"]["from"]) <= self.today)
        return obs, text

    def node(self, key):
        """One line with every relation at either end."""
        if key in self.lines:
            return self.lines[key]
        obs, text = self.stated(key)
        outgoing, updates, disputes, mentions = set(), set(), set(), set()
        for edge in relations(self.reader, key):
            self.rows += 1
            require(self.rows <= MAX_ROWS and edge["depth"] == 1 and edge["kind"] == "relation")
            source, target = edge["from"], edge["to"]
            require(obs["loc"] in (source, target))
            if source != obs["loc"] and source.get("line_id") is not None:
                self.arrivals.add((record.key_of(source), key))
            if source == obs["loc"]:
                require(edge["name"] == OUTGOING.get(obs["category"], "mentions"))
                outgoing.add(self.remember(target))
            elif edge["name"] == "supersedes":
                updates.add(self.remember(source))
            elif edge["name"] == "contradicts":
                dispute = self.remember(source)
                require(self.node(dispute)["category"] == "contradiction")
                disputes.add(ref(dispute))
            elif edge["name"] == "mentions":
                # Most mentions are no dependency. Only a dependency line takes a place,
                # and a pointer in the prose of a note has no line behind it at all.
                require(source["vault"] == self.vault)
                if source.get("line_id") is None:
                    continue
                other = record.key_of(source)
                seen, _ = read_line(self.reader, other, self.notes)
                require(seen["loc"] == source)
                if seen["category"] == "dependency":
                    mentions.add(self.remember(source))

        # Unresolved pointers disappear from links. Reconcile them by ID, so that
        # two titles with one line ID still need two targets.
        pointers = record.POINTER.findall(text)
        rest = record.POINTER.sub("\0", text)
        require("[[" not in rest and "]]" not in rest)
        require(Counter(i for _, i in set(pointers)) == Counter(k[2] for k in outgoing))
        require(updates == {self.remember(loc) for loc in obs.get("superseded_by", [])})
        end = obs["valid"].get("to")
        require(len(updates) <= 1 and bool(updates) == bool(end))
        if end and date.fromisoformat(end) > self.today:
            updates.clear()
        # Only a question can be an end of a dependency.
        require(not mentions or obs["category"] == "question")
        shape = " ".join(record.POINTER.sub("\0", record.body_of(text)).split())
        # What the line says ahead of its first pointer, wherever that pointer is written.
        opening = record.body_of(record.POINTER.split(text, 1)[0] + "\0")
        line = dict(category=obs["category"], words=record.words_of(text), shape=shape,
                    withdraws=opening.casefold().startswith(WITHDRAWN),
                    pointers=pointers, outgoing=outgoing, updates=updates,
                    disputes=disputes, mentions=mentions, day=obs["valid"]["from"])
        self.lines[key] = line
        if obs["category"] == "contradiction":
            # An objection stands whatever replaced it. Those lines are read all the same.
            line["replaced"] = [ref(later) for later in self.replacements(key, line)]
        return line

    def replacements(self, key, line):
        """Follow the single chain of lines that replace this one, oldest first."""
        current, chain = key, []
        updates = line["updates"]
        while updates:
            replacement, = updates
            require(replacement[0] == key[0] and replacement != key and replacement not in chain)
            later = self.node(replacement)
            require(later["category"] == "supersedes" and later["outgoing"] == {current})
            chain.append(replacement)
            current, updates = replacement, later["updates"]
        return chain

    def dependency(self, key):
        """`[[dependent]] needs yes [[premise]]`, with its objections and any withdrawal."""
        if ref(key) in self.edges:
            return self.edges[ref(key)]
        line = self.node(key)
        require(line["category"] == "dependency" and len(line["pointers"]) == 2)
        require(line["shape"] in ("\0 needs yes \0", "\0 needs no \0"))
        by_id = {target[2]: target for target in line["outgoing"]}
        require(len(by_id) == len(line["outgoing"]))
        dependent, premise = (by_id[ident] for _, ident in line["pointers"])
        for end in (dependent, premise):
            require(self.stated(end)[0]["category"] == "question")
        chain = self.replacements(key, line)
        # Each line of the chain withdraws the line it points at, so a withdrawn
        # withdrawal puts the dependency back. Any other replacement needs review.
        # An undisputed withdrawal retires the line, and the objections made to it go
        # with it. An objection to any line of the chain leaves the dependency in doubt,
        # with every objection beside it.
        objections = set(line["disputes"])
        doubted = set()
        for replacement in chain:
            require(self.node(replacement)["withdraws"])
            doubted |= self.node(replacement)["disputes"]
        retired = len(chain) % 2 == 1 and not doubted
        edge = dict(ref=ref(key), dependent=ref(dependent), premise=ref(premise),
                    needs=line["shape"].split()[2],
                    contested=[] if retired else sorted(objections | doubted),
                    retired=ref(chain[-1]) if retired else None, objections=sorted(objections),
                    restored=ref(chain[-1]) if chain and len(chain) % 2 == 0 else None)
        self.edges[ref(key)] = edge
        return edge

    def question(self, key):
        """A question keeps its identity through a single chain of dated yes/no answers."""
        if ref(key) in self.questions:
            return self.questions[ref(key)]
        line = self.node(key)
        require(line["category"] == "question" and line["words"] and not line["outgoing"])
        state, day = "missing", None
        disputes = set(line["disputes"])
        history = []
        for replacement in self.replacements(key, line):
            answer = self.node(replacement)
            require(replacement[:2] == key[:2] and answer["words"] in ("yes", "no"))
            state, day = answer["words"], answer["day"]
            disputes |= answer["disputes"]
            history.append(ref(replacement))
        found = dict(ref=ref(key), question=line["words"],
                     measurable=line["words"].startswith(MARKER),
                     state="disputed" if disputes else state, day=day,
                     answer=history[-1] if history else None, history=history,
                     disputes=sorted(disputes))
        self.questions[ref(key)] = found
        found["named"] = [self.dependency(edge)["ref"] for edge in sorted(line["mentions"])]
        return found

    def survey(self, start, asked):
        """Dependents of the start, nearest first, then every premise they rest on."""
        order = {ref(start): 0}
        queue = deque([start])
        while queue:
            key = queue.popleft()
            for name in self.question(key)["named"]:
                edge = self.edges[name]
                if edge["premise"] == ref(key) and not edge["retired"] \
                        and edge["dependent"] not in order:
                    order[edge["dependent"]] = order[ref(key)] + 1
                    queue.append(parse(edge["dependent"]))
        judged = set(order)
        todo = [parse(name) for name in order]
        while todo:
            key = todo.pop()
            for name in self.question(key)["named"]:
                edge = self.edges[name]
                if edge["dependent"] == ref(key) and not edge["retired"] \
                        and edge["premise"] not in judged:
                    judged.add(edge["premise"])
                    todo.append(parse(edge["premise"]))
        for key in asked:
            self.question(key)
        for edge in self.edges.values():
            for end in (edge["dependent"], edge["premise"]):
                require(end not in self.questions or edge["ref"] in self.questions[end]["named"])
        return order, judged

    def dangling(self):
        """Stop at a record in a note already read that names a line of the walk in vain.

        A pointer that stopped resolving gives no relation, so the walk never meets its
        line. A dependency, objection or replacement must have reached each line of the
        walk that it names by ID, once for every title it names it under.
        """
        walked = {key[2] for key in self.lines}
        reached = Counter((source, target[2]) for source, target in self.arrivals)
        for body in self.notes.values():
            rows = record.lines_of(body["text"])
            for obs in body.get("lines", []):
                if obs["category"] in FOLLOWED:
                    names = set(NAMED.findall(rows[obs["loc"]["lines"][0] - 1]))
                    named = Counter(ident for _, ident in names if ident in walked)
                    require(all(reached[record.key_of(obs["loc"]), ident] == count
                                for ident, count in named.items()))


def evaluate(questions, edges):
    """Judge each question from the records alone. Nothing here reads or writes.

    `questions` maps a reference to its state, marker and answer day. `edges` are the
    dependencies in force. The result maps each reference to a status and its reasons.
    """
    above = {name: [] for name in questions}
    for edge in sorted(edges, key=lambda e: e["ref"]):
        above[edge["dependent"]].append(edge)

    def later(edge, name):
        premise = questions[edge["premise"]]
        return premise["day"] is not None and premise["day"] > questions[name]["day"]

    # A decision made before the latest answer to one of its premises is not a current
    # decision. An objection changes no date, so it cannot bring one back.
    outdated = {name for name, found in questions.items()
                if found["day"] is not None and not found["measurable"]
                and any(later(edge, name) for edge in above[name])}

    # An answer counts only while every dependency of its question is met by answers
    # that count. Start from every usable record and drop until nothing changes, so
    # that the members of a cycle whose answers meet each other stand together.
    counted = {name for name, found in questions.items()
               if found["state"] in ("yes", "no") and name not in outdated}
    shrank = True
    while shrank:
        shrank = False
        for name in sorted(counted):
            if any(edge["premise"] not in counted
                   or questions[edge["premise"]]["state"] != edge["needs"] for edge in above[name]):
                counted.discard(name)
                shrank = True

    def value(name):
        return questions[name]["state"] if name in counted else "open"

    # A question is void once an undisputed dependency finds the opposite answer, or a
    # void premise. Spread by distance, so that each keeps one shortest explanation.
    cause = {}
    for name in sorted(questions):
        for edge in above[name]:
            if not edge["contested"] and value(edge["premise"]) == OPPOSITE[edge["needs"]]:
                cause[name] = edge
                break
    frontier = set(cause)
    while frontier:
        reached = set()
        for name in sorted(questions):
            if name in cause:
                continue
            for edge in above[name]:
                if not edge["contested"] and edge["premise"] in frontier:
                    cause[name] = edge
                    reached.add(name)
                    break
        frontier = reached

    def step(edge, found=None):
        premise = questions[edge["premise"]]
        if found is None:
            found = ("invalidated" if edge["premise"] in cause
                     else premise["state"] if edge["premise"] in counted
                     else "disputed" if premise["state"] == "disputed"
                     else "outdated" if edge["premise"] in outdated
                     else "awaiting" if premise["state"] in ("yes", "no") else "open")
        said = dict(dependency=edge["ref"], premise=edge["premise"], needs=edge["needs"],
                    found=found)
        if premise["answer"]:
            said.update(answer=premise["answer"], day=premise["day"])
        if premise["disputes"]:
            said["disputes"] = premise["disputes"]
        if edge["contested"]:
            said["contested"] = edge["contested"]
        return said

    def chain(name):
        steps = []
        while True:
            edge = cause[name]
            found = value(edge["premise"])
            if found == OPPOSITE[edge["needs"]]:
                return steps + [step(edge, found)]
            steps.append(step(edge, "invalidated"))
            name = edge["premise"]

    result = {}
    for name in questions:
        unmet = [edge for edge in above[name] if value(edge["premise"]) != edge["needs"]]
        if name in cause:
            judged = dict(status="invalidated", reasons=chain(name))
        elif name in counted:
            judged = dict(status="answered", reasons=[step(edge) for edge in above[name]])
        elif unmet:
            judged = dict(status="awaiting", reasons=[step(edge) for edge in unmet])
        else:
            needs = ("dispute review" if questions[name]["state"] == "disputed"
                     else "measurement" if questions[name]["measurable"] else "decision")
            judged = dict(status="answerable", needs=needs,
                          reasons=[step(edge) for edge in above[name]])
        if name in outdated:
            judged["outdated_by"] = [step(edge) for edge in above[name] if later(edge, name)]
        # An objection to a dependency stays in view whatever the status rests on.
        judged["contested"] = {edge["ref"]: edge["contested"] for edge in above[name]
                               if edge["contested"]}
        result[name] = judged
    return result


def report(questions, edges, start, order, judged, asked):
    """What holds now, beside what would hold with the adopted question still open."""
    in_force = [edge for edge in edges if not edge["retired"]]
    edges = [edge for edge in in_force if edge["dependent"] in judged]
    require(all(edge["premise"] in judged for edge in edges))
    known = {name: questions[name] for name in judged}
    now = evaluate(known, edges)
    before = evaluate(dict(known, **{start: dict(known[start], state="missing", day=None)}), edges)

    def entry(name, verdict, was):
        found = questions[name]
        return dict(ref=name, question=found["question"], measurable=found["measurable"],
                    state=found["state"], answer=found["answer"], day=found["day"],
                    disputes=found["disputes"], was=was, **verdict)

    listed = [entry(name, now[name], before[name]["status"])
              for name in sorted(order, key=lambda n: (order[n], n))]
    # An asked question that nothing ties to the adoption is not judged here. An
    # objection to one of its own dependencies still stays in view.
    doubts = {name: {} for name in asked}
    for edge in in_force:
        if edge["contested"] and edge["dependent"] in doubts:
            doubts[edge["dependent"]][edge["ref"]] = edge["contested"]
    listed += [entry(name, dict(status="independent", reasons=[], contested=doubts[name]),
                     "independent") for name in sorted(set(asked) - set(order))]
    # Every other question a reason can cite, so that each finding can be checked.
    premises = [entry(name, now[name], before[name]["status"]) for name in sorted(judged - set(order))]
    return listed, premises, now[start]


def inspect(reader, adopted, asked, limit):
    require(1 <= limit <= 256 and len(asked) <= 64 and len(set(asked)) == len(asked))
    given = parse(adopted)
    vault = given[0]
    scope = server_scope(reader)
    require(vault in scope[1])
    graph = Graph(reader, vault, limit)
    asked = [parse(name) for name in asked]
    require(all(key[0] == vault for key in asked))

    # Walk back from the adopted line to its question, then forward to today's answer.
    start, line = given, graph.node(given)
    require(line["category"] == "supersedes" and line["words"] in ("yes", "no"))
    visited = {given}
    while line["category"] == "supersedes":
        start, = line["outgoing"]
        require(start not in visited)
        visited.add(start)
        line = graph.node(start)
    order, judged = graph.survey(start, asked)
    graph.dangling()
    found = graph.questions[ref(start)]
    require(adopted in found["history"])
    questions, premises, standing = report(graph.questions, graph.edges.values(), ref(start),
                                           order, judged, [ref(key) for key in asked])
    # The latest line is not always an answer that can be relied on.
    state = ("replaced" if found["answer"] != adopted
             else "disputed" if found["disputes"]
             else "current" if standing["status"] == "answered"
             else "invalidated" if standing["status"] == "invalidated"
             else "outdated" if "outdated_by" in standing else "awaiting")
    result = dict(
        coverage="complete",
        adopted=dict(ref=adopted, question=ref(start), answer=graph.node(given)["words"],
                     state=state, current=found["answer"], disputes=found["disputes"]),
        questions=questions, premises=premises,
        retired=sorted((dict(dependency=edge["ref"], by=edge["retired"],
                             objections=edge["objections"])
                        for edge in graph.edges.values() if edge["retired"]),
                       key=lambda item: item["dependency"]),
        restored=sorted((dict(dependency=edge["ref"], by=edge["restored"])
                         for edge in graph.edges.values() if edge["restored"]),
                        key=lambda item: item["dependency"]),
        # Every objection that was read, also one to another objection or to a retired line.
        objections=sorted((dict(ref=ref(key), against=sorted(map(ref, line["outgoing"])),
                                replaced_by=line["replaced"])
                           for key, line in graph.lines.items()
                           if line["category"] == "contradiction"),
                          key=lambda item: item["ref"]))
    # The same principal, chain and vaults must answer from the first call to the last.
    require(server_scope(reader) == scope)
    return result, graph.locations, scope


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--limit", type=int, default=128)
    parser.add_argument("--adopted", required=True, metavar="REF",
                        help="the answer line that was adopted")
    parser.add_argument("--question", dest="asked", action="append", default=[], metavar="REF",
                        help="a question to place even if nothing ties it to the answer")
    args = parser.parse_args()
    names = [args.adopted, *args.asked]
    try:
        require(1 <= args.limit <= 256 and len(args.asked) <= 64)
        require(len({parse(name)[0] for name in names}) == 1)
        require(len(set(args.asked)) == len(args.asked))
    except record.Stop:
        parser.error("expected a limit from 1 to 256, one adopted answer and at most 64 "
                     "distinct questions, all as full references in one vault")
    try:
        reader = Reader(args)
        inputs = reader, args.adopted, args.asked, args.limit
        result = inspect(*inputs)
        require(inspect(*inputs) == result)
    except (record.Stop, OSError, subprocess.SubprocessError, ValueError, LookupError,
            TypeError, AttributeError, RecursionError):
        print(json.dumps(INCOMPLETE))
        return 1
    print(json.dumps(result[0], sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
