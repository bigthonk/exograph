#!/usr/bin/env python3
"""Plan, check, run one approved session, or collect without a model. See README.md."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys

from checks import MIXED, P, Refused, preflight, require, scenario, trial
import compare as compare_mod
import report
import study


def plan(root):
    rows = []
    optional = {k: [] for k in study.PROMPTS}
    for job, setup in study.schedule(root.name).items():
        attempts = study.places(root, job)
        group = optional.get(job.split("-")[1], rows)
        group.append({"session": job, "setup": setup, "attempts": len(attempts),
                      "last": study.status(attempts[-1]) if attempts else "unmeasured"})
    return {"study": root.name, "setups": P["setups"], "limits_per_session": P["limits"],
            "usd_per_session": {"claude-code": 2, "codex": "uncapped, requires external cap"},
            "sessions": rows, "optional_diagnostics": optional if root.name == "explore" else {}}


def counts(rows):
    return {k: {"attempted": v["attempted"], "graded": v["graded"]} for k, v in rows.items()}


def collect(base, root, review):
    scenario.case()
    try:
        judgments = compare_mod.parse_json_strict(review.read_text()) if review else {}
    except (OSError, ValueError) as error:
        raise Refused("could not read the review file as JSON") from error
    result = report.collect(root, judgments)
    study.save(base / (root.name + ".json"), result)
    return {"juniper_live": result["juniper_live"], "private_report": root.name + ".json",
            "writers": counts(result["writers"]), "directions": counts(result["directions"]),
            "diagnostics": {k: counts(rows) for k, rows in result["diagnostics"].items()}}


RESERVED_WORKSPACE_FILES = (
    {".handoff-baseline", "lock", "checked.json"}
    | {f"{s}-pin.json" for s in study.STUDIES}
    | {f"{s}.json" for s in study.STUDIES}
)


def _safe_workspace_output(base, out_path, protected_inputs):
    raw = out_path if out_path.is_absolute() else base / out_path
    require(not raw.is_symlink(), "comparison output cannot be a symlink")
    target = raw.resolve()
    require(raw == target, "comparison output must not traverse symlinks or parent references")
    require(target.is_relative_to(base) and target != base,
            "comparison output must be a file inside the private workspace")
    rel = target.relative_to(base)
    require(rel.parts[0] not in study.STUDIES, "comparison output cannot write inside study trial directories")
    require(not (len(rel.parts) == 1 and rel.parts[0] in RESERVED_WORKSPACE_FILES),
            "comparison output cannot overwrite workspace state or pin files")
    require(target.suffix != ".part", "comparison output cannot use a temporary .part suffix")
    require(not target.is_dir(), "comparison output must be a file, not a directory")
    require(target not in protected_inputs, "comparison output cannot overwrite an input record or review file")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return target


def compare_workspace(base, studies, reviews, records_paths, out_path):
    scenario.case()
    files = compare_mod.expand_record_paths(records_paths)
    if records_paths:
        records = compare_mod.load_records(files)
        label = "records"
    else:
        records = []
        for study_name in studies:
            root = base / study_name
            if not root.exists():
                continue
            pin = base / (study_name + "-pin.json")
            info = trial.load(pin)
            require(info["protocol"] == scenario.protocol_digest() and info["diagnostic"] == study.PROMPTS,
                    "protocol or diagnostic changed during study")
            records.extend(compare_mod.records_from_baseline_report(report.collect(root, {})))
        label = "all" if len(studies) > 1 else studies[0]
    judged = compare_mod.load_reviews(reviews) if reviews else {}
    protected = {Path(p).resolve() for p in (*reviews, *files)}
    dest = _safe_workspace_output(base, out_path or Path(label + "-comparison.json"), protected)
    result = compare_mod.compare(records, judged)
    compare_mod.atomic_save_json(dest, result)
    return result


def execute(a):
    base = a.work.resolve()
    require(not base.is_relative_to(Path("/tmp").resolve()) and not base.is_relative_to(MIXED.parents[1]),
            "choose a private workspace outside the checkout and /tmp")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not base.stat().st_mode & 0o077, "workspace must be private (mode 700)")
    marker = base / ".handoff-baseline"
    if not marker.exists():
        require(not any(base.iterdir()), "start in a new empty workspace")
        marker.touch(exist_ok=False)
    root = base / a.study
    with (base / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # A killed supervisor drops this lock. A surviving client still holds its session lock.
        for ran in base.glob("*/*/*/trial/*/ran.json"):
            try:
                trial.ran(ran.parent)
            except SystemExit:
                raise Refused("a client is still running. Check it before continuing") from None
        if a.command == "plan":
            return plan(root)
        stamp = base / "checked.json"
        if a.command == "preflight":
            stamp.unlink(missing_ok=True)
            out = preflight(a.binary, base)
            if not out["blockers"]:
                study.save(stamp, study.fingerprint(a.binary))
            return out
        pin = base / (a.study + "-pin.json")
        if a.command == "collect":
            if root.exists():
                info = trial.load(pin)
                require(info["protocol"] == scenario.protocol_digest() and info["diagnostic"] == study.PROMPTS,
                        "protocol or diagnostic changed during study")
            return collect(base, root, a.review)
        if a.command == "compare":
            studies = list(study.STUDIES) if getattr(a, "all_studies", False) else [a.study]
            return compare_workspace(base, studies, getattr(a, "review", ()), getattr(a, "records", ()),
                                     getattr(a, "out", None))
        scenario.case()
        fingerprint = study.fingerprint(a.binary)
        if a.command == "freeze":
            require(trial.load(pin) == fingerprint, "binary or protocol changed during study")
            require(a.session in study.schedule(a.study) and a.session.endswith("-writer"), "select a writer")
            writers = study.places(root, a.session)
            require(writers and study.status(writers[-1]) == "needs freeze", "no interrupted freeze")
            folder = writers[-1].parent
            require(trial.of_trial(folder)["binary"] == str(a.binary), "use the original binary")
            return {"digest": study.freeze(folder)}
        require(stamp.exists() and trial.load(stamp) == fingerprint,
                "run a successful preflight with this binary first")
        if root.exists():
            require(trial.load(pin) == fingerprint, "binary or protocol changed during study")
        return {"session": a.session, "status": study.start(root, a.session, a.binary, a.paid,
                                                             a.budget_usd, a.external_cap, a.retry)}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--study", choices=study.STUDIES, default="explore")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("plan")
    commands.add_parser("collect").add_argument("--review", type=Path)
    comp = commands.add_parser("compare")
    comp.add_argument("--review", action="append", default=[], type=Path)
    comp.add_argument("--records", nargs="+", default=[], type=Path)
    comp.add_argument("--all-studies", action="store_true")
    comp.add_argument("--out", type=Path)
    for name in ("preflight", "freeze", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--binary", required=True, type=lambda s: Path(s).resolve())
        if name != "preflight":
            sub.add_argument("session")
    sub = commands.choices["run"]
    sub.add_argument("--paid", action="store_true", required=True)
    sub.add_argument("--budget-usd", required=True, type=float)
    sub.add_argument("--external-cap", action="store_true")
    sub.add_argument("--retry", action="store_true")
    a = p.parse_args()
    try:
        result = execute(a)
    except BlockingIOError:
        sys.exit("another session is running")
    except Refused as error:
        if a.command == "compare":
            sys.exit("comparison refused, check private inputs, workspace and output path")
        sys.exit(str(error))
    except (Exception, SystemExit):
        # Upstream errors can contain client output, paths and model text.
        sys.exit("check setup and private logs, then use plan and collect before any retry")
    print(json.dumps(result, indent=2))
    if result.get("blockers") or result.get("status") == "adapter failure":
        sys.exit(1)


if __name__ == "__main__":
    main()
