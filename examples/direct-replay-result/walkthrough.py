"""Compare direct-replay cases in a fresh reader after discarding executor state."""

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

HERE = Path(__file__).resolve().parent
GAP_DIR = HERE.parent / "gap-priority"
sys.path.insert(0, str(HERE))
import consume  # noqa: E402


def _load_gap_demo():
    spec = importlib.util.spec_from_file_location("gap_priority_demo", GAP_DIR / "demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gap_demo = _load_gap_demo()

WIDTH = gap_demo.observation("question", "measurable: Does South meet the width threshold?")
BERTH_WITH_WIDTH = gap_demo.observation(
    "decision",
    "Choose berth "
    + gap_demo.pointer("Checks", gap_demo.DEPTH)
    + " "
    + gap_demo.pointer("Checks", WIDTH),
)
DEFAULT_LIMITATION = "Synthetic South direct replay only. No operational clearance."
DEFAULT_INPUTS = {
    "east": "calibrated sounding line",
    "west": "calibrated sounding line",
    "tank": "unchanged",
}
EXPECTED_AUTHORIZATION = {
    "measurement_only": True,
    "decision_change_authorized": False,
    "operational_clearance_granted": False,
    "work_commissioned": False,
    "approval_changed": False,
    "vault_modified": False,
}


def export_south_request(binary, root, choices=gap_demo.INSPECTION, review=None, actor="person:reader"):
    """Run the existing #1308 exporter on a synced local root."""
    if review is None:
        review = (GAP_DIR / "eval/review.json").read_text(encoding="utf-8")
    proc = gap_demo.run(
        binary, root, choices, actor, "--budget", "2", "--export-request", review=review
    )
    proc.check_returncode()
    return proc.stdout.encode("utf-8")


def write_disposable_result(
    request_raw,
    evidence_dir,
    result_path,
    observation,
    claimed_outcome,
    *,
    inputs=None,
    limitations=None,
    evidence_limitations=None,
    factory_receipt_path=None,
):
    """Create a disposable v1 result + evidence artifact in an executor directory."""
    req = json.loads(request_raw.decode("utf-8"))
    req_sha = sha256(request_raw).hexdigest()
    attempt_id = f"{req['id']}:1"
    used_inputs = dict(DEFAULT_INPUTS if inputs is None else inputs)
    used_limitations = [DEFAULT_LIMITATION] if limitations is None else list(limitations)
    used_ev_limitations = used_limitations if evidence_limitations is None else list(evidence_limitations)

    evidence_dir = Path(evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)

    if factory_receipt_path is not None:
        scope = {
            "human_approved": True,
            "disposable": True,
            "max_attempts": 1,
            "max_cost": 2,
            "cost_unit": "survey_point",
            "expires_at": 20,
        }
        approval_line = (consume.canonical({"request_id": req["id"], "attempt_id": attempt_id, **scope}) + "\n").encode("ascii")
        obs_line = (consume.canonical(observation) + "\n").encode("ascii")
        ref = sha256(approval_line + obs_line).hexdigest()[:32]
        artifact = {
            "version": 1,
            "request_sha256": req_sha,
            "request_id": req["id"],
            "attempt_id": attempt_id,
            "result_ref": ref,
            "scope": scope,
            "inputs": used_inputs,
            "observation": observation,
            "limitations": used_ev_limitations,
        }
        ev_bytes = (consume.canonical(artifact) + "\n").encode("ascii")
        (evidence_dir / f"{ref}.json").write_bytes(ev_bytes)
        receipt = {
            "status": "exported",
            "result_ref": ref,
            "sha256": sha256(ev_bytes).hexdigest(),
            "approval_sha256": sha256(approval_line).hexdigest(),
        }
        Path(factory_receipt_path).write_text(consume.canonical(receipt) + "\n", encoding="utf-8")
        result_ref = ref
    else:
        artifact = {
            "version": 1,
            "request_sha256": req_sha,
            "request_id": req["id"],
            "attempt_id": attempt_id,
            "inputs": used_inputs,
            "observation": observation,
            "limitations": used_ev_limitations,
        }
        ev_bytes = (consume.canonical(artifact) + "\n").encode("ascii")
        ev_hex = sha256(ev_bytes).hexdigest()
        (evidence_dir / f"{ev_hex}.json").write_bytes(ev_bytes)
        result_ref = f"sha256:{ev_hex}"

    if result_path is not None:
        envelope = {
            "version": 1,
            "request_id": req["id"],
            "attempt_id": attempt_id,
            "outcome": claimed_outcome,
            "result_refs": [result_ref],
            "limitations": used_limitations,
        }
        Path(result_path).write_text(consume.canonical(envelope) + "\n", encoding="utf-8")
    return result_ref


def run_fresh_reader(
    binary,
    root,
    request_path,
    evidence_dir,
    choices,
    *,
    actor="person:pilot",
    result_path=None,
    factory_receipt_path=None,
    extra=(),
):
    """Run consume.py in a fresh reader process with its own isolated HOME."""
    with tempfile.TemporaryDirectory() as reader_home:
        cmd = [
            sys.executable, "-IB", str(HERE / "consume.py"),
            "--binary", str(binary),
            "--root", str(root),
            "--as", actor,
            "--request", str(request_path),
            "--evidence-dir", str(evidence_dir),
        ]
        if result_path is not None:
            cmd.extend(["--result", str(result_path)])
        if factory_receipt_path is not None:
            cmd.extend(["--factory-receipt", str(factory_receipt_path)])
        cmd.extend(extra)
        cmd.extend(choices)
        env = {"HOME": reader_home, "PATH": os.environ["PATH"]}
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)


def snapshot_tree(root):
    return {p.relative_to(root): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


def run_comparison(binary):
    """Run all seven comparison cases (covering all six verification scenarios) after discarding executor state."""
    results = {}

    def run_case(name, *, observation, claimed, with_width=False, mutate_after_export=None):
        with tempfile.TemporaryDirectory() as work_str:
            work = Path(work_str)
            vault_root = work / "vault_root"
            vault_root.mkdir()
            gap_demo.inspection(vault_root)

            review = json.loads((GAP_DIR / "eval/review.json").read_text(encoding="utf-8"))
            choices = list(gap_demo.INSPECTION)
            if with_width:
                gap_demo.note(vault_root, "Checks", gap_demo.SOUTH, gap_demo.INK, gap_demo.DEPTH, WIDTH)
                gap_demo.note(vault_root, "Choices", gap_demo.SAIL, gap_demo.PRINT, BERTH_WITH_WIDTH)
                berth_choice = gap_demo.choice(10, BERTH_WITH_WIDTH, "South", "divert")
                review["decision_refs"] = [berth_choice[2]]
                choices = berth_choice + list(gap_demo.CHOICES)

            gap_demo.sync(binary, vault_root)
            request_raw = export_south_request(binary, vault_root, choices=choices, review=json.dumps(review))

            # Simulate an executor producing disposable output inside its own private directory
            # alongside a private ledger, exporting only the portable handoff files, and then
            # discarding the entire executor directory before the fresh reader runs.
            executor_home = work / "executor_home"
            executor_home.mkdir()
            (executor_home / "ledger.json").write_text('{"spent": 1}\n', encoding="utf-8")
            executor_out = executor_home / "out"
            write_disposable_result(
                request_raw, executor_out / "evidence", executor_out / "result.json", observation, claimed
            )

            handoff = work / "handoff"
            handoff.mkdir()
            request_path = handoff / "request.json"
            request_path.write_bytes(request_raw)
            evidence_dir = handoff / "evidence"
            shutil.copytree(executor_out / "evidence", evidence_dir)
            result_path = handoff / "result.json"
            shutil.copyfile(executor_out / "result.json", result_path)

            # Discard executor directory and ledger completely.
            shutil.rmtree(executor_home)
            assert not executor_home.exists()

            if mutate_after_export is not None:
                mutate_after_export(vault_root)
                gap_demo.sync(binary, vault_root)

            before_files = snapshot_tree(vault_root)
            proc = run_fresh_reader(
                binary, vault_root, request_path, evidence_dir, choices,
                actor="person:pilot", result_path=result_path,
            )
            after_files = snapshot_tree(vault_root)
            assert before_files == after_files, f"{name}: vault modified by read-only consumer"
            assert proc.stderr == "", f"{name}: unexpected stderr: {proc.stderr}"
            body = json.loads(proc.stdout)
            assert body["authorization"] == EXPECTED_AUTHORIZATION
            results[name] = {"exit_code": proc.returncode, "report": body}

    run_case(
        "both_pass",
        observation={"east": "pass", "west": "pass", "tank": "pass"},
        claimed="supported",
    )
    run_case(
        "both_fail",
        observation={"east": "fail", "west": "fail", "tank": "pass"},
        claimed="refuted",
    )
    run_case(
        "failed_tank_control",
        observation={"east": "pass", "west": "pass", "tank": "fail"},
        claimed="inconclusive",
    )
    run_case(
        "stale_decision",
        observation={"east": "pass", "west": "pass", "tank": "pass"},
        claimed="supported",
        mutate_after_export=lambda root: gap_demo.note(
            root, "Choices", gap_demo.SAIL, gap_demo.PRINT, gap_demo.BERTH,
            gap_demo.observation("decision", "Extra check " + gap_demo.pointer("Checks", gap_demo.INK), day=2),
        ),
    )
    run_case(
        "missing_width_depth_pass",
        observation={"east": "pass", "west": "pass", "tank": "pass"},
        claimed="supported",
        with_width=True,
    )
    run_case(
        "missing_width_depth_fail",
        observation={"east": "fail", "west": "fail", "tank": "pass"},
        claimed="refuted",
        with_width=True,
    )
    run_case(
        "mismatched_claimed_result",
        observation={"east": "fail", "west": "fail", "tank": "pass"},
        claimed="supported",
    )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args()
    print(json.dumps(run_comparison(args.binary), sort_keys=True, indent=2))
