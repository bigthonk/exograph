"""Rank open yes/no questions by the selected decisions their answers could change."""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decision-watch"))
from watch import parse, read_line, readable_vaults, record, ref, relations, require  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_request  # noqa: E402
import proposal  # noqa: E402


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

    def call(self, tool, args):
        """Use the same one-shot reader for the reproduction checker's page API."""
        require(tool == "read")
        try:
            body = self.must(tool, **args)
        except subprocess.CalledProcessError:
            return False, {}, None
        require(args["vault"] in body["vaults"])
        return True, body, None


class Graph:
    def __init__(self, reader, vault, limit):
        self.reader, self.vault, self.limit = reader, vault, limit
        self.today = date.today()
        self.notes = {}
        self.locations = {}
        self.paths = {}
        self.checks = {}
        self.edges = 0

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

    def node(self, key):
        obs, text = self.read(key)
        require(obs["provenance"] == "stated" and not obs["anchors"] and not obs["sources"])
        require(not record.EFFECTIVE.match(text))
        require(date.fromisoformat(obs["valid"]["from"]) <= self.today)
        outgoing, updates, disputes = set(), set(), set()
        for edge in relations(self.reader, key):
            self.edges += 1
            require(self.edges <= 256 and edge["depth"] == 1 and edge["kind"] == "relation")
            source, target = edge["from"], edge["to"]
            require(obs["loc"] in (source, target))
            if source == obs["loc"]:
                expected = "supersedes" if obs["category"] == "supersedes" else "mentions"
                require(edge["name"] == expected)
                outgoing.add(self.remember(target))
            elif edge["name"] == "supersedes":
                updates.add(self.remember(source))
            elif edge["name"] == "contradicts":
                dispute = self.remember(source)
                require(self.read(dispute)[0]["category"] == "contradiction")
                disputes.add(ref(dispute))

        # Unresolved mentions disappear from links. Reconcile distinct declarations
        # by ID so two titles with the same line ID still need two targets.
        pointers = set(record.POINTER.findall(text))
        rest = record.POINTER.sub("", text)
        require("[[" not in rest and "]]" not in rest)
        require(Counter(i for _, i in pointers) == Counter(k[2] for k in outgoing))
        require(updates == {self.remember(loc) for loc in obs.get("superseded_by", [])})
        end = obs["valid"].get("to")
        require(len(updates) <= 1 and bool(updates) == bool(end))
        if end and date.fromisoformat(end) > self.today:
            updates.clear()
        return obs["category"], record.words_of(text), outgoing, updates, disputes

    def question(self, key, words, updates, disputes):
        """A question keeps its identity through a single chain of dated answers."""
        state = "missing"
        current = key
        history = []
        while updates:
            replacement, = updates
            require(replacement[:2] == key[:2] and ref(replacement) not in history)
            kind, state, targets, updates, objections = self.node(replacement)
            require(kind == "supersedes" and targets == {current} and state in ("yes", "no"))
            disputes.update(objections)
            current = replacement
            history.append(ref(current))
        self.checks[ref(key)] = dict(question=words, state="disputed" if disputes else state,
                                     history=history, disputes=sorted(disputes))

    def walk(self, key, ancestors=()):
        # Memoize one shortest route to each leaf. A diamond cannot multiply
        # either the work of expanding a node or a decision's contribution.
        require(key not in ancestors)
        if key in self.paths:
            return self.paths[key]
        kind, words, children, updates, disputes = self.node(key)
        require(words)
        paths = {}
        if kind == "question":
            require(not children)
            self.question(key, words, updates, disputes)
            paths[ref(key)] = [ref(key)]
        else:
            require(kind in ("decision", "report") and children and not updates and not disputes)
            for child in sorted(children):
                for question, tail in self.walk(child, ancestors + (key,)).items():
                    path = [ref(key), *tail]
                    if question not in paths or len(path) < len(paths[question]):
                        paths[question] = path
        self.paths[key] = paths
        return paths


def rank(checks, decisions):
    """Each decision needs all its checks. Vary one answer over the other live possibilities."""
    choices = {}
    questions = {}
    resolved = {key: item for key, item in checks.items() if item["state"] in ("yes", "no")}
    for decision, (priority, yes, no, paths) in sorted(decisions.items()):
        unknown = paths.keys() - resolved.keys()
        blocked = any(checks[key]["state"] == "no" for key in paths)
        if blocked:
            possible = [no]
        elif unknown and yes != no:
            possible = [yes, no]
        else:
            possible = [yes]
        choices[decision] = dict(priority=priority, possible=possible, paths=paths)
        for key in unknown:
            item = questions.setdefault(key, dict(ref=key, **checks[key], effects=[],
                                                  priority=0, affected=0))
            if_yes = possible if blocked or len(unknown) > 1 else [yes]
            item["effects"].append(dict(decision=decision, priority=priority,
                                        path=paths[key], if_yes=if_yes, if_no=[no]))
            if if_yes != [no]:
                item["affected"] += 1
                item["priority"] = max(item["priority"], priority)

    ordered = sorted(questions.values(), key=lambda q: (-q["priority"], -q["affected"], q["ref"]))
    return dict(coverage="complete", ranked=ordered, choices=choices, resolved=resolved)


def inspect(reader, choices, limit, review=None, budget=None):
    require(1 <= limit <= 64 and 1 <= len(choices) <= 16)
    vault = parse(choices[0][1])[0]
    require(vault in readable_vaults(reader))
    graph = Graph(reader, vault, limit)
    decisions = {}
    for weight, name, yes, no in choices:
        key = parse(name)
        require(key[0] == vault and name not in decisions and 1 <= int(weight) <= 100)
        require(yes.strip() == yes and no.strip() == no and yes and no)
        require(graph.read(key)[0]["category"] == "decision")
        decisions[name] = (int(weight), yes, no, graph.walk(key))
    result = rank(graph.checks, decisions)
    if review is not None:
        result["proposal"] = proposal.propose(reader, vault, result["ranked"], review, budget)
    require(vault in readable_vaults(reader))
    return result, graph.locations


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--limit", type=int, default=64)
    parser.add_argument("--budget", type=int,
                        help="consider one reviewed inspection from JSON on stdin at this cost cap")
    parser.add_argument("--export-request", action="store_true",
                        help="with --budget, print only a portable v1 request for review")
    parser.add_argument("--choice", nargs=4, action="append", required=True,
                        metavar=("PRIORITY", "REF", "ALL_YES", "ANY_NO"))
    args = parser.parse_args()
    if args.export_request and args.budget is None:
        parser.error("--export-request requires --budget and a reviewed mapping")
    review = None
    if args.budget is not None:
        try:
            review = proposal.mapping(sys.stdin.buffer, args.budget)
        except (ValueError, OSError, RecursionError):
            if args.export_request:
                parser.error("expected a nonnegative budget and a valid yes/no review of at most "
                             "64 KiB with unique fields and disjoint run IDs")
            parser.error("expected a nonnegative budget and a review of at most 64 KiB")
    try:
        reader = Reader(args)
        inputs = reader, args.choice, args.limit, review, args.budget
        result, locations = inspect(*inputs)
        require(inspect(*inputs) == (result, locations))
        if args.export_request:
            revisions = {ref(key): loc["checksum"] for key, loc in locations.items()}
            print(export_request.export(result["proposal"], revisions))
            return 0
    except export_request.Unsupported as error:
        parser.exit(1, f"No request. {error}\n")
    except (record.Stop, OSError, subprocess.SubprocessError, ValueError, LookupError,
            TypeError, AttributeError, RecursionError):
        if args.export_request:
            parser.exit(1, "No request. Coverage incomplete or changed.\n")
        print(json.dumps(dict(coverage="incomplete", ranked=None)))
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(review is not None and result["proposal"]["status"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
