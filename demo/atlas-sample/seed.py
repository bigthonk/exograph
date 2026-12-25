#!/usr/bin/env python3
"""Seeds the Kestrel story into a new Exograph root and exports the graph of README.md.

    python3 demo/atlas-sample/seed.py                 # compare a fresh export with graph.json
    python3 demo/atlas-sample/seed.py --write         # replace graph.json
    python3 demo/atlas-sample/seed.py --keep <dir>    # also keep the root, to open in the Atlas

The root is always one that this script has just made. It cannot be pointed at another one,
so there is no way to export a real memory with it. It starts with the people, the sources
and a made-up repository of the story as files. Every line is then written through
`exograph serve`, as its person or assistant. Titles, labels and summaries in the export are
kestrel.json's own; lines, evidence and links are there only when the tools gave them just so.

Python 3.9 or later, the standard library, and git. No network, account or model.
"""
import argparse
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading

import graph as shape

HERE = Path(__file__).resolve().parent
STORY = HERE / "kestrel.json"
BINARY = HERE.parents[1] / "rattle/rust/target/release/exograph"
SECONDS = 60        # for one command or one answer
CLIENT = {"name": "atlas-sample", "version": "1"}


class Failed(Exception):
    """The root does not hold the story, or could not be made."""


def need(fits, problem):
    if not fits:
        raise Failed(problem)


def spelled(value):
    """A JSON value as text, so that `true` is not 1 and 1 is not 1.0, as they are in Python."""
    return json.dumps(value, sort_keys=True)


def same(what, got, want):
    need(spelled(got) == spelled(want), "%s: the server says %r, the story %r" % (what, got, want))


def digest(text):
    """The checksum that the tools give for a note with this text."""
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def alike(name, got, want):
    """The same members with the same values. Says which one is not."""
    for part in sorted(set(got) | set(want)):
        need(part in want, "%s has %r, which is not in the story" % (name, part))
        need(part in got, "%s has no %r" % (name, part))
        same("the %s of %s" % (part, name), got[part], want[part])


def person(name):
    return "person:" + name


def environment(home):
    """What the commands see: nothing of the caller's home, git settings, proxies or root."""
    kept = {name: os.environ[name] for name in ("PATH", "TZ", "TMPDIR") if name in os.environ}
    return dict(kept, HOME=str(home), XDG_CONFIG_HOME=str(home), LC_ALL="C", GIT_CONFIG_NOSYSTEM="1",
                GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file")


class Session:
    """One MCP client that has just started: `exograph serve` over stdio, for one caller."""

    def __init__(self, root, who):
        self.server = subprocess.Popen(
            [root.binary, "serve", "--root", root.path, *who], env=root.env, text=True, encoding="utf-8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.last = 0
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": CLIENT})
        self.send({"method": "notifications/initialized"})

    def send(self, message):
        self.server.stdin.write(json.dumps(dict(message, jsonrpc="2.0")) + "\n")
        self.server.stdin.flush()

    def ask(self, method, params):
        self.last += 1
        late = threading.Timer(SECONDS, self.server.kill)
        late.start()
        try:
            self.send({"id": self.last, "method": method, "params": params})
            for line in self.server.stdout:
                answer = json.loads(line)
                if answer.get("id") == self.last:
                    need("result" in answer, "%s: %s" % (method, answer.get("error")))
                    return answer["result"]
        except BrokenPipeError:
            pass
        finally:
            late.cancel()
        self.server.kill()
        raise Failed("exograph serve ended: %s" % self.server.stderr.read().strip())

    def call(self, tool, **args):
        result = self.ask("tools/call", {"name": tool, "arguments": args})
        body = result["structuredContent"]
        need(not result.get("isError"), "%s %s: %s" % (tool, args, body))
        need(not (body.get("more") or body.get("truncated") or body.get("cut")), "%s %s is not whole" % (tool, args))
        return body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with contextlib.suppress(BrokenPipeError):
            self.server.stdin.close()
        try:
            self.server.wait(10)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()
        self.server.stdout.close()
        self.server.stderr.close()


def check(story):
    """Every name that becomes a file, a folder, a table of the config or a node is a plain
    id, and none is used twice. The other rules of the story are those of the graph."""
    steps = story["steps"]
    for names in ([story["organisation"]], [story["team"]], [*story["people"], *story["agents"]], [*story["sources"]],
                  [step["id"] for step in steps],
                  [step["note"]["id"] for step in steps if "path" in step.get("note", {})],
                  [line["id"] for step in steps for line in step.get("lines", [])]):
        for name in names:
            need(shape.ID.fullmatch(name), "%r in the story is not an id" % name)
            need(names.count(name) == 1, "%r is in the story twice" % name)
    need(story["reader"] in story["people"], "the reader is not one of the people")


class Root:
    """A new root in an empty folder, with the story's people, code and written sources."""

    client = Session

    def __init__(self, binary, folder, story, env=None):
        check(story)
        self.binary, self.story, self.path = str(binary), story, folder / "root"
        self.vault, self.repo = "team/" + story["team"], story["repo"]
        home = folder / "home"
        home.mkdir()
        self.env = env or environment(home)
        code = self.code = folder / "code.git"
        self.run("git", "init", "--quiet", "--bare", "--initial-branch=main", code)
        with open(HERE / "code.fi", "rb") as stream:
            self.run("git", "-C", code, "fast-import", "--quiet", "--done", stdin=stream)
        self.head = self.run("git", "-C", code, "rev-parse", "main").decode().strip()
        self.path.mkdir()
        (self.path / "exograph.toml").write_text(self.config(code), encoding="utf-8")
        sources = self.path / "vaults" / self.vault / "sources"
        sources.mkdir(parents=True)
        for name, source in story["sources"].items():
            with open(sources / (name + ".md"), "x", encoding="utf-8", newline="") as f:
                f.write(source_file(source))
        self.sync()

    def config(self, code):
        """exograph.toml, schema 2. JSON strings of plain text are TOML strings too."""
        text = "schema = 2\norganisation = %s\n" % json.dumps(self.story["organisation"])
        for name in self.story["people"]:
            text += "\n[people.%s]\nteams = [%s]\n" % (name, json.dumps(self.story["team"]))
        for name, agent in self.story["agents"].items():
            text += "\n[agents.%s]\nowner = %s\n" % (name, json.dumps(person(agent["owner"])))
        return text + "\n[[repo]]\nurl = %s\nid = %s\nrefs = [\"main\"]\n" % (
            json.dumps(code.as_uri()), json.dumps(self.repo))

    def run(self, *command, **more):
        done = subprocess.run([str(part) for part in command], env=self.env, capture_output=True, timeout=SECONDS,
                              **more)
        need(not done.returncode, "%s: %s" % (command[0], done.stderr.decode(errors="replace").strip()))
        return done.stdout

    def function(self, loc):
        """The text and the lines of a function in the commit itself, without asking Exograph."""
        file = self.run("git", "-C", self.code, "show", "%s:%s" % (loc["commit"], loc["path"])).decode()
        one, = [part for part in ast.parse(file).body
                if isinstance(part, ast.FunctionDef) and part.name == loc["symbol"]]
        return "".join(file.splitlines(True)[one.lineno - 1:one.end_lineno]), [one.lineno, one.end_lineno]

    def sync(self):
        report = json.loads(self.run(self.binary, "sync", "--root", self.path))
        need(report["ok"] and not any(repo["error"] for repo in report["repos"]), "sync: %s" % report)

    def session(self, name):
        """A new client for a person, or for an assistant that works for its owner."""
        agent = self.story["agents"].get(name)
        return self.client(self, ["--as", "agent:" + name, "--for", person(agent["owner"])] if agent
                           else ["--as", person(name)])


def source_file(source):
    return "---\ntitle: %s\ntype: source\ndate: %s\n---\n# %s\n\n%s\n" % (
        source["title"], source["date"], source["title"], source["text"])


class Export:
    """Plays the story step by step, and keeps what the tools answered as the graph."""

    def __init__(self, root):
        self.root, self.story = root, root.story
        self.graph = {"version": shape.VERSION, "fictional": True, "title": self.story["title"],
                      "summary": self.story["summary"], "clusters": self.story["clusters"],
                      "nodes": [], "edges": [], "events": []}
        self.notes = {}         # story id of a note -> the story's note, with its checksum now
        self.lines = {}         # line id -> the story's line, with what the write answered
        self.titles = {source["title"]: name for name, source in self.story["sources"].items()}
        self.shown = {}         # id of a node -> the node

    # ---- the graph ----

    def node(self, node):
        """Adds a node the first time the story needs it. Returns its id."""
        before = self.shown.setdefault(node["id"], node)
        if before is node:
            self.new.add(node["id"])
            self.graph["nodes"].append(node)
        # A later step may meet a source or a function again. It stays in its first cluster.
        same("the node " + node["id"], dict(node, cluster=before["cluster"]), before)
        return node["id"]

    def edge(self, source, kind, target, **more):
        edge = dict(source=source, target=target, kind=kind, **more)
        if edge in self.graph["edges"]:
            return
        # README.md: a replay shows an edge as soon as both ends are there. So an edge
        # between two older nodes would show too early.
        need({source, target} & self.new, "%s: %s joins two nodes of earlier steps" % (kind, (source, target)))
        self.graph["edges"].append(edge)

    def event(self, step, kind, ids, summary):
        self.graph["events"].append({"id": step["id"], "kind": kind, "nodeIds": list(dict.fromkeys(ids)),
                                     "date": step["date"], "summary": summary})

    def actor(self, name):
        """The person, or the assistant and the person it works for."""
        kind = "agent" if name in self.story["agents"] else "person"
        who = self.story["agents" if kind == "agent" else "people"][name]
        ids = [self.node({"id": "%s-%s" % (kind, name), "label": who["name"], "kind": kind, "cluster": "team",
                          "summary": who["summary"]})]
        if kind == "agent":
            ids += self.actor(who["owner"])
            self.edge(ids[0], "acts_for", ids[1])
        return ids

    def name(self, name):
        return (self.story["people"].get(name) or self.story["agents"][name])["name"]

    # ---- the steps ----

    def play(self):
        for step in self.story["steps"]:
            self.new = set()
            if "question" in step:
                self.ask(step)
            else:
                self.write(step)
        with self.root.session(self.story["reader"]) as reader:
            self.replaced(reader)
            self.nothing_else(reader)
        return self.graph

    def write(self, step):
        """One client reads what the step names, appends its lines, and is gone."""
        note = step["note"]
        with self.root.session(step["as"]) as client:
            for other in step.get("reads", []):
                self.read(client, self.notes[other]["path"])
            lines = [self.observation(line, step) for line in step["lines"]]
            args = {"vault": self.root.vault, "observations": lines,
                    "relations": [{"type": relation["type"], "target": self.notes[relation["note"]]["title"]}
                                  for relation in step.get("relations", [])]}
            if note["id"] in self.notes:
                note = self.notes[note["id"]]
                self.read(client, note["path"])
                args["expected_checksum"] = note["checksum"]
            else:
                note = self.notes[note["id"]] = dict(note)
                args.update(title=note["title"], type="project")
            answer = client.call("note_append", note=note["path"], verbosity="detailed",
                                 **{name: value for name, value in args.items() if value})
            need(not answer.get("unresolved"), "%s points at no line" % step["id"])
            read = [self.notes[other] for other in step.get("reads", [])] + ([note] if "checksum" in note else [])
            alike("what %s had read" % step["id"], answer["served"], {
                "code": [], "commits": [], "tools": {"read": len(read)} if read else {},
                "notes": [{"vault": self.root.vault, "path": one["path"], "checksum": one["checksum"]} for one in read]})
        self.fresh = self.written(step, note, lines, answer)
        self.root.sync()
        with self.root.session(self.story["reader"]) as reader:
            self.export(reader, step, note)

    def observation(self, line, step):
        text = line["text"]
        if "supersedes" in line:
            old, = [(i, known) for i, known in self.lines.items() if known["id"] == line["supersedes"]]
            text += " [[%s#^%s]]" % (old[1]["note"]["title"], old[0])
        if "code" in line:
            text += " " + self.anchor(line["code"])
        return {"category": line["category"], "text": text, "provenance": line["provenance"], "date": step["date"],
                "sources": [{"title": self.story["sources"][line["source"]]["title"]}]}

    def anchor(self, code):
        """The code as of the last commit that changed its file."""
        with self.root.session(self.story["reader"]) as reader:
            log = reader.call("history", op="log", repo=[self.root.repo], path=code["path"])["commits"]
        return "code://%s/%s#%s@%s" % (self.root.repo, code["path"], code["symbol"], log[0]["loc"]["commit"])

    def export(self, reader, step, note):
        """The step's note as the reader now gets it: its new lines, and all they point at."""
        cluster = note["path"].split("/")[0]
        about = self.actor(step["as"])
        holder = self.node({"id": "note-" + note["id"], "label": note["title"], "kind": "note", "cluster": cluster,
                            "summary": note["summary"],
                            "ref": {"vault": self.root.vault, "note": note["path"]}})
        written, told = [], []
        for line, known in self.read(reader, note["path"]):
            if line["loc"]["line_id"] not in self.fresh:
                continue
            one = self.node({
                "id": "line-" + known["id"], "label": known["label"], "kind": "line", "cluster": cluster,
                "summary": self.said(line, known), "date": line["date"], "text": known["text"],
                "provenance": line["provenance"],
                "ref": {"vault": line["loc"]["vault"], "note": line["loc"]["note"], "line": line["loc"]["lines"][0]}})
            written.append(one)
            self.edge(holder, "contains", one)
            self.edge(about[0], "wrote", one)
            told += self.evidence(reader, line, known, one, cluster)
        same("the lines of " + step["id"], written, ["line-" + line["id"] for line in step["lines"]])
        self.relations(reader, step, note, holder)
        old = ["line-" + line["supersedes"] for line in step["lines"] if "supersedes" in line]
        for one in old:
            self.edge(written[0], "replaces", one)
        self.event(step, "corrected" if old else "added",
                   written + old + [holder] + about + told if old else [holder] + written + about + told, step["summary"])

    def written(self, step, note, lines, answer):
        """Keeps what `note_append` answered for the step's lines, once it is what was sent."""
        owner = self.story["agents"].get(step["as"], {}).get("owner")
        chain = [person(owner), "agent:" + step["as"]] if owner else [person(step["as"])]
        author = answer["author"]
        same("the author of " + step["id"], (author["chain"], author["actor"], author["kind"]),
             (chain, chain[-1], "ai" if owner else "human"))
        same("the note of " + step["id"], (answer["vault"], answer["note"]), (self.root.vault, note["path"]))
        note["checksum"] = answer["checksum"]
        fresh = []
        for line, sent, place, row in zip(step["lines"], lines, answer["written"], answer["text"]):
            title = sent["sources"][0]["title"]
            before = "- [%s] %s #%s (by:%s@%s " % (
                line["category"], sent["text"], line["provenance"], step["as"], author["id"])
            after = ") src:[[%s]] (%s)" % (title, step["date"])
            stamp = re.fullmatch(re.escape(before) + r"(\d{4}-\d{2}-\d{2})" + re.escape(after), row)
            need(stamp, "the words of %s: the server wrote %r, the story %r" % (line["id"], row, before + "..." + after))
            fresh.append(place["line_id"])
            self.lines[place["line_id"]] = dict(
                line, note=note, date=step["date"], by=step["as"], row=row, at=place["line"], title=title, author=author,
                written=stamp[1], write_id=answer["write_id"],
                anchors=[word for word in sent["text"].split() if word.startswith("code://")])
        relations = step.get("relations", [])
        same("the relations of " + step["id"], answer["text"][len(lines):],
             ["- %s [[%s]]" % (relation["type"], self.notes[relation["note"]]["title"]) for relation in relations])
        same("the line ids of " + step["id"], [dict(place, line=0) for place in answer["written"]],
             [{"line": 0, "line_id": hashlib.sha256(row[2:].encode()).hexdigest()[:12]} for row in answer["text"]])
        note.setdefault("relations", []).extend(
            (relation, place["line"]) for relation, place in zip(relations, answer["written"][len(lines):]))
        return fresh

    def where(self, note):
        return {"vault": self.root.vault, "note": note["path"], "checksum": note["checksum"]}

    def source(self, name):
        """The whole answer to a read of one of the story's sources."""
        text = source_file(self.story["sources"][name])
        return {"loc": {"vault": self.root.vault, "note": "sources/%s.md" % name, "checksum": digest(text)},
                "text": text, "truncated": False, "vaults": [self.root.vault]}

    def place(self, i):
        known = self.lines[i]
        return dict(self.where(known["note"]), lines=[known["at"], known["at"]], line_id=i)

    def due(self, i):
        """The whole answer that a tool owes for this line, now."""
        known = self.lines[i]
        later = [j for j, line in self.lines.items() if line.get("supersedes") == known["id"]]
        older = [(j, line) for j, line in self.lines.items() if line["id"] == known.get("supersedes")]
        due = {"loc": self.place(i), "category": known["category"], "provenance": known["provenance"],
               "author": known["author"], "written": known["written"], "write_id": known["write_id"], "date": known["date"],
               "valid": dict({"from": known["date"]}, **({"to": self.lines[later[0]]["date"]} if later else {})),
               "sources": [{"target": known["title"], "resolved": True}],
               "pointers": [{"type": "supersedes", "target": line["note"]["title"], "line_id": j, "resolved": True}
                            for j, line in older],
               "anchors": [{"anchor": anchor, "line": known["at"], "drift": "none", "basis": "symbol",
                            "head": self.root.head} for anchor in known["anchors"]]}
        if later:
            due["superseded_by"] = [self.place(j) for j in later]
        return due

    def told(self, line):
        """The story's line for one that a tool serves, when every member of it is due."""
        i = line["loc"]["line_id"]
        need(i in self.lines, "%s holds a line that is not in the story" % line["loc"]["note"])
        alike(self.lines[i]["id"], line, self.due(i))
        return self.lines[i]

    def read(self, client, path):
        """A note as `read` serves it: its lines, each beside the story's. Every note that
        anybody reads goes through here, and all of the answer is held against the story."""
        note, = [note for note in self.notes.values() if note["path"] == path]
        got = client.call("read", vault=self.root.vault, note=path, verbosity="detailed")
        lines = [(line, self.told(line)) for line in got["lines"]]
        mine = [i for i, line in self.lines.items() if line["note"] is note]
        same("the lines of " + path, [line["loc"]["line_id"] for line, _ in lines], mine)
        # The checksum is that of the write, so it stands for every byte of the text.
        same("the text of " + path, digest(got["text"]), note["checksum"])
        need("\ntitle: %s\n" % note["title"] in got["text"], "%s has another title" % path)
        rows = got["text"].split("\n")
        same("the rows of " + path, [rows[self.lines[i]["at"] - 1] for i in mine], [self.lines[i]["row"] for i in mine])
        replaced = [{"line": line["loc"]["lines"][0], "by": line["superseded_by"]} for line, _ in lines
                    if "superseded_by" in line]
        alike(path, {name: value for name, value in got.items() if name not in ("lines", "text")},
              dict({"loc": self.where(note), "drift": [], "truncated": False, "vaults": [self.root.vault]},
                   **({"superseded": replaced} if replaced else {})))
        return lines

    def hit(self, hit):
        """A search hit, held against the story too: all but its rank. True for a line."""
        i = hit["loc"].get("line_id")
        got = {name: value for name, value in hit.items() if name not in ("score", "matched")}
        if i is None:
            name = Path(hit["loc"]["note"]).stem
            need(name in self.story["sources"], "a hit in %s" % hit["loc"]["note"])
            source = self.source(name)
            at, rows = hit["loc"]["lines"][0], source["text"].split("\n")
            need(type(at) is int and 0 < at <= len(rows), "a hit in %s at %r" % (name, at))
            alike("the hit in " + name, got, {"loc": dict(source["loc"], lines=[at, at]), "scope": "notes",
                                              "text": [rows[at - 1]]})
            return False
        known = self.told(hit["line"])
        due = {"loc": self.place(i), "scope": "notes", "text": [known["row"]], "line": self.due(i),
               "by": {"actor": known["author"]["actor"], "kind": known["author"]["kind"]}}
        if "superseded_by" in due["line"]:
            due["superseded_by"] = due["line"]["superseded_by"]
        alike("the hit " + known["id"], got, due)
        return True

    def said(self, line, known):
        verb = {"stated": "stated", "inferred": "inferred", "hunch": "guessed"}[line["provenance"]]
        return "%s %s on %s: %s" % (self.name(known["by"]), verb, shape.written(shape.day(line["date"])), known["text"])

    def evidence(self, reader, line, known, one, cluster):
        """The source that the line cites and the code it points at, as `read` serves them."""
        found = []
        for cited in line["sources"]:
            name = self.titles[cited["target"]]
            source = self.story["sources"][name]
            path = "sources/%s.md" % name
            alike(path, reader.call("read", vault=self.root.vault, note=path), self.source(name))
            found.append(self.node({
                "id": "source-" + name, "label": source["title"], "kind": "source", "cluster": cluster,
                "summary": "The team’s record “%s”, %s." % (source["title"], shape.written(shape.day(source["date"]))),
                "date": source["date"], "text": source["text"], "ref": {"vault": self.root.vault, "note": path}}))
            self.edge(one, "cites", found[-1])
        for anchor in line["anchors"]:
            loc = dict(known["code"], repo=self.root.repo, commit=anchor["anchor"].rsplit("@", 1)[1])
            text, loc["lines"] = self.root.function(loc)
            code = reader.call("read", anchor=anchor["anchor"])
            alike("the code of " + loc["symbol"], code, {"loc": loc, "text": text, "truncated": False})
            found.append(self.node({
                "id": "code-" + loc["symbol"].replace("_", "-"), "label": loc["symbol"], "kind": "code", "cluster": cluster,
                "summary": "The function %s in Kestrel’s made-up code." % loc["symbol"], "text": code["text"].rstrip("\n"),
                "ref": {name: loc[name] for name in ("repo", "path", "symbol", "commit")}}))
            self.edge(one, "points_at", found[-1])
        return found

    def relations(self, reader, step, note, holder):
        """The note's links to other notes, as `links` gives them: all that it should, and no more."""
        got = reader.call("links", vault=self.root.vault, note=note["path"], direction="out", kind=["relation"])["edges"]
        due = []
        for i, line in self.lines.items():
            if line["note"] is note:
                by = {"actor": line["author"]["actor"], "kind": line["author"]["kind"]}
                due.append({"name": "src", "from": self.place(i), "to": self.source(line["source"])["loc"], "by": by})
                due += [{"name": "supersedes", "from": self.place(i), "to": self.place(pointer["line_id"]), "by": by}
                        for pointer in self.due(i)["pointers"]]
        for relation, at in note["relations"]:
            there = self.notes[relation["note"]]
            due.append({"name": relation["type"], "from": dict(self.where(note), lines=[at, at]), "to": self.where(there)})
        same("the links of " + step["id"],
             sorted(({name: value for name, value in link.items() if name != "depth"} for link in got), key=spelled),
             sorted((dict(link, kind="relation") for link in due), key=spelled))
        for relation in step.get("relations", []):
            self.edge(holder, "relates", "note-" + relation["note"], label=relation["type"].replace("_", " "))

    def ask(self, step):
        """A client that has read nothing asks, and follows the answer to the line that holds."""
        with self.root.session(step["as"]) as client:
            hits = client.call("search", query=step["question"], scope=["notes"], verbosity="detailed")["hits"]
            places = [spelled(hit["loc"]) for hit in hits]
            need(len(set(places)) == len(places), "%s finds a line twice" % step["id"])
            found = [hit["line"] for hit in hits if self.hit(hit)]
            need(found, "%s finds no line" % step["id"])
            line = self.line(client, found[0]["loc"])
            while "superseded_by" in line:
                line = self.line(client, line["superseded_by"][0])
            chain = [line]
            while chain[-1]["pointers"]:
                chain.append(self.line(client, dict(line["loc"], line_id=chain[-1]["pointers"][0]["line_id"])))
        known = [self.lines[one["loc"]["line_id"]] for one in chain]
        same("the answer of " + step["id"], [line["id"] for line in known], step["finds"])
        about = self.actor(step["as"])
        ids = ["line-" + line["id"] for line in known]
        self.edge(about[0], "found", ids[0])
        by = self.name(line["author"]["chain"][-1].split(":")[1])
        said = "%s, in a new session, asks “%s” It finds “%s” %s %s that on %s." % (
            self.name(step["as"]), step["question"], known[0]["text"], by, line["provenance"],
            shape.written(shape.day(line["date"])))
        if known[1:]:
            said += " It also sees the line that this replaced: “%s”" % known[1]["text"]
        self.event(step, "retrieved", [about[0]] + ids + about[1:], said)

    def line(self, client, loc):
        """The line at a place, from a read of its note."""
        one, = [line for line, _ in self.read(client, loc["note"]) if line["loc"]["line_id"] == loc["line_id"]]
        return one

    def replaced(self, reader):
        """Says in the summary of a line which later line replaced it, as `read` marks it."""
        nodes = {node["id"]: node for node in self.graph["nodes"]}
        got = set()
        for place in sorted({line["note"]["path"] for line in self.lines.values()}):
            for line, old in self.read(reader, place):
                for loc in line.get("superseded_by", []):
                    new = self.lines[loc["line_id"]]
                    got.add(("line-" + new["id"], "line-" + old["id"]))
                    nodes["line-" + old["id"]]["summary"] += " %s replaced it on %s with “%s”." % (
                        self.name(new["by"]), shape.written(shape.day(new["date"])), new["label"])
        same("the replaced lines", sorted(got),
             sorted((edge["source"], edge["target"]) for edge in self.graph["edges"] if edge["kind"] == "replaces"))

    def nothing_else(self, reader):
        """The root holds the story and no more, so nothing was left out unseen."""
        vault = reader.call("status")["vault"]
        alike("the vaults", vault, {
            "notes": len(self.notes) + len(self.story["sources"]), "lines": len(self.lines), "defects": 0, "drifted": 0,
            "rejected_authors": 0, "skipped": {"oversize": 0, "unreadable": 0}})


def export(binary, folder, story):
    """Makes the root in an empty folder and returns the graph, checked against the format."""
    found = Export(Root(binary, folder, story)).play()
    _, problems = shape.check(shape.text_of(found))
    need(not problems, "the export does not fit the format: %s" % "; ".join(problems))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", type=Path, default=BINARY, help="default: the release build in rattle/rust")
    parser.add_argument("--keep", type=Path, metavar="DIR", help="make the root in this new folder and keep it")
    parser.add_argument("--write", action="store_true", help="replace graph.json instead of comparing with it")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error("no binary at %s: build it, or name one with --binary" % args.binary)
    story = shape.parse(STORY.read_text(encoding="utf-8"))
    made = None
    try:
        if args.keep:
            args.keep.mkdir(mode=0o700, parents=True)       # fails when it exists: nothing is overwritten
            made = args.keep.resolve()
            text = shape.text_of(export(binary, made, story))
        else:
            with tempfile.TemporaryDirectory(prefix="atlas-sample-") as folder:
                text = shape.text_of(export(binary, Path(folder).resolve(), story))
    except BaseException as why:
        if made:
            shutil.rmtree(made, ignore_errors=True)
        if not isinstance(why, (Failed, OSError, subprocess.SubprocessError)):
            raise
        print("failed: %s" % why, file=sys.stderr)
        return 1
    if made:
        print("To open the root, with a build that has the web UI:\n  %s ui --root %s --as %s --open" % (
            shlex.quote(str(binary)), shlex.quote(str(made / "root")), person(story["reader"])))
    if args.write:
        with open(shape.GRAPH, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print("wrote graph.json")
    elif Path(shape.GRAPH).read_bytes() != text.encode("utf-8"):
        print("graph.json is not what this build exports; look at the difference after --write", file=sys.stderr)
        return 1
    else:
        print("The fresh export is graph.json, byte for byte")
    return 0


if __name__ == "__main__":
    sys.exit(main())
