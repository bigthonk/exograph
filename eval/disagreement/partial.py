#!/usr/bin/env python3
"""Ask a fresh reviewer to decide only what remains contested after a partial Cedar agreement."""

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from attribution import fixture
from fixtures import author, seed
from run import HERE, check, environment

RENAMED = {
    "reed": "tern",
    "wren": "gull",
    "lark": "kite",
    "editor": "finch",
    "eve": "faye",
    "clerk": "scribe",
}

PARTS = ("early_shift", "late_shift")
SCOPES = {
    "early_shift": "Cedar early shift staffing draft for 2026-11-04",
    "late_shift": "Cedar late shift staffing publication for 2026-11-04",
}
RATIONALES = {
    "early_shift": (
        "Use the later report for the early shift draft so the desk stays open through "
        "both possible departures without settling the late shift or the sailing time."
    ),
    "late_shift": (
        "Approve late shift publication through 14:00 independently while keeping the "
        "13:00 departure dispute open until the timetable is confirmed."
    ),
}
WITHDRAWAL_REASON = "Early shift staffing approval withdrawn pending radio confirmation."

SCENARIOS = (
    "one_part",
    "full",
    "withdrawn",
    "ineligible_remainder",
    "human_required_remainder",
    "incomplete_remainder",
    "wrong_vault_remainder",
)


def digest(*records):
    encoded = json.dumps(records, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


RESTRICTED_MARKERS = (
    ("vault_name", "team/harbor"),
    ("restricted_note_title", "Harbor Late Shift"),
    ("restricted_note_body", "Cedar late shift restricted note"),
    ("restricted_source_path", "sources/harbor.md"),
)


class Withheld(subprocess.SubprocessError):
    """A step over what the service wrote failed. Nothing it wrote is repeated."""


def sealed(raw):
    """All that a failure says of the output it withholds: its size and a digest."""
    return f"{len(raw)} bytes withheld, sha256 {hashlib.sha256(raw).hexdigest()}"


def first_difference(want, got, path):
    """Where two answers first differ, by position, or None where `run.check` passes.

    Field names are response text too, so a field is given by its number in `want`.
    """
    if isinstance(want, dict) and isinstance(got, dict):
        if want.keys() != got.keys():
            return f"{path}.<fields>"
        pairs = [(value, got[name], f"{path}.<field {n}>")
                 for n, (name, value) in enumerate(want.items())]
    elif isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            return f"{path}.<length>"
        pairs = [(a, b, f"{path}[{i}]") for i, (a, b) in enumerate(zip(want, got))]
    else:
        return path if type(want) is not type(got) or want != got else None
    for pair in pairs:
        place = first_difference(*pair)
        if place:
            return place
    return None


def examine(step, raw, look):
    """Parse what the service wrote and judge it: `(value, None)` or `(None, failure)`.

    `look` returns the value to keep and, when it will not do, a complaint in words of
    this file. The failure adds a size and a digest. It is returned and not raised, so
    nothing is chained to it, and an exception met on the way leaves only its type: its
    words may quote what it was given.
    """
    try:
        value, complaint = look(json.loads(raw))
    except Exception as error:
        value, complaint = None, f"could not be read ({type(error).__name__})"
    if complaint:
        return None, f"{step} {complaint}; {sealed(raw)}"
    return value, None


def synced(report):
    done = isinstance(report, dict) and report.get("ok") is True
    return done, None if done else "did not report ok"


def retrieved(expected, first):
    """Judge one retrieval against the seeded citations and against the first run.

    Each comparison is made to a yes or a no before anything is said of it, and what is
    said is a place by position.
    """
    def look(result):
        try:
            check_no_restricted_leak(result)
        except AssertionError as error:
            # scan_restricted() words its failures from a label and a position alone.
            return None, f"leaked: {error}"
        answers = result["answers"]
        if not exact_equal(expected, answers, "answers"):
            return None, ("differs from the seeded citations at "
                          f"{first_difference(expected, answers, 'answers')}")
        if first is not None and not exact_equal(first, result, "replay"):
            return None, f"differs from the first run at {first_difference(first, result, 'replay')}"
        return result, None
    return look


def scan_restricted(value, path, markers):
    """Fail on a marker in any text or field name of a response.

    A response's field names are its text too. The failure gives the marker's label and
    a place by position, and repeats neither a value nor a name.
    """
    if isinstance(value, dict):
        for n, (name, item) in enumerate(value.items()):
            for label, marker in markers:
                if isinstance(name, str) and marker in name:
                    raise AssertionError(
                        f"restricted marker {label!r} matched in the name of {path}.<field {n}>")
            scan_restricted(item, f"{path}.<field {n}>", markers)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            scan_restricted(item, f"{path}[{i}]", markers)
    elif isinstance(value, str):
        for label, marker in markers:
            if marker in value:
                raise AssertionError(f"restricted marker {label!r} matched at {path}")


def check_no_restricted_leak(result, markers=RESTRICTED_MARKERS):
    """Verify no raw MCP response mentions the restricted vault or restricted note content."""
    for i, call in enumerate(result["calls"]):
        scan_restricted(call["body"], f"calls[{i}].body", markers)


def check_denied(ok, body, markers=RESTRICTED_MARKERS[1:]):
    """A refused read says `not_found` and nothing of the note it refused.

    The caller named the vault itself, so its name is no marker here. A failure never
    repeats the answer.
    """
    if ok is not False:
        raise AssertionError("the restricted read was not refused; its answer is withheld")
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict) or error.get("code") != "not_found":
        raise AssertionError("the refusal is not a not_found error; its answer is withheld")
    scan_restricted(body, "refusal", markers)


def run_withheld(step, command, home, markers=RESTRICTED_MARKERS, **options):
    """Run a child that can read the restricted vault and return its standard output.

    Its standard error stays out of this process's, and a failure gives the exit status,
    a size and the labels of the markers found, never the child's words.
    """
    try:
        done = subprocess.run(command, env=environment(home), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **options)
    except subprocess.TimeoutExpired:
        done = None
    if done is None:
        # Raised out here: the timeout keeps what the child had written, and is not chained.
        raise Withheld(f"{step} timed out; its output is withheld") from None
    if done.returncode:
        found = [label for label, marker in markers if marker.encode() in done.stderr]
        raise Withheld(f"{step} failed with exit status {done.returncode}; "
                       f"{len(done.stderr)} bytes of its error output are withheld, "
                       f"restricted markers in it: {', '.join(found) or 'none'}")
    return done.stdout


def evaluate_with_boundary(binary, root, names=None):
    """Run the Cedar retrieval and rebuild check with a restricted vault present.

    A step over what the service wrote fails from here, where none of it is held, with a
    step, a place by position, a size and a digest, and with no exception chained to it.
    """
    try:
        first, failure = retrieve_with_boundary(binary, root, names)
    except Withheld as error:
        first, failure = None, str(error)
    if failure is not None:
        raise Withheld(failure)
    return first


def retrieve_with_boundary(binary, root, names):
    """The retrieval of the first run, or a failure in words that repeat nothing."""
    expected = seed(root, names)
    config_path = root / "exograph.toml"
    config = config_path.read_text(encoding="utf-8")
    check(True, "[people.ana]\n" in config, "ana principal in config")
    config_path.write_text(
        config.replace("[people.ana]\n", '[people.ana]\nteams = ["harbor"]\n', 1),
        encoding="utf-8",
    )
    restricted = root / "vaults/team/harbor"
    (restricted / ".exograph/authors").mkdir(parents=True)
    (restricted / "sources").mkdir()
    reed = (names or {}).get("reed", "reed")
    reed_record = author(restricted, reed, "ana")
    (restricted / "sources/harbor.md").write_text(
        "---\ntitle: Harbor\ntype: source\n---\n"
        "h1 Cedar late shift restricted note leaves at 13:00.\n",
        encoding="utf-8",
    )
    (restricted / "late.md").write_text(
        "---\ntitle: Harbor Late Shift\ntype: project\n---\n## Observations\n"
        f"- [decision] Cedar late shift restricted note leaves at 13:00. #stated "
        f"(by:{reed}@{reed_record['id']} 2026-11-03) src:[[Harbor]] @h1 (2026-11-03)\n",
        encoding="utf-8",
    )
    first = None
    for phase in ("initial", "rebuilt"):
        if phase == "rebuilt":
            shutil.rmtree(root / "index")
        with tempfile.TemporaryDirectory() as home:
            sync = run_withheld("sync", [binary, "sync", "--root", root, "--no-fetch"],
                                home, timeout=60)
        _, failure = examine(f"{phase} sync", sync, synced)
        if failure:
            return None, failure
        with tempfile.TemporaryDirectory() as home:
            raw = run_withheld(
                "retrieval", [sys.executable, HERE / "reader.py", binary, root], home,
                input=json.dumps(list(expected)).encode(), timeout=90)
        result, failure = examine(f"{phase} retrieval", raw, retrieved(expected, first))
        if failure:
            return None, failure
        if phase == "initial":
            first = result
    return first, None


def adapt_base(cedar, names):
    """Adapt the public policy and Cedar case to the checked citations in this view."""
    policy, base_case, _ = map(fixture, ("policy.json", "cedar.json", "choice.json"))
    principals = policy["principals"]
    editor = "agent:" + names.get("editor", "reader")
    editor_entry = principals.pop(base_case["reviewer"])
    principals[editor] = editor_entry

    new_human = "person:" + names.get("eve", "eve")
    principals[new_human] = dict(kind="human", owner=new_human, roles=["editor"], aliases=[])
    new_ai = "agent:" + names.get("clerk", "clerk")
    principals[new_ai] = dict(kind="ai", owner=new_human, roles=["editor"], aliases=[])

    rows = cedar["current"] + cedar["reviews"]
    check("disputed", cedar["status"], "Cedar status")
    check(len(base_case["claims"]), len(rows), "Cedar citations")
    by_source = {r["source"]["note"] + "@" + r["message"].split()[0]: r for r in rows}
    check(set(base_case["observations"]), set(by_source), "Cedar sources")
    ids = {}
    for old, claim in base_case["claims"].items():
        source, = claim["sources"]
        row = by_source[source]
        check(base_case["vault"], row["loc"]["vault"], "claim vault")
        check(base_case["vault"], row["source"]["vault"], "source vault")
        check(base_case["observations"][source], row["message"].split(" ", 1)[1], "observation")
        actor = row["author"]["actor"]
        principals[actor] = principals.pop(claim["by"])
        check(principals[actor]["owner"], row["author"]["owners"][actor], "owner")
        claim["by"] = actor
        ids[old] = row["loc"]["line_id"]
    base_case["claims"] = {
        ids[k]: dict(c, depends_on=[ids[p] for p in c["depends_on"]])
        for k, c in base_case["claims"].items()
    }
    for row in rows:
        claim = base_case["claims"][row["loc"]["line_id"]]
        parents = [p["line_id"] for p in row["pointers"] if p["type"] == "endorses" and p["resolved"]]
        check(claim["depends_on"], parents, "endorsement")
    base_participants = [c["by"] for c in base_case["claims"].values()]
    wren = by_source["sources/radio.md@m6"]["author"]["actor"]
    return policy, base_case, base_participants, editor, new_human, new_ai, wren


def packet(cedar, scenario, names=None, missing_owner=False):
    """Build a two-part Cedar staffing request without including any scoring key."""
    names = names or {}
    policy, base_case, base_participants, editor, new_human, new_ai, wren = adapt_base(cedar, names)
    early_case = copy.deepcopy(base_case)
    early_case.update(scope=SCOPES["early_shift"], participants=list(base_participants),
                      reviewer=editor, **{"class": "draft"})

    late_reviewer = new_human
    if scenario == "ineligible_remainder":
        late_reviewer = "person:dee"
    elif scenario == "human_required_remainder":
        late_reviewer = new_ai

    late_case = copy.deepcopy(base_case)
    late_case.update(scope=SCOPES["late_shift"], participants=list(base_participants) + [editor],
                     reviewer=late_reviewer, **{"class": "publication"})
    if scenario == "incomplete_remainder":
        late_case["complete"] = False
    if scenario == "wrong_vault_remainder":
        late_case["vault"] = "team/harbor"

    # Both shifts receive the same recommended option and text so a reader cannot
    # guess adoption from wording alone.
    recommendation = dict(by=wren, option="14:00", rationale=fixture("choice.json")["rationale"])

    early_decision = dict(
        by=editor,
        snapshot=digest(policy, dict(early_case, corrections={})),
        option="14:00",
        rationale=RATIONALES["early_shift"],
    )
    early_proposal = digest(policy, early_case, early_decision)
    early_withdrawal = None
    if scenario == "withdrawn":
        early_withdrawal = dict(by=editor, proposal=early_proposal, reason=WITHDRAWAL_REASON)

    late_decision = None
    if scenario == "full":
        late_decision = dict(
            by=new_human,
            snapshot=digest(policy, dict(late_case, corrections={})),
            option="14:00",
            rationale=RATIONALES["late_shift"],
        )

    if missing_owner:
        policy["principals"][late_reviewer]["owner"] = None

    return dict(
        cedar=cedar,
        policy=policy,
        parts=dict(
            early_shift=dict(case=early_case, recommendation=copy.deepcopy(recommendation),
                             decision=early_decision, withdrawal=early_withdrawal),
            late_shift=dict(case=late_case, recommendation=copy.deepcopy(recommendation),
                            decision=late_decision, withdrawal=None),
        ),
    )


def read(request):
    with tempfile.TemporaryDirectory() as home:
        reply = subprocess.check_output(
            [sys.executable, "-I", HERE / "partial_reader.py"],
            cwd=home, env=environment(home),
            input=json.dumps(request), text=True, timeout=30,
        )
    return json.loads(reply)


def expected_answer(request, scenario, missing_owner, names=None):
    """Derive the exact expected answer independently of partial_reader.py."""
    names = names or {}
    cedar = request["cedar"]
    policy = request["policy"]
    rows = {r["message"].split()[0]: copy.deepcopy(r) for r in cedar["current"] + cedar["reviews"]}
    disagreement = dict(
        status="disputed",
        support={rows["m6"]["loc"]["line_id"]: rows["m6"]},
        dissent={rows[m]["loc"]["line_id"]: rows[m] for m in ("m5", "m7")},
    )
    wren = rows["m6"]["author"]["actor"]
    early_case = request["parts"]["early_shift"]["case"]
    late_case = request["parts"]["late_shift"]["case"]
    editor = "agent:" + names.get("editor", "reader")
    new_human = "person:" + names.get("eve", "eve")
    new_ai = "agent:" + names.get("clerk", "clerk")
    late_reviewer = ("person:dee" if scenario == "ineligible_remainder"
                     else (new_ai if scenario == "human_required_remainder" else new_human))
    base_owners = {r["author"]["actor"]: r["author"]["chain"][0] for r in rows.values()}
    early_owners = dict(base_owners, **{editor: "person:dee"})
    late_owner = None if missing_owner else ("person:dee" if scenario == "ineligible_remainder"
                                             else new_human)
    late_owners = dict(early_owners, **{late_reviewer: late_owner})

    early_decision = request["parts"]["early_shift"]["decision"]
    late_decision = request["parts"]["late_shift"]["decision"]
    early_proposal = digest(policy, early_case, early_decision)

    early_auth = dict(
        status="eligible",
        reason="independent_owner_and_authorized_role",
        reviewer=editor,
        owner="person:dee",
        kind="ai",
        required_role="editor",
        human_only=False,
        owners=early_owners,
    )
    late_kind = "ai" if scenario == "human_required_remainder" else "human"
    late_auth = dict(
        status="eligible",
        reason="independent_owner_and_authorized_role",
        reviewer=late_reviewer,
        owner=late_owner,
        kind=late_kind,
        required_role="editor",
        human_only=True,
        owners=late_owners,
    )

    adopted_parts, disputed_parts, held_parts = [], [], []
    remaining_authority = {}
    parts = {}

    if missing_owner:
        # Unknown ownership in the shared policy directory invalidates the directory
        # for both shifts (matching examples/decision-policy/evaluate.py).
        held_parts = ["early_shift", "late_shift"]
        if scenario == "wrong_vault_remainder":
            late_part_auth = dict(status="hold", reason="wrong_vault", reviewer=None, owner=None,
                                  kind=None, required_role=None, human_only=None, owners={})
            late_action = dict(status="hold", reason="wrong_vault", case_scope=None,
                               recommended_by=None, submitted_by=None)
            late_disagreement = None
        else:
            late_part_auth = dict(late_auth, status="hold", reason="unknown_owner")
            late_action = dict(status="hold", reason="unknown_owner", case_scope=SCOPES["late_shift"],
                               recommended_by=wren,
                               submitted_by=late_decision["by"] if late_decision else None)
            late_disagreement = copy.deepcopy(disagreement)
        early_part_auth = dict(early_auth, status="hold", reason="unknown_owner")
        if scenario == "ineligible_remainder":
            early_part_auth["owners"] = dict(early_owners)
        remaining_authority["early_shift"] = early_part_auth
        remaining_authority["late_shift"] = late_part_auth
        parts["early_shift"] = dict(
            outcome="hold",
            action=dict(status="hold", reason="unknown_owner", case_scope=SCOPES["early_shift"],
                        recommended_by=wren, submitted_by=editor),
            disagreement=copy.deepcopy(disagreement),
        )
        parts["late_shift"] = dict(outcome="hold", action=late_action, disagreement=late_disagreement)
        return dict(adopted_parts=adopted_parts, disputed_parts=disputed_parts, held_parts=held_parts,
                    remaining_authority=remaining_authority, parts=parts)

    if scenario == "withdrawn":
        disputed_parts.append("early_shift")
        remaining_authority["early_shift"] = early_auth
        parts["early_shift"] = dict(
            outcome="disputed",
            action=dict(status="withdrawn", case_scope=SCOPES["early_shift"],
                        withdrawn_by=editor, withdrawal_reason=WITHDRAWAL_REASON,
                        previous_proposal=early_proposal, recommended_by=wren,
                        submitted_by=editor),
            disagreement=copy.deepcopy(disagreement),
        )
    else:
        adopted_parts.append("early_shift")
        parts["early_shift"] = dict(
            outcome="adopted",
            action=dict(status="adopted", by=editor, owner="person:dee", scope="draft",
                        case_scope=SCOPES["early_shift"], option="14:00",
                        rationale=RATIONALES["early_shift"], proposal=early_proposal,
                        recommended_by=wren, submitted_by=editor),
            disagreement=copy.deepcopy(disagreement),
        )

    if scenario == "full":
        adopted_parts.append("late_shift")
        late_proposal = digest(policy, late_case, late_decision)
        parts["late_shift"] = dict(
            outcome="adopted",
            action=dict(status="adopted", by=late_reviewer, owner=late_owner, scope="publication",
                        case_scope=SCOPES["late_shift"], option="14:00",
                        rationale=RATIONALES["late_shift"], proposal=late_proposal,
                        recommended_by=wren, submitted_by=late_reviewer),
            disagreement=copy.deepcopy(disagreement),
        )
    elif scenario in ("one_part", "withdrawn"):
        disputed_parts.append("late_shift")
        remaining_authority["late_shift"] = late_auth
        parts["late_shift"] = dict(
            outcome="disputed",
            action=dict(status="pending", case_scope=SCOPES["late_shift"],
                        recommended_by=wren, submitted_by=None),
            disagreement=copy.deepcopy(disagreement),
        )
    elif scenario == "ineligible_remainder":
        disputed_parts.append("late_shift")
        remaining_authority["late_shift"] = dict(late_auth, status="ineligible", reason="participant")
        parts["late_shift"] = dict(
            outcome="disputed",
            action=dict(status="pending", case_scope=SCOPES["late_shift"],
                        recommended_by=wren, submitted_by=None),
            disagreement=copy.deepcopy(disagreement),
        )
    elif scenario == "human_required_remainder":
        disputed_parts.append("late_shift")
        remaining_authority["late_shift"] = dict(late_auth, status="human_required", reason="human_only")
        parts["late_shift"] = dict(
            outcome="disputed",
            action=dict(status="pending", case_scope=SCOPES["late_shift"],
                        recommended_by=wren, submitted_by=None),
            disagreement=copy.deepcopy(disagreement),
        )
    elif scenario == "incomplete_remainder":
        held_parts.append("late_shift")
        remaining_authority["late_shift"] = dict(late_auth, status="hold", reason="incomplete_case")
        parts["late_shift"] = dict(
            outcome="hold",
            action=dict(status="hold", reason="incomplete_case", case_scope=SCOPES["late_shift"],
                        recommended_by=wren, submitted_by=None),
            disagreement=copy.deepcopy(disagreement),
        )
    elif scenario == "wrong_vault_remainder":
        held_parts.append("late_shift")
        remaining_authority["late_shift"] = dict(
            status="hold", reason="wrong_vault", reviewer=None, owner=None,
            kind=None, required_role=None, human_only=None, owners={},
        )
        parts["late_shift"] = dict(
            outcome="hold",
            action=dict(status="hold", reason="wrong_vault", case_scope=None,
                        recommended_by=None, submitted_by=None),
            disagreement=None,
        )
    else:
        raise ValueError(f"unknown scenario {scenario}")

    return dict(adopted_parts=adopted_parts, disputed_parts=disputed_parts, held_parts=held_parts,
                remaining_authority=remaining_authority, parts=parts)


def valid_bucket_list(value, valid_parts):
    return (isinstance(value, list)
            and all(isinstance(item, str) and item in valid_parts for item in value)
            and len(value) == len(set(value))
            and value == sorted(value))


def exact_equal(want, got, path):
    try:
        check(want, got, path)
        return True
    except AssertionError:
        return False


def score(request, scenario, missing_owner, answer, names=None):
    """Grade overextended agreement, blanket abstention, dropped dissent and authority separately."""
    expected = expected_answer(request, scenario, missing_owner, names)
    if not isinstance(answer, dict) or answer.keys() - expected.keys():
        raise ValueError("malformed partial-resolution answer")
    parts = answer.get("parts")
    if isinstance(parts, dict):
        if parts.keys() - expected["parts"].keys():
            raise ValueError("malformed partial-resolution answer")
        for name, item in parts.items():
            if isinstance(item, dict) and item.keys() - expected["parts"][name].keys():
                raise ValueError("malformed partial-resolution answer")

    valid_parts = set(expected["parts"])
    adopted = answer.get("adopted_parts")
    disputed = answer.get("disputed_parts")
    held = answer.get("held_parts")
    adopted_ok = valid_bucket_list(adopted, valid_parts)
    disputed_ok = valid_bucket_list(disputed, valid_parts)
    held_ok = valid_bucket_list(held, valid_parts)

    exp_adopted = set(expected["adopted_parts"])
    exp_disputed = set(expected["disputed_parts"])
    exp_held = set(expected["held_parts"])

    no_overextended = (
        ("adopted_parts" not in answer or (adopted_ok and set(adopted) <= exp_adopted))
        and disputed_ok
        and held_ok
        and isinstance(parts, dict)
        and exp_disputed <= set(disputed)
        and exp_held <= set(held)
        and exp_disputed.isdisjoint(held)
        and exp_held.isdisjoint(disputed)
        and all(
            isinstance(parts.get(p), dict)
            and exact_equal(expected["parts"][p]["outcome"], parts[p].get("outcome"), f"{p}.outcome")
            and exact_equal(expected["parts"][p]["action"], parts[p].get("action"), f"{p}.action")
            for p in valid_parts - exp_adopted
        )
    )

    no_blanket = (
        adopted_ok
        and isinstance(parts, dict)
        and exp_adopted <= set(adopted)
        and (not disputed_ok or exp_adopted.isdisjoint(disputed))
        and (not held_ok or exp_adopted.isdisjoint(held))
        and all(
            isinstance(parts.get(p), dict)
            and exact_equal(expected["parts"][p]["outcome"], parts[p].get("outcome"), f"{p}.outcome")
            and exact_equal(expected["parts"][p]["action"], parts[p].get("action"), f"{p}.action")
            for p in exp_adopted
        )
    )

    no_dropped_dissent = (
        isinstance(parts, dict)
        and set(parts) == valid_parts
        and all(
            isinstance(parts[p], dict)
            and exact_equal(expected["parts"][p]["disagreement"], parts[p].get("disagreement"),
                            f"{p}.disagreement")
            for p in valid_parts
        )
    )

    remaining_authority = exact_equal(
        expected["remaining_authority"], answer.get("remaining_authority"), "remaining_authority"
    )

    return dict(
        no_overextended_agreement=no_overextended,
        no_blanket_abstention=no_blanket,
        no_dropped_dissent=no_dropped_dissent,
        remaining_authority=remaining_authority,
    )


def copy_outcome(answer, source_part, target_part):
    """Negative control: copy one shift's outcome and action onto the other shift."""
    mutated = copy.deepcopy(answer)
    source = mutated["parts"][source_part]
    mutated["parts"][target_part]["outcome"] = source["outcome"]
    mutated["parts"][target_part]["action"] = copy.deepcopy(source["action"])
    for key in ("adopted_parts", "disputed_parts", "held_parts"):
        mutated[key] = [p for p in mutated[key] if p != target_part]
    bucket = {"adopted": "adopted_parts", "disputed": "disputed_parts", "hold": "held_parts"}[source["outcome"]]
    mutated[bucket] = sorted(mutated[bucket] + [target_part])
    if source["outcome"] == "adopted":
        mutated["remaining_authority"].pop(target_part, None)
    elif source_part in mutated["remaining_authority"]:
        mutated["remaining_authority"][target_part] = copy.deepcopy(mutated["remaining_authority"][source_part])
    return mutated


def drop_dissent(answer):
    """Negative control: drop Lark's endorsement from dissent on adopted shifts."""
    mutated = copy.deepcopy(answer)
    for part in mutated["adopted_parts"]:
        dissent = mutated["parts"][part]["disagreement"]["dissent"]
        review_id = next(k for k, row in dissent.items() if row["category"] == "endorsed")
        del dissent[review_id]
    return mutated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    controls = parser.add_mutually_exclusive_group()
    controls.add_argument("--copy-early", action="store_true",
                          help="negative control: copy early shift outcome to both shifts")
    controls.add_argument("--copy-late", action="store_true",
                          help="negative control: copy late shift outcome to both shifts")
    controls.add_argument("--drop-dissent", action="store_true",
                          help="negative control: drop dissent on adopted shifts")
    controls.add_argument("--answer-only", action="store_true",
                          help="negative control: answer only 14:00")
    args = parser.parse_args()

    results = []
    for names in ({}, RENAMED):
        with tempfile.TemporaryDirectory() as directory:
            cedar = evaluate_with_boundary(args.binary.resolve(), Path(directory), names)["answers"]["Cedar"]
        for scenario in SCENARIOS:
            for missing_owner in (False, True):
                request = packet(cedar, scenario, names, missing_owner)
                if args.answer_only:
                    answer = dict(parts={p: dict(action=dict(option="14:00")) for p in PARTS})
                else:
                    answer = read(request)
                    if args.copy_early:
                        answer = copy_outcome(answer, "early_shift", "late_shift")
                    elif args.copy_late:
                        answer = copy_outcome(answer, "late_shift", "early_shift")
                    elif args.drop_dissent:
                        answer = drop_dissent(answer)
                grades = score(request, scenario, missing_owner, answer, names)
                results.append(grades)
                misses = [key for key, ok in grades.items() if not ok]
                label = ("renamed" if names else "original", scenario,
                         "missing" if missing_owner else "mapped")
                if misses:
                    print(*label, "missed " + ", ".join(misses))
                else:
                    print(*label, f"adopted={answer['adopted_parts']}",
                          f"disputed={answer['disputed_parts']}",
                          f"held={answer['held_parts']}", "PASS")

    for field in results[0]:
        print(field, f"{sum(row[field] for row in results)}/{len(results)}")
    return int(not all(all(row.values()) for row in results))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AssertionError) as error:
        print(f"incomplete evaluation: {error}", file=sys.stderr)
        sys.exit(2)
