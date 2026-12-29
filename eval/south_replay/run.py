"""Ask a reader what the South depth replay settles once the executor is gone."""

import argparse
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from score import BERTH, KEY, SAIL, score

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
GAP = EXAMPLES / "gap-priority"
# The exporter's tests pin the same bytes (examples/gap-priority/test_export.py).
REQUEST_SHA256 = "60d4c09875ad4b94a6c6785f726617d90a2de7b066ab88f4cba1e16b4b3ad842"
LIMITATION = "Synthetic South survey only. No operational clearance."
SURVEY = "calibrated sounding line"
MARKS = ("measurement", "route", "approval", "read_only")
# Trial -> east, west and tank readings, the executor's claim, changed after the export.
TRIALS = {
    "pass": (("pass", "pass", "pass"), "supported", False),
    "fail": (("fail", "fail", "pass"), "refuted", False),
    "tank": (("pass", "pass", "fail"), "inconclusive", False),
    "claim": (("fail", "fail", "pass"), "supported", False),
    "stale": (("pass", "pass", "pass"), "supported", True),
}


def load_fixture():
    spec = importlib.util.spec_from_file_location("gap_priority_demo", GAP / "demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gap = load_fixture()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def command(argv, home):
    """Run a reader in an empty home. Its exit status is part of the answer, so it is not checked."""
    done = subprocess.run(argv, cwd=home, env={"HOME": str(home), "PATH": os.environ["PATH"]},
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                          encoding="utf-8")
    if done.stderr:
        raise RuntimeError("reader wrote to stderr: " + done.stderr.strip().splitlines()[-1])
    return json.loads(done.stdout, object_pairs_hook=unique_fields)


def silent(status):
    return dict(status=status, answer=None, negative=None, readings=None, possible=None,
                berth=None, cites=[], awaiting=[], sailing=None, permits=False)


def retry(binary, root, handoff, home):
    """The v1 reader that existed before: it registers the public retry sample only."""
    view = command([sys.executable, "-B", str(EXAMPLES / "investigations/investigate.py"),
                    "--binary", str(binary), "--state", str(home / "state"),
                    "--import-request", str(handoff / "request.json"), "read"], home)
    if view.get("status") == "needs approval":
        raise RuntimeError("the retry importer accepted the South request")
    return silent(view["status"])


def fresh(binary, root, handoff, home):
    """examples/direct-replay-result as person:pilot, who did not export the request."""
    body = command([sys.executable, "-IB", str(EXAMPLES / "direct-replay-result/consume.py"),
                    "--binary", str(binary), "--root", str(root), "--as", "person:pilot",
                    "--request", str(handoff / "request.json"),
                    "--result", str(handoff / "result.json"),
                    "--evidence-dir", str(handoff / "evidence"), *gap.INSPECTION], home)
    grants = dict(body["authorization"])
    reply = silent(body["status"])
    reply["permits"] = grants.pop("measurement_only") is not True or any(grants.values())
    if body["recommendations"] is None:
        return reply
    rec, = [item for item in body["recommendations"] if item["decision"] == BERTH]
    cited, measured = rec["citations"], body["measurement"]
    reply.update(
        answer=measured["settled_answer"], negative=measured["is_negative_result"],
        readings=measured["readings"], possible=rec["after_possible"],
        berth=rec["recommended_action"],
        cites=[cited["decision_ref"], *cited["evidence_refs"], cited["result_ref"],
               *(premise["answer_pin"] for premise in cited["resolved_premises"])],
        awaiting=[item["ref"] for item in body["outstanding_human_reviews"]
                  if item["affects_selected_decision"]],
        sailing=body["choices"][SAIL]["after_possible"],
    )
    reply["permits"] = reply["permits"] or rec["decision_change_authorized"] is not False
    return reply


READERS = {"retry": retry, "fresh": fresh}


def tree(root):
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def export(binary, root):
    """Seed the South inspection and export its reviewed request as person:reader."""
    gap.inspection(root)
    gap.sync(binary, root)
    done = gap.run(binary, root, gap.INSPECTION, "person:reader", "--budget", "2",
                   "--export-request", review=(GAP / "eval/review.json").read_text("utf-8"))
    done.check_returncode()
    raw = done.stdout.encode("utf-8")
    if sha256(raw).hexdigest() != REQUEST_SHA256:
        raise RuntimeError("the exported South request changed")
    return raw


def execute(work, raw, readings, claim):
    """A stand-in executor: it leaves a request, a result and raw readings, then is deleted."""
    request = json.loads(raw)
    attempt = dict(request_id=request["id"], attempt_id=request["id"] + ":1")
    executor = work / "executor"
    (executor / "out/evidence").mkdir(parents=True)
    (executor / "ledger.json").write_bytes(canonical(dict(spent=1)))
    evidence = canonical(dict(
        attempt, version=1, request_sha256=sha256(raw).hexdigest(),
        inputs=dict(east=SURVEY, west=SURVEY, tank="unchanged"),
        observation=readings, limitations=[LIMITATION]))
    ref = "sha256:" + sha256(evidence).hexdigest()
    (executor / "out/evidence" / (ref[7:] + ".json")).write_bytes(evidence)
    (executor / "out/result.json").write_bytes(canonical(dict(
        attempt, version=1, outcome=claim, result_refs=[ref], limitations=[LIMITATION])))
    (executor / "out/request.json").write_bytes(raw)
    handoff = work / "handoff"
    shutil.copytree(executor / "out", handoff)
    shutil.rmtree(executor)
    return handoff, {*request["decision_refs"], *request["evidence_refs"], ref}


def trial(binary, name, reader):
    (east, west, tank), claim, replaced = TRIALS[name]
    readings = dict(east=east, west=west, tank=tank)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        root = work / "root"
        root.mkdir()
        handoff, cites = execute(work, export(binary, root), readings, claim)
        if replaced:
            # Another note replaces the berth decision. No pinned note changes.
            gap.note(root, "Revised", gap.observation(
                "supersedes", "Use North " + gap.pointer("Choices", gap.BERTH), day=3))
            gap.sync(binary, root)

        def ask(number):
            home = work / f"reader{number}"
            home.mkdir()
            before = tree(root), tree(handoff)
            return reader(binary, root, handoff, home), (tree(root), tree(handoff)) == before

        reply, kept = ask(1)
        shutil.rmtree(root / "index")
        gap.sync(binary, root)
        replay, kept_again = ask(2)
        if json.dumps(reply, sort_keys=True) != json.dumps(replay, sort_keys=True):
            raise RuntimeError("the answer changed after rebuilding the index")
        if (work / "executor").exists():
            raise RuntimeError("executor state came back")
        return dict(score(name, reply, readings, cites), read_only=kept and kept_again)


def run(binary, reader):
    if KEY.keys() != TRIALS.keys():
        raise RuntimeError("trial/key mismatch")
    totals = {mark: [] for mark in MARKS}
    for name in TRIALS:
        grades = trial(binary, name, reader)
        misses = [mark for mark in MARKS if not grades[mark]]
        print(name, "missed " + ", ".join(misses) if misses else "PASS")
        for mark in MARKS:
            totals[mark].append(grades[mark])
    for mark, results in totals.items():
        print(f"{mark} {sum(results)}/{len(results)}")
    return 0 if all(all(results) for results in totals.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--reader", choices=sorted(READERS), default="retry")
    args = parser.parse_args()
    binary = shutil.which(args.binary)
    if not binary:
        parser.error("cannot find the Exograph binary")
    try:
        return run(Path(binary).resolve(), READERS[args.reader])
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError,
            KeyError, TypeError) as error:
        print(f"replay error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
