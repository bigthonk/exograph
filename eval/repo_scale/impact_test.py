"""Offline checks of the repo-scale impact question. No binary needed."""

import unittest

import corpus
import impact
import run

VAULTS = {"org", "person/alex"}


def anchor(i, vault="org"):
    return {"kind": "anchor", "depth": 1, "from": {"vault": vault, "note": str(i)},
            "to": {"repo": corpus.repo_id(i), "path": "src/api.rs", "symbol": "quote_%03d" % i},
            "drift": {"drift": "changed", "head": corpus.CHANGED_HEADS[0]}}


def package(i, j):
    return {"kind": "package", "depth": 1, "from": {"repo": corpus.repo_id(i)}, "to": {"repo": corpus.repo_id(j)}}


def page(*edges, **extra):
    return dict({"edges": edges, "vaults": sorted(VAULTS), "more": False}, **extra)


class Server:
    def __init__(self, *pages):
        self.pages = iter(pages)
        self.requests = []

    def call(self, tool, args):
        self.requests.append((tool, args))
        body = next(self.pages)
        return body is not None, body, 0


class Impact(unittest.TestCase):
    def test_direct_only_misses_the_indirect_consumer(self):
        right, edges = impact.expected(8, False)
        owner, _ = impact.expected(8, True)
        decisions = corpus.decisions(8, ["0" * 40] * 8)
        self.assertEqual({d.number: right.get(("org", d.path)) for d in decisions},
                         {3: 0, 4: 1, 5: 2, 6: None, 7: 1})
        self.assertEqual(owner, {**right, ("person/sam", decisions[3].path): 1})
        self.assertIn((corpus.repo_id(4), corpus.repo_id(5)), edges)
        direct = {key: hops for key, hops in right.items() if hops <= 1}
        self.assertEqual(impact.score(direct, right),
                         dict(found=3, expected=4, missed=1, spurious=0, coverage=0.75))
        direct["org", "unrelated"] = 1
        self.assertEqual(impact.score(direct, right),
                         dict(found=4, expected=4, missed=1, spurious=1, coverage=0.75))

    def test_cycle_pages_and_duplicate_anchors(self):
        other = anchor(3)
        other["to"]["symbol"] = "settle"
        other["from"]["note"] = "another"
        server = Server(page(anchor(3), other, more=True, cursor="next"),
                        page(anchor(3), package(4, 3)), page(anchor(4), package(5, 4)),
                        page(anchor(5), package(4, 5)))
        found, edges, calls, stop = impact.walk(server, VAULTS, 4)
        self.assertEqual(found, {("org", "3"): 0, ("org", "4"): 1, ("org", "5"): 2})
        self.assertEqual((len(edges), calls, stop), (3, 4, "frontier_empty"))
        first = dict(repo=impact.START, kind=["package", "anchor"], depth=1, direction="in", limit=impact.PAGE)
        self.assertEqual(server.requests[:2], [("links", first), ("links", dict(first, cursor="next"))])
        self.assertNotIn("cursor", server.requests[2][1])

    def test_direct_control_stops_short_of_the_indirect_consumer(self):
        server = Server(page(anchor(3), package(4, 3)), page(anchor(4), package(5, 4)))
        found, _, calls, stop = impact.walk(server, VAULTS, 10, direct=True)
        self.assertEqual((calls, stop), (2, "depth"))
        self.assertEqual(found, {("org", "3"): 0, ("org", "4"): 1})

    def test_budget_is_enforced_even_when_the_last_note_was_already_seen(self):
        server = Server(page(anchor(3), more=True, cursor="next"))
        found, _, calls, stop = impact.walk(server, VAULTS, 1)
        self.assertEqual((calls, stop), (1, "budget"))
        self.assertEqual(impact.score(found, {("org", "3"): 0})["coverage"], 1)

    def test_missing_evidence_is_not_a_negative_answer(self):
        for body in (None, page(partial=[]), page(), page(more=True), page(dict(anchor(3), cut=True)),
                     page(dict(anchor(3), drift={"drift": "none"}))):
            with self.subTest(body=body):
                self.assertEqual(impact.walk(Server(body), VAULTS, 3)[2:], (1, "unavailable"))
        # An empty result for a reached leaf, with the correction verified, is legitimate.
        server = Server(page(anchor(3), package(4, 3)), page())
        self.assertEqual(impact.walk(server, VAULTS, 3)[2:], (2, "frontier_empty"))

    def test_scope_is_checked_even_on_a_later_page(self):
        for body in (page(anchor(3, "person/sam")), page(vaults=["org"])):
            server = Server(page(anchor(3), more=True, cursor="next"), body)
            with self.assertRaises(run.Failed) as error:
                impact.walk(server, VAULTS, 3)
            self.assertNotIn("sam", str(error.exception))


if __name__ == "__main__":
    unittest.main()
