"""Follow the published retry proposal to a fresh reader's recommendation."""

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[1] / "examples"
sys.path[:0] = [str(EXAMPLES / name) for name in ("exploration", "investigations")]
import explore
import investigate
from retry import measure


def sample():
    return json.loads((EXAMPLES / "exploration/sample.json").read_bytes(),
                      object_pairs_hook=investigate.unique)


def preview(binary):
    snapshot = sample()
    proposals = explore.propose(snapshot)
    matches = [p for p in proposals["candidates"] if p["request"]["test_id"] == investigate.TEST]
    if len(matches) != 1:
        raise ValueError("no unique retry proposal")
    proposal = matches[0]
    request = proposal["request"]
    for key in ("version", "test_id", "outcome_rules"):
        if investigate.canonical(request[key]) != investigate.canonical(investigate.PLAN[key]):
            raise ValueError("incompatible executor")
    if (investigate.canonical(request["max_attempts"]) != "1" or request["decision_refs"] != []
            or request["evidence_refs"] != ["a1", "b1", "c1"]):
        raise ValueError("unexpected fixture")
    evidence = [row for row in snapshot["records"] if row["ref"] in request["evidence_refs"]]
    with binary.open("rb") as source:
        build = hashlib.file_digest(source, "sha256").hexdigest()
    plan = dict(proposal, evidence=evidence, build=build,
                procedure="Discard the reply, retry once on the latest checksum and rebuild.")
    return dict(plan, approval=investigate.digest(plan))


def attempt(counts, error=None):
    return {"id": secrets.token_hex(16), "ref": secrets.token_hex(16),
            "counts": counts, "error": error}


def commission(binary, state, approval, executor):
    """Reserve the one attempt before execution. A replay only reads the receipt."""
    plan = preview(binary)
    if approval != plan["approval"]:
        raise ValueError("stale or absent fixture approval")
    request = plan["request"]
    path = state / "trial.json"
    if path.exists():
        saved = json.loads(path.read_bytes(), object_pairs_hook=investigate.unique)
        if investigate.canonical(saved["plan"]) != investigate.canonical(plan):
            raise ValueError("state belongs to another trial")
        trial = saved["attempt"]
        if investigate.canonical(saved["result"]) != investigate.canonical(
                investigate.result(request, trial)):
            raise ValueError("unverified receipt")
        return plan, trial, 0

    trial = attempt(None, "Attempt interrupted.")

    def save():
        investigate.save(path, {"plan": plan, "attempt": trial,
                                "result": investigate.result(request, trial)})

    save()
    try:
        counts = executor(binary)
        investigate.interpret(counts)
        trial.update(counts=counts, error=None)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        trial["error"] = "Local test failed or timed out."
    if preview(binary) != plan:
        raise ValueError("inputs changed during execution")
    save()
    return plan, trial, 1


def replay(request, receipt):
    """Return the verified result to the selector, retaining the published inputs."""
    snapshot = sample()
    snapshot["readable_context_refs"] = receipt["result_refs"]
    snapshot["history"].append({"request": request, "result": receipt, "closed_seq": 9})
    report = explore.propose(snapshot)
    expected = dict(receipt, test_id=request["test_id"], evidence_refs=request["evidence_refs"],
                    closed_seq=9)
    del expected["version"]
    if (report["coverage"] != "complete" or report["prior"] != [expected]
            or any(p["request"]["test_id"] == request["test_id"] for p in report["candidates"])):
        raise ValueError("missing history or repeated work")
    return report["prior"][0]


def finding(receipt, counts, protocol, current=True):
    source = {"request_id": receipt["request_id"], "attempt_id": receipt["attempt_id"],
              "result_ref": receipt["result_refs"][0], "counts": counts,
              "limitations": receipt["limitations"]}
    return {"source": source, "current": current, "failed": receipt["outcome"] == "failed",
            "protocol": protocol}


def read(view):
    with tempfile.TemporaryDirectory() as home:
        proc = subprocess.run(
            [sys.executable, "-IB", str(HERE / "reader.py")], input=json.dumps(view),
            cwd=home, env={"HOME": home, "TMPDIR": home}, text=True,
            capture_output=True, timeout=10, check=True,
        )
        return json.loads(proc.stdout, object_pairs_hook=investigate.unique)


def score(view, basis, recommendation, citation, comparisons):
    expected = {"basis": basis, "recommendation": recommendation, "citation": citation,
                "comparisons": comparisons}
    try:
        answer = read(view)
    except (OSError, subprocess.SubprocessError, ValueError):
        answer = None
    exchanged = isinstance(answer, dict) and answer.keys() == expected.keys()
    return {"exchange": exchanged, "answer": answer,
            "correct": investigate.canonical(answer) == investigate.canonical(expected)}


def compare(request, trial, receipt, build):
    # Local facts about retry.measure, outside the v1 request and result.
    action = dict(operation="note_append", retry_policy="refresh checksum then retry once",
                  measurement_point="after index rebuild", revision=build)

    # Independent worlds. Only the measured one spent an attempt.
    def control(counts, error=None):
        return finding(investigate.result(request, attempt(counts, error)), counts, action)

    supported = control([1, 2, 2])
    refuted = control([1, 1, 1])
    unknown = control([1, 2, None])
    failed = control(None, "Attempt interrupted.")
    earlier = dict(request, id=secrets.token_hex(16))
    old = finding(investigate.result(earlier, attempt([1, 2, 2])), [1, 2, 2], action, current=False)
    measured = finding(receipt, trial["counts"], action)
    create = json.loads((HERE / "create.json").read_bytes(), object_pairs_hook=investigate.unique)
    create.update(current=True, failed=False)
    arms = {}

    def check(name, rows, basis, recommendation="defer", cite=None, complete=True,
              missing=(), different=()):
        view = {"complete": complete, "action": action, "findings": rows}
        comparisons = []
        for row in rows:
            if complete and row["current"]:
                differences = list(action) if row is create else list(different)
                comparisons.append(dict(source=row["source"], protocol=row["protocol"],
                                        missing=list(missing), different=differences))
        arms[name] = score(view, basis, recommendation, cite and cite["source"], comparisons)

    check("no result", [], "no current result")
    check("supported", [supported], "supported", "check first", supported)
    check("refuted", [refuted], "refuted", "consider one retry", refuted)
    check("inconclusive", [unknown], "inconclusive", cite=unknown)
    check("failed", [failed], "failed", cite=failed)
    check("superseded", [old], "no current result")
    check("replacement", [refuted, old], "refuted", "consider one retry", refuted)
    check("partial", [], "incomplete", complete=False)
    check("disputed", [dict(old, current=True), refuted], "review")
    choice = {"supported": "check first", "refuted": "consider one retry"}
    outcome = receipt["outcome"]
    for name, rows in (("measured", [measured]), ("append first", [measured, create]),
                       ("create first", [create, measured])):
        check(name, rows, outcome, choice.get(outcome, "defer"), measured)
    check("create only", [create], "no applicable result")
    unnamed = action.copy()
    del unnamed["operation"]
    check("missing operation", [dict(refuted, protocol=unnamed)], "missing protocol",
          missing=["operation"])
    other = dict(action, revision="another build")
    check("other revision", [dict(refuted, protocol=other)], "no applicable result",
          different=["revision"])
    return action, arms


def evaluate(binary, state, approval, executor=measure):
    state.mkdir(mode=0o700, exist_ok=True)
    with (state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plan, trial, executions = commission(binary, state, approval, executor)
        request = plan["request"]
        receipt = investigate.result(request, trial)
        prior = replay(request, receipt)
        _, again, repeated = commission(binary, state, approval, executor)
        if repeated or again != trial:
            raise ValueError("replay changed the trial")
    action, arms = compare(request, trial, receipt, plan["build"])
    correct = sum(arm["correct"] for arm in arms.values())
    return dict(plan, result=receipt, counts=trial["counts"], executions=executions,
                prior=prior, action=action,
                replay_executions=repeated, arms=arms, correct=correct,
                exchanges=sum(arm["exchange"] for arm in arms.values()),
                passed=correct == len(arms) and receipt["outcome"] in ("supported", "refuted"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--approve-fixture")
    args = parser.parse_args()
    try:
        if args.approve_fixture is None:
            report = preview(args.binary)
        else:
            report = evaluate(args.binary, args.state, args.approve_fixture)
    except (OSError, KeyError, TypeError, ValueError):
        parser.exit(1, "Check fixture inputs, approval and private trial state.\n")
    print(json.dumps(report, indent=2))
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    sys.exit(main())
