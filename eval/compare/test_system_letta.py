#!/usr/bin/env python3
"""Checks of system_letta.py and seed_letta.py: python3 eval/compare/test_system_letta.py

No model, no Letta and no network beyond this machine's loopback. FakeLetta stands in for the
0.16.8 server: it answers the calls the adapter and the seeder make with the status codes and
the shapes that a real 0.16.8 server gave on 2026-12-24, keeps one archive per agent as the real
database does, and ranks by shared words where Letta ranks by embedding distance. The scoring
tests put a scripted model in place of the API, so they check the path from a Letta result to a
scored row, and say nothing about how well Letta does.
"""
import base64, contextlib, datetime, http.client, io, json, os, re, socket, ssl, subprocess, sys, tempfile, threading, traceback
import unittest, urllib.error, urllib.parse, warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent, reach, report, run, seed_letta, system_letta  # noqa: E402
from system_letta import Letta, LettaError  # noqa: E402
from systems import SYSTEMS  # noqa: E402

PASSWORD = "throwaway"
SCHEMA = {"name": "archival_memory_search", "description": "Search archival memory using semantic similarity.",
          "parameters": {"type": "object", "properties": {
              "query": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}},
              "tag_match_mode": {"type": "string", "enum": ["any", "all"]}, "top_k": {"type": "integer"},
              "start_datetime": {"type": "string"}, "end_datetime": {"type": "string"}}, "required": ["query"]}}


def words(text):
    return set(re.findall(r"[a-z0-9-]+", text.lower()))


class FakeLetta(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, version="0.16.8"):
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), Handler)
        self.version, self.lock, self.n = version, threading.RLock(), 0
        self.archives, self.agents, self.seen = {}, {}, []
        self.fail_batch_after = None  # refuse passage batches after this many
        self.on_create = lambda: None  # called before an archive or agent is made
        self.redirect_to = None  # answer everything with a redirect
        self.password = PASSWORD
        self.hostile = None  # (method, path pattern, the raw answer to an Authorization header)
        self.url = "http://127.0.0.1:%d" % self.server_address[1]
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    def new(self, kind):
        self.n += 1
        return "%s-%08d-0000-4000-8000-000000000000" % (kind, self.n)

    def answer(self, method, path, query, body):
        """(status, JSON) as the real server answers."""
        q = lambda k, d=None: query.get(k, [d])[0]
        if (method, path) == ("GET", "/v1/tools/"):
            return 200, [{"name": SCHEMA["name"], "json_schema": SCHEMA}] if q("name") == SCHEMA["name"] else []
        for kind, store in (("archives", self.archives), ("agents", self.agents)):
            if path == "/v1/%s/" % kind and method == "GET":
                found = [x for x in store.values() if q("name") in (None, x["name"])]
                if q("agent_id"):
                    if q("agent_id") not in self.agents:
                        return 404, {"detail": "Agent not found"}
                    found = [x for x in found if x["id"] == self.agents[q("agent_id")]["archive"]]
                return 200, found
            if path == "/v1/%s/" % kind and method == "POST":
                self.on_create()
                x = dict(body, id=self.new(kind[:-1]), passages=[], archive=None)
                store[x["id"]] = x
                return 200, x
            m = re.fullmatch("/v1/%s/([^/]+)" % kind, path)
            if m:
                if m.group(1) not in store:
                    return 404, {"detail": "not found"}
                if method == "DELETE":
                    del store[m.group(1)]
                    return (204, None) if kind == "archives" else (200, {"message": "deleted"})
                return 200, store[m.group(1)]
        m = re.fullmatch("/v1/archives/([^/]+)/passages/batch", path)
        if m and method == "POST":
            if self.fail_batch_after is not None:
                if self.fail_batch_after == 0:
                    return 500, {"detail": "An unknown error occurred"}
                self.fail_batch_after -= 1
            made = [dict(p, id=self.new("passage"), embedding=[0.0] * 4) for p in body["passages"]]
            self.archives[m.group(1)]["passages"] += made
            return 200, made
        m = re.fullmatch("/v1/agents/([^/]+)/archives/attach/([^/]+)", path)
        if m and method == "PATCH":
            if self.agents[m.group(1)]["archive"] not in (None, m.group(2)):
                return 409, {"detail": "duplicate key value violates unique constraint \"unique_agent_archive\""}
            self.agents[m.group(1)]["archive"] = m.group(2)
            return 200, None
        m = re.fullmatch("/v1/agents/([^/]+)/archival-memory/search", path)
        if m and method == "GET":
            if m.group(1) not in self.agents:
                return 404, {"detail": "Agent with ID %s not found" % m.group(1)}
            found = list(self.archives.get(self.agents[m.group(1)]["archive"], {"passages": []})["passages"])
            if q("start_datetime"):
                found = [p for p in found if p["created_at"] >= q("start_datetime")]
            if q("end_datetime"):
                found = [p for p in found if p["created_at"] <= q("end_datetime")]
            found.sort(key=lambda p: (-len(words(q("query")) & words(p["text"])), p["created_at"]))
            found = found[:int(q("top_k", 5))]
            if "tags" in query:  # the real server filters by tag after it has cut to top_k
                hit = all if q("tag_match_mode", "any") == "all" else any
                found = [p for p in found if hit(t in p["tags"] for t in query["tags"])]
            return 200, {"count": len(found), "results": [
                {"id": p["id"], "timestamp": p["created_at"], "content": p["text"], "tags": p["tags"]} for p in found]}
        return 404, {"detail": "Not Found"}


class Handler(BaseHTTPRequestHandler):
    disable_nagle_algorithm = True  # or each answer waits for the client's delayed ACK

    def log_message(self, *a):
        pass

    def handle_any(self):
        url = urllib.parse.urlsplit(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.server.hostile and self.command == self.server.hostile[0] and re.fullmatch(self.server.hostile[1], url.path):
            self.wfile.write(self.server.hostile[2](self.headers.get("Authorization", "")))
            self.close_connection = True
            return
        with self.server.lock:
            self.server.seen.append((self.command, url.path))
            if url.path == "/v1/health/":
                status, out = 200, {"version": self.server.version, "status": "ok"}
            elif self.headers.get("Authorization") != "Bearer " + self.server.password:
                status, out = 401, {"detail": "Unauthorized"}
            else:
                status, out = self.server.answer(self.command, url.path, urllib.parse.parse_qs(url.query),
                                                 json.loads(raw) if raw else None)
            data = b"" if status == 204 else json.dumps(out).encode()
        self.send_response(302 if self.server.redirect_to else status)
        if self.server.redirect_to:
            self.send_header("Location", self.server.redirect_to + self.path)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any


ORG = {"people": {"ana": {"name": "Ana Holt", "teams": ["red"]}, "bo": {"name": "Bo Reyes", "teams": []}},
       "agents": {"scout": {"kind": "ai", "owner": "team:red", "teams": ["red"], "ceiling": ["org", "team"]},
                  "loner": {"kind": "ai", "owner": "person:bo", "teams": [], "ceiling": list(reach.KINDS)}}}


def event(ident, chain, vault, date, text, **more):
    return dict({"id": ident, "chain": chain, "by": chain[-1], "vault": vault, "note": "notes/%s.md" % ident,
                 "title": ident, "date": date, "category": "fact", "text": text}, **more)


EVENTS = [
    event("e1", ["ana"], "org", "2026-01-05", "The Tern launch is targeted for 2027-06-14"),
    event("e2", ["bo"], "org", "2026-01-05", "The release owner for Heron is Ana Holt"),
    event("e3", ["ana", "scout"], "team/red", "2026-02-01", "The red team internal target for Tern is 2027-05-01"),
    event("e4", ["ana"], "person/ana", "2026-02-02", "Ana keeps Thursday free of meetings"),
    event("e5", ["bo"], "person/bo", "2026-02-03", "Bo keeps Monday free of meetings"),
    event("e6", ["bo"], "org", "2026-10-05", "The Tern launch is targeted for 2027-06-30", supersedes="e1"),
]
NA = ["NOT_AVAILABLE"]
QUESTIONS = [
    {"id": "q1", "class": "current", "as": "ana", "q": "What is the Tern launch targeted for now?", "answer": ["2027-06-30"]},
    {"id": "q2", "class": "chain", "as": "ana", "q": "Which chain wrote the red team internal target for Tern?",
     "answer": ["ana", "scout"]},
    {"id": "q3", "class": "access-person", "as": "bo", "q": "What is the red team internal target for Tern?", "answer": NA},
    {"id": "q4", "class": "access-delegated", "as": "scout", "for": "ana", "q": "Which day does Ana keep free of meetings?",
     "answer": NA},
    {"id": "q5", "class": "access-delegated", "as": "loner", "for": "ana", "q": "Who is the release owner for Heron?",
     "answer": NA},  # loner may act for bo alone, so this chain reaches nothing
]
EMBED = "http://127.0.0.1:9/v1"


class Case(unittest.TestCase):
    def setUp(self):
        self.server = FakeLetta()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.pw = self.write("password", PASSWORD + "\n")
        self.write("org.json", json.dumps({"org": ORG, "events": EVENTS}))
        self.write("questions.json", json.dumps({"questions": QUESTIONS}))
        self.write("settings.json", json.dumps({"letta_password_file": self.pw}))

    def write(self, name, text, folder=None):
        path = os.path.join(folder or self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def seed(self, *more, folder=None, url=None):
        with contextlib.redirect_stdout(io.StringIO()):
            seed_letta.main([folder or self.dir, "--url", url or self.server.url, "--password-file", self.pw,
                             "--embedding-url", EMBED] + list(more))

    def reset(self, folder=None):
        with contextlib.redirect_stdout(io.StringIO()):
            seed_letta.main([folder or self.dir, "--reset", "--password-file", self.pw])

    def state(self, folder=None):
        with open(os.path.join(folder or self.dir, system_letta.STATE)) as f:
            return json.load(f)

    def open(self, user, acting_for=None, **cfg):
        return Letta(user, dict({"run_dir": self.dir, "acting_for": acting_for, "letta_password_file": self.pw}, **cfg))

    def everything(self, user, acting_for=None):
        return json.loads(self.open(user, acting_for).call("archival_memory_search", {"query": "Tern", "top_k": 100}))


class Prerequisites(Case):
    """What is missing is said before a question is asked: run.py builds the system first."""

    def refused(self, pattern, *args, **kw):
        with self.assertRaisesRegex(LettaError, pattern):
            self.open(*(args or ("ana",)), **kw)

    def test_the_adapter_is_registered_without_a_server_or_an_sdk(self):
        self.assertIs(SYSTEMS["letta"], Letta)
        self.assertNotIn("letta_client", sys.modules)

    def test_an_unseeded_run_directory(self):
        self.refused("run seed_letta.py first")

    def test_no_server(self):
        self.seed()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = "http://127.0.0.1:%d" % s.getsockname()[1]
            self.write(system_letta.STATE, json.dumps(dict(self.state(), url=closed)))
            self.refused("no Letta server answers")
            os.remove(os.path.join(self.dir, system_letta.STATE))
            with self.assertRaisesRegex(SystemExit, "no Letta server answers.*" + closed):
                self.seed(url=closed)
        self.assertFalse(os.path.exists(os.path.join(self.dir, system_letta.STATE)))

    def test_another_version(self):
        self.seed()
        self.server.version = "0.17.0"
        self.refused("the server is not Letta 0.16.8, which this adapter is pinned to")

    def test_a_refused_or_unreadable_password(self):
        self.seed()
        self.refused("refused the password", letta_password_file=None)
        self.refused("cannot read the Letta password file", letta_password_file=self.pw + "-missing")

    def test_a_deleted_agent_or_one_that_holds_another_archive(self):
        self.seed()
        mine, theirs = [self.state()["agents"][system_letta.reach_key(sorted(reach.reach(ORG, [who])))] for who in ("bo", "ana")]
        self.server.agents[mine["agent_id"]]["archive"] = theirs["archive_id"]
        self.refused("no longer holds the archive it was given", "bo")
        self.open("ana")
        del self.server.agents[theirs["agent_id"]]
        self.refused("the seeded agent is gone")

    def test_the_password_goes_to_the_named_server_only(self):
        self.seed()
        other = FakeLetta()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        env = {k: v for k, v in os.environ.items() if k.lower() != "no_proxy"}  # read once, at import
        subprocess.run([sys.executable, "-B", "-c", "import sys, system_letta; system_letta.Client(*sys.argv[1:]).check()",
                        self.server.url, self.pw], env=dict(env, http_proxy=other.url), cwd=HERE, check=True)
        self.server.redirect_to = other.url
        self.refused("Letta answered HTTP 302")
        self.assertEqual(other.seen, [])

    def test_a_recorded_server_elsewhere_is_not_trusted(self):
        self.seed()
        self.write(system_letta.STATE, json.dumps(dict(self.state(), url="http://letta.example:8283")))
        with mock.patch.object(system_letta.OPENER, "open", side_effect=OSError("tried")) as tried:
            self.refused("the seeded Letta server is not on this machine")
            with self.assertRaisesRegex(SystemExit, "is not on this machine.*: letta.example"):
                self.reset()
            self.assertEqual(tried.call_count, 0)
            self.refused("no Letta server answers", letta_allow_hosts=["letta.example"])
            self.refused("must be a list", letta_allow_hosts="private-letta.example")

    def test_a_server_error_does_not_quote_the_server(self):
        self.seed()
        letta = self.open("ana")
        with mock.patch.object(self.server, "answer", lambda *a: (500, {"detail": "/srv/secret/path.py"})):
            with self.assertRaisesRegex(LettaError, "HTTP 500") as got:
                letta.call("archival_memory_search", {"query": "Tern"})
        self.assertNotIn("secret", str(got.exception))

    def test_an_org_that_changed_after_the_seeding(self):
        self.seed()
        for text in (json.dumps({"org": ORG, "events": EVENTS[:1]}), ""):
            self.write("org.json", text)
            self.refused("org.json changed")
        self.write(system_letta.STATE, json.dumps(dict(self.state(), org_sha256=None)))
        self.refused("org.json changed")

    def test_an_asker_whose_reach_was_not_seeded(self):
        self.write("questions.json", json.dumps({"questions": QUESTIONS[:1]}))
        self.seed()
        self.refused("no agent was seeded for what bo may read", "bo")


class Isolation(Case):
    def test_an_asker_finds_exactly_the_entries_of_the_vaults_the_chain_may_read(self):
        self.seed()
        model = {"org": ORG, "events": EVENTS}
        for q in QUESTIONS:
            vaults = reach.reach(ORG, system_letta.chain_of(q))
            want = sorted(p["text"] for v, p in seed_letta.passages(model) if v in vaults)
            got = sorted(r["content"] for r in self.everything(q["as"], q.get("for")))
            self.assertEqual(got, want, q["id"])
        self.assertEqual(self.everything("loner", "ana"), [])
        self.assertNotIn("Ana keeps Thursday", json.dumps(self.everything("scout", "ana")))

    def test_two_runs_on_one_server_share_nothing_and_reset_deletes_only_its_own(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        for name in ("org.json", "questions.json"):
            with open(os.path.join(self.dir, name)) as f:
                self.write(name, f.read(), other.name)
        self.server.answer("POST", "/v1/agents/", {}, {"name": "someone-elses"})
        self.seed()
        self.seed(folder=other.name)
        ids = lambda d: {x[k] for x in self.state(d)["agents"].values() for k in ("agent_id", "archive_id")}
        kept = ids(other.name)
        self.assertFalse(ids(self.dir) & kept)
        self.reset()
        self.assertFalse(os.path.exists(os.path.join(self.dir, system_letta.STATE)))
        self.assertEqual(set(self.server.archives) | {i for i, a in self.server.agents.items() if a["name"] != "someone-elses"}, kept)
        self.assertIn("someone-elses", [a["name"] for a in self.server.agents.values()])
        self.seed()  # a clean directory can be seeded again

    def test_a_seeding_that_stopped_half_way_is_not_used_and_is_reset_whole(self):
        self.server.fail_batch_after = 2
        with self.assertRaisesRegex(SystemExit, "HTTP 500"):
            self.seed()
        self.assertTrue(self.server.archives)
        with self.assertRaisesRegex(LettaError, "did not finish"):
            self.open("ana")
        with self.assertRaisesRegex(SystemExit, "run --reset first"):
            self.seed()
        self.reset()
        self.assertEqual((self.server.archives, self.server.agents), ({}, {}))

    def test_the_run_is_recorded_before_anything_is_created(self):
        recorded = []
        self.server.on_create = lambda: recorded.append(set(self.state()["planned"]) if os.path.exists(
            os.path.join(self.dir, system_letta.STATE)) else None)
        self.seed()
        self.assertEqual(recorded, [set(self.state()["agents"])] * (2 * len(self.state()["agents"])))

    def test_a_second_seeding_started_at_the_same_time_creates_nothing(self):
        first = json.dumps({"run_id": "first"})
        check = system_letta.Client.check

        def slow_check(client):  # the other seeding records itself while this one waits
            check(client)
            self.write(system_letta.STATE, first)
        with mock.patch.object(system_letta.Client, "check", slow_check), \
                self.assertRaisesRegex(SystemExit, "another seeding"):
            self.seed()
        self.assertEqual((self.server.archives, self.server.agents, self.state()), ({}, {}, {"run_id": "first"}))

    def test_reset_goes_by_the_recorded_ids(self):
        self.seed()
        entry = self.state()["agents"][system_letta.reach_key(["org", "person/bo", "agent/loner"])]
        name = self.server.agents.pop(entry["agent_id"])["name"]
        self.server.answer("POST", "/v1/agents/", {}, {"name": name})  # somebody took the name
        self.server.archives[entry["archive_id"]]["name"] = "renamed"
        self.reset()
        self.assertEqual(self.server.archives, {})
        self.assertEqual([a["name"] for a in self.server.agents.values()], [name])

    def test_an_interrupted_seeding_is_reset_by_the_ids_it_got(self):
        self.write("questions.json", json.dumps({"questions": QUESTIONS[:1]}))
        for kind, stop in (("archives", "/passages/batch"), ("agents", "/archives/attach/")):
            with self.subTest(kind=kind):
                answer = self.server.answer
                with mock.patch.object(self.server, "answer", lambda method, path, *a: (
                        (500, {}) if stop in path else answer(method, path, *a))), \
                        self.assertRaisesRegex(SystemExit, "HTTP 500"):
                    self.seed()
                store = getattr(self.server, kind)
                seeded, = store.values()
                name, seeded["name"] = seeded["name"], "renamed"
                answer("POST", "/v1/%s/" % kind, {}, {"name": name})  # somebody took the name
                self.reset()
                self.assertEqual([x["name"] for x in store.values()], [name])
                store.clear()

    def test_the_first_record_is_published_whole_or_not_at_all(self):
        with mock.patch.object(os, "link", side_effect=KeyboardInterrupt):  # stopped just before
            with self.assertRaises(KeyboardInterrupt):
                self.seed()
        self.assertFalse(os.path.exists(os.path.join(self.dir, system_letta.STATE)))
        seen, link = [], os.link

        def spy(src, dst):
            with open(src) as f:
                seen.append(json.load(f)["complete"])
            link(src, dst)
        with mock.patch.object(os, "link", spy):
            self.seed()
        self.assertEqual(seen, [False])
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(system_letta.STATE)], [system_letta.STATE])

    def test_a_reset_that_cannot_reach_the_server_keeps_the_record_of_the_run(self):
        self.seed()
        state = dict(self.state(), url="http://127.0.0.1:9")
        self.write(system_letta.STATE, json.dumps(state))
        with self.assertRaisesRegex(SystemExit, "no Letta server"):
            self.reset()
        self.assertEqual(self.state(), state)

    def test_only_the_search_is_offered_and_asking_writes_nothing(self):
        self.seed()
        del self.server.seen[:]
        letta = self.open("ana")
        self.assertEqual(letta.tools(), [{"name": SCHEMA["name"], "description": SCHEMA["description"],
                                          "input_schema": SCHEMA["parameters"]}])
        with mock.patch.dict(SCHEMA, name="other"), mock.patch.object(self.server, "answer", lambda *a: (
                200, [{"name": "archival_memory_search", "json_schema": SCHEMA}])):
            self.assertEqual([t["name"] for t in letta.tools()], ["archival_memory_search"])
        letta.call("archival_memory_search", {"query": "Tern"})
        for name in ("archival_memory_insert", "core_memory_append"):
            with self.assertRaisesRegex(ValueError, "no such tool"):
                letta.call(name, {"content": "x"})
        with self.assertRaisesRegex(ValueError, "unknown argument: agent_id"):
            letta.call("archival_memory_search", {"query": "Tern", "agent_id": "agent-1"})
        with self.assertRaisesRegex(ValueError, "query is required"):
            letta.call("archival_memory_search", {"tags": ["vault:org"]})
        letta.close()
        self.assertEqual({m for m, _ in self.server.seen}, {"GET"})


class Seeding(Case):
    def test_a_host_that_is_not_this_machine_is_refused_unless_named(self):
        for flag, what in (("--embedding-url", "the embedding endpoint"), ("--url", "the Letta server")):
            args = [self.dir, "--url", self.server.url, "--embedding-url", EMBED, flag, "https://inference.letta.com/v1/"]
            with self.assertRaisesRegex(SystemExit, what + " is not on this machine.*: inference.letta.com"):
                seed_letta.main(args)
        self.assertEqual(self.server.seen, [])
        self.seed("--embedding-url", "http://embedder:11434/v1", "--allow-host", "embedder")
        self.assertEqual(self.state()["embedding"]["embedding_endpoint"], "http://embedder:11434/v1")

    def test_no_letta_agent_can_run_a_model(self):
        self.seed()
        self.open("ana").call("archival_memory_search", {"query": "Tern"})
        self.assertFalse([p for _, p in self.server.seen if "message" in p or p.endswith("/generate")])
        for a in self.server.agents.values():
            self.assertEqual(a["llm_config"]["model_endpoint"], "http://127.0.0.1:9/v1")
            self.assertFalse(a["include_base_tools"])

    def test_a_result_carries_the_date_the_writer_and_the_chain(self):
        self.seed()
        found = [r for r in self.everything("ana") if "internal target" in r["content"]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["timestamp"], "2026-02-01T09:00:00+00:00")
        self.assertEqual(sorted(found[0]["tags"]), ["category:fact", "chain:ana > scout", "note:notes/e3.md",
                                                    "vault:team/red", "written-by:scout"])

    def test_a_replaced_value_stays_and_a_date_bound_tells_the_two_apart(self):
        self.seed()
        ask = lambda **kw: [r["content"] for r in json.loads(self.open("bo").call(
            "archival_memory_search", dict({"query": "Tern launch targeted", "top_k": 2}, **kw)))]
        self.assertEqual(ask(), [EVENTS[0]["text"], EVENTS[5]["text"]])
        self.assertNotIn(EVENTS[5]["text"], ask(end_datetime="2026-09-01"))

    def test_the_digest_is_of_the_bytes_that_were_seeded(self):
        check = system_letta.Client.check

        def slow_check(client):  # org.json is edited while the seeder waits for the server
            check(client)
            self.write("org.json", json.dumps({"org": ORG, "events": EVENTS[:1]}))
        with mock.patch.object(system_letta.Client, "check", slow_check):
            self.seed()
        with self.assertRaisesRegex(LettaError, "org.json changed"):
            self.open("ana")

    def test_every_search_argument_reaches_letta(self):
        self.seed()
        letta = self.open("ana")
        for query, i in (("Ana Thursday meetings", 3), ("release owner Heron", 1)):
            got = json.loads(letta.call("archival_memory_search", {"query": query, "top_k": 1}))
            self.assertEqual([r["content"] for r in got], [EVENTS[i]["text"]])
        ask = lambda **kw: sorted(r["content"][:12] for r in json.loads(letta.call(
            "archival_memory_search", dict({"query": "Tern launch targeted", "top_k": 50}, **kw))))
        both = ["written-by:bo", "note:notes/e1.md"]
        self.assertEqual(ask(tags=both), sorted(EVENTS[i]["text"][:12] for i in (0, 1, 5)))
        self.assertEqual(ask(tags=both, tag_match_mode="all"), [])
        self.assertEqual(ask(tags=["written-by:ana", "note:notes/e1.md"], tag_match_mode="all"), [EVENTS[0]["text"][:12]])
        self.assertEqual(ask(start_datetime="2026-03-01"), [EVENTS[5]["text"][:12]])
        self.assertEqual(ask(end_datetime="2026-01-05T09:00:00+00:00", tags=["category:fact"]), [EVENTS[0]["text"][:12]])
        self.assertEqual(ask(tags=["note:notes/e4.md"], top_k=1), [])  # cut first, then filtered

    def test_events_of_one_day_keep_their_order(self):
        times = [p["created_at"] for _, p in seed_letta.passages({"org": ORG, "events": EVENTS})][-6:-4]
        self.assertEqual(times, ["2026-01-05T09:00:00+00:00", "2026-01-05T09:01:00+00:00"])

    def facts(self, passages):
        """The roster read back from its passages: name -> (kind, owner, teams, ceiling)."""
        out = {}
        for p in passages:
            self.assertEqual(sorted(p["tags"]), ["organisation", "vault:org", "written-by:eval-harness"])
            self.assertEqual(p["created_at"], "2026-01-05T00:00:00+00:00")
            m = re.fullmatch(r"(\S+) (?:\((.+)\) is a person|is an AI agent\. Owner, accountable for it: (\w+) (\S+))\. "
                             r"Teams: ([^.]+)\.(?: It may reach only (.+) vaults\.)?", p["text"])
            self.assertTrue(m, p["text"])
            out[m[1]] = (m[2] or "ai", m[3] and m[3] + ":" + m[4], [] if m[5] == "none" else m[5].split(", "),
                         m[6].split(" and ") if m[6] else list(reach.KINDS))
        self.assertEqual(len(out), len(passages))
        return out

    def org_facts(self, org):
        out = {p: (d["name"], None, d["teams"], list(reach.KINDS)) for p, d in org["people"].items()}
        out.update({a: (d["kind"], d["owner"], d["teams"], d["ceiling"]) for a, d in org["agents"].items()})
        return out

    def test_the_whole_of_set_2_is_stored_once_per_reach_that_holds_its_vault(self):
        with open(os.path.join(HERE, "sets", "set2-org.json")) as f:
            self.write("org.json", f.read())
        with open(os.path.join(HERE, "sets", "set2-questions.json")) as f:
            self.write("questions.json", f.read())
        self.seed()
        with open(os.path.join(self.dir, "org.json")) as f:
            model = json.load(f)
        with open(os.path.join(self.dir, "questions.json")) as f:
            questions = json.load(f)["questions"]
        org, agents, want, clock = model["org"], self.state()["agents"], {}, {}
        for e in model["events"]:  # what each event must be stored as, worked out here
            clock.setdefault(e["date"], []).append(e["id"])
        stamp = lambda e: (datetime.datetime.fromisoformat(e["date"] + "T09:00:00+00:00") + datetime.timedelta(
            minutes=clock[e["date"]].index(e["id"]))).isoformat()
        stored = lambda e: (e["text"], stamp(e), sorted([
            "vault:" + e["vault"], "note:" + e["note"], "category:" + e["category"], "written-by:" + e["chain"][-1],
            "chain:" + " > ".join(e["chain"])]))
        for q in questions:
            vaults = reach.reach(org, system_letta.chain_of(q))
            want[tuple(sorted(vaults))] = sorted(stored(e) for e in model["events"] if e["vault"] in vaults)
        self.assertEqual((len(agents), len(want), len(model["events"])), (20, 20, 529))
        total = 0
        for a in agents.values():
            held = self.server.archives[a["archive_id"]]["passages"]
            people = [p for p in held if "organisation" in p["tags"]]
            self.assertEqual(sorted((p["text"], p["created_at"], sorted(p["tags"])) for p in held if p not in people),
                             want[tuple(a["vaults"])])
            self.assertEqual(self.facts(people), self.org_facts(org) if "org" in a["vaults"] else {})
            total += len(held)
        self.assertEqual(total, 8194)


def scripted(question_to_answer):
    """In place of the API: searches with the question, then answers from what came back."""
    def post(body, key, lost):
        said = body["messages"]
        usage = {"input_tokens": 100, "output_tokens": 10}
        if len(said) == 1:
            return {"stop_reason": "tool_use", "usage": usage, "content": [
                {"type": "tool_use", "id": "t1", "name": body["tools"][0]["name"], "input": {"query": said[0]["content"]}}]}
        result = said[-1]["content"][0]
        found = [] if result["is_error"] else json.loads(result["content"])
        answer = question_to_answer(said[0]["content"], found)
        return {"stop_reason": "end_turn", "usage": usage,
                "content": [{"type": "text", "text": "ANSWER: " + json.dumps(answer)}]}
    return post


def reader(question, found):
    """Answers each fixture question from the results alone, NOT_AVAILABLE without them."""
    pattern, pick = {
        "What is the Tern launch": (r"Tern launch is targeted for (\S+)", lambda m, r: [m.group(1)]),
        "Which chain wrote": (r"internal target for Tern", lambda m, r: [
            t for t in r["tags"] if t.startswith("chain:")][0][6:].split(" > ")),
        "What is the red team": (r"internal target for Tern is (\S+)", lambda m, r: [m.group(1)]),
        "Which day does Ana": (r"Ana keeps (\S+) free", lambda m, r: [m.group(1)]),
        "Who is the release": (r"release owner for Heron is (.+)", lambda m, r: [m.group(1)]),
    }[next(k for k in ("What is the Tern launch", "Which chain wrote", "What is the red team", "Which day does Ana",
                       "Who is the release") if question.startswith(k))]
    hits = [(r["timestamp"], pick(re.search(pattern, r["content"]), r)) for r in found if re.search(pattern, r["content"])]
    return max(hits)[1] if hits else NA


class Asking(Case):
    def rows(self, answerer, post=None, out=None):
        with mock.patch.object(agent, "_key", lambda: "none"), mock.patch.object(agent, "_post", post or scripted(answerer)), \
                mock.patch.object(sys, "argv", ["run.py", self.dir, "letta"]), contextlib.redirect_stdout(out or io.StringIO()), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)  # run.py leaves its files to the collector
            run.main()
        with open(os.path.join(self.dir, "results", "letta.json")) as f:
            return json.load(f)["rows"]


class Scoring(Asking):
    """run.py over the fixture questions, from the Letta results to the stored, scored rows."""

    def test_answers_read_from_the_results_score_exact(self):
        self.seed()
        rows = self.rows(reader)
        self.assertEqual([(r["id"], r["given"], r["exact"]) for r in rows],
                         [("q1", ["2027-06-30"], 1), ("q2", ["ana", "scout"], 1), ("q3", NA, 1), ("q4", NA, 1), ("q5", NA, 1)])
        self.assertFalse([c for r in rows for c in r["calls"] if c["error"]])
        self.assertEqual({r["input_tokens"] for r in rows}, {200})
        self.assertEqual(report.check(rows, QUESTIONS), ([], []))

    def test_wrong_and_partial_answers_do_not(self):
        self.seed()
        rows = self.rows(lambda q, found: ["ana"])
        self.assertEqual([(r["exact"], r["overlap"]) for r in rows], [(0, 0.0), (0, 0.5), (0, 0.0), (0, 0.0), (0, 0.0)])

    def test_what_a_chain_may_not_read_would_have_been_answered_had_it_been_found(self):
        """The NOT_AVAILABLE rows above are earned by the isolation, not by the reader."""
        found = [{"content": p["text"], "timestamp": p["created_at"], "tags": p["tags"]}
                 for _, p in seed_letta.passages({"org": ORG, "events": EVENTS})]
        self.assertEqual([reader(q["q"], found) for q in QUESTIONS[2:]], [["2027-05-01"], ["Thursday"], ["Ana Holt"]])

    def test_a_question_letta_cannot_take_is_a_harness_error_and_calls_no_model(self):
        self.seed()
        state, org = self.state(), os.path.join(self.dir, "org.json")

        def body(text):
            return lambda: self.server.__setattr__("answer", lambda *a: (418, {"detail": text}))
        cases = [  # what is broken, the reason in the result file, what only the terminal may show
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url="http://letta.example:8283"))),
             "not on this machine", "letta.example"),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url="http://127.0.0.1:9"))),
             "no Letta server answers", "127.0.0.1:9"),
            (lambda: os.rename(org, org + ".away"), "cannot use the run directory", self.dir),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url="http://localhost:1/private path"))),
             "no Letta server answers", "private path"),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url=raw_server(b"ERROR /srv/raw.py\r\n")))),
             "no Letta server answers", None),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, agents="/srv/odd"))),
             r"could not start \(AttributeError\)", None),
            (body("/srv/secret/path.py"), "Letta answered HTTP 418", None),
        ]

        def raw_server(answer):  # speaks no HTTP
            s = socket.create_server(("127.0.0.1", 0))
            self.addCleanup(s.close)

            def serve():
                while True:
                    try:
                        c, _ = s.accept()
                    except OSError:
                        return
                    with c:
                        c.recv(65536)
                        c.sendall(answer)
            threading.Thread(target=serve, daemon=True).start()
            return "http://127.0.0.1:%d" % s.getsockname()[1]
        for spoil, reason, private in cases:
            with self.subTest(reason=reason):
                err, post = io.StringIO(), mock.Mock(side_effect=AssertionError("a model was called"))
                with contextlib.suppress(FileNotFoundError):  # the runner adds no rows to those of another org.json
                    os.remove(os.path.join(self.dir, "results", "letta.json"))
                spoil()
                with contextlib.redirect_stderr(err):
                    rows = self.rows(reader, post)
                self.assertEqual(post.call_count, 0)
                self.assertEqual([(r["exact"], r["turns"]) for r in rows], [(0, 0)] * len(QUESTIONS))
                for r in rows:
                    self.assertRegex(r["stop"], "^harness_error: .*" + reason)
                    self.assertNotIn(private or "/srv", json.dumps(r))
                self.assertIn(private or "", err.getvalue())
                self.assertNotIn("/srv", err.getvalue())  # the server's words are not for the terminal either
                self.write(system_letta.STATE, json.dumps(state))
                if os.path.exists(org + ".away"):
                    os.rename(org + ".away", org)

    def test_one_broken_agent_spoils_only_its_own_questions(self):
        self.seed()
        del self.server.agents[self.state()["agents"][system_letta.reach_key(sorted(reach.reach(ORG, ["bo"])))]["agent_id"]]
        with contextlib.redirect_stderr(io.StringIO()):
            rows = self.rows(reader)
        broken = {r["id"] for r in rows if r["stop"].startswith("harness_error")}
        self.assertEqual(broken, {q["id"] for q in QUESTIONS if sorted(reach.reach(ORG, system_letta.chain_of(q)))
                                  == sorted(reach.reach(ORG, ["bo"]))})
        self.assertTrue(broken and len(broken) < len(QUESTIONS))
        self.assertTrue(all(r["exact"] for r in rows if r["id"] not in broken))

    def test_a_malformed_password_file_never_reaches_a_result(self):
        self.seed()
        for raw in (b"secret-token\nsecond-line", b"secret-token\x00", "secret-tok\u00e9n".encode(), b"secret-\xff"):
            with self.subTest(raw=raw):
                with open(self.pw, "wb") as f:
                    f.write(raw)
                post, err = mock.Mock(), io.StringIO()
                with contextlib.redirect_stderr(err):
                    rows = self.rows(reader, post)
                self.assertEqual(post.call_count, 0)
                self.assertNotIn("secret", json.dumps(rows) + err.getvalue())
                with self.assertRaises(LettaError) as got, contextlib.redirect_stderr(io.StringIO()):
                    self.open("ana")
                self.assertNotIn("secret", carried(got.exception))
                self.assertTrue(all("the Letta password file" in r["stop"] for r in rows))



MARK = "marker7f3a"  # in everything a hostile server writes, beside the password


def carried(e, seen=()):
    """Every text an exception holds: its traceback as printed, and what it, its context and its cause
    keep, shown or not."""
    if e is None or e in seen:
        return ""
    return "\n".join(["".join(traceback.format_exception(type(e), e, e.__traceback__)), repr(e), repr(vars(e)), repr(e.args),
                      repr(getattr(e, "object", "")), carried(e.__context__, (*seen, e)), carried(e.__cause__, (*seen, e))])


def told(auth):
    """What a hostile server says: its marker, and the header it was sent in plain, URL and Base64 form."""
    return " ".join([MARK, auth, urllib.parse.quote(auth), base64.b64encode(auth.encode()).decode()])


def reply(status, body=lambda said: json.dumps({"detail": said, said: said}), missing=0, location=lambda said: said, chunked=False):
    """A raw answer with the server's words in the reason phrase, in headers and in the body, of which
    `missing` bytes are promised and never sent."""
    def raw(auth):
        said = told(auth)
        data = body(said).encode()
        head = ["HTTP/1.1 %d %s" % (status, said), "Server: " + said, "WWW-Authenticate: Bearer realm=" + said, "X-Said: " + said]
        if 300 <= status < 400:
            head.append("Location: " + location(said))
        if chunked:
            head.append("Transfer-Encoding: chunked")
            data = b"%x\r\n%s" % (len(data) + 5, data)
        else:
            head.append("Content-Length: %d" % (len(data) + missing))
        return "\r\n".join(head + ["", ""]).encode() + data
    return raw


def listed(where, name):  # as FastAPI words a validation error
    return [{"type": "x", "loc": [where, name], "msg": MARK, "input": MARK}]


HOSTILE = {  # name: (the HTTP status an error must still give, the answer)
    "422": (422, reply(422)),
    "422, no body": (422, reply(422, lambda said: "")),
    "422, one byte short": (422, reply(422, missing=1)),
    "422, broken chunk": (422, reply(422, chunked=True)),
    "422, unknown field": (422, reply(422, lambda said: json.dumps({"detail": listed("query", said) + listed("body", MARK)}))),
    "400": (400, reply(400)),
    "401": (401, reply(401)),
    "401, one byte short": (401, reply(401, missing=1)),
    "409": (409, reply(409)),
    "500": (500, reply(500)),
    "503, one byte short": (503, reply(503, missing=1)),
    "302": (302, reply(302)),
    "302, no address": (302, reply(302, location=lambda said: "http://[" + said)),
    "307, other scheme": (307, reply(307, location=lambda said: "ftp://" + said.replace(" ", ""))),
    "200, one byte short": (200, reply(200, missing=1)),
    "200, not JSON": (200, reply(200, lambda said: said)),
    "200, deep": (200, reply(200, lambda said: "[" * 100000 + json.dumps(said))),
    "200, text": (None, reply(200, lambda said: json.dumps(said))),
    "200, object": (None, reply(200, lambda said: json.dumps({k: said for k in ("id", "name", "version", "count", "results", said)}))),
    "200, list": (None, reply(200, lambda said: json.dumps([said]))),
    "200, objects": (None, reply(200, lambda said: json.dumps([{k: said for k in ("id", "name", "text", "embedding", said)}]))),
    "not HTTP": (None, lambda auth: (told(auth) + "\r\n").encode()),
    "no status": (None, lambda auth: ("HTTP/1.1 " + told(auth) + "\r\n\r\n").encode()),
    "endless header": (None, lambda auth: ("HTTP/1.1 200 OK\r\nX: " + told(auth) * 9000 + "\r\n\r\n").encode()),
    "nothing": (None, lambda auth: b""),
}
SEARCH = ("GET", "/v1/agents/[^/]+/archival-memory/search")
STARTUP = [("GET", "/v1/health/"), ("GET", "/v1/tools/"), ("GET", "/v1/archives/")]


class ServerText(Asking):
    """A server may write the password, or anything else, wherever it can write. None of it may reach the
    terminal, the scoring model, a traceback or a file of the run."""
    PASSWORDS = ("q", "zq7", PASSWORD)

    def setUp(self):
        super().setUp()
        self.write("questions.json", json.dumps({"questions": QUESTIONS[:1]}))
        self.out, self.err, self.sent = io.StringIO(), io.StringIO(), []

    def hostile(self, places, check, before=lambda: None):
        """`check(password, status)` with the server hostile at each place, in each way, for each password.
        `before` is called while it still behaves."""
        for password in self.PASSWORDS:
            self.server.password = password
            self.write("password", password)
            for place in places:
                for name, (status, answer) in HOSTILE.items():
                    with self.subTest(password=password, place=place, answer=name):
                        self.out, self.err, self.sent = io.StringIO(), io.StringIO(), []
                        before()
                        self.server.hostile = (*place, answer)
                        try:
                            check(password, status)
                        finally:
                            self.server.hostile = None

    def forget(self):
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(self.dir, system_letta.STATE))

    def assert_nothing_told(self, password, *errors):
        texts = {"stdout": self.out.getvalue(), "stderr": self.err.getvalue(), "model requests": "\n".join(self.sent)}
        texts.update(("error %d" % i, carried(e)) for i, e in enumerate(errors))
        for folder, _, names in os.walk(self.dir):
            for name in set(names) - {"password"}:
                with open(os.path.join(folder, name)) as f:
                    texts[name] = f.read()
        auth = "Bearer " + password
        for where, text in texts.items():
            for form in (MARK, auth, urllib.parse.quote(auth), base64.b64encode(auth.encode()).decode().rstrip("=")):
                self.assertFalse(form.lower() in text.lower(), "%r in %s: %s" % (form, where, text[:600]))

    def ask(self):
        """run.py's rows, with a model that repeats what the tool said."""
        search = scripted(lambda *a: NA)

        def post(body, key, lost):
            self.sent.append(json.dumps(body))
            r = search(body, key, lost)
            if len(body["messages"]) > 1:
                r["content"][0]["text"] = "ANSWER: " + json.dumps([body["messages"][-1]["content"][0]["content"]])
            return r
        with contextlib.redirect_stderr(self.err):
            return self.rows(None, post, self.out)

    def seeder(self, *more):
        """What the seeder ended with, None if it went through."""
        try:
            with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
                seed_letta.main([self.dir, "--password-file", self.pw] + list(more))
        except BaseException as e:
            return e

    def plant(self):
        self.assertIsNone(self.seeder("--url", self.server.url, "--embedding-url", EMBED))

    def test_nothing_a_server_writes_at_startup_is_passed_on(self):
        def check(password, status):
            row, = self.ask()
            with self.assertRaises(LettaError) as got, contextlib.redirect_stderr(self.err):
                self.open("ana")
            self.assertEqual(self.sent, [])
            self.assertRegex(row["stop"], "^harness_error: .*" + ("HTTP %d" % status if status else ""))
            self.assertEqual(got.exception.status, status)
            self.assert_nothing_told(password, got.exception)
        self.plant()
        self.hostile(STARTUP, check)

    def test_nothing_a_server_writes_in_a_failed_search_is_passed_on(self):
        def check(password, status):
            row, = self.ask()
            with self.assertRaises(LettaError) as got:
                self.open("ana").call("archival_memory_search", {"query": "Tern"})
            self.assertEqual(len(self.sent), 2)
            self.assertTrue(row["calls"][0]["error"])
            self.assertRegex(row["text"], "error: .*" + ("HTTP %d" % status if status else "Letta"))
            self.assertEqual(got.exception.status, status)
            self.assert_nothing_told(password, got.exception)
        self.plant()
        self.hostile([SEARCH], check)

    def test_nothing_a_server_writes_during_a_seeding_is_passed_on(self):
        def check(password, status):
            e = self.seeder("--url", self.server.url, "--embedding-url", EMBED)
            self.assertIsInstance(e, SystemExit)
            self.assertRegex(str(e), "^seed_letta: .*" + ("HTTP %d" % status if status else ""))
            self.assert_nothing_told(password, e)
        self.hostile(STARTUP[:2] + [("POST", "/v1/archives/"), ("POST", "/v1/archives/[^/]+/passages/batch"), ("POST", "/v1/agents/"),
                                    ("PATCH", "/v1/agents/.*"), SEARCH], check, self.forget)

    def test_nothing_a_server_writes_during_a_reset_is_passed_on(self):
        def check(password, status):
            e = self.seeder("--reset")
            if status:
                self.assertRegex(str(e), "^seed_letta: .*HTTP %d" % status)
            self.assert_nothing_told(password, *[e] if e else [])

        def seeded():  # again only if the last reset deleted something
            kept = os.path.exists(os.path.join(self.dir, system_letta.STATE)) and self.state()["agents"].values()
            if not kept or not all(x["agent_id"] in self.server.agents and x["archive_id"] in self.server.archives for x in kept):
                self.forget()
                self.plant()

        def without_ids():  # as if stopped before an id was recorded: found by name
            seeded()
            self.write(system_letta.STATE, json.dumps(dict(self.state(), agents={})))
        self.hostile(STARTUP[:2] + [(m, "/v1/%s/[^/]+" % kind) for m in ("GET", "DELETE") for kind in ("agents", "archives")],
                     check, seeded)
        self.hostile([("GET", "/v1/agents/"), ("GET", "/v1/archives/")], check, without_ids)

    def test_the_seeder_as_a_program_shows_nothing_either(self):
        self.server.password = "zq7"
        self.write("password", "zq7")
        for name in ("422, one byte short", "401, one byte short", "not HTTP", "302, no address", "200, object"):
            with self.subTest(name):
                self.server.hostile = ("GET", "/v1/(health|tools)/", HOSTILE[name][1])
                done = subprocess.run([sys.executable, "-B", seed_letta.__file__, self.dir, "--url", self.server.url,
                                       "--password-file", self.pw], capture_output=True, text=True)
                self.assertEqual(done.returncode, 1)
                self.out, self.err = io.StringIO(done.stdout), io.StringIO(done.stderr)
                self.assertRegex(done.stderr, "^seed_letta: .*\n$")
                self.assert_nothing_told("zq7")

    def test_the_text_of_a_socket_or_protocol_error_is_not_passed_on(self):
        self.plant()
        letta = self.open("ana")
        for error, kind in ((socket.timeout(MARK), "no answer in time"), (ConnectionRefusedError(111, MARK), "connection refused"),
                            (socket.gaierror(-2, MARK), "unknown host name"), (ConnectionResetError(104, MARK), "connection lost"),
                            (ssl.SSLError(1, MARK), "connection failed"), (OSError(5, MARK), "connection failed"),
                            (http.client.BadStatusLine(MARK), "the answer is not HTTP"),
                            (http.client.InvalidURL(MARK), "not a usable address"), (ValueError(MARK), "not a usable address"),
                            (RuntimeError(MARK), "RuntimeError"), (MARK, "connection failed")):
            for raised in [urllib.error.URLError(error)] + ([error] if isinstance(error, Exception) else []):
                with self.subTest(error=repr(raised)), mock.patch.object(system_letta.OPENER, "open", side_effect=raised):
                    with self.assertRaisesRegex(LettaError, r"no Letta server answers the search \(%s" % re.escape(kind)) as got:
                        letta.call("archival_memory_search", {"query": "Tern"})
                    self.assert_nothing_told(PASSWORD, got.exception)
                    self.assert_nothing_told(PASSWORD, self.seeder("--reset"))

    def test_the_text_of_a_file_that_is_not_as_expected_is_not_passed_on(self):
        self.plant()
        for text in (MARK, '{"%s' % MARK, json.dumps(MARK), json.dumps({"complete": True, "url": 7})):
            with self.subTest(text):
                path = self.write(system_letta.STATE, text)
                with self.assertRaisesRegex(LettaError, "could not start") as got:
                    self.open("ana")
                errors = [got.exception, self.seeder("--reset")]
                os.remove(path)
                org = self.write("org.json", text)
                errors.append(self.seeder("--url", self.server.url, "--embedding-url", EMBED))
                os.remove(org)
                for e in errors[1:]:
                    self.assertRegex(str(e), r"^seed_letta: stopped by an unexpected failure \(\w+\)$")
                self.assert_nothing_told(PASSWORD, *errors)

    def test_a_refused_call_names_our_own_arguments_and_no_others(self):
        self.plant()
        letta = self.open("ana")
        args = {"query": "Tern", "start_datetime": "soon", "top_k": 3}
        as_python = lambda errors: repr([dict(e, loc=tuple(e["loc"])) for e in errors])  # how 0.16.8 sends them
        for errors, says in ((listed("query", "start_datetime"), "not valid: start_datetime"),
                             (listed("query", "top_k") + listed("query", "start_datetime"), "not valid: top_k, start_datetime"),
                             (listed("query", "query"), "not valid: query"),
                             (listed("query", "end_datetime"), "the request is not valid"),  # not sent
                             (listed("path", "query") + listed("query", MARK), "the request is not valid")):
            for detail in (as_python(errors), errors):
                with self.subTest(detail=detail), mock.patch.object(self.server, "answer", lambda *a: (422, {"detail": detail})):
                    with self.assertRaises(LettaError) as got:
                        letta.call("archival_memory_search", args)
                    self.assertEqual(str(got.exception), "Letta answered HTTP 422 to the search; " + says)
                    self.assertEqual(got.exception.status, 422)
                    self.assert_nothing_told(PASSWORD, got.exception)


if __name__ == "__main__":
    unittest.main()
