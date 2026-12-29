#!/usr/bin/env python3
"""The server of server.py, whose answers also say whether a program can go on or must stop.

Start it in place of server.py, with the same options. The tool, its arguments and every field of
its answer stay as they are. Each answer gets one field more, `decision` (README.md). It is here
because packaging/resolve pins the bytes of server.py.
"""

from collections import Counter
import json

import server   # first: it says where the resolver is
import current_answer as resolver
from current_answer import cut_short, key_of, line_id, links_of, note_of

SETTLES = ("supersedes", "endorses")   # the pointers that the resolver follows to see what holds
TOOL = dict(server.TOOL, description=server.TOOL["description"]
            + " A program acts on decision.answer only, which is null unless decision.status is supported."
              " Otherwise put decision.next_question to a person.")
# By what keeps an answer back. The resolver's own reasons keep their names, but for the first two.
CODES = {"incomplete": "partial_coverage", "damaged_text": "partial_coverage"}
QUESTIONS = {
    "cycle": "Recorded lines replace or endorse each other in a circle. Which one holds?",
    "partial_coverage": "Not everything could be read and checked. Can the question be narrowed to fewer notes, or the record be checked by hand?",
    "unresolved_pointer": "A line points at a line, source or code that could not be identified. What was meant?",
    "missing_evidence": "No source was confirmed for the line that holds. What does it rest on?",
    "same_name": "Several notes have this name. Which one is meant?",
    "no_vault": "No such vault is readable here. Which vault is meant, and who can read it?",
    "no_such_project": "No readable note has this name. Which note is meant, and who can read it?",
    "leads_only": "What was found is no answer by itself. Does one of the leads settle it?",
    "unconfirmed": "Nobody has stated or endorsed what was found. Does a person confirm it?",
    "unconfirmed_replacement": "A decision was replaced by a line that nobody has confirmed. Does the replacement stand?",
    "indirect": "The line that holds is tied to the question by too little. Does it answer it?",
    "undated": "A line that bears on the answer does not say when it holds. From which day does it?",
    "not_yet": "What was decided starts later. What holds until then?",
}


class Watched(server.Session):
    """A session that also keeps which lines the resolver examines, and what the server says of where they point."""

    latest = None

    def __init__(self, *launch):
        Watched.latest = self   # first: the server may not start
        self.begin()
        super().__init__(*launch)

    def begin(self):
        """Forgets all that was seen. The resolver reads the record more than once, and its answer is that of
        the last time: a note can have changed since an earlier one, and a line seen then be gone."""
        self.examined = set()   # each line that bears on the answer is, whatever led to it: its links are asked for
        self.astray = set()   # point at something that was not found, or do not say what they settle
        self.ahead = {}   # what each line replaces or endorses, by the links: a copy in another note is another line
        self.passages = {}   # the lines that each line cites, by its text, each with the name it gives the note
        self.cited = {}   # and those that its links lead to, each with its note: none if the note does not hold it
        self.failed = False

    def call(self, tool, args):
        ok, body = super().call(tool, args)
        try:
            if tool == "links":
                self.examined.add(key_of(args))
            if ok and not cut_short(body):   # the resolver makes nothing of what was cut
                self.watch(body)
        except Exception:   # the answer stays what it is, and there is nothing to act on
            self.failed = True
        return ok, body

    def watch(self, body):
        for line in (body.get("lines") or []) + [hit["line"] for hit in body.get("hits") or [] if "line" in hit]:
            lost = (not all(x["resolved"] is True for x in line["pointers"] + line["sources"])
                    or not all(x["drift"] in ("none", "changed", "gone") for x in line["anchors"])
                    or line["category"] in ("supersedes", "contradiction", "endorsed") and not line["pointers"])
            (self.astray.add if lost else self.astray.discard)(key_of(line["loc"]))
        if "text" in body:   # of a note, from the first of its lines that were read
            rows, first = body["text"].split("\n"), (body["loc"].get("lines") or [1])[0]
            for line in body.get("lines") or []:
                at = line["loc"]["lines"][0] - first
                if 0 <= at < len(rows) and line_id(rows[at]) == line["loc"]["line_id"]:
                    self.passages[key_of(line["loc"])] = {(name, to) for name, to, cites, _ in links_of(rows[at]) if cites and to}
        for edge in body.get("edges") or []:
            if edge["name"] in SETTLES and "line_id" in edge["from"] and "line_id" in edge["to"]:
                self.ahead.setdefault(key_of(edge["from"]), set()).add(key_of(edge["to"]))
            if edge["name"] == "src" and "line_id" in edge["from"] and "line_id" in edge["to"]:
                self.cited.setdefault(key_of(edge["from"]), set()).add((note_of(edge["to"]), edge["to"]["line_id"]))

    def uncited(self):
        """The lines examined that cite a line which their links do not lead to. Of such a citation the server
        says only that its note is there, and nowhere which note it takes a name for. But one citation leads to
        one line at most. So a line id that is cited under several names has to be found in as many notes: the
        same id in another note stands for no citation but its own."""
        def times(pairs):
            return Counter(to for _, to in pairs)
        return {line for line in self.examined   # an id that is left was cited more often than it was found
                if times(self.passages.get(line, ())) - times(self.cited.get(line, ()))}

    def circle(self):
        """The lines that replace or endorse each other in a circle. A line id is a digest of its line, pointers
        included, so notes as people write them hold no circle. The resolver only stops at one."""
        def onward(ident):
            seen, todo = set(), [ident]
            while todo:
                new = self.ahead.get(todo.pop(), set()) - seen
                seen |= new
                todo += new
            return seen
        return sorted(ident for ident in self.ahead if ident in onward(ident))


def decide(answer, session):
    """The `decision` for an answer of the resolver. It goes by the record's own relations: never by which
    line is newer, comes first or is written more often, and never by what a line says."""
    if session.failed:
        raise ValueError("what the server said of a line could not be read")
    state, reason, current = answer["state"], answer["reason"], answer["current"]
    lines = [x for name in ("current", "previous", "unconfirmed", "undated", "upcoming") for x in answer[name]]
    listed = [x["id"] for x in lines]
    doubts = {}
    if state == "unknown" and reason != "no_evidence":
        circle = session.circle() if reason == "incomplete" else []
        if circle:
            doubts["cycle"] = circle
        doubts[CODES.get(reason, reason)] = [note_of(x) for x in answer.get("projects", [])] or listed
    unresolved = session.astray & session.examined | session.uncited() | {
        x["id"] for x in lines if any(s["file"] is None for s in x["sources"])}
    if unresolved:
        doubts["unresolved_pointer"] = sorted(unresolved)
    missing = [x["id"] for x in current if not x["has_source"]]
    if missing:
        doubts["missing_evidence"] = sorted(missing)

    line, references = None, []
    if state == "disputed":
        status, references = "conflict", sorted(x["id"] for x in current)
        question = ("%d recorded lines hold on %s and nothing settles them. Which one holds, or what replaces them all?"
                    % (len(current), answer["on"]))
    elif doubts:
        status, question = "uncertain", QUESTIONS[next(iter(doubts))]
    elif state == "current":
        status, question, line = "supported", None, current[0]["id"]
        references = [line] + list(dict.fromkeys(
            [e["id"] for e in current[0]["endorsed_by"]]
            + [note_of(s["file"]) for s in current[0]["sources"]]
            + [a["anchor"] for a in current[0]["anchors"] if a["drift"] in ("none", "changed")]))
        if not all(x and isinstance(x, str) for x in references):
            raise ValueError("evidence without a name")
    elif state == "previous":
        status, references = "ended", sorted(x["id"] for x in answer["previous"])
        question = "What was decided no longer holds on %s. What applies now?" % answer["on"]
    else:
        status = "not_found"
        question = "No line with these words was found in what is readable here. Is it recorded in other words, or still to be decided?"
    return {"status": status, "answer": line, "references": references,
            "uncertainty": [{"code": code, "references": ids} for code, ids in doubts.items()],
            "next_question": question}


plain = server.resolve
read_once = resolver._answer


def reading(client, *asked):
    """One reading of the record from its start. Only the last counts, as for the resolver."""
    client.begin()
    return read_once(client, *asked)


def resolve(launch, args):
    result = plain(launch, args)   # one at a time, each with a session of its own
    answer = result["structuredContent"]
    try:
        answer["decision"] = decide(answer, Watched.latest)
    except Exception:   # what a server says can be malformed: stop then, and go on with the next question
        answer["decision"] = {"status": "uncertain", "answer": None, "references": [],
                              "uncertainty": [{"code": "partial_coverage", "references": []}],
                              "next_question": QUESTIONS["partial_coverage"]}
    result["content"] = [{"type": "text", "text": json.dumps(answer)}]
    return result


def main():
    server.Session, server.resolve, server.TOOL, resolver._answer = Watched, resolve, TOOL, reading
    server.main()


if __name__ == "__main__":
    main()
