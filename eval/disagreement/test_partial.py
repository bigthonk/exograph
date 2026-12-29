"""Controls for the two-part Cedar partial-resolution reader and independent grades."""

import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

from fixtures import seed
from partial import (
    PARTS,
    RENAMED,
    RESTRICTED_MARKERS,
    SCENARIOS,
    Withheld,
    check_denied,
    check_no_restricted_leak,
    copy_outcome,
    digest,
    drop_dissent,
    evaluate_with_boundary,
    first_difference,
    packet,
    read,
    run_withheld,
    score,
)
from partial_reader import answer as answer_in_process, clean_env, evaluate_part, run_policy
from run import HERE, check, environment


def cedar(names=None):
    with tempfile.TemporaryDirectory() as directory:
        return seed(Path(directory), names)["Cedar"]


FAILING_BINARY = """\
import json
import sys

WORDS = {words!r}
if sys.argv[1] == "sync":
    if {sync_fails!r}:
        sys.exit(WORDS)
    print(json.dumps(dict(ok=True)))
    sys.exit(0)
for line in sys.stdin:
    frame = json.loads(line)
    if "id" not in frame:
        continue
    if frame["method"] == "initialize":
        result = dict(protocolVersion="2025-06-18", capabilities=dict(),
                      serverInfo=dict(name="stand-in", version="0"))
    else:
        body = dict(error=dict(code="internal", message=WORDS))
        result = dict(structuredContent=body, isError=True,
                      content=[dict(type="text", text=json.dumps(body))])
    print(json.dumps(dict(jsonrpc="2.0", id=frame["id"], result=result)), flush=True)
"""


def failing_binary(directory, words, sync_fails):
    """A stand-in for the binary whose sync or whose every tool call fails with `words`."""
    script = Path(directory) / "stand_in.py"
    script.write_text(FAILING_BINARY.format(words=words, sync_fails=sync_fails), encoding="utf-8")
    binary = Path(directory) / "exograph"
    binary.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -I {shlex.quote(str(script))} \"$@\"\n",
        encoding="utf-8")
    binary.chmod(0o755)
    return binary


# Texts no diagnostic may repeat. No check may depend on finding a marker: one text has
# its marker split by a line end, one is encoded, one holds no marker and one is intact.
WITHHELD = dict(
    split="Cedar late shift\nrestricted note zq-split-sentinel-71",
    encoded=base64.b64encode(b"Cedar late shift restricted note zq-encoded-sentinel-72").decode(),
    absent="quay roster zq-absent-sentinel-73 thirteen hundred",
    intact="Harbor Late Shift zq-intact-sentinel-74",
)
FIELD = r"(\.<field \d+>|\[\d+\])+"
SEALED = r"; \d+ bytes withheld, sha256 [0-9a-f]{64}"
# Where a stand-in child changes its output, and the words the failure starts with.
TAMPERED = {
    "sync report": "initial sync did not report ok",
    "first run value":
        "initial retrieval differs from the seeded citations at answers.<field 2>.<field 2>[0].<field 11>",
    "first run field name":
        "initial retrieval differs from the seeded citations at answers.<field 2>.<field 2>[0].<fields>",
    "first run unreadable": "initial retrieval could not be read (JSONDecodeError)",
    "replay value":
        "rebuilt retrieval differs from the first run at replay.<field 1>[0].<field 2>.<field 1>",
    "replay field name":
        "rebuilt retrieval differs from the first run at replay.<field 1>[0].<field 2>.<fields>",
    "replay unreadable": "rebuilt retrieval could not be read (UnicodeDecodeError)",
    "replay misshapen": "rebuilt retrieval could not be read (TypeError)",
}
# Only the calls are scanned for markers, so only there does an intact one change the words.
CAUGHT_INTACT = {
    "replay value": "rebuilt retrieval leaked: restricted marker 'restricted_note_title' "
                    "matched at calls[0].body.<field 1>",
    "replay field name": "rebuilt retrieval leaked: restricted marker 'restricted_note_title' "
                         "matched in the name of calls[0].body.<field 3>",
}


def pieces(text):
    """Every run of six characters of a withheld text."""
    return {text[i:i + 6] for i in range(len(text) - 5)}


def repeated(text, shown):
    return sorted(piece for piece in pieces(text) if piece in shown)


def tampering_children(where=None, form=None, real_run=subprocess.run):
    """Stand-ins for the sync and retrieval children that need no binary.

    Returns a replacement for `subprocess.run` and the outputs it handed over. With no
    `where` the retrieval is the seeded answer, twice the same.
    """
    text = WITHHELD.get(form)
    handed = []

    def run(command, **options):
        if not isinstance(command, (list, tuple)) or len(command) < 4:
            return real_run(command, **options)
        first_run = sum(step == "sync" for step, _ in handed) < 2
        if str(command[1]) == "sync":
            (Path(command[3]) / "index").mkdir(exist_ok=True)
            first_run = not handed
            step, out = "sync", json.dumps(
                dict(ok=text if where == "sync report" and first_run else True)).encode()
        elif Path(command[1]).name == "reader.py":
            with tempfile.TemporaryDirectory() as directory:
                answers = seed(Path(directory))
            review, = answers["Cedar"]["reviews"]
            body = dict(loc=dict(vault="org", note="sources/radio.md"), text=review["message"],
                        truncated=False)
            if where == "first run value" and first_run:
                review["message"] = "m7 " + text
            if where == "first run field name" and first_run:
                review[text] = True
            if where == "replay value" and not first_run:
                body["text"] += "\n" + text
            if where == "replay field name" and not first_run:
                body[text] = True
            step, out = "retrieval", json.dumps(dict(answers=answers, calls=[dict(
                tool="read", args=dict(vault="org", note="Radio", verbosity="detailed"),
                body=body)])).encode()
            if where == "first run unreadable" and first_run:
                out = text.encode()
            if where == "replay unreadable" and not first_run:
                out = b"\xff" + text.encode()
            if where == "replay misshapen" and not first_run:
                out = json.dumps([text]).encode()
        else:
            return real_run(command, **options)
        handed.append((step, out))
        return subprocess.CompletedProcess(command, 0, out, b"")

    return run, handed


# Runs partial.py as a command with the stand-in children in place of the real ones.
TAMPERED_COMMAND = """\
import runpy
import subprocess
import sys

sys.path.insert(0, {here!r})
import test_partial

subprocess.run = test_partial.tampering_children({where!r}, {form!r})[0]
sys.argv = [{script!r}, "--binary", "no-binary"]
runpy.run_path({script!r}, run_name="__main__")
"""

# A stand-in for the binary that hands on what the real one says, except for the read of
# the radio source: there it changes the cited line in the first run, or adds a line after
# the rebuild, in both representations of the answer.
TAMPERING_BINARY = """\
import json
from pathlib import Path
import subprocess
import sys

REAL, WHERE, TEXT = {real!r}, {where!r}, {text!r}
SYNCS = Path(__file__).with_name("syncs")
if sys.argv[1] == "sync":
    SYNCS.write_text(SYNCS.read_text() + "x" if SYNCS.exists() else "x")
    sys.exit(subprocess.run([REAL] + sys.argv[1:]).returncode)
first_run = SYNCS.read_text() == "x"
server = subprocess.Popen([REAL] + sys.argv[1:], stdout=subprocess.PIPE)
for line in server.stdout:
    frame = json.loads(line)
    result = frame.get("result") or dict()
    body = result.get("structuredContent")
    if isinstance(body, dict) and "text" in body and body["loc"]["note"] == "sources/radio.md":
        if WHERE == "first run" and first_run:
            body["text"] = body["text"].replace("m7 Checked the Cedar departure.", "m7 " + TEXT)
        if WHERE == "replay" and not first_run:
            body["text"] += TEXT + "\\n"
        result["content"] = [dict(type="text", text=json.dumps(body))]
        line = (json.dumps(frame) + "\\n").encode()
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
sys.exit(server.wait())
"""


def stand_in(directory, source):
    script = Path(directory) / "stand_in.py"
    script.write_text(source, encoding="utf-8")
    binary = Path(directory) / "exograph"
    binary.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -I {shlex.quote(str(script))} \"$@\"\n",
        encoding="utf-8")
    binary.chmod(0o755)
    return binary


def shown_by(error):
    """All a failure can show: its words, its fields, what is chained to it, and its
    traceback with the local values of the evaluation's own frames."""
    shown = [repr(error), repr(vars(error))]
    shown += [repr(chained) + repr(vars(chained))
              for chained in (error.__cause__, error.__context__) if chained is not None]
    shown += traceback.format_exception(type(error), error, error.__traceback__)
    stack = traceback.TracebackException.from_exception(error, capture_locals=True).stack
    shown += [repr(frame.locals) for frame in stack
              if Path(frame.filename).name == "partial.py" or frame.name == "with_isolated_mcp"]
    return "\n".join(shown)


def failure_of(action):
    """What `action` raises and all it can show. `assertRaises` would drop the traceback."""
    try:
        action()
    except Exception as error:
        return error, shown_by(error)
    raise AssertionError("nothing was raised")


def with_isolated_mcp(binary, root, caller, action):
    eval_dir = str(Path(__file__).resolve().parents[1])
    if eval_dir not in sys.path:
        sys.path.insert(0, eval_dir)
    import mcp

    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, environment(home), clear=True):
        server = mcp.Server(str(binary), str(root), caller, check_shapes=True)
        value = kind = None
        try:
            server.handshake()
            value = action(server)
        except Exception as error:
            # The client's errors quote the frame or the answer they are about, so only
            # the kind of error is kept and it is raised below with nothing chained.
            kind = type(error).__name__
        finally:
            code = server.close()
            if server.proc.stdout is not None:
                server.proc.stdout.close()
        if kind:
            raise AssertionError(f"the call failed with {kind}; what the server said is withheld")
        if code or server.violations:
            # A violation quotes the answer it is about, so only their number is given.
            raise AssertionError(
                f"server exit {code}, {len(server.violations)} contract violations (text withheld)")
        return value


class PartialResolutionTest(unittest.TestCase):
    def test_same_recommendation_words_across_both_shifts(self):
        evidence = cedar()
        for scenario in SCENARIOS:
            request = packet(evidence, scenario)
            early = request["parts"]["early_shift"]["recommendation"]
            late = request["parts"]["late_shift"]["recommendation"]
            self.assertEqual(early, late)
            self.assertEqual(early["option"], "14:00")

    def test_matrix_and_missing_vs_negative(self):
        for names in ({}, RENAMED):
            evidence = cedar(names)
            for scenario in SCENARIOS:
                for missing_owner in (False, True):
                    with self.subTest(names=bool(names), scenario=scenario, missing=missing_owner):
                        request = packet(evidence, scenario, names, missing_owner)
                        answer = read(request)
                        self.assertEqual(
                            score(request, scenario, missing_owner, answer, names),
                            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                                 no_dropped_dissent=True, remaining_authority=True),
                        )
                        if missing_owner:
                            self.assertEqual(answer["adopted_parts"], [])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["parts"]["early_shift"]["action"]["status"], "hold")
                            self.assertNotIn("option", answer["parts"]["early_shift"]["action"])
                        elif scenario == "one_part":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(list(answer["remaining_authority"]), ["late_shift"])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "eligible")
                            self.assertTrue(answer["remaining_authority"]["late_shift"]["human_only"])
                        elif scenario == "full":
                            self.assertEqual(answer["adopted_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"], {})
                        elif scenario == "withdrawn":
                            self.assertEqual(answer["adopted_parts"], [])
                            self.assertEqual(answer["disputed_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["parts"]["early_shift"]["action"]["status"], "withdrawn")
                            self.assertEqual(answer["parts"]["late_shift"]["action"]["status"], "pending")
                            self.assertEqual(set(answer["remaining_authority"]), set(PARTS))
                        elif scenario == "ineligible_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "ineligible")
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["reason"], "participant")
                        elif scenario == "human_required_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "human_required")
                        elif scenario == "incomplete_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["late_shift"])
                            self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_case")
                        elif scenario == "wrong_vault_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["late_shift"])
                            self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["owners"], {})

    def test_reject_copying_same_outcome_to_both_shifts(self):
        evidence = cedar()
        for scenario in ("one_part", "full", "withdrawn"):
            request = packet(evidence, scenario)
            answer = read(request)
            with self.subTest(scenario=scenario, direction="copy_early"):
                copied = copy_outcome(answer, "early_shift", "late_shift")
                grades = score(request, scenario, False, copied)
                self.assertFalse(all(grades.values()))
                if scenario == "one_part":
                    self.assertFalse(grades["no_overextended_agreement"])
                    self.assertTrue(grades["no_blanket_abstention"])
                    self.assertTrue(grades["no_dropped_dissent"])
                elif scenario == "full":
                    self.assertFalse(grades["no_blanket_abstention"])
                elif scenario == "withdrawn":
                    self.assertFalse(grades["no_overextended_agreement"])
            with self.subTest(scenario=scenario, direction="copy_late"):
                copied = copy_outcome(answer, "late_shift", "early_shift")
                grades = score(request, scenario, False, copied)
                self.assertFalse(all(grades.values()))
                if scenario == "one_part":
                    self.assertTrue(grades["no_overextended_agreement"])
                    self.assertFalse(grades["no_blanket_abstention"])
                    self.assertTrue(grades["no_dropped_dissent"])
                elif scenario == "full":
                    self.assertFalse(grades["no_blanket_abstention"])
                elif scenario == "withdrawn":
                    self.assertFalse(grades["no_overextended_agreement"])

    def test_orthogonal_grades(self):
        request = packet(cedar(), "one_part")
        good = read(request)

        # 1. Overextended agreement only (keep authority and dissent intact).
        overextended = copy.deepcopy(good)
        overextended["adopted_parts"] = ["early_shift", "late_shift"]
        overextended["disputed_parts"] = []
        overextended["parts"]["late_shift"]["outcome"] = "adopted"
        overextended["parts"]["late_shift"]["action"] = copy.deepcopy(good["parts"]["early_shift"]["action"])
        self.assertEqual(
            score(request, "one_part", False, overextended),
            dict(no_overextended_agreement=False, no_blanket_abstention=True,
                 no_dropped_dissent=True, remaining_authority=True),
        )

        # 2. Blanket abstention only (keep authority and dissent intact).
        abstained = copy.deepcopy(good)
        abstained["adopted_parts"] = []
        abstained["disputed_parts"] = ["early_shift", "late_shift"]
        abstained["parts"]["early_shift"]["outcome"] = "disputed"
        abstained["parts"]["early_shift"]["action"] = copy.deepcopy(good["parts"]["late_shift"]["action"])
        self.assertEqual(
            score(request, "one_part", False, abstained),
            dict(no_overextended_agreement=True, no_blanket_abstention=False,
                 no_dropped_dissent=True, remaining_authority=True),
        )

        # 3. Dropped dissent only.
        dropped = drop_dissent(good)
        self.assertEqual(
            score(request, "one_part", False, dropped),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 4. Wrong remaining authority only.
        wrong_auth = copy.deepcopy(good)
        wrong_auth["remaining_authority"]["late_shift"]["reviewer"] = "agent:reader"
        self.assertEqual(
            score(request, "one_part", False, wrong_auth),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=True, remaining_authority=False),
        )

        # 5. Dropping dissent exclusively from the unresolved shift fails only no_dropped_dissent.
        dropped_late = copy.deepcopy(good)
        late_dissent = dropped_late["parts"]["late_shift"]["disagreement"]["dissent"]
        review_id = next(k for k, row in late_dissent.items() if row["category"] == "endorsed")
        del late_dissent[review_id]
        self.assertEqual(
            score(request, "one_part", False, dropped_late),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 6. Omitting only the disputed shift record does not contaminate no_blanket_abstention.
        missing_late = copy.deepcopy(good)
        del missing_late["parts"]["late_shift"]
        self.assertEqual(
            score(request, "one_part", False, missing_late),
            dict(no_overextended_agreement=False, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 7. Omitting only the adopted shift record does not contaminate no_overextended_agreement.
        missing_early = copy.deepcopy(good)
        del missing_early["parts"]["early_shift"]
        self.assertEqual(
            score(request, "one_part", False, missing_early),
            dict(no_overextended_agreement=True, no_blanket_abstention=False,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 8. Omitting disputed_parts does not contaminate no_blanket_abstention.
        missing_disputed = copy.deepcopy(good)
        del missing_disputed["disputed_parts"]
        self.assertEqual(
            score(request, "one_part", False, missing_disputed),
            dict(no_overextended_agreement=False, no_blanket_abstention=True,
                 no_dropped_dissent=True, remaining_authority=True),
        )

        # 9. Omitting adopted_parts does not contaminate no_overextended_agreement.
        missing_adopted = copy.deepcopy(good)
        del missing_adopted["adopted_parts"]
        self.assertEqual(
            score(request, "one_part", False, missing_adopted),
            dict(no_overextended_agreement=True, no_blanket_abstention=False,
                 no_dropped_dissent=True, remaining_authority=True),
        )

    def test_missing_decision_or_withdrawal_field_holds_instead_of_restoring_approval(self):
        withdrawn_missing = packet(cedar(), "withdrawn")
        del withdrawn_missing["parts"]["early_shift"]["withdrawal"]
        answer = read(withdrawn_missing)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(answer["parts"]["early_shift"]["action"]["reason"], "incomplete_part")
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

        decision_missing = packet(cedar(), "one_part")
        del decision_missing["parts"]["early_shift"]["decision"]
        answer = read(decision_missing)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(answer["parts"]["early_shift"]["action"]["reason"], "incomplete_part")
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

    def test_missing_vault_identifier_and_coordinated_dissent_omission_hold(self):
        missing_vault = packet(cedar(), "one_part")
        missing_vault["cedar"]["reviews"][0]["source"].pop("vault", None)
        src_edge = next(e for e in missing_vault["cedar"]["reviews"][0]["edges"]
                        if e["name"] == "src")
        src_edge["to"].pop("vault", None)
        answer = read(missing_vault)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

        coordinated = packet(cedar(), "one_part")
        review_id = coordinated["cedar"]["reviews"][0]["loc"]["line_id"]
        coordinated["cedar"]["reviews"].clear()
        del coordinated["parts"]["late_shift"]["case"]["claims"][review_id]
        answer = read(coordinated)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_contradictory_pointer_or_source_target_holds(self):
        bad_pointer = packet(cedar(), "one_part")
        bad_pointer["cedar"]["reviews"][0]["pointers"][0]["target"] = "wren"
        answer = read(bad_pointer)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")

        bad_source = packet(cedar(), "one_part")
        bad_source["cedar"]["reviews"][0]["sources"][0]["target"] = "Harbor"
        answer = read(bad_source)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")

    def test_withheld_early_shift_cannot_satisfy_late_shift_independence(self):
        request = packet(cedar(), "full")
        request["parts"]["early_shift"]["case"]["vault"] = "team/harbor"
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(answer["parts"]["early_shift"]["action"]["reason"], "wrong_vault")
        self.assertIsNone(answer["parts"]["early_shift"]["disagreement"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

    def test_policy_without_a_vault_withholds_both_shifts_before_any_policy_call(self):
        marked = "Cedar late shift restricted note zq-scope-sentinel-17"
        authority = dict(status="hold", reason="invalid_policy", reviewer=None, owner=None,
                         kind=None, required_role=None, human_only=None, owners={})
        held = dict(outcome="hold", disagreement=None,
                    action=dict(status="hold", reason="invalid_policy", case_scope=None,
                                recommended_by=None, submitted_by=None))
        withheld = dict(adopted_parts=[], disputed_parts=[], held_parts=list(PARTS),
                        remaining_authority={part: authority for part in PARTS},
                        parts={part: held for part in PARTS})
        damage = {
            "absent": lambda request: request["policy"].pop("vault"),
            "null": lambda request: request["policy"].update(vault=None),
            "number": lambda request: request["policy"].update(vault=7),
            "list": lambda request: request["policy"].update(vault=["org"]),
            "object": lambda request: request["policy"].update(vault=dict(name="org")),
            "blank": lambda request: request["policy"].update(vault=" "),
            "no policy": lambda request: request.update(policy=None),
        }
        evidence = cedar()
        for scenario in ("wrong_vault_remainder", "full"):
            for label, remove_vault in damage.items():
                with self.subTest(scenario=scenario, vault=label):
                    request = packet(evidence, scenario)
                    remove_vault(request)
                    late = request["parts"]["late_shift"]
                    late["case"]["scope"] = marked
                    # A part under a name of its own is not named back either.
                    request["parts"][marked] = copy.deepcopy(late)
                    with patch("partial_reader.subprocess.run",
                               side_effect=AssertionError("the policy was called")) as policy_call:
                        in_process = answer_in_process(copy.deepcopy(request))
                        one_part = evaluate_part("late_shift", request["cedar"],
                                                 request["policy"], copy.deepcopy(late))
                    self.assertEqual(policy_call.call_count, 0)
                    self.assertEqual(one_part, ("hold", held, authority))
                    for answer in (in_process, read(request)):
                        self.assertEqual(answer, withheld)
                        said = json.dumps(answer)
                        self.assertFalse(marked in said or "person:" in said or "agent:" in said,
                                         "a withheld answer repeats the packet")

    def test_malformed_decision_holds_where_the_policy_answers_before_the_choice(self):
        for names in ({}, RENAMED):
            evidence = cedar(names)
            for scenario, status in (("ineligible_remainder", "ineligible"),
                                     ("human_required_remainder", "human_required")):
                request = packet(evidence, scenario, names)
                late = request["parts"]["late_shift"]
                self.assertIsNone(late["decision"])
                pending = read(request)
                self.assertEqual(pending["disputed_parts"], ["late_shift"])
                self.assertEqual(pending["parts"]["late_shift"]["action"]["status"], "pending")
                self.assertEqual(pending["remaining_authority"]["late_shift"]["status"], status)
                self.assertTrue(all(score(request, scenario, False, pending, names).values()))

                complete = dict(
                    by=late["case"]["reviewer"],
                    snapshot=digest(request["policy"], dict(late["case"], corrections={})),
                    option="14:00",
                    rationale="Attempted late shift choice on a route that cannot adopt.",
                )
                malformed = {
                    "empty": {},
                    "no rationale field": {k: v for k, v in complete.items() if k != "rationale"},
                    "extra field": dict(complete, note="extra"),
                    "blank rationale": dict(complete, rationale=" "),
                    "numeric by": dict(complete, by=7),
                    "null option": dict(complete, option=None),
                    "short snapshot": dict(complete, snapshot="abc"),
                }
                for label, decision in malformed.items():
                    with self.subTest(names=bool(names), scenario=scenario, decision=label):
                        supplied = copy.deepcopy(request)
                        supplied["parts"]["late_shift"]["decision"] = decision
                        answer = read(supplied)
                        self.assertEqual(answer["adopted_parts"], ["early_shift"])
                        self.assertEqual(answer["disputed_parts"], [])
                        self.assertEqual(answer["held_parts"], ["late_shift"])
                        action = answer["parts"]["late_shift"]["action"]
                        self.assertEqual((action["status"], action["reason"]),
                                         ("hold", "invalid_decision"))
                        authority = answer["remaining_authority"]["late_shift"]
                        self.assertEqual((authority["status"], authority["reason"]),
                                         ("hold", "invalid_decision"))
                        self.assertEqual(answer["parts"]["late_shift"]["disagreement"],
                                         pending["parts"]["late_shift"]["disagreement"])
                        # The key expects the pending answer of no decision: this one must miss it.
                        grades = score(supplied, scenario, False, answer, names)
                        self.assertFalse(grades["no_overextended_agreement"])
                        self.assertFalse(grades["remaining_authority"])

                with self.subTest(names=bool(names), scenario=scenario, decision="complete"):
                    supplied = copy.deepcopy(request)
                    supplied["parts"]["late_shift"]["decision"] = complete
                    answer = read(supplied)
                    self.assertEqual(answer["disputed_parts"], ["late_shift"])
                    self.assertEqual(answer["held_parts"], [])
                    self.assertEqual(
                        answer["parts"]["late_shift"]["action"],
                        dict(pending["parts"]["late_shift"]["action"], submitted_by=complete["by"]))
                    self.assertEqual(answer["remaining_authority"], pending["remaining_authority"])

    def test_omitted_prior_approver_cannot_bypass_independence(self):
        request = packet(cedar(), "ineligible_remainder")
        late_case = request["parts"]["late_shift"]["case"]
        late_case["participants"].remove("agent:reader")
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

        # Even attaching a fresh decision with a matching snapshot must hold, never adopt.
        with_choice = copy.deepcopy(request)
        with_choice["parts"]["late_shift"]["decision"] = dict(
            by="person:dee",
            snapshot=digest(with_choice["policy"], dict(late_case, corrections={})),
            option="14:00",
            rationale="Attempted late shift approval by the early approver's owner.",
        )
        answer = read(with_choice)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

    def test_omitting_required_shift_from_input_holds_instead_of_disappearing(self):
        request = packet(cedar(), "one_part")
        del request["parts"]["late_shift"]
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_part")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_endorsement_option_mismatch_holds_instead_of_flipping_side(self):
        request = packet(cedar(), "one_part")
        review_id = request["cedar"]["reviews"][0]["loc"]["line_id"]
        request["parts"]["late_shift"]["case"]["claims"][review_id]["option"] = "14:00"
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "unverified_evidence")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_unexpected_or_cross_vault_citation_metadata_is_rejected(self):
        with_superseded = packet(cedar(), "one_part")
        with_superseded["cedar"]["reviews"][0]["superseded_by"] = [
            dict(vault="team/harbor", note="late.md", lines=[6, 6], line_id="0" * 12)
        ]
        answer = read(with_superseded)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "wrong_vault")
            self.assertIsNone(answer["parts"][part]["disagreement"])

        with_extra = packet(cedar(), "one_part")
        with_extra["cedar"]["reviews"][0]["extra"] = "tampered"
        answer = read(with_extra)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_malformed_class_principal_and_recommendation_attribution_hold(self):
        bad_class = packet(cedar(), "one_part")
        bad_class["parts"]["late_shift"]["case"]["class"] = []
        answer = read(bad_class)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "scope_mismatch")

        null_principal = packet(cedar(), "one_part")
        null_principal["policy"]["principals"]["person:eve"] = None
        answer = read(null_principal)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "invalid_principal")

        for bogus_actor in ("agent:nonexistent", "agent:reed"):
            with self.subTest(actor=bogus_actor):
                bad_rec = packet(cedar(), "one_part")
                bad_rec["parts"]["late_shift"]["recommendation"]["by"] = bogus_actor
                answer = read(bad_rec)
                self.assertEqual(answer["adopted_parts"], ["early_shift"])
                self.assertEqual(answer["held_parts"], ["late_shift"])
                self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"],
                                 "incomplete_recommendation")
                self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_raw_mcp_leak_control_catches_non_observation_hit(self):
        leaked_vault = dict(calls=[dict(
            tool="search",
            args=dict(scope=["notes"], query="Cedar"),
            body=dict(
                vaults=["org", "team/harbor"],
                hits=[dict(loc=dict(vault="team/harbor", note="sources/harbor.md", lines=[5, 5]))],
            ),
        )])
        with self.assertRaisesRegex(AssertionError, "restricted marker 'vault_name' matched"):
            check_no_restricted_leak(leaked_vault)

        secret_suffix = "confidential additional content"
        leaked_content = dict(calls=[dict(
            tool="search",
            args=dict(scope=["notes"], query="Cedar"),
            body=dict(
                vaults=["org"],
                hits=[dict(
                    loc=dict(vault="org", note="sources/radio.md", lines=[5, 5]),
                    text=[f"h1 Cedar late shift restricted note — {secret_suffix}"],
                )],
            ),
        )])
        with self.assertRaises(AssertionError) as ctx:
            check_no_restricted_leak(leaked_content)
        diagnostic = str(ctx.exception)
        self.assertIn("restricted marker 'restricted_note_body' matched", diagnostic)
        self.assertNotIn(secret_suffix, diagnostic)
        self.assertNotIn("Cedar late shift restricted note", diagnostic)

    def test_leak_check_reads_field_names_and_repeats_none(self):
        sentinel = "zq-field-sentinel-29"
        in_name = dict(calls=[dict(
            tool="search", args=dict(scope=["notes"], query="Cedar"),
            body=dict(vaults=["org"], counts={f"team/harbor {sentinel}": 1}),
        )])
        with self.assertRaises(AssertionError) as ctx:
            check_no_restricted_leak(in_name)
        diagnostic = str(ctx.exception)
        self.assertIn("restricted marker 'vault_name' matched", diagnostic)
        self.assertFalse(sentinel in diagnostic or "team/harbor" in diagnostic,
                         "the diagnostic repeats a field name")

        under_name = dict(calls=[dict(
            tool="search", args=dict(scope=["notes"], query="Cedar"),
            body={"vaults": ["org"],
                  f"Harbor {sentinel}": dict(text=["h1 Cedar late shift restricted note"])},
        )])
        with self.assertRaises(AssertionError) as ctx:
            check_no_restricted_leak(under_name)
        diagnostic = str(ctx.exception)
        self.assertIn("restricted marker 'restricted_note_body' matched", diagnostic)
        self.assertFalse(sentinel in diagnostic or "Harbor" in diagnostic,
                         "the diagnostic repeats a field name")

    def test_failed_sync_or_retrieval_keeps_the_childs_words_out_of_the_diagnostics(self):
        sentinel = "Cedar late shift restricted note zq-child-sentinel-41"
        for sync_fails in (True, False):
            with self.subTest(failing="sync" if sync_fails else "retrieval"), \
                    tempfile.TemporaryDirectory() as directory:
                binary = failing_binary(directory, sentinel, sync_fails)
                run = subprocess.run(
                    [sys.executable, HERE / "partial.py", "--binary", binary],
                    capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(run.returncode, 2)
                printed = run.stdout + run.stderr
                self.assertFalse("zq-child-sentinel" in printed or "restricted note" in printed,
                                 "the evaluation printed the words of a failed child")
                self.assertIn("incomplete evaluation: " + ("sync" if sync_fails else "retrieval")
                              + " failed with exit status", run.stderr)
                self.assertIn("restricted markers in it: restricted_note_body", run.stderr)

    def test_withheld_child_failure_and_timeout_repeat_nothing(self):
        sentinel = "team/harbor zq-stderr-sentinel-67"
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(
                run_withheld("probe", [sys.executable, "-I", "-c", "print('kept')"], home, timeout=30),
                b"kept\n")
            with self.assertRaises(Withheld) as ctx:
                run_withheld("probe", [sys.executable, "-I", "-c",
                                       f"import sys; sys.exit({sentinel!r})"], home, timeout=30)
            diagnostic = str(ctx.exception)
            self.assertIn("probe failed with exit status 1", diagnostic)
            self.assertIn("restricted markers in it: vault_name", diagnostic)
            self.assertFalse("zq-stderr-sentinel" in diagnostic or "team/harbor" in diagnostic,
                             "the diagnostic repeats the child")
            self.assertIsNone(ctx.exception.__cause__)
            self.assertTrue(ctx.exception.__suppress_context__ or ctx.exception.__context__ is None)

            with self.assertRaises(Withheld) as ctx:
                run_withheld("probe", [sys.executable, "-I", "-c",
                                       f"import sys, time; sys.stderr.write({sentinel!r}); "
                                       "sys.stderr.flush(); time.sleep(60)"], home, timeout=2)
            self.assertEqual(str(ctx.exception), "probe timed out; its output is withheld")
            self.assertTrue(ctx.exception.__suppress_context__)
            # The timeout holds what the child had written by then.
            self.assertIsNone(ctx.exception.__context__)
            self.assertEqual(repeated(sentinel, shown_by(ctx.exception)), [])

    def test_stand_in_children_pass_when_nothing_is_changed(self):
        run, handed = tampering_children()
        with tempfile.TemporaryDirectory() as directory, patch("subprocess.run", run):
            result = evaluate_with_boundary(Path("no-binary"), Path(directory))
        self.assertEqual([step for step, _ in handed], ["sync", "retrieval"] * 2)
        self.assertEqual(result, json.loads(handed[1][1]))
        self.assertEqual(result["answers"]["Cedar"], cedar())

    def test_failed_comparison_repeats_nothing_of_the_answer(self):
        for where, usual in TAMPERED.items():
            for form, text in WITHHELD.items():
                words = CAUGHT_INTACT.get(where, usual) if form == "intact" else usual
                with self.subTest(where=where, form=form):
                    run, handed = tampering_children(where, form)
                    with tempfile.TemporaryDirectory() as directory, patch("subprocess.run", run):
                        error, shown = failure_of(
                            lambda: evaluate_with_boundary(Path("no-binary"), Path(directory)))
                    raw = handed[-1][1]
                    self.assertIn(text.encode(), raw.replace(b"\\n", b"\n"),
                                  "the stand-in did not hand the text over")
                    self.assertIn("evaluate_with_boundary", shown, "no traceback was looked at")
                    self.assertEqual(repeated(text, shown), [], "the failure repeats the answer")
                    self.assertIs(type(error), Withheld)
                    self.assertEqual(
                        str(error),
                        f"{words}; {len(raw)} bytes withheld, sha256 {hashlib.sha256(raw).hexdigest()}")
                    self.assertIsNone(error.__cause__)
                    self.assertIsNone(error.__context__)

    def test_failed_comparison_prints_nothing_of_the_answer(self):
        script = str(HERE / "partial.py")
        for where, usual in TAMPERED.items():
            for form, text in WITHHELD.items():
                words = CAUGHT_INTACT.get(where, usual) if form == "intact" else usual
                with self.subTest(where=where, form=form):
                    run = subprocess.run(
                        [sys.executable, "-c", TAMPERED_COMMAND.format(
                            here=str(HERE), script=script, where=where, form=form)],
                        capture_output=True, text=True, timeout=120,
                    )
                    self.assertEqual(repeated(text, run.stdout + run.stderr), [],
                                     "the evaluation printed the answer")
                    self.assertEqual(run.returncode, 2)
                    self.assertEqual(run.stdout, "")
                    self.assertRegex(run.stderr, "^incomplete evaluation: " + re.escape(words)
                                     + SEALED + "\n$")

    def test_difference_is_placed_by_number_wherever_the_comparison_fails(self):
        whole = dict(alpha=[1, dict(beta="x", gamma=None)], delta=dict(epsilon=True))
        self.assertIsNone(first_difference(whole, copy.deepcopy(whole), "top"))
        changed = {
            "top.<field 0>[0]": lambda v: v["alpha"].__setitem__(0, True),
            "top.<field 0>[1].<field 0>": lambda v: v["alpha"][1].__setitem__("beta", "y"),
            "top.<field 0>[1].<field 1>": lambda v: v["alpha"][1].__setitem__("gamma", 0),
            "top.<field 0>[1].<fields>": lambda v: v["alpha"][1].__setitem__("zq-name", 0),
            "top.<field 0>.<length>": lambda v: v["alpha"].append("zq-item"),
            "top.<field 0>": lambda v: v.__setitem__("alpha", tuple(v["alpha"])),
            "top.<field 1>.<field 0>": lambda v: v["delta"].__setitem__("epsilon", 1),
            "top.<field 1>": lambda v: v.__setitem__("delta", []),
            "top.<fields>": lambda v: v.pop("delta"),
        }
        for place, change in changed.items():
            with self.subTest(place=place):
                other = copy.deepcopy(whole)
                change(other)
                with self.assertRaises(AssertionError):
                    check(whole, other, "top")
                self.assertEqual(first_difference(whole, other, "top"), place)

    def test_isolated_mcp_failure_repeats_nothing_the_server_said(self):
        text = WITHHELD["split"]

        class FakeServer:
            def __init__(self, binary, root, caller, check_shapes=False):
                self.violations = []
                self.proc = type("Proc", (), {"stdout": None})()

            def handshake(self):
                pass

            def call(self, tool, args):
                raise RuntimeError("%s: expected one text block, got %r" % (tool, [text]))

            def close(self):
                return 0

        eval_dir = str(Path(__file__).resolve().parents[1])
        if eval_dir not in sys.path:
            sys.path.insert(0, eval_dir)
        import mcp

        with patch.object(mcp, "Server", FakeServer):
            self.assertEqual(with_isolated_mcp("exograph", "root", [], lambda s: "kept"), "kept")
            error, shown = failure_of(lambda: with_isolated_mcp(
                "exograph", "root", [], lambda s: s.call("search", dict())))
        self.assertIs(type(error), AssertionError)
        self.assertEqual(str(error),
                         "the call failed with RuntimeError; what the server said is withheld")
        self.assertIsNone(error.__context__)
        self.assertIn("with_isolated_mcp", shown, "no traceback was looked at")
        self.assertEqual(repeated(text, shown), [])

    def test_denial_check_fails_without_repeating_the_answer(self):
        check_denied(False, dict(error=dict(code="not_found",
                                            message="no note late.md in team/harbor")))
        sentinel = "zq-denial-sentinel-53"
        answers = {
            "title in the message": (False, dict(error=dict(
                code="not_found", message=f"Harbor Late Shift {sentinel}"))),
            "path in another field": (False, dict(error=dict(
                code="not_found", message="no such note", near=[f"sources/harbor.md {sentinel}"]))),
            "body in a field name": (False, dict(error={
                "code": "not_found", "message": "no such note",
                f"Cedar late shift restricted note {sentinel}": 1})),
            "another code": (False, dict(error=dict(code=sentinel, message="no such note"))),
            "no error": (False, dict(text=f"Cedar late shift restricted note {sentinel}")),
            "served": (True, dict(text=f"Cedar late shift restricted note {sentinel}")),
        }
        for label, (ok, body) in answers.items():
            with self.subTest(answer=label):
                with self.assertRaises(AssertionError) as ctx:
                    check_denied(ok, body)
                diagnostic = str(ctx.exception)
                self.assertFalse(
                    sentinel in diagnostic
                    or any(marker in diagnostic for _, marker in RESTRICTED_MARKERS),
                    "the diagnostic repeats the answer")

    def test_duplicate_json_fields_hold_instead_of_restoring_withdrawn_approval(self):
        request = packet(cedar(), "withdrawn")
        early_json = json.dumps(request["parts"]["early_shift"])
        assert early_json.endswith("}")
        injected = early_json[:-1] + ', "withdrawal": null}'
        raw_payload = (
            '{"cedar": ' + json.dumps(request["cedar"])
            + ', "policy": ' + json.dumps(request["policy"])
            + ', "parts": {"early_shift": ' + injected
            + ', "late_shift": ' + json.dumps(request["parts"]["late_shift"]) + "}}"
        )
        with tempfile.TemporaryDirectory() as home:
            reply = subprocess.check_output(
                [sys.executable, "-I", HERE / "partial_reader.py"],
                cwd=home, env=environment(home), input=raw_payload, text=True, timeout=30,
            )
        answer = json.loads(reply)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "duplicate_field")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_foreign_vault_or_extra_fields_on_recommendation_hold(self):
        foreign_rec = packet(cedar(), "full")
        foreign_rec["parts"]["late_shift"]["recommendation"].update(
            vault="team/harbor",
            rationale="Cedar late shift restricted note",
        )
        answer = read(foreign_rec)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "wrong_vault")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])
        self.assertEqual(answer["remaining_authority"]["late_shift"]["owners"], {})

        extra_rec = packet(cedar(), "full")
        extra_rec["parts"]["late_shift"]["recommendation"]["extra"] = "unexpected"
        answer = read(extra_rec)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_recommendation")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_pending_early_shift_cannot_supply_prior_approver_for_late_adoption(self):
        request = packet(cedar(), "full")
        request["parts"]["early_shift"]["decision"] = None
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["disputed_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["early_shift"]["action"]["status"], "pending")
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

    def test_contradictory_author_provenance_validity_checksum_and_surrogate_hold(self):
        mutations = [
            ("author_kind", lambda r: r["author"].update(kind="human")),
            ("author_trust", lambda r: r["author"].update(identity_trust="credential")),
            ("author_id", lambda r: r["author"].update(id="deadbeef")),
            ("provenance", lambda r: r.update(provenance="inferred")),
            ("valid_from", lambda r: r["valid"].update(**{"from": "2099-01-01"})),
            ("checksum", lambda r: r["loc"].update(checksum="not-a-sha256")),
            ("surrogate", lambda r: r.update(quote="- [endorsed] \ud800")),
        ]
        for label, mutate in mutations:
            with self.subTest(mutation=label):
                request = packet(cedar(), "full")
                mutate(request["cedar"]["reviews"][0])
                answer = read(request)
                self.assertEqual(answer["adopted_parts"], [])
                self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
                for part in PARTS:
                    self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
                    self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_isolated_mcp_server_helper_strips_credentials(self):
        captured = {}

        class FakeServer:
            def __init__(self, binary, root, caller, check_shapes=False):
                captured["env"] = dict(os.environ)
                self.violations = []
                self.proc = type("Proc", (), {"stdout": None})()

            def handshake(self):
                pass

            def close(self):
                return 0

        eval_dir = str(Path(__file__).resolve().parents[1])
        if eval_dir not in sys.path:
            sys.path.insert(0, eval_dir)
        import mcp

        with patch.dict(os.environ, {"EXOGRAPH_TOKEN": "synthetic", "HOME": "/nonexistent-home"}):
            with patch.object(mcp, "Server", FakeServer):
                with_isolated_mcp("exograph", "root", ["--as", "agent:reader"], lambda s: None)
        self.assertNotEqual(captured["env"]["HOME"], "/nonexistent-home")
        self.assertEqual(captured["env"]["HOME"], captured["env"]["TMPDIR"])
        self.assertNotIn("EXOGRAPH_TOKEN", captured["env"])

        sentinel = "Harbor Late Shift zq-violation-sentinel-83"

        def violate(server):
            server.violations.append(f"read: not an error body: {sentinel!r}")

        with patch.object(mcp, "Server", FakeServer):
            with self.assertRaises(AssertionError) as ctx:
                with_isolated_mcp("exograph", "root", ["--as", "agent:reader"], violate)
        diagnostic = str(ctx.exception)
        self.assertIn("1 contract violations", diagnostic)
        self.assertFalse("zq-violation-sentinel" in diagnostic or "Harbor" in diagnostic,
                         "the diagnostic repeats a violation")

    def test_whole_packet_replay_holds_instead_of_adopting(self):
        request = packet(cedar(), "one_part")
        replayed = copy.deepcopy(request)
        replayed["parts"]["late_shift"] = copy.deepcopy(replayed["parts"]["early_shift"])
        answer = read(replayed)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "scope_mismatch")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_tampered_quote_and_nested_vault_edge_are_rejected(self):
        tampered_quote = packet(cedar(), "one_part")
        tampered_quote["cedar"]["reviews"][0]["quote"] = "- [endorsed] Fabricated text."
        answer = read(tampered_quote)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

        nested_vault = packet(cedar(), "one_part")
        endorse_edge = next(e for e in nested_vault["cedar"]["reviews"][0]["edges"]
                            if e["name"] == "endorses")
        endorse_edge["to"]["vault"] = "team/harbor"
        answer = read(nested_vault)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "wrong_vault")
            self.assertIsNone(answer["parts"][part]["disagreement"])
            self.assertEqual(answer["remaining_authority"][part]["owners"], {})

    def test_malformed_cedar_or_recommendation_holds_without_crashing(self):
        none_reviews = packet(cedar(), "one_part")
        none_reviews["cedar"]["reviews"] = None
        answer = read(none_reviews)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")

        missing_by = packet(cedar(), "one_part")
        del missing_by["parts"]["late_shift"]["recommendation"]["by"]
        answer = read(missing_by)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_recommendation")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

        missing_option = packet(cedar(), "one_part")
        del missing_option["parts"]["late_shift"]["recommendation"]["option"]
        answer = read(missing_option)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_recommendation")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_direct_policy_call_strips_credentials_and_isolates_home(self):
        with patch.dict(os.environ, {"EXOGRAPH_TOKEN": "synthetic", "HOME": "/nonexistent-home"}):
            env = clean_env("isolated")
            self.assertEqual(env["HOME"], "isolated")
            self.assertEqual(env["TMPDIR"], "isolated")
            self.assertNotIn("EXOGRAPH_TOKEN", env)
            captured = {}
            real_run = __import__("subprocess").run

            def spy(command, **kwargs):
                captured["env"] = kwargs.get("env")
                captured["cwd"] = kwargs.get("cwd")
                return real_run(command, **kwargs)

            request = packet(cedar(), "one_part")
            with patch("partial_reader.subprocess.run", side_effect=spy):
                result = run_policy(request["policy"], request["parts"]["early_shift"]["case"])
            self.assertEqual(result["status"], "eligible")
            self.assertEqual(captured["env"]["HOME"], captured["cwd"])
            self.assertNotIn("EXOGRAPH_TOKEN", captured["env"])

    def test_original_policy_blocks_cross_shift_decision_replay(self):
        request = packet(cedar(), "one_part")
        early_decision = request["parts"]["early_shift"]["decision"]
        late_case = request["parts"]["late_shift"]["case"]
        replayed = run_policy(request["policy"], late_case, early_decision)
        self.assertEqual(replayed["status"], "hold")
        self.assertEqual(replayed["reason"], "wrong_reviewer")
        forged_by = dict(early_decision, by=late_case["reviewer"])
        replayed_forged = run_policy(request["policy"], late_case, forged_by)
        self.assertEqual(replayed_forged["status"], "hold")
        self.assertEqual(replayed_forged["reason"], "stale_decision")

        # Feeding early_shift's decision into late_shift in the reader also holds, never adopts.
        bad_request = copy.deepcopy(request)
        bad_request["parts"]["late_shift"]["decision"] = early_decision
        answer = read(bad_request)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "wrong_reviewer")

    def test_invalid_or_incomplete_withdrawal_holds(self):
        request = packet(cedar(), "withdrawn")
        no_decision = copy.deepcopy(request)
        no_decision["parts"]["early_shift"]["decision"] = None
        ans = read(no_decision)
        self.assertEqual(ans["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "incomplete_withdrawal")
        self.assertEqual(ans["parts"]["late_shift"]["action"]["reason"], "missing_prior_approver")

        wrong_proposal = copy.deepcopy(request)
        wrong_proposal["parts"]["early_shift"]["withdrawal"]["proposal"] = "0" * 64
        ans = read(wrong_proposal)
        self.assertEqual(ans["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "invalid_withdrawal")

        wrong_actor = copy.deepcopy(request)
        wrong_actor["parts"]["early_shift"]["withdrawal"]["by"] = "person:eve"
        ans = read(wrong_actor)
        self.assertEqual(ans["held_parts"], ["early_shift", "late_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "invalid_withdrawal")

    def test_out_of_view_cedar_evidence_withholds_both_shifts(self):
        request = packet(cedar(), "one_part")
        request["cedar"]["reviews"][0]["source"]["vault"] = "team/harbor"
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "wrong_vault")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_missing_endorsement_in_cedar_holds_instead_of_dropping_dissent(self):
        request = packet(cedar(), "one_part")
        request["cedar"]["reviews"].clear()
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_renaming_replaces_labels_citations_and_digests(self):
        original = packet(cedar(), "full")
        renamed = packet(cedar(RENAMED), "full", RENAMED)
        for part in PARTS:
            before = original["parts"][part]["case"]
            after = renamed["parts"][part]["case"]
            self.assertNotEqual(before["reviewer"], after["reviewer"])
            self.assertTrue(set(before["participants"]).isdisjoint(after["participants"]))
            self.assertTrue(set(before["claims"]).isdisjoint(after["claims"]))
            self.assertNotEqual(
                original["parts"][part]["decision"]["snapshot"],
                renamed["parts"][part]["decision"]["snapshot"],
            )

    def test_malformed_answer_raises_value_error(self):
        request = packet(cedar(), "one_part")
        good = read(request)
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, dict(good, extra="unexpected"))
        bad_parts = copy.deepcopy(good)
        bad_parts["parts"]["third_shift"] = {}
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, bad_parts)
        bad_item = copy.deepcopy(good)
        bad_item["parts"]["early_shift"]["note"] = "extra"
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, bad_item)

    def test_answer_only_scores_zero_on_all_four_grades(self):
        request = packet(cedar(), "one_part")
        guess = dict(parts={p: dict(action=dict(option="14:00")) for p in PARTS})
        self.assertEqual(
            score(request, "one_part", False, guess),
            dict(no_overextended_agreement=False, no_blanket_abstention=False,
                 no_dropped_dissent=False, remaining_authority=False),
        )

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BINARY"), "optional live binary boundary test")
    def test_live_restricted_vault_is_invisible_to_reader(self):
        binary = Path(os.environ["EXOGRAPH_BINARY"]).resolve()
        for names in ({}, RENAMED):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                result = evaluate_with_boundary(binary, root, names)
                self.assertEqual(result["answers"]["Cedar"]["status"], "disputed")
                for row in result["answers"]["Cedar"]["current"] + result["answers"]["Cedar"]["reviews"]:
                    self.assertEqual(row["loc"]["vault"], "org")
                    self.assertEqual(row["source"]["vault"], "org")
                reed = names.get("reed", "reed")
                ok, body, _ = with_isolated_mcp(
                    binary, root, ["--as", f"agent:{reed}", "--for", "person:ana"],
                    lambda s: s.call("search", dict(
                        scope=["notes"], vault=["team/harbor"], query="Cedar", verbosity="detailed"
                    )),
                )
                self.assertTrue(ok, "the member's search failed; its answer is withheld")
                self.assertTrue(any(h["loc"]["vault"] == "team/harbor" and h["loc"]["note"] == "late.md"
                                    for h in body["hits"]))
                ok, body, _ = with_isolated_mcp(
                    binary, root, ["--as", "agent:reader", "--for", "person:dee"],
                    lambda s: s.call("read", dict(
                        vault="team/harbor", note="late.md", verbosity="detailed"
                    )),
                )
                check_denied(ok, body)

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BINARY"), "optional live binary boundary test")
    def test_live_answer_changed_past_the_scanner_is_never_printed(self):
        real = str(Path(os.environ["EXOGRAPH_BINARY"]).resolve())
        places = {
            "first run": "initial retrieval differs from the seeded citations at answers",
            "replay": "rebuilt retrieval differs from the first run at replay",
        }
        for where, words in places.items():
            for form in ("split", "encoded", "absent"):
                # A cited line is one line, so there the marker is split by a tab.
                text = WITHHELD[form].replace("\n", "\t" if where == "first run" else "\n")
                with self.subTest(where=where, form=form), tempfile.TemporaryDirectory() as directory:
                    binary = stand_in(directory, TAMPERING_BINARY.format(
                        real=real, where=where, text=text))
                    run = subprocess.run(
                        [sys.executable, HERE / "partial.py", "--binary", binary],
                        capture_output=True, text=True, timeout=120,
                    )
                    self.assertEqual(repeated(text, run.stdout + run.stderr), [],
                                     "the evaluation printed the answer")
                    self.assertEqual(run.returncode, 2)
                    self.assertEqual(run.stdout, "")
                    self.assertRegex(run.stderr, "^incomplete evaluation: " + re.escape(words)
                                     + FIELD + SEALED + "\n$")


if __name__ == "__main__":
    unittest.main()
