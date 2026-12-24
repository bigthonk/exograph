"""Offline set 2 checks. Run with python3 eval/compare/test_system_mem0.py."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score
import seed_mem0
from systems import SYSTEMS


class LocalMemory:
    """Stand in for the SDK only. Keep the real child process, seeder and access checks."""

    def __init__(self):
        if ("OPENAI_API_KEY" in os.environ or os.environ["MEM0_TELEMETRY"] != "false"
                or os.environ["HF_HUB_OFFLINE"] != "1" or Path(os.environ["HOME"]) != Path.cwd()):
            raise RuntimeError("expected an isolated worker")
        self.vector_store = SimpleNamespace(client=self)
        self.collection_name = "mem0"
        Path("vectors").mkdir(exist_ok=True)
        self.path = Path("vectors/rows")
        self.rows = [json.loads(line) for line in self.path.read_text().splitlines()] if self.path.exists() else []

    def add(self, text, *, user_id, metadata, infer):
        if infer or user_id != "set2":
            raise AssertionError("expected verbatim local writes")
        row = {"user_id": user_id, "memory": text, "metadata": metadata, "vector": [len(text), 1.0]}
        self.rows.append(row)
        with self.path.open("a") as out:
            print(json.dumps(row), file=out)
        return {"results": [row]}

    def search(self, query, *, filters, top_k):
        if query == "simulate SDK error":
            raise ValueError("private diagnostic")
        if query == "simulate wrong user":
            return {"results": [{"user_id": "other", "metadata": {"vault": "org"}, "memory": "hidden"}]}
        hits = [r for r in self.rows if r["user_id"] == filters["user_id"]
                and r["metadata"]["vault"] in filters["vault"]["in"]
                and query in r["memory"]]
        return {"results": hits[:top_k]}

    def count(self, collection):
        return SimpleNamespace(count=len(self.rows))

    def scroll(self, collection, *, limit, offset, with_payload, with_vectors):
        start = offset or 0
        points = [SimpleNamespace(payload={k: v for k, v in r.items() if k != "vector"}, vector=r["vector"]) for r in self.rows[start:start + limit]]
        return points, start + limit if start + limit < len(self.rows) else None

    def close(self):
        pass


class Mem0Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = {"run_dir": tmp.name}
        shutil.copyfile(HERE / "sets/set2-org.json", self.root / "org.json")
        # Run this module as the isolated worker and substitute LocalMemory there.
        for change in (patch.object(seed_mem0, "__file__", str(Path(__file__).resolve())),
                       patch.dict(os.environ, {"OPENAI_API_KEY": "must-not-be-inherited"})):
            change.start()
            self.addCleanup(change.stop)

    def test_seed_reset_and_stale_corpus(self):
        with self.assertRaisesRegex(RuntimeError, "seed_mem0.py"):
            SYSTEMS["mem0"]("amara", self.cfg)
        summary = seed_mem0.seed(self.root)
        self.assertEqual((summary["events"], summary["count"]), (529, 547))
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            seed_mem0.seed(self.root)
        model = json.loads((self.root / "org.json").read_bytes())
        model["events"] = []
        (self.root / "org.json").write_text(json.dumps(model))
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            SYSTEMS["mem0"]("amara", self.cfg)
        shutil.rmtree(self.root / "mem0")
        self.assertEqual(seed_mem0.seed(self.root)["count"], 18)
        system = SYSTEMS["mem0"]("amara", self.cfg)
        self.addCleanup(system.close)
        self.assertEqual(system.call("search_memory", {"query": "LARK-263"}), "[]")

    def test_the_result_file_names_the_versions_and_the_store(self):
        seed_mem0.seed(self.root)
        about = lambda: (lambda s: (s.about(), s.close()))(SYSTEMS["mem0"]("amara", self.cfg))[0]
        first = about()
        self.assertEqual(first["versions"], {**seed_mem0.PACKAGES, **seed_mem0.REVISIONS})
        self.assertGreater(first["setup"]["seconds"], 0)
        shutil.rmtree(self.root / "mem0")
        seed_mem0.seed(self.root)
        self.assertEqual(about()["inputs"], first["inputs"])  # the same store again
        # One record or one vector edited, the count and the summary as they were.
        rows = self.root / "mem0" / "vectors" / "rows"
        whole = rows.read_text().splitlines()
        for change in ({"memory": "LARK-1 is closed"}, {"vector": [0, 0.5]}, {"metadata": {"vault": "person/amara"}}):
            for at in (0, len(whole) - 1):  # on the first page and on the last
                rows.write_text("\n".join(whole[:at] + [json.dumps(dict(json.loads(whole[at]), **change))] + whole[at + 1:]) + "\n")
                with self.assertRaisesRegex(RuntimeError, "not the one that was seeded"):
                    about()
        rows.write_text("\n".join(whole) + "\n")
        about()

    def test_set2_scores_from_visible_records(self):
        seed_mem0.seed(self.root)
        questions = json.loads((HERE / "sets/set2-questions.json").read_bytes())["questions"]
        by_id = {q["id"]: q for q in questions}
        # Answer from retrieved text or provenance, never from the fixture's answer or refs.
        for qid, query in [("g117", "internal target for the Tern launch"),
                           ("g099", "own estimate for the Kestrel Batch launch"),
                           ("g126", "LARK-218"), ("g035", "Wren Mobile launch is targeted for 2027-04-21")]:
            with self.subTest(qid=qid):
                q = by_id[qid]
                system = SYSTEMS["mem0"](q["as"], dict(self.cfg, acting_for=q.get("for")))
                try:
                    hits = json.loads(system.call("search_memory", {"query": query}))
                finally:
                    system.close()
                if qid == "g035":
                    answer = hits[0]["metadata"]["chain"]
                    self.assertEqual(score.score(q, answer[:1]), (0, 0.5))
                else:
                    answer = [hits[0]["memory"].split()[-1] if hits else "NOT_AVAILABLE"]
                given = score.parse("ANSWER: " + json.dumps(answer))
                self.assertEqual(score.score(q, given), (1, 1.0))

    def test_only_search_and_no_filter_override(self):
        seed_mem0.seed(self.root)
        system = SYSTEMS["mem0"]("hana", self.cfg)
        self.addCleanup(system.close)
        self.assertEqual([tool["name"] for tool in system.tools()], ["search_memory"])
        for args in ({"query": "x", "filters": {}}, {"query": "x", "user_id": "goran"},
                     {"query": " "}, {"query": ["x"]}):
            with self.assertRaises(ValueError):
                system.call("search_memory", args)
        with self.assertRaises(ValueError):
            system.call("delete_all", {})
        with self.assertRaisesRegex(RuntimeError, "^Mem0 search failed: ValueError$"):
            system.call("search_memory", {"query": "simulate SDK error"})
        with self.assertRaisesRegex(RuntimeError, "^Mem0 denied an out-of-scope result$"):
            system.call("search_memory", {"query": "simulate wrong user"})
        hits = json.loads(system.call("search_memory", {"query": "LARK-263"}))
        event = next(h for h in hits if h["metadata"]["event_id"] == "x288")
        self.assertEqual(event["metadata"]["supersedes"], "x197")
        self.assertNotIn("slot", event["metadata"])
        self.assertNotIn("value", event["metadata"])

    def test_refused_delegation_cannot_fall_back_to_agent_access(self):
        seed_mem0.seed(self.root)
        for acting_for, allowed in [(None, True), ("amara", True), ("goran", False)]:
            system = SYSTEMS["mem0"]("amara-assistant", dict(self.cfg, acting_for=acting_for))
            try:
                hits = json.loads(system.call("search_memory", {"query": "LARK-218"}))
                self.assertEqual(bool(hits), allowed)
            finally:
                system.close()

    def test_crashed_worker_can_be_retried_and_closed(self):
        seed_mem0.seed(self.root)
        system = SYSTEMS["mem0"]("amara", self.cfg)
        try:
            system.process.kill()
            system.process.wait(timeout=10)
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "worker exited"):
                    system.call("search_memory", {"query": "LARK-218"})
        finally:
            system.close()
        self.assertTrue(system.process.stdout.closed)
        self.assertTrue(system.process.stdin.closed)

    def test_stalled_worker_is_reaped(self):
        seed_mem0.seed(self.root)
        system = SYSTEMS["mem0"]("amara", self.cfg)
        self.addCleanup(system.close)
        with patch("system_mem0.select.select", return_value=([], [], [])):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                system.call("search_memory", {"query": "LARK-218"})
        self.assertIsNotNone(system.process.returncode)

    def test_backend_leak_is_rejected(self):
        memory = Mock()
        self.assertEqual(seed_mem0.search(memory, [], "x"), [])
        memory.search.assert_not_called()
        memory.search.return_value = {"results": [{"user_id": "set2", "metadata": {"vault": "person/goran"}}]}
        with self.assertRaisesRegex(RuntimeError, "out-of-scope"):
            seed_mem0.search(memory, ["org"], "x")

    def test_missing_dependencies_and_cache(self):
        from importlib.metadata import PackageNotFoundError
        with patch("importlib.metadata.version", side_effect=PackageNotFoundError):
            with self.assertRaisesRegex(RuntimeError, "mem0ai=="):
                seed_mem0.open_memory()
        with patch("importlib.metadata.version", side_effect=seed_mem0.PACKAGES.get), \
                patch.dict(os.environ, {"FASTEMBED_CACHE_PATH": str(self.root)}):
            with self.assertRaisesRegex(RuntimeError, "revision"):
                seed_mem0.open_memory()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        seed_mem0.open_memory = LocalMemory
        seed_mem0.serve(sys.argv[2])
    else:
        unittest.main()
