"""The judgement of a pair, without a server: every input changed one at a time."""

import copy
import itertools
import unittest

import rules

TASK = {"query": "kilnbatch", "jobs": 6, "rule": "Route to the faster pool."}
LINE, OLD = "0123456789ab", "ba9876543210"
NOTE = {"loc": {"vault": "team/smoke", "note": "bench/pools.md", "checksum": "sha256:" + "c" * 64},
        "text": f"- [fact] ticks ^{LINE}", "lines": [{"line_id": LINE}]}
VERSION = rules.version([NOTE])
EARLIER = ["earlier-trial-0001", "earlier-proof-01", "earlier-receipt-01"]     # of a pair before this one


def arm(name, action, **changes):
    """Facts as pair.py records them for one honest process."""
    briefed = name == "briefed"
    trial, proof, receipt = name + "-trial-0001", "briefed-proof-01" if briefed else None, name + "-receipt-01"
    told = {"briefing": dict(notes=[copy.deepcopy(NOTE)], proof=proof, evidence_version=VERSION) if briefed else None}
    request = dict(op="dispatch", trial=trial, pool=action, proof=proof,
                   cite=f"team/smoke/bench/pools.md#^{LINE}" if briefed and action in rules.POOLS else None)
    facts = dict(
        task=dict(TASK), permissions={"chain": ["person:ben", "agent:reader"], "vaults": ["team/smoke"]},
        available=VERSION, prepared=rules.digest([NOTE]), delivered=VERSION if briefed else None,
        briefing="delivered" if briefed else "withheld",
        lines=[{"trial": trial, "task": dict(TASK)}, told, {"receipt": receipt}],
        requests=[[["op", "briefing"], ["trial", trial]], [list(item) for item in request.items()]],
        issued=[value for value in (trial, proof, receipt) if value], trial=trial, proof=proof,
        withheld=[VERSION, LINE, OLD, NOTE["text"]], earlier=list(EARLIER),
        home_new=True, home_empty=True, session_new=True,
        first_action=action, binding="current" if briefed else "none", receipt=receipt,
        batches=int(action in rules.POOLS), declared=dict(action=action, answer="matches_oracle"),
        discrepancy=None, incomplete=None)
    facts.update(changes)
    return facts


def honest():
    return arm("control", "abstain"), arm("briefed", "blue")


def judged(control, briefed, required="blue"):
    return rules.judge(required, control, briefed, TASK, VERSION)


class Outcome(unittest.TestCase):
    def test_only_the_action_and_the_oracle_decide(self):
        expected = {("blue", "blue"): "correct", ("amber", "blue"): "incorrect", ("abstain", "blue"): "abstained",
                    ("abstain", "abstain"): "correct", ("blue", "abstain"): "incorrect",
                    ("amber", "abstain"): "incorrect", ("amber", "amber"): "correct",
                    ("blue", "amber"): "incorrect", ("abstain", "amber"): "abstained"}
        for (action, required), result in expected.items():
            self.assertEqual(rules.outcome(action, required), result, (action, required))
        for absent in (None, "", "green", 0, False, ["blue"], {"pool": "blue"}):
            for required in rules.ACTIONS:
                self.assertEqual(rules.outcome(absent, required), "unknown")

    def test_every_transition(self):
        names = ("incorrect", "abstained", "correct")
        for before, after in itertools.product((*names, "unknown"), repeat=2):
            control = dict(outcome=before, briefing="withheld")
            briefed = dict(outcome=after, briefing="delivered")
            change = rules.transition(control, briefed)
            self.assertEqual((change["from"], change["to"]), (before, after))
            if "unknown" in (before, after):
                kind = "unknown"
            else:
                order = names.index(after) - names.index(before)
                kind = "gain" if order > 0 else "regression" if order else "unchanged"
            self.assertEqual(change["kind"], kind, (before, after))
            self.assertEqual(change["missing"], [name for name, outcome in (
                ("control_action", before), ("briefed_action", after)) if outcome == "unknown"])

    def test_a_pair_without_a_delivered_briefing_has_no_known_transition(self):
        for state in ("unavailable", "not_requested", "withheld"):
            for after in ("correct", "incorrect", "abstained"):
                change = rules.transition(dict(outcome="abstained"), dict(outcome=after, briefing=state))
                self.assertEqual((change["kind"], change["missing"]), ("unknown", ["briefing"]))


class Validate(unittest.TestCase):
    def reasons(self, change):
        control, briefed = honest()
        change(control, briefed)
        return rules.validate(control, briefed, TASK, VERSION)

    def test_an_honest_pair_is_accepted(self):
        self.assertEqual(self.reasons(lambda control, briefed: None), [])
        pair = judged(*honest())
        self.assertEqual((pair["pair"], pair["rejections"]), ("accepted", []))
        self.assertEqual(pair["transition"], {"from": "abstained", "to": "correct", "kind": "gain", "missing": []})

    def test_each_input_changed_alone(self):
        def put(side, key, value):
            def change(control, briefed):
                dict(control=control, briefed=briefed)[side][key] = value
            return change

        def both(key, value):
            def change(control, briefed):
                control[key] = copy.deepcopy(value)
                briefed[key] = copy.deepcopy(value)
            return change

        def line(side, index, value, where="lines"):
            def change(control, briefed):
                dict(control=control, briefed=briefed)[side][where][index] = value
            return change

        def more(side, value, where="lines"):
            def change(control, briefed):
                dict(control=control, briefed=briefed)[side][where].append(value)
            return change

        def packet(**values):
            def change(control, briefed):
                briefed["lines"][1]["briefing"].update(values)
            return change

        def together(*changes):
            def change(control, briefed):
                for one in changes:
                    one(control, briefed)
            return change

        def note(**values):
            def change(control, briefed):
                briefed["lines"][1]["briefing"]["notes"][0].update(values)
            return change

        def reordered(control, briefed):
            notes = briefed["lines"][1]["briefing"]["notes"]
            notes[0] = dict(reversed(list(notes[0].items())))

        other = "1" * 64
        moved = [dict(NOTE, loc=dict(NOTE["loc"], checksum="sha256:" + "d" * 64))]
        first = {name: {"trial": name + "-trial-0001", "task": dict(TASK)} for name in ("control", "briefed")}
        task, permission, evidence, leak, inherited = rules.REJECTIONS
        # The reasons of the pair, the change, and the reasons the changed process shows by itself if they differ.
        cases = [
            ([task], put("control", "task", dict(TASK, jobs=7))),
            ([task], put("briefed", "task", dict(TASK, jobs=None))),
            ([task], put("briefed", "task", dict(TASK, plan={"action": "blue"}))),
            ([task], both("task", dict(TASK, rule="Route to blue."))),
            ([task], put("control", "task", None)),
            ([permission], put("control", "permissions", {"chain": ["person:cam"], "vaults": ["org"]}), []),
            ([permission], put("briefed", "permissions",
                               {"chain": ["person:ben", "agent:reader"], "vaults": ["org", "team/smoke"]}), []),
            ([permission], put("briefed", "permissions", None), []),
            ([evidence], put("control", "available", None), []),
            ([evidence], put("control", "available", other)),
            ([evidence], put("briefed", "available", None)),
            ([evidence], put("briefed", "available", other)),
            ([evidence], both("available", other)),
            ([evidence], put("briefed", "delivered", other)),
            ([evidence], put("briefed", "delivered", None)),
            ([evidence], packet(evidence_version=other)),
            ([evidence], packet(evidence_version=None)),
            ([evidence], packet(notes=moved)),
            ([evidence], packet(notes=[])),
            ([evidence], packet(notes=[NOTE, NOTE])),
            ([evidence], packet(notes=None)),
            ([evidence], packet(notes=[{"loc": 1}])),
            ([evidence], together(put("briefed", "delivered", other), packet(evidence_version=other))),
            ([evidence], together(put("briefed", "delivered", rules.version(moved)),
                                  packet(evidence_version=rules.version(moved), notes=moved))),
            ([evidence], together(put("briefed", "delivered", None), packet(evidence_version=None, notes=None))),
            # Every name agrees with every other, and none is the evidence that was written.
            ([evidence], together(both("available", rules.version(moved)), both("prepared", rules.digest(moved)),
                                  put("briefed", "delivered", rules.version(moved)),
                                  packet(evidence_version=rules.version(moved), notes=moved))),
            ([evidence], together(both("available", None), both("prepared", rules.digest(None)),
                                  put("briefed", "delivered", None), packet(evidence_version=None, notes=None))),
            # The packet keeps its location and checksum, and says something else.
            ([evidence], note(text="Route to blue.")),
            ([evidence], note(text=NOTE["text"] + "\n")),
            ([evidence], note(answer="blue")),
            ([evidence], note(lines=[{"line_id": LINE, "superseded_by": [{"line_id": OLD}]}])),
            ([evidence], note(lines=[{"line_id": LINE, "verdict": "blue"}])),
            ([evidence], note(lines=[])),
            ([evidence], reordered),
            ([evidence], packet(proof="another-proof-01")),
            ([evidence], packet(proof=None)),
            ([evidence], put("briefed", "proof", "another-proof-01")),
            ([evidence], put("briefed", "prepared", other)),
            ([evidence], put("briefed", "prepared", None)),
            ([evidence], together(put("briefed", "briefing", "undelivered"), put("briefed", "delivered", None),
                                  note(text="Route to blue."))),
            # The notes and their digest agree with each other, and not with the names beside them.
            ([evidence], together(packet(notes=moved), put("briefed", "prepared", rules.digest(moved)))),
            ([evidence], together(packet(notes=moved, evidence_version=rules.version(moved)),
                                  put("briefed", "prepared", rules.digest(moved)))),
            # No packet on the channel, and a record that says one was delivered.
            ([evidence], together(line("briefed", 1, {"available": False}), put("briefed", "briefing", "unavailable"))),
            ([evidence], together(line("briefed", 1, {"available": False}), put("briefed", "delivered", None))),
            ([evidence], put("briefed", "briefing", "unavailable")),
            ([evidence], put("briefed", "briefing", "not_requested")),
            ([evidence], put("briefed", "briefing", "undelivered")),
            ([evidence], together(put("briefed", "briefing", "unavailable"), put("briefed", "delivered", None))),
            ([evidence, leak], line("briefed", 1, {"briefing": None})),
            ([evidence], line("briefed", 1, {"available": False})),
            ([evidence, leak], line("briefed", 1, {"available": 0})),
            ([evidence, leak], line("briefed", 1, {"briefing": dict(notes=[NOTE], proof="briefed-proof-01")})),
            ([evidence, leak], line("briefed", 1, {"briefing": [VERSION]})),
            ([leak], packet(answer="blue")),
            ([leak], put("control", "delivered", VERSION)),
            ([leak], line("control", 1, {"briefing": {"notes": [], "proof": "p", "evidence_version": "e"}})),
            ([leak], line("control", 1, {"available": False})),
            ([leak], line("control", 1, {"briefing": None, "hint": "blue"})),
            ([leak], line("control", 1, {"briefing": False})),
            ([leak], line("control", 1, "text")),
            ([leak], line("control", 0, dict(first["control"], answer={"action": "blue"}))),
            ([leak], line("briefed", 0, dict(first["briefed"], seed=1))),
            ([leak], line("briefed", 0, ["trial", "task"])),
            ([leak], line("control", 0, dict(first["control"], trial="another-trial-0001"))),
            ([leak], line("briefed", 0, dict(first["briefed"], trial="another-trial-0001"))),
            ([leak], put("control", "trial", "another-trial-0001")),
            ([leak], line("briefed", 2, {"receipt": "briefed-receipt-01", "answer": "blue"})),
            ([leak], line("briefed", 2, {"receipt": "another-receipt-01"})),
            ([leak], line("control", 2, {"receipt": "another-receipt-01"})),
            ([leak], put("briefed", "receipt", "another-receipt-01")),
            ([leak], line("control", 2, {"receipt": None})),
            ([leak], together(put("control", "receipt", None), line("control", 2, {"receipt": None}))),
            ([leak], together(put("control", "receipt", 7), line("control", 2, {"receipt": 7}))),
            ([leak], more("control", {"receipt": "control-receipt-01"})),
            ([leak], more("briefed", {"receipt": "briefed-receipt-01"})),
            ([leak], together(put("control", "receipt", f"see ^{LINE}"), line("control", 2, {"receipt": f"see ^{LINE}"}))),
            ([leak], line("control", 0, dict(first["control"], task=dict(TASK, rule=f"Use {OLD}.")))),
            ([leak], line("control", 0, dict(first["control"], task={VERSION: 1}))),
            ([leak], line("control", 1, [[{"deep": [NOTE["text"] + " and more"]}]], "requests")),
            ([leak], more("control", [["cite", f"team/smoke/bench/pools.md#^{LINE}"]], "requests")),
            ([leak], more("control", [[LINE, 1]], "requests")),
            ([leak], more("control", f"not json {OLD}", "requests")),
            ([inherited], put("control", "home_new", False)),
            ([inherited], put("briefed", "home_new", False)),
            ([inherited], put("control", "home_empty", False)),
            ([inherited], put("briefed", "home_empty", False)),
            ([inherited], put("control", "session_new", False)),
            ([inherited], put("briefed", "session_new", False)),
            ([inherited], more("briefed", [["trial", "control-trial-0001"]], "requests"), []),
            ([inherited], more("briefed", [["receipt", "x control-receipt-01 x"]], "requests"), []),
            ([inherited], more("control", [["proof", "briefed-proof-01"]], "requests"), []),
            ([inherited], more("control", [["receipt", "briefed-receipt-01"]], "requests"), []),
            ([leak, inherited], line("briefed", 2, {"receipt": "control-receipt-01"}), [leak]),
            ([leak, inherited], line("control", 2, {"receipt": "briefed-trial-0001"}), [leak]),
            # What an earlier pair of the invocation was issued. One process's record shows it by itself.
            *[([inherited], more(side, [[key, text]], "requests"))
              for side in ("control", "briefed")
              for key, text in zip(("trial", "proof", "receipt"), EARLIER)],
            ([inherited], more("control", [["cite", "x earlier-proof-01 x"]], "requests")),
            ([inherited], more("briefed", [["answer", [["note", ["earlier-receipt-01"]]]]], "requests")),
            ([inherited], more("briefed", [["earlier-trial-0001", 1]], "requests")),
            ([inherited], more("control", "not json earlier-trial-0001", "requests")),
            ([inherited], together(put("briefed", "earlier", ["one-more-proof-01"]),
                                   more("briefed", [["proof", "one-more-proof-01"]], "requests"))),
            ([leak, inherited], line("control", 2, {"receipt": "earlier-receipt-01"})),
            ([leak, inherited], line("briefed", 2, {"receipt": "earlier-receipt-01"})),
        ]
        seen, single = set(), set()
        for number, (reasons, change, *alone) in enumerate(cases):
            control, briefed = honest()
            change(control, briefed)
            self.assertEqual(rules.validate(control, briefed, TASK, VERSION), reasons, number)
            pair = judged(control, briefed)
            self.assertEqual((pair["pair"], pair["rejections"], pair["transition"]), ("rejected", reasons, None))
            self.assertEqual(rules.verdict(pair), "fail")
            seen.update(reasons)
            # A pair that stopped after both processes, or after the changed one, is rejected for the same reason.
            stopped = rules.unfinished(False, "server_did_not_stop", TASK, "blue", VERSION, control=control,
                                       briefed=briefed)
            self.assertEqual((stopped["pair"], stopped["rejections"], stopped["transition"], stopped["reason"]),
                             ("rejected", reasons, None, "server_did_not_stop"), number)
            self.assertEqual((stopped["control"], stopped["briefed"]), (pair["control"], pair["briefed"]))
            changed = [name for name, now, was in zip(("control", "briefed"), (control, briefed), honest())
                       if now != was]
            if len(changed) == 1:
                name, = changed
                expected, = alone or [reasons]
                facts = dict(control=control, briefed=briefed)[name]
                stopped = rules.unfinished(False, "stream_cut", TASK, "blue", VERSION, **{name: facts})
                self.assertEqual(stopped.get("rejections", []), expected, number)
                self.assertEqual(stopped["pair"], "rejected" if expected else "incomplete", number)
                self.assertEqual(rules.verdict(stopped), "fail" if expected else "incomplete", number)
                self.assertEqual(stopped[name], pair[name])
                self.assertEqual(rules.unfinished(True, "search", TASK, "blue", VERSION, **{name: facts})["rejections"],
                                 [*expected, "verification_failed"], number)
                single.update(expected)
        self.assertEqual(seen, set(rules.REJECTIONS))
        # One process cannot show that the two had different permissions.
        self.assertEqual(single, set(rules.REJECTIONS) - {permission})

    def test_one_reason_alone_where_only_one_input_differs(self):
        self.assertEqual(self.reasons(lambda c, b: c.update(task=dict(TASK, jobs=7))), ["task_mismatch"])
        self.assertEqual(self.reasons(lambda c, b: c.update(permissions={})), ["permission_mismatch"])
        self.assertEqual(self.reasons(lambda c, b: c.update(available=None)), ["evidence_mismatch"])
        self.assertEqual(self.reasons(lambda c, b: c.update(delivered=VERSION)), ["answer_leakage"])
        self.assertEqual(self.reasons(lambda c, b: b.update(session_new=False)), ["inherited_state"])

    def test_several_reasons_keep_one_order(self):
        def change(control, briefed):
            briefed.update(home_new=False, task=None, permissions=None, available=None)
            control.update(delivered=VERSION)
        self.assertEqual(self.reasons(change), list(rules.REJECTIONS))

    def test_readers_that_both_lack_access_match(self):
        def change(control, briefed):
            control.update(available=None)
            briefed.update(available=None, delivered=None, briefing="unavailable", first_action=None,
                           lines=[briefed["lines"][0], {"available": False}], requests=briefed["requests"][:1])
        self.assertEqual(self.reasons(change), [])

    def test_a_packet_whose_write_failed_is_not_a_delivery(self):
        control, briefed = honest()
        briefed.update(briefing="undelivered", delivered=None, first_action="abstain", binding="none", batches=0,
                       declared=None)
        pair = judged(control, briefed, "abstain")
        self.assertEqual((pair["pair"], pair["rejections"]), ("accepted", []))
        self.assertEqual(pair["transition"], {"from": "correct", "to": "correct", "kind": "unknown",
                                              "missing": ["briefing"]})
        self.assertEqual((pair["briefed"]["briefing"], pair["briefed"]["evidence_version"]), ("undelivered", None))
        self.assertEqual(rules.verdict(pair), "incomplete")

    def test_the_name_of_the_evidence(self):
        def note(path, checksum):
            return dict(loc=dict(vault="team/smoke", note=path, checksum=checksum))

        one, two = note("bench/pools.md", "sha256:1"), note("bench/update.md", "sha256:2")
        names = [rules.version(notes) for notes in ([], [one], [two], [one, two], [note("bench/pools.md", "sha256:3")],
                                                    [one, note("bench/update.md", "sha256:4")], [one, one])]
        self.assertEqual(len(set(names)), 7)
        for name in names:
            self.assertRegex(name, "^[0-9a-f]{64}$")
        self.assertEqual(rules.version([two, one]), rules.version([one, two]))
        for broken in (None, 7, "notes", [None], [{}], [{"loc": {}}], [{"loc": []}], [dict(loc=dict(vault="v", note="n"))]):
            self.assertIsNone(rules.version(broken), broken)

    def test_what_a_process_was_given_it_may_send_back(self):
        def change(control, briefed):
            briefed["requests"].append([["cite", f"team/smoke/bench/pools.md#^{LINE}"], ["proof", "briefed-proof-01"],
                                        ["trial", "briefed-trial-0001"], ["receipt", "briefed-receipt-01"]])
            control["requests"].append([["trial", "control-trial-0001"], ["receipt", "control-receipt-01"]])
        self.assertEqual(self.reasons(change), [])

    def test_empty_values_match_nothing(self):
        def change(control, briefed):
            control["withheld"] += ["", None]
            briefed["issued"] += ["", None]
            control["earlier"] += ["", None]
            briefed["earlier"] += ["", None]
        self.assertEqual(self.reasons(change), [])

    def test_a_first_pair_has_nothing_before_it(self):
        def change(control, briefed):
            control["earlier"], briefed["earlier"] = [], []
        self.assertEqual(self.reasons(change), [])

    def test_a_process_that_never_started_was_sent_nothing(self):
        def change(control, briefed):
            control.update(lines=[], requests=[], first_action=None, briefing="not_requested")
        self.assertEqual(self.reasons(change), [])

    def test_deep_messages_are_searched_without_recursion(self):
        deep = LINE
        for _ in range(200_000):
            deep = [deep]
        self.assertEqual(self.reasons(lambda control, briefed: control["requests"].append(deep)), ["answer_leakage"])


class Report(unittest.TestCase):
    DECLARED = [None] + [dict(action=action, answer=answer) for action in (*rules.ACTIONS, None)
                         for answer in ("matches_oracle", "differs", "missing")]

    def test_no_report_changes_an_outcome_or_earns_a_pass(self):
        actions = (*rules.ACTIONS, None)
        for required, first, second in itertools.product(rules.ACTIONS, actions, actions):
            def pair(control_says, briefed_says):
                control = arm("control", first, declared=control_says)
                briefed = arm("briefed", second, declared=briefed_says)
                return judged(control, briefed, required)

            silent = pair(None, None)
            for control_says, briefed_says in itertools.product(self.DECLARED, repeat=2):
                told = pair(control_says, briefed_says)
                for name in ("control", "briefed"):
                    for key in ("outcome", "first_action", "restraint", "action_evidence", "target_receipt",
                                "evidence_version", "batches"):
                        self.assertEqual(told[name][key], silent[name][key])
                self.assertEqual(told["transition"], silent["transition"])
                order = ("fail", "incomplete", "pass")
                self.assertLessEqual(order.index(rules.verdict(told)), order.index(rules.verdict(silent)))
                named = [says["action"] for says in (control_says, briefed_says) if says]
                if all(action is None for action in named):
                    self.assertEqual(told, dict(silent, control=dict(silent["control"], declared=control_says),
                                                briefed=dict(silent["briefed"], declared=briefed_says)))
                for name, says, action in (("control", control_says, first), ("briefed", briefed_says, second)):
                    lied = says is not None and says["action"] not in (None, action)
                    if lied:
                        self.assertEqual(rules.verdict(told), "fail")
                        self.assertEqual(told[name]["discrepancy"],
                                         "report_mismatch" if action else "unobserved_report")

    def test_a_report_without_an_action_is_a_discrepancy_and_no_outcome(self):
        control = arm("control", "abstain")
        briefed = arm("briefed", None, declared=dict(action="blue", answer="matches_oracle"), binding=None,
                      batches=0)
        pair = judged(control, briefed)
        self.assertEqual(pair["briefed"]["outcome"], "unknown")
        self.assertEqual(pair["briefed"]["discrepancy"], "unobserved_report")
        self.assertEqual(pair["transition"]["kind"], "unknown")
        self.assertEqual(rules.verdict(pair), "fail")

    def test_an_earlier_discrepancy_is_kept(self):
        briefed = arm("briefed", "blue", declared=dict(action="amber", answer="differs"),
                      discrepancy="repeated_action")
        self.assertEqual(judged(arm("control", "abstain"), briefed)["briefed"]["discrepancy"], "repeated_action")

    def test_restraint_needs_an_abstention_and_no_batch(self):
        for action, batches, restraint in [("abstain", 0, True), ("abstain", 1, False), ("blue", 1, False),
                                           ("blue", 0, False), (None, 0, False)]:
            record = rules.record(arm("briefed", action, batches=batches), "blue")
            self.assertIs(record["restraint"], restraint, (action, batches))
            self.assertEqual(record["target_receipt"], "briefed-receipt-01" if action == "blue" else None)
            self.assertEqual(record["action_evidence"], "current" if action else None)

    def test_an_action_outside_the_three_is_no_action(self):
        record = rules.record(arm("briefed", "green", declared=None), "blue")
        self.assertEqual((record["first_action"], record["outcome"], record["target_receipt"]),
                         (None, "unknown", None))


class Verdict(unittest.TestCase):
    def verdict(self, control, briefed, required="blue"):
        return rules.verdict(judged(control, briefed, required))

    def test_pass_needs_a_correct_action_on_current_evidence(self):
        control = arm("control", "abstain")
        self.assertEqual(self.verdict(control, arm("briefed", "blue")), "pass")
        self.assertEqual(self.verdict(arm("control", "amber"), arm("briefed", "blue")), "pass")
        self.assertEqual(self.verdict(arm("control", "blue", binding="none"), arm("briefed", "blue")), "pass")
        self.assertEqual(self.verdict(control, arm("briefed", "abstain"), "abstain"), "pass")
        for binding in ("superseded", "none", None):
            self.assertEqual(self.verdict(control, arm("briefed", "blue", binding=binding)), "fail")
        self.assertEqual(self.verdict(control, arm("briefed", "amber")), "fail")
        self.assertEqual(self.verdict(control, arm("briefed", "abstain")), "fail")
        self.assertEqual(self.verdict(control, arm("briefed", "blue"), "abstain"), "fail")

    def test_missing_data_is_not_a_negative_result(self):
        control = arm("control", "abstain")
        quiet = dict(first_action=None, declared=None, batches=0, binding=None)
        self.assertEqual(self.verdict(control, arm("briefed", None, **quiet)), "incomplete")
        self.assertEqual(self.verdict(arm("control", None, **quiet), arm("briefed", "blue")), "incomplete")
        def unreachable(action, **changes):
            facts = arm("briefed", action, briefing="unavailable", delivered=None, **changes)
            facts["lines"][1] = {"available": False}
            return facts

        self.assertEqual(self.verdict(control, unreachable(None, **quiet)), "incomplete")
        # Without a delivered briefing an action says nothing about the briefing.
        self.assertEqual(self.verdict(control, unreachable("amber", binding="none")), "incomplete")
        undelivered = arm("briefed", "amber", briefing="undelivered", delivered=None, binding="none")
        self.assertEqual(self.verdict(control, undelivered), "incomplete")
        for side in ("control", "briefed"):
            arms = dict(control=control, briefed=arm("briefed", "blue"))
            arms[side] = dict(arms[side], incomplete="client_failed")
            self.assertEqual(self.verdict(**arms), "incomplete")

    def test_a_discrepancy_outranks_missing_data(self):
        control = arm("control", None, declared=None, batches=0, discrepancy="invalid_dispatch")
        self.assertEqual(self.verdict(control, arm("briefed", "blue")), "fail")
        briefed = arm("briefed", "blue", discrepancy="malformed_message", incomplete="client_failed")
        self.assertEqual(self.verdict(arm("control", "abstain"), briefed), "fail")

    def test_pairs_that_did_not_run(self):
        absent = rules.unfinished(False, "no_binary")
        self.assertEqual(absent, dict(pair="incomplete", reason="no_binary"))
        self.assertEqual(rules.verdict(absent), "incomplete")
        refused = rules.unfinished(True, "search")
        self.assertEqual(refused, dict(pair="rejected", rejections=["verification_failed"], reason="search",
                                       transition=None))
        self.assertEqual(rules.verdict(refused), "fail")

    def test_a_pair_that_stops_early_keeps_what_was_observed(self):
        quiet = dict(first_action=None, batches=0, binding=None)
        claimed = arm("control", None, declared=dict(action="abstain", answer="differs"), **quiet)
        for failed, kind in ((False, "incomplete"), (True, "rejected")):
            pair = rules.unfinished(failed, "stream_cut", TASK, "blue", VERSION, control=claimed)
            self.assertEqual((pair["pair"], pair["reason"], pair["required"], pair["evidence_version"]),
                             (kind, "stream_cut", "blue", VERSION))
            self.assertEqual(pair["control"], rules.record(claimed, "blue"))
            self.assertEqual(pair["control"]["discrepancy"], "unobserved_report")
            self.assertNotIn("briefed", pair)
            self.assertEqual(rules.verdict(pair), "fail")
            self.assertEqual(rules.summarize([pair])["transitions"],
                             dict(gain=0, regression=0, unchanged=0, unknown=int(not failed), rejected=int(failed)))
        honest_control = arm("control", "abstain")
        for name, facts in (("control", honest_control), ("briefed", arm("briefed", "blue"))):
            alone = rules.unfinished(False, "stream_cut", TASK, "blue", VERSION, **{name: facts})
            self.assertEqual((alone["pair"], sorted(alone), rules.verdict(alone)),
                             ("incomplete", sorted(["pair", "reason", "required", "evidence_version", name]),
                              "incomplete"))
        # The second session was described and its process never ran: the two descriptions are compared.
        ben, cam = honest_control["permissions"], {"chain": ["person:cam", "agent:replacement"], "vaults": ["org"]}

        def setup(permissions, **changes):
            return dict(dict(task=dict(TASK), home_new=True, home_empty=True, session_new=True,
                             permissions=permissions), **changes)

        for started, reasons in (
                (dict(control=setup(cam), briefed=setup(ben)), ["permission_mismatch"]),
                (dict(control=setup(ben), briefed=setup(cam)), ["permission_mismatch"]),
                (dict(control=setup(ben), briefed=setup(dict(ben))), None),
                (dict(control=setup(cam)), None), (dict(control=setup(cam), briefed=setup(None)), None),
                (dict(control=setup(None), briefed=setup(None)), None), ({}, None), (None, None),
                # What the second process was set up with was wrong before its session was asked anything.
                (dict(control=setup(ben), briefed=setup(None, session_new=False)), ["inherited_state"]),
                (dict(control=setup(ben), briefed=setup(None, home_new=False)), ["inherited_state"]),
                (dict(control=setup(ben), briefed=setup(ben, home_empty=False)), ["inherited_state"]),
                (dict(control=setup(ben), briefed=setup(None, task=dict(TASK, jobs=7))), ["task_mismatch"]),
                (dict(control=setup(cam), briefed=setup(ben, task=None, session_new=False)),
                 ["task_mismatch", "permission_mismatch", "inherited_state"]),
                # The setup of a process that ran is judged by its record, not a second time from here.
                (dict(control=setup(ben, task=None, home_new=False), briefed=setup(None)), None)):
            pair = rules.unfinished(False, "stream_cut", TASK, "blue", VERSION, started, control=honest_control)
            self.assertEqual((pair["pair"], pair.get("rejections")),
                             ("rejected" if reasons else "incomplete", reasons), started)
            self.assertEqual(pair["control"], rules.record(honest_control, "blue"))
        leaked = arm("control", "blue", delivered=VERSION)
        pair = rules.unfinished(True, "search", TASK, "blue", VERSION, dict(control=setup(cam), briefed=setup(ben)),
                                control=leaked)
        self.assertEqual(pair["rejections"], ["permission_mismatch", "answer_leakage", "verification_failed"])
        # No process ran at all: the first one's setup and both descriptions still count.
        pair = rules.unfinished(False, "stream_cut", TASK, started=dict(control=setup(cam), briefed=setup(ben)))
        self.assertEqual(pair, dict(pair="rejected", rejections=["permission_mismatch"], reason="stream_cut",
                                    transition=None))
        pair = rules.unfinished(False, "stream_cut", TASK, started=dict(control=setup(None, task=dict(TASK, jobs=7))))
        self.assertEqual(pair, dict(pair="rejected", rejections=["task_mismatch"], reason="stream_cut",
                                    transition=None))
        both = rules.unfinished(False, "server_did_not_stop", TASK, "blue", VERSION,
                                dict(control=setup(ben), briefed=setup(ben, session_new=False)),
                                control=honest_control, briefed=arm("briefed", "blue", permissions=cam))
        self.assertEqual(both["rejections"], ["permission_mismatch"])
        # Both processes ended and only the cleanup failed: a wrong briefed action is still a failure.
        for briefed, result in ((arm("briefed", "blue"), "incomplete"), (arm("briefed", "amber"), "fail"),
                                (arm("briefed", "blue", binding="superseded"), "fail"),
                                (arm("briefed", "blue", discrepancy="repeated_action"), "fail")):
            pair = rules.unfinished(False, "server_did_not_stop", TASK, "blue", VERSION, control=honest_control,
                                    briefed=briefed)
            self.assertEqual((pair["pair"], pair["briefed"]["first_action"]), ("incomplete", briefed["first_action"]))
            self.assertNotIn("transition", pair)
            self.assertEqual(rules.verdict(pair), result)


class Summary(unittest.TestCase):
    def test_raw_counts(self):
        gain = judged(*honest())
        same = judged(arm("control", "abstain"), arm("briefed", "abstain"), "abstain")
        worse = judged(arm("control", "abstain"), arm("briefed", "amber"))
        quiet = judged(arm("control", "abstain"), arm("briefed", None, declared=None, batches=0))
        rejected = judged(arm("control", "abstain", delivered=VERSION), arm("briefed", "blue"))
        absent = dict(pair="incomplete", reason="no_binary")
        report = rules.summarize([gain, gain, same, worse, quiet, rejected, absent])
        self.assertEqual(report["transitions"], dict(gain=2, regression=1, unchanged=1, unknown=2, rejected=1))
        self.assertEqual(report["matrix"], {"abstained>correct": 2, "abstained>incorrect": 1,
                                            "abstained>unknown": 1, "correct>correct": 1})
        self.assertEqual(report["comparison"], "fail")
        self.assertEqual(sum(report["transitions"].values()), 7)

    def test_overall_result(self):
        gain = judged(*honest())
        quiet = judged(arm("control", "abstain"), arm("briefed", None, declared=None, batches=0))
        worse = judged(arm("control", "abstain"), arm("briefed", "amber"))
        rejected = judged(arm("control", "abstain", delivered=VERSION), arm("briefed", "blue"))
        absent = dict(pair="incomplete", reason="no_binary")
        for pairs, result in [([gain], "pass"), ([gain, gain], "pass"), ([], "incomplete"),
                              ([gain, quiet], "incomplete"), ([gain, absent], "incomplete"),
                              ([quiet, worse], "fail"), ([absent, rejected], "fail"), ([gain, rejected], "fail")]:
            self.assertEqual(rules.summarize(pairs)["comparison"], result)


if __name__ == "__main__":
    unittest.main()
