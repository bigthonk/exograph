#!/usr/bin/env python3
"""Checks of system_letta.py and seed_letta.py: python3 eval/compare/test_system_letta.py

No model, no Letta and no network beyond this machine's loopback. FakeLetta stands in for the
0.16.8 server: it answers the calls the adapter and the seeder make with the status codes and
the shapes that a real 0.16.8 server gave on 2026-12-24, keeps one archive per agent as the real
database does, and ranks by shared words where Letta ranks by embedding distance. The scoring
tests put a scripted model in place of the API, so they check the path from a Letta result to a
scored row, and say nothing about how well Letta does.
"""
import base64, contextlib, datetime, html, io, json, os, re, socket, subprocess, sys, tempfile, threading, unittest, urllib.parse, warnings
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
        self.echo = None  # (path ending, status line or status, what to make of the Authorization header)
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
            found = list(self.archives[self.agents[m.group(1)]["archive"]]["passages"])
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
    def log_message(self, *a):
        pass

    def handle_any(self):
        url = urllib.parse.urlsplit(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with self.server.lock:
            self.server.seen.append((self.command, url.path))
            if url.path == "/v1/health/":
                status, out = 200, {"version": self.server.version, "status": "ok"}
            elif self.headers.get("Authorization") != "Bearer " + PASSWORD:
                status, out = 401, {"detail": "Unauthorized"}
            else:
                status, out = self.server.answer(self.command, url.path, urllib.parse.parse_qs(url.query),
                                                 json.loads(raw) if raw else None)
            data = b"" if status == 204 else json.dumps(out).encode()
        if self.server.echo and url.path.endswith(self.server.echo[0]):
            status, told = self.server.echo[1], self.server.echo[2](self.headers.get("Authorization", ""))
            if status is None:  # not an HTTP status line
                self.wfile.write(("ERROR bad header " + told + "\r\n").encode())
                self.close_connection = True
                return
            data = json.dumps(told).encode()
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
    def post(body, key):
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


class Scoring(Case):
    """run.py over the fixture questions, from the Letta results to the stored, scored rows."""

    def rows(self, answerer, post=None, out=None):
        with mock.patch.object(agent, "_key", lambda: "none"), mock.patch.object(agent, "_post", post or scripted(answerer)), \
                mock.patch.object(sys, "argv", ["run.py", self.dir, "letta"]), contextlib.redirect_stdout(out or io.StringIO()), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)  # run.py leaves its files to the collector
            run.main()
        with open(os.path.join(self.dir, "results", "letta.json")) as f:
            return json.load(f)["rows"]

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
            (lambda: os.rename(org, org + ".away"), "cannot read the run directory", self.dir),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url="http://localhost:1/private path"))),
             "no Letta server answers", "private path"),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, url=raw_server(b"ERROR /srv/raw.py\r\n")))),
             "no Letta server answers", "/srv/raw.py"),
            (lambda: self.write(system_letta.STATE, json.dumps(dict(state, agents="/srv/odd"))),
             r"could not start \(AttributeError\)", None),
            (body("/srv/secret/path.py"), "Letta answered HTTP 418", "/srv/secret"),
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
                spoil()
                with contextlib.redirect_stderr(err):
                    rows = self.rows(reader, post)
                self.assertEqual(post.call_count, 0)
                self.assertEqual([(r["exact"], r["turns"]) for r in rows], [(0, 0)] * len(QUESTIONS))
                for r in rows:
                    self.assertRegex(r["stop"], "^harness_error: .*" + reason)
                    self.assertNotIn(private or "/srv", json.dumps(r))
                self.assertIn(private or "", err.getvalue())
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

    def test_the_agent_sees_why_its_call_was_refused(self):
        self.seed()
        letta = self.open("ana")
        with mock.patch.object(self.server, "answer", lambda *a: (422, {"detail": "bad start_datetime"})):
            with self.assertRaisesRegex(LettaError, "HTTP 422.*bad start_datetime") as got:
                letta.call("archival_memory_search", {"query": "Tern", "start_datetime": "soon"})
        self.assertEqual(got.exception.status, 422)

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
                self.assertTrue(all("the Letta password file" in r["stop"] for r in rows))

    def everywhere(self, post):
        """All of a run's rows, and every text it left: standard output and error, requests, the file."""
        out, err, sent = io.StringIO(), io.StringIO(), []

        def spy(body, key):
            sent.append(json.dumps(body))
            return post(body, key)
        with contextlib.redirect_stderr(err):
            rows = self.rows(reader, spy, out)
        with open(os.path.join(self.dir, "results", "letta.json")) as f:
            texts = {"stdout": out.getvalue(), "stderr": err.getvalue(), "requests": "\n".join(sent), "file": f.read()}
        return rows, sent, texts

    def assert_no_password(self, texts):
        for where, text in texts.items():
            for form in (PASSWORD, urllib.parse.quote(PASSWORD), base64.b64encode(PASSWORD.encode()).decode().rstrip("=")):
                self.assertNotIn(form.lower(), text.lower(), where)

    def test_a_password_echoed_at_startup_is_shown_nowhere(self):
        self.seed()
        long = lambda sent: {"detail": "x" * (system_letta.DETAIL_LIMIT - 41) + sent}
        cases = [("/health/", None, lambda sent: sent, "bad header"),
                 ("/tools/", 422, lambda sent: {"detail": "invalid header", "headers": sent}, "HTTP 422.*invalid header"),
                 ("/archives/", 422, lambda sent: {"detail": sent.split()[1]}, "HTTP 422.*/v1/archives/"),
                 ("/tools/", 422, long, "HTTP 422.*xxx"),  # the limit falls inside the password
                 ("/health/", 200, lambda sent: {"version": sent}, "not Letta 0.16.8.*reports version")]
        for path, status, told, says in cases:
            with self.subTest(path=path, status=status, says=says):
                self.server.echo = path, status, told
                rows, sent, texts = self.everywhere(lambda body, key: self.fail("a model was called"))
                self.assertEqual(sent, [])
                self.assertTrue(all(r["stop"].startswith("harness_error") for r in rows))
                self.assert_no_password(texts)
                self.assertNotIn(PASSWORD[:4], texts["stderr"])
                self.assertRegex(texts["stderr"], says)

    def test_a_password_echoed_by_a_failed_search_is_shown_nowhere(self):
        self.seed()
        search = scripted(lambda *a: NA)

        def post(body, key):  # a model that repeats what the tool said
            r = search(body, key)
            if len(body["messages"]) > 1:
                r["content"][0]["text"] = "ANSWER: " + json.dumps([body["messages"][-1]["content"][0]["content"]])
            return r
        for told in (lambda sent: {"detail": "bad start_datetime", "headers": sent},
                     lambda sent: {"detail": "bad start_datetime", "headers": urllib.parse.quote(sent)},
                     lambda sent: {"detail": "bad start_datetime", "headers": base64.b64encode(sent.encode()).decode()}):
            self.server.echo = "/archival-memory/search", 422, told
            rows, sent, texts = self.everywhere(post)
            self.assertEqual(len(sent), 2 * len(QUESTIONS))
            self.assert_no_password(texts)
            for r in rows:
                self.assertRegex(r["text"], "HTTP 422.*bad start_datetime.*" + re.escape(system_letta.REMOVED))
                self.assertTrue(r["calls"][0]["error"])
            with self.assertRaises(LettaError) as got:
                self.open("ana").call("archival_memory_search", {"query": "Tern"})
            self.assertEqual(got.exception.status, 422)

    def test_the_seeder_does_not_show_an_echoed_password(self):
        self.server.echo = "/tools/", 422, lambda sent: {"detail": "invalid header " + sent}
        with self.assertRaisesRegex(SystemExit, "HTTP 422.*invalid header") as got:
            self.seed()
        self.assertNotIn(PASSWORD, str(got.exception))

    def test_every_spelling_of_the_password_is_removed(self):
        password = 'Zq "7&<\\/%+\'~k'
        with open(self.pw, "w") as f:
            f.write(password)
        with mock.patch.object(system_letta, "_secrets", set()):
            for _ in range(2):  # run.py makes one for each question
                system_letta.Client("http://127.0.0.1:9", self.pw)
            self.assertEqual(len(system_letta._secrets), 1)
            b64 = lambda text: base64.b64encode(text.encode()).decode()
            as_json = lambda text: json.dumps(text)[1:-1]
            spellings = {
                "plain": password, "upper case": password.upper(), "json": as_json(password),
                "json in json": as_json(as_json(password)), "json, slashes too": as_json(password).replace("/", "\\/"),
                "all \\u": "".join("\\u%04X" % ord(c) for c in password), "all \\x": "".join("\\x%02x" % ord(c) for c in password),
                "url": urllib.parse.quote(password, safe=""), "form": urllib.parse.quote_plus(password),
                "url twice": urllib.parse.quote(urllib.parse.quote(password, safe=""), safe=""),
                "all %": "".join("%%%02x" % ord(c) for c in password), "html": html.escape(password),
                "html, named": html.escape(password).replace("&#x27;", "&apos;"),
                "html twice": html.escape(html.escape(password)), "all &#": "".join("&#%d;" % ord(c) for c in password),
                "python": repr(password)[1:-1], "hex": password.encode().hex(),
            }
            for name, text in spellings.items():
                with self.subTest(name):
                    e = LettaError("said (%s)" % text, "it was <%s>, sorry" % text, 422)
                    self.assertEqual((e.full(), e.status), ("said ({0}): it was <{0}>, sorry".format(system_letta.REMOVED), 422))
            for before in ("", "a", "ab", "Bearer ", "user:"):
                for code in (b64(before + password + "!!"), base64.urlsafe_b64encode((before + password).encode()).decode()):
                    with self.subTest(before=before, code=code):
                        left = str(LettaError(code))
                        self.assertIn(system_letta.REMOVED, left)
                        self.assertLess(len(left) - len(system_letta.REMOVED), len(b64(before)) + 8)
            self.assertEqual(str(LettaError("nothing of the kind")), "nothing of the kind")


if __name__ == "__main__":
    unittest.main()
