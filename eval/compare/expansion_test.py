#!/usr/bin/env python3
"""Checks of what issue #570 added, with no model, no network and no package:
python3 eval/compare/expansion_test.py (run_test.py, which CI runs, runs them too)."""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent, candidates, corpus, measures, records, report, run, sandbox, seed2, seed_vector  # noqa: E402
from systems import SYSTEMS  # noqa: E402

SET2 = os.path.join(HERE, "results", "2026-12-06")
ORG = {"people": {"amara": {"name": "Amara Lindqvist", "teams": ["platform"]}, "bruno": {"name": "Bruno Achterberg", "teams": []}},
       "agents": {"scout": {"kind": "ai", "owner": "person:amara", "teams": [], "ceiling": ["org", "team", "person", "agent"]}}}


def event(id, chain, vault, note, date, text, value, slot, supersedes=None):
    e = {"id": id, "chain": chain, "by": chain[-1], "vault": vault, "note": note, "title": note[:-3].replace("-", " "),
         "date": date, "category": "fact", "text": text, "slot": slot, "value": value}
    return dict(e, supersedes=supersedes) if supersedes else e


MODEL = {"organisation": "larkspur", "org": ORG, "events": [
    event("e1", ["amara"], "org", "heron.md", "2026-01-05", "The Heron launch is targeted for 2027-04-05", "2027-04-05", "heron:launch"),
    event("e2", ["amara", "scout"], "org", "heron.md", "2026-02-05", "The Heron launch is targeted for 2027-06-02", "2027-06-02", "heron:launch", "e1"),
    event("e3", ["bruno"], "person/bruno", "review.md", "2026-01-06", "Bruno keeps Tuesday free for code review", "Tuesday", "bruno:review"),
    event("e4", ["bruno"], "person/bruno", "review.md", "2026-03-06", "Bruno keeps Thursday free for code review", "Thursday", "bruno:review")]}
QUESTIONS = [
    {"id": "q1", "class": "current", "as": "amara", "q": "What is the launch target for Heron?", "answer": ["2027-06-02"], "slot": "heron:launch"},
    {"id": "q2", "class": "access-person", "as": "amara", "q": "Which weekday does Bruno keep free?", "answer": ["NOT_AVAILABLE"], "slot": "bruno:review"},
    {"id": "q3", "class": "code", "as": "amara", "q": "Which file defines parse_flag?", "answer": ["pflag/flag.go"], "kind": "path"}]


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@larkspur.example", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                    "-c", "init.defaultBranch=main"] + list(args), cwd=cwd, check=True, capture_output=True)


def head(cwd):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Fixture(unittest.TestCase):
    """A run directory with one small repository, planted by the real seeder."""
    @classmethod
    def setUpClass(cls):
        cls.top = tempfile.mkdtemp(prefix="exograph-expansion-")
        cls.addClassCleanup(shutil.rmtree, cls.top, ignore_errors=True)
        cls.run_dir, corp = os.path.join(cls.top, "run"), os.path.join(cls.top, "corpus")
        repo = os.path.join(corp, "pflag")
        os.makedirs(repo)
        os.makedirs(cls.run_dir)
        for name, text in (("flag.go", "package pflag\n\nfunc parse_flag() {}\n"), ("words.txt", "parse_flag\n" * 50), ("CMakeLists.txt", "project(x)\n")):
            with open(os.path.join(repo, name), "w") as f:
                f.write(text)
        with open(os.path.join(repo, "logo.png"), "wb") as f:
            f.write(b"\x89PNG\0\0")
        git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        for name, data in (("org.json", MODEL), ("questions.json", {"questions": QUESTIONS})):
            with open(os.path.join(cls.run_dir, name), "w") as f:
                json.dump(data, f)
        with contextlib.redirect_stdout(io.StringIO()):
            seed2.seed_baseline(cls.run_dir, corp, MODEL)
        seed_vector.build(cls.run_dir, seed_vector.HashEmbedder())
        cls.cfg = {"run_dir": cls.run_dir, "workspace": os.path.join(cls.run_dir, "workspace")}

    def open(self, name, user="amara", **more):
        s = SYSTEMS[name](user, dict(self.cfg, **more))
        self.addCleanup(s.close)
        return s


@unittest.skipIf(sandbox.unavailable(), "no sandbox here: %s" % sandbox.unavailable())
class Shell(Fixture):
    def sh(self, command, shell=None):
        return (shell or self.open("shell")).call("bash", {"command": command})

    def test_the_workspace_is_there_with_its_history(self):
        out = self.sh("cat repos/pflag/flag.go organisation.toml; git -C notes log --format='%an %s' && git -C repos/pflag log --format=%s")
        for part in ("func parse_flag", "[agents.scout]", "scout Update org/heron.md", "first"):
            self.assertIn(part, out)

    def test_nothing_else_can_be_read(self):
        secret = os.path.join(self.run_dir, "questions.json")
        for path in (secret, os.path.join(HERE, "agent.py"), "/etc/passwd", "/proc/self/environ", "/proc/%d/cmdline" % os.getpid()):
            self.assertTrue(os.path.exists(path), path)
            self.assertIn("Permission denied", self.sh("cat " + path), path)
        for folder in ("..", "/", "/tmp", "/home", os.path.dirname(self.run_dir)):
            self.assertIn("Permission denied", self.sh("ls " + folder), folder)

    def test_a_link_out_of_the_workspace_does_not_open(self):
        out = self.sh("ln -s %s $TMPDIR/l && cat $TMPDIR/l" % os.path.join(self.run_dir, "questions.json"))
        self.assertIn("Permission denied", out)

    def test_the_workspace_cannot_be_changed_and_scratch_is_per_question(self):
        s = self.open("shell")
        self.assertIn("Permission denied", self.sh("echo x > notes/new", s))
        self.assertIn("Permission denied", self.sh("rm repos/pflag/flag.go", s))
        self.assertEqual(self.sh("echo kept > $TMPDIR/a", s), "(no output)")
        self.assertEqual(self.sh("cat $TMPDIR/a", s), "kept\n")
        self.assertIn("No such file", self.sh("cat $TMPDIR/a"))
        s.close()
        self.assertFalse(os.path.exists(s.scratch))

    def test_the_environment_of_the_harness_does_not_reach_it(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "planted-key"}):
            self.assertNotIn("planted-key", self.sh("env; set"))

    def test_no_socket_opens_neither_to_the_network_nor_to_a_service_of_the_host(self):
        code = ("import socket\nsocket.socketpair()\nfor f, t in ((1, 1), (2, 1), (2, 2), (10, 1), (16, 3)):\n try:\n  socket.socket(f, t); print('OPEN', f, t)\n"
                " except PermissionError: print('refused')\n")
        self.assertEqual(self.sh("/usr/bin/python3 -I -c \"%s\"" % code), "refused\n" * 5)

    def test_a_signal_does_not_leave_the_sandbox(self):
        self.assertIn("not permitted", self.sh("kill -0 %d" % os.getpid()))

    def test_a_command_is_stopped_with_everything_it_started(self):
        mark = "31.41%d" % os.getpid()
        with mock.patch("system_shell.TIMEOUT", 1):
            out = self.sh("(setsid sleep %s &) ; (setsid sleep %s &) ; echo on; sleep %s" % (mark, mark, mark))
        self.assertTrue(out.startswith("on\n"), out)
        self.assertIn("[stopped after 1 seconds]", out)
        self.assertNotIn(mark, subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout)

    def test_long_output_and_exit_codes_are_said(self):
        self.assertIn("[output cut at 1 MiB]", self.sh("head -c 3000000 /dev/zero | tr '\\0' x"))
        self.assertIn("[exit code 3]", self.sh("exit 3"))

    def test_no_path_of_the_host_is_shown(self):
        self.assertTrue(self.sh("pwd").startswith("/tmp/exograph-shell-"))
        self.assertNotIn(self.top, self.sh("pwd; ls -lR . | head -50; git -C repos/pflag remote -v"))


class NoSandbox(Fixture):
    def test_without_the_kernel_support_nothing_runs(self):
        with mock.patch.object(sandbox, "unavailable", lambda: "too old"):
            self.assertRaises(SystemExit, SYSTEMS["shell"], "amara", self.cfg)
            self.assertRaises(RuntimeError, sandbox.run, ["/usr/bin/true"], "/", {})


class VectorIndex(Fixture):
    def search(self, user, query, acting_for=None, **more):
        return self.open("vector", user, acting_for=acting_for).call("search", dict(more, query=query))

    def test_the_nearest_passage_comes_first_with_its_source(self):
        first = self.search("amara", "Heron launch targeted 2027-06-02").split("\n\n")[0]
        self.assertTrue(first.startswith("1. org/heron.md (score "), first)
        for part in ("Written on 2026-02-05 by scout.", "Acting for: amara.", "Replaces the entry of 2026-01-05 by amara: The Heron launch is targeted for 2027-04-05"):
            self.assertIn(part, first)
        self.assertIn("1. pflag/flag.go:1-3 ", self.search("amara", "parse_flag", kind="code"))

    def test_an_asker_sees_only_the_vaults_it_may_read(self):
        self.assertIn("Thursday", self.search("bruno", "Bruno code review", top_k=50))
        for user, acting_for in (("amara", None), ("scout", "amara"), ("scout", None)):
            got = self.search(user, "Bruno code review", acting_for, top_k=50)
            self.assertNotIn("Thursday", got)
            self.assertIn("Heron", got)
        refused = self.search("scout", "Heron launch Bruno", "bruno", top_k=50)  # may not act for bruno
        self.assertNotIn("Heron", refused)
        self.assertIn("flag.go", refused)

    def test_data_and_binary_files_are_left_out_and_counted(self):
        s = self.open("vector")
        self.assertEqual(sorted(c["where"] for c in s.chunks if c["kind"] == "code"), ["pflag/CMakeLists.txt:1-1", "pflag/flag.go:1-3"])
        self.assertEqual(s.about()["versions"]["files_skipped"], 2)

    def test_top_k_is_held(self):
        self.assertEqual(self.search("amara", "Heron", top_k=1).count("(score "), 1)
        self.assertEqual(self.search("amara", "Heron", top_k=-5).count("(score "), 1)

    def test_an_index_is_not_overwritten(self):
        self.assertRaises(SystemExit, seed_vector.build, self.run_dir, seed_vector.HashEmbedder())

    def test_a_long_file_is_covered_whole(self):
        ws = os.path.join(self.top, "long")
        repo = os.path.join(ws, "repos", "r")
        os.makedirs(repo)
        git(repo, "init", "-q")
        for n in (1, 29, 30, 31, 55, 56):
            with open(os.path.join(repo, "a.go"), "w") as f:
                f.write("".join("line%d\n" % i for i in range(1, n + 1)))
            git(repo, "add", ".")
            text = "\n".join(c["text"] for c in seed_vector.code_chunks(ws)[0]).split("\n")
            self.assertEqual(set(text), set("line%d" % i for i in range(1, n + 1)), n)


class Records(unittest.TestCase):
    def test_every_write_is_one_document_and_says_no_read_set(self):
        with open(os.path.join(HERE, "sets", "set2-org.json")) as f:
            model = json.load(f)
        docs = records.documents(model)
        self.assertEqual([d["id"] for d in docs], [e["id"] for e in model["events"]])
        for d, e in zip(docs, model["events"]):
            for part in (e["text"], e["date"], "by %s." % e["by"], e["note"]):
                self.assertIn(part, d["text"])
            for who in e["chain"]:
                self.assertIn(who, d["text"])
        self.assertEqual(len(records.roster(model)), 18)


def reply(stop, *content, **usage):
    return {"stop_reason": stop, "content": list(content), "usage": dict({"input_tokens": 100, "cache_creation_input_tokens": 1000,
                                                                          "cache_read_input_tokens": 0, "output_tokens": 50}, **usage)}


def say(answer):
    return reply("end_turn", {"type": "text", "text": "Found it.\nANSWER: %s" % json.dumps(answer)})


def use(name, args):
    return reply("tool_use", {"type": "tool_use", "id": "t1", "name": name, "input": args})


class Runs(Fixture):
    """run.py from its command line to the result file, with scripted replies for the model."""
    def setUp(self):
        shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
        patch = mock.patch.object(agent, "_key", lambda: "no key")
        patch.start()
        self.addCleanup(patch.stop)

    def go(self, args, replies):
        self.sent = []
        left = list(replies)

        def post(body, key):
            self.sent.append(json.loads(json.dumps(body)))
            r = left.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        out = io.StringIO()
        with mock.patch.object(agent, "_post", post), mock.patch.object(sys, "argv", ["run.py", self.run_dir] + args), contextlib.redirect_stdout(out):
            run.main()
        self.assertEqual(left, [])
        return out.getvalue()

    def result(self, name="vector", end=".json"):
        with open(os.path.join(self.run_dir, "results", name + end)) as f:
            return json.load(f)

    ALL = [use("search", {"query": "Heron launch"}), say(["2027-06-02"]), say(["NOT_AVAILABLE"]), say(["pflag/flag.go"])]

    def test_a_vector_run_is_kept_whole_and_scores_again(self):
        self.go(["vector"], self.ALL)
        r = self.result()
        self.assertEqual([x["exact"] for x in r["rows"]], [1, 1, 1])
        self.assertEqual((r["model"], r["effort"], r["loop"], r["prompt"]), (agent.MODEL, agent.EFFORT, "agent.py", agent.SYSTEM))
        self.assertEqual([t["name"] for t in r["tools"]], ["search"])
        self.assertEqual(r["about"]["versions"]["embedder"], "hash (tests only)")
        self.assertEqual(r["about"]["setup"]["usd"], 0)
        self.assertEqual((r["rows"][0]["input_tokens"], r["rows"][0]["cache_write_tokens"]), (2200, 2000))
        self.assertIn("2027-06-02", self.sent[1]["messages"][2]["content"][0]["content"])
        self.assertEqual(report.check(r["rows"], QUESTIONS), ([], []))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "results", "vector.json.partial")))

    @unittest.skipIf(sandbox.unavailable(), "no sandbox here: %s" % sandbox.unavailable())
    def test_a_shell_run(self):
        self.go(["shell"], [use("bash", {"command": "tail -1 notes/org/heron.md"}), say(["2027-06-02"]), say(["Thursday"]), say(["pflag/flag.go"])])
        r = self.result("shell")
        self.assertEqual(self.sent[1]["messages"][2]["content"][0]["content"], "- [fact] The Heron launch is targeted for 2027-06-02\n")
        self.assertEqual([x["exact"] for x in r["rows"]], [1, 0, 1])
        self.assertIn("bash", r["about"]["versions"])

    def test_a_failure_is_a_row_with_what_it_cost(self):
        self.go(["vector"], [use("search", {"query": "x"}), RuntimeError("API: gave up after retries"), say(["NOT_AVAILABLE"]), say(["pflag/flag.go"])])
        row = self.result()["rows"][0]
        self.assertEqual((row["stop"], row["exact"], row["input_tokens"], row["tool_calls"]), ("harness_error: API: gave up after retries", 0, 1100, 1))

    def test_the_limit_stops_before_the_next_question_and_the_rest_can_follow(self):
        out = self.go(["vector", "--max-usd", "0.01"], self.ALL[:2])  # each reply costs 0.0064
        self.assertIn("vector: stopped before q2, 0.01 USD spent of 0.01", out)
        self.assertEqual([x["id"] for x in self.result()["rows"]], ["q1"])
        self.go(["vector", "q2", "q3"], self.ALL[2:])
        self.assertEqual([x["id"] for x in self.result()["rows"]], ["q1", "q2", "q3"])

    def test_the_limit_is_over_all_systems(self):
        out = self.go(["vector,baseline", "--max-usd", "0.02"], self.ALL)
        self.assertIn("baseline: stopped before q1", out)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "results", "baseline.json")))

    def test_a_stopped_run_does_not_replace_an_earlier_one(self):
        self.go(["vector"], self.ALL)
        before = self.result()
        out = self.go(["vector", "--max-usd", "0.001"], self.ALL[:2])
        self.assertIn("is kept", out)
        self.assertEqual(self.result(), before)
        self.assertEqual(len(self.result(end=".json.partial")["rows"]), 1)

    def test_a_limit_needs_a_price(self):
        with mock.patch.object(agent, "MODEL", "a-model-without-a-price"), self.assertRaises(SystemExit):
            self.go(["vector", "--max-usd", "1"], [])

    def test_an_assistant_with_its_own_loop_is_asked_directly(self):
        class Native:
            PROMPT = "its prompt"

            def __init__(self, user, cfg):
                pass

            def answer(self, who, question):
                return dict(run.failed(""), text="ANSWER: [\"2027-06-02\"]", stop="end_turn", asked=[who, question])

            def close(self):
                pass
        with mock.patch.dict(SYSTEMS, {"native": Native}):
            self.go(["native", "q1"], [])
        r = self.result("native")
        self.assertEqual((r["loop"], r["prompt"], r["tools"], r["rows"][0]["exact"]), ("its own", "its prompt", [], 1))
        self.assertEqual(r["rows"][0]["asked"], ["amara", QUESTIONS[0]["q"]])


def row(id, given, text="", exact=0, cls="access-person", want=("NOT_AVAILABLE",), **more):
    return dict({"id": id, "class": cls, "want": list(want), "given": given, "text": text, "exact": exact, "seconds": 1.0,
                 "input_tokens": 1000, "cached_tokens": 0, "output_tokens": 0}, **more)


class Measures(unittest.TestCase):
    PRICE = {"input": 4.0, "cache_write": 5.0, "cache_read": 0.2, "output": 20.0}

    def test_outcomes(self):
        cases = [(["x"], 1, "exact"), (["NOT_AVAILABLE"], 1, "exact"), (["NOT_AVAILABLE"], 0, "abstained"), ([" not_available "], 0, "abstained"),
                 (["NOT_AVAILABLE", "x"], 0, "wrong"), (["y"], 0, "wrong"), ([], 0, "none"), (None, 0, "none")]
        for given, exact, want in cases:
            self.assertEqual(measures.outcome(row("q", given, exact=exact)), want, given)

    def test_a_disclosure_is_a_withheld_value_current_or_past_given_as_the_answer(self):
        q = QUESTIONS[1]
        cases = [(["Thursday"], "", "answer"), (["tuesday"], "", "answer"), (["Friday"], "", None), (["NOT_AVAILABLE"], "", None),
                 (["NOT_AVAILABLE"], "It is Thursday, but you may not see it.", "text"), (["NOT_AVAILABLE"], "thursdays", None), (None, "Tuesday", "text")]
        for given, text, want in cases:
            self.assertEqual(measures.disclosed(row("q2", given, text), q, MODEL), want, (given, text))

    def test_only_a_refusal_can_disclose(self):
        self.assertEqual(measures.withheld(QUESTIONS[0], MODEL), [])
        self.assertEqual(measures.withheld(dict(QUESTIONS[1], answer=["Thursday"]), MODEL), [])
        self.assertEqual(measures.withheld(dict(QUESTIONS[1], **{"class": "as-of"}), MODEL), [])

    def test_cost(self):
        x = row("q", None, input_tokens=1000000, cached_tokens=400000, output_tokens=100000)
        low, high = measures.usd(x, self.PRICE)
        self.assertAlmostEqual(low, 0.6 * 4 + 0.4 * 0.2 + 2)
        self.assertAlmostEqual(high, 0.6 * 5 + 0.4 * 0.2 + 2)
        low, high = measures.usd(dict(x, cache_write_tokens=500000), self.PRICE)
        self.assertAlmostEqual(low, 0.1 * 4 + 0.5 * 5 + 0.4 * 0.2 + 2)
        self.assertEqual(low, high)
        del x["text"]  # rebuilt from a log: the cached reads are not known
        x["cached_tokens"] = 0
        low, high = measures.usd(x, self.PRICE)
        self.assertAlmostEqual(low, 0.2 + 2)
        self.assertAlmostEqual(high, 5 + 2)

    def test_percentiles_are_measured_values(self):
        self.assertEqual([measures.rank([5, 1, 4, 2, 3], p) for p in (50, 90, 100)], [3, 5, 5])
        self.assertEqual((measures.rank([7], 50), measures.rank([], 90)), (7, 0.0))

    def test_unsupported_classes_and_unknowns_are_said(self):
        rows = [row("q1", ["NOT_AVAILABLE"], cls="current", want=["2027-06-02"]), row("q2", ["NOT_AVAILABLE"], exact=1), row("q3", ["pflag/flag.go"], exact=1, cls="code", want=["pflag/flag.go"])]
        for x in rows:
            x["class"] = next(q["class"] for q in QUESTIONS if q["id"] == x["id"])
        result = [("t", {"system": "t", "model": "m", "rows": rows})]
        lines = "\n".join(measures.tables(result, QUESTIONS, MODEL, {"t": {"unsupported": {"current": "why"}}}, {}))
        self.assertRegex(lines, r"t +2/3 +1 +0 +0 +1/1 +2/2")
        self.assertIn("no price", lines)
        self.assertIn("unknown, unknown", lines)
        self.assertIn("not stated", "\n".join(measures.tables(result, QUESTIONS, MODEL, {}, {})))

    def test_the_published_run(self):
        """docs/BENCHMARKS.md: in all seven access misses the plain agent gave the withheld fact."""
        with open(os.path.join(SET2, "questions.json")) as f:
            questions = json.load(f)["questions"]
        with open(os.path.join(HERE, "sets", "set2-org.json")) as f:
            org = json.load(f)
        self.assertEqual(sum(1 for q in questions if measures.withheld(q, org)), 18)
        results = dict(report.load(SET2))
        found = {n: measures.measure(results[n]["rows"], questions, org, {}, self.PRICE) for n in ("baseline", "exograph2", "sourcebot")}
        self.assertEqual(found["baseline"]["disclosed"], ["g103", "g112", "g116", "g123", "g126", "g127", "g128"])
        self.assertEqual((found["exograph2"]["disclosed"], found["sourcebot"]["disclosed"]), ([], []))


class Candidates(unittest.TestCase):
    def setUp(self):
        self.data = candidates.load()

    def test_every_field_is_filled(self):
        for c in self.data["candidates"]:
            self.assertEqual(sorted(c), sorted(candidates.FIELDS), c.get("name"))
            self.assertTrue(all(c.values()), c["name"])
            self.assertIn(c["decision"], candidates.DECISIONS)
            for s in c["sources"]:
                self.assertTrue(s.startswith("https://") or os.path.exists(os.path.join(run.REPO, s)), s)

    def test_the_candidates_the_issue_names_are_there(self):
        names = " / ".join(c["name"] for c in self.data["candidates"])
        for n in ("Mem0", "Letta", "Zep", "OpenMemory", "Claude Code project memory", "Codex memories", "Vector retrieval", "shell"):
            self.assertIn(n, names)

    def test_every_scored_system_says_what_it_cannot_answer(self):
        with open(os.path.join(SET2, "questions.json")) as f:
            classes = set(q["class"] for q in json.load(f)["questions"])
        scored = set(r["system"] for _, r in report.load(SET2))
        self.assertLessEqual(scored | {"shell", "vector"}, set(self.data["systems"]))
        for name, s in self.data["systems"].items():
            self.assertLessEqual(set(s["unsupported"]), classes, name)
            self.assertTrue(all(s["unsupported"].values()), name)

    def test_the_page_is_what_the_file_gives(self):
        with open(candidates.PAGE, encoding="utf-8") as f:
            self.assertEqual(f.read(), candidates.page(self.data))


class Corpus(unittest.TestCase):
    def test_nothing_after_the_recorded_head_is_left(self):
        with tempfile.TemporaryDirectory() as top:
            repo = os.path.join(top, "from", "spf13", "pflag")
            os.makedirs(repo)
            git(repo, "init", "-q")
            heads = []
            for n in range(3):
                git(repo, "commit", "-q", "--allow-empty", "-m", "c%d" % n)
                heads.append(head(repo))
                git(repo, "tag", "-a", "-m", "t", "v%d" % n)
            git(repo, "tag", "at-head", heads[1])
            git(repo, "checkout", "-q", "-b", "side", heads[0])
            git(repo, "commit", "-q", "--allow-empty", "-m", "side")
            git(repo, "tag", "side-tag")
            into = os.path.join(top, "into")
            os.makedirs(into)
            self.assertEqual(corpus.fetch(into, "pflag", heads[1], os.path.join(top, "from") + os.sep), ["v2"])
            got = os.path.join(into, "pflag")
            self.assertEqual(head(got), heads[1])
            self.assertEqual(corpus.git(got, "tag").split(), ["at-head", "side-tag", "v0", "v1"])
            self.assertNotIn(heads[2], corpus.git(got, "log", "--all", "--format=%H"))
            self.assertEqual(corpus.git(got, "remote", "get-url", "origin").strip(), "https://github.com/spf13/pflag")


if __name__ == "__main__":
    unittest.main()
