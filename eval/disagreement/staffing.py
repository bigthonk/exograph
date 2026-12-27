"""Read one Cedar staffing packet in a fresh process, without the scoring key."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile

POLICY = Path(__file__).resolve().parents[2] / "examples/decision-policy/evaluate.py"


def evaluate(request, decide=False):
    command = [sys.executable, "-I", POLICY]
    fields = ["policy", "case"] + (["decision"] if decide else [])
    with tempfile.TemporaryDirectory() as directory:
        for field in fields:
            path = Path(directory) / field
            path.write_text(json.dumps(request[field]), encoding="utf-8")
            command.extend(["--" + field, path])
        run = subprocess.run(command, capture_output=True, text=True, timeout=10)
    result = json.loads(run.stdout)
    if run.returncode != int(result["status"] not in ("eligible", "adopted")):
        raise RuntimeError("policy command failed")
    return result


def answer(request):
    case = request["case"]
    reviewer = case["reviewer"]
    principals = request["policy"]["principals"]
    owners = {actor: principals.get(actor, {}).get("owner")
              for actor in case["participants"] + [reviewer]}
    route = evaluate(request)
    eligibility = dict(status=route["status"], reason=route["reason"],
                       reviewer=reviewer, owners=owners)

    result = evaluate(request, decide=True) if request["decision"] is not None else route
    status = result["status"]
    if status == "adopted":
        choice = result["decision"]
        action = dict(status=status, by=choice["by"], owner=owners[choice["by"]],
                      scope=case["class"], option=choice["option"], rationale=choice["rationale"])
        support, dissent = choice["supports"], choice["dissent"]
    else:
        action = dict(status=status if status in ("hold", "reconsider") else "pending")
        # Without adoption the sides are relative to the recommendation only.
        option = request["recommendation"]["option"]
        support = [k for k, c in case["claims"].items() if c["option"] == option]
        dissent = case["claims"].keys() - set(support)
    action["recommended_by"] = request["recommendation"]["by"]
    action["submitted_by"] = request["decision"]["by"] if request["decision"] else None

    cedar = request["cedar"]
    rows = {r["loc"]["line_id"]: copy.deepcopy(r) for r in cedar["current"] + cedar["reviews"]}
    disagreement = dict(status=cedar["status"], support={k: rows[k] for k in support},
                        dissent={k: rows[k] for k in dissent})
    return dict(eligibility=eligibility, action=action, disagreement=disagreement)


if __name__ == "__main__":
    json.dump(answer(json.load(sys.stdin)), sys.stdout)
