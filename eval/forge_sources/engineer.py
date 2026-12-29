#!/usr/bin/env python3
"""The second engineer: was not in the review, and answers from the memory alone.

    python3 eval/forge_sources/engineer.py --binary <exograph> --root <root> < task.json > answers.json

Python standard library only, no model. `run.py` starts this as a process of its own and
gives it, on stdin, who it is and the questions as text:

    {"as": "person:ines", "for": [], "client": {"name": ..., "version": ...},
     "questions": ["Why was doubling the wait rejected in review?", ...]}

It is not given the case, the exports, a line id, a path or a commit.

The questions are answered by the rule of the cold handoff (`eval/handoff/reader.py`),
whose code this runs: search the notes for the question's words, keep the lines that hold
every one of them, follow each replaced line to the line that replaces it, and cite what
is left. No such line means unknown. Two things are cited differently here:

- a source is a whole file, one wording of one comment. It is cited by its path and
  checksum and returned whole, with the other wordings of the same comment that the vault
  holds: the later ones, and those with the same time, whose order is not known. The same
  is done for the sources of a replaced line;
- the commits a line is pinned to are cited with the drift the server reports for them
  and with the code at the pin, where the mirror has the commit.

A second process is given **probes** instead of questions, by the same person:

    {"as": ..., "probes": {"kinds": {"query": "failed webhook", "of": ["decision", "proposal"]},
     "phrases": ["seven and a half minutes", ...], "vault": "team/webhooks",
     "repository": "example.test/juniper/webhooks", "commits": ["7bd53d7a...", ...]}}

`kinds` asks `search` for the lines of one category at a time, and for the count of each.
`phrases` asks for each phrase, literally, in the notes, in the commit messages of the
mirror and in its diffs, which together are all that Git alone has. `commits` asks whether
the mirror has a commit. A hit counts only where it was asked for: a note of that vault,
a commit of that repository, in the scope of the search.

The identity probes run separately for each reader. They get a map of question names to
references and resolve them using only visible sources. The runner scores the results.

In each process an answer that says it is not whole is an error: a search that names a
scope it skipped, an index it lacks or a scan it stopped (`skipped`, `unindexed`,
`partial`), and any answer with something cut from it (`cut`). One thing is not an
error, and only where a question is answered: `match: "partial"`, which says that no line
holds every word of the question. That is the server's way to say "nothing fits", and the
rule above then finds no line and answers unknown.
"""

import argparse
import importlib.util
import json
import os
import re
import sys

import identity

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL = os.path.dirname(HERE)


def load(name, *path):
    """A module of another evaluation, by its file: two directories here have a `run.py`."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(EVAL, *path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


handoff = load("handoff_reader", "handoff", "reader.py")
mcp = sys.modules["mcp"]        # eval/mcp.py, which the handoff's reader has just imported


def cut(value):
    """Does an answer say, anywhere in it, that something was cut from it (3.2)?"""
    if isinstance(value, dict):
        return value.get("cut") is True or any(cut(v) for v in value.values())
    return isinstance(value, list) and any(cut(v) for v in value)


def unfinished(body):
    """What an answer says it left out, as a text, or None when it says it is whole."""
    short = {k: body[k] for k in ("partial", "unindexed", "skipped") if body.get(k)}
    if cut(body):
        short["cut"] = True
    return json.dumps(short, sort_keys=True) if short else None


def place_of(anchor):
    """(what a `code://` pin starts with up to its `#`, what it names there, its commit)."""
    place, _, rest = anchor.partition("#")
    fragment, _, commit = rest.rpartition("@")
    return place, fragment, commit


def at_fragment(loc, fragment):
    """Is a place the server read from the one a pin names: that line, or that symbol?"""
    lines = loc.get("lines")
    if not (isinstance(lines, list) and len(lines) == 2):
        return False
    if re.fullmatch(r"L[0-9]+", fragment):
        return lines[0] <= int(fragment[1:]) <= lines[1]
    return loc.get("symbol") == fragment


def only(hits, scope, **where):
    """The hits, if each is of the scope and the vault or repository that was asked for."""
    for h in hits:
        if h["scope"] != scope or any(h["loc"].get(k) != v for k, v in where.items()):
            raise RuntimeError("a search of %s in %s gave a hit from elsewhere: %s" % (
                scope, json.dumps(where), json.dumps({"scope": h["scope"], "loc": h["loc"]})))
    return hits


class Engineer(handoff.Reader):
    def __init__(self, server):
        super().__init__(server)
        self.siblings = {}      # the other wordings beside a source file, for one question

    def call(self, tool, args):
        body = super().call(tool, args)
        short = unfinished(body)
        if short:
            raise RuntimeError("%s %s did not give a whole answer: %s" % (tool, json.dumps(args), short))
        return body

    def source(self, vault, cited):
        """The file a line cites, whole."""
        out = {"target": cited["target"], "resolved": cited["resolved"], "place": None, "text": None}
        if "at" in cited:
            out["at"] = cited["at"]
        if cited["resolved"]:
            body = self.note(vault, cited["target"])
            out["place"] = {k: body["loc"][k] for k in ("vault", "note", "checksum")}
            out["text"] = body["text"]
            out.update(self.beside(vault, body["loc"]["note"]))
        return out

    def beside(self, vault, note):
        """The other wordings of the item a source file is one wording of: the files in its
        directory. A file's name starts with the time of its wording, so a later time is a
        later wording. Of two with the same time, nothing says which came first."""
        if (vault, note) not in self.siblings:
            directory = note.rsplit("/", 1)[0]
            hits = only(self.pages({"query": "^revision: ", "mode": "regex", "scope": ["notes"], "vault": [vault],
                                    "path": directory, "limit": 50}), "notes", vault=vault)
            time = lambda path: path.rsplit("/", 1)[1].split("-", 1)[0]      # noqa: E731
            others = sorted({h["loc"]["note"] for h in hits} - {note})
            if any(o.rsplit("/", 1)[0] != directory for o in others):
                raise RuntimeError("a search under %s gave files from elsewhere: %r" % (directory, others))
            self.siblings[vault, note] = {"later": [o for o in others if time(o) > time(note)],
                                          "same_time": [o for o in others if time(o) == time(note)]}
        return self.siblings[vault, note]

    def pinned(self, anchor):
        """The code at a pin and where the server read it (repository, file and lines, which
        the answer key compares one by one), or None when the server says it finds
        nothing there (`not_found`) for a pin whose drift is unresolved. Any other failure
        is an error. `not_found` alone does not say what is missing: that it is the commit
        is what the probes show, where the server and git are asked for each commit. Code
        that comes must come from the pin's own repository, file and commit, and from the
        line or the symbol the pin names."""
        args = {"anchor": anchor["anchor"]}
        ok, body, _ = self.server.call("read", args)
        self.calls.append({"tool": "read", "args": args, "ok": ok, "bytes": self.wire.last, "body": body})
        if not ok:
            if anchor["drift"] != "unresolved" or body.get("error", {}).get("code") != "not_found":
                raise RuntimeError("read of %s, drift %s: %s" % (anchor["anchor"], anchor["drift"], json.dumps(body)))
            return {"anchor": anchor["anchor"], "drift": anchor["drift"], "pinned": None, "place": None}
        loc = body["loc"]
        place, fragment, commit = place_of(anchor["anchor"])
        if not (isinstance(loc.get("repo"), str) and isinstance(loc.get("path"), str)) \
                or "code://%s/%s" % (loc["repo"], loc["path"]) != place or loc.get("commit") != commit \
                or not at_fragment(loc, fragment):
            raise RuntimeError("read of %s gave the code of another place: %s" % (anchor["anchor"], json.dumps(loc)))
        if body["truncated"] or unfinished(body):
            raise RuntimeError("read of %s did not give the whole of it: %s" % (anchor["anchor"], json.dumps(body)))
        return {"anchor": anchor["anchor"], "drift": anchor["drift"], "pinned": body["text"],
                "place": {"repo": loc["repo"], "path": loc["path"], "lines": loc["lines"]}}

    def cite(self, line):
        loc = line["loc"]
        replaces = []
        for p in line["pointers"]:
            if p["type"] == "supersedes":
                old = self.line(loc["vault"], p["target"], p["line_id"]) if p["resolved"] else None
                replaces.append({
                    "line_id": p["line_id"], "place": self.place(old["loc"]) if old else None,
                    "valid": old.get("valid") if old else None,
                    "sources": [self.source(loc["vault"], s) for s in old["sources"]] if old else None})
        return {
            "line_id": loc["line_id"], "place": self.place(loc), "category": line["category"],
            "provenance": line["provenance"], "by": line["author"],
            "written": line.get("written"), "date": line.get("date"), "valid": line.get("valid"),
            "replaces": replaces,
            "sources": [self.source(loc["vault"], s) for s in line["sources"]],
            "anchors": [self.pinned(a) for a in line["anchors"]],
        }

    def answer(self, question):
        self.siblings = {}      # like the notes, asked for again with each question
        return super().answer(question)

    def exact(self, args):
        """One answer of a search that is not a question: every hit must hold what was asked."""
        body = self.call("search", args)
        if "match" in body:
            raise RuntimeError("search %s gave hits that hold part of it: %s" % (json.dumps(args), body["match"]))
        return body

    def pages(self, args):
        """Every hit of one search that looked at everything it was asked to."""
        hits = []
        for _ in range(handoff.MAX_PAGES):
            body = self.exact(args)
            hits += body["hits"]
            if not body["more"]:
                return hits
            args = dict(args, cursor=body["cursor"])
        raise RuntimeError("search still had more after %d pages: %s" % (handoff.MAX_PAGES, json.dumps(args)))

    def kinds(self, query, of, vault):
        """For each category: the ids of the lines the server gives for it that hold the
        query's words, and whatever else it gives, which should be nothing. Then the
        server's own count of each category."""
        lines, strays = {}, {}
        for kind in of:
            hits = self.pages({"query": query, "scope": ["notes"], "kind": [kind], "verbosity": "detailed",
                               "limit": 50})
            typed = [h for h in hits if h["scope"] == "notes" and h["loc"].get("vault") == vault
                     and "line_id" in h["loc"] and h["line"]["category"] == kind]
            lines[kind] = sorted(h["loc"]["line_id"] for h in typed)
            strays[kind] = sorted(json.dumps(h["loc"], sort_keys=True) for h in hits if h not in typed)
        body = self.exact({"query": query, "scope": ["notes"], "group_by": "kind"})
        if body["more"]:
            raise RuntimeError("the categories of %r did not come in one answer" % query)
        keys = [g["key"] for g in body["groups"]]
        if len(set(keys)) != len(keys):
            raise RuntimeError("the categories of %r name one twice: %r" % (query, keys))
        # Hits in source files have no category; their group has the empty key.
        return {"lines": lines, "strays": strays,
                "counts": {g["key"]: g["count"] for g in body["groups"] if g["key"]}}

    def phrase(self, phrase, vault, repository):
        """Where a phrase is, word for word: in which source files and note lines of the
        vault, and in which commits of the mirror, by message and by diff."""
        notes = only(self.pages({"query": phrase, "mode": "literal", "scope": ["notes"], "limit": 50}),
                     "notes", vault=vault)
        git = {scope: only(self.pages({"query": phrase, "mode": "literal", "scope": [scope], "repo": [repository],
                                       "limit": 50}), scope, repo=repository) for scope in ("commits", "diffs")}
        places = [json.dumps(h["loc"], sort_keys=True) for h in notes]
        if len(set(places)) != len(places):
            raise RuntimeError("search gave one place twice for %r: %s" % (phrase, sorted(places)))
        return {
            "sources": sorted({h["loc"]["note"] for h in notes if h["loc"]["note"].startswith("sources/")}),
            "lines": sorted(h["loc"]["line_id"] for h in notes if "line_id" in h["loc"]),
            "messages": sorted({h["loc"]["commit"] for h in git["commits"]}),
            "diffs": sorted({h["loc"]["commit"] for h in git["diffs"]}),
        }

    def identities(self, questions):
        """Discover the caller's sources through search. Never open a link outside that set."""
        hits = only(self.pages({"query": "^revision: ", "mode": "regex", "scope": ["notes"],
                                "path": "sources/forge", "limit": 50}), "notes")
        places = sorted({(h["loc"]["vault"], h["loc"]["note"]) for h in hits})
        sources = [identity.Source(v, n, self.note(v, n)) for v, n in places]
        threads = sorted({s.url for s in sources if s.kind == "description"})
        answers = {k: identity.advice(sources, **q) if isinstance(q, dict) else identity.attribute(sources, threads, q)
                   for k, q in questions.items()}
        return {"visible": [s.place for s in sources], "threads": threads, "answers": answers}

    def has_commit(self, repository, commit):
        args = {"repo": repository, "commit": commit}
        ok, body, _ = self.server.call("read", args)
        self.calls.append({"tool": "read", "args": args, "ok": ok, "bytes": self.wire.last, "body": body})
        if ok and (body["loc"].get("repo"), body["loc"].get("commit")) != (repository, commit):
            raise RuntimeError("read of commit %s gave another: %s" % (commit, json.dumps(body["loc"])))
        if ok and unfinished(body):
            # `truncated` alone is fine here: a commit is there however much of its diff came.
            raise RuntimeError("read of commit %s did not give a whole answer: %s" % (commit, unfinished(body)))
        if not ok and body.get("error", {}).get("code") != "not_found":
            raise RuntimeError("read of commit %s: %s" % (commit, json.dumps(body)))
        return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    task = json.load(sys.stdin)
    caller = ["--as", task["as"]] + [x for f in task["for"] for x in ("--for", f)]
    server = mcp.Server(args.binary, args.root, caller, check_shapes=True)
    timer = handoff.kill_after(handoff.LIMIT, server)
    try:
        server.handshake(task["client"]["name"], task["client"]["version"])
        engineer = Engineer(server)
        out = {}
        if "identity" in task:
            out["identity"] = engineer.identities(task["identity"])
            out["calls"] = engineer.calls
        if "questions" in task:
            out["answers"] = []
            for q in task["questions"]:
                lines, held, passed_over = engineer.answer(q)
                # The lines of notes the search gave that do not hold every word of the question.
                near = sorted({h["loc"]["line_id"] for c in engineer.calls if c["tool"] == "search" and c["ok"]
                               for h in c["body"].get("hits", []) if "line_id" in h["loc"]} - set(held))
                out["answers"].append({"lines": lines, "held": held, "passed_over": passed_over,
                                       "passed_over_lines": near,
                                       "calls": engineer.calls})
        if "probes" in task:
            probes = task["probes"]
            engineer.calls, engineer.notes = [], {}
            out["kinds"] = engineer.kinds(probes["kinds"]["query"], probes["kinds"]["of"], probes["vault"])
            out["phrases"] = {p: engineer.phrase(p, probes["vault"], probes["repository"]) for p in probes["phrases"]}
            out["commits"] = {c: engineer.has_commit(probes["repository"], c) for c in probes["commits"]}
            out["calls"] = engineer.calls
    finally:
        code = server.close()
        timer.cancel()
    if code != 0:
        raise RuntimeError("the server exited with status %r" % code)
    json.dump(dict(out, violations=server.violations + engineer.disagreements), sys.stdout)


if __name__ == "__main__":
    main()
