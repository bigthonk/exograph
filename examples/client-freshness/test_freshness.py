"""Negative controls based on eval/freshness. No server needed."""

from copy import deepcopy
import fnmatch
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
import time
import unittest

from freshness import check, check_answer

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval/freshness"))
from freshness_test import corrected  # noqa: E402
from decision import Decision, NOTE, SOURCE, SOURCE_PATH, append_args, checksum  # noqa: E402

OLD = checksum(b"earlier")


def cited_timetable():
    """Use the evaluator's correction with source tokens in the actual bytes."""
    data, previous = b"", None
    for i in range(3):
        obs, = append_args(i, previous)["observations"]
        text = (f"[{obs['category']}] {obs['text']} #stated (by:ana 2026-12-01) "
                f"src:[[Dispatch]] @m{i + 1} ({obs['date']})")
        data += f"- {text}\n".encode()
        written = dict(line=i + 1, line_id=sha256(text.encode()).hexdigest()[:12])
        ack = dict(NOTE, checksum=checksum(data), written=[written])
        previous = Decision(data, ack, previous)
    return previous


def fixture(d=None):
    d = d or cited_timetable()
    old, _, new = d.locations
    ack = dict(d.note, written=[dict(line=3, line_id=new["line_id"])])
    lines = [dict(loc=loc, category="decision", sources=[dict(target="Dispatch", resolved=True)],
                  pointers=[]) for loc in d.locations]
    lines[0]["superseded_by"] = [new]
    lines[2].update(category="supersedes", pointers=[
        dict(type="supersedes", line_id=old["line_id"], target="Schedule", resolved=True)])
    read = dict(loc=d.note, text=d.text, lines=lines, truncated=False,
                superseded=[dict(line=1, by=[new])])
    hits = [dict(scope="notes", loc=line["loc"], line=line, text=[quote])
            for line, quote in zip(lines, d.quotes)]
    hits[0]["superseded_by"] = [new]
    source = dict(vault="org", note=SOURCE_PATH, checksum=checksum(SOURCE.encode()))
    edges = [{"kind": "relation", "name": "src", "from": loc, "to": source}
             for loc in d.locations]
    edges.append({"kind": "relation", "name": "supersedes", "from": new, "to": old})
    answers = dict(read=read, search=dict(hits=hits, more=False),
                   links=dict(edges=edges, more=False))
    for tool, body in answers.items():
        body["vaults"] = ["org"]
        assert d.correct(tool, body)
    # Wire replies don't share nested objects.
    return ack, json.loads(json.dumps(answers))


class Freshness(unittest.TestCase):
    def setUp(self):
        self.ack, self.answers = fixture()

    def once(self):
        return check(lambda tool, args: (True, self.answers[tool]), self.ack, attempts=1)

    def test_one_round(self):
        result = self.once()
        self.assertEqual(result["status"], "fresh")
        expected = {tool: [self.ack["checksum"]] for tool in self.answers}
        self.assertEqual(result["observed"], expected)
        self.assertEqual(result["attempts"], 1)
        self.assertGreaterEqual(result["elapsed_ms"], 0)

    def test_one_old_location_poisons_the_round(self):
        for tool, path in [
            ("read", ("loc",)), ("read", ("lines", 0, "loc")),
            ("read", ("superseded", 0, "by", 0)),
            ("search", ("hits", 0, "loc")), ("search", ("hits", 1, "line", "loc")),
            ("search", ("hits", 0, "superseded_by", 0)),
            ("links", ("edges", 0, "from")), ("links", ("edges", -1, "to")),
        ]:
            with self.subTest(tool=tool, path=path):
                loc = self.answers[tool]
                for key in path:
                    loc = loc[key]
                loc["checksum"] = OLD
                result = self.once()
                self.assertEqual(result["status"], "stale")
                self.assertIn(OLD, result["observed"][tool])
                loc["checksum"] = self.ack["checksum"]

    def test_successes_never_accumulate(self):
        calls = []

        def call(tool, args):
            calls.append(tool)
            if tool == "search":
                self.assertEqual(args["scope"], ["notes"])
                self.assertEqual(args["vault"], ["org"])
                self.assertEqual(args["path"], NOTE["note"])
            else:
                self.assertEqual({k: args[k] for k in NOTE}, NOTE)
            body = deepcopy(self.answers[tool])
            # As in eval/freshness, only replies 1, 2 and 6 are current.
            if len(calls) == 3:
                body["edges"][-1]["to"]["checksum"] = OLD
            if len(calls) == 4:
                body["loc"]["checksum"] = OLD
            if len(calls) == 5:
                body["hits"][0]["loc"]["checksum"] = OLD
            return True, body

        self.assertEqual(check(call, self.ack, attempts=2)["status"], "stale")
        self.assertEqual(calls, ["read", "search", "links"] * 2)

    def test_current_checksum_alone_cannot_prove_correction(self):
        for mutate in [
            lambda a: a["read"].pop("superseded"),
            lambda a: a["read"]["lines"][0].pop("superseded_by"),
            lambda a: a["read"].update(text="old"),
            lambda a: a["search"]["hits"][0].pop("superseded_by"),
            lambda a: a["search"]["hits"][-1].update(text=["old"]),
            lambda a: a["search"]["hits"].pop(),
            lambda a: a["links"]["edges"].pop(),
            lambda a: a["links"]["edges"].pop(0),
            lambda a: a["links"]["edges"][0]["to"].update(note="sources/other.md"),
            lambda a: a["links"]["edges"][-1]["to"].update(line_id="0" * 12),
            lambda a: a["links"]["edges"][0]["from"].update(vault="person/other"),
        ]:
            with self.subTest(mutate=mutate):
                _, self.answers = fixture()
                mutate(self.answers)
                self.assertNotEqual(self.once()["status"], "fresh")
        self.ack["written"][0]["line_id"] = "0" * 12
        _, self.answers = fixture()
        self.assertNotEqual(self.once()["status"], "fresh")

    def test_index_invents_citations_missing_from_the_bytes(self):
        self.ack, self.answers = fixture(corrected())
        self.assertEqual(self.once()["status"], "unknown")

    def test_dropped_endorsement_or_contradiction(self):
        for category in ("endorsed", "contradiction"):
            with self.subTest(category=category):
                self.ack, self.answers = fixture()
                read = self.answers["read"]
                hits = self.answers["search"]["hits"]
                edges = self.answers["links"]["edges"]
                # A different review replaces the correction in the fixture.
                # Omit its pointer and edge, retaining the real citation.
                read.pop("superseded")
                read["lines"][0].pop("superseded_by")
                hits[0].pop("superseded_by")
                edges.pop()
                last = read["lines"][-1]
                last.update(category=category, pointers=[])
                read["text"] = read["text"].replace("[supersedes]", f"[{category}]")
                quote = read["text"].splitlines()[-1]
                digest = checksum(read["text"].encode())
                line_id = sha256(quote[2:].encode()).hexdigest()[:12]
                self.ack.update(checksum=digest, written=[dict(line=3, line_id=line_id)])
                read["loc"]["checksum"] = digest
                last["loc"]["line_id"] = line_id
                hits[-1]["text"] = [quote]
                for line, hit, edge in zip(read["lines"], hits, edges):
                    line["loc"]["checksum"] = digest
                    hit.update(line=line, loc=line["loc"])
                    edge["from"] = line["loc"]
                self.assertEqual(self.once()["status"], "unknown")

    def test_no_time_for_retry_keeps_completed_result(self):
        def call(tool, args):
            return False, {"error": {"code": "not_indexed"}}

        result = check(call, self.ack, timeout=0.25)
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["reason"], "not_indexed")

    def test_incomplete_or_missing_is_unknown(self):
        for tool, fields in [
            ("read", dict(truncated=True)), ("read", dict(lines=[])),
            ("search", dict(hits=[])), ("search", dict(more=True)),
            ("search", dict(unindexed={"notes": True})), ("search", dict(partial=[{}])),
            ("links", dict(edges=[])), ("links", dict(cut=True)),
        ]:
            with self.subTest(tool=tool, fields=fields):
                _, self.answers = fixture()
                self.answers[tool].update(fields)
                self.assertEqual(self.once()["status"], "unknown")

    def test_source_revisions_are_separate_and_private(self):
        edges = self.answers["links"]["edges"]
        digest = edges[0]["to"]["checksum"]
        self.assertNotIn(digest, json.dumps(self.once()))
        edges[0]["to"]["checksum"] = OLD
        result = self.once()
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn(OLD, json.dumps(result))

    def test_wrong_vault_and_transport_failure_stop_immediately(self):
        def broken(tool, args):
            raise OSError("sensitive")

        for call, reason in [(broken, "transport"),
                             (lambda *_: (True, dict(vaults=[])), "vault_unavailable")]:
            report = check(call, self.ack)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(report["attempts"], 1)
            self.assertEqual(report["reason"], reason)
            self.assertNotIn("sensitive", json.dumps(report))

    def test_bad_budgets_never_probe(self):
        for options in [dict(timeout=float("nan")), dict(timeout=0),
                        dict(timeout=True), dict(timeout="5"),
                        dict(attempts=0), dict(attempts=101), dict(attempts=1.5)]:
            with self.assertRaises(ValueError):
                check(self.fail, self.ack, **options)

    def test_no_access_inference_or_error_details(self):
        for code, status in [("refused", "unknown"), ("not_found", "unknown"),
                             ("not_indexed", "stale"), ("internal", "unknown")]:
            calls = []

            def call(tool, args):
                calls.append(tool)
                return False, {"error": {"code": code, "message": "sensitive"}}

            result = check(call, self.ack, attempts=2)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["reason"], code)
            self.assertNotIn("sensitive", json.dumps(result))
            if code in ("refused", "internal"):
                self.assertEqual(calls, ["read"])

    def test_recover_on_a_complete_round(self):
        calls = []

        def call(tool, args):
            calls.append(tool)
            if len(calls) == 1:
                return False, {"error": {"code": "not_indexed"}}
            return True, self.answers[tool]

        result = check(call, self.ack, attempts=2)
        self.assertEqual(result["status"], "fresh")
        self.assertEqual(calls, ["read", "read", "search", "links"])

    def test_bad_reference_never_probes(self):
        for fields in [dict(vault="team/*"), dict(note="*.md"), dict(written=[]),
                       dict(checksum=""), dict(written=[{}]), dict(unresolved=[{}]),
                       dict(note="../schedule.md"), dict(written=self.ack["written"] * 2),
                       dict(cut=True)]:
            calls = []
            result = check(lambda *args: calls.append(args), dict(self.ack, **fields))
            self.assertEqual(result["status"], "unknown")
            self.assertEqual(calls, [])

    def test_hung_call_does_not_receive_a_new_budget(self):
        release = threading.Event()
        calls = []

        def call(tool, args):
            calls.append(tool)
            if tool == "links":
                release.wait(5)
            return True, self.answers[tool]

        start = time.monotonic()
        try:
            result = check(call, self.ack, timeout=0.15)
        finally:
            release.set()
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(calls, ["read", "search", "links"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "deadline")


class SyntheticVault:
    """In-memory multi-note fixture answering read, search and links."""

    def __init__(self, vault="org"):
        self.vault = vault
        self.vaults = [vault]
        self.notes = {}
        self.source_checksum = checksum(SOURCE.encode())

    def add_note(self, path, title, lines):
        raw = [f"---\ntitle: {title}\ntype: project\n---\n"]
        meta = []
        for idx, item in enumerate(lines, 1):
            line_num = idx + 4
            body = f"[{item['category']}] {item['text']} #stated (by:ana 2026-12-01)"
            if item.get("sources"):
                body += "".join(f" src:[[{s}]]" for s in item["sources"])
            body += " (2026-12-01)"
            raw.append(f"- {body}\n")
            meta.append(dict(
                line=line_num,
                line_id=sha256(body.encode()).hexdigest()[:12],
                category=item["category"],
                quote=f"- {body}",
                sources=item.get("sources", []),
                supersedes=item.get("supersedes", []),
                other_rels=item.get("other_rels", []),
            ))
        text = "".join(raw)
        digest = checksum(text.encode())
        self.notes[path] = dict(title=title, text=text, checksum=digest, lines=meta)
        return self.notes[path]

    def line_loc(self, path, line_index=0):
        note = self.notes[path]
        m = note["lines"][line_index]
        return dict(vault=self.vault, note=path, checksum=note["checksum"],
                    lines=[m["line"], m["line"]], line_id=m["line_id"])

    def _incoming_for(self, target_path, line_id=None):
        edges = []
        target_note = self.notes[target_path]
        # Portable links names the first location for a repeated id. The read
        # projection below applies that id's markers to every identical line.
        target_by_id = {}
        for m in target_note["lines"]:
            target_by_id.setdefault(m["line_id"], m)
        for from_path in sorted(self.notes):
            from_note = self.notes[from_path]
            for m in from_note["lines"]:
                from_loc = dict(vault=self.vault, note=from_path, checksum=from_note["checksum"],
                                lines=[m["line"], m["line"]], line_id=m["line_id"])
                for to_path, to_lid in m["supersedes"]:
                    if to_path != target_path:
                        continue
                    if line_id is not None and to_lid != line_id:
                        continue
                    tm = target_by_id.get(to_lid)
                    if not tm:
                        continue
                    to_loc = dict(vault=self.vault, note=target_path,
                                  checksum=target_note["checksum"],
                                  lines=[tm["line"], tm["line"]], line_id=tm["line_id"])
                    edges.append(dict(kind="relation", name="supersedes",
                                      **{"from": from_loc, "to": to_loc}))
                for rel_name, to_path, to_lid in m["other_rels"]:
                    if to_path != target_path:
                        continue
                    if line_id is not None and to_lid != line_id:
                        continue
                    tm = target_by_id.get(to_lid)
                    to_loc = dict(vault=self.vault, note=target_path,
                                  checksum=target_note["checksum"])
                    if tm:
                        to_loc.update(lines=[tm["line"], tm["line"]], line_id=tm["line_id"])
                    edges.append(dict(kind="relation", name=rel_name,
                                      **{"from": from_loc, "to": to_loc}))
        return edges

    def call(self, tool, args):
        vault = args.get("vault")
        if tool == "read":
            path = args["note"]
            if vault == self.vault and path == SOURCE_PATH:
                return True, dict(
                    loc=dict(vault=self.vault, note=SOURCE_PATH, checksum=self.source_checksum),
                    text=SOURCE, truncated=False, vaults=list(self.vaults),
                )
            if vault != self.vault or path not in self.notes:
                return False, {"error": {"code": "not_found", "message": "missing"}}
            note = self.notes[path]
            in_edges = self._incoming_for(path)
            sup_by_id = {}
            for edge in in_edges:
                if edge["name"] == "supersedes":
                    sup_by_id.setdefault(edge["to"]["line_id"], []).append(edge["from"])
            lines = []
            superseded = []
            for m in note["lines"]:
                loc = dict(vault=self.vault, note=path, checksum=note["checksum"],
                           lines=[m["line"], m["line"]], line_id=m["line_id"])
                entry = dict(
                    loc=loc,
                    category=m["category"],
                    sources=[dict(target=s, resolved=True) for s in m["sources"]],
                    pointers=[
                        dict(type="supersedes", target=self.notes[tp]["title"],
                             line_id=tl, resolved=True)
                        for tp, tl in m["supersedes"]
                    ],
                )
                by = sup_by_id.get(m["line_id"], [])
                if by:
                    entry["superseded_by"] = by
                    superseded.append(dict(line=m["line"], by=by))
                lines.append(entry)
            body = dict(
                loc=dict(vault=self.vault, note=path, checksum=note["checksum"]),
                text=note["text"],
                truncated=False,
                vaults=list(self.vaults),
            )
            if args.get("verbosity") == "detailed":
                body["lines"] = lines
            if superseded:
                body["superseded"] = superseded
            return True, json.loads(json.dumps(body))

        if tool == "links":
            path = args["note"]
            if vault != self.vault or path not in self.notes:
                return False, {"error": {"code": "not_found", "message": "missing"}}
            line_id = args.get("line_id")
            if line_id is not None:
                if not any(m["line_id"] == line_id for m in self.notes[path]["lines"]):
                    return False, {"error": {"code": "not_found", "message": "missing line"}}
            direction = args.get("direction", "both")
            edges = []
            if direction in ("in", "both"):
                edges.extend(self._incoming_for(path, line_id=line_id))
            if direction in ("out", "both"):
                note = self.notes[path]
                for m in note["lines"]:
                    if line_id is not None and m["line_id"] != line_id:
                        continue
                    from_loc = dict(vault=self.vault, note=path, checksum=note["checksum"],
                                    lines=[m["line"], m["line"]], line_id=m["line_id"])
                    for _ in m["sources"]:
                        edges.append(dict(
                            kind="relation", name="src",
                            **{"from": from_loc,
                               "to": dict(vault=self.vault, note=SOURCE_PATH,
                                          checksum=self.source_checksum)},
                        ))
                    for to_path, to_lid in m["supersedes"]:
                        to_note = self.notes[to_path]
                        tm = next(x for x in to_note["lines"] if x["line_id"] == to_lid)
                        to_loc = dict(vault=self.vault, note=to_path, checksum=to_note["checksum"],
                                      lines=[tm["line"], tm["line"]], line_id=tm["line_id"])
                        edges.append(dict(kind="relation", name="supersedes",
                                          **{"from": from_loc, "to": to_loc}))
            return True, json.loads(json.dumps(
                dict(edges=edges, more=False, vaults=list(self.vaults))
            ))

        if tool == "search":
            path = args.get("path")
            req_vaults = args.get("vault")
            if req_vaults is None:
                vault_ok = True
            elif isinstance(req_vaults, list):
                vault_ok = any(isinstance(p, str) and fnmatch.fnmatchcase(self.vault, p)
                               for p in req_vaults)
            else:
                vault_ok = False
            if not vault_ok:
                return True, dict(hits=[], more=False, vaults=list(self.vaults))
            paths = ([path] if path in self.notes else []
                     if path is not None else sorted(self.notes))
            hits = []
            for p in paths:
                ok, read_body = self.call("read", dict(vault=self.vault, note=p,
                                                       verbosity="detailed"))
                if not ok:
                    return ok, read_body
                note = self.notes[p]
                for m, line_obj in zip(note["lines"], read_body["lines"]):
                    hit = dict(scope="notes", loc=line_obj["loc"], line=line_obj,
                               text=[m["quote"]])
                    if "superseded_by" in line_obj:
                        hit["superseded_by"] = line_obj["superseded_by"]
                    hits.append(hit)
            return True, json.loads(json.dumps(
                dict(hits=hits, more=False, vaults=list(self.vaults))
            ))

        raise AssertionError(f"unexpected tool: {tool}")


class IncomingAndAnswer(unittest.TestCase):
    def setUp(self):
        self.vault = SyntheticVault()
        self.sched = self.vault.add_note("schedule.md", "Schedule", [
            dict(category="decision", text="Alder departs at noon.", sources=["Dispatch"]),
            dict(category="decision", text="Alder uses platform two.", sources=["Dispatch"]),
        ])
        self.l1 = self.sched["lines"][0]["line_id"]
        self.l2 = self.sched["lines"][1]["line_id"]

    def _add_override(self, path="override.md", title="Override",
                      target_path="schedule.md", target_lid=None, text="Alder departs at dusk."):
        target_lid = target_lid or self.l1
        target_title = self.vault.notes[target_path]["title"]
        return self.vault.add_note(path, title, [
            dict(category="supersedes",
                 text=f"{text} [[{target_title}#^{target_lid}]]",
                 sources=["Dispatch"],
                 supersedes=[(target_path, target_lid)]),
        ])

    def test_interleaved_cross_note_correction_missed_without_opt_in_and_caught_with_it(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # 1. Without incoming edge checks, the unchanged target hides the correction.
        wrote = False

        def read_twice_no_opt_in(session):
            nonlocal wrote
            ok1, r1 = session("read", dict(vault="org", note="schedule.md", verbosity="detailed"))
            self.assertTrue(ok1)
            if not wrote:
                wrote = True
                self._add_override()
            ok2, r2 = session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
            self.assertTrue(ok2)
            self.assertEqual(r1["loc"]["checksum"], r2["loc"]["checksum"])
            return "dusk" if r1["lines"][0].get("superseded_by") else "noon"

        missed = check_answer(
            self.vault.call, target, read_twice_no_opt_in,
            check_incoming=False, attempts=1,
        )
        self.assertEqual(missed["status"], "stable")
        self.assertEqual(missed["reason"], "target_revision_only")
        self.assertEqual(missed["guarantee"], "target_revision_only")
        self.assertIs(missed["atomic_snapshot"], False)
        self.assertIsNone(missed["incoming"])
        self.assertEqual(missed["answer"], "noon")

        # 2. Reset vault and run with check_incoming=True: caught on attempt 1!
        self.setUp()
        wrote = False

        def read_twice(session):
            nonlocal wrote
            ok1, r1 = session("read", dict(vault="org", note="schedule.md", verbosity="detailed"))
            self.assertTrue(ok1)
            if not wrote:
                wrote = True
                self._add_override()
            ok2, r2 = session("read", dict(vault="org", note=SOURCE_PATH, verbosity="concise"))
            self.assertTrue(ok2)
            self.assertEqual(r2["loc"]["note"], SOURCE_PATH)
            return "dusk" if r1["lines"][0].get("superseded_by") else "noon"

        invalidated = check_answer(
            self.vault.call, target, read_twice, check_incoming=True, attempts=1
        )
        self.assertEqual(invalidated["status"], "stale")
        self.assertEqual(invalidated["reason"], "changed_chain")
        self.assertEqual(invalidated["guarantee"], "none")
        self.assertIs(invalidated["atomic_snapshot"], False)
        self.assertIsNone(invalidated["answer"])
        self.assertEqual(invalidated["incoming"],
                         dict(checked=True, edges=1, depth=1, changed=True))
        # Other note's checksum is never exposed in the report.
        self.assertNotIn(self.vault.notes["override.md"]["checksum"], json.dumps(invalidated))

        # 3. With retries allowed, attempt 2 converges to the corrected answer.
        self.setUp()
        wrote = False
        recovered = check_answer(
            self.vault.call, target, read_twice, check_incoming=True, attempts=3
        )
        self.assertEqual(recovered["status"], "stable")
        self.assertEqual(recovered["reason"], "observed_stability")
        self.assertEqual(recovered["guarantee"], "observed_stability")
        self.assertIs(recovered["atomic_snapshot"], False)
        self.assertEqual(recovered["attempts"], 2)
        self.assertEqual(recovered["answer"], "dusk")
        self.assertEqual(recovered["incoming"],
                         dict(checked=True, edges=1, depth=1, changed=False))
        self.assertNotIn(self.vault.notes["override.md"]["checksum"], json.dumps(recovered))

    def test_unrelated_edits_do_not_invalidate(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def run_with_edit(edit_fn):
            self.setUp()
            did_edit = False

            def answer(session):
                nonlocal did_edit
                session("read", dict(vault="org", note="schedule.md", verbosity="detailed"))
                if not did_edit:
                    did_edit = True
                    edit_fn()
                session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
                return "noon"

            return check_answer(self.vault.call, target, answer, check_incoming=True, attempts=1)

        # Unrelated note added in the same vault.
        r1 = run_with_edit(lambda: self.vault.add_note(
            "unrelated.md", "Unrelated",
            [dict(category="fact", text="Depot coffee is ready.", sources=["Dispatch"])],
        ))
        self.assertEqual(r1["status"], "stable")
        self.assertEqual(r1["attempts"], 1)
        self.assertEqual(r1["answer"], "noon")
        self.assertEqual(r1["incoming"], dict(checked=True, edges=0, depth=0, changed=False))

        # Replacement targeting a different line (l2) in the same target note.
        r2 = run_with_edit(lambda: self._add_override(
            path="platform.md", title="Platform", target_lid=self.l2,
            text="Alder uses platform three.",
        ))
        self.assertEqual(r2["status"], "stable")
        self.assertEqual(r2["attempts"], 1)
        self.assertEqual(r2["incoming"], dict(checked=True, edges=0, depth=0, changed=False))

        # Non-replacement incoming relation (endorsed / contradicts / src) on l1.
        r3 = run_with_edit(lambda: self.vault.add_note(
            "review.md", "Review",
            [dict(category="endorsed", text=f"Confirmed [[Schedule#^{self.l1}]]",
                  other_rels=[("endorses", "schedule.md", self.l1)])],
        ))
        self.assertEqual(r3["status"], "stable")
        self.assertEqual(r3["attempts"], 1)

    def test_quiet_stable_snapshot_distinguishes_negative_result_from_missing(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        report = check_answer(
            self.vault.call, target,
            lambda s: s("read", dict(vault="org", note="schedule.md"))[0],
            check_incoming=True, attempts=1,
        )
        self.assertEqual(report["status"], "stable")
        self.assertEqual(report["reason"], "observed_stability")
        self.assertEqual(report["guarantee"], "observed_stability")
        self.assertIs(report["atomic_snapshot"], False)
        self.assertEqual(report["incoming"], dict(checked=True, edges=0, depth=0, changed=False))
        self.assertTrue(report["answer"])

        missing = check_answer(
            self.vault.call, [dict(vault="org", note="missing.md")],
            lambda s: True, check_incoming=True, attempts=1,
        )
        self.assertEqual(missing["status"], "unknown")
        self.assertEqual(missing["reason"], "not_found")
        self.assertEqual(missing["guarantee"], "none")
        self.assertIsNone(missing["answer"])
        self.assertEqual(missing["observed"], {})
        self.assertEqual(missing["incoming"],
                         dict(checked=False, edges=None, depth=None, changed=None))

    def test_long_chain_and_chain_limits_and_cycle(self):
        # Build a 7-hop chain (deeper than links's single-call depth=5).
        prev_path, prev_lid = "schedule.md", self.l1
        for i in range(1, 8):
            note = self._add_override(
                path=f"hop{i}.md", title=f"Hop{i}",
                target_path=prev_path, target_lid=prev_lid,
                text=f"Alder departs at hop {i}.",
            )
            prev_path, prev_lid = f"hop{i}.md", note["lines"][0]["line_id"]

        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        stable = check_answer(
            self.vault.call, target, lambda s: "hop7", check_incoming=True, attempts=1
        )
        self.assertEqual(stable["status"], "stable")
        self.assertEqual(stable["incoming"], dict(checked=True, edges=7, depth=7, changed=False))

        # Interleaving hop 8 at the tail of the 7-hop chain invalidates and recovers.
        added = False

        def answer(session):
            nonlocal added
            session("read", dict(vault="org", note="schedule.md"))
            if not added:
                added = True
                self._add_override(
                    path="hop8.md", title="Hop8",
                    target_path=prev_path, target_lid=prev_lid,
                    text="Alder departs at hop 8.",
                )
                return "hop7"
            return "hop8"

        recovered = check_answer(
            self.vault.call, target, answer, check_incoming=True, attempts=3
        )
        self.assertEqual(recovered["status"], "stable")
        self.assertEqual(recovered["attempts"], 2)
        self.assertEqual(recovered["answer"], "hop8")
        self.assertEqual(recovered["incoming"],
                         dict(checked=True, edges=8, depth=8, changed=False))

        # Exceeding max_depth or max_nodes invalidates immediately without retrying.
        depth_limited = check_answer(
            self.vault.call, target, lambda s: "x",
            check_incoming=True, attempts=5, max_depth=5,
        )
        self.assertEqual(depth_limited["status"], "unknown")
        self.assertEqual(depth_limited["reason"], "chain_limit")
        self.assertEqual(depth_limited["attempts"], 1)
        self.assertIsNone(depth_limited["answer"])
        self.assertEqual(depth_limited["incoming"],
                         dict(checked=False, edges=None, depth=None, changed=None))

        node_limited = check_answer(
            self.vault.call, target, lambda s: "x",
            check_incoming=True, attempts=5, max_nodes=3,
        )
        self.assertEqual(node_limited["status"], "unknown")
        self.assertEqual(node_limited["reason"], "chain_limit")
        self.assertEqual(node_limited["attempts"], 1)
        self.assertIsNone(node_limited["answer"])

        # Cycle terminates cleanly.
        self.setUp()
        ov = self._add_override()
        ov_lid = ov["lines"][0]["line_id"]
        self.vault.notes["schedule.md"]["lines"][0]["supersedes"].append(("override.md", ov_lid))
        cycled = check_answer(
            self.vault.call, target, lambda s: "ok", check_incoming=True, attempts=1
        )
        self.assertEqual(cycled["status"], "stable")
        self.assertEqual(cycled["incoming"]["edges"], 2)

    def test_incomplete_page_invalidates(self):
        self._add_override()
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        for label, mutate in [
            ("read_truncated", lambda t, a, b: t == "read" and b.update(truncated=True)),
            ("read_cut", lambda t, a, b: t == "read" and b.update(cut=True)),
            ("links_hop1_more", lambda t, a, b: (
                t == "links" and a["note"] == "schedule.md" and b.update(more=True)
            )),
            ("links_hop1_cursor", lambda t, a, b: (
                t == "links" and a["note"] == "schedule.md" and b.update(cursor="c1")
            )),
            ("links_hop2_more", lambda t, a, b: (
                t == "links" and a["note"] == "override.md" and b.update(more=True)
            )),
            ("links_hop2_cut", lambda t, a, b: (
                t == "links" and a["note"] == "override.md" and b.update(cut=True)
            )),
        ]:
            with self.subTest(label=label):
                def call(tool, args):
                    ok, body = self.vault.call(tool, args)
                    if ok:
                        mutate(tool, args, body)
                    return ok, body

                report = check_answer(call, target, lambda s: "ok", check_incoming=True, attempts=3)
                self.assertEqual(report["status"], "unknown")
                self.assertEqual(report["reason"], "incomplete_page")
                self.assertEqual(report["attempts"], 1)
                self.assertIsNone(report["answer"])
                self.assertEqual(report["incoming"],
                                 dict(checked=False, edges=None, depth=None, changed=None))

    def test_inconsistent_target_revision_invalidates(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # 1. Target revision changes between before and after (ABA during answer).
        def aba_call(tool, args):
            ok, body = self.vault.call(tool, args)
            return ok, body

        mid_toggled = False

        def call_with_aba(tool, args):
            ok, body = aba_call(tool, args)
            if ok and tool == "read" and args.get("verbosity") == "concise" and not mid_toggled:
                body["loc"]["checksum"] = OLD
            return ok, body

        def read_mid(session):
            session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
            return "val"

        aba_report = check_answer(call_with_aba, target, read_mid, check_incoming=True, attempts=1)
        self.assertEqual(aba_report["status"], "stale")
        self.assertEqual(aba_report["reason"], "inconsistent_target_revision")
        self.assertIsNone(aba_report["answer"])
        self.assertIn(OLD, aba_report["observed"]["org:schedule.md"])

        # 2. links(in) reports an older checksum for the target than read did.
        self._add_override()

        def torn_links_call(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links" and args["note"] == "schedule.md":
                body["edges"][0]["to"]["checksum"] = OLD
            return ok, body

        torn = check_answer(torn_links_call, target, lambda s: "val",
                            check_incoming=True, attempts=1)
        self.assertEqual(torn["status"], "stale")
        self.assertEqual(torn["reason"], "inconsistent_target_revision")
        self.assertIsNone(torn["answer"])

        # 3. Expected checksum mismatch on target fails before calling answer.
        called_answer = False

        def should_not_run(session):
            nonlocal called_answer
            called_answer = True
            return "val"

        mismatch = check_answer(
            self.vault.call,
            [dict(vault="org", note="schedule.md", line_id=self.l1, checksum=OLD)],
            should_not_run, check_incoming=True, attempts=1,
        )
        self.assertEqual(mismatch["status"], "stale")
        self.assertEqual(mismatch["reason"], "revision_mismatch")
        self.assertFalse(called_answer)
        self.assertIsNone(mismatch["answer"])

    def test_delayed_visibility_recovers_and_bounds_retries(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # 1. Transient not_indexed recovers on attempt 2.
        calls = 0

        def delayed_index(tool, args):
            nonlocal calls
            calls += 1
            if calls == 1:
                return False, {"error": {"code": "not_indexed", "message": "warming"}}
            return self.vault.call(tool, args)

        ok_report = check_answer(
            delayed_index, target, lambda s: "noon", check_incoming=True, attempts=3
        )
        self.assertEqual(ok_report["status"], "stable")
        self.assertEqual(ok_report["attempts"], 2)
        self.assertEqual(ok_report["answer"], "noon")

        # 2. Torn read vs links(in) on attempt 1 stabilizes on attempt 2.
        self._add_override()
        links_calls = 0

        def delayed_edge_view(tool, args):
            nonlocal links_calls
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links" and args["note"] == "schedule.md":
                links_calls += 1
                if links_calls == 1:
                    body["edges"] = []
            return ok, body

        torn_ok = check_answer(
            delayed_edge_view, target, lambda s: "dusk", check_incoming=True, attempts=3
        )
        self.assertEqual(torn_ok["status"], "stable")
        self.assertEqual(torn_ok["attempts"], 2)
        self.assertEqual(torn_ok["answer"], "dusk")

        # 3. Persistent not_indexed stops cleanly at attempts / timeout bound.
        stuck = check_answer(
            lambda t, a: (False, {"error": {"code": "not_indexed", "message": "secret"}}),
            target, lambda s: "noon", check_incoming=True, timeout=0.25, attempts=10,
        )
        self.assertEqual(stuck["status"], "stale")
        self.assertEqual(stuck["reason"], "not_indexed")
        self.assertIsNone(stuck["answer"])
        self.assertLessEqual(stuck["attempts"], 3)
        self.assertNotIn("secret", json.dumps(stuck))

    def test_revoked_access_mid_answer_and_on_chain_hop(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # 1. Revoked via not_found or refused or missing vault after read 1.
        for mode, expected_reason, expected_attempts in [
            ("not_found", "not_found", 2),
            ("refused", "refused", 1),
            ("vault_gone", "vault_unavailable", 1),
        ]:
            with self.subTest(mode=mode):
                revoked = False

                def call(tool, args):
                    if revoked:
                        if mode == "vault_gone":
                            ok, body = self.vault.call(tool, args)
                            if ok:
                                body["vaults"] = []
                            return ok, body
                        return False, {"error": {"code": mode, "message": "private-detail"}}
                    return self.vault.call(tool, args)

                def answer(session):
                    nonlocal revoked
                    session("read", dict(vault="org", note="schedule.md"))
                    revoked = True
                    return "noon"

                report = check_answer(call, target, answer, check_incoming=True, attempts=2)
                self.assertEqual(report["status"], "unknown")
                self.assertEqual(report["reason"], expected_reason)
                self.assertEqual(report["attempts"], expected_attempts)
                self.assertIsNone(report["answer"])
                self.assertEqual(report["incoming"],
                                 dict(checked=False, edges=None, depth=None, changed=None))
                self.assertNotIn("private-detail", json.dumps(report))

        # 2. Hop 2 replacement note loses access -> invalidated, never treated as empty chain.
        self._add_override()

        def hop2_refused(tool, args):
            if tool == "links" and args["note"] == "override.md":
                return False, {"error": {"code": "refused", "message": "secret"}}
            return self.vault.call(tool, args)

        hop_report = check_answer(hop2_refused, target, lambda s: "x",
                                  check_incoming=True, attempts=3)
        self.assertEqual(hop_report["status"], "unknown")
        self.assertEqual(hop_report["reason"], "refused")
        self.assertEqual(hop_report["attempts"], 1)
        self.assertIsNone(hop_report["answer"])
        self.assertNotIn("secret", json.dumps(hop_report))

    def test_write_never_executed_or_retried_and_validation(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        seen_tools = []

        def tracking_call(tool, args):
            seen_tools.append(tool)
            return self.vault.call(tool, args)

        def tries_write(session):
            session("note_append", dict(vault="org", note="schedule.md", observations=[]))
            return "wrote"

        report = check_answer(tracking_call, target, tries_write,
                              check_incoming=True, attempts=5)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["reason"], "write_refused")
        self.assertEqual(report["attempts"], 1)
        self.assertIsNone(report["answer"])
        self.assertNotIn("note_append", seen_tools)

        # Invalid targets never probe.
        for bad in [[], "schedule.md", [dict(vault="org", note="*.md")],
                    [dict(vault="org", note="schedule.md", extra=1)],
                    [dict(vault="org", note="schedule.md", line_id="bad")],
                    [dict(vault="org", note="schedule.md", checksum=OLD),
                     dict(vault="org", note="schedule.md", checksum=self.sched["checksum"])]]:
            called = []
            res = check_answer(lambda *a: called.append(a), bad, lambda s: "ok")
            self.assertEqual(res["status"], "unknown")
            self.assertEqual(res["reason"], "invalid_reference")
            self.assertEqual(called, [])

        # Invalid budgets raise ValueError without probing.
        for kwargs in [dict(timeout=0), dict(timeout=float("nan")), dict(attempts=0),
                       dict(check_incoming="yes"), dict(max_depth=0), dict(max_nodes=0),
                       dict(timeout=1, settle=1), dict(settle=-0.1)]:
            with self.assertRaises(ValueError):
                check_answer(self.fail, target, lambda s: "ok", **kwargs)

    def test_receipt_check_opt_in_incoming_and_existing_shape_preserved(self):
        # Default check() returns exact existing 5 keys and never calls direction="in".
        ack, answers = fixture()
        directions = []

        def base_call(tool, args):
            if tool == "links":
                directions.append(args.get("direction"))
            return True, answers[tool]

        plain = check(base_call, ack, attempts=1)
        self.assertEqual(plain["status"], "fresh")
        self.assertEqual(set(plain), {"status", "reason", "attempts", "observed", "elapsed_ms"})
        self.assertEqual(directions, ["out"])

        # Opt-in check(..., check_incoming=True) supports cross-note replacements on subject.
        self._add_override()
        l1_rec = dict(line=self.sched["lines"][0]["line"], line_id=self.l1)
        receipt = dict(vault="org", note="schedule.md", checksum=self.sched["checksum"],
                       written=[l1_rec])
        opt_in = check(self.vault.call, receipt, attempts=1, check_incoming=True)
        self.assertEqual(opt_in["status"], "fresh")
        self.assertEqual(opt_in["guarantee"], "observed_stability")
        self.assertIs(opt_in["atomic_snapshot"], False)
        self.assertEqual(opt_in["incoming"], dict(checked=True, edges=1, depth=1, changed=False))
        self.assertNotIn(self.vault.notes["override.md"]["checksum"], json.dumps(opt_in))

        # And detects a cross-note correction interleaved between before and after!
        self.setUp()
        receipt = dict(vault="org", note="schedule.md", checksum=self.sched["checksum"],
                       written=[l1_rec])
        injected = False

        def interleave_call(tool, args):
            nonlocal injected
            if tool == "search" and not injected:
                injected = True
                self._add_override()
            return self.vault.call(tool, args)

        caught = check(interleave_call, receipt, attempts=1, check_incoming=True)
        self.assertEqual(caught["status"], "stale")
        self.assertEqual(caught["reason"], "changed_chain")
        self.assertEqual(caught["guarantee"], "none")
        self.assertEqual(caught["incoming"], dict(checked=True, edges=1, depth=1, changed=True))

    def test_blocked_answer_callback_is_bounded_by_timeout(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        release = threading.Event()

        def slow_answer(session):
            release.wait(5)
            return "late"

        start = time.monotonic()
        try:
            report = check_answer(
                self.vault.call, target, slow_answer,
                check_incoming=True, timeout=0.15, attempts=3,
            )
        finally:
            release.set()
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["reason"], "deadline")
        self.assertIsNone(report["answer"])

    def test_intermediate_incomplete_or_unverifiable_reads_invalidate(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # 1. Intermediate truncated read (e.g. max_lines=1) invalidates even with valid checksum.
        def trunc_call(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "read" and args.get("max_lines") == 1:
                body["truncated"] = True
            return ok, body

        r_trunc = check_answer(
            trunc_call, target,
            lambda s: s("read", dict(vault="org", note="schedule.md", max_lines=1))[0],
            check_incoming=True, attempts=3,
        )
        self.assertEqual(r_trunc["status"], "unknown")
        self.assertEqual(r_trunc["reason"], "incomplete_page")
        self.assertEqual(r_trunc["attempts"], 1)
        self.assertIsNone(r_trunc["answer"])

        # 2. Intermediate partial span (loc.lines set) invalidates.
        def span_call(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "read" and args.get("lines"):
                body["loc"]["lines"] = [1, 1]
                body["text"] = "---\n"
            return ok, body

        r_span = check_answer(
            span_call, target,
            lambda s: s("read", dict(vault="org", note="schedule.md", lines=[1, 1]))[0],
            check_incoming=True, attempts=3,
        )
        self.assertEqual(r_span["status"], "unknown")
        self.assertEqual(r_span["reason"], "incomplete_page")
        self.assertIsNone(r_span["answer"])

        # 3. Intermediate read missing checksum fails as invalid_reply.
        def no_sum_call(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "read" and args.get("verbosity") == "concise":
                body["loc"].pop("checksum")
            return ok, body

        r_nosum = check_answer(
            no_sum_call, target,
            lambda s: s("read", dict(vault="org", note="schedule.md", verbosity="concise"))[0],
            check_incoming=True, attempts=3,
        )
        self.assertEqual(r_nosum["status"], "unknown")
        self.assertEqual(r_nosum["reason"], "invalid_reply")
        self.assertIsNone(r_nosum["answer"])

        # 4. Intermediate search with more=True invalidates.
        def paged_search(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "search":
                body["more"] = True
            return ok, body

        r_search = check_answer(
            paged_search, target,
            lambda s: s("search", dict(query="Alder", scope=["notes"], vault=["org"],
                                       path="schedule.md"))[0],
            check_incoming=True, attempts=3,
        )
        self.assertEqual(r_search["status"], "unknown")
        self.assertEqual(r_search["reason"], "incomplete_page")
        self.assertIsNone(r_search["answer"])

    def test_intermediate_replacement_aba_invalidates(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # Opening sees no override -> override added -> callback reads target and sees dusk
        # -> override removed before closing sample -> must STILL invalidate!
        def aba_read_answer(session):
            self._add_override()
            ok, body = session("read", dict(vault="org", note="schedule.md",
                                            verbosity="detailed"))
            self.assertTrue(ok)
            ans = "dusk" if body["lines"][0].get("superseded_by") else "noon"
            self.vault.notes.pop("override.md")
            return ans

        report = check_answer(
            self.vault.call, target, aba_read_answer, check_incoming=True, attempts=1
        )
        self.assertEqual(report["status"], "stale")
        self.assertEqual(report["reason"], "changed_chain")
        self.assertEqual(report["incoming"],
                         dict(checked=True, edges=None, depth=None, changed=True))
        self.assertIsNone(report["answer"])

        # Same ABA observed via concise read (superseded list only, no lines).
        def aba_concise_answer(session):
            self._add_override()
            ok, body = session("read", dict(vault="org", note="schedule.md",
                                            verbosity="concise"))
            self.assertTrue(ok)
            self.assertNotIn("lines", body)
            ans = "dusk" if body.get("superseded") else "noon"
            self.vault.notes.pop("override.md")
            return ans

        concise_rep = check_answer(
            self.vault.call, target, aba_concise_answer, check_incoming=True, attempts=1
        )
        self.assertEqual(concise_rep["status"], "stale")
        self.assertEqual(concise_rep["reason"], "changed_chain")
        self.assertIsNone(concise_rep["answer"])

        # Same ABA observed via scoped search.
        def aba_search_answer(session):
            self._add_override()
            ok, body = session("search", dict(query="Alder", scope=["notes"],
                                              vault=["org"], path="schedule.md"))
            self.assertTrue(ok)
            ans = "dusk" if body["hits"][0].get("superseded_by") else "noon"
            self.vault.notes.pop("override.md")
            return ans

        search_rep = check_answer(
            self.vault.call, target, aba_search_answer, check_incoming=True, attempts=1
        )
        self.assertEqual(search_rep["status"], "stale")
        self.assertEqual(search_rep["reason"], "changed_chain")
        self.assertIsNone(search_rep["answer"])

    def test_scoped_search_with_list_vault_succeeds(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def search_answer(session):
            ok, body = session("search", dict(
                query="Alder", scope=["notes"], vault=["org"], path="schedule.md",
            ))
            self.assertTrue(ok)
            return len(body["hits"])

        report = check_answer(
            self.vault.call, target, search_answer, check_incoming=True, attempts=1
        )
        self.assertEqual(report["status"], "stable")
        self.assertEqual(report["reason"], "observed_stability")
        self.assertEqual(report["answer"], 2)

    def test_inconsistent_target_revision_in_non_supersedes_relation_invalidates(self):
        # Incoming endorses edge between two lines of schedule.md with old checksum on `from`.
        self.vault.notes["schedule.md"]["lines"][1]["other_rels"].append(
            ("endorses", "schedule.md", self.l1)
        )
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def poisoned_endorses(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links":
                for edge in body["edges"]:
                    if edge["name"] == "endorses":
                        edge["from"]["checksum"] = OLD
            return ok, body

        report = check_answer(
            poisoned_endorses, target, lambda s: "noon", check_incoming=True, attempts=1
        )
        self.assertEqual(report["status"], "stale")
        self.assertEqual(report["reason"], "inconsistent_target_revision")
        self.assertIsNone(report["answer"])
        self.assertIn(OLD, report["observed"]["org:schedule.md"])

    def test_missing_relation_name_on_deeper_hop_invalidates(self):
        ov1 = self._add_override(path="hop1.md", title="Hop1",
                                 target_path="schedule.md", target_lid=self.l1)
        self._add_override(path="hop2.md", title="Hop2",
                           target_path="hop1.md", target_lid=ov1["lines"][0]["line_id"])
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def drop_hop2_name(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links" and args["note"] == "hop1.md":
                for edge in body["edges"]:
                    edge.pop("name", None)
            return ok, body

        report = check_answer(
            drop_hop2_name, target, lambda s: "hop1", check_incoming=True, attempts=3
        )
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["reason"], "invalid_reply")
        self.assertEqual(report["attempts"], 1)
        self.assertIsNone(report["answer"])

    def test_callback_cannot_suppress_terminal_refusal_or_transport(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def swallow_write(session):
            try:
                session("note_append", {})
            except Exception:
                return "fallback"
            return "unreachable"

        w_rep = check_answer(self.vault.call, target, swallow_write,
                             check_incoming=True, attempts=3)
        self.assertEqual(w_rep["status"], "unknown")
        self.assertEqual(w_rep["reason"], "write_refused")
        self.assertEqual(w_rep["attempts"], 1)
        self.assertIsNone(w_rep["answer"])

        def refusing_call(tool, args):
            if tool == "search":
                return False, {"error": {"code": "refused", "message": "secret"}}
            return self.vault.call(tool, args)

        def swallow_refusal(session):
            try:
                session("search", dict(query="Alder", scope=["notes"], vault=["org"]))
            except Exception:
                return "fallback"
            return "fallback"

        r_rep = check_answer(refusing_call, target, swallow_refusal,
                             check_incoming=True, attempts=3)
        self.assertEqual(r_rep["status"], "unknown")
        self.assertEqual(r_rep["reason"], "refused")
        self.assertEqual(r_rep["attempts"], 1)
        self.assertIsNone(r_rep["answer"])
        self.assertNotIn("secret", json.dumps(r_rep))

        def broken_search(tool, args):
            if tool == "search":
                raise OSError("boom")
            return self.vault.call(tool, args)

        t_rep = check_answer(broken_search, target, swallow_refusal,
                             check_incoming=True, attempts=3)
        self.assertEqual(t_rep["status"], "unknown")
        self.assertEqual(t_rep["reason"], "transport")
        self.assertEqual(t_rep["attempts"], 1)
        self.assertIsNone(t_rep["answer"])
        self.assertNotIn("boom", json.dumps(t_rep))

    def test_default_receipt_path_preserves_duplicate_pointer_multiplicity(self):
        # Build a receipt fixture where one correction line repeats the same valid pointer twice.
        ack, answers = fixture()
        read = answers["read"]
        old_lid = read["lines"][0]["loc"]["line_id"]
        token = f"[[Schedule#^{old_lid}]]"
        read["text"] = read["text"].replace(token, f"{token} {token}")
        digest = checksum(read["text"].encode())
        quotes = [s for s in read["text"].split("\n") if s.startswith("- [")]
        new_lid = sha256(quotes[2][2:].strip().encode()).hexdigest()[:12]
        ack.update(checksum=digest, written=[dict(line=3, line_id=new_lid)])
        read["loc"]["checksum"] = digest
        for idx, line in enumerate(read["lines"]):
            line["loc"]["checksum"] = digest
            if idx == 2:
                line["loc"]["line_id"] = new_lid
                line["pointers"] = line["pointers"] * 2
        new_loc = read["lines"][2]["loc"]
        old_loc = read["lines"][0]["loc"]
        read["lines"][0]["superseded_by"] = [new_loc, new_loc]
        read["superseded"] = [dict(line=1, by=[new_loc, new_loc])]
        for idx, hit in enumerate(answers["search"]["hits"]):
            hit["loc"] = read["lines"][idx]["loc"]
            hit["line"] = read["lines"][idx]
            hit["text"] = [quotes[idx]]
            if idx == 0:
                hit["superseded_by"] = [new_loc, new_loc]
        edges = answers["links"]["edges"]
        for idx in range(3):
            edges[idx]["from"] = read["lines"][idx]["loc"]
        edges[3]["from"] = new_loc
        edges[3]["to"] = old_loc
        edges.append(deepcopy(edges[3]))

        # Both duplicate edges present -> fresh.
        ok_rep = check(lambda tool, args: (True, json.loads(json.dumps(answers[tool]))),
                       ack, attempts=1)
        self.assertEqual(ok_rep["status"], "fresh")

        # Dropping one duplicate edge must NOT pass.
        answers["links"]["edges"].pop()
        bad_rep = check(lambda tool, args: (True, json.loads(json.dumps(answers[tool]))),
                        ack, attempts=1)
        self.assertNotEqual(bad_rep["status"], "fresh")

    def test_intermediate_broader_links_sees_disappearing_correction(self):
        # B1: target scoped to l1 with existing override.md; during callback override.md
        # disappears and callback calls links(direction="in") WITHOUT line_id (broader scope).
        self._add_override()
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def broader_links_aba(session):
            saved = self.vault.notes.pop("override.md")
            try:
                ok, body = session("links", dict(
                    vault="org", note="schedule.md", direction="in", kind=["relation"],
                ))
                self.assertTrue(ok)
                ans = "dusk" if any(e["name"] == "supersedes" for e in body["edges"]) else "noon"
            finally:
                self.vault.notes["override.md"] = saved
            return ans

        report = check_answer(
            self.vault.call, target, broader_links_aba, check_incoming=True, attempts=1
        )
        self.assertEqual(report["status"], "stale")
        self.assertEqual(report["reason"], "changed_chain")
        self.assertIsNone(report["answer"])

    def test_intermediate_read_or_search_of_chain_note_catches_aba(self):
        # B2: B.md supersedes A.md (target). During callback C.md supersedes B.md, callback
        # reads B.md (detailed, concise, or search) and observes C.md, then C.md vanishes.
        ov = self._add_override(path="b.md", title="B", target_path="schedule.md",
                                target_lid=self.l1)
        b_lid = ov["lines"][0]["line_id"]
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        for mode in ("detailed", "concise", "search"):
            with self.subTest(mode=mode):
                def chain_aba(session):
                    self._add_override(path="c.md", title="C", target_path="b.md",
                                       target_lid=b_lid, text="Alder departs at midnight.")
                    try:
                        if mode == "search":
                            ok, body = session("search", dict(
                                query="Alder", scope=["notes"], vault=["org"], path="b.md",
                            ))
                            self.assertTrue(ok)
                            ans = "midnight" if body["hits"][0].get("superseded_by") else "dusk"
                        else:
                            ok, body = session("read", dict(
                                vault="org", note="b.md", verbosity=mode,
                            ))
                            self.assertTrue(ok)
                            if mode == "concise":
                                self.assertNotIn("lines", body)
                                ans = "midnight" if body.get("superseded") else "dusk"
                            else:
                                ans = ("midnight" if body["lines"][0].get("superseded_by")
                                       else "dusk")
                    finally:
                        self.vault.notes.pop("c.md")
                    return ans

                rep = check_answer(
                    self.vault.call, target, chain_aba, check_incoming=True, attempts=1
                )
                self.assertEqual(rep["status"], "stale")
                self.assertEqual(rep["reason"], "changed_chain")
                self.assertIsNone(rep["answer"])

    def test_default_and_wildcard_vault_requests_catch_access_loss(self):
        # B3: target in team/ops; callback runs search with omitted vault or wildcard vault.
        ops_vault = SyntheticVault(vault="team/ops")
        ops_note = ops_vault.add_note("ops.md", "Ops", [
            dict(category="decision", text="Alder departs at noon.", sources=["Dispatch"]),
        ])
        target = [dict(vault="team/ops", note="ops.md", line_id=ops_note["lines"][0]["line_id"])]

        for label, search_args, reply, expected_reason in [
            ("omitted_vault_missing_scope",
             dict(query="Alder", scope=["notes"]),
             (True, dict(hits=[], more=False, vaults=["org"])),
             "vault_unavailable"),
            ("wildcard_vault_missing_scope",
             dict(query="Alder", scope=["notes"], vault=["team/*"]),
             (True, dict(hits=[], more=False, vaults=["org"])),
             "vault_unavailable"),
            ("omitted_vault_refused",
             dict(query="Alder", scope=["notes"]),
             (False, {"error": {"code": "refused", "message": "denied"}}),
             "refused"),
        ]:
            with self.subTest(label=label):
                def call(tool, args):
                    if tool == "search":
                        return reply
                    return ops_vault.call(tool, args)

                def answer(session):
                    ok, body = session("search", search_args)
                    return len(body.get("hits", [])) if ok else -1

                rep = check_answer(call, target, answer, check_incoming=True, attempts=3)
                self.assertEqual(rep["status"], "unknown")
                self.assertEqual(rep["reason"], expected_reason)
                self.assertEqual(rep["attempts"], 1)
                self.assertIsNone(rep["answer"])

    def test_missing_intermediate_collection_and_bad_destination_line_invalidate(self):
        # S1: intermediate links reply missing "edges" (without group_by) must fail.
        self._add_override()
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def missing_edges_call(tool, args):
            if tool == "links" and args.get("direction") == "both":
                return True, dict(vaults=["org"], more=False)
            return self.vault.call(tool, args)

        s1_rep = check_answer(
            missing_edges_call, target,
            lambda s: len(s("links", dict(vault="org", note="schedule.md",
                                          direction="both"))[1].get("edges", [])),
            check_incoming=True, attempts=3,
        )
        self.assertEqual(s1_rep["status"], "unknown")
        self.assertEqual(s1_rep["reason"], "invalid_reply")
        self.assertIsNone(s1_rep["answer"])

        # S2: incoming supersedes edge with mismatched destination line number must fail.
        def bad_dest_line(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links" and args["note"] == "schedule.md":
                for edge in body["edges"]:
                    if edge["name"] == "supersedes":
                        edge["to"]["lines"] = [6, 6]
            return ok, body

        s2_rep = check_answer(
            bad_dest_line, target, lambda s: "dusk", check_incoming=True, attempts=1
        )
        self.assertEqual(s2_rep["status"], "stale")
        self.assertEqual(s2_rep["reason"], "inconsistent_target_revision")
        self.assertIsNone(s2_rep["answer"])

    def test_unrelated_line_replacement_edit_does_not_invalidate_scoped_target(self):
        # S3: target scoped to l1; platform.md supersedes l2 only. Editing platform.md
        # during the callback must NOT invalidate l1.
        self._add_override(path="platform.md", title="Platform", target_lid=self.l2,
                           text="Alder uses platform three.")
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        edited = False

        def answer(session):
            nonlocal edited
            ok1, _ = session("read", dict(vault="org", note="schedule.md", verbosity="detailed"))
            self.assertTrue(ok1)
            if not edited:
                edited = True
                self.vault.add_note("platform.md", "Platform", [
                    dict(category="supersedes",
                         text=f"Alder uses platform three. [[Schedule#^{self.l2}]]",
                         sources=["Dispatch"], supersedes=[("schedule.md", self.l2)]),
                    dict(category="fact", text="Extra note on platform.", sources=["Dispatch"]),
                ])
            ok2, _ = session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
            self.assertTrue(ok2)
            return "noon"

        rep = check_answer(self.vault.call, target, answer, check_incoming=True, attempts=1)
        self.assertEqual(rep["status"], "stable")
        self.assertEqual(rep["answer"], "noon")
        self.assertEqual(rep["incoming"], dict(checked=True, edges=0, depth=0, changed=False))

    def test_terminal_stop_blocks_further_calls_and_timeout_reports_deadline(self):
        # S4a: after catching write_refused, a subsequent session("read", ...) does not call
        # the underlying adapter.
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        read_after_refusal = False

        def tracking_call(tool, args):
            nonlocal read_after_refusal
            if tool == "read" and args.get("verbosity") == "concise":
                read_after_refusal = True
            return self.vault.call(tool, args)

        def catch_then_read(session):
            try:
                session("note_append", {})
            except Exception:
                pass
            try:
                session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
            except Exception:
                return "caught"
            return "ran"

        rep = check_answer(
            tracking_call, target, catch_then_read, check_incoming=True, attempts=2
        )
        self.assertEqual(rep["status"], "unknown")
        self.assertEqual(rep["reason"], "write_refused")
        self.assertFalse(read_after_refusal)
        self.assertIsNone(rep["answer"])

        # S4b: if callback catches terminal stop and then blocks past deadline, report deadline.
        release = threading.Event()

        def catch_then_block(session):
            try:
                session("note_append", {})
            except Exception:
                pass
            release.wait(5)
            return "late"

        try:
            t_rep = check_answer(self.vault.call, target, catch_then_block,
                                 check_incoming=True, timeout=0.15, attempts=2)
        finally:
            release.set()
        self.assertEqual(t_rep["status"], "unknown")
        self.assertEqual(t_rep["reason"], "deadline")
        self.assertIsNone(t_rep["answer"])

    def test_unverifiable_intermediate_queries_fail_closed(self):
        # B1 (depth > 1), B2 (note title / vault-less links), B3 (group_by on links & search).
        ov = self._add_override(path="b.md", title="B", target_path="schedule.md",
                                target_lid=self.l1)
        self._add_override(path="c.md", title="C", target_path="b.md",
                           target_lid=ov["lines"][0]["line_id"])
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        for label, tool, args in [
            ("multi_hop_links", "links", dict(
                vault="org", note="schedule.md", direction="in", kind=["relation"], depth=2)),
            ("title_links", "links", dict(
                vault="org", note="Schedule", direction="in", kind=["relation"])),
            ("vaultless_links", "links", dict(
                note="schedule.md", direction="in", kind=["relation"])),
            ("grouped_links", "links", dict(
                vault="org", note="schedule.md", line_id=self.l1, direction="in",
                kind=["relation"], group_by="kind")),
            ("grouped_search", "search", dict(
                query="Alder", scope=["notes"], vault=["org"], group_by="vault")),
        ]:
            with self.subTest(label=label):
                rep = check_answer(
                    self.vault.call, target,
                    lambda s, t=tool, a=args: s(t, a),
                    check_incoming=True, attempts=3,
                )
                self.assertEqual(rep["status"], "unknown")
                self.assertEqual(rep["reason"], "unverifiable_query")
                self.assertEqual(rep["attempts"], 1)
                self.assertIsNone(rep["answer"])

    def test_intermediate_chain_read_missing_loc_and_search_not_found_and_bad_hit(self):
        # B4: explicit read of replacement note returning missing `loc` must fail.
        self._add_override(path="b.md", title="B", target_path="schedule.md", target_lid=self.l1)
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def no_loc_b(tool, args):
            if tool == "read" and args.get("note") == "b.md":
                return True, dict(vaults=["org"], truncated=False, text="Obsolete.")
            return self.vault.call(tool, args)

        b4_rep = check_answer(
            no_loc_b, target,
            lambda s: s("read", dict(vault="org", note="b.md"))[1]["text"],
            check_incoming=True, attempts=3,
        )
        self.assertEqual(b4_rep["status"], "unknown")
        self.assertEqual(b4_rep["reason"], "invalid_reply")
        self.assertIsNone(b4_rep["answer"])

        # B5: covered search returning not_found invalidates even if callback handles it.
        ops_vault = SyntheticVault(vault="team/ops")
        ops_note = ops_vault.add_note("ops.md", "Ops", [
            dict(category="decision", text="Alder departs at noon.", sources=["Dispatch"]),
        ])
        ops_target = [dict(vault="team/ops", note="ops.md",
                           line_id=ops_note["lines"][0]["line_id"])]

        # Positive controls for default and wildcard vault search against SyntheticVault (N2).
        for label, s_args in [
            ("default_vault", dict(query="Alder", scope=["notes"], path="ops.md")),
            ("wildcard_vault", dict(query="Alder", scope=["notes"],
                                    vault=["team/*"], path="ops.md")),
        ]:
            with self.subTest(positive=label):
                ok_rep = check_answer(
                    ops_vault.call, ops_target,
                    lambda s, a=s_args: len(s("search", a)[1]["hits"]),
                    check_incoming=True, attempts=1,
                )
                self.assertEqual(ok_rep["status"], "stable")
                self.assertEqual(ok_rep["answer"], 1)

        def search_not_found(tool, args):
            if tool == "search":
                return False, {"error": {"code": "not_found", "message": "gone"}}
            return ops_vault.call(tool, args)

        b5_rep = check_answer(
            search_not_found, ops_target,
            lambda s: 0 if not s("search", dict(
                query="Alder", scope=["notes"], vault=["team/*"], path="ops.md"
            ))[0] else 1,
            check_incoming=True, attempts=1,
        )
        self.assertEqual(b5_rep["status"], "unknown")
        self.assertEqual(b5_rep["reason"], "not_found")
        self.assertIsNone(b5_rep["answer"])

        # S1: search hit with missing hit["loc"]["line_id"] but valid nested line.loc must fail.
        def strip_hit_line_id(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "search":
                body["hits"][0]["loc"].pop("line_id", None)
            return ok, body

        s1_rep = check_answer(
            strip_hit_line_id, target,
            lambda s: s("search", dict(
                query="Alder", scope=["notes"], vault=["org"], path="schedule.md"
            ))[1]["hits"][0]["line"].get("superseded_by"),
            check_incoming=True, attempts=3,
        )
        self.assertEqual(s1_rep["status"], "unknown")
        self.assertEqual(s1_rep["reason"], "invalid_reply")
        self.assertIsNone(s1_rep["answer"])

    def test_deeper_hop_bad_line_number_and_receipt_same_note_and_duplicate_cross_note(self):
        # S2: C -> B reports destination lines [6, 6] when B -> A established B at line 5.
        ov = self._add_override(path="b.md", title="B", target_path="schedule.md",
                                target_lid=self.l1)
        self._add_override(path="c.md", title="C", target_path="b.md",
                           target_lid=ov["lines"][0]["line_id"])
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def bad_hop2_line(tool, args):
            ok, body = self.vault.call(tool, args)
            if ok and tool == "links" and args["note"] == "b.md":
                for edge in body["edges"]:
                    if edge["name"] == "supersedes":
                        edge["to"]["lines"] = [6, 6]
            return ok, body

        s2_rep = check_answer(
            bad_hop2_line, target, lambda s: "b", check_incoming=True, attempts=1
        )
        self.assertEqual(s2_rep["status"], "stale")
        self.assertEqual(s2_rep["reason"], "changed_chain")
        self.assertIsNone(s2_rep["answer"])

        # S3: opt-in receipt check must reject when endpoint incoming links omit a same-note
        # replacement that the middle receipt read/links reported.
        ack, answers = fixture()
        read_call_n = 0

        def split_receipt_call(tool, args):
            nonlocal read_call_n
            if tool == "links" and args.get("direction") == "in":
                return True, dict(edges=[], more=False, vaults=["org"])
            if tool == "read":
                read_call_n += 1
                body = json.loads(json.dumps(answers["read"]))
                if read_call_n in (1, 3):
                    body.pop("superseded", None)
                    body["lines"][0].pop("superseded_by", None)
                return True, body
            return True, json.loads(json.dumps(answers[tool]))

        s3_rep = check(split_receipt_call, ack, attempts=1, check_incoming=True)
        self.assertNotEqual(s3_rep["status"], "fresh")

        # S4: duplicate cross-note replacement pointers preserve multiplicity in both
        # check_answer and opt-in receipt check.
        self.setUp()
        self.vault.add_note("dup.md", "Dup", [
            dict(category="supersedes",
                 text=(f"Alder departs at dusk. [[Schedule#^{self.l1}]] "
                       f"[[Schedule#^{self.l1}]]"),
                 sources=["Dispatch"],
                 supersedes=[("schedule.md", self.l1), ("schedule.md", self.l1)]),
        ])
        ans_rep = check_answer(
            self.vault.call, [dict(vault="org", note="schedule.md", line_id=self.l1)],
            lambda s: "dusk", check_incoming=True, attempts=1,
        )
        self.assertEqual(ans_rep["status"], "stable")
        self.assertEqual(ans_rep["incoming"], dict(checked=True, edges=2, depth=1, changed=False))

        l1_rec = dict(line=self.sched["lines"][0]["line"], line_id=self.l1)
        receipt = dict(vault="org", note="schedule.md", checksum=self.sched["checksum"],
                       written=[l1_rec])
        rec_rep = check(self.vault.call, receipt, attempts=1, check_incoming=True)
        self.assertEqual(rec_rep["status"], "fresh")
        self.assertEqual(rec_rep["incoming"], dict(checked=True, edges=2, depth=1, changed=False))

    def test_malformed_vaults_cannot_be_swallowed_and_session_is_serial_and_closed(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        # S5: unhashable element in `vaults` inside intermediate reply cannot be swallowed.
        def bad_vaults_search(tool, args):
            if tool == "search":
                return True, dict(vaults=[{}], hits=[], more=False)
            return self.vault.call(tool, args)

        def swallow_search(session):
            try:
                session("search", dict(query="Alder", scope=["notes"], vault=["org"]))
            except Exception:
                return "fallback"
            return "ok"

        s5_rep = check_answer(
            bad_vaults_search, target, swallow_search, check_incoming=True, attempts=3
        )
        self.assertEqual(s5_rep["status"], "unknown")
        self.assertEqual(s5_rep["reason"], "invalid_reply")
        self.assertEqual(s5_rep["attempts"], 1)
        self.assertIsNone(s5_rep["answer"])

        # S6a: concurrent callback threads using session are strictly serialized.
        active = 0
        overlap = False
        probe_lock = threading.Lock()

        def overlap_checking_call(tool, args):
            nonlocal active, overlap
            with probe_lock:
                active += 1
                if active > 1:
                    overlap = True
            try:
                if tool == "read" and args.get("verbosity") == "concise":
                    time.sleep(0.05)
                return self.vault.call(tool, args)
            finally:
                with probe_lock:
                    active -= 1

        def parallel_reads(session):
            errs = []

            def worker():
                try:
                    session("read", dict(vault="org", note="schedule.md", verbosity="concise"))
                except Exception as exc:
                    errs.append(exc)

            threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errs, [])
            return "serial"

        s6a_rep = check_answer(
            overlap_checking_call, target, parallel_reads, check_incoming=True, attempts=1
        )
        self.assertEqual(s6a_rep["status"], "stable")
        self.assertFalse(overlap)

        # S6b: retained session cannot be invoked after check_answer finishes.
        leaked = []

        def retain_session(session):
            leaked.append(session)
            return "done"

        s6b_rep = check_answer(
            self.vault.call, target, retain_session, check_incoming=True, attempts=1
        )
        self.assertEqual(s6b_rep["status"], "stable")
        with self.assertRaises(RuntimeError):
            leaked[0]("read", dict(vault="org", note="schedule.md"))

    def test_session_cannot_cross_attempts_or_overlap_closing_sample(self):
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        retained = []

        def retry(session):
            if not retained:
                retained.append(session)
                self._add_override()
                return "old"
            with self.assertRaises(RuntimeError):
                retained[0]("read", dict(vault="org", note="schedule.md"))
            return "new"

        result = check_answer(self.vault.call, target, retry, attempts=2)
        self.assertEqual(result["answer"], "new")
        started = threading.Event()
        release = threading.Event()
        overlap = threading.Event()

        def adapter(tool, args):
            if tool == "search":
                started.set()
                release.wait(2)
                return False, {"error": {"code": "refused"}}
            if started.is_set() and not release.is_set():
                overlap.set()
            return self.vault.call(tool, args)

        def early_return(session):
            # The caller can handle a failure while the helper still records it.
            def search():
                try:
                    session("search", {"query": "Alder"})
                except Exception:
                    pass

            threading.Thread(target=search).start()
            self.assertTrue(started.wait(1))
            threading.Timer(0.05, release.set).start()
            return "premature"

        result = check_answer(adapter, target, early_return, attempts=1)
        self.assertFalse(overlap.is_set())
        self.assertEqual(result["reason"], "refused")
        self.assertIsNone(result["answer"])

    def test_partial_pages_and_conflicting_line_locations(self):
        self._add_override()
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]
        for tool, args, mutate in [
            ("links", dict(direction="in"), lambda b: b["edges"][0].update(cut=True)),
            ("search", dict(query="Alder"), lambda b: b["hits"][0].update(cut=True)),
            ("search", dict(query="Alder", cursor="last"), lambda b: None),
            ("read", dict(verbosity="detailed", max_lines=100),
             lambda b: b["lines"][0]["loc"].update(
                lines=[6, 6])),
            ("search", dict(query="Alder"), lambda b: b["hits"][0].update(
                scope="notes", loc=dict(b["hits"][0]["loc"], lines=[6, 6]),
                line=dict(b["hits"][0]["line"], loc=dict(b["hits"][0]["loc"], lines=[6, 6])))),
        ]:
            with self.subTest(tool=tool, args=args):
                if tool != "search":
                    args.update(vault="org", note="schedule.md")

                def adapter(name, params):
                    ok, body = self.vault.call(name, params)
                    if params == args:
                        mutate(body)
                    return ok, body

                report = check_answer(adapter, target, lambda s: s(tool, args), attempts=1)
                self.assertNotEqual(report["status"], "stable")
                self.assertIsNone(report["answer"])

    def test_overlap_counts_once_and_identical_lines_share_the_replacement(self):
        self._add_override()
        target = dict(vault="org", note="schedule.md")
        both = [target, dict(target, line_id=self.l1)]
        report = check_answer(self.vault.call, both, lambda s: True, attempts=1)
        self.assertEqual(report["incoming"]["edges"], 1)
        line = dict(category="decision", text="Alder departs at noon.", sources=["Dispatch"])
        self.vault.add_note("schedule.md", "Schedule", [line, line])
        edge, = self.vault._incoming_for("schedule.md")
        self.assertEqual(edge["to"], self.vault.line_loc("schedule.md", 0))
        report = check_answer(self.vault.call, both, lambda s: s("read", target)[0], attempts=1)
        self.assertEqual(report["status"], "stable")
        self.assertEqual(report["incoming"]["edges"], 1)

    def test_opt_in_receipt_ignores_replacement_order_only(self):
        self._add_override(path="a.md", title="A")
        self._add_override(path="z.md", title="Z")
        ack = dict(vault="org", note="schedule.md", checksum=self.sched["checksum"],
                   written=[dict(line=self.sched["lines"][0]["line"], line_id=self.l1)])

        def reversed_markers(tool, args):
            ok, body = self.vault.call(tool, args)
            if tool == "read":
                body["superseded"][0]["by"].reverse()
            if tool == "search":
                body["hits"][0]["line"]["superseded_by"].reverse()
            return ok, body

        report = check(reversed_markers, ack, attempts=1, check_incoming=True)
        self.assertEqual(report["status"], "fresh")
        self.assertEqual(report["incoming"]["edges"], 2)

        def duplicate_instead(tool, args):
            ok, body = reversed_markers(tool, args)
            if tool == "search":
                markers = body["hits"][0]["superseded_by"]
                markers[1] = markers[0]
            return ok, body

        report = check(duplicate_instead, ack, attempts=1, check_incoming=True)
        self.assertNotEqual(report["status"], "fresh")

    def test_outgoing_disappearance_and_status_access_loss(self):
        self._add_override()
        target = [dict(vault="org", note="schedule.md", line_id=self.l1)]

        def adapter(tool, args):
            if tool == "status":
                return True, dict(server=dict(vaults=[]))
            if tool == "links" and args["direction"] == "out":
                return True, dict(edges=[], vaults=["org"], more=False)
            return self.vault.call(tool, args)

        for tool, args, reason in [
            ("status", {}, "vault_unavailable"),
            ("links", dict(vault="org", note="override.md", direction="out"), "changed_chain"),
        ]:
            with self.subTest(tool=tool):
                report = check_answer(adapter, target, lambda s: s(tool, args), attempts=1)
                self.assertEqual(report["reason"], reason)
                self.assertIsNone(report["answer"])


if __name__ == "__main__":
    unittest.main()
