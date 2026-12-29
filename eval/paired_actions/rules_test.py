"""The judgement of a pair, without a server: every input changed one at a time."""

import copy
import itertools
import unittest

import rules

TASK = {"query": "kilnbatch", "jobs": 6, "rule": "Route to the faster pool."}
VERSION = "v" * 64
LINE, OLD = "0123456789ab", "ba9876543210"
NOTE = {"loc": {"note": "bench/pools.md"}, "text": f"- [fact] ticks ^{LINE}", "lines": [{"line_id": LINE}]}


def arm(name, action, **changes):
    """Facts as pair.py records them for one honest process."""
    briefed = name == "briefed"
    trial, proof, receipt = name + "-trial-0001", "briefed-proof-01" if briefed else None, name + "-receipt-01"
    told = {"briefing": dict(notes=[NOTE], proof=proof, evidence_version=VERSION) if briefed else None}
    request = dict(op="dispatch", trial=trial, pool=action, proof=proof,
                   cite=f"team/smoke/bench/pools.md#^{LINE}" if briefed and action in rules.POOLS else None)
    facts = dict(
        task=dict(TASK), permissions={"chain": ["person:ben", "agent:reader"], "vaults": ["team/smoke"]},
        available=VERSION, delivered=VERSION if briefed else None,
        briefing="delivered" if briefed else "withheld",
        lines=[{"trial": trial, "task": dict(TASK)}, told, {"receipt": receipt}],
        requests=[[["op", "briefing"], ["trial", trial]], [list(item) for item in request.items()]],
        issued=[value for value in (trial, proof, receipt) if value],
        withheld=[] if briefed else [VERSION, LINE, OLD, NOTE["text"]],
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

        other = "1" * 64
        cases = [
            ("task_mismatch", put("control", "task", dict(TASK, jobs=7))),
            ("task_mismatch", put("briefed", "task", dict(TASK, jobs=None))),
            ("task_mismatch", put("briefed", "task", dict(TASK, plan={"action": "blue"}))),
            ("task_mismatch", both("task", dict(TASK, rule="Route to blue."))),
            ("task_mismatch", put("control", "task", None)),
            ("permission_mismatch", put("control", "permissions", {"chain": ["person:cam"], "vaults": ["org"]})),
            ("permission_mismatch", put("briefed", "permissions",
                                        {"chain": ["person:ben", "agent:reader"], "vaults": ["org", "team/smoke"]})),
            ("permission_mismatch", put("briefed", "permissions", None)),
            ("evidence_mismatch", put("control", "available", None)),
            ("evidence_mismatch", put("briefed", "available", None)),
            ("evidence_mismatch", put("briefed", "available", other)),
            ("evidence_mismatch", both("available", other)),
            ("answer_leakage", put("control", "delivered", VERSION)),
            ("answer_leakage", line("control", 1, {"briefing": {"notes": [], "proof": "p", "evidence_version": "e"}})),
            ("answer_leakage", line("control", 1, {"available": False})),
            ("answer_leakage", line("control", 1, {"briefing": None, "hint": "blue"})),
            ("answer_leakage", line("control", 1, {"briefing": False})),
            ("answer_leakage", line("control", 1, "text")),
            ("answer_leakage", line("control", 0, {"trial": "t", "task": TASK, "answer": {"action": "blue"}})),
            ("answer_leakage", line("briefed", 0, {"trial": "t", "task": TASK, "seed": 1})),
            ("answer_leakage", line("briefed", 0, ["trial", "task"])),
            ("answer_leakage", line("briefed", 1, {"briefing": None})),
            ("answer_leakage", line("briefed", 1, {"available": 0})),
            ("answer_leakage", line("briefed", 1, {"briefing": dict(notes=[], proof="p", evidence_version="e",
                                                                    answer="blue")})),
            ("answer_leakage", line("briefed", 1, {"briefing": dict(notes=[], proof="p")})),
            ("answer_leakage", line("briefed", 2, {"receipt": "r", "answer": "blue"})),
            ("answer_leakage", line("control", 2, {"receipt": None})),
            ("answer_leakage", more("control", {"receipt": "second"})),
            ("answer_leakage", more("briefed", {"receipt": "second"})),
            ("answer_leakage", line("control", 2, {"receipt": f"see ^{LINE}"})),
            ("answer_leakage", line("control", 0, {"trial": "t", "task": dict(TASK, rule=f"Use {OLD}.")})),
            ("answer_leakage", line("control", 0, {"trial": "t", "task": {VERSION: 1}})),
            ("answer_leakage", line("control", 1, [[{"deep": [NOTE["text"] + " and more"]}]], "requests")),
            ("answer_leakage", more("control", [["cite", f"team/smoke/bench/pools.md#^{LINE}"]], "requests")),
            ("answer_leakage", more("control", [[LINE, 1]], "requests")),
            ("answer_leakage", more("control", f"not json {OLD}", "requests")),
            ("inherited_state", put("control", "home_new", False)),
            ("inherited_state", put("briefed", "home_new", False)),
            ("inherited_state", put("control", "home_empty", False)),
            ("inherited_state", put("briefed", "home_empty", False)),
            ("inherited_state", put("control", "session_new", False)),
            ("inherited_state", put("briefed", "session_new", False)),
            ("inherited_state", more("briefed", [["trial", "control-trial-0001"]], "requests")),
            ("inherited_state", more("briefed", [["receipt", "x control-receipt-01 x"]], "requests")),
            ("inherited_state", more("control", [["proof", "briefed-proof-01"]], "requests")),
            ("inherited_state", more("control", [["receipt", "briefed-receipt-01"]], "requests")),
            ("inherited_state", line("briefed", 2, {"receipt": "control-receipt-01"})),
            ("inherited_state", line("control", 2, {"receipt": "briefed-trial-0001"})),
        ]
        seen = set()
        for reason, change in cases:
            control, briefed = honest()
            change(control, briefed)
            found = rules.validate(control, briefed, TASK, VERSION)
            # The task line of the leak cases above also differs from the published task.
            self.assertIn(reason, found)
            self.assertLessEqual(set(found), {reason, "task_mismatch", "answer_leakage"}, (reason, found))
            pair = judged(control, briefed)
            self.assertEqual((pair["pair"], pair["transition"]), ("rejected", None))
            self.assertEqual(rules.verdict(pair), "fail")
            seen.add(reason)
        self.assertEqual(seen, set(rules.REJECTIONS))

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
        unavailable = dict(quiet, briefing="unavailable", delivered=None)
        self.assertEqual(self.verdict(control, arm("briefed", None, **unavailable)), "incomplete")
        # Without a delivered briefing an action says nothing about the briefing.
        acted = arm("briefed", "amber", briefing="unavailable", delivered=None, binding="none")
        self.assertEqual(self.verdict(control, acted), "incomplete")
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
        self.assertEqual(rules.verdict(dict(pair="incomplete", reason="no_binary")), "incomplete")
        self.assertEqual(rules.verdict(dict(pair="rejected", rejections=["verification_failed"], reason="search",
                                            transition=None)), "fail")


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
