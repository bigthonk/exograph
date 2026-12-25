#!/usr/bin/env python3
"""Seeds the Kestrel story into a new Exograph root and exports the graph of README.md.

    python3 demo/atlas-sample/seed.py                 # compare a fresh export with graph.json
    python3 demo/atlas-sample/seed.py --write         # replace graph.json
    python3 demo/atlas-sample/seed.py --keep <dir>    # also keep the root, to open in the Atlas

The root is always one that this script has just made. It cannot be pointed at another one,
so there is no way to export a real memory with it. Every write goes through `exograph serve`
as the person or assistant of the story, and everything in the export is what the tools
answered, held against kestrel.json. The code is a made-up repository in a local folder.

Python 3.9 or later, the standard library, and git. No network, account or model.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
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


def same(what, got, want):
    need(got == want, "%s: the server says %r, the story %r" % (what, got, want))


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
    """Names that become files, folders or tables of the config are plain ids."""
    for name in [story["team"], story["organisation"], *story["people"], *story["agents"], *story["sources"]]:
        need(shape.ID.fullmatch(name), "%r in the story is not an id" % name)


class Root:
    """A new root in an empty folder, with the story's people, code and written sources."""

    def __init__(self, binary, folder, story, env=None):
        check(story)
        self.binary, self.story, self.path = str(binary), story, folder / "root"
        self.vault, self.repo = "team/" + story["team"], story["repo"]
        home = folder / "home"
        home.mkdir()
        self.env = env or environment(home)
        code = folder / "code.git"
        self.run("git", "init", "--quiet", "--bare", "--initial-branch=main", code)
        with open(HERE / "code.fi", "rb") as stream:
            self.run("git", "-C", code, "fast-import", "--quiet", "--done", stdin=stream)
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

    def sync(self):
        report = json.loads(self.run(self.binary, "sync", "--root", self.path))
        need(report["ok"] and not any(repo["error"] for repo in report["repos"]), "sync: %s" % report)

    def session(self, name):
        """A new client for a person, or for an assistant that works for its owner."""
        agent = self.story["agents"].get(name)
        return Session(self, ["--as", "agent:" + name, "--for", person(agent["owner"])] if agent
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
        self.notes = {}         # story id of a note -> its place, title and kept checksum
        self.lines = {}         # line id of the server -> the story's line, with its note
        self.titles = {source["title"]: name for name, source in self.story["sources"].items()}
        self.shown = set()

    # ---- the graph ----

    def node(self, node):
        """Adds a node the first time the story needs it. Returns its id."""
        if node["id"] not in self.shown:
            self.shown.add(node["id"])
            self.new.add(node["id"])
            self.graph["nodes"].append(node)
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
        with self.root.session(self.story["reader"].split(":")[1]) as reader:
            self.replaced(reader)
            self.nothing_else(reader)
        return self.graph

    def write(self, step):
        """One client reads what the step names, appends its lines, and is gone."""
        note = step["note"]
        with self.root.session(step["as"]) as client:
            for other in step.get("reads", []):
                client.call("read", vault=self.root.vault, note=self.notes[other]["path"])
            lines = [self.observation(line, step) for line in step["lines"]]
            args = {"vault": self.root.vault, "observations": lines,
                    "relations": [{"type": relation["type"], "target": self.notes[relation["note"]]["title"]}
                                  for relation in step.get("relations", [])]}
            if note["id"] in self.notes:
                note = self.notes[note["id"]]
                args["expected_checksum"] = client.call("read", vault=self.root.vault, note=note["path"])["loc"]["checksum"]
            else:
                self.notes[note["id"]] = note
                args.update(title=note["title"], type="project")
            answer = client.call("note_append", note=note["path"], verbosity="detailed",
                                 **{name: value for name, value in args.items() if value})
            need(not answer.get("unresolved"), "%s points at no line" % step["id"])
            read = {self.notes[other]["path"] for other in step.get("reads", [])}
            read |= {note["path"]} if "expected_checksum" in args else set()
            same("what %s had read" % step["id"], {n["path"] for n in answer["served"]["notes"]}, read)
        self.fresh = [place["line_id"] for place in answer["written"][:len(lines)]]
        for line, sent, place in zip(step["lines"], lines, answer["written"]):
            self.lines[place["line_id"]] = dict(line, note=note, date=step["date"], by=step["as"], sent=sent["text"])
        self.root.sync()
        with self.root.session(self.story["reader"].split(":")[1]) as reader:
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
        with self.root.session(self.story["reader"].split(":")[1]) as reader:
            log = reader.call("history", op="log", repo=[self.root.repo], path=code["path"])["commits"]
        return "code://%s/%s#%s@%s" % (self.root.repo, code["path"], code["symbol"], log[0]["loc"]["commit"])

    def export(self, reader, step, note):
        """The step's note as the reader now gets it: its new lines, and all they point at."""
        cluster = note["path"].split("/")[0]
        about = self.actor(step["as"])
        text = reader.call("read", vault=self.root.vault, note=note["path"], verbosity="detailed")
        need("\ntitle: %s\n" % note["title"] in text["text"], "%s has another title" % note["path"])
        holder = self.node({"id": "note-" + note["id"], "label": note["title"], "kind": "note", "cluster": cluster,
                            "summary": note["summary"],
                            "ref": {"vault": self.root.vault, "note": note["path"]}})
        rows = text["text"].splitlines()
        written, told = [], []
        for line in text["lines"]:
            known = self.told(line, rows)
            if known not in [self.lines[i] for i in self.fresh]:
                continue
            one = self.node({
                "id": "line-" + known["id"], "label": known["label"], "kind": "line", "cluster": cluster,
                "summary": self.said(line, known), "date": line["date"], "text": known["text"],
                "provenance": line["provenance"],
                "ref": {"vault": line["loc"]["vault"], "note": line["loc"]["note"], "line": line["loc"]["lines"][0]}})
            written.append(one)
            self.edge(holder, "contains", one)
            self.edge(about[0], "wrote", one)
            told += self.evidence(reader, line, one, cluster)
        same("the lines of " + step["id"], written, ["line-" + line["id"] for line in step["lines"]])
        self.relations(reader, step, note, holder)
        old = ["line-" + line["supersedes"] for line in step["lines"] if "supersedes" in line]
        for one in old:
            self.edge(written[0], "replaces", one)
        self.event(step, "corrected" if old else "added",
                   written + old + [holder] + about + told if old else [holder] + written + about + told, step["summary"])

    def told(self, line, rows):
        """The story's line for one that `read` serves, when every part of it is the story's."""
        known = self.lines.get(line["loc"]["line_id"])
        need(known, "%s holds a line that is not in the story" % line["loc"]["note"])
        name, source = known["id"], self.story["sources"][known["source"]]["title"]
        same("the words of " + name, rows[line["loc"]["lines"][0] - 1],
             "- [%s] %s #%s (by:%s@%s %s) src:[[%s]] (%s)" % (
                 known["category"], known["sent"], known["provenance"], known["by"], line["author"]["id"],
                 line["written"], source, known["date"]))
        owner = self.story["agents"].get(known["by"], {}).get("owner")
        same("the author of " + name, line["author"]["chain"],
             [person(owner), "agent:" + known["by"]] if owner else [person(known["by"])])
        same("the place of " + name, (line["loc"]["vault"], line["loc"]["note"]), (self.root.vault, known["note"]["path"]))
        for part in ("category", "date", "provenance"):
            same("the %s of %s" % (part, name), line[part], known[part])
        same("the sources of " + name, [(cited["target"], cited["resolved"]) for cited in line["sources"]], [(source, True)])
        same("the code of " + name, [(pin["anchor"], pin["drift"]) for pin in line["anchors"]],
             [(word, "none") for word in known["sent"].split() if word.startswith("code://")])
        return known

    def said(self, line, known):
        verb = {"stated": "stated", "inferred": "inferred", "hunch": "guessed"}[line["provenance"]]
        return "%s %s on %s: %s" % (self.name(known["by"]), verb, shape.written(shape.day(line["date"])), known["text"])

    def evidence(self, reader, line, one, cluster):
        """The source that the line cites and the code it points at, as `read` serves them."""
        found = []
        for cited in line["sources"]:
            name = self.titles[cited["target"]]
            source = self.story["sources"][name]
            path = "sources/%s.md" % name
            same(path, reader.call("read", vault=self.root.vault, note=path)["text"], source_file(source))
            found.append(self.node({
                "id": "source-" + name, "label": source["title"], "kind": "source", "cluster": cluster,
                "summary": "The team’s record “%s”, %s." % (source["title"], shape.written(shape.day(source["date"]))),
                "date": source["date"], "text": source["text"], "ref": {"vault": self.root.vault, "note": path}}))
            self.edge(one, "cites", found[-1])
        for anchor in line["anchors"]:
            code = reader.call("read", anchor=anchor["anchor"])
            loc = code["loc"]
            same("the code read for " + one, "code://%s/%s#%s@%s" % (
                loc["repo"], loc["path"], loc["symbol"], loc["commit"]), anchor["anchor"])
            found.append(self.node({
                "id": "code-" + loc["symbol"].replace("_", "-"), "label": loc["symbol"], "kind": "code", "cluster": cluster,
                "summary": "The function %s in Kestrel’s made-up code." % loc["symbol"], "text": code["text"].rstrip("\n"),
                "ref": {name: loc[name] for name in ("repo", "path", "symbol", "commit")}}))
            self.edge(one, "points_at", found[-1])
        return found

    def relations(self, reader, step, note, holder):
        """The note's links to other notes, as `links` gives them."""
        places = {known["path"]: "note-" + name for name, known in self.notes.items()}
        links = reader.call("links", vault=self.root.vault, note=note["path"], direction="out", kind=["relation"])["edges"]
        got = {(places[link["to"]["note"]], link["name"]) for link in links
               if "line_id" not in link["from"] or link["from"]["line_id"] not in self.lines}
        want = [("note-" + relation["note"], relation["type"]) for relation in step.get("relations", [])]
        same("the links of " + step["id"], got, set(want))
        for target, name in want:
            self.edge(holder, "relates", target, label=name.replace("_", " "))

    def ask(self, step):
        """A client that has read nothing asks, and follows the answer to the line that holds."""
        with self.root.session(step["as"]) as client:
            hits = client.call("search", query=step["question"], scope=["notes"], verbosity="detailed")["hits"]
            # A hit can also be the text of a source, which nobody states and nothing replaces.
            hit = next((hit for hit in hits if "line" in hit), None)
            need(hit, "%s finds no line" % step["id"])
            line = self.line(client, hit["loc"], hit["text"])
            while line.get("superseded_by"):
                line = self.line(client, line["superseded_by"][0])
            chain, old = [line], line
            while any(pointer["type"] == "supersedes" for pointer in old["pointers"]):
                old, = [self.line(client, dict(line["loc"], line_id=pointer["line_id"]))
                        for pointer in old["pointers"] if pointer["type"] == "supersedes"]
                chain.append(old)
        known = [self.lines[line["loc"]["line_id"]] for line in chain]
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

    def line(self, client, loc, words=None):
        """The line at a place, from a read of its note, held against the story."""
        found = client.call("read", vault=loc["vault"], note=loc["note"], verbosity="detailed")
        one, = [line for line in found["lines"] if line["loc"]["line_id"] == loc["line_id"]]
        rows = found["text"].splitlines()
        self.told(one, rows)
        if words is not None:
            same("the words that search found", words, [rows[one["loc"]["lines"][0] - 1]])
        return one

    def replaced(self, reader):
        """Says in the summary of a line which later line replaced it, as `read` marks it."""
        nodes = {node["id"]: node for node in self.graph["nodes"]}
        got = set()
        for place in sorted({line["note"]["path"] for line in self.lines.values()}):
            for line in reader.call("read", vault=self.root.vault, note=place, verbosity="detailed")["lines"]:
                for loc in line.get("superseded_by", []):
                    old, new = (self.lines[where["line_id"]] for where in (line["loc"], loc))
                    got.add(("line-" + new["id"], "line-" + old["id"]))
                    nodes["line-" + old["id"]]["summary"] += " %s replaced it on %s with “%s”." % (
                        self.name(new["by"]), shape.written(shape.day(new["date"])), new["label"])
        same("the replaced lines", got,
             {(edge["source"], edge["target"]) for edge in self.graph["edges"] if edge["kind"] == "replaces"})

    def nothing_else(self, reader):
        """The root holds the story and no more, so nothing was left out unseen."""
        vault = reader.call("status")["vault"]
        same("notes, sources included", vault["notes"], len(self.notes) + len(self.story["sources"]))
        same("lines", vault["lines"], len(self.lines))
        same("defects and drift", (vault["defects"], vault["drifted"]), (0, 0))


def export(binary, folder, story):
    """Makes the root in an empty folder and returns the graph, checked against the format."""
    found = Export(Root(binary, folder, story)).play()
    problems = shape.problems(found)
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
    if args.write:
        with open(shape.GRAPH, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print("wrote graph.json")
    elif Path(shape.GRAPH).read_bytes() != text.encode("utf-8"):
        print("graph.json is not what this build exports; look at the difference after --write", file=sys.stderr)
        return 1
    else:
        print("The fresh export is graph.json, byte for byte")
    if made:
        print("To open the root, with a build that has the web UI:\n  %s ui --root %s --as %s --open" % (
            shlex.quote(str(binary)), shlex.quote(str(made / "root")), story["reader"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
