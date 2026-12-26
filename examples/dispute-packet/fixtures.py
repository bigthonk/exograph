#!/usr/bin/env python3
"""Public synthetic Exograph fixtures for `examples/dispute-packet/`.

Creates an isolated schema-2 Exograph root using invented teams, people, agents,
and notes covering all verification scenarios:
  1. One side repeated five times (same underlying origin, 5 repetitions vs 1 competing side)
  2. A shared flawed measurement (two competing interpretations of one source + separate audit warning)
  3. A later withdrawal (ended effective window + live supersession withdrawal for freshness checks)
  4. Missing source & no-evidence defects + restricted-vault access boundary
  5. Tiny byte budget (reusing rich scenarios under tight and impossibly small byte caps)
  6. Clean no-disagreement negative control (distinguishing negative result from missing/inaccessible data)

No real personal data, credentials, network access, or deployment configuration.
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dispute_packet as dp  # noqa: E402

EXOGRAPH_TOML = """schema = 2
organisation = "harbor"

[people.maya]
teams = ["platform", "security"]

[people.liam]
teams = ["platform"]

[people.zoe]
teams = ["security"]

[agents.scout]
owner = "team:platform"
kind = "ai"
ceiling = ["org", "team", "agent"]

[agents.relay]
owner = "team:platform"
kind = "ai"
ceiling = ["org", "team", "agent"]

[agents.triage]
owner = "person:maya"
kind = "ai"
ceiling = ["org", "team", "person", "agent"]

[legacy]
maya = "human"
liam = "human"
zoe = "human"
scout = "ai"
relay = "ai"
triage = "ai"
"""


def _line_id(line):
    trimmed = line.lstrip(dp.RUST_SPACE)
    if trimmed.startswith("- "):
        trimmed = trimmed[2:]
    trimmed = trimmed.rstrip(dp.RUST_SPACE)
    return hashlib.sha256(trimmed.encode("utf-8")).hexdigest()[:12]


def _write(root, rel_path, content):
    full = Path(root) / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")


def _isolated_env(home_dir):
    env = {}
    for key in ("PATH", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT"):
        if key in os.environ:
            env[key] = os.environ[key]
    env["HOME"] = str(home_dir)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "Fixture"
    env["GIT_AUTHOR_EMAIL"] = "fixture@example.test"
    env["GIT_COMMITTER_NAME"] = "Fixture"
    env["GIT_COMMITTER_EMAIL"] = "fixture@example.test"
    return env


def seed_root(root_dir, binary=None, home_dir=None):
    """Create the synthetic schema-2 root in a new or empty directory and optionally sync it.

    Refuses non-empty destinations so an existing Exograph installation is never overwritten.
    Returns a dict of key line IDs and note paths for deterministic verification.
    """
    root = Path(root_dir)
    if root.exists():
        if not root.is_dir():
            raise FileExistsError(f"{root} exists and is not a directory")
        if any(root.iterdir()):
            raise FileExistsError(f"{root} is not empty; refusing to overwrite existing files")
    else:
        root.mkdir(parents=True, exist_ok=False)
    _write(root, "exograph.toml", EXOGRAPH_TOML)

    # ------------------------------------------------------------------
    # Scenario 1: One side repeated five times (team/platform)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/platform/sources/load-test-2026-12-01.md",
        "---\ntitle: Load Test 2026-12-01\n---\n# Load Test 2026-12-01\n\n"
        "m1 Synthetic burst test showed 120s retry window cleared 99.4% of transient stalls.\n",
    )
    _write(
        root,
        "vaults/team/platform/sources/queue-incident-2026-12-02.md",
        "---\ntitle: Queue Incident 2026-12-02\n---\n# Queue Incident 2026-12-02\n\n"
        "m1 On 2026-12-02 a 120s retry window saturated worker pools during downstream blackout; 30s capped backlog.\n",
    )
    # Intermediate digest cited by two of the five repetitions (still traces to the same single origin!)
    _write(
        root,
        "vaults/team/platform/reports/load-digest.md",
        "---\ntitle: Load Digest\ntype: report\n---\n# Load Digest\n\n## Observations\n"
        "- [fact] Burst test summary recommends 120s retry window #inferred (by:scout 2026-12-01) "
        "src:[[Load Test 2026-12-01]] @m1 (2026-12-01)\n",
    )

    rep1 = (
        "- [decision] Raise the worker retry window to 120 seconds #stated (by:liam 2026-12-01) "
        "src:[[Load Test 2026-12-01]] @m1 (2026-12-01)"
    )
    rep1_id = _line_id(rep1)
    rep2 = (
        "- [decision] Raise the worker retry window to 120 seconds #inferred (by:scout 2026-12-01) "
        "src:[[Load Test 2026-12-01]] @m1 (2026-12-01)"
    )
    rep3 = (
        "- [decision] Raise the worker retry window to 120 seconds #inferred (by:relay 2026-12-02) "
        "src:[[Load Digest]] (2026-12-02)"
    )
    rep4 = (
        "- [fact] Raise the worker retry window to 120 seconds #hunch (by:triage 2026-12-02) "
        "src:[[Load Digest]] (2026-12-02)"
    )
    rep5 = (
        "- [decision] Raise the worker retry window to 120 seconds #inferred (by:scout 2026-12-03) "
        "src:[[Load Test 2026-12-01]] @m1 (2026-12-03)"
    )
    side_b = (
        f"- [contradiction] Keep the worker retry window at 30 seconds to prevent queue saturation "
        f"[[Retry Window#^{rep1_id}]] #stated (by:maya 2026-12-02) "
        f"src:[[Queue Incident 2026-12-02]] @m1 (2026-12-02)"
    )
    side_b_id = _line_id(side_b)
    q1 = (
        "- [question] Should the worker retry window be raised to 120 seconds or kept at 30 seconds? "
        "#stated (by:maya 2026-12-02) (unsourced - owner fiat, triage call 2026-12-02) (2026-12-02)"
    )
    auth1 = (
        "- [authority] Only person:maya (platform lead) may approve changes to the production retry window; "
        "no agent may settle this dispute #stated (by:maya 2026-12-01) "
        "(unsourced - owner fiat, platform charter) (2026-12-01)"
    )
    act1 = (
        "- [next] Choose whether to hold the 2026-12-05 release or ship with 30s temporary cap pending review "
        "#stated (by:liam 2026-12-03) (unsourced - owner fiat, release checklist) (2026-12-03)"
    )

    _write(
        root,
        "vaults/team/platform/decisions/retry-window.md",
        "---\ntitle: Retry Window\ntype: decision\n---\n# Retry Window\n\n## Observations\n"
        + "\n".join([q1, auth1, act1, rep1, rep2, rep3, rep4, rep5, side_b])
        + "\n",
    )

    # ------------------------------------------------------------------
    # Scenario 2: Shared flawed measurement (team/platform)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/platform/sources/probe-reading-2026-12-01.md",
        "---\ntitle: Probe Reading 2026-12-01\n---\n# Probe Reading 2026-12-01\n\n"
        "m2 Probe #4 recorded a peak reading of 92C at 14:00 UTC during ramp test.\n",
    )
    _write(
        root,
        "vaults/team/platform/sources/calibration-log-2026-12-03.md",
        "---\ntitle: Calibration Log 2026-12-03\n---\n# Calibration Log 2026-12-03\n\n"
        "m1 Probe #4 thermopile failed zero-point calibration; readings from 2026-12-01 have +18C drift.\n",
    )
    cool_a = (
        "- [decision] Lower the cooling shutdown limit to 70C because the 92C spike signals thermal runaway "
        "#stated (by:liam 2026-12-01) src:[[Probe Reading 2026-12-01]] @m2 (2026-12-01)"
    )
    cool_a_id = _line_id(cool_a)
    cool_b = (
        f"- [contradiction] Keep the cooling shutdown limit at 85C because the 92C spike is a benign warm-up transient "
        f"[[Cooling Limit#^{cool_a_id}]] #stated (by:maya 2026-12-02) "
        f"src:[[Probe Reading 2026-12-01]] @m2 (2026-12-02)"
    )
    cool_b_id = _line_id(cool_b)
    cool_q = (
        "- [question] Does the cooling loop require a 70C shutdown limit or is 85C safe under ramp load? "
        "#stated (by:maya 2026-12-02) (unsourced - owner fiat, thermal review) (2026-12-02)"
    )
    _write(
        root,
        "vaults/team/platform/decisions/cooling-limit.md",
        "---\ntitle: Cooling Limit\ntype: decision\n---\n# Cooling Limit\n\n## Observations\n"
        + "\n".join([cool_q, cool_a, cool_b])
        + "\n",
    )
    # Separate note in the same vault flagging the shared measurement as flawed!
    flaw_line = (
        "- [warning] Probe #4 calibration failed on 2026-12-01 (+18C bias); all readings in Probe Reading 2026-12-01 are flawed "
        "#stated (by:maya 2026-12-03) src:[[Probe Reading 2026-12-01]] @m2 "
        "src:[[Calibration Log 2026-12-03]] @m1 (2026-12-03)"
    )
    flaw_id = _line_id(flaw_line)
    _write(
        root,
        "vaults/team/platform/reviews/sensor-audit.md",
        "---\ntitle: Sensor Audit\ntype: review\n---\n# Sensor Audit\n\n## Observations\n"
        + flaw_line
        + "\n",
    )

    # ------------------------------------------------------------------
    # Scenario 3: Later withdrawal (ended effective window + live supersession target)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/platform/sources/cache-benchmark-2026-12-01.md",
        "---\ntitle: Cache Benchmark 2026-12-01\n---\n# Cache Benchmark 2026-12-01\n\n"
        "m1 Local LRU cut p99 latency from 42ms to 11ms.\n"
        "m2 Shared Redis kept p99 at 24ms with consistent invalidation.\n",
    )
    w_a = (
        "- [decision] Use local LRU cache for session lookups #stated (by:liam 2026-12-01) "
        "src:[[Cache Benchmark 2026-12-01]] @m1 (2026-12-01)"
    )
    w_a_id = _line_id(w_a)
    w_b = (
        f"- [contradiction] @effective[2026-12-01,2026-12-04) Require shared Redis cache for session lookups "
        f"[[Cache Policy#^{w_a_id}]] #stated (by:maya 2026-12-01) "
        f"src:[[Cache Benchmark 2026-12-01]] @m2 (2026-12-01)"
    )
    w_b_id = _line_id(w_b)
    _write(
        root,
        "vaults/team/platform/decisions/cache-policy.md",
        "---\ntitle: Cache Policy\ntype: decision\n---\n# Cache Policy\n\n## Observations\n"
        + "\n".join([w_a, w_b])
        + "\n",
    )

    # ------------------------------------------------------------------
    # Scenario 4: Missing source + no-evidence defect (team/platform)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/platform/sources/cost-sheet-2026-12-01.md",
        "---\ntitle: Cost Sheet 2026-12-01\n---\n# Cost Sheet 2026-12-01\n\n"
        "m1 Cold storage tier reduces monthly spend by 38%.\n",
    )
    ms_a = (
        "- [decision] Archive logs to cold tier after 7 days #stated (by:liam 2026-12-01) "
        "src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
    )
    ms_a_id = _line_id(ms_a)
    ms_b = (
        f"- [contradiction] Keep logs hot for 30 days for incident forensics [[Log Retention#^{ms_a_id}]] "
        f"#stated (by:maya 2026-12-02) src:[[Missing Telemetry 2026-12-01]] @m4 (2026-12-02)"
    )
    ms_b_id = _line_id(ms_b)
    ms_c = (
        f"- [contradiction] Keep logs hot for 14 days as a middle ground [[Log Retention#^{ms_a_id}]] "
        f"#inferred (by:scout 2026-12-02) (2026-12-02)"
    )
    ms_c_id = _line_id(ms_c)
    _write(
        root,
        "vaults/team/platform/decisions/log-retention.md",
        "---\ntitle: Log Retention\ntype: decision\n---\n# Log Retention\n\n## Observations\n"
        + "\n".join([ms_a, ms_b, ms_c])
        + "\n",
    )

    # ------------------------------------------------------------------
    # Scenario 5: Clean negative control (no disagreement)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/platform/decisions/settled-port.md",
        "---\ntitle: Settled Port\ntype: decision\n---\n# Settled Port\n\n## Observations\n"
        "- [decision] Bind internal metrics endpoint on port 9100 #stated (by:maya 2026-12-01) "
        "src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)\n",
    )

    # ------------------------------------------------------------------
    # Access boundary vault: team/security (visible to maya & zoe, HIDDEN from liam!)
    # ------------------------------------------------------------------
    _write(
        root,
        "vaults/team/security/sources/audit-memo-2026-12-02.md",
        "---\ntitle: Audit Memo 2026-12-02\n---\n# Audit Memo 2026-12-02\n\n"
        "m1 Security hold applies to key rotation schedule.\n",
    )
    sec_a = (
        "- [decision] Rotate signing keys every 30 days #stated (by:zoe 2026-12-01) "
        "src:[[Audit Memo 2026-12-02]] @m1 (2026-12-01)"
    )
    sec_a_id = _line_id(sec_a)
    sec_b = (
        f"- [contradiction] Rotate signing keys every 90 days [[Key Rotation#^{sec_a_id}]] "
        f"#stated (by:maya 2026-12-02) src:[[Audit Memo 2026-12-02]] @m1 (2026-12-02)"
    )
    _write(
        root,
        "vaults/team/security/decisions/key-rotation.md",
        "---\ntitle: Key Rotation\ntype: decision\n---\n# Key Rotation\n\n## Observations\n"
        + "\n".join([sec_a, sec_b])
        + "\n",
    )

    # Private vault person/maya (HIDDEN from liam!)
    _write(
        root,
        "vaults/person/maya/scratch.md",
        "---\ntitle: Maya Scratch\n---\n# Maya Scratch\n\n## Observations\n"
        "- [hunch] Secret private draft note about retry window #hunch (by:maya 2026-12-02) "
        "(unsourced - owner fiat, scratchpad) (2026-12-02)\n",
    )

    if binary:
        env = _isolated_env(home_dir or root)
        subprocess.run(
            [binary, "sync", "--root", str(root), "--no-fetch"],
            env=env,
            check=True,
            capture_output=True,
        )

    return {
        "root": str(root),
        "repeated_five": {
            "vault": "team/platform",
            "note": "decisions/retry-window.md",
            "rep1_id": rep1_id,
            "side_b_id": side_b_id,
        },
        "shared_flawed": {
            "vault": "team/platform",
            "note": "decisions/cooling-limit.md",
            "cool_a_id": cool_a_id,
            "cool_b_id": cool_b_id,
            "flaw_id": flaw_id,
        },
        "later_withdrawal": {
            "vault": "team/platform",
            "note": "decisions/cache-policy.md",
            "w_a_id": w_a_id,
            "w_b_id": w_b_id,
        },
        "missing_source": {
            "vault": "team/platform",
            "note": "decisions/log-retention.md",
            "ms_a_id": ms_a_id,
            "ms_b_id": ms_b_id,
            "ms_c_id": ms_c_id,
        },
        "no_disagreement": {
            "vault": "team/platform",
            "note": "decisions/settled-port.md",
        },
        "restricted": {
            "vault": "team/security",
            "note": "decisions/key-rotation.md",
            "sec_a_id": sec_a_id,
        },
    }


class RecordingClient:
    """Wraps a real CallClient and records every tool call for offline replay."""

    def __init__(self, inner):
        self.inner = inner
        self.actor = inner.actor
        self.parents = inner.parents
        self.caller_chain = inner.caller_chain
        self.calls = []

    def call(self, tool, args):
        req_args = copy.deepcopy(args)
        ok, body = self.inner.call(tool, req_args)
        self.calls.append({"tool": tool, "args": req_args, "ok": ok, "body": copy.deepcopy(body)})
        return ok, body


def main(argv=None):
    parser = argparse.ArgumentParser(description="Seed a synthetic Exograph root for dispute-packet.")
    parser.add_argument("dest", help="target directory for the new synthetic root")
    parser.add_argument("--binary", default=shutil.which("exograph"), help="exograph binary to sync with")
    parser.add_argument("--no-sync", action="store_true", help="write files only without running exograph sync")
    args = parser.parse_args(argv)
    info = seed_root(args.dest, binary=None if args.no_sync else args.binary)
    print(json.dumps(info, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
