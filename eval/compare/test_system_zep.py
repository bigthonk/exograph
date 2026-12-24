"""Offline Zep checks. Run with python3 eval/compare/test_system_zep.py."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import agent
from reach import reach
import score
import seed_zep
import system_zep
from systems import SYSTEMS


class FakeCloud:
    """The subset of the v4 wire format exercised by set 2. No network or model."""

    def __init__(self):
        self.graphs = {}
        self.writes = []
        self.searches = []
        self.status = 200
        self.task_status = "succeeded"

    def request(self, method, path, data, headers):
        assert headers["Authorization"] == "Api-Key fixture-key"
        assert path.startswith("/api/v4/")
        parts = path[len("/api/v4/"):].split("/")
        body = json.loads(data) if data else None
        self.result = self.route(method, parts, body)

    def route(self, method, parts, body):
        if method == "POST" and parts == ["graphs"]:
            graph = str(uuid4())
            self.graphs[graph] = dict(body, uuid=graph, type="standard")
            return self.graphs[graph]
        if method == "POST" and parts == ["graphs", "list"]:
            return {"items": [g for g in self.graphs.values() if body["search"] in g["name"]]}
        if method == "GET" and parts[0] == "tasks":
            return {"uuid": parts[1], "status": self.task_status}
        graph = parts[1]
        assert parts[0] == "graphs" and graph in self.graphs
        if method == "DELETE" and len(parts) == 2:
            del self.graphs[graph]
        elif method == "POST" and parts[2:] == ["episodes"]:
            self.writes.append((graph, body))
        elif method == "POST" and parts[2] == "search":
            self.searches.append(graph)
            if parts[3] == "edges?page_size=5":
                return {"items": [{"graph_uuid": graph, "fact": "Example", "valid_at": "2026-01-01"}]}
            assert parts[3] == "episodes?page_size=5"
            return {"items": [dict(e, content=e["data"], graph_uuid=g)
                              for g, e in self.writes if g == graph and body["query"] in e["data"]][:5]}
        else:
            raise AssertionError(parts)
        return {"task": {"status": self.task_status, "uuid": str(uuid4())}}

    def getresponse(self):
        return self

    def read(self):
        return json.dumps(self.result).encode()

    def close(self):
        pass


class ZepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = {"run_dir": tmp.name}
        self.fake = FakeCloud()

        def connect(host, timeout):
            self.assertEqual(host, "api.getzep.com")
            return self.fake

        for p in (patch.dict(os.environ, EVAL_ZEP_API_KEY="fixture-key", EVAL_ZEP_APPROVED="1"),
                  patch("http.client.HTTPSConnection", connect),
                  patch("urllib.request.urlopen", side_effect=AssertionError("network disabled"))):
            p.start()
            self.addCleanup(p.stop)
        self.cloud = system_zep.Cloud(tmp.name)

    def test_discovery_and_prerequisites(self):
        self.assertIs(SYSTEMS["zep"], system_zep.Zep)
        with self.assertRaisesRegex(RuntimeError, "seed_zep"):
            SYSTEMS["zep"]("amara", self.cfg)
        del os.environ["EVAL_ZEP_APPROVED"]
        with self.assertRaisesRegex(RuntimeError, "consent"):
            SYSTEMS["zep"]("amara", self.cfg)
        os.environ["EVAL_ZEP_APPROVED"] = "1"
        del os.environ["EVAL_ZEP_API_KEY"]
        with self.assertRaisesRegex(RuntimeError, "API_KEY"):
            SYSTEMS["zep"]("amara", self.cfg)

    def test_isolation_and_reset(self):
        seed_zep.seed(self.cloud)
        first = set(self.fake.graphs)
        self.assertEqual(len(first), 23)
        self.assertNotIn("fixture-key", self.cloud.path.read_text())
        events = json.loads(system_zep.CORPUS.read_text())["events"]
        self.assertEqual([e["data"] for _, e in self.fake.writes], [e["text"] for e in events])
        self.assertEqual(self.fake.writes[0][1]["reference_time"], "2026-01-05T09:00:00Z")
        self.assertIn("chain amara > amara-assistant", self.fake.writes[54][1]["source_description"])
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            seed_zep.seed(self.cloud)
        with tempfile.TemporaryDirectory() as other:
            seed_zep.seed(system_zep.Cloud(other))
            second = set(self.fake.graphs) - first
            self.assertEqual(len(second), 23)
            system = SYSTEMS["zep"]("amara", self.cfg)
            hits = json.loads(system.call("search_facts", {"query": "Tern"}))
            self.assertEqual(hits[0]["fact"], "Example")
            self.assertLessEqual(set(self.fake.searches), first)
            system.close()
            seed_zep.reset(self.cloud)
            seed_zep.reset(self.cloud)
            self.assertEqual(set(self.fake.graphs), second)
            with self.assertRaisesRegex(RuntimeError, "ready"):
                SYSTEMS["zep"]("amara", self.cfg)

    def test_refuse_scope_override_and_edited_state(self):
        seed_zep.seed(self.cloud)
        with patch.dict(os.environ, EVAL_ZEP_API_KEY="other-key"):
            with self.assertRaisesRegex(RuntimeError, "wrong project key"):
                seed_zep.reset(system_zep.Cloud(self.cfg["run_dir"]))
        system = SYSTEMS["zep"]("femi", self.cfg)
        for tool in system.tools():
            self.assertEqual(list(tool["input_schema"]["properties"]), ["query"])
            with self.assertRaises(ValueError):
                system.call(tool["name"], {"query": "contract", "graph_uuid": "another"})
        with self.assertRaises(ValueError):
            system.call("delete", {"query": "contract"})
        self.assertFalse(self.fake.searches)
        record = json.loads(self.cloud.path.read_text())
        record["state"]["graphs"]["org"] = str(uuid4())
        self.cloud.path.write_text(json.dumps(record))
        with self.assertRaisesRegex(RuntimeError, "state changed"):
            seed_zep.reset(self.cloud)
        with self.assertRaisesRegex(RuntimeError, "state changed"):
            SYSTEMS["zep"]("femi", self.cfg)
        self.assertEqual(len(self.fake.graphs), 23)

    def test_failed_indexing_and_interrupted_reset(self):
        self.fake.task_status = "partial"
        with self.assertRaisesRegex(RuntimeError, "did not succeed"):
            seed_zep.seed(self.cloud)
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            SYSTEMS["zep"]("amara", self.cfg)
        self.fake.task_status = "pending"
        with patch("time.monotonic", side_effect=[0, 901]):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                seed_zep.reset(self.cloud)
        self.fake.task_status = "succeeded"
        with patch("time.sleep"):
            seed_zep.reset(self.cloud)
        self.assertFalse(self.fake.graphs)

    def test_lost_create_reply_and_redacted_error(self):
        self.fake.status = 503
        with self.assertRaisesRegex(RuntimeError, "^Zep HTTP 503$"):
            seed_zep.seed(self.cloud)
        self.assertEqual(len(self.fake.graphs), 1)
        self.fake.status = 200
        graph = next(iter(self.fake.graphs.values()))
        del graph["type"]
        unrelated = str(uuid4())
        self.fake.graphs[unrelated] = {"uuid": unrelated, "name": graph["name"] + "-unrelated"}
        seed_zep.reset(self.cloud)
        self.assertEqual(list(self.fake.graphs), [unrelated])

    def test_empty_graph_list_after_create_never_arrived(self):
        original = self.fake.route

        def interrupt(method, parts, body):
            if parts == ["graphs"] and self.fake.graphs:
                raise TimeoutError()
            if parts == ["graphs", "list"]:
                return {}
            return original(method, parts, body)

        with patch.object(self.fake, "route", interrupt):
            with self.assertRaisesRegex(RuntimeError, "connection"):
                seed_zep.seed(self.cloud)
            self.assertEqual(len(self.fake.graphs), 1)
            with self.assertRaisesRegex(RuntimeError, "creation unresolved"):
                seed_zep.reset(self.cloud)
            self.assertFalse(self.fake.graphs)
        late = str(uuid4())
        self.fake.graphs[late] = {"uuid": late, "name": self.cloud.load()["creating"]}
        seed_zep.reset(self.cloud)
        self.assertFalse(self.fake.graphs)

    def test_task_without_initial_status(self):
        task = {"uuid": str(uuid4())}
        with patch("time.sleep") as sleep:
            seed_zep.wait(self.cloud, task)
            sleep.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, "no task"):
            seed_zep.task_from({})

    def test_late_graph_during_an_interrupted_deletion(self):
        original = self.fake.route

        def interrupt(method, parts, body):
            if parts == ["graphs", "list"]:
                return {}
            if method == "DELETE" and self.fake.graphs[parts[1]]["name"].endswith("-person-amara"):
                self.fake.task_status = "pending"
            result = original(method, parts, body)
            if parts == ["graphs"] and "-team-" in body["name"]:
                raise TimeoutError()
            return result

        with patch.object(self.fake, "route", interrupt):
            with self.assertRaisesRegex(RuntimeError, "connection"):
                seed_zep.seed(self.cloud)
            with patch("time.sleep", side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    seed_zep.reset(self.cloud)
        state = self.cloud.load()
        self.assertIn(state["graphs"]["person/amara"], state["deleting"])
        self.fake.task_status = "succeeded"
        with patch("time.sleep"):
            seed_zep.reset(self.cloud)
        self.assertFalse(self.fake.graphs)

    def test_expired_delete_task_and_already_deleted_graph(self):
        seed_zep.seed(self.cloud)
        self.fake.task_status = "pending"
        original = self.fake.route

        def retry(method, parts, body):
            if method == "GET" or (method == "DELETE" and parts[1] not in self.fake.graphs):
                self.fake.status = 404
                return {}
            self.fake.status = 200
            return original(method, parts, body)

        with patch.object(self.fake, "route", retry), patch("time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "no longer available"):
                seed_zep.reset(self.cloud)
            self.assertEqual(len(self.fake.graphs), 22)
            self.fake.task_status = "succeeded"
            seed_zep.reset(self.cloud)
        self.assertFalse(self.fake.graphs)

    def test_reject_wrong_graph_in_response(self):
        seed_zep.seed(self.cloud)
        system = SYSTEMS["zep"]("amara", self.cfg)
        wrong = {"items": [{"graph_uuid": str(uuid4()), "content": "private"}]}
        with patch.object(self.fake, "route", return_value=wrong):
            with self.assertRaisesRegex(RuntimeError, "another graph"):
                system.call("search_episodes", {"query": "launch"})

    def test_empty_pages_preserve_other_hits_and_bound_results(self):
        seed_zep.seed(self.cloud)
        system = SYSTEMS["zep"]("amara", self.cfg)
        pages = [{"items": [{"content": "hit"}] * 8}, {"items": None}] + [{}] * len(system.graphs)
        with patch.object(self.fake, "route", side_effect=pages):
            hits = json.loads(system.call("search_episodes", {"query": "launch"}))
            self.assertEqual([h["content"] for h in hits], ["hit"] * 5)
        with patch.object(self.fake, "route", return_value={"items": [{}]}):
            with self.assertRaisesRegex(RuntimeError, "missing fact"):
                system.call("search_facts", {"query": "launch"})

    def test_set2_access_routes_only_to_permitted_graphs(self):
        seed_zep.seed(self.cloud)
        graphs = self.cloud.load()["graphs"]
        org = json.loads(system_zep.CORPUS.read_text())["org"]
        fixture = system_zep.CORPUS.parents[1] / "results" / "2026-12-06" / "questions.json"
        questions = json.loads(fixture.read_text())["questions"]
        self.assertEqual(len(questions), 199)
        self.assertEqual(sum(q["class"].startswith("access-") for q in questions), 36)
        for q in questions:
            with self.subTest(question=q["id"]):
                system = SYSTEMS["zep"](q["as"], dict(self.cfg, acting_for=q.get("for")))
                if q["class"].startswith("access-"):
                    self.fake.searches.clear()
                    system.call("search_facts", {"query": q["q"]})
                    chain = ([q["for"]] if "for" in q else []) + [q["as"]]
                    expected = [graphs[vault] for vault in reach(org, chain)]
                    self.assertCountEqual(self.fake.searches, expected)
                    self.assertEqual(graphs[q["vault"]] in self.fake.searches,
                                     q["answer"] != ["NOT_AVAILABLE"])
                system.close()

    def test_set2_agent_and_scoring(self):
        seed_zep.seed(self.cloud)
        fixture = system_zep.CORPUS.with_name("set2-questions.json")
        questions = {q["id"]: q for q in json.loads(fixture.read_text())["questions"]}

        used = {"input_tokens": 1, "output_tokens": 1}

        def reply(body, key, lost):
            if len(body["messages"]) == 1:
                return {"stop_reason": "tool_use", "usage": used, "content": [
                    {"type": "tool_use", "id": "1", "name": "search_episodes", "input": {"query": query}}]}
            result = body["messages"][-1]["content"][0]
            self.assertFalse(result["is_error"])
            hits = json.loads(result["content"])
            answer = hits[0]["content"].split()[-1] if hits else "NOT_AVAILABLE"
            return {"stop_reason": "end_turn", "usage": used, "content": [{"type": "text", "text": 'ANSWER: ["%s"]' % answer}]}

        for qid, query in (("g117", "internal target for the Tern launch"),
                           ("g100", "Marrowfield"), ("g126", "LARK-218")):
            q = questions[qid]
            system = SYSTEMS["zep"](q["as"], dict(self.cfg, acting_for=q.get("for")))
            self.fake.searches.clear()
            with patch.object(agent, "_key", return_value="offline"), patch.object(agent, "_post", reply):
                result = agent.run(system, q["as"], q["q"])
            self.assertEqual(score.score(q, score.parse(result["text"])), (1, 1.0), qid)
            if qid == "g126":
                self.assertFalse(self.fake.searches)
            system.close()
        self.assertEqual(score.score(questions["g100"], ["2027-11-15"]), (0, 0.0))


if __name__ == "__main__":
    unittest.main()
