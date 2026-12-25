#!/usr/bin/env python3
"""Checks graph.json and its format, and with a build of Exograph that seed.py exports it.

    python3 demo/atlas-sample/test_atlas_sample.py

The tests of the export need the release build in rattle/rust, or EXOGRAPH_BINARY. Without
one they are skipped, and the last line says so.
"""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import functools
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

import graph as shape
import seed

BINARY = Path(os.environ.get("EXOGRAPH_BINARY", seed.BINARY)).resolve()
SAVED = Path(shape.GRAPH).read_bytes().decode("utf-8")
PLAN = "root/vaults/team/kestrel/launch/launch-plan.md"
README = (seed.HERE / "README.md").read_text(encoding="utf-8")

# What the export does not look at in the tools' answers. None of it gets into the graph.
IGNORED = {
    "search.vaults", "search.more", "search.words", "search.match",         # about the search as a whole
    "search.vaults, one left out",
    "search.hits.score", "search.hits.matched",                             # the rank of a hit
    "search.hits, one left out",                                            # any launch line leads to the one that holds
    "links.vaults", "links.more", "links.edges.depth", "links.vaults, one left out",
    "status.repos",
}
ANY_OF = ("history.", "status.server", "status.totals")     # but for the commit, and `status.vault`


def others(good):
    """Wrong values for a value of an answer: another one, and one that Python takes for equal."""
    if isinstance(good, bool):
        return not good, int(good), None
    if isinstance(good, (int, float)):
        return good + 1, float(good) if isinstance(good, int) else str(good), None
    if isinstance(good, str):
        return good + "x", None
    if isinstance(good, list):
        return good + (good[:1] or ["x"]), None
    return dict(good, unexpected="nothing"), None


def story():
    return shape.parse(seed.STORY.read_text(encoding="utf-8"))


def spots(value, path=()):
    """Every place in a JSON value, as the keys that lead to it."""
    if path:
        yield path
    for key in (value if isinstance(value, dict) else range(len(value)) if isinstance(value, list) else ()):
        yield from spots(value[key], path + (key,))


def at(value, path):
    for key in path:
        value = value[key]
    return value


class Format(unittest.TestCase):
    def setUp(self):
        self.graph = shape.parse(SAVED)

    def node(self, name):
        return next(node for node in self.graph["nodes"] if node["id"] == name)

    def event(self, name):
        return next(event for event in self.graph["events"] if event["id"] == name)

    def refused(self, why):
        self.assertRegex("\n".join(shape.problems(self.graph)), why)

    def test_the_saved_graph_fits(self):
        self.assertEqual(shape.load(shape.GRAPH), (self.graph, []))

    def test_no_member_can_be_dropped_or_hold_junk(self):
        for path in list(spots(self.graph)):
            *way, last = path
            holder, good = at(self.graph, way), at(self.graph, path)
            for junk in (None, "", [], {}, True, -1, 1.5, [[]], "\x07", "no-such-thing /etc/x"):
                if good is not junk:
                    holder[last] = junk
                    self.assertTrue(shape.problems(self.graph), "%r at %s" % (junk, path))
            holder[last] = good
            if isinstance(holder, dict):
                del holder[last]
                self.assertTrue(shape.problems(self.graph), "without %s" % (path,))
                holder[last] = good

    def test_no_object_takes_another_member(self):
        for path in [()] + list(spots(self.graph)):
            if isinstance(at(self.graph, path), dict):
                at(self.graph, path)["writeId"] = "x"
                self.refused("'writeId' is not a member of the format")
                del at(self.graph, path)["writeId"]

    def test_ids_are_unique(self):
        for part in ("nodes", "events", "clusters"):
            self.setUp()
            self.graph[part].append(copy.deepcopy(self.graph[part][0]))
            self.refused("used twice")

    def test_links_join_known_nodes_of_the_right_kinds_once(self):
        first = self.graph["edges"][0]
        for change, why in (({"target": "line-none"}, "'line-none' is unknown"),
                            ({"target": "person-alice"}, "person-alice cannot be a person here"),
                            ({"kind": "knows"}, "'knows' is unknown")):
            self.setUp()
            self.graph["edges"][0] = dict(first, **change)
            self.refused(why)
        self.setUp()
        self.graph["edges"].append(first)
        self.refused("is given twice")
        self.setUp()
        relates = next(edge for edge in self.graph["edges"] if edge["kind"] == "relates")
        relates["target"] = relates["source"]
        self.refused("to itself")

    def test_a_cluster_hangs_together_with_the_others(self):
        self.graph["clusters"].append({"id": "spare", "label": "Spare", "summary": "Nothing."})
        self.refused("cluster spare: has no node")
        self.node("person-nadia")["cluster"] = "spare"
        self.graph["edges"] = [edge for edge in self.graph["edges"] if edge["source"] != "person-nadia"]
        self.refused("cluster spare: is linked to no other cluster")

    def test_dates_are_real_and_in_order(self):
        for value in ("2026-02-30", "20261203", "2026-12-3", "2026-12-03T00:00:00"):
            self.event("ask-relay")["date"] = value
            self.refused("is not a date")
        self.event("ask-relay")["date"] = "2026-11-30"
        self.refused("is before the event above it")
        self.setUp()
        self.node("line-launch-friday")["date"] = "2026-12-02"
        self.refused("line-launch-friday is dated")
        self.setUp()
        self.node("source-rollout-call")["date"] = "2026-12-02"
        self.refused("source-rollout-call is dated")

    def test_a_weekday_in_a_text_is_the_right_one(self):
        self.node("line-launch-friday")["text"] = "Kestrel launches on Friday 3 June 2027."
        self.refused("3 June 2027 is a Thursday, not a Friday")
        self.node("line-launch-friday")["text"] = "Kestrel launches on Friday, 3 June 2027."
        self.refused("3 June 2027 is a Thursday, not a Friday")
        self.node("line-launch-friday")["text"] = "Kestrel launches on 31 June 2027."
        self.refused("31 June 2027 is not a day")

    def test_events_tell_what_the_edges_say(self):
        self.event("move-launch")["nodeIds"].reverse()
        self.refused("does not start with a new line")
        self.setUp()
        self.event("ask-relay")["nodeIds"].reverse()
        self.refused("does not start with an agent")
        self.setUp()
        self.event("move-launch")["kind"] = "added"
        self.refused("line-launch-friday to line-launch-thursday: is in no event")
        self.setUp()
        self.graph["events"].pop()
        self.refused("node note-launch-week: is in no event")
        self.setUp()
        self.graph["events"].append(dict(self.graph["events"][-1], id="again"))
        self.refused("adds no node")
        self.setUp()
        self.event("plan-launch")["nodeIds"].reverse()
        self.refused("does not start with a note and its new lines")
        self.setUp()
        about = self.event("save-maps")["nodeIds"]
        about.append(about.pop(1))
        self.refused("does not start with a note and its new lines")
        self.setUp()
        self.event("plan-launch")["nodeIds"].remove("person-alice")
        self.refused("shows line-launch-thursday without person-alice")

    def test_an_edge_shows_with_the_event_that_tells_of_it(self):
        self.event("move-launch")["nodeIds"].append("agent-relay")
        self.refused("events.6.: is the first to show agent-relay, and does not tell of it")
        self.refused("events.7.: is not the first to show agent-relay")
        self.setUp()
        self.event("save-maps")["nodeIds"].append("note-release-checklist")
        self.refused("events.1.: is the first to show note-release-checklist, and does not tell of it")
        # For each kind, the end that should be there by then is held back to the last event.
        for kind, held in (("cites", "source-screen-reader-test"), ("points_at", "code-path-list"),
                           ("wrote", "person-nadia"), ("contains", "note-path-list"), ("acts_for", "person-alice"),
                           ("relates", "note-offline-maps"), ("replaces", "line-launch-thursday")):
            self.setUp()
            for event in self.graph["events"][:-1]:
                event["nodeIds"] = [i for i in event["nodeIds"] if i != held]
            self.graph["events"][-1]["nodeIds"].append(held)
            pair = next((e["source"], e["target"]) for e in self.graph["edges"]
                        if e["kind"] == kind and held in (e["source"], e["target"]))
            self.refused("%s to %s: would show later than" % pair)

    def test_a_line_cites_nothing_that_came_later(self):
        for event in self.graph["events"]:
            event["nodeIds"] = [i for i in event["nodeIds"] if i != "source-rollout-call"]
        self.event("ask-relay")["nodeIds"].append("source-rollout-call")
        self.node("source-rollout-call")["date"] = "2026-12-02"
        self.refused("line-launch-friday to source-rollout-call: cites what came later")

    def test_a_retrieval_finds_the_line_that_holds_and_names_what_it_replaced(self):
        self.event("ask-relay")["nodeIds"].remove("line-launch-thursday")
        self.refused("does not name every line that line-launch-friday replaced")
        self.setUp()
        edge = next(edge for edge in self.graph["edges"] if edge["kind"] == "found")
        edge["target"] = "line-launch-thursday"
        about = self.event("ask-relay")["nodeIds"]
        about[1], about[2] = about[2], about[1]
        self.refused("line-launch-thursday was replaced by then")

    def test_nodes_are_whole(self):
        for kind, why in (("contains", "is in 0 notes"), ("wrote", "does not have exactly one writer"), ("cites", "has no evidence"),
                          ("acts_for", "does not act for exactly one person")):
            self.setUp()
            self.graph["edges"] = [edge for edge in self.graph["edges"] if edge["kind"] != kind]
            self.refused(why)
        for name, ref, why in (("line-launch-friday", {"note": "offline/offline-maps.md"}, "names another note than"),
                               ("line-launch-friday", {"line": 12}, "is the same place as line-launch-thursday"),
                               ("source-field-test", {"note": "offline/field-test.md"}, "only sources are under"),
                               ("note-launch-week", {"note": "sources/launch-week.md"}, "only sources are under")):
            self.setUp()
            self.node(name)["ref"].update(ref)
            self.refused(why)

    def test_nothing_of_a_real_machine_fits(self):
        for leak in ("/srv/data/exograph", "see ~/exograph", "C:\\data", "https://acme.test", "ann@acme.test",
                     "10.1.2.3", "by 6f08f14a86e9", "by 6F08F14A86E9", "www.acme.test/help", "on demo-laptop.local", "2001:db8::1", "::1", "02:42:ac:11:00:02"):
            self.setUp()
            self.node("line-launch-friday")["text"] = "Friday " + leak
            self.refused("holds an address, a path or a long id")
        for name, value in (("vault", "person"), ("note", "../notes.md"), ("note", "/srv/notes.md")):
            self.setUp()
            self.node("line-launch-friday")["ref"][name] = value
            self.refused("ref: ")
        self.setUp()
        self.node("code-build-pack")["ref"]["repo"] = "github.com/acme/payments"
        self.refused("does not fit")

    def test_the_file_has_one_spelling(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "graph.json")
            for text, why in ((SAVED.replace("  ", " "), "spelled"), (SAVED.replace("\n", "\r\n"), "spelled"),
                              (SAVED.replace('  "version": 1,\n  "fictional": true,', '  "fictional": true,\n  "version": 1,'), "spelled"),
                              (SAVED[:-9], "cannot be read"), ("\ufeff" + SAVED, "cannot be read"),
                              (SAVED.replace("{", '{"version": 1,', 1), "given twice"), ("[" * 100000, "cannot be read")):
                Path(path).write_bytes(text.encode("utf-8"))
                self.assertRegex(" ".join(shape.load(path)[1]), why)
            Path(path).write_bytes(b"\xff")
            self.assertRegex(" ".join(shape.load(path)[1]), "cannot be read")

    def test_the_guide_names_every_member_and_kind(self):
        """The tables of README.md against the validator, so that neither can drift."""
        rows = re.findall(r"^\| `(\w+)` \| (.*?) \|", README.split("**Nodes**")[1], re.M)
        self.assertEqual({name for name, _ in rows}, set(shape.NODES) | set(shape.EDGES) | set(shape.EVENTS))
        cells = dict(rows)
        for kind, (more, ref) in shape.NODES.items():
            self.assertEqual(re.findall(r"`(\w+)`", cells[kind]), list(more) + list(ref or {}), kind)
        for kind, (starts, ends) in shape.EDGES.items():
            self.assertEqual([set(side.split(" or ")) for side in cells[kind].split(" → ")], [starts, ends], kind)
        for members in (shape.TOP, shape.CLUSTER, shape.NODE, shape.EDGE, shape.EVENT):
            for name in members:
                self.assertIn("`%s`" % name, README)
        counts = "%d nodes, %d edges and %d events" % tuple(len(self.graph[part]) for part in ("nodes", "edges", "events"))
        self.assertIn(counts, " ".join(README.split()))


class Story(unittest.TestCase):
    """What the issue asks this graph to show."""

    def test_two_assistants_and_a_correction(self):
        graph = shape.parse(SAVED)
        nodes = {node["id"]: node for node in graph["nodes"]}
        kinds = [node["kind"] for node in graph["nodes"]]
        self.assertEqual({kind for kind in shape.NODES if kind not in kinds}, set())
        self.assertGreaterEqual(kinds.count("agent"), 2)
        self.assertGreaterEqual(len(graph["clusters"]), 4)
        correction, = [event for event in graph["events"] if event["kind"] == "corrected"]
        new, old = (nodes[i] for i in correction["nodeIds"][:2])
        self.assertIn("Friday 4 June 2027", new["text"])
        self.assertIn("Thursday 3 June 2027", old["text"])
        self.assertIn("replaced it on 1 December 2026 with “Launch on Friday”", old["summary"])
        answer, = [event for event in graph["events"] if event["kind"] == "retrieved"]
        self.assertGreater(graph["events"].index(answer), graph["events"].index(correction))
        self.assertEqual(answer["nodeIds"][1:3], [new["id"], old["id"]])
        first = next(edge["source"] for edge in graph["edges"]
                     if edge["kind"] == "wrote" and nodes[edge["source"]]["kind"] == "agent")
        self.assertNotEqual(answer["nodeIds"][0], first)

    def test_an_edge_never_shows_before_its_event(self):
        """README.md: an edge is there once both ends are. Each must arrive with a new node."""
        graph = shape.parse(SAVED)
        shown, drawn = set(), 0
        for event in graph["events"]:
            shown |= set(event["nodeIds"])
            now = sum({edge["source"], edge["target"]} <= shown for edge in graph["edges"])
            self.assertGreater(now, drawn, event["id"])
            drawn = now
        self.assertEqual(drawn, len(graph["edges"]))


@unittest.skipUnless(BINARY.is_file(), "no build of Exograph: set EXOGRAPH_BINARY")
class Exported(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()

    def export(self, name, told, client=seed.Session, **env):
        """The graph of a fresh root in a new folder, with more variables for its commands."""
        folder = self.folder / name
        folder.mkdir()
        root = seed.Root(BINARY, folder, told, dict(seed.environment(folder / "home"), **env))
        root.client = client
        return shape.text_of(seed.Export(root).play())

    def run_script(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["seed.py", "--binary", str(BINARY), *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = seed.main()
        return status, out.getvalue() + err.getvalue()

    def test_the_export_is_the_same_on_any_day_and_in_any_folder(self):
        # These two clocks are 26 hours apart, so they never show the same date. The server
        # stamps its own on each line, so every line id differs between the two roots.
        zones = {"west %25 é": "WEST12", "east": "EAST-14"}
        with ThreadPoolExecutor() as pool:
            for text in pool.map(lambda name: self.export(name, story(), TZ=zones[name]), zones):
                self.assertEqual(text, SAVED)
        stamps = [set(re.findall(r"\(by:\w+@\w+ (\S+)\)", (self.folder / name / PLAN).read_text(encoding="utf-8")))
                  for name in zones]
        self.assertTrue(all(stamps))
        self.assertTrue(stamps[0].isdisjoint(stamps[1]), stamps)

    def test_without_the_correction_relay_finds_thursday(self):
        told = story()
        told["steps"] = [step for step in told["steps"] if step["id"] != "move-launch"]
        with self.assertRaisesRegex(seed.Failed, "the answer of ask-relay"):
            self.export("friday", told)
        next(step for step in told["steps"] if "question" in step)["finds"] = ["launch-thursday"]
        graph = shape.parse(self.export("thursday", told))
        answer, = [event for event in graph["events"] if event["kind"] == "retrieved"]
        self.assertIn("It finds “Kestrel launches on Thursday 3 June 2027.”", answer["summary"])
        self.assertNotIn("Friday 4 June 2027", answer["summary"])

    def test_an_old_line_that_ranks_first_leads_to_the_one_that_holds(self):
        told = story()
        next(step for step in told["steps"] if "question" in step)["question"] = "Kestrel launches on Thursday 3 June 2027"
        first = []

        class Watched(seed.Session):
            def call(self, tool, **args):
                body = super().call(tool, **args)
                first.extend(hit["text"][0] for hit in body.get("hits", [])[:1])
                return body

        graph = shape.parse(self.export("ranked", told, Watched))
        self.assertIn("Thursday 3 June 2027", first[0])
        answer, = [event for event in graph["events"] if event["kind"] == "retrieved"]
        self.assertEqual(answer["nodeIds"][:3], ["agent-relay", "line-launch-friday", "line-launch-thursday"])

    def test_relay_itself_retrieves_the_launch_in_a_session_of_its_own(self):
        sessions = []

        class Recorder(seed.Session):
            def __init__(self, root, who):
                self.calls = []
                sessions.append((who, self.calls))
                super().__init__(root, who)

            def call(self, tool, **args):
                self.calls.append((tool, args.get("query") or args.get("note")))
                return super().call(tool, **args)

        self.assertEqual(self.export("callers", story(), Recorder), SAVED)
        # The whole session, so nothing was read before the search. The reads are of the line
        # that holds and of the one it replaced.
        self.assertEqual([one for one in sessions if "search" in dict(one[1])], [
            (["--as", "agent:relay", "--for", "person:alice"],
             [("search", "When does Kestrel launch?")] + [("read", "launch/launch-plan.md")] * 2)])

    def test_other_words_than_the_storys_are_not_written(self):
        class Garbled(seed.Session):
            def call(self, tool, **args):
                if tool == "note_append":
                    args = copy.deepcopy(args)
                    args["observations"][0]["text"] += " Really."
                return super().call(tool, **args)

        with self.assertRaisesRegex(seed.Failed, "the words of launch-thursday"):
            self.export("garbled", story(), Garbled)

    def test_a_hit_that_no_source_has_and_a_second_hit_are_refused(self):
        def extra(change):
            class Client(seed.Session):
                def call(self, tool, **args):
                    body = super().call(tool, **args)
                    if tool == "search":
                        hit = copy.deepcopy(next(hit for hit in body["hits"] if "line" not in hit))
                        body["hits"].append(change(hit))
                    return body
            return Client

        for name, why, change in (
                ("row", "a hit in rollout-call at", lambda hit: dict(hit, loc=dict(hit["loc"], lines=[99, 99]))),
                ("words", "the text of the hit in rollout-call", lambda hit: dict(hit, loc=dict(hit["loc"], lines=[8, 8]))),
                ("twice", "ask-relay finds a line twice", lambda hit: dict(hit, score=0.1))):
            with self.assertRaisesRegex(seed.Failed, why):
                self.export(name, story(), extra(change))

    def test_the_words_of_a_line_are_taken_as_they_are(self):
        told = story()
        told["steps"][3]["lines"][0]["text"] = "On any DAY (.*) a path shows its newest report."
        self.assertIn("On any DAY (.*) a path", self.export("words", told))

    def test_the_export_is_checked_like_a_file(self):
        told = story()
        told["clusters"][0] = dict(reversed(list(told["clusters"][0].items())))
        folder = self.folder / "order"
        folder.mkdir()
        with self.assertRaisesRegex(seed.Failed, "is not spelled as seed.py writes it"):
            seed.export(BINARY, folder, told)

    def test_a_line_of_another_writer_is_not_exported(self):
        root = seed.Root(BINARY, self.folder, story())
        plain = root.session
        root.session = lambda name: plain("nadia" if name == "theo" else name)
        with self.assertRaisesRegex(seed.Failed, "the author of save-maps"):
            seed.Export(root).play()

    def test_no_value_of_a_read_can_be_wrong_unseen(self):
        self.every_wrong_value(lambda tool: tool == "read")

    def test_no_value_of_another_answer_can_be_wrong_unseen(self):
        self.every_wrong_value(lambda tool: tool != "read")

    def every_wrong_value(self, chosen):
        """Records every answer of one export. Then plays them again in memory, each time with
        one value of one answer changed, of another type or left out: the export must stop.
        IGNORED and ANY_OF have what the export may miss, and none of it is in the graph."""
        log = []

        class Recorder(seed.Session):
            def call(self, tool, **args):
                body = super().call(tool, **args)
                log.append((tool, args, copy.deepcopy(body)))
                return body

        class Player:
            def __init__(self):
                self.left = iter(log)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def call(self, tool, **args):
                was, asked, body = next(self.left)
                seed.same("the call", (tool, args), (was, asked))
                return body

        root = seed.Root(BINARY, self.folder, story())
        root.client = Recorder
        self.assertEqual(shape.text_of(seed.Export(root).play()), SAVED)
        root.sync = lambda: None
        root.function = functools.lru_cache(None)(lambda loc, real=root.function: real(json.loads(loc)))
        ask, root.function = root.function, lambda loc: ask(json.dumps(loc))

        def missed():
            """Whether the export of the changed answers goes through."""
            player = Player()
            root.session = lambda name: player
            try:
                self.assertEqual(shape.text_of(seed.Export(root).play()), SAVED)
            except (seed.Failed, LookupError, TypeError, ValueError, AttributeError):
                return False
            return True

        self.assertTrue(missed())
        unseen = set()
        for tool, _, body in [entry for entry in log if chosen(entry[0])]:
            for path in list(spots(body)):
                *way, last = path
                holder, good = at(body, way), at(body, path)
                name = ".".join([tool] + [key for key in path if isinstance(key, str)])
                for other in others(good):
                    holder[last] = other
                    if missed():
                        unseen.add(name)
                holder[last] = good
                kept = copy.copy(holder)
                del holder[last]
                if missed():
                    unseen.add(name if isinstance(holder, dict) else name + ", one left out")
                holder.clear()
                holder.update(kept) if isinstance(holder, dict) else holder.extend(kept)
        self.assertEqual({name for name in unseen if name not in IGNORED and not name.startswith(ANY_OF)}, set())

    def test_a_name_in_the_story_is_used_once(self):
        told = story()
        lines = told["steps"][1]["lines"]
        lines[1]["id"] = lines[0]["id"]
        with self.assertRaisesRegex(seed.Failed, "'pack-before-walk' is in the story twice"):
            self.export("lines", told)
        told = story()
        told["steps"][4]["note"]["id"] = told["steps"][0]["note"]["id"]
        with self.assertRaisesRegex(seed.Failed, "'launch-plan' is in the story twice"):
            self.export("notes", told)
        with self.assertRaisesRegex(seed.Failed, "the reader is not one of the people"):
            self.export("reader", dict(story(), reader="alice:; echo unexpected"))

    def test_a_name_in_the_story_cannot_leave_the_root(self):
        kept = self.folder / "sentinel.md"
        kept.write_text("mine", encoding="utf-8")
        for name in (str(kept)[:-3], "../../../../../sentinel", "a/b", "", "Two words"):
            told = story()
            told["sources"][name] = told["sources"]["field-test"]
            with self.assertRaisesRegex(seed.Failed, "is not an id"):
                self.export("root", told)
            self.assertEqual(list((self.folder / "root").iterdir()), [])
            (self.folder / "root").rmdir()
        self.assertEqual(kept.read_text(encoding="utf-8"), "mine")

    def test_the_comparison_is_of_bytes(self):
        path = self.folder / "graph.json"
        path.write_bytes(SAVED.replace("\n", "\r\n").encode("utf-8"))
        with mock.patch.object(shape, "GRAPH", str(path)):
            status, said = self.run_script()
        self.assertEqual(status, 1, said)
        self.assertIn("is not what this build exports", said)

    def test_a_root_with_anything_else_in_it_is_not_exported(self):
        class Planted(seed.Export):
            def ask(self, step):
                super().ask(step)
                with self.root.session("theo") as theo:
                    theo.call("note_append", vault="org", note="other.md", title="Other", observations=[
                        {"category": "fact", "text": "Something else.", "provenance": "stated", "unsourced": "test"}])

        folder = self.folder / "planted"
        folder.mkdir()
        root = seed.Root(BINARY, folder, story())
        with self.assertRaisesRegex(seed.Failed, "the lines of the vaults: the server says 10, the story 9"):
            Planted(root).play()

    def test_nothing_of_the_callers_environment_is_used(self):
        home = self.folder / "home"
        (home / ".config/git").mkdir(parents=True)
        for name in (".gitconfig", ".config/git/config"):
            (home / name).write_text("[broken\n", encoding="utf-8")
        real = self.folder / "real-root"
        hostile = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "EXOGRAPH_ROOT": str(real),
                   "GIT_DIR": str(real), "GIT_AUTHOR_NAME": "Real Person", "HTTPS_PROXY": "http://127.0.0.1:9"}
        with mock.patch.dict(os.environ, hostile):
            status, said = self.run_script()
        self.assertEqual((status, said), (0, "The fresh export is graph.json, byte for byte\n"))
        self.assertFalse(real.exists())
        self.assertEqual(sorted(p.name for p in home.iterdir()), [".config", ".gitconfig"])

    def test_keep_makes_a_new_root_and_touches_no_other(self):
        kept = self.folder / "a new/kept"
        status, said = self.run_script("--keep", str(kept))
        self.assertEqual(status, 0, said)
        self.assertIn("'%s' --as person:alice" % (kept / "root"), said)
        self.assertEqual(kept.stat().st_mode & 0o777, 0o700)
        before = {p: p.read_bytes() for p in kept.rglob("*") if p.is_file()}
        self.assertIn(kept / PLAN, before)
        status, said = self.run_script("--keep", str(kept))
        self.assertEqual(status, 1)
        self.assertIn("File exists", said)
        self.assertEqual({p: p.read_bytes() for p in kept.rglob("*") if p.is_file()}, before)

    def test_a_failed_run_leaves_no_folder_and_the_saved_graph_alone(self):
        told = story()
        told["steps"][-1]["lines"][0]["category"] = "Not A Category"        # fails in the last step
        told = json.dumps(told)
        path = self.folder / "story.json"
        path.write_text(told, encoding="utf-8")
        kept = self.folder / "kept"
        with mock.patch.object(seed, "STORY", path):
            status, said = self.run_script("--keep", str(kept), "--write")
        self.assertEqual(status, 1, said)
        self.assertTrue(said.startswith("failed: "), said)
        self.assertFalse(kept.exists())
        self.assertEqual(Path(shape.GRAPH).read_text(encoding="utf-8"), SAVED)


if __name__ == "__main__":
    unittest.main()
