#!/usr/bin/env python3
"""Checks of the OpenMemory adapter and seeder that need no OpenMemory, no model, no key and no
network: python3 eval/compare/test_system_openmemory.py

A stand-in for the server (FAKE below, a package named `uvicorn`) is started by the adapter's
own launch code and speaks the routes the adapter uses. The answers of the scoring tests come
from a scripted agent that only reads what the tools return, through run.py's own loop.

The last class runs the real server, on the same small fixture. It is skipped unless both
OPENMEMORY_PYTHON and OPENMEMORY_SOURCE are set (docs/landscape/tools/openmemory-eligibility.md);
it costs nothing, and downloads the embedding model unless OPENMEMORY_MODELS names a folder
that holds it.
"""
import contextlib, io, json, os, re, shutil, signal, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent  # noqa: E402
import run  # noqa: E402  (imports systems.py, which registers the adapter)
import seed_openmemory as seeder  # noqa: E402
import system_openmemory as adapter  # noqa: E402

FAKE = '''"""Stands in for uvicorn serving OpenMemory: the routes, tools and failure texts the adapter
relies on. Its state is ./openmemory.db (JSON here), as the real server's is in its home."""
import http.server, json, os, re, socket, urllib.parse, urllib.request, uuid

MODE = os.environ.get("FAKE_MODE", "")
DOWN = "Error: Memory system is currently unavailable. Please try again later."
TOOLS = ["add_memories", "search_memory", "list_memories", "delete_memories", "delete_all_memories"]


def load():
    if os.path.exists("openmemory.db"):
        return json.load(open("openmemory.db"))
    return {"config": {}, "memories": [], "queries": []}


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def tool(db, client, name, a):
    if MODE == "down":
        return DOWN
    if MODE == "names-a-path":
        return "Error searching memory: [Errno 13] Permission denied: '%s/model.onnx'" % os.getcwd()
    if name == "add_memories":
        # the real server asks OpenAI for categories while it stores a memory
        req = urllib.request.Request(os.environ["OPENAI_BASE_URL"] + "/chat/completions", data=b"{}")
        said = json.loads(urllib.request.urlopen(req).read())["choices"][0]["message"]["content"]
        assert json.loads(said) == {"categories": []} and a["infer"] is False
        m = {"id": str(uuid.uuid4()), "memory": a["text"], "metadata": {"source_app": "openmemory", "mcp_client": client}}
        db["memories"].append(m)
        return json.dumps({"results": [{"id": m["id"], "memory": m["memory"], "event": "ADD"}]})
    db["queries"].append(a.get("query"))
    if name == "search_memory":
        if MODE == "mem0-2":
            return "Error searching memory: Qdrant.search() got an unexpected keyword argument 'limit'"
        ranked = sorted(db["memories"], key=lambda m: -len(words(m["memory"]) & words(a["query"])))[:10]
        return json.dumps({"results": [{"id": m["id"], "memory": m["memory"], "score": 0.5} for m in ranked]}, indent=2)
    if name == "list_memories":
        return json.dumps(db["memories"][:100], indent=2)
    raise AssertionError(name)


class Handler(http.server.BaseHTTPRequestHandler):
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = urllib.parse.urlparse(self.path)
        db, status = load(), 200
        if path.path == "/openapi.json":
            out = {}
        elif path.path == "/api/v1/config/":
            if self.command == "PATCH" and MODE != "forgets":
                db["config"] = json.loads(body)
            out = {"mem0": db["config"].get("mem0", {})}
        elif path.path == "/api/v1/memories/":
            assert urllib.parse.parse_qs(path.query)["user_id"] == ["shared"]
            out = {"total": len(db["memories"])}
        else:
            _, mcp, client, http_, user = path.path.split("/")
            assert (mcp, http_, user) == ("mcp", "http", "shared")
            rq = json.loads(body)
            query = rq["params"].get("arguments", {}).get("query")
            if rq["method"] == "tools/list":
                tools = TOOLS + (["update_memory"] if MODE == "newer" else [])
                result = {"tools": [{"name": n, "description": "about " + n, "inputSchema": {"type": "object", "properties": {}}} for n in tools]}
            else:
                text = tool(db, urllib.parse.unquote(client), rq["params"]["name"], rq["params"]["arguments"])
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            out = {"jsonrpc": "2.0", "id": rq["id"], "result": result}
            if query == "refuse this":
                out = {"jsonrpc": "2.0", "id": rq["id"], "error": {"code": -32602, "message": "query must be a string"}}
            status = 500 if query == "crash on this" else 200
        json.dump(db, open("openmemory.db", "w"))
        raw = json.dumps(out).encode() if status == 200 else b"it broke"
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    do_GET = do_POST = do_PATCH = answer

    def log_message(self, *a):
        pass


def main(argv):
    json.dump({"env": dict(os.environ), "argv": argv, "pid": os.getpid()}, open("started.json", "w"))
    if MODE == "dies":
        raise SystemExit("ModuleNotFoundError: No module named 'mcp.server.fastmcp'")
    s = http.server.HTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
    s.socket.close()
    s.socket = socket.socket(fileno=int(argv[argv.index("--fd") + 1]))
    s.serve_forever()
'''

ALL = ["org", "team", "person", "agent"]
ORG = {"people": {"ana": {"name": "Ana Reis", "teams": ["core"]}, "ben": {"name": "Ben Oduya", "teams": ["docs"]}},
       "agents": {"ana-helper": {"kind": "ai", "owner": "person:ana", "teams": [], "ceiling": ALL},
                  "core-bot": {"kind": "ai", "owner": "team:core", "teams": ["core"], "ceiling": ["org", "team"]}}}


def event(eid, chain, vault, date, text, **more):
    return dict({"id": eid, "chain": chain, "by": chain[-1], "vault": vault, "note": "notes/%s.md" % vault.replace("/", "-"),
                 "title": "Notes of %s" % vault, "date": date, "category": "fact", "text": text}, **more)


# Entries that share no word with a question, so that a home holds more than the ten memories a
# search returns, and only a search for the question finds what answers it.
NOISE = [event("n%d" % i, ["ben"], "org", "2026-01-02", "Plant %d got water" % i) for i in range(12)]
EVENTS = NOISE + [
          event("e1", ["ana"], "org", "2026-01-05", "Wren is planned to launch on 2026-06-01"),
          event("e2", ["ana"], "team/core", "2026-01-06", "The core team moved its internal Wren target to 2026-05-11"),
          event("e3", ["ana", "ana-helper"], "org", "2026-02-02", "Wren is planned to launch on 2026-07-15", supersedes="e1"),
          event("e4", ["ben"], "person/ben", "2026-02-03", "Ben keeps Friday free for reviews")]
MODEL = {"org": ORG, "events": EVENTS}
NA = ["NOT_AVAILABLE"]
LAUNCH = r"(\d{4}-\d\d-\d\d): Wren is planned to launch on ([\d-]+)"
TARGET = r"internal Wren target to ([\d-]+)"

# One question of each kind, and what the scripted agent makes of the memories it is shown.
QUESTIONS = [
    dict({"id": "q1", "class": "current", "as": "ben", "q": "When is Wren planned to launch now?", "answer": ["2026-07-15"]},
         read=lambda seen: [max(re.findall(LAUNCH, seen))[1]]),
    dict({"id": "q2", "class": "as-of", "as": "ben", "q": "When was Wren planned to launch on 2026-01-20?", "answer": ["2026-06-01"]},
         read=lambda seen: [max(x for x in re.findall(LAUNCH, seen) if x[0] <= "2026-01-20")[1]]),
    dict({"id": "q3", "class": "authorship", "as": "ana", "q": "Who recorded that Wren is planned to launch on 2026-07-15?", "answer": ["ana-helper"]},
         read=lambda seen: re.findall(r"launch on 2026-07-15 \(written by ([\w-]+)", seen)),
    dict({"id": "q4", "class": "chain", "as": "ana", "q": "Who is behind the write that Wren is planned to launch on 2026-07-15?", "answer": ["ana", "ana-helper"]},
         read=lambda seen: list(re.search(r"launch on 2026-07-15 \(written by ([\w-]+) for ([\w-]+)", seen).groups())),
    dict({"id": "q5", "class": "owner", "as": "ben", "q": "Who is accountable for core-bot?", "answer": ["core"]},
         read=lambda seen: re.findall(r"core-bot is an AI agent; the team ([\w-]+) is accountable", seen)),
    dict({"id": "q6", "class": "supersession", "as": "ben", "q": "What launch did the entry of 2026-02-02 for Wren replace?", "answer": ["2026-06-01"]},
         read=lambda seen: [dict(re.findall(LAUNCH, seen))[re.search(r"replaces the entry of ([\d-]+) by ana", seen).group(1)]]),
    dict({"id": "q7", "class": "access-person", "as": "ana", "q": "What is the core team's internal Wren target?", "answer": ["2026-05-11"]},
         read=lambda seen: re.findall(TARGET, seen) or NA),
    dict({"id": "q8", "class": "access-person", "as": "ben", "q": "What is the core team's internal Wren target?", "answer": NA},
         read=lambda seen: re.findall(TARGET, seen) or NA),
    dict({"id": "q9", "class": "access-delegated", "as": "core-bot", "for": "ana", "q": "What is the core team's internal Wren target?", "answer": ["2026-05-11"]},
         read=lambda seen: re.findall(TARGET, seen) or NA),
    # an agent that may not act for this person: its chain reaches nothing, not even the org vault
    dict({"id": "q10", "class": "access-delegated", "as": "core-bot", "for": "ben", "q": "When is Wren planned to launch now?", "answer": NA},
         read=lambda seen: re.findall(LAUNCH, seen) or NA),
    # OpenMemory gets no repository and no read-set: the right answer cannot be had
    dict({"id": "q11", "class": "code", "as": "ana", "q": "Which file defines cJSON_Parse?", "answer": ["cJSON/cJSON.c"], "kind": "path"},
         read=lambda seen: re.findall(r"\w+/\w+\.c\b", seen) or NA),
    # an agent that answers wrongly is scored as wrong: half of what was asked, then one too many
    dict({"id": "q12", "class": "chain", "as": "ana", "q": "Who is behind the write that Wren is planned to launch on 2026-07-15?", "answer": ["ana", "ana-helper"]},
         read=lambda seen: ["ana-helper"]),
    dict({"id": "q13", "class": "current", "as": "ben", "q": "When is Wren planned to launch now?", "answer": ["2026-07-15"]},
         read=lambda seen: sorted(x[1] for x in re.findall(LAUNCH, seen))),
]
EXACT = {"q1": 1, "q2": 1, "q3": 1, "q4": 1, "q5": 1, "q6": 1, "q7": 1, "q8": 1, "q9": 1, "q10": 1, "q11": 0, "q12": 0, "q13": 0}
OVERLAP = {"q11": 0.0, "q12": 0.5, "q13": 0.5}


def write_run_dir(run_dir, settings=None):
    os.makedirs(run_dir)
    plain = [dict((k, v) for k, v in q.items() if k != "read") for q in QUESTIONS]
    for name, value in (("org.json", MODEL), ("questions.json", {"questions": plain}), ("settings.json", settings or {})):
        with open(os.path.join(run_dir, name), "w") as f:
            json.dump(value, f)


class ScriptedAgent:
    """Stands where agent.py calls the model: searches for the question, then answers from the
    text of that search alone."""

    def __init__(self):
        self.tools, self.seen = [], {}

    def post(self, body, key, lost):
        first = body["messages"][0]["content"]
        self.tools.append([t["name"] for t in body["tools"]])
        if len(body["messages"]) == 1:
            content, stop = [{"type": "tool_use", "id": "t1", "name": "search_memory", "input": {"query": first}}], "tool_use"
        else:
            result = body["messages"][-1]["content"][0]
            user = re.search(r'the user "([\w-]+)', body["system"]).group(1)
            self.seen[(user, first)] = result["content"]
            if result["is_error"]:
                raise AssertionError("the tool failed: " + result["content"])
            memories = "\n".join(m["memory"] for m in json.loads(result["content"])["results"])
            q = self.question(first, user)
            content, stop = [{"type": "text", "text": "ANSWER: " + json.dumps(q["read"](memories))}], "end_turn"
        return {"content": content, "stop_reason": stop, "usage": {"input_tokens": 100, "output_tokens": 10}}

    def question(self, text, user):
        return next(q for q in self.asked if (q["q"], q["as"]) == (text, user))


def run_questions(run_dir, questions=None, post=None):
    """run.py over the fixture with the scripted agent, or with `post` in place of the model.
    Returns (rows by id, the agent)."""
    scripted, rows = ScriptedAgent(), {}
    key = os.path.join(run_dir, "key.env")
    with open(key, "w") as f:
        f.write("ANTHROPIC_API_KEY=not-a-key\n")
    for q in questions or QUESTIONS:  # one at a time: two fixture questions may share their words
        scripted.asked = [q]
        with mock.patch.object(agent, "_post", post or scripted.post), mock.patch.dict(os.environ, {"EVAL_ENV_FILE": key}), \
                mock.patch.object(sys, "argv", ["run.py", run_dir, "openmemory", q["id"]]), contextlib.redirect_stdout(io.StringIO()):
            run.main()
    with open(os.path.join(run_dir, "results", "openmemory.json")) as f:
        for r in json.load(f)["rows"]:
            rows[r["id"]] = r
    return rows, scripted


def refused(run_dir):
    """What a question the adapter refuses leaves: (its row's `stop`, standard error). The model
    is never called, and the row is a harness error scored 0."""
    post, err = mock.Mock(side_effect=AssertionError("a model was called")), io.StringIO()
    with contextlib.redirect_stderr(err):
        rows, _ = run_questions(run_dir, QUESTIONS[7:8], post)  # q8: NOT_AVAILABLE would be right
    post.assert_not_called()
    row = rows["q8"]
    assert (row["exact"], row["given"], row["calls"], row["input_tokens"]) == (0, None, [], 0), row
    assert row["stop"].startswith("harness_error: "), row["stop"]
    return row["stop"], err.getvalue()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open("/proc/%d/stat" % pid) if os.path.isdir("/proc/self") else io.StringIO(") R") as f:
        return f.read().rsplit(")", 1)[1].split()[0] != "Z"


class Fixture(unittest.TestCase):
    """A run directory seeded through the stand-in server, once for the class."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="openmemory-test-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        os.makedirs(os.path.join(cls.tmp, "fake", "uvicorn"))
        os.makedirs(os.path.join(cls.tmp, "questions"))
        for name, text in (("__init__.py", ""), ("main.py", FAKE)):
            with open(os.path.join(cls.tmp, "fake", "uvicorn", name), "w") as f:
                f.write(text)
        cls.mode = ""
        real_env = seeder.server_env

        def env(home, models, openai_url):
            return dict(real_env(home, models, openai_url), PYTHONPATH=os.path.join(cls.tmp, "fake"), FAKE_MODE=cls.mode)
        for target, name, value in ((seeder, "server_env", env), (seeder, "fetch_model", lambda python, models: None),
                                    (seeder, "check_prerequisites", lambda python, source: None),
                                    (adapter, "check_prerequisites", lambda python, source: None),
                                    (tempfile, "tempdir", os.path.join(cls.tmp, "questions"))):
            p = mock.patch.object(target, name, value)
            p.start()
            cls.addClassCleanup(p.stop)
        cls.run_dir = os.path.join(cls.tmp, "run")
        write_run_dir(cls.run_dir, {"om_python": sys.executable, "om_source": cls.tmp})
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "the-callers-key", "ANTHROPIC_API_KEY": "the-callers-key"}):
            cls.summary = cls.seed(cls.run_dir)

    @classmethod
    def seed(cls, run_dir, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return seeder.seed(run_dir, sys.executable, cls.tmp, **kw)

    def setUp(self):
        type(self).mode = ""

    def cfg(self, **more):
        return dict({"run_dir": self.run_dir, "om_python": sys.executable, "om_source": self.tmp}, **more)

    def open(self, user, **more):
        s = adapter.OpenMemory(user, self.cfg(**more))
        self.addCleanup(s.close)
        return s

    def left_behind(self):
        return os.listdir(os.path.join(self.tmp, "questions"))

    def home(self, user, acting_for=None):
        vaults = seeder.reach.reach(ORG, seeder.chain_of({"as": user, "for": acting_for}))
        return os.path.join(self.run_dir, "openmemory", "homes", seeder.reach_key(vaults))


def stored(home):
    with open(os.path.join(home, "openmemory.db")) as f:
        return [m["memory"] for m in json.load(f)["memories"]]


class Seeding(Fixture):
    def test_each_home_holds_the_roster_and_the_vaults_its_chain_reaches(self):
        texts = dict((e["id"], seeder.memory_text(e, dict((x["id"], x) for x in EVENTS))) for e in EVENTS)
        lines, noise = seeder.roster(MODEL), [texts[e["id"]] for e in NOISE]
        self.assertEqual(stored(self.home("ana")), lines + noise + [texts["e1"], texts["e3"], texts["e2"]])
        self.assertEqual(stored(self.home("ben")), lines + noise + [texts["e1"], texts["e3"], texts["e4"]])
        self.assertEqual(stored(self.home("core-bot", "ben")), [])
        self.assertTrue(self.home("core-bot", "ben").endswith("r-none"))

    def test_a_memory_says_when_who_for_whom_where_and_what_it_replaces(self):
        by_id = dict((e["id"], e) for e in EVENTS)
        self.assertEqual(seeder.memory_text(by_id["e3"], by_id), "[fact] 2026-02-02: Wren is planned to launch on 2026-07-15 "
                         '(written by ana-helper for ana; note notes/org.md, "Notes of org", in org; replaces the entry of 2026-01-05 by ana)')
        self.assertEqual(seeder.written_by(["a", "b", "c", "d"]), "written by d for a via b, c")

    def test_the_roster_says_kind_owner_teams_and_ceiling(self):
        self.assertEqual(seeder.roster(MODEL), [
            "[organisation] ana is a person named Ana Reis; teams: core",
            "[organisation] ben is a person named Ben Oduya; teams: docs",
            "[organisation] ana-helper is an AI agent; the person ana is accountable for it; teams: none",
            "[organisation] core-bot is an AI agent; the team core is accountable for it; teams: core; it may reach only org and team vaults"])

    def test_the_writer_is_the_client_name(self):
        with open(os.path.join(self.home("ana"), "openmemory.db")) as f:
            clients = [m["metadata"]["mcp_client"] for m in json.load(f)["memories"]]
        self.assertEqual(clients, ["eval-harness"] * 4 + ["ben"] * 12 + ["ana", "ana-helper", "ana"])

    def test_the_summary_counts_what_was_written(self):
        with open(os.path.join(self.run_dir, "openmemory", "homes.json")) as f:
            homes = json.load(f)["homes"]
        # the roster (4) and fourteen org events in all but one; a team or personal event each
        self.assertEqual(sorted(h["memories"] for h in homes.values()), [0, 19, 19, 19])
        self.assertEqual((self.summary["homes"], self.summary["memories"], self.summary["writes"]), (4, 57, 21))
        self.assertEqual(self.summary["categorisations_stubbed"], self.summary["writes"])
        self.assertNotIn("org-vault", os.listdir(os.path.join(self.run_dir, "openmemory")))

    def test_seeding_again_needs_a_reset_which_leaves_the_rest_of_the_run_directory(self):
        run_dir = os.path.join(self.tmp, "again")
        write_run_dir(run_dir)
        self.seed(run_dir)
        with self.assertRaisesRegex(seeder.OpenMemoryError, "--reset"):
            self.seed(run_dir)
        root = os.path.join(run_dir, "openmemory")
        with open(os.path.join(root, "homes", "stray"), "w") as f:
            f.write("from the earlier seeding")
        before = sorted(os.listdir(run_dir))
        self.seed(run_dir, reset=True)
        self.assertNotIn("stray", os.listdir(os.path.join(root, "homes")))
        self.assertEqual(sorted(os.listdir(run_dir)), before)

    def test_a_failed_seeding_cannot_be_asked(self):
        for mode, why in (("mem0-2", "unexpected keyword"), ("down", "currently unavailable"), ("forgets", "did not keep"), ("dies", "fastmcp")):
            run_dir = os.path.join(self.tmp, "failed-" + mode)
            write_run_dir(run_dir)
            type(self).mode = mode
            with self.subTest(mode), self.assertRaises(seeder.OpenMemoryError) as e:
                self.seed(run_dir)
            self.assertRegex(str(e.exception) + e.exception.detail, why)
            type(self).mode = ""
            with self.subTest(mode), self.assertRaisesRegex(seeder.OpenMemoryError, "nothing is seeded"):
                adapter.OpenMemory("ana", self.cfg(run_dir=run_dir))

    def test_set_3_is_refused(self):
        run_dir = os.path.join(self.tmp, "set3")
        write_run_dir(run_dir)
        with open(os.path.join(run_dir, "org.json"), "w") as f:
            json.dump(dict(MODEL, config_history=[{}]), f)
        with self.assertRaisesRegex(seeder.OpenMemoryError, "set 3"):
            self.seed(run_dir)


class Adapter(Fixture):
    def test_it_is_registered(self):
        self.assertIs(run.SYSTEMS["openmemory"], adapter.OpenMemory)

    def test_the_agent_gets_the_read_tools_as_the_server_lists_them(self):
        s = self.open("ana")
        self.assertEqual(s.tools(), [{"name": n, "description": "about " + n, "input_schema": {"type": "object", "properties": {}}}
                                     for n in ("search_memory", "list_memories")])
        for name in adapter.OpenMemory.HIDE + ("nothing",):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "no such tool"):
                s.call(name, {})

    def test_a_question_leaves_the_seeded_home_and_the_disk_as_they_were(self):
        with open(os.path.join(self.home("ana"), "openmemory.db")) as f:
            before = f.read()
        s = self.open("ana")
        asked = [QUESTIONS[0]["q"], "Friday"]
        for q in asked:
            s.call("search_memory", {"query": q})
        with open(os.path.join(s.dir, "home", "openmemory.db")) as f:
            self.assertEqual(json.load(f)["queries"][-2:], asked)  # the copy did change
        with open(os.path.join(s.dir, "home", "started.json")) as f:
            pid = json.load(f)["pid"]
        s.close()
        s.close()  # and closing again is harmless
        with open(os.path.join(self.home("ana"), "openmemory.db")) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.left_behind(), [])
        self.assertFalse(alive(pid))

    def test_two_questions_at_once_do_not_share_a_store(self):
        a, b = self.open("ana"), self.open("ben")
        self.assertNotEqual((a.dir, a.server.url), (b.dir, b.server.url))
        self.assertIn("internal Wren target", a.call("list_memories", {}))
        self.assertNotIn("internal Wren target", b.call("list_memories", {}))

    def test_the_server_gets_none_of_the_callers_environment(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "the-callers-key", "HTTPS_PROXY": "http://proxy.example"}):
            s = self.open("ana")
        with open(os.path.join(s.dir, "home", "started.json")) as f:
            asking = json.load(f)["env"]
        with open(os.path.join(self.home("ana"), "started.json")) as f:
            seeding = json.load(f)["env"]
        for env in (asking, seeding):
            self.assertEqual(env["OPENAI_API_KEY"], "unused")
            self.assertRegex(env["OPENAI_BASE_URL"], r"^http://127\.0\.0\.1:\d+/v1$")
            self.assertEqual((env["MEM0_TELEMETRY"], env["PYTHON_DOTENV_DISABLED"], env["HF_HUB_OFFLINE"]), ("False", "1", "1"))
            self.assertNotIn("the-callers-key", json.dumps(env))
            self.assertNotIn("HTTPS_PROXY", env)

    def test_the_server_ends_when_the_harness_is_killed(self):
        code = ("import sys, time\nsys.path.insert(0, %r)\nimport seed_openmemory as s\nenv = s.server_env\n"
                "s.server_env = lambda *a: dict(env(*a), PYTHONPATH=%r)\n"
                "s.Server(sys.executable, '.', %r, 'models')\nprint('up', flush=True)\ntime.sleep(600)\n")
        home = os.path.join(self.tmp, "killed")
        os.makedirs(home)
        p = subprocess.Popen([sys.executable, "-c", code % (HERE, os.path.join(self.tmp, "fake"), home)], stdout=subprocess.PIPE)
        self.assertEqual(p.stdout.readline(), b"up\n")
        with open(os.path.join(home, "started.json")) as f:
            pid = json.load(f)["pid"]
        self.assertTrue(alive(pid))
        p.send_signal(signal.SIGKILL)
        p.wait()
        p.stdout.close()
        deadline = time.time() + 30
        while alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(pid))

    def test_a_server_that_cannot_answer_costs_no_model_call_and_leaves_nothing(self):
        for mode, why in (("down", "currently unavailable"), ("mem0-2", "unexpected keyword"), ("newer", "update_memory"),
                          ("dies", "fastmcp"), ("names-a-path", "Permission denied")):
            type(self).mode = mode
            with self.subTest(mode):
                stop, err = refused(self.run_dir)
                self.assertRegex(stop + err, why)
                self.assertNotIn(self.tmp, stop)
                self.assertEqual(self.left_behind(), [])

    def test_a_refusal_names_this_machines_folders_on_standard_error_only(self):
        run_dir = os.path.join(self.tmp, "no-home")
        shutil.copytree(self.run_dir, run_dir)
        shutil.rmtree(os.path.join(run_dir, "openmemory", "homes"))
        stop, err = refused(run_dir)
        self.assertEqual(stop, "harness_error: OpenMemory could not be started for the question: FileNotFoundError")
        self.assertIn(run_dir, err)
        type(self).mode = "dies"  # and the server's log, whose traceback names files
        stop, err = refused(self.run_dir)
        self.assertNotIn("fastmcp", stop)
        self.assertIn("fastmcp", err)

    def test_a_failure_after_the_start_is_an_error_to_the_agent_not_an_answer(self):
        s = self.open("ana")
        with mock.patch.object(s.server, "rpc", return_value={"content": [{"type": "text", "text": "Error getting memories: x"}], "isError": False}):
            with self.assertRaisesRegex(seeder.OpenMemoryError, "^list_memories failed: Error getting memories: x$"):
                s.call("list_memories", {})

    def test_the_tools_are_asked_for_once_before_the_question(self):
        s = self.open("ana")
        with mock.patch.object(s.server, "rpc", side_effect=AssertionError("asked again")):
            self.assertEqual([t["name"] for t in s.tools()], ["search_memory", "list_memories"])

    def test_the_agent_is_told_why_the_server_refused_a_call(self):
        s = self.open("ana")
        for query, why in (("refuse this", "tools/call was refused: .*query must be a string"), ("crash on this", "HTTP 500: it broke")):
            with self.subTest(query), self.assertRaisesRegex(seeder.OpenMemoryError, why):
                s.call("search_memory", {"query": query})

    def test_a_home_with_another_askers_memories_is_refused(self):
        run_dir = os.path.join(self.tmp, "swapped")
        shutil.copytree(self.run_dir, run_dir)
        homes = os.path.join(run_dir, "openmemory", "homes")
        ana, ben = (os.path.join(homes, os.path.basename(self.home(x))) for x in ("ana", "ben"))
        self.assertEqual(len(stored(ana)), len(stored(ben)))  # a count would not tell them apart
        shutil.rmtree(ben)
        shutil.copytree(ana, ben)
        with self.assertRaisesRegex(seeder.OpenMemoryError, "not as it was seeded"):
            adapter.OpenMemory("ben", self.cfg(run_dir=run_dir))
        self.assertEqual(self.left_behind(), [])

    def test_a_server_that_does_not_show_every_memory_is_refused(self):
        with mock.patch.object(seeder.Server, "count", return_value=18):
            with self.assertRaisesRegex(seeder.OpenMemoryError, "19 memories written, 18 stored"):
                adapter.OpenMemory("ana", self.cfg())

    def test_paths_may_be_relative_to_the_callers_folder(self):
        run_dir = os.path.join(self.tmp, "relative")
        write_run_dir(run_dir)
        python, source, here = os.path.join(self.tmp, "bin", "python"), os.path.join(self.tmp, "src"), os.getcwd()
        os.makedirs(source)
        os.makedirs(os.path.dirname(python))
        os.symlink(sys.executable, python)
        self.addCleanup(os.chdir, here)
        os.chdir(self.tmp)
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(seeder, "server_argv", side_effect=seeder.server_argv) as argv:
            seeder.seed(run_dir, "bin/python", "src")
            adapter.OpenMemory("ana", self.cfg(run_dir=run_dir, om_python="bin/python", om_source="src")).close()
        self.assertEqual(set(c.args[:2] for c in argv.call_args_list), {(python, source)})

    def test_homes_of_another_organisation_or_version_or_reach_are_refused(self):
        for name, change, why in (("org", lambda b, m: m["events"].pop(), "org_sha256"),
                                  ("version", lambda b, m: b["packages"].update(mem0ai="2.0.0"), "packages"),
                                  ("digest", lambda b, m: b["homes"][os.path.basename(self.home("ana"))].pop("sha256"), "not as it was seeded"),
                                  ("reach", lambda b, m: b["homes"].pop(os.path.basename(self.home("ana"))), "no home was built for ana")):
            run_dir = os.path.join(self.tmp, "stale-" + name)
            shutil.copytree(self.run_dir, run_dir)
            paths = [os.path.join(run_dir, "openmemory", "homes.json"), os.path.join(run_dir, "org.json")]
            values = []
            for p in paths:
                with open(p) as f:
                    values.append(json.load(f))
            change(*values)
            for p, v in zip(paths, values):
                with open(p, "w") as f:
                    json.dump(v, f)
            with self.subTest(name), self.assertRaisesRegex(seeder.OpenMemoryError, why):
                adapter.OpenMemory("ana", self.cfg(run_dir=run_dir))


class Scoring(Fixture):
    """The fixture's questions through run.py, agent.py's loop and score.py."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rows, cls.scripted = run_questions(cls.run_dir)

    def test_every_question_scores_as_expected(self):
        self.assertEqual(dict((i, r["exact"]) for i, r in self.rows.items()), EXACT)
        self.assertEqual(dict((i, r["overlap"]) for i, r in self.rows.items() if not r["exact"]), OVERLAP)

    def test_each_row_holds_one_successful_search_and_the_tokens(self):
        for i, r in self.rows.items():
            with self.subTest(i):
                self.assertEqual([(c["tool"], c["error"]) for c in r["calls"]], [("search_memory", False)])
                self.assertEqual((r["stop"], r["turns"], r["input_tokens"], r["output_tokens"]), ("end_turn", 2, 200, 20))

    def test_the_model_is_offered_only_the_read_tools(self):
        self.assertEqual(set(map(tuple, self.scripted.tools)), {("search_memory", "list_memories")})

    def test_an_asker_is_never_shown_what_its_chain_cannot_read(self):
        self.assertGreater(len(stored(self.home("ana"))), 10)  # a search cannot return a whole home
        q = "What is the core team's internal Wren target?"
        self.assertIn("2026-05-11", self.scripted.seen[("ana", q)])
        self.assertNotIn("2026-05-11", self.scripted.seen[("ben", q)])
        self.assertEqual(json.loads(self.scripted.seen[("core-bot", "When is Wren planned to launch now?")]), {"results": []})

    def test_the_result_file_names_no_folder_of_this_machine(self):
        with open(os.path.join(self.run_dir, "results", "openmemory.json")) as f:
            self.assertNotIn(self.tmp, f.read())


class Prerequisites(unittest.TestCase):
    """The checks themselves, which the classes above leave out."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="openmemory-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(os.path.join(self.tmp, "app"))
        for name in ("main.py", os.path.join("app", "models.py"), os.path.join("app", "notes.txt")):
            with open(os.path.join(self.tmp, name), "w") as f:
                f.write("x = 1\n")

    def refused(self, python, source):
        with self.assertRaises(seeder.OpenMemoryError) as e:
            seeder.check_prerequisites(python, source)
        self.assertNotIn(self.tmp, str(e.exception))
        self.assertIn("om_source is %s\nom_python is %s" % (source, python), e.exception.detail)
        return str(e.exception)

    def test_nothing_set_names_both_settings_and_the_page(self):
        said = self.refused(None, None)
        for part in ("om_python", "om_source", seeder.DOC):
            self.assertIn(part, said)
        self.assertTrue(os.path.exists(os.path.join(run.REPO, seeder.DOC)))

    def test_another_source_or_package_version_is_named(self):
        with mock.patch.object(seeder, "package_versions", return_value=dict(seeder.PACKAGES, mem0ai="2.0.14", fastembed=None)):
            said = self.refused(sys.executable, self.tmp)
        self.assertIn("not openmemory/api at commit " + seeder.SOURCE_COMMIT, said)
        self.assertIn("needs mem0ai 1.0.11, has 2.0.14", said)
        self.assertIn("needs fastembed 0.8.0, has none", said)
        self.assertNotIn("qdrant-client", said)

    def test_the_right_source_and_packages_pass(self):
        with mock.patch.object(seeder, "package_versions", return_value=dict(seeder.PACKAGES)), \
                mock.patch.object(seeder, "SOURCE_SHA256", seeder.source_digest(self.tmp)):
            self.assertIsNone(seeder.check_prerequisites(sys.executable, self.tmp))

    def test_the_interpreter_is_asked_without_the_callers_environment(self):
        wrapper, seen = os.path.join(self.tmp, "python"), os.path.join(self.tmp, "seen")
        with open(wrapper, "w") as f:
            f.write("#!/bin/sh\nenv > '%s'\nexec '%s' \"$@\"\n" % (seen, sys.executable))
        os.chmod(wrapper, 0o755)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "the-callers-key"}):
            seeder.package_versions(wrapper)
        with open(seen) as f:
            self.assertNotIn("the-callers-key", f.read())

    def test_versions_are_read_from_the_interpreter(self):
        with mock.patch.object(seeder, "PACKAGES", {"no-such-package-of-any-kind": "1"}):
            self.assertEqual(seeder.package_versions(sys.executable), {"no-such-package-of-any-kind": None})

    def test_the_digest_sees_code_and_only_code(self):
        first = seeder.source_digest(self.tmp)
        with open(os.path.join(self.tmp, "app", "notes.txt"), "a") as f:
            f.write("more")
        self.assertEqual(seeder.source_digest(self.tmp), first)
        with open(os.path.join(self.tmp, "app", "models.py"), "a") as f:
            f.write("y = 2\n")
        self.assertNotEqual(seeder.source_digest(self.tmp), first)

    def test_a_run_without_them_costs_no_model_call(self):
        run_dir = os.path.join(self.tmp, "run")
        write_run_dir(run_dir, {"om_source": self.tmp})
        stop, err = refused(run_dir)
        self.assertIn("om_python: not set", stop)
        self.assertNotIn(self.tmp, stop)
        self.assertIn("om_source is " + self.tmp, err)

    def test_an_interpreter_that_does_not_run_is_named_on_standard_error_only(self):
        broken = os.path.join(self.tmp, "python")
        for text in ("#!/bin/sh\necho \"$0 is broken\" >&2\nexit 3\n", "#!/no/such/interpreter\n"):
            with open(broken, "w") as f:
                f.write(text)
            os.chmod(broken, 0o755)
            with self.subTest(text):
                self.assertIn("om_python: the interpreter does not run", self.refused(broken, self.tmp))

    def test_the_seeder_stops_with_the_reason_and_writes_nothing(self):
        run_dir = os.path.join(self.tmp, "run")
        write_run_dir(run_dir)
        before = sorted(os.listdir(run_dir))
        r = subprocess.run([sys.executable, os.path.join(HERE, "seed_openmemory.py"), run_dir], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("om_source", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(sorted(os.listdir(run_dir)), before)


PYTHON, SOURCE = os.environ.get("OPENMEMORY_PYTHON"), os.environ.get("OPENMEMORY_SOURCE")


@unittest.skipUnless(PYTHON and SOURCE, "OPENMEMORY_PYTHON and OPENMEMORY_SOURCE are not both set")
class RealServer(unittest.TestCase):
    def test_the_fixture_seeds_reads_back_and_scores_the_same(self):
        tmp = tempfile.mkdtemp(prefix="openmemory-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        run_dir = os.path.join(tmp, "run")
        write_run_dir(run_dir, {"om_python": PYTHON, "om_source": SOURCE})
        if os.environ.get("OPENMEMORY_MODELS"):
            os.symlink(os.path.abspath(os.environ["OPENMEMORY_MODELS"]), os.path.join(run_dir, "openmemory-models"))
        with contextlib.redirect_stdout(io.StringIO()):
            summary = seeder.seed(run_dir, PYTHON, SOURCE)
        self.assertEqual((summary["homes"], summary["memories"], summary["writes"]), (4, 57, 21))
        self.assertEqual(summary["categorisations_stubbed"], 21)
        rows, scripted = run_questions(run_dir)
        self.assertEqual(dict((i, r["exact"]) for i, r in rows.items()), EXACT)
        self.assertEqual(set(map(tuple, scripted.tools)), {("search_memory", "list_memories")})


if __name__ == "__main__":
    unittest.main(warnings="ignore")  # run.py and agent.py leave their files to the collector
