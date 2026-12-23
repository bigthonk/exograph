#!/usr/bin/env python3
"""The second engineer: was not in the review, and answers from the memory alone.

    python3 eval/forge_sources/engineer.py --binary <exograph> --root <root> < task.json > answers.json

Python standard library only, no model. `run.py` starts this as a process of its own and
gives it, on stdin, who it is and what to ask, as text:

    {"as": "person:ines", "for": [], "client": {"name": ..., "version": ...},
     "questions": ["Why was doubling the wait rejected in review?", ...],
     "kinds": {"query": "failed webhook", "of": ["decision", "proposal"]},
     "phrases": ["seven and a half minutes", ...], "repository": "example.test/juniper/webhooks",
     "commits": ["7bd53d7a...", ...]}

It is not given the case, the exports, a line id or a path.

**Questions** are answered by the rule of the cold handoff (`eval/handoff/reader.py`),
whose code this runs: search the notes for the question's words, keep the lines that hold
every one of them, follow each replaced line to the line that replaces it, and cite what
is left. No such line means unknown. Two things are cited differently here:

- a source is a whole file, one wording of one comment, so it is cited by its path and
  checksum and returned whole, with the later wordings of the same comment that the
  vault holds, and the same is done for the sources of a replaced line;
- the commits a line is pinned to are cited with the drift the server reports for them.

**Kinds** asks `search` for the lines of one category at a time, and for the count of
each. **Phrases** asks for each phrase, literally, in the notes and then in the commit
messages and diffs of the mirror, which is all that Git alone has. **Commits** asks
whether the mirror has a commit.
"""

import argparse
import importlib.util
import json
import os
import sys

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


class Engineer(handoff.Reader):
    def source(self, vault, cited):
        """The file a line cites, whole."""
        out = {"target": cited["target"], "resolved": cited["resolved"], "place": None, "text": None}
        if "at" in cited:
            out["at"] = cited["at"]
        if cited["resolved"]:
            body = self.note(vault, cited["target"])
            out["place"] = {k: body["loc"][k] for k in ("vault", "note", "checksum")}
            out["text"] = body["text"]
            out["later"] = self.later(vault, body["loc"]["note"])
        return out

    def later(self, vault, note):
        """The later wordings of the item a source file is one wording of: the files beside
        it whose names come after its own. A name starts with the time of the wording."""
        if (vault, note) not in self.beside:
            hits = self.pages({"query": "^revision: ", "mode": "regex", "scope": ["notes"], "vault": [vault],
                               "path": note.rsplit("/", 1)[0], "limit": 50})
            self.beside[vault, note] = sorted({h["loc"]["note"] for h in hits if h["loc"]["note"] > note})
        return self.beside[vault, note]

    def answer(self, question):
        self.beside = {}        # like the notes, read again for each question
        return super().answer(question)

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
            "anchors": [{"anchor": a["anchor"], "drift": a["drift"]} for a in line["anchors"]],
        }

    def pages(self, args):
        """Every hit of one search."""
        hits = []
        for _ in range(handoff.MAX_PAGES):
            body = self.call("search", args)
            hits += body["hits"]
            if not body["more"]:
                return hits
            args = dict(args, cursor=body["cursor"])
        raise RuntimeError("search still had more after %d pages: %s" % (handoff.MAX_PAGES, json.dumps(args)))

    def kinds(self, query, of):
        """category -> the ids of the lines of that category that hold the query's words, and
        the server's own count of each category."""
        found = {kind: sorted(h["loc"]["line_id"] for h in self.pages(
            {"query": query, "scope": ["notes"], "kind": [kind], "limit": 50}) if "line_id" in h["loc"])
            for kind in of}
        body = self.call("search", {"query": query, "scope": ["notes"], "group_by": "kind"})
        # Hits in source files have no category; their group has the empty key.
        return {"lines": found, "counts": {g["key"]: g["count"] for g in body["groups"] if g["key"]}}

    def phrase(self, phrase, repository):
        """Where a phrase is, word for word: in which source files and note lines, and in
        which commits of the mirror, by message or by diff."""
        notes = self.pages({"query": phrase, "mode": "literal", "scope": ["notes"], "limit": 50})
        git = self.pages({"query": phrase, "mode": "literal", "scope": ["commits", "diffs"],
                          "repo": [repository], "limit": 50})
        return {
            "sources": sorted(h["loc"]["note"] for h in notes if h["loc"]["note"].startswith("sources/")),
            "lines": sorted(h["loc"]["line_id"] for h in notes if "line_id" in h["loc"]),
            "commits": sorted({h["loc"]["commit"] for h in git}),
        }

    def has_commit(self, repository, commit):
        ok, body, _ = self.server.call("read", {"repo": repository, "commit": commit})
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
        answers = []
        for q in task["questions"]:
            lines, held, passed_over = engineer.answer(q)
            answers.append({"lines": lines, "held": held, "passed_over": passed_over, "calls": engineer.calls})
        engineer.calls = []
        out = {"answers": answers,
               "kinds": engineer.kinds(task["kinds"]["query"], task["kinds"]["of"]),
               "phrases": {p: engineer.phrase(p, task["repository"]) for p in task["phrases"]},
               "commits": {c: engineer.has_commit(task["repository"], c) for c in task["commits"]}}
    finally:
        code = server.close()
        timer.cancel()
    if code != 0:
        raise RuntimeError("the server exited with status %r" % code)
    json.dump(dict(out, violations=server.violations + engineer.disagreements), sys.stdout)


if __name__ == "__main__":
    main()
