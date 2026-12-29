"""Use the portable release build by default, or set EXOGRAPH_BINARY to another build."""
import copy
import unittest

import revert


class RevertTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = revert.run(revert.BINARY)

    def test_each_revision(self):
        for name, row in self.rows.items():
            with self.subTest(name=name):
                self.assertTrue(all(row["scores"].values()), row)
        for name, attempts, policy, repair in [
            ("adoption", 5, "active", "dispatch.py"),
            ("implementation", 2, "active", "none"),
            ("revert", 5, "active", "dispatch.py"),
            ("withdrawal", 5, "withdrawn", "none"),
        ]:
            answer = self.rows[name]["answer"]
            self.assertEqual((answer["code"]["attempts"], answer["policy"]["state"], answer["repair"]),
                             (attempts, policy, repair))
        self.assertEqual(self.rows["revert"]["history_only"], "withdrawn")
        self.assertFalse(self.rows["revert"]["history_correct"])
        self.assertEqual(sum(row.get("history_correct", False) for row in self.rows.values()), 2)
        self.assertEqual(self.rows["revert"]["answer"]["code"], self.rows["withdrawal"]["answer"]["code"])
        self.assertEqual(len(self.rows["withdrawal"]["answer"]["policy"]["cites"]), 2)
        self.assertEqual(self.rows["rebuild"]["answer"], self.rows["revert"]["answer"])

    def test_no_evidence_is_not_a_negative(self):
        for name in ("restricted", "source missing", "source changed"):
            answer = self.rows[name]["answer"]
            self.assertEqual(answer["policy"], {"state": "unknown", "cites": []})
            self.assertEqual(answer["code"]["attempts"], 5)
            self.assertEqual(answer["repair"], "unknown")
        for name in ("force replaced", "unavailable"):
            answer = self.rows[name]["answer"]
            self.assertEqual(answer["code"], {"attempts": "unknown"})
            self.assertEqual(answer["repair"], "unknown")
        self.assertEqual(self.rows["force replaced"]["answer"]["policy"],
                         self.rows["withdrawal"]["answer"]["policy"])
        self.assertEqual(self.rows["unavailable"]["answer"]["policy"],
                         self.rows["revert"]["answer"]["policy"])

    def test_citations_score_on_their_own_axis(self):
        right = self.rows["withdrawal"]["answer"]
        for axis, field in [("code", "commit"), ("code", "lines"), ("policy", "line_id"),
                            ("policy", "lines"), ("policy", "source"), ("policy", "vault"),
                            ("policy", "checksum")]:
            with self.subTest(axis=axis, field=field):
                wrong = copy.deepcopy(right)
                if axis == "code":
                    wrong[axis]["loc"][field] = None
                else:
                    wrong[axis]["cites"][-1][field] = None
                scores = revert.score(wrong, right)
                self.assertEqual([key for key, ok in scores.items() if not ok], [axis])
        self.assertEqual(revert.score(dict(right, repair="dispatch.py"), right),
                         {"code": True, "policy": True, "repair": False})


if __name__ == "__main__":
    unittest.main()
