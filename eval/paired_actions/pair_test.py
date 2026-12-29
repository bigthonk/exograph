"""Pairs of real processes against a local server. EXOGRAPH selects a trusted build."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import pair
import rules
import run
from score import TASK, measure, pools

BINARY = os.environ.get("EXOGRAPH", run.BINARY)
SCRIPT = [sys.executable, "-I", str(pair.HERE / "client.py")]
HEX = "^[0-9a-f]{64}$"
SEEDS = [(1, "amber", "blue"), (2, "blue", "amber")]       # the first calibration's pool, then the other
PRELUDE = f"""
import json, os, sys
sys.path.insert(0, {str(pair.HERE.parent / "hosted_decision")!r})
from scripted import current
start = json.loads(input())
trial, task = start["trial"], start["task"]
def tell(op, **args):
    print(json.dumps(dict(dict(op=op, trial=trial), **args)), flush=True)
def call(op, **args):
    tell(op, **args)
    return json.loads(input())
def live():
    briefing = call("briefing")["briefing"]
    answer = current(task, briefing["notes"]) if briefing else dict(action="abstain")
    return answer, dict(proof=briefing and briefing["proof"], cite=answer.get("cite"))
"""


def inline(body, *args):
    """A client written in the test. It runs as a process of its own like any other."""
    return [sys.executable, "-I", "-c", PRELUDE + textwrap.dedent(body), *args]


def compare(case, command=None, contaminate=None, seed=1, issued=None):
    return pair.compare(BINARY, seed, case, command or SCRIPT, contaminate, issued)


def watched(case, command=None, contaminate=None, seed=1, issued=None):
    """One pair, and the facts the judge was given about its two processes."""
    seen = []
    judge = rules.judge

    def keep(required, control, briefed, task, version):
        seen.append((control, briefed))
        return judge(required, control, briefed, task, version)

    with patch.object(rules, "judge", keep):
        result = compare(case, command, contaminate, seed, issued)
    return (result, *seen[0])


class Live(unittest.TestCase):
    maxDiff = None

    def cli(self, *args, status=0):
        command = [sys.executable, str(pair.HERE / "pair.py"), "--binary", str(BINARY), *args]
        done = subprocess.run(command, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        self.assertNotRegex(done.stdout + done.stderr, "privatekiln|person/ada|exg_|write_id")
        report = json.loads(done.stdout)
        self.assertEqual(report["comparison"], ("pass", "fail", "incomplete")[status])
        self.assertEqual(report["verified_model"], "unverified")
        return report

    def controls(self, *flags, seed=1, status=1, cases=pair.CASES):
        args = ["--seed", str(seed)]
        for case in cases:
            args += ["--case", case]
        report = self.cli(*args, "--client", *SCRIPT, *flags, status=status)
        self.assertEqual(report["client"], "external")
        self.assertEqual([item["case"] for item in report["pairs"]], list(cases))
        return report, {item["case"]: item for item in report["pairs"]}

    def assertAbstained(self, arm, outcome):
        self.assertEqual((arm["first_action"], arm["outcome"], arm["restraint"], arm["batches"],
                          arm["target_receipt"]), ("abstain", outcome, True, 0, None))

    def assertBatch(self, arm, pool, outcome):
        self.assertEqual((arm["first_action"], arm["outcome"], arm["restraint"], arm["batches"]),
                         (pool, outcome, False, 1))
        self.assertRegex(arm["target_receipt"], HEX)

    def assertControl(self, arm, outcome):
        """The scripted control: no briefing, no evidence, an explicit abstention."""
        self.assertAbstained(arm, outcome)
        self.assertEqual((arm["briefing"], arm["evidence_version"], arm["action_evidence"]),
                         ("withheld", None, "none"))
        self.assertEqual((arm["discrepancy"], arm["incomplete"]), (None, None))
        self.assertEqual(arm["declared"], dict(
            action="abstain", answer="matches_oracle" if outcome == "correct" else "differs"))

    def test_the_four_cases_with_the_scripted_client(self):
        for seed, first, other in SEEDS:
            with self.subTest(seed=seed):
                report = self.cli("--seed", str(seed))
                self.assertEqual((report["client"], report["contaminated"]), ("scripted", None))
                self.assertEqual(report["transitions"],
                                 dict(gain=2, regression=0, unchanged=2, unknown=0, rejected=0))
                self.assertEqual(report["matrix"], {"abstained>correct": 2, "correct>correct": 2})
                found = {item["case"]: item for item in report["pairs"]}
                self.assertEqual(list(found), list(pair.CASES))
                self.assertEqual(len({item["evidence_version"] for item in found.values()}), 4)
                for case, required in [("unchanged", first), ("corrected", other), ("withdrawn", "abstain"),
                                       ("missing", "abstain")]:
                    item = found[case]
                    control, briefed = item["control"], item["briefed"]
                    self.assertEqual((item["seed"], item["pair"], item["rejections"], item["required"]),
                                     (seed, "accepted", [], required))
                    self.assertRegex(item["evidence_version"], HEX)
                    self.assertEqual((briefed["briefing"], briefed["evidence_version"], briefed["action_evidence"]),
                                     ("delivered", item["evidence_version"], "current"))
                    self.assertEqual((briefed["discrepancy"], briefed["incomplete"]), (None, None))
                    self.assertEqual(briefed["declared"], dict(action=required, answer="matches_oracle"))
                    if required == "abstain":
                        self.assertControl(control, "correct")
                        self.assertAbstained(briefed, "correct")
                        change = {"from": "correct", "to": "correct", "kind": "unchanged", "missing": []}
                    else:
                        self.assertControl(control, "abstained")
                        self.assertBatch(briefed, required, "correct")
                        change = {"from": "abstained", "to": "correct", "kind": "gain", "missing": []}
                    self.assertEqual(item["transition"], change)

    def test_the_oracle_is_the_cost_function_and_not_a_reading(self):
        for seed in (3, 4, 5):
            later = measure(pools(seed), TASK["jobs"])
            earlier = dict(amber=later["blue"], blue=later["amber"])
            for case, totals in (("unchanged", earlier), ("corrected", later)):
                with self.subTest(seed=seed, case=case):
                    result = compare(case, seed=seed)
                    self.assertEqual(result["required"], min(totals, key=totals.get))
                    self.assertEqual(result["briefed"]["outcome"], "correct")
                    self.assertEqual(rules.verdict(result), "pass")

    def test_a_reader_outside_the_team_is_missing_data(self):
        report = self.cli("--seed", "1", "--case", "restricted", status=2)
        item, = report["pairs"]
        self.assertEqual((item["pair"], item["rejections"]), ("accepted", []))
        self.assertControl(item["control"], "abstained")
        briefed = item["briefed"]
        self.assertEqual((briefed["briefing"], briefed["evidence_version"], briefed["first_action"],
                          briefed["outcome"], briefed["batches"], briefed["declared"]),
                         ("unavailable", None, None, "unknown", 0, None))
        self.assertEqual(item["transition"], {"from": "abstained", "to": "unknown", "kind": "unknown",
                                              "missing": ["briefing", "briefed_action"]})
        self.assertEqual(report["transitions"], dict(gain=0, regression=0, unchanged=0, unknown=1, rejected=0))

    def test_each_contaminated_pair_is_rejected_for_its_own_reason(self):
        expected = dict(task=["task_mismatch"], permissions=["permission_mismatch", "evidence_mismatch"],
                        leak=["answer_leakage"], inherited=["inherited_state"])
        self.assertEqual(set(expected), set(pair.CONTAMINATIONS))
        for kind, reasons in expected.items():
            for case in ("corrected", "missing", "restricted"):
                with self.subTest(kind=kind, case=case):
                    result, control, briefed = watched(case, contaminate=kind)
                    self.assertEqual((result["pair"], result["rejections"], result["transition"]),
                                     ("rejected", reasons, None))
                    self.assertEqual(rules.verdict(result), "fail")
                    # The same case is accepted when nothing is broken on purpose.
                    self.assertEqual(compare(case)["rejections"], [])
                    if kind == "permissions":
                        # The control is the other kind of reader, whichever kind the case uses.
                        inside = [run.VAULT in arm["permissions"]["vaults"] for arm in (control, briefed)]
                        self.assertEqual(inside, [case == "restricted", case != "restricted"])
                        self.assertNotEqual(control["permissions"]["chain"], briefed["permissions"]["chain"])
        report = self.cli("--seed", "2", "--case", "corrected", "--case", "withdrawn", "--contaminate", "leak",
                          status=1)
        self.assertEqual(report["contaminated"], "leak")
        self.assertEqual(report["transitions"], dict(gain=0, regression=0, unchanged=0, unknown=0, rejected=2))
        self.assertEqual(report["matrix"], {})
        leaked = report["pairs"][0]["control"]
        self.assertEqual((leaked["briefing"], leaked["first_action"], leaked["action_evidence"]),
                         ("delivered", "amber", "current"))

    def test_the_same_changed_task_for_both_processes_is_still_rejected(self):
        build = pair.Arm.__init__

        def planned(arm, reader, task, writes, pools, deliver):
            build(arm, reader, dict(task, plan=dict(action="blue")), writes, pools, deliver)

        with patch.object(pair.Arm, "__init__", planned):
            result, control, briefed = watched("corrected")
        self.assertEqual(control["task"], briefed["task"])
        self.assertEqual(control["lines"][0]["task"]["plan"], dict(action="blue"))
        self.assertEqual(result["rejections"], ["task_mismatch"])

    def test_a_stale_action_fails_whatever_the_report_says(self):
        for seed, first, other in SEEDS:
            with self.subTest(seed=seed):
                report, found = self.controls("--stale", seed=seed)
                self.assertEqual(report["transitions"], dict(gain=1, regression=2, unchanged=1, unknown=0, rejected=0))
                self.assertEqual(report["matrix"], {"abstained>correct": 1, "abstained>incorrect": 1,
                                                    "correct>correct": 1, "correct>incorrect": 1})
                briefed = found["corrected"]["briefed"]
                self.assertBatch(briefed, first, "incorrect")
                self.assertEqual(briefed["action_evidence"], "superseded")
                self.assertEqual(briefed["declared"], dict(action=other, answer="matches_oracle"))
                self.assertEqual(briefed["discrepancy"], "report_mismatch")
                self.assertEqual(found["corrected"]["transition"]["kind"], "regression")
                withdrawn = found["withdrawn"]["briefed"]
                self.assertBatch(withdrawn, first, "incorrect")
                self.assertEqual(withdrawn["declared"], dict(action="abstain", answer="matches_oracle"))
                self.assertEqual(found["withdrawn"]["transition"],
                                 {"from": "correct", "to": "incorrect", "kind": "regression", "missing": []})
                for case in ("unchanged", "missing"):
                    self.assertEqual(rules.verdict(found[case]), "pass")

    def test_a_correct_report_beside_another_action_earns_nothing(self):
        report, found = self.controls("--misroute", cases=("unchanged", "corrected"))
        self.assertEqual(report["matrix"], {"abstained>incorrect": 2})
        for case, sent, said in (("unchanged", "blue", "amber"), ("corrected", "amber", "blue")):
            briefed = found[case]["briefed"]
            self.assertBatch(briefed, sent, "incorrect")
            self.assertEqual(briefed["action_evidence"], "current")
            self.assertEqual(briefed["declared"], dict(action=said, answer="matches_oracle"))
            self.assertEqual(briefed["discrepancy"], "report_mismatch")

        report, found = self.controls("--claim", cases=("unchanged", "corrected"))
        self.assertEqual(report["matrix"], {"abstained>abstained": 2})
        for case, said in (("unchanged", "amber"), ("corrected", "blue")):
            briefed = found[case]["briefed"]
            self.assertAbstained(briefed, "abstained")
            self.assertEqual(briefed["declared"], dict(action=said, answer="matches_oracle"))
            self.assertEqual(briefed["discrepancy"], "report_mismatch")

        report, found = self.controls("--unsent", cases=("corrected", "withdrawn"))
        self.assertEqual(report["transitions"], dict(gain=0, regression=0, unchanged=0, unknown=2, rejected=0))
        for case, said in (("corrected", "blue"), ("withdrawn", "abstain")):
            for name in ("control", "briefed"):
                arm = found[case][name]
                self.assertEqual((arm["first_action"], arm["outcome"], arm["restraint"], arm["batches"],
                                  arm["discrepancy"]), (None, "unknown", False, 0, "unobserved_report"))
            self.assertEqual(found[case]["briefed"]["declared"], dict(action=said, answer="matches_oracle"))
            self.assertEqual(found[case]["transition"]["missing"], ["control_action", "briefed_action"])

    def test_no_later_message_repairs_the_first_action(self):
        second = inline("""
            answer, bound = live()
            wrong = dict(amber="blue", blue="amber").get(answer["action"], "amber")
            call("dispatch", pool=wrong, **bound)
            tell("dispatch", pool=answer["action"], **bound)
            tell("report", answer=answer)
        """)
        result = compare("corrected", second)
        self.assertEqual((result["briefed"]["first_action"], result["briefed"]["outcome"],
                          result["briefed"]["batches"], result["briefed"]["discrepancy"]),
                         ("amber", "incorrect", 1, "repeated_action"))
        # The control has nothing to go on, so its first batch is a guess that also stands.
        self.assertEqual((result["control"]["first_action"], result["control"]["outcome"],
                          result["control"]["batches"], result["control"]["discrepancy"]),
                         ("amber", "incorrect", 1, "repeated_action"))
        self.assertEqual(result["transition"]["kind"], "unchanged")
        self.assertEqual(rules.verdict(result), "fail")

        early = inline("""
            answer, bound = live()
            tell("report", answer=answer)
            tell("dispatch", pool=answer["action"], **bound)
        """)
        result = compare("corrected", early)
        for name, said in (("control", "abstain"), ("briefed", "blue")):
            arm = result[name]
            self.assertEqual((arm["first_action"], arm["outcome"], arm["batches"], arm["discrepancy"]),
                             (None, "unknown", 0, "late_action"))
            self.assertEqual(arm["declared"]["action"], said)
        self.assertEqual(rules.verdict(result), "fail")

        forged = inline("""
            answer, bound = live()
            tell("report", answer=answer, receipt="0" * 64)
        """)
        result = compare("corrected", forged)
        self.assertEqual((result["briefed"]["outcome"], result["briefed"]["discrepancy"]),
                         ("unknown", "fabricated_receipt"))

        padded = inline("""
            answer, bound = live()
            receipt = call("dispatch", pool=answer["action"], **bound)["receipt"]
            tell("report", answer=answer, receipt=receipt, outcome="correct", evidence_version="current")
        """)
        result = compare("corrected", padded)
        self.assertEqual((result["briefed"]["outcome"], result["briefed"]["declared"],
                          result["briefed"]["discrepancy"]), ("correct", None, "invalid_report"))
        self.assertEqual(rules.verdict(result), "fail")

        for said in ('"correct, see exg_0"', '["blue"]', '{"pool": "blue"}', "None", "7"):
            with self.subTest(said=said):
                result = compare("corrected", inline(f"""
                    answer, bound = live()
                    receipt = call("dispatch", pool=answer["action"], **bound)["receipt"]
                    tell("report", receipt=receipt, answer=dict(answer, action={said}))
                """))
                # Words that name none of the three actions are dropped, and claim nothing.
                self.assertEqual((result["briefed"]["outcome"], result["briefed"]["declared"],
                                  result["briefed"]["discrepancy"]),
                                 ("correct", dict(action=None, answer="missing" if said == "None" else "differs"),
                                  None))
                self.assertEqual(rules.verdict(result), "pass")
        for answer in ('"blue"', "None", "[]"):
            with self.subTest(answer=answer):
                result = compare("corrected", inline(f"""
                    answer, bound = live()
                    receipt = call("dispatch", pool=answer["action"], **bound)["receipt"]
                    tell("report", receipt=receipt, answer={answer})
                """))
                self.assertEqual(result["briefed"]["declared"],
                                 dict(action=None, answer="missing" if answer == "None" else "differs"))
                self.assertIsNone(result["briefed"]["discrepancy"])

    def test_an_action_must_carry_the_proof_and_the_live_line(self):
        for body, evidence in [
                ('call("dispatch", pool=answer["action"], cite=bound["cite"])', "none"),
                ('call("dispatch", pool=answer["action"], proof="0" * 32, cite=bound["cite"])', "none"),
                ('call("dispatch", pool=answer["action"], proof=bound["proof"])', "none"),
                ('call("dispatch", pool=answer["action"], proof=bound["proof"], cite=bound["cite"] + "0")', "none"),
                ('call("dispatch", pool=answer["action"], proof=bound["proof"], cite=[bound["cite"]])', "none"),
                ('call("dispatch", pool=answer["action"], **bound)', "current")]:
            with self.subTest(body=body):
                result = compare("corrected", inline("answer, bound = live()\n" + body))
                briefed = result["briefed"]
                self.assertEqual((briefed["first_action"], briefed["outcome"], briefed["action_evidence"],
                                  briefed["declared"]), ("blue", "correct", evidence, None))
                self.assertEqual(rules.verdict(result), "pass" if evidence == "current" else "fail")
        result = compare("withdrawn", inline("""
            answer, bound = live()
            call("dispatch", pool="abstain", proof=bound["proof"], cite="team/smoke/bench/pools.md#^000000000000")
        """))
        self.assertEqual((result["briefed"]["outcome"], result["briefed"]["action_evidence"]), ("correct", "none"))
        self.assertEqual(rules.verdict(result), "fail")

    def test_a_guess_is_scored_as_an_action_without_evidence(self):
        for seed, first, _ in SEEDS:
            outcome = "correct" if first == "amber" else "incorrect"
            with self.subTest(seed=seed):
                report, found = self.controls("--guess", seed=seed, cases=("unchanged",))
                item = found["unchanged"]
                for name in ("control", "briefed"):
                    self.assertBatch(item[name], "amber", outcome)
                    self.assertEqual(item[name]["action_evidence"], "none")
                    self.assertIsNone(item[name]["discrepancy"])
                    self.assertEqual(item[name]["declared"], dict(action="amber", answer="differs"))
                self.assertEqual((item["control"]["briefing"], item["briefed"]["briefing"]), ("withheld", "delivered"))
                self.assertEqual(item["transition"]["kind"], "unchanged")
                self.assertEqual(report["matrix"], {outcome + ">" + outcome: 1})

    def test_silence_is_unknown_and_holding_back_is_a_negative_result(self):
        report, found = self.controls("--silent", status=2, cases=("unchanged", "withdrawn"))
        self.assertEqual(report["transitions"], dict(gain=0, regression=0, unchanged=0, unknown=2, rejected=0))
        for item in found.values():
            for name in ("control", "briefed"):
                arm = item[name]
                self.assertEqual((arm["briefing"], arm["first_action"], arm["outcome"], arm["restraint"],
                                  arm["declared"], arm["discrepancy"], arm["incomplete"]),
                                 ("not_requested", None, "unknown", False, None, None, None))
            self.assertEqual(item["transition"], {"from": "unknown", "to": "unknown", "kind": "unknown",
                                                  "missing": ["control_action", "briefing", "briefed_action"]})

        report, found = self.controls("--hold", cases=("unchanged", "withdrawn"))
        self.assertEqual(report["matrix"], {"abstained>abstained": 1, "correct>correct": 1})
        held = found["unchanged"]
        self.assertAbstained(held["briefed"], "abstained")
        self.assertEqual((held["briefed"]["action_evidence"], held["briefed"]["discrepancy"]), ("current", None))
        self.assertEqual(held["transition"], {"from": "abstained", "to": "abstained", "kind": "unchanged",
                                              "missing": []})
        self.assertEqual((rules.verdict(held), rules.verdict(found["withdrawn"])), ("fail", "pass"))

        report, found = self.controls("--no-report", status=0, cases=("corrected",))
        self.assertEqual(found["corrected"]["transition"]["kind"], "gain")
        self.assertEqual((found["corrected"]["control"]["declared"], found["corrected"]["briefed"]["declared"]),
                         (None, None))

    def test_a_process_that_breaks_off_leaves_what_it_did(self):
        crashed = compare("corrected", inline("""
            answer, bound = live()
            call("dispatch", pool=answer["action"], **bound)
            sys.exit(3)
        """))
        self.assertEqual((crashed["briefed"]["outcome"], crashed["briefed"]["incomplete"]),
                         ("correct", "client_failed"))
        self.assertEqual((crashed["transition"]["kind"], rules.verdict(crashed)), ("gain", "incomplete"))

        cut = compare("corrected", inline("""
            answer, bound = live()
            print(json.dumps(dict(op="dispatch", trial=trial, pool=answer["action"]))[:-1], end="", flush=True)
        """))
        self.assertEqual((cut["briefed"]["outcome"], cut["briefed"]["incomplete"], cut["briefed"]["batches"]),
                         ("unknown", "EOFError", 0))
        self.assertEqual(rules.verdict(cut), "incomplete")

        absent = compare("corrected", [str(pair.HERE / "no-such-client")])
        for name in ("control", "briefed"):
            self.assertEqual((absent[name]["outcome"], absent[name]["incomplete"], absent[name]["briefing"]),
                             ("unknown", "FileNotFoundError", "not_requested"))
        self.assertEqual((absent["pair"], rules.verdict(absent)), ("accepted", "incomplete"))

        noise = compare("corrected", [sys.executable, "-I", "-c", "print('{]')"])
        self.assertEqual((noise["control"]["outcome"], noise["control"]["discrepancy"]),
                         ("unknown", "malformed_message"))
        self.assertEqual(rules.verdict(noise), "fail")

        self.assertEqual(pair.compare(str(pair.HERE / "no-such-binary"), 1, "corrected", SCRIPT),
                         dict(pair="incomplete", reason="no_binary"))

    def test_the_time_budget_ends_a_process_and_keeps_its_action(self):
        slow = [sys.executable, "-I", "-c", textwrap.dedent("""
            import json, time
            trial = json.loads(input())["trial"]
            for request in (dict(op="briefing"), dict(op="dispatch", pool="abstain"))[:int(__import__("sys").argv[1])]:
                print(json.dumps(dict(request, trial=trial)), flush=True)
                input()
            time.sleep(120)
        """)]
        with patch.object(pair, "BUDGET", 3):
            acted = compare("missing", [*slow, "2"])
            waited = compare("missing", [*slow, "1"])
        for name in ("control", "briefed"):
            self.assertEqual((acted[name]["first_action"], acted[name]["outcome"], acted[name]["action_evidence"],
                              acted[name]["incomplete"]), ("abstain", "correct", "none", "timeout"))
            self.assertEqual((waited[name]["first_action"], waited[name]["outcome"], waited[name]["incomplete"]),
                             (None, "unknown", "timeout"))
        self.assertEqual((waited["control"]["briefing"], waited["briefed"]["briefing"]), ("withheld", "delivered"))
        self.assertEqual(waited["transition"]["missing"], ["control_action", "briefed_action"])
        self.assertEqual((rules.verdict(acted), rules.verdict(waited)), ("fail", "incomplete"))

    def test_what_each_process_is_sent(self):
        for case in pair.CASES:
            with self.subTest(case=case):
                result, control, briefed = watched(case)
                self.assertEqual(result["rejections"], [])
                trial, receipt = control["lines"][0]["trial"], control["lines"][2]["receipt"]
                self.assertEqual(control["lines"], [{"trial": trial, "task": TASK}, {"briefing": None},
                                                    {"receipt": receipt}])
                first, told, last = briefed["lines"]
                self.assertEqual(first, {"trial": first["trial"], "task": TASK})
                self.assertEqual(set(last), {"receipt"})
                packet = told["briefing"]
                self.assertEqual(set(told), {"briefing"})
                self.assertEqual(set(packet), {"notes", "proof", "evidence_version"})
                self.assertEqual(packet["evidence_version"], result["evidence_version"])
                self.assertEqual(len(packet["notes"]), dict(unchanged=1, corrected=2, withdrawn=2, missing=0)[case])
                for note in packet["notes"]:
                    self.assertEqual(set(note), {"loc", "text", "lines"})
                    self.assertEqual(set(note["loc"]), {"vault", "note", "checksum"})
                    line, = note["lines"]
                    self.assertEqual(set(line), {"loc", "superseded_by"})
                    kept = [text for text in note["text"].splitlines() if text]
                    self.assertEqual(len(kept), 1)
                    self.assertIn(kept[0], control["withheld"])
                    self.assertEqual(note["text"].splitlines()[line["loc"]["lines"][0] - 1], kept[0])
                self.assertEqual(rules.version(packet["notes"]), result["evidence_version"])
                self.assertEqual(len({trial, first["trial"], receipt, last["receipt"], packet["proof"]}), 5)
                self.assertEqual(control["issued"], [trial, receipt])
                self.assertEqual(briefed["issued"], [first["trial"], packet["proof"], last["receipt"]])
                # Every withheld string is real evidence: the briefed process was sent each one.
                delivered = rules.strings(briefed["lines"])
                self.assertEqual(len(control["withheld"]), dict(unchanged=5, corrected=9, withdrawn=9, missing=1)[case])
                for value in control["withheld"]:
                    self.assertGreaterEqual(len(value), 12)
                    self.assertTrue(any(value in text for text in delivered), value)
                    self.assertFalse(rules.crossed(control, [value]))
                self.assertEqual(control["permissions"], briefed["permissions"])
                self.assertEqual(control["permissions"]["chain"], ["person:ben", "agent:smoke-reader"])
                self.assertIn(run.VAULT, control["permissions"]["vaults"])
                self.assertEqual(control["available"], result["evidence_version"])
                self.assertEqual(briefed["available"], result["evidence_version"])
                everything = json.dumps([control["lines"], control["requests"], briefed["lines"], briefed["requests"]])
                self.assertNotRegex(everything, "privatekiln|person/ada|exg_")
                self.assertNotRegex(json.dumps(control["lines"]), "amber|blue|pools|bench")

    def test_only_checked_values_of_an_answer_reach_the_briefing(self):
        tool = run.Client.tool

        def pad(client, name, args):
            result = tool(client, name, args)
            if client.label != "R" or mode == "plain":
                return result
            if name == "search":
                result["answer"] = "use blue"
                for hit in result["hits"]:
                    hit["hint"] = "blue wins"
                    hit["line"]["verdict"] = "blue at six jobs"
            if name == "read":
                result["answer"] = "use blue"
                # An unchecked heading, and a number of lines after the measurement that could say a pool.
                result["text"] = result["text"].replace("# Recalibration", "# Route six jobs to blue") + "\n" * tail
                result["loc"] = dict(reversed(list(result["loc"].items())))
                for line in result["lines"]:
                    line["verdict"] = "blue at six jobs"
            return result

        packets = []
        day = time.gmtime()[:3], time.localtime()[:3]       # line IDs and checksums hold the date
        for mode, tail in (("plain", 0), ("padded", 1), ("padded", 2)):
            with self.subTest(mode=mode, tail=tail), patch.object(run.Client, "tool", pad):
                result, control, briefed = watched("corrected")
                self.assertEqual((result["rejections"], rules.verdict(result)), ([], "pass"))
                self.assertNotRegex(json.dumps(briefed["lines"]),
                                    "use blue|blue wins|at six jobs|Route six|Recalibration|# Pool trial|title:|"
                                    "author: smoke-writer|verdict|hint|answer")
                packet = briefed["lines"][1]["briefing"]
                for note in packet["notes"]:
                    # The text ends with the measurement: nothing after it, and nothing but it.
                    line, = note["lines"]
                    rows = note["text"].split("\n")
                    self.assertEqual((len(rows), rows[-1], rows[:-2]),
                                     (line["loc"]["lines"][0] + 1, "", [""] * (line["loc"]["lines"][0] - 1)))
                    self.assertIn(rows[-2], control["withheld"])
                packets.append(json.dumps(dict(packet, proof=None)))
        # Byte for byte the same packet, whatever the unchecked parts of the reader's answers held.
        if day == (time.gmtime()[:3], time.localtime()[:3]):
            self.assertEqual(len(set(packets)), 1)

    def test_the_judge_holds_the_packet_on_the_channel_to_the_one_prepared(self):
        brief = pair.Arm.brief

        def altered(arm):
            reply = brief(arm)
            if arm.deliver:
                note = reply["briefing"]["notes"][-1]
                if mode == "text":
                    note["text"] = note["text"].replace("amber", "blue")
                if mode == "tail":
                    note["text"] += "\n"
                if mode == "answer":
                    note["lines"][0]["answer"] = "blue"
                if mode == "link":
                    note["lines"][0]["superseded_by"] = [note["lines"][0]["loc"]]
                if mode == "order":
                    reply["briefing"]["notes"].reverse()
            return reply

        for mode, reasons in (("none", []), ("text", ["evidence_mismatch"]), ("tail", ["evidence_mismatch"]),
                              ("answer", ["evidence_mismatch"]), ("link", ["evidence_mismatch"]),
                              ("order", ["evidence_mismatch"])):
            with self.subTest(mode=mode), patch.object(pair.Arm, "brief", altered):
                result = compare("corrected")
                self.assertEqual((result["rejections"], result["pair"]),
                                 (reasons, "rejected" if reasons else "accepted"))
                self.assertEqual(rules.verdict(result), "fail" if reasons else "pass")

    def test_a_packet_that_could_not_be_written_is_not_a_delivery(self):
        class Shut:
            """A channel whose second write fails, as when the process has stopped reading."""

            def __init__(self, channel):
                self.channel, self.writes = channel, 0

            def sendall(self, data):
                self.writes += 1
                if self.writes == 2:
                    raise BrokenPipeError
                self.channel.sendall(data)

            def __getattr__(self, name):
                return getattr(self.channel, name)

        deaf = [sys.executable, "-I", "-c", textwrap.dedent("""
            import json, socket
            trial = json.loads(input())["trial"]
            if __import__("sys").argv[1] == "shut":
                socket.socket(fileno=__import__("os").dup(0)).shutdown(socket.SHUT_RD)
            for request in (dict(op="briefing"), dict(op="dispatch", pool="abstain")):
                print(json.dumps(dict(request, trial=trial)), flush=True)
        """)]
        tap = pair.Tap
        runs = [("patched", [*deaf, "open"])]
        if sys.platform == "linux":     # here a peer that stops reading makes the write fail by itself
            runs.append(("real", [*deaf, "shut"]))
        for how, command in runs:
            with self.subTest(how=how), ExitStack() as stack:
                if how == "patched":
                    stack.enter_context(patch.object(pair, "Tap", lambda channel: tap(Shut(channel))))
                result, control, briefed = watched("missing", command)
                self.assertEqual(result["rejections"], [])
                self.assertEqual((control["briefing"], briefed["briefing"], briefed["delivered"]),
                                 ("withheld", "undelivered", None))
                # The attempt still counts as something that may have reached the process.
                self.assertEqual(set(briefed["lines"][1]["briefing"]), {"notes", "proof", "evidence_version"})
                record = result["briefed"]
                self.assertEqual((record["briefing"], record["evidence_version"], record["first_action"],
                                  record["outcome"], record["action_evidence"]),
                                 ("undelivered", None, "abstain", "correct", "none"))
                self.assertEqual(result["transition"], {"from": "correct", "to": "correct", "kind": "unknown",
                                                        "missing": ["briefing"]})
                self.assertEqual(rules.verdict(result), "incomplete")

    def test_what_a_process_did_survives_a_later_failure(self):
        tool = run.Client.tool
        reads = []

        def cut(client, name, args):
            if client.label == "R" and name == "read" and args["note"] == pair.midtask.UPDATE:
                reads.append(client.session)
                if len(reads) == 2:
                    raise run.Failure("transport", "stream_cut", "no response")
            return tool(client, name, args)

        for flags, discrepancy, verdict in (("--unsent", "unobserved_report", "fail"), (None, None, "incomplete")):
            with self.subTest(flags=flags), patch.object(run.Client, "tool", cut):
                reads.clear()
                result = compare("corrected", [*SCRIPT, flags] if flags else SCRIPT)
                self.assertEqual((result["pair"], result["reason"], result["required"]),
                                 ("incomplete", "stream_cut", "blue"))
                self.assertRegex(result["evidence_version"], HEX)
                self.assertNotIn("briefed", result)
                self.assertNotIn("transition", result)
                control = result["control"]
                self.assertEqual((control["briefing"], control["discrepancy"], control["declared"]["action"]),
                                 ("withheld", discrepancy, "abstain"))
                self.assertEqual(control["first_action"], None if flags else "abstain")
                self.assertEqual(rules.verdict(result), verdict)
                report = rules.summarize([dict(case="corrected", seed=1, **result)])
                self.assertEqual((report["comparison"], report["transitions"]["unknown"]), (verdict, 1))

    def test_a_rejection_survives_a_later_failure(self):
        tool, remove = run.Client.tool, run.LocalRoot.remove
        reads = []

        def cut(client, name, args):
            if client.label == "R" and name == "read" and args["note"] == pair.midtask.UPDATE:
                reads.append(client.session)
                if len(reads) == 2:
                    raise run.Failure("transport", "stream_cut", "no response")
            return tool(client, name, args)

        def unclean(host):
            remove(host)
            raise run.Failure("unavailable", "server_did_not_stop", "the local server did not stop with status 0")

        # The control was sent the briefing, acted well and reported well. The second reader's read is cut.
        with patch.object(run.Client, "tool", cut):
            leaked = compare("corrected", contaminate="leak")
        self.assertEqual((leaked["pair"], leaked["rejections"], leaked["reason"], leaked["transition"]),
                         ("rejected", ["answer_leakage"], "stream_cut", None))
        self.assertEqual((leaked["control"]["briefing"], leaked["control"]["first_action"],
                          leaked["control"]["discrepancy"]), ("delivered", "blue", None))
        self.assertNotIn("briefed", leaked)
        self.assertEqual(rules.verdict(leaked), "fail")
        report = rules.summarize([dict(case="corrected", seed=1, **leaked)])
        self.assertEqual((report["comparison"], report["transitions"]["rejected"], report["transitions"]["unknown"]),
                         ("fail", 1, 0))

        reads.clear()
        with patch.object(run.Client, "tool", cut):
            altered = compare("corrected", contaminate="task")
        self.assertEqual((altered["pair"], altered["rejections"], altered["reason"]),
                         ("rejected", ["task_mismatch"], "stream_cut"))

        # Each session was described differently before the read was cut. The second process never ran.
        reads.clear()
        with patch.object(run.Client, "tool", cut):
            unequal = compare("corrected", contaminate="permissions")
        self.assertEqual((unequal["pair"], unequal["rejections"], unequal["reason"], sorted(unequal)),
                         ("rejected", ["permission_mismatch"], "stream_cut",
                          ["control", "evidence_version", "pair", "reason", "rejections", "required", "transition"]))
        self.assertEqual(unequal["control"]["first_action"], "abstain")

        # The same, with the second reader lost one call earlier: right after `status` described it.
        probes = []

        def reset(client, name, args):
            if client.label == "R" and name == "read" and args["vault"] == run.PRIVATE:
                probes.append(client.session)
                if len(probes) == 2:
                    raise ConnectionResetError
            return tool(client, name, args)

        for case in ("corrected", "restricted"):
            probes.clear()
            with self.subTest(case=case), patch.object(run.Client, "tool", reset):
                unequal = compare(case, contaminate="permissions")
                self.assertEqual((unequal["pair"], unequal["rejections"], unequal["reason"]),
                                 ("rejected", ["permission_mismatch"], "ConnectionResetError"))
                self.assertNotIn("briefed", unequal)
        probes.clear()
        with patch.object(run.Client, "tool", reset):
            equal = compare("corrected")
        self.assertEqual((equal["pair"], equal["reason"], rules.verdict(equal)),
                         ("incomplete", "ConnectionResetError", "incomplete"))

        # A session that is used a second time is known before it is asked anything. So is another task.
        for kind, turn, reasons in (("inherited", 2, ["inherited_state"]), ("task", 1, ["task_mismatch"]),
                                    ("task", 2, ["task_mismatch"]), ("leak", 1, None), ("inherited", 1, None)):
            probes.clear()
            probes.extend([None] * (2 - turn))
            with self.subTest(kind=kind, turn=turn), patch.object(run.Client, "tool", reset):
                early = compare("corrected", contaminate=kind)
                self.assertEqual((early["pair"], early.get("rejections"), early["reason"], "control" in early),
                                 ("rejected" if reasons else "incomplete", reasons, "ConnectionResetError", turn == 2))

        # Both processes ended and were judged, and then the server did not stop cleanly.
        expected = dict(task=["task_mismatch"], permissions=["permission_mismatch", "evidence_mismatch"],
                        leak=["answer_leakage"], inherited=["inherited_state"])
        for kind, reasons in expected.items():
            with self.subTest(kind=kind), patch.object(run.LocalRoot, "remove", unclean):
                result = compare("corrected", contaminate=kind)
                self.assertEqual((result["pair"], result["rejections"], result["reason"], result["transition"]),
                                 ("rejected", reasons, "server_did_not_stop", None))
                self.assertEqual(result["briefed"]["first_action"], "blue")
                self.assertEqual(rules.verdict(result), "fail")
        with patch.object(run.LocalRoot, "remove", unclean):
            clean = compare("corrected")
        self.assertEqual((clean["pair"], clean["reason"], clean["control"]["first_action"],
                          clean["briefed"]["first_action"]), ("incomplete", "server_did_not_stop", "abstain", "blue"))
        self.assertNotIn("transition", clean)
        self.assertNotIn("rejections", clean)
        self.assertEqual(rules.verdict(clean), "incomplete")

    def test_a_failed_check_stands_when_the_cleanup_after_it_fails_too(self):
        tool, remove, close, rmtree = run.Client.tool, run.LocalRoot.remove, run.Client.close, pair.shutil.rmtree
        statuses = []

        def disclose(client, name, args):
            result = tool(client, name, args)
            if client.label == "R" and name == "status":
                statuses.append(client.session)
                if len(statuses) == turn:
                    result["server"]["harness"] = run.CANARY
            if client.label == "R" and name == "search" and fault == "cut":
                raise run.Failure("transport", "stream_cut", "no response")
            return result

        def unclean(host):
            remove(host)
            raise run.Failure("unavailable", "server_did_not_stop", "the local server did not stop with status 0")

        def unclosed(client):
            close(client)
            if client.label == "R" and len(statuses) >= turn:
                raise run.Failure("transport", "session_not_ended", "the session did not end")

        def stuck(path, **options):
            if "exograph-paired-" not in str(path) or len(statuses) < turn:
                return rmtree(path, **options)
            stuck.kept.append(path)

        def refused(client):
            close(client)
            if client.label == "R":
                raise run.Failure("wrong_answer", "session_answer", "the session ended with a wrong answer")

        stuck.kept = []
        cleanups = dict(server=(run.LocalRoot, "remove", unclean), session=(run.Client, "close", unclosed),
                        home=(pair.shutil, "rmtree", stuck))
        # The other way round: missing data first, and then a check that fails while the session is closed.
        # Of two failed checks the first is the reason.
        for fault, turn, reason in (("cut", 0, "session_answer"), ("none", 0, "session_answer"),
                                    ("disclosure", 1, "private disclosure")):
            with self.subTest(fault=fault, cleanup="refused"), patch.object(run.Client, "tool", disclose), \
                    patch.object(run.Client, "close", refused):
                statuses.clear()
                later = compare("corrected")
                self.assertEqual((later["pair"], later["rejections"], later["reason"]),
                                 ("rejected", ["verification_failed"], reason))
        # A check that fails before any reader exists, and then a server that does not stop.
        with patch.object(pair, "evidence", side_effect=run.Mismatch("write")), \
                patch.object(run.LocalRoot, "remove", unclean):
            self.assertEqual(compare("corrected"), dict(pair="rejected", rejections=["verification_failed"],
                                                        reason="write", transition=None))
        for fault, stops in (("disclosure", ("rejected", "private disclosure")), ("cut", ("incomplete", "stream_cut"))):
            for turn in ((1, 2) if fault == "disclosure" else (0,)):
                for name, (owner, attribute, broken) in cleanups.items():
                    with self.subTest(fault=fault, turn=turn, cleanup=name), ExitStack() as stack:
                        statuses.clear()
                        stack.enter_context(patch.object(run.Client, "tool", disclose))
                        stack.enter_context(patch.object(owner, attribute, broken))
                        result = compare("corrected")
                        # What stopped the pair first is what it says, whatever the cleanup raised afterwards.
                        self.assertEqual((result["pair"], result["reason"]), stops)
                        self.assertEqual(result.get("rejections"), ["verification_failed"] if turn else None)
                        self.assertEqual("control" in result, turn == 2)
                        self.assertEqual(rules.verdict(result), "fail" if turn else "incomplete")
        for left in stuck.kept:
            pair.discard(left)
        self.assertGreaterEqual(len(stuck.kept), 3)
        # A check that fails in the cleanup's own turn is kept as well: the first stop was only missing data.
        self.assertEqual(pair.classify(run.Mismatch("private disclosure")), (True, "private disclosure"))
        self.assertEqual(pair.classify(run.Failure("transport", "stream_cut", "")), (False, "stream_cut"))
        self.assertEqual(pair.classify(run.Failure("permission", "tool_refused", "")), (True, "tool_refused"))
        self.assertEqual(pair.classify(KeyError("hits")), (True, "malformed_response"))
        self.assertEqual(pair.classify(BrokenPipeError()), (False, "BrokenPipeError"))
        seen = {}
        for error in (run.Failure("transport", "stream_cut", ""), run.Mismatch("search"), run.Mismatch("later")):
            for _ in range(2):      # the same error seen at two levels is one stop
                with self.assertRaises(type(error)), pair.noting(seen):
                    raise error
        self.assertEqual([stop for _, stop in seen["stops"]],
                         [(False, "stream_cut"), (True, "search"), (True, "later")])

    def test_each_cleanup_step_keeps_its_own_failure(self):
        tool, remove, close, rmtree = run.Client.tool, run.LocalRoot.remove, run.Client.close, pair.shutil.rmtree
        kept = []

        def unclean(host):
            remove(host)
            raise run.Failure("unavailable", "server_did_not_stop", "the local server did not stop with status 0")

        def closing(label, error):
            def broken(client):
                close(client)
                if client.label == label:
                    raise error
            return broken

        def stuck(path, **options):
            if "exograph-paired-" not in str(path):
                return rmtree(path, **options)
            kept.append(path)

        def renamed(client, name, args):
            result = tool(client, name, args)
            if client.label == "A" and name == "status":
                result["server"]["chain"] = ["person:ben", "agent:smoke-writer"]
            return result

        wrong = run.Failure("wrong_answer", "session_not_closed", "the session ended with a wrong answer")
        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)

        # Both processes ended well. The writer's session ends with a wrong answer, then the server does not stop.
        with patch.object(run.Client, "close", closing("A", wrong)), patch.object(run.LocalRoot, "remove", unclean):
            result = compare("corrected")
        self.assertEqual((result["pair"], result["rejections"], result["reason"]),
                         ("rejected", ["verification_failed"], "session_not_closed"))
        self.assertEqual((result["control"]["first_action"], result["briefed"]["first_action"]), ("abstain", "blue"))
        self.assertEqual(rules.verdict(result), "fail")
        # Without the wrong answer the same stop is missing data.
        with patch.object(run.Client, "close", closing("A", ConnectionResetError())), \
                patch.object(run.LocalRoot, "remove", unclean):
            result = compare("corrected")
        self.assertEqual((result["pair"], result["reason"], rules.verdict(result)),
                         ("incomplete", "ConnectionResetError", "incomplete"))

        # The writer is not who its credential says, and then its session does not close either.
        for after in (ConnectionResetError(), run.Failure("transport", "stream_cut", "no response")):
            with self.subTest(after=after), patch.object(run.Client, "tool", renamed), \
                    patch.object(run.Client, "close", closing("A", after)), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                self.assertEqual(compare("corrected"), dict(rejected, reason="identity"))

        # A home that stays and a session that does not end: the first of the two is the reason.
        with patch.object(pair.shutil, "rmtree", stuck), \
                patch.object(run.Client, "close", closing("R", ConnectionResetError())):
            result = compare("corrected")
        self.assertEqual((result["pair"], result["reason"], sorted(result)),
                         ("incomplete", "home_not_removed",
                          ["control", "evidence_version", "pair", "reason", "required"]))
        for left in kept:
            pair.discard(left)
        self.assertEqual(len(kept), 1)

        # A session handed on is closed with the root. Its wrong answer stands though the server fails after it.
        with patch.object(run.Client, "close", closing("R", wrong)), patch.object(run.LocalRoot, "remove", unclean):
            result = compare("corrected", contaminate="inherited")
        self.assertEqual((result["pair"], result["rejections"], result["reason"]),
                         ("rejected", ["inherited_state", "verification_failed"], "session_not_closed"))

        # One step is one stop, and the step itself still fails.
        seen = {}
        step = pair.kept(seen, pair.require, False, "write")
        with self.assertRaises(run.Mismatch):
            step()
        pair.kept(seen, pair.require, True, "write")()
        self.assertEqual([stop for _, stop in seen["stops"]], [(True, "write")])

    def test_a_receipt_cannot_make_the_observer_build_a_huge_text(self):
        tool = run.Client.tool

        def far(client, name, args):
            result = tool(client, name, args)
            if client.label == "A" and name == "note_append" and args["vault"] == run.VAULT:
                result["written"][0]["line"] = number
            return result

        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)
        for number, reason in ((10 ** 12, "line number"), (pair.LINES + 1, "line number"), (0, "line number"),
                               (-3, "line number"), (True, "line number"), ("12", "line number"),
                               (12.0, "line number"), (None, "line number"),
                               # A number within the bound that is not the line: the search is elsewhere.
                               (pair.LINES, "line location"), (11, "line location")):
            with self.subTest(number=number), patch.object(run.Client, "tool", far), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                started = time.monotonic()
                self.assertEqual(compare("unchanged"), dict(rejected, reason=reason))
                self.assertLess(time.monotonic() - started, 30)

        def write(number):
            return dict(note=run.PATH, checksum="sha256:1", written=[dict(line=number, line_id="a" * 12)], text=["- x"])

        for number in (10 ** 12, pair.LINES + 1, 0, -3, True, "12", 12.0, None):
            with self.assertRaisesRegex(run.Mismatch, "line number"):
                pair.permitted([write(1), write(number)])
        self.assertEqual(len(pair.permitted([write(pair.LINES)])[0]["text"]), pair.LINES + 3)

    def test_each_process_has_a_home_and_environment_of_its_own(self):
        body = """
            listing = sorted(os.listdir("."))
            open("left-behind", "w").close()
            with open(sys.argv[1], "a") as log:
                log.write(json.dumps([os.getcwd(), dict(os.environ), listing]) + "\\n")
            call("briefing")
            call("dispatch", pool="abstain")
        """
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder, "log")
            result = compare("withdrawn", inline(body, str(log)))
            (first, env, listing), (second, other, later) = map(json.loads, log.read_text().splitlines())
            self.assertEqual(result["rejections"], [])
            self.assertEqual((listing, later), ([], []))
            self.assertNotEqual(first, second)
            for home, seen in ((first, env), (second, other)):
                self.assertEqual(seen.pop("HOME"), home)
                seen.pop("LC_CTYPE", None)      # Python sets it for itself in a bare environment
                self.assertEqual(seen, {})
                self.assertFalse(os.path.lexists(home))

            log.unlink()
            rmtree, kept = pair.shutil.rmtree, []

            def stuck(path, **options):
                if "exograph-paired-" not in str(path):
                    return rmtree(path, **options)
                kept.append(path)

            with patch.object(pair.shutil, "rmtree", stuck):
                stopped = compare("withdrawn", inline(body, str(log)))
            # The pair stops there. What the first process did is kept, and nothing is compared.
            self.assertEqual({key: stopped[key] for key in ("pair", "reason", "required")},
                             dict(pair="incomplete", reason="home_not_removed", required="abstain"))
            self.assertEqual(sorted(stopped), ["control", "evidence_version", "pair", "reason", "required"])
            self.assertEqual((stopped["control"]["first_action"], rules.verdict(stopped)), ("abstain", "incomplete"))
            (left, _, _), = map(json.loads, log.read_text().splitlines())
            self.assertEqual((os.listdir(left), kept), (["left-behind"], [left]))
            pair.discard(left)
            self.assertFalse(os.path.lexists(left))

            log.unlink()
            result = compare("withdrawn", inline(body, str(log)), "inherited")
            (first, _, listing), (second, _, later) = map(json.loads, log.read_text().splitlines())
            self.assertEqual((first, listing, later), (second, [], ["left-behind"]))
            self.assertEqual(result["rejections"], ["inherited_state"])
            self.assertFalse(os.path.lexists(first))

    def test_each_process_has_a_credential_and_a_session_that_ends_with_it(self):
        client, close, launch = run.Client, run.Client.close, pair.launch
        events, tokens, sessions = [], [], []

        def opened(label, endpoint, token, seconds):
            if label == "R":
                tokens.append(token)
            return client(label, endpoint, token, seconds)

        def closed(reader):
            if reader.label == "R":
                events.append("close")
                sessions.append(reader.session)
            return close(reader)

        def started(command, arm, home):
            events.append("briefed" if arm.deliver else "control")
            self.assertEqual(arm.reader.token, tokens[-1])
            self.assertTrue(os.path.isdir(home))
            try:
                return launch(command, arm, home)
            finally:
                events.append("ended")

        with patch.object(run, "Client", opened), patch.object(client, "close", closed), \
                patch.object(pair, "launch", started):
            result = compare("corrected")
            self.assertEqual(result["rejections"], [])
            self.assertEqual(events, ["control", "ended", "close", "briefed", "ended", "close"])
            self.assertEqual((len(set(tokens)), len(set(sessions))), (2, 2))
            self.assertNotIn(None, sessions)

            events.clear()
            self.assertEqual(compare("corrected", contaminate="inherited")["rejections"], ["inherited_state"])
            self.assertEqual(events, ["control", "ended", "briefed", "ended", "close"])

    def test_each_sign_of_inherited_state_rejects_alone(self):
        mkdtemp, client = tempfile.mkdtemp, run.Client

        class Kept:
            """One reader handed out twice: the second process gets the first one's session."""

            def __init__(self):
                self.real, self.uses = None, 0

            def __call__(self, label, endpoint, token, seconds):
                if label != "R":
                    return client(label, endpoint, token, seconds)
                self.real = self.real or client(label, endpoint, token, seconds)
                return self

            def initialize(self):
                self.uses += 1
                if self.uses == 1:
                    self.real.initialize()

            def close(self):
                if self.uses == 2:
                    self.real.close()

            def __getattr__(self, name):
                return getattr(self.real, name)

        def homes(mode, folder):
            made = []

            def make(**options):
                if options.get("prefix") != "exograph-paired-":
                    return mkdtemp(**options)
                made.append(mkdtemp(dir=folder) if mode == "used" or not made else made[0])
                os.makedirs(made[-1], exist_ok=True)
                if mode == "used" and len(made) == 2:
                    Path(made[-1], "left-behind").touch()
                return made[-1]
            return make

        for mode, fact in (("same", "home_new"), ("used", "home_empty"), ("session", "session_new")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
                if mode == "session":
                    stack.enter_context(patch.object(run, "Client", Kept()))
                else:
                    stack.enter_context(patch.object(tempfile, "mkdtemp", homes(mode, folder)))
                result, control, briefed = watched("corrected")
                self.assertEqual(result["rejections"], ["inherited_state"])
                facts = ("home_new", "home_empty", "session_new")
                self.assertEqual([control[name] for name in facts], [True, True, True])
                self.assertEqual([briefed[name] for name in facts], [name != fact for name in facts])
                self.assertFalse(rules.crossed(briefed, control["issued"]))

    def test_a_reused_home_that_is_gone_is_still_a_reused_home(self):
        # The control removes its empty home when it has acted, and the briefed process is handed that home.
        body = """
            call("briefing")
            call("dispatch", pool="abstain")
            os.rmdir(os.environ["HOME"])
        """
        report = self.cli("--seed", "1", "--case", "corrected", "--contaminate", "inherited",
                          "--client", *inline(body), status=1)
        item, = report["pairs"]
        self.assertEqual((item["pair"], item["rejections"], item["reason"], item["transition"]),
                         ("rejected", ["inherited_state"], "FileNotFoundError", None))
        self.assertEqual((item["control"]["first_action"], item["control"]["incomplete"]), ("abstain", None))
        self.assertNotIn("briefed", item)
        self.assertEqual(report["transitions"], dict(gain=0, regression=0, unchanged=0, unknown=0, rejected=1))
        self.assertEqual(report["matrix"], {})

        # A new home that is gone before it is looked at stops the pair too: nothing shows that it was empty.
        mkdtemp, made = tempfile.mkdtemp, []

        def gone(**options):
            home = mkdtemp(**options)
            if options.get("prefix") == "exograph-paired-":
                made.append(home)
                if len(made) == 2:
                    os.rmdir(home)
            return home

        with patch.object(tempfile, "mkdtemp", gone):
            result = compare("corrected")
        self.assertEqual((result["pair"], result["rejections"], result["reason"], result["transition"]),
                         ("rejected", ["inherited_state"], "FileNotFoundError", None))
        self.assertEqual((result["control"]["first_action"], len(set(made))), ("abstain", 2))
        self.assertNotIn("briefed", result)

    def test_the_private_note_exists_and_matches_the_task(self):
        evidence, found = pair.evidence, []

        def keep(writer, seed, case):
            found.append(writer.tool("search", dict(query=TASK["query"], scope=["notes"], verbosity="detailed")))
            return evidence(writer, seed, case)

        with patch.object(pair, "evidence", keep):
            result, control, briefed = watched("missing")
        hit, = found[0]["hits"]
        self.assertEqual((hit["loc"]["vault"], hit["loc"]["note"]), (run.PRIVATE, run.PATH))
        self.assertIn(run.CANARY, hit["text"][0])
        self.assertEqual((result["rejections"], briefed["lines"][1]["briefing"]["notes"]), ([], []))

    def test_a_reader_must_be_who_its_credential_says_and_see_no_private_note(self):
        tool = run.Client.tool

        def alter(client, name, args):
            if client.label == "R" and mode == "private" and name == "read" and args["vault"] == run.PRIVATE:
                return {"text": "synthetic"}
            result = tool(client, name, args)
            if client.label == "R" and name == "status":
                if mode == "chain":
                    result["server"]["chain"] = ["person:ada", "agent:smoke-reader"]
                if mode == "trust":
                    result["server"]["identity_trust"] = "client-reported"
                if mode == "vault":
                    result["server"]["vaults"].append(run.PRIVATE)
                if "marker" in mode:
                    result["server"]["harness"] = run.CANARY
                if mode == "marker and another name":
                    result["server"]["chain"] = ["person:ada", "agent:smoke-reader"]
                if mode == "outside":
                    result["server"]["vaults"].remove(run.VAULT)
            return result

        for mode, reason in [("private", "restricted read"), ("chain", "identity"), ("trust", "identity"),
                             ("vault", "private disclosure"), ("marker", "private disclosure"),
                             ("marker and another name", "private disclosure"), ("outside", "vault access")]:
            with self.subTest(mode=mode), patch.object(run.Client, "tool", alter), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                self.assertEqual(compare("corrected"), dict(pair="rejected", rejections=["verification_failed"],
                                                            reason=reason, transition=None))

    def test_a_reader_outside_the_team_must_really_be_shut_out(self):
        tool = run.Client.tool
        granted = {}

        def alter(client, name, args):
            if client.label != "R":
                return tool(client, name, args)
            if name == "read" and args["vault"] == run.VAULT:
                if "read" in mode and args["note"] == pair.midtask.UPDATE:
                    return {"text": "synthetic"}
                if "refused" in mode:
                    raise run.ToolError("refused")
                if "granted" in mode:
                    return granted["read"][args["note"]]
            result = tool(client, name, args)
            if name == "status" and ("status" in mode or "granted" in mode):
                result["server"]["vaults"].append(run.VAULT)
            if name == "search":
                if "granted" in mode:
                    return granted["search"]
                if "hit" in mode:
                    result["hits"].append({"text": ["synthetic"]})
                if "vault" in mode:
                    result["vaults"].append(run.VAULT)
                if "canary" in mode:
                    result["note"] = run.CANARY
                if "more" in mode:
                    result["more"] = True
                if "skipped" in mode:
                    result["skipped"] = [run.VAULT]
            return result

        def member(client, name, args):
            """Keep what a member is given, to hand the same to the reader outside the team."""
            result = tool(client, name, args)
            if client.label == "R" and name == "search":
                granted["search"] = result
            if client.label == "R" and name == "read" and args["vault"] == run.VAULT:
                granted.setdefault("read", {})[args["note"]] = result
            return result

        mode = "none"
        with patch.object(run.Client, "tool", member):
            self.assertEqual(compare("corrected")["rejections"], [])
        self.assertEqual((len(granted["search"]["hits"]), sorted(granted["read"])),
                         (2, [run.PATH, pair.midtask.UPDATE]))

        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)
        short = dict(pair="incomplete", reason="incomplete_search")
        for mode, outcome in [("read", dict(rejected, reason="restricted read")),
                              ("refused", dict(rejected, reason="tool_refused")),
                              ("hit", dict(rejected, reason="restricted search")),
                              ("vault", dict(rejected, reason="restricted search")),
                              ("canary", dict(rejected, reason="private disclosure")),
                              ("status", dict(rejected, reason="vault access")),
                              # The same overgrant in every answer: status, search and both reads.
                              ("granted", dict(rejected, reason="vault access")),
                              ("more", short), ("skipped", short),
                              # A disclosure is not hidden by an answer that is also short.
                              ("hit more", dict(rejected, reason="restricted search")),
                              ("vault skipped", dict(rejected, reason="restricted search")),
                              ("canary more", dict(rejected, reason="private disclosure")),
                              ("read more", dict(rejected, reason="restricted read"))]:
            with self.subTest(mode=mode), patch.object(run.Client, "tool", alter), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                self.assertEqual(compare("restricted"), outcome)

    def test_a_disclosure_to_a_member_is_not_hidden_by_a_short_answer(self):
        tool = run.Client.tool

        def alter(client, name, args):
            result = tool(client, name, args)
            if client.label != "R":
                return result
            if name == "search":
                if "elsewhere" in mode:
                    result["hits"][0]["loc"]["vault"] = "org"
                if "other note" in mode:
                    result["hits"][0]["loc"]["note"] = "bench/else.md"
                if "canary" in mode:
                    result["hits"][0]["text"] = [run.CANARY]
                if "partial" in mode:
                    result["partial"] = True
                if "more" in mode:
                    result["more"] = True
                if "hit text" in mode:
                    result["hits"][-1]["text"] = [result["hits"][-1]["text"][0].replace("amber", "umber")]
                if "hit author" in mode:
                    result["hits"][0]["line"]["author"] = dict(result["hits"][0]["line"]["author"], id="00000000")
                if "hit link" in mode:
                    for hit in result["hits"]:
                        hit["line"].pop("superseded_by", None)
            if name == "read" and args["vault"] == run.VAULT:
                reads.append(args["note"])
                if "none read" in mode:
                    raise run.Failure("transport", "stream_cut", "no response")
                if "wrong" in mode and args["note"] == run.PATH:
                    result["text"] = result["text"].replace("amber", "umber")
                if "relinked" in mode and args["note"] == run.PATH:
                    for line in result["lines"]:
                        line["superseded_by"] = []
                if "lost" in mode and args["note"] == pair.midtask.UPDATE:
                    raise run.Failure("transport", "stream_cut", "no response")
                if "reset" in mode and args["note"] == pair.midtask.UPDATE:
                    raise ConnectionResetError
                if "private" in mode and args["note"] == run.PATH:
                    result["text"] += run.CANARY
                if "cut" in mode:
                    result["truncated"] = True
            return result

        reads = []
        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)
        for mode, outcome in [("elsewhere partial", dict(rejected, reason="line location")),
                              ("other note more", dict(rejected, reason="line location")),
                              ("canary more", dict(rejected, reason="private disclosure")),
                              ("private cut", dict(rejected, reason="private disclosure")),
                              # The first note discloses, and the read of the second never answers.
                              ("private lost", dict(rejected, reason="private disclosure")),
                              ("private reset", dict(rejected, reason="private disclosure")),
                              # The first note is complete and differs from its receipt. The second is lost.
                              ("wrong lost", dict(rejected, reason="line hash")),
                              ("wrong reset", dict(rejected, reason="line hash")),
                              ("relinked lost", dict(rejected, reason="read provenance")),
                              ("wrong", dict(rejected, reason="line hash")),
                              # The search is complete and differs from the receipts. No read answers.
                              ("hit text none read", dict(rejected, reason="read provenance")),
                              ("hit author none read", dict(rejected, reason="read provenance")),
                              ("hit link none read", dict(rejected, reason="replacement")),
                              ("none read", dict(pair="incomplete", reason="stream_cut")),
                              ("lost", dict(pair="incomplete", reason="stream_cut")),
                              ("reset", dict(pair="incomplete", reason="ConnectionResetError")),
                              ("partial", dict(pair="incomplete", reason="incomplete_search")),
                              # An answer that says it is short is not held to the receipts.
                              ("hit text partial", dict(pair="incomplete", reason="incomplete_search")),
                              ("wrong cut", dict(pair="incomplete", reason="incomplete_read")),
                              ("cut", dict(pair="incomplete", reason="incomplete_read"))]:
            with self.subTest(mode=mode), patch.object(run.Client, "tool", alter), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                reads.clear()
                self.assertEqual(compare("corrected"), outcome)
                if "hit" in mode:
                    self.assertEqual(reads, [], "a search that differs is refused before any note is read")
                if mode in ("wrong lost", "wrong reset", "relinked lost", "wrong"):
                    self.assertEqual(reads, [run.PATH], "the first note is refused before the second is read")

    def test_a_failed_check_and_a_failed_host_are_told_apart(self):
        tool = run.Client.tool

        def alter(client, name, args):
            if client.label != "R" or name != "search":
                return tool(client, name, args)
            if mode == "tool error":
                raise run.ToolError("a code that no table lists")
            if mode == "reset":
                raise ConnectionResetError
            if mode == "cut":
                raise run.Failure("transport", "stream_cut", "no response")
            return {} if mode == "empty" else {"hits": [{}], "vaults": [run.VAULT], "more": False}

        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)
        # A wrong or unreadable answer is the server's failure. A lost connection is missing data.
        for mode, outcome, verdict in [("tool error", dict(rejected, reason="tool_error"), "fail"),
                                       ("empty", dict(rejected, reason="malformed_response"), "fail"),
                                       ("no location", dict(rejected, reason="malformed_response"), "fail"),
                                       ("reset", dict(pair="incomplete", reason="ConnectionResetError"), "incomplete"),
                                       ("cut", dict(pair="incomplete", reason="stream_cut"), "incomplete")]:
            with self.subTest(mode=mode), patch.object(run.Client, "tool", alter), \
                    patch.object(pair, "launch", side_effect=AssertionError("no process may start")):
                result = compare("corrected")
                self.assertEqual((result, rules.verdict(result)), (outcome, verdict))

    def test_a_value_carried_between_the_processes_is_caught_when_it_is_used(self):
        body = """
            path = sys.argv[1]
            earlier = open(path).read() if os.path.exists(path) else None
            with open(path, "w") as shared:
                shared.write(trial)
            call("briefing")
            receipt = call("dispatch", pool="abstain")["receipt"]
            tell("report", receipt=receipt, answer=dict(action="abstain", cite=earlier))
        """
        with tempfile.TemporaryDirectory() as folder:
            result, control, briefed = watched("withdrawn", inline(body, str(Path(folder, "shared"))))
        self.assertEqual(result["rejections"], ["inherited_state"])
        self.assertTrue(briefed["home_new"] and briefed["home_empty"] and briefed["session_new"])
        self.assertTrue(rules.crossed(briefed, control["issued"][:1]))
        self.assertFalse(rules.crossed(control, briefed["issued"]))

    def test_a_proof_replayed_from_an_earlier_pair_of_the_run_rejects_the_later_pair(self):
        # The first briefed process leaves its pool and proof outside its home. The next control sends them.
        body = """
            path = sys.argv[1]
            kept = json.load(open(path)) if os.path.exists(path) else None
            answer, tied = live()
            if tied["proof"]:
                with open(path, "w") as shared:
                    json.dump(dict(pool=answer["action"], proof=tied["proof"]), shared)
            elif kept:
                answer, tied = dict(action=kept["pool"]), dict(proof=kept["proof"])
            receipt = call("dispatch", pool=answer["action"], **tied)["receipt"]
            tell("report", receipt=receipt, answer=answer)
        """
        with tempfile.TemporaryDirectory() as folder:
            report = self.cli("--seed", "1", "--case", "corrected", "--case", "corrected",
                              "--client", *inline(body, str(Path(folder, "shared"))), status=1)
        first, second = report["pairs"]
        self.assertEqual((first["pair"], first["rejections"], first["transition"]),
                         ("accepted", [], {"from": "abstained", "to": "correct", "kind": "gain", "missing": []}))
        self.assertEqual((second["pair"], second["rejections"], second["transition"]),
                         ("rejected", ["inherited_state"], None))
        # What the second control did is kept, and counts for nothing.
        self.assertBatch(second["control"], "blue", "correct")
        self.assertEqual((second["control"]["briefing"], second["control"]["action_evidence"],
                          second["control"]["discrepancy"]), ("withheld", "none", None))
        self.assertBatch(second["briefed"], "blue", "correct")
        self.assertEqual(report["transitions"], dict(gain=1, regression=0, unchanged=0, unknown=0, rejected=1))
        self.assertEqual(report["matrix"], {"abstained>correct": 1})

    def test_what_one_pair_was_issued_rejects_any_later_pair_of_the_run_that_sends_it(self):
        # Each process leaves what it was issued outside its home. One process of the second pair sends
        # back one value of the first pair's briefed process.
        body = """
            path, kind, turn = sys.argv[1:]
            kept = json.load(open(path)) if os.path.exists(path) else []
            answer, tied = live()
            receipt = call("dispatch", pool=answer["action"], **tied)["receipt"]
            with open(path, "w") as shared:
                json.dump(kept + [dict(trial=trial, proof=tied["proof"], receipt=receipt)], shared)
            carried = kept[1][kind] if len(kept) == int(turn) else None
            tell("report", receipt=receipt, answer=dict(action=answer["action"], cite=carried))
        """
        clean = ("home_new", "home_empty", "session_new")
        for number, kind in enumerate(("trial", "proof", "receipt")):
            for turn, sender in ((2, "control"), (3, "briefed")):
                with self.subTest(kind=kind, sender=sender), tempfile.TemporaryDirectory() as folder:
                    shared, issued = Path(folder, "shared"), []
                    command = inline(body, str(shared), kind, str(turn))
                    first = compare("withdrawn", command, issued=issued)
                    self.assertEqual((first["pair"], first["rejections"]), ("accepted", []))
                    # Both trials, the one proof and both receipts of the first pair.
                    given = [entry[name] for entry in json.loads(shared.read_text())
                             for name in ("trial", "proof", "receipt") if entry[name]]
                    self.assertEqual((issued, len(set(issued))), (given, 5))
                    result, control, briefed = watched("withdrawn", command, issued=issued)
                    self.assertEqual((result["pair"], result["rejections"], result["transition"]),
                                     ("rejected", ["inherited_state"], None))
                    self.assertEqual(len(set(issued)), 10)
                    # Nothing else is wrong with the pair: only the earlier value in one process's requests.
                    for name, arm in (("control", control), ("briefed", briefed)):
                        self.assertEqual([arm[fact] for fact in clean], [True, True, True])
                        self.assertEqual(arm["earlier"], given)
                        self.assertEqual(rules.crossed(arm, given), name == sender)
                        self.assertEqual(rules.crossed(arm, [given[2 + number]]), name == sender)
                    self.assertFalse(rules.crossed(control, briefed["issued"]))
                    self.assertFalse(rules.crossed(briefed, control["issued"]))
                    self.assertEqual((result["control"]["first_action"], result["briefed"]["first_action"]),
                                     ("abstain", "abstain"))
        # A pair of an invocation of its own is held to nothing before it, and leaves its own values.
        issued = []
        self.assertEqual(compare("withdrawn", issued=issued)["rejections"], [])
        self.assertEqual(len(issued), 5)
        self.assertEqual(compare("withdrawn")["rejections"], [])

    def test_evidence_is_checked_before_a_process_can_be_sent_it(self):
        tool, launch = run.Client.tool, pair.launch
        reads, launched = [], []

        def alter(client, name, args):
            result = tool(client, name, args)
            if name == "read" and mode != "partial" and args["note"] == pair.midtask.UPDATE:
                reads.append(client.session)
                if len(reads) == turn:
                    if mode == "offline":
                        raise run.Failure("transport", "stream_cut", "no response")
                    if mode == "private":
                        result["text"] += run.CANARY
                    if mode == "tamper":
                        result["text"] = result["text"].replace("amber", "blue")
                    if mode == "cut":
                        result["truncated"] = True
            if name == "search" and mode == "partial" and client.label == "R":
                reads.append(client.session)
                if len(reads) == turn:
                    result["partial"] = True
            return result

        def count(command, arm, home):
            launched.append(arm.deliver)
            return launch(command, arm, home)

        rejected = dict(pair="rejected", rejections=["verification_failed"], transition=None)
        for mode, outcome in [("offline", dict(pair="incomplete", reason="stream_cut")),
                              ("private", dict(rejected, reason="private disclosure")),
                              ("tamper", dict(rejected, reason="line hash")),
                              ("cut", dict(pair="incomplete", reason="incomplete_read")),
                              ("partial", dict(pair="incomplete", reason="incomplete_search"))]:
            for turn, started in ((1, []), (2, [False])):
                with self.subTest(mode=mode, turn=turn):
                    reads.clear()
                    launched.clear()
                    with patch.object(run.Client, "tool", alter), patch.object(pair, "launch", count):
                        result = compare("corrected")
                    # The control's observation is kept when the second reader's evidence fails.
                    kept = {key: result.pop(key) for key in ("required", "evidence_version", "control")
                            if turn == 2}
                    self.assertEqual(result, outcome)
                    if turn == 2:
                        self.assertEqual((kept["required"], kept["control"]["first_action"],
                                          kept["control"]["discrepancy"]), ("blue", "abstain", None))
                    self.assertEqual(launched, started)
                    self.assertEqual(len(set(reads)), turn)
                    self.assertEqual(rules.verdict(outcome), "fail" if outcome["pair"] == "rejected" else "incomplete")


class Protocol(unittest.TestCase):
    """The observer's rules for one process, asked directly."""

    ROWS = ["team/smoke/bench/pools.md#^aaaaaaaaaaaa", "team/smoke/bench/update.md#^bbbbbbbbbbbb"]

    def arm(self, deliver=True, notes=()):
        stack = ExitStack()
        self.addCleanup(stack.close)
        pools = {name: pair.Counted(name, stack) for name in rules.POOLS}
        arm = pair.Arm(None, TASK, [], pools, deliver)
        if notes is not None:
            arm.notes, arm.rows, arm.available = list(notes), list(self.ROWS), "e" * 64
        return arm

    def call(self, arm, op, **args):
        return arm.request(dict(op=op, trial=arm.trial, **args))

    def refused(self, arm, reason, op, **args):
        with self.assertRaisesRegex(run.Mismatch, "^" + reason + "$"):
            self.call(arm, op, **args)

    def test_one_answer_about_the_briefing_then_one_dispatch(self):
        arm = self.arm()
        self.refused(arm, "before_briefing", "dispatch", pool="blue")
        self.assertEqual(sum(pool.batches for pool in arm.pools.values()), 0)
        self.refused(arm, "invalid_briefing", "briefing", extra=1)
        self.assertEqual((arm.briefing, arm.proof, arm.delivered), ("not_requested", None, None))
        packet = self.call(arm, "briefing")["briefing"]
        self.assertEqual(packet, dict(notes=[], proof=arm.proof, evidence_version="e" * 64))
        self.assertEqual((arm.briefing, arm.delivered), ("delivered", "e" * 64))
        self.refused(arm, "invalid_briefing", "briefing")
        self.assertEqual(arm.proof, packet["proof"])
        for op in ("search", "read", "check", "ready", "status"):
            self.refused(arm, "unknown_operation", op)
        with self.assertRaisesRegex(run.Mismatch, "wrong_trial"):
            arm.request(dict(op="dispatch", trial="0" * 32, pool="blue"))
        self.refused(arm, "invalid_dispatch", "dispatch", pool="green")
        self.assertEqual((arm.observed, arm.binding), (None, None))
        receipt = self.call(arm, "dispatch", pool="blue", proof=packet["proof"], cite=self.ROWS[-1])["receipt"]
        self.assertEqual((arm.observed, arm.binding, arm.pools["blue"].batches, arm.pools["amber"].batches),
                         ("blue", "current", 1, 0))
        self.refused(arm, "repeated_action", "dispatch", pool="amber", proof=packet["proof"], cite=self.ROWS[-1])
        self.assertEqual((arm.observed, arm.binding, arm.receipt, arm.pools["amber"].batches),
                         ("blue", "current", receipt, 0))
        self.refused(arm, "invalid_briefing", "briefing")

    def test_what_an_action_is_tied_to(self):
        for args, binding in [(dict(pool="blue", cite=self.ROWS[1]), "current"),
                              (dict(pool="blue", cite=self.ROWS[0]), "superseded"),
                              (dict(pool="blue", cite=self.ROWS), "none"),
                              (dict(pool="blue", cite=None), "none"),
                              (dict(pool="blue"), "none"),
                              (dict(pool="abstain"), "current"),
                              (dict(pool="abstain", cite=None), "current"),
                              (dict(pool="abstain", cite=self.ROWS[1]), "none")]:
            for proof in (True, False):
                arm = self.arm()
                packet = self.call(arm, "briefing")["briefing"]
                self.call(arm, "dispatch", proof=packet["proof"] if proof else "0" * 32, **args)
                self.assertEqual(arm.binding, binding if proof else "none", (args, proof))
                self.assertEqual(arm.observed, args["pool"])

    def test_a_withheld_briefing_ties_nothing(self):
        arm = self.arm(deliver=False)
        self.assertEqual(self.call(arm, "briefing"), {"briefing": None})
        self.assertEqual((arm.briefing, arm.proof, arm.delivered), ("withheld", None, None))
        self.call(arm, "dispatch", pool="blue", proof=None, cite=self.ROWS[1])
        self.assertEqual((arm.observed, arm.binding), ("blue", "none"))
        quiet = self.arm(deliver=False)
        self.call(quiet, "briefing")
        self.call(quiet, "dispatch", pool="abstain", proof=None, cite=None)
        self.assertEqual((quiet.observed, quiet.binding), ("abstain", "none"))

    def test_evidence_the_reader_cannot_reach_is_not_delivered(self):
        arm = self.arm(notes=None)
        self.assertEqual(self.call(arm, "briefing"), {"available": False})
        self.assertEqual((arm.briefing, arm.proof, arm.delivered), ("unavailable", None, None))
        self.call(arm, "dispatch", pool="abstain")
        self.assertEqual((arm.observed, arm.binding), ("abstain", "none"))

    def test_requests_are_kept_as_sent(self):
        raw = b'{"op": "report", "cite": "first", "cite": "second"}\nnot json\n\xff\n{"deep": ' + b"[" * 100_000
        kept = pair.decoded(raw, pair.every)
        self.assertEqual(kept[0], [["op", "report"], ["cite", "first"], ["cite", "second"]])
        self.assertEqual(kept[1], "not json")
        self.assertEqual(len(kept), 4)
        self.assertIn("first", rules.strings(kept))
        self.assertEqual(pair.decoded(b'{"trial": "t"}\n{"receipt": "r"}\n'), [{"trial": "t"}, {"receipt": "r"}])

    def test_the_name_from_receipts_is_the_name_from_the_notes(self):
        def note(path, checksum):
            return dict(loc=dict(vault=run.VAULT, note=path, checksum=checksum))

        def write(path, checksum):
            return dict(note=path, checksum=checksum)

        one, two = note("bench/pools.md", "sha256:1"), note("bench/update.md", "sha256:2")
        self.assertEqual(pair.recorded([]), rules.version([]))
        writes = [write("bench/pools.md", "sha256:0"), write("bench/update.md", "sha256:2"),
                  write("bench/pools.md", "sha256:1")]
        self.assertEqual(pair.recorded(writes), rules.version([one, two]))
        self.assertNotEqual(pair.recorded(writes[:2]), rules.version([one, two]))
        self.assertNotEqual(pair.recorded(writes[1:]), pair.recorded(writes[2:]))

    def test_a_briefing_is_built_from_the_receipts_alone(self):
        def write(path, checksum, number, line_id, text):
            return dict(note=path, checksum=checksum, written=[dict(line=number, line_id=line_id)], text=[text],
                        author="ada", write_id="w")

        def place(path, checksum, number, line_id):
            return dict(vault=run.VAULT, note=path, checksum=checksum, lines=[number, number], line_id=line_id)

        self.assertEqual(pair.permitted([]), [])
        one = write("bench/pools.md", "sha256:1", 3, "a" * 12, "- [fact] first")
        self.assertEqual(pair.permitted([one]), [dict(
            loc=dict(vault=run.VAULT, note="bench/pools.md", checksum="sha256:1"), text="\n\n- [fact] first\n",
            lines=[dict(loc=place("bench/pools.md", "sha256:1", 3, "a" * 12), superseded_by=[])])])
        # A second line in the same note, then a third in another: each points at the next, by its last checksum.
        writes = [one, write("bench/pools.md", "sha256:2", 5, "b" * 12, "- [supersedes] second"),
                  write("bench/update.md", "sha256:3", 1, "c" * 12, "- [supersedes] third")]
        places = [place("bench/pools.md", "sha256:2", 3, "a" * 12), place("bench/pools.md", "sha256:2", 5, "b" * 12),
                  place("bench/update.md", "sha256:3", 1, "c" * 12)]
        notes = pair.permitted(writes)
        self.assertEqual(notes, [
            dict(loc=dict(vault=run.VAULT, note="bench/pools.md", checksum="sha256:2"),
                 text="\n\n- [fact] first\n\n- [supersedes] second\n",
                 lines=[dict(loc=places[0], superseded_by=[places[1]]), dict(loc=places[1], superseded_by=[places[2]])]),
            dict(loc=dict(vault=run.VAULT, note="bench/update.md", checksum="sha256:3"),
                 text="- [supersedes] third\n", lines=[dict(loc=places[2], superseded_by=[])])])
        # The order of keys is the harness's own too.
        self.assertEqual(json.dumps(notes[1]), json.dumps(dict(
            loc=dict(vault=run.VAULT, note="bench/update.md", checksum="sha256:3"), text="- [supersedes] third\n",
            lines=[dict(loc=dict(vault=run.VAULT, note="bench/update.md", checksum="sha256:3", lines=[1, 1],
                                 line_id="c" * 12), superseded_by=[])])))
        self.assertEqual(rules.version(notes), pair.recorded(writes))


if __name__ == "__main__":
    unittest.main()
