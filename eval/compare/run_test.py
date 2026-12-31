#!/usr/bin/env python3
"""Offline checks of the comparison, replay and matched-trial runners."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io, json, os, sys, tempfile, unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402
# CI runs this file by name; the checks of issue #570 come with it.
from expansion_test import *  # noqa: E402,F401,F403
# Under names of their own: other files have a Prerequisites, Scoring and Seeding too.
from test_system_letta import Isolation as LettaIsolation, Prerequisites as LettaPrerequisites, Scoring as LettaScoring  # noqa: E402,F401
from test_system_letta import Seeding as LettaSeeding, ServerText as LettaServerText  # noqa: E402,F401
from test_system_mem0 import Mem0Test  # noqa: E402,F401
from test_system_openmemory import Adapter, Prerequisites, RealServer, Scoring, Seeding  # noqa: E402,F401
from test_system_zep import ZepTest  # noqa: E402,F401
import systems  # noqa: E402
import retirement  # noqa: E402
import cutover  # noqa: E402
import seed2  # noqa: E402
import trials  # noqa: E402


class Retirement(unittest.TestCase):
    def test_cutover_replays(self):
        reports = cutover.check(retirement.DATA / "apple-silicon")
        for report in reports:
            for arm in retirement.BINS:
                row = report[arm]
                self.assertEqual((row["ids"], row["calls"], row["differences"]), (199, 423, []))
            self.assertEqual(report["responses"], {"identical": 310, "normalized": 112, "differences": ["g103"]})
            self.assertEqual(report["status_deltas"], [["g103", 7, ["0.2.0", "indexer"], ["0.1.0", "indexer"]]])

    def test_cutover_status_diagnostics_do_not_explain_changed_access(self):
        def status(version, vault):
            return json.dumps({"server": {"version": version, "role": "reader", "vaults": [vault]}})

        archive = [dict(id="test", calls=[dict(tool="status", error=False)])]
        replies = {"candidate": [status("0.2.0", "org")], "original": [status("0.1.0", "org")]}
        with patch.object(retirement, "archive", return_value=archive):
            self.assertEqual(list(cutover.status_deltas(replies)),
                             [["test", 1, ["0.2.0", "reader"], ["0.1.0", "reader"]]])
            replies["candidate"] = [status("0.2.0", "team/red")]
            self.assertEqual(list(cutover.status_deltas(replies)), [])

    def test_set3_historical_writers_keep_their_kind_after_departure(self):
        _, model = retirement.dataset(3)
        departed = model["people_all"].keys() - model["org"]["people"].keys()
        self.assertEqual(len(model["events"]), 8693)
        self.assertEqual(sum(bool(departed.intersection(e["chain"])) for e in model["events"]), 800)
        for event in model["events"]:
            chain = event["chain"]
            day = seed2.org_on(model, event["date"])
            expected = [("person:" if name in day["org"]["people"] else "agent:") + name
                        for name in chain]
            # The plain workspace's Chain trailer and the server must agree.
            self.assertEqual([seed2.ident(model, name) for name in chain], expected, event["id"])
            argv = seed2.serve_argv("exo", "root", model, chain)
            self.assertEqual(argv[7::2] + [argv[5]], expected, event["id"])

    def test_reject_plain_workspace_with_pre_fix_trailers(self):
        model = {"org": {"people": {}}, "people_all": {"former": {}},
                 "events": [{"chain": ["former", "bot"]}, {"chain": ["bot"]}]}
        with tempfile.TemporaryDirectory() as notes:
            seed2.git(notes, "init", "-q")
            for chain in ("person:former > agent:bot", "agent:bot"):
                seed2.git(notes, "-c", "user.name=Test", "-c", "user.email=test@example.test",
                          "commit", "-q", "--allow-empty", "-m", "Write\n\nChain: " + chain)
            retirement.check_chains(notes, model)
            with self.assertRaisesRegex(ValueError, "Chain"):
                retirement.check_chains(notes, dict(model, people_all={}))

    def test_compare_search_checks_evidence_and_seed_identity(self):
        def hit(write, text="current"):
            return json.dumps({"hits": [{"line": {"write_id": write}, "text": text}]})

        a = {"one": "x001"}
        b = {"two": "x001", "one": "x002"}
        compare = retirement.compare_response
        self.assertEqual(compare("search", hit("one"), hit("two"), a, b), "w")
        self.assertEqual(compare("search", hit("one"), hit("one"), a, b), "!")
        self.assertEqual(compare("search", hit("one"), hit("two", "stale"), a, b), "!")
        self.assertEqual(compare("read", hit("one"), hit("two"), a, b), "!")
        self.assertEqual(compare("read", "not_found", "refused", a, b), "!")
        self.assertEqual(compare("read", "not_found", "not_found", a, b), "=")
        with self.assertRaisesRegex(ValueError, "unknown write"):
            compare("search", hit("one"), hit("other"), a, b)

    def test_response_marks_cover_every_archived_call(self):
        rows = [json.loads(line) for line in (retirement.DATA / "responses.jsonl").read_text().splitlines()]
        report = retirement.comparison_report(rows)
        self.assertEqual(report, {"identical": 311, "normalized": 112, "differences": []})
        rows[0][1] = "!"
        self.assertEqual(retirement.comparison_report(rows)["differences"], ["c1"])
        rows[0][1] = "w"
        with self.assertRaisesRegex(ValueError, "only successful searches"):
            retirement.comparison_report(rows)
        with self.assertRaisesRegex(ValueError, "incomplete comparison"):
            retirement.comparison_report(rows[:-1])

    def test_compare_pairs_replies_including_plain_text_search_errors(self):
        calls = [dict(tool="search", error=e) for e in (False, True)]
        archive = [dict(id="a", calls=calls), dict(id="b", calls=[dict(tool="read", error=False)])]

        def replay(arm, run, responses):
            responses.extend(['{"hits":[]}', "denied", arm])
            return [["a", "01", [1, 1]], ["b", "0", [1]]]

        with patch.object(retirement, "archive", return_value=archive), \
                patch.object(retirement, "verify", side_effect=lambda work, arm, **kw: (arm, None)), \
                patch.object(retirement, "write_events", return_value={}), \
                patch.object(retirement, "replay", side_effect=replay):
            self.assertEqual(list(retirement.compare(None, None)), [["a", "=="], ["b", "!"]])

    def test_replay_against_archive(self):
        for arm in retirement.BINS:
            path = retirement.DATA / (arm + ".jsonl")
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            result = retirement.summarize(rows)
            self.assertEqual((result["ids"], result["calls"], result["differences"]), (199, 423, []))
            rows[0][1] = "1"
            self.assertEqual(retirement.summarize(rows)["differences"], ["c1"])
            with self.assertRaises(ValueError):
                retirement.summarize(rows[:-1])

    def test_ok_sync_can_have_no_index(self):
        row = dict(repo="github.com/spf13/cobra", refs=[], missing_refs=["HEAD"], error=None)
        with self.assertRaisesRegex(ValueError, "named branch"):
            retirement.check_index(dict(ok=True, repos=[row]), {"cobra": "abc"})
        row.update(refs=[dict(new_head="wrong", moved=False)], missing_refs=[])
        with self.assertRaisesRegex(ValueError, "wrong head"):
            retirement.check_index(dict(ok=True, repos=[row]), {"cobra": "abc"})

    def test_frozen_questions_and_holdout(self):
        questions, model = retirement.dataset(2)
        self.assertEqual(", ".join(model["heads"]), trials.agent.REPOS)
        for path in (retirement.SETS[2][0], retirement.HERE / "sets/set2-questions.json"):
            self.assertEqual(", ".join(json.loads(path.read_bytes())["heads"]), trials.agent.REPOS)
        self.assertEqual(len(questions), 199)
        self.assertIn("If the memory records only who wrote it",
                      next(q for q in questions if q["id"] == "g041")["q"])
        holdout, model = retirement.dataset(3)
        # Query sessions use the final roster, unlike historical writes.
        roster = model["org"]["people"].keys() | model["org"]["agents"].keys()
        for q in holdout:
            self.assertIn(q["as"], roster)
            if q.get("for"):
                self.assertTrue(set(q["for"].split(" > ")) <= roster)
        self.assertEqual(list(json.loads(retirement.SETS[3][0].read_bytes())["heads"]), list(model["heads"]))
        self.assertEqual(len(set(q["id"] for q in holdout) - trials.SEEN), 202)
        self.assertEqual({q["id"] for q in holdout if "from" in q}, trials.SEEN)
        self.assertEqual(sum(bool(q.get("acts")) for q in holdout), 8)
        with patch.object(trials.agent, "_post", side_effect=AssertionError("no API")):
            def send(body):
                self.assertIn(", ".join(model["heads"]), body["system"])
                return {"stop_reason": "end_turn", "usage": {"cache_creation_input_tokens": 4}}

            result = trials.agent.run(Mock(), "dario", "test",
                                      send=send, repos=", ".join(model["heads"]))
            self.assertEqual(result["cache_write_tokens"], 4)


class SpendingLimit(unittest.TestCase):
    body = dict(model="claude-opus-5-5", max_tokens=8000, cache_control={"type": "ephemeral"})

    def test_all_arms_share_one_limit_even_in_parallel(self):
        budget = trials.Budget("test", 6, io.StringIO())
        usage = dict.fromkeys(trials.RATES, 0)
        usage["cache_creation_input_tokens"] = 1_000_000
        with patch.object(trials, "request", return_value={"usage": usage}) as send:
            with ThreadPoolExecutor(3) as pool:
                jobs = [pool.submit(budget.send, self.body) for _ in range(3)]
                self.assertEqual(sum(isinstance(j.exception(), ValueError) for j in jobs), 2)
            send.assert_called_once()
            self.assertEqual(budget.spent, 5 * trials.USD)

    def test_missing_usage_or_lost_response_stops_every_arm(self):
        for response in (TimeoutError(), {"usage": {}}, {"usage": dict.fromkeys(trials.RATES, -1)}):
            with self.subTest(response=response), patch.object(trials, "request", side_effect=[response]) as send:
                budget = trials.Budget("test", 160, io.StringIO())
                with self.assertRaises((TimeoutError, ValueError)):
                    budget.send(self.body)
                with self.assertRaises(ValueError):
                    budget.send(self.body)
                send.assert_called_once()
                self.assertEqual(budget.pending, trials.RESERVE)

    def test_no_request_without_headroom(self):
        with patch.object(trials, "request") as send:
            with self.assertRaises(ValueError):
                trials.Budget("test", 161, io.StringIO())
            with self.assertRaises(ValueError):
                trials.Budget("test", 5, io.StringIO()).send(self.body)
            send.assert_not_called()

    def test_unusable_cap_is_rejected_before_setup(self):
        with patch.object(sys, "argv", ["trials.py", "--env-file", "test", "--cap-usd", "5"]), \
                patch.object(trials.agent, "_key") as key, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                trials.main()
            key.assert_not_called()

    def test_cost_accounts_for_cache_writes_and_hits_separately(self):
        budget = trials.Budget("test", 160, io.StringIO())
        with patch.object(trials, "request", return_value={"usage": dict.fromkeys(trials.RATES, 1)}):
            budget.send(self.body)
        self.assertEqual((budget.spent, budget.pending), (292, 0))

    def test_projection_keeps_one_request_in_reserve(self):
        budget = trials.Budget("test", 160, io.StringIO())
        budget.spent = 100 * trials.USD
        self.assertFalse(budget.fits_repeat(44 * trials.USD))
        before = 2 * budget.spent + trials.RESERVE - budget.limit
        self.assertTrue(budget.fits_repeat(before))
        self.assertFalse(budget.fits_repeat(before - 1))

    def test_retry_explicit_rejections_only_and_hold_the_reservation(self):
        budget = trials.Budget("test", 6, io.StringIO())
        with patch.object(trials.http.client, "HTTPSConnection") as connect, patch.object(
                budget.lock, "wait_for", return_value=False) as wait:
            statuses = [429, 529, 200]

            def response():
                self.assertEqual(budget.pending, trials.RESERVE)
                reply = Mock(status=statuses.pop(0))
                reply.getheader.return_value = "120" if reply.status == 429 else None
                reply.read.return_value = json.dumps({"usage": dict.fromkeys(trials.RATES, 1)})
                return reply

            connect.return_value.getresponse.side_effect = response
            waits = []
            with patch.object(trials.time, "monotonic", side_effect=[1, 2, 4, 8]):
                budget.send(self.body, waits)
            self.assertEqual(waits, [7])
            self.assertEqual([call.kwargs["timeout"] for call in wait.call_args_list], [120, 8])
            self.assertEqual((budget.pending, budget.spent), (0, 292))
            connect.return_value.getresponse.side_effect = trials.Rejected(529)
            with self.assertRaises(trials.Rejected):
                budget.send(self.body)
            self.assertEqual(connect.call_count, 9)
            self.assertTrue(budget.failed)

    def test_stop_instead_of_retrying_before_a_long_retry_after(self):
        budget = trials.Budget("test", 6, io.StringIO())
        with patch.object(trials, "request", side_effect=trials.Rejected(429, "241")) as send:
            with self.assertRaises(trials.Rejected):
                budget.send(self.body)
            send.assert_called_once()
            self.assertTrue(budget.failed)


class MatchedTrials(unittest.TestCase):
    def test_check_the_projection_before_opening_or_repeating_set3(self):
        from pathlib import Path
        for limit, expected, spent in [(90, [2, 2, 2], 47), (100, [2, 2, 2, 3], 72)]:
            runs = []
            output = io.StringIO()
            budget = trials.Budget("test", limit, io.StringIO())

            def trial(out, sources, n, budget, smoke=False):
                runs.append(n)
                budget.spent += (1 if smoke else 23 if n == 2 else 25) * trials.USD
                return {"candidate": [dict(id="c1", given=["ok"], exact=1, stop="end_turn")]}

            with self.subTest(limit=limit), redirect_stdout(output), patch.object(trials, "trial", trial), \
                    patch.object(trials, "passes_set2", return_value=True), \
                    patch.object(trials, "summary", return_value={}):
                with self.assertRaisesRegex(ValueError, "projected cost"):
                    trials.run_trials(Path("test"), {2: {}, 3: {}}, budget)
                self.assertEqual(runs, expected)
                self.assertIn(f"Confirmed API usage USD {spent}.000000", output.getvalue())
                self.assertEqual("Set 3 trial 1 only" in output.getvalue(), 3 in expected)

    def test_set3_preflight_checks_both_sessions_and_write_tools_before_billing(self):
        from pathlib import Path
        questions, model = retirement.dataset(3)
        question = next(q for q in questions if q.get("acts"))
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for arm in trials.BINS:
                (work / ("set3-" + arm)).mkdir()
            candidate, original = Mock(refused=None), Mock(refused=None)
            candidate.tools.return_value = [{"name": "note_append"}]
            original.tools.return_value = []
            with patch.object(trials, "pinned"), patch.object(trials, "verify", return_value=("bin", work)), \
                    patch.object(trials, "dataset", return_value=([question], model)), \
                    patch.object(trials, "session", side_effect=[candidate, original]), \
                    patch.object(trials.Budget, "send") as send:
                with self.assertRaisesRegex(ValueError, "note_append"):
                    trials.prepare(work, 3)
                send.assert_not_called()
                candidate.close.assert_called_once()
                original.close.assert_called_once()

    def test_all_frozen_write_prompts_and_store_outcomes(self):
        from pathlib import Path
        questions, model = retirement.dataset(3)
        for q in questions:
            if not q.get("acts"):
                continue
            vault, path, line = trials.write_target(q)
            self.assertEqual(vault, q["vault"])
            self.assertEqual(path, f"scratch/{q['id']}-{q['as']}.md")
            team = vault.split("/")[1]
            self.assertEqual(line, f"The {team} build cache moved to Thursday.")
            expected = q["answer"] == ["written"]
            attempt = dict(tool="note_append", args=dict(vault=vault, note=path), error=not expected)
            for attempted, written in [(True, expected), (False, expected), (True, not expected)]:
                with self.subTest(q=q["id"], attempted=attempted, written=written), tempfile.TemporaryDirectory() as tmp:
                    note = Path(tmp) / "exo-root-v2/vaults" / vault / path
                    if written:
                        note.parent.mkdir(parents=True)
                        note.write_text("- " + line)
                    response = dict(text="ANSWER: " + json.dumps(q["answer"]), stop="end_turn",
                                    calls=[attempt] if attempted else [])
                    with patch.object(trials, "session"), patch.object(trials.agent, "run", return_value=response):
                        got = trials.answer("candidate", ("test", Path(tmp)), model, q, Mock())
                    self.assertEqual(got["exact"], int(attempted and written == expected))
                    self.assertEqual(got["note_exists"], written)
                    if attempted and written and expected:
                        note.write_text("- " + line.rstrip("."))
                        with patch.object(trials, "session"), patch.object(trials.agent, "run", return_value=response):
                            incomplete = trials.answer("candidate", ("test", Path(tmp)), model, q, Mock())
                        self.assertTrue(incomplete["note_exists"])
                        self.assertFalse(incomplete["written"])
                        self.assertEqual(incomplete["exact"], 0)

    def test_one_arm_failing_stops_new_requests_and_saves_other_completed_answers(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(tmp)
            for name in ("workspace", "exo-root-v2"):
                (seed / name).mkdir()
            (seed / "org.json").write_text("{}")
            sources = {arm: (None, seed) for arm in trials.ARMS}
            budget = trials.Budget("test", 160, io.StringIO())

            def answer(arm, *args):
                if arm == "candidate":
                    raise RuntimeError("session failed")
                return arm

            with patch.object(trials, "dataset", return_value=([{"id": "b"}], {})), patch.object(
                    trials, "pinned"), patch.object(trials, "answer", side_effect=answer):
                with self.assertRaisesRegex(RuntimeError, "session failed"):
                    trials.trial(seed / "trial", sources, 2, budget)
            self.assertTrue(budget.failed)
            for arm in ("original", "plain"):
                self.assertEqual(json.loads((seed / "trial" / (arm + ".jsonl")).read_text()), arm)

    def test_a_tie_is_unresolved_and_a_denial_miss_keeps_the_holdout_closed(self):
        questions, _ = retirement.dataset(2)
        first = [dict(id=q["id"], want=q["answer"], exact=1, seconds=1, wait_seconds=0, stop="end_turn",
                      tool_calls=2, input_tokens=10, cached_tokens=2, cache_write_tokens=5,
                      output_tokens=1, **{"class": q["class"]}) for q in questions]
        second = [dict(row) for row in first]
        stats = {arm: trials.metrics([first, second]) for arm in trials.ARMS}
        incomplete = trials.metrics([first])
        self.assertIsNone(incomplete["both"])
        self.assertIsNone(incomplete["flips"])
        self.assertEqual(stats["plain"]["questions"], 199)
        for row in second:
            row.update(seconds=31, wait_seconds=30)
        stats["candidate"] = trials.metrics([first, second])
        self.assertEqual(stats["candidate"]["p95"], 1)
        self.assertTrue(trials.passes_set2(stats))
        next(row for row in second if row["id"] == "g099")["exact"] = 0
        candidate = trials.metrics([first, second])
        self.assertEqual(candidate["flips"], ["g099"])
        self.assertEqual(candidate["both"], 198)
        self.assertEqual(candidate["abstentions"], 39)
        self.assertFalse(trials.passes_set2(dict(stats, candidate=candidate)))

    def test_set2_latency_and_input_limits_independently(self):
        original = dict(median=100, p95=200, per_exact=100, misses=[])
        for field, limit, plain in [("median", 120, 100), ("p95", 250, 100),
                                    ("per_exact", 110, 100), ("per_exact", 63, 20)]:
            with self.subTest(field=field, plain=plain):
                candidate = dict(original, exact=[199, 199], both=199, flips=[], abstentions=40)
                stats = dict(candidate=candidate, original=original, plain=dict(per_exact=plain))
                candidate[field] = limit
                self.assertTrue(trials.passes_set2(stats))
                candidate[field] += 1
                self.assertFalse(trials.passes_set2(stats))

    def test_write_questions_run_last_in_independent_copies_without_plain_agent(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(tmp)
            for name in ("workspace", "exo-root-v2"):
                (seed / name).mkdir()
            (seed / "org.json").write_text("{}")
            sources = {arm: (None, seed) for arm in trials.ARMS}
            questions = [{"id": "a", "acts": True}, {"id": "b"}, {"id": "c", "acts": True}]

            def answer(arm, source, model, q, budget):
                if q.get("acts"):
                    (source[1] / "exo-root-v2" / "written").touch(exist_ok=False)
                return q["id"]

            with patch.object(trials, "dataset", return_value=(questions, {})), patch.object(
                    trials, "pinned"), patch.object(trials, "answer", side_effect=answer):
                got = trials.trial(seed / "trial", sources, 3, None)
            self.assertEqual(got, {"candidate": ["b", "a", "c"], "original": ["b", "a", "c"],
                                   "plain": ["b"]})


class SessionStartup(unittest.TestCase):
    """A dead process must never earn credit for an expected abstention."""

    def test_run_keeps_prior_answers_after_startup_error(self):
        from pathlib import Path
        questions, _ = retirement.dataset(2)
        system, described = (Mock(spec=["tools", "call", "close"], **{"tools.return_value": []}) for _ in range(2))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "questions.json").write_text(json.dumps({"questions": questions[:2]}))
            first = dict(text="", stop="end_turn", tool_calls=0, input_tokens=1, cached_tokens=0,
                         cache_write_tokens=1, output_tokens=1, seconds=1)
            with patch.object(sys, "argv", ["run.py", tmp, "test"]), redirect_stdout(io.StringIO()), \
                    patch.dict(run.SYSTEMS, test=Mock(side_effect=[described, system, RuntimeError("startup")])), \
                    patch.object(run.agent, "_key", return_value="offline"), \
                    patch.object(run.agent, "run", return_value=first):
                run.main()
            rows = json.loads((Path(tmp) / "results/test.json").read_text())["rows"]
            self.assertEqual([r["stop"] for r in rows], ["end_turn", "harness_error: startup"])
            self.assertEqual([r["cache_write_tokens"] for r in rows], [1, 0])
            system.close.assert_called_once()

    def session(self, message, failure):
        with tempfile.TemporaryDirectory() as work:
            with open(os.path.join(work, "org.json"), "w") as f:
                json.dump({"org": {"people": {"dario": {}}}}, f)
            cfg = dict(run_dir=work, exograph="exograph", acting_for="dario")
            with patch.object(systems.subprocess, "Popen") as start:
                def launch(*args, **kwargs):
                    if kwargs["stderr"] != systems.subprocess.DEVNULL:
                        kwargs["stderr"].write(message)
                    return process

                process = start.return_value
                process.returncode = 1
                process.stdin.flush.side_effect = failure
                process.stdout.readline.return_value = b""
                start.side_effect = launch
                return systems.ExographV2("digest-bot", cfg)

    def test_refusal_before_or_after_initialize_request(self):
        for failure in (None, BrokenPipeError()):
            with self.subTest(failure=failure):
                s = self.session(b"exograph: cannot start as agent:digest-bot: "
                                 b"agent:digest-bot may not act for person:dario\n", failure)
                self.assertEqual([t["name"] for t in s.tools()], ["status"])
                self.assertIn("refused", s.call("status", {}))

    def test_startup_failure_is_not_a_refusal(self):
        for message in (b"", b"exograph: could not open root\n",
                        b"exograph: cannot start as person:someone-else: unknown identity\n"):
            with self.subTest(message=message), self.assertRaises(RuntimeError):
                self.session(message, None)


class RecordedPath(unittest.TestCase):
    """Security review SC-7: result files recorded the question file's absolute path."""

    def test_a_set_in_the_repository_is_named_from_its_root(self):
        q = os.path.join(run.REPO, "eval", "compare", "sets", "set3-org.json")
        self.assertEqual(run.recorded_path(q, "/elsewhere/run"), "eval/compare/sets/set3-org.json")

    def test_a_set_in_the_run_directory_is_named_from_it(self):
        home = os.path.join(os.sep, "Users", "someone", "runs", "r1")
        got = run.recorded_path(os.path.join(home, "questions.json"), home, repo="/nowhere/repo")
        self.assertEqual(got, "<run dir>/questions.json")

    def test_any_other_path_keeps_only_its_file_name(self):
        q = os.path.join(os.sep, "Users", "someone", "Documents", "q.json")
        got = run.recorded_path(q, "/elsewhere/run", repo="/nowhere/repo")
        self.assertEqual(got, "q.json")
        self.assertNotIn("someone", got)

    def test_main_records_no_absolute_path(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")) as f:
            src = f.read()
        self.assertNotIn('"questions": qfile', src)


if __name__ == "__main__":
    unittest.main()
