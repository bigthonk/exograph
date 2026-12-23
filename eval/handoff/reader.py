#!/usr/bin/env python3
"""The second agent: answers questions from the memory alone, over one stdio session.

    python3 eval/handoff/reader.py --binary <exograph> --root <root> < task.json > answers.json

Python standard library only, no model. `run.py` starts this as a process of its own and
gives it, on stdin, who it is and the questions as text:

    {"as": "agent:codex", "for": ["person:alice"], "client": {"name": ..., "version": ...},
     "questions": ["What is the Juniper launch day?", ...]}

It is not given the case, the expected ids, or anything the writers' sessions said. The
answers come back in the order of the questions.

The rule it answers by is fixed and the same for every question:

1. Search the notes for the question's words, without the stop words below.
2. Keep the observation lines that themselves hold every one of those words. A line's
   words are its category, its text and its provenance tag; links, the stamp and what
   follows it (sources, date) are left out, so citing a note called "Juniper sync" does
   not make a line about Juniper.
3. Where a line has been superseded, go to the line that supersedes it, to the end.
4. Cite each line that is left: where it is, who wrote it and for whom, its provenance,
   the line it replaced, and the source message behind it, each read from the server.
5. No such line: the answer is unknown, which is an empty list. A line that shares only
   some of the words is never offered instead.

The rule is lexical. It cannot see that two different words mean the same thing.
"""

import argparse
import json
import os
import re
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp  # noqa: E402

STOP = frozenset("a about an and as at by do does for from has have in is it its of on only or our "
                 "still that the their there this to was we were what when which who why with".split())
# A canonical line is category, text, provenance, stamp, sources, date (docs/CONTRACT.md 4.2).
LINK_OR_TAIL = re.compile(r"\[\[.*?\]\]|\(by:[^)]*\).*")
LIMIT = 120         # seconds for one session: it takes about one
MAX_PAGES = 20      # of one search; a cursor that never ends is an error
MAX_LINES = 2000    # the most `read` serves in one answer (docs/contract/tools-v2.json)


def words(text):
    return [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in STOP]


def holds(line, question):
    """Whether an observation line, verbatim, holds every word of the question."""
    return set(words(question)) <= set(words(LINK_OR_TAIL.sub(" ", line)))


class Wire:
    """The server's stdout, counting the bytes of each response line."""

    def __init__(self, stream):
        self.stream = stream
        self.last = 0

    def readline(self):
        line = self.stream.readline()
        self.last = len(line)
        return line


class Reader:
    def __init__(self, server):
        self.server = server
        self.wire = server.proc.stdout = Wire(server.proc.stdout)
        self.calls = []     # of the question being answered
        self.notes = {}     # likewise: each question pays for all it reads
        self.disagreements = []     # between what `search` and `read` say of one line

    def call(self, tool, args):
        ok, body, _ = self.server.call(tool, args)
        self.calls.append({"tool": tool, "args": args, "ok": ok, "bytes": self.wire.last, "body": body})
        if not ok:
            raise RuntimeError("%s %s: %s" % (tool, json.dumps(args), json.dumps(body)))
        return body

    def note(self, vault, name):
        """A whole note by path or title: the answer of `read`."""
        if (vault, name) not in self.notes:
            body = self.call("read", {"vault": vault, "note": name, "verbosity": "detailed",
                                      "max_lines": MAX_LINES})
            # A whole note has no `lines` in its location: its text starts at line 1.
            if body["truncated"] or "lines" in body["loc"]:
                raise RuntimeError("%s/%s did not come whole in one answer" % (vault, name))
            self.notes[vault, name] = body
            self.same_list(body)
        return self.notes[vault, name]

    def line(self, vault, name, line_id):
        """One observation line of a note, as `read` types it, or None."""
        for line in self.note(vault, name).get("lines") or []:
            if line["loc"].get("line_id") == line_id:
                return line
        return None

    def verbatim(self, vault, name, number):
        return self.note(vault, name)["text"].split("\n")[number - 1]

    def current(self, loc, seen=()):
        """The lines that hold now in place of the one at `loc`: itself, unless superseded."""
        if loc["line_id"] in seen:
            raise RuntimeError("line %s supersedes itself" % loc["line_id"])
        line = self.line(loc["vault"], loc["note"], loc["line_id"])
        if line is None:
            raise RuntimeError("no line %s in %s/%s" % (loc["line_id"], loc["vault"], loc["note"]))
        later = line.get("superseded_by") or []
        if not later:
            return [line]
        for l in later:
            there = self.line(l["vault"], l["note"], l["line_id"])
            if there and there["loc"] != l:
                self.disagreements.append("line %s is superseded by one at %s, which is at %s" % (
                    loc["line_id"], json.dumps(l), json.dumps(there["loc"])))
        return [x for l in later for x in self.current(l, tuple(seen) + (loc["line_id"],))]

    def place(self, loc):
        """A location as an answer cites it."""
        return {"vault": loc["vault"], "note": loc["note"], "lines": loc["lines"],
                "checksum": loc["checksum"], "text": self.verbatim(loc["vault"], loc["note"], loc["lines"][0])}

    def source(self, vault, cited):
        """The message a line cites: `at` is a message number, 'm4'."""
        out = {"title": cited["target"], "at": cited.get("at"), "resolved": cited["resolved"], "place": None}
        if cited["resolved"]:
            body = self.note(vault, cited["target"])
            for number, text in enumerate(body["text"].split("\n"), 1):
                if text.startswith("%s " % cited.get("at")):
                    out["place"] = {"vault": body["loc"]["vault"], "note": body["loc"]["note"],
                                    "lines": [number, number],
                                    "checksum": body["loc"]["checksum"], "text": text}
        return out

    def cite(self, line):
        loc = line["loc"]
        replaces = []
        for p in line["pointers"]:
            if p["type"] == "supersedes":
                old = self.line(loc["vault"], p["target"], p["line_id"]) if p["resolved"] else None
                replaces.append({"line_id": p["line_id"], "place": self.place(old["loc"]) if old else None,
                                 "valid": old.get("valid") if old else None})
        return {
            "line_id": loc["line_id"], "place": self.place(loc), "category": line["category"],
            "provenance": line["provenance"], "by": line["author"],
            "written": line.get("written"), "date": line.get("date"), "valid": line.get("valid"),
            "replaces": replaces,
            "sources": [self.source(loc["vault"], s) for s in line["sources"]],
        }

    def same_list(self, body):
        """A note's `superseded` list, which a concise `read` has too, must be what its
        typed lines say."""
        typed = [{"line": x["loc"]["lines"][0], "by": x["superseded_by"]}
                 for x in body.get("lines") or [] if x.get("superseded_by")]
        if (body.get("superseded") or []) != typed:
            self.disagreements.append("%s: superseded is %s, its lines say %s" % (
                body["loc"]["note"], json.dumps(body.get("superseded")), json.dumps(typed)))

    def same_line(self, hit):
        """A client may stop at the hit, so all it says of its line must be what `read`
        says: its text, where it is, what it is, and where the lines that supersede it are."""
        loc = hit["loc"]
        read = self.line(loc["vault"], loc["note"], loc["line_id"])
        if (loc, hit["line"], hit.get("superseded_by"), hit["text"]) != (
                read["loc"], read, read.get("superseded_by"),
                [self.verbatim(loc["vault"], loc["note"], read["loc"]["lines"][0])]):
            self.disagreements.append("line %s: search says %s, read says %s" % (
                loc["line_id"], json.dumps(hit), json.dumps(read)))

    def superseded(self):
        """Every line of the notes read for this question, and the lines said to supersede it."""
        return {x["loc"]["line_id"]: sorted(l["line_id"] for l in x.get("superseded_by") or [])
                for body in self.notes.values() for x in body.get("lines") or []}

    def answer(self, question):
        """The lines that answer the question, the ids of the lines `search` gave that hold
        all its words, and how many hits shared only some."""
        self.calls, self.notes = [], {}
        args = {"query": " ".join(words(question)), "scope": ["notes"], "verbosity": "detailed", "limit": 50}
        hits = []
        for _ in range(MAX_PAGES):
            body = self.call("search", args)
            hits += body["hits"]
            if not body["more"]:
                break
            args = dict(args, cursor=body["cursor"])
        else:
            raise RuntimeError("search still had more after %d pages: %s" % (MAX_PAGES, args["query"]))
        found, held, passed_over = {}, [], 0
        for hit in hits:
            if "line_id" in hit["loc"] and holds("\n".join(hit["text"]), question):
                self.same_line(hit)
                held.append(hit["loc"]["line_id"])
                for line in self.current(hit["loc"]):
                    found.setdefault((line["loc"]["vault"], line["loc"]["note"], line["loc"]["line_id"]), line)
            else:
                passed_over += 1
        return [self.cite(line) for line in found.values()], held, passed_over


def kill_after(seconds, server):
    """A server that never answers is killed, which ends the wait for its next line."""
    timer = threading.Timer(seconds, server.proc.kill)
    timer.start()
    return timer


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    task = json.load(sys.stdin)
    caller = ["--as", task["as"]] + [x for f in task["for"] for x in ("--for", f)]
    server = mcp.Server(args.binary, args.root, caller, check_shapes=True)
    timer = kill_after(LIMIT, server)
    try:
        server.handshake(task["client"]["name"], task["client"]["version"])
        reader = Reader(server)
        out = []
        for q in task["questions"]:
            lines, held, passed_over = reader.answer(q)
            out.append({"lines": lines, "held": held, "passed_over": passed_over,
                        "superseded": reader.superseded(), "calls": reader.calls})
    finally:
        code = server.close()
        timer.cancel()
    if code != 0:
        raise RuntimeError("the server exited with status %r" % code)
    json.dump({"answers": out, "violations": server.violations + reader.disagreements}, sys.stdout)


if __name__ == "__main__":
    main()
