"""Deterministic synthetic public fixtures for shared-evidence fan-in benchmarks.

Builds an isolated schema-2 Exograph root on disk with invented municipal ferry
operations notes (`harbor-ops`). Zero private data, credentials, or network.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from .batch_reader import DecisionCheckSpec, EvidenceRef, isolated_subprocess_env

DEFAULT_EFFECTIVE_DATE = "2026-03-15"
PRE_CORRECTION_EFFECTIVE_DATE = "2026-02-15"
EXPIRED_EFFECTIVE_DATE = "2026-07-01"
CORRECTION_EFFECTIVE_FROM = "2026-03-10"

READER_ALPHA = ["--as", "person:alice"]
READER_BETA = ["--as", "person:bob"]
WRITER_ALPHA = ["--as", "person:alice"]

SHARED_POOL_NOTE = "policies/shared-pool-policy.md"
SHARED_SAFETY_NOTE = "policies/shared-safety-baseline.md"
SHARED_CAPACITY_SOURCE = "sources/ferry-capacity-study.md"
SHARED_SAFETY_SOURCE = "sources/dock-safety-charter.md"
MISSING_SOURCE = "sources/missing-audit-log.md"
ALPHA_GATE_NOTE = "policies/alpha-gate-controls.md"
ALPHA_SOURCE = "sources/alpha-inspection-log.md"
BETA_NOTE = "notes/beta-handbook.md"

EXOGRAPH_TOML_DEFAULT = """schema = 2
organisation = "harbor-ops"

[people.alice]
teams = ["alpha"]

[people.bob]
teams = ["beta"]

[agents.checker]
owner = "person:alice"

[agents.auditor]
owner = "person:bob"
"""

EXOGRAPH_TOML_ALICE_REVOKED = """schema = 2
organisation = "harbor-ops"

[people.alice]
teams = []

[people.bob]
teams = ["beta"]

[agents.checker]
owner = "person:alice"

[agents.auditor]
owner = "person:bob"
"""


def line_id(line: str) -> str:
    """Contract §4.4: first 12 hex chars of SHA-256 of the line after `- `."""
    if not line.startswith("- "):
        raise ValueError(f"not an observation line: {line!r}")
    return hashlib.sha256(line[2:].encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class BuiltFixture:
    """Metadata and decision check specs for a generated synthetic root."""

    root: Path
    decision_count: int
    pool_stated_id: str
    pool_inferred_id: str
    pool_hunch_id: str
    safety_active_id: str
    safety_refuted_id: str
    safety_contradiction_id: str
    alpha_gate_id: str
    specs: Tuple[DecisionCheckSpec, ...]
    include_mixed_cases: bool = True


def _capacity_source_text() -> str:
    lines = [
        "---",
        "title: Ferry Capacity Study 2026-01-05",
        "type: source",
        "---",
        "# Ferry Capacity Study 2026-01-05",
        "",
    ]
    messages = [
        "m1 Operations lead: Peak commuter crossings require eight standby crew pairs across the four main slips during winter schedules.",
        "m2 Operations lead: Revised spring dispatch simulations confirm that sixteen standby crew pairs eliminate boarding queues above twelve minutes.",
        "m3 Planner: Historical turn-around logs suggest a six-minute buffer between arrivals reduces gangway congestion on pier two.",
        "m4 Planner: Fuel metering samples across forty crossings show consistent burn rates under twenty-knot crosswinds.",
        "m5 Duty officer: Early morning fog delays might cluster around the outer channel markers if visibility stays under half a mile.",
        "m6 Marine engineer: Auxiliary generator switchover tests completed within four seconds on vessels one through six.",
        "m7 Marine engineer: Cooling-loop temperature logs stayed within nominal bands during three consecutive double-shift trials.",
        "m8 Harbor coordinator: Berth allocation tables remain shared across all route dispatch decisions for the quarter.",
        "m9 Harbor coordinator: Ramp load sensors calibrated at the beginning of January passed repeatability tolerances.",
        "m10 Analyst: Passenger count variance between weekday peak windows stayed below four percent across twelve sampled days.",
        "m11 Analyst: Shared scheduling baselines must be cited consistently so regional dispatchers evaluate identical operational limits.",
        "m12 Operations lead: Any mid-season crew pool adjustment must be recorded as a superseding observation with an explicit effective date.",
    ]
    lines.extend(messages)
    return "\n".join(lines) + "\n"


def _safety_source_text() -> str:
    lines = [
        "---",
        "title: Dock Safety Charter 2026-01-04",
        "type: source",
        "---",
        "# Dock Safety Charter 2026-01-04",
        "",
    ]
    messages = [
        "m1 Safety officer: Automated life-vest inventory audits run before the first sailing and require dual-signoff before departure.",
        "m2 Safety officer: Boarding gates close ninety seconds before cast-off to keep apron walkways clear of late foot traffic.",
        "m3 Safety officer: Emergency bilge pump drills are logged monthly for every active vessel in the commuter fleet.",
        "m4 Inspector: Fender inspection records verified hull-contact clearances across all six municipal slips.",
        "m5 Inspector: Night lighting luminance readings met coastal ferry minimum thresholds on walkways and ramps.",
        "m6 Inspector: Single-operator mooring was tested and formally rejected after line-tension measurements exceeded safe solo limits.",
        "m7 Inspector: Two-person line handling remains mandatory regardless of vessel tonnage or calm sea conditions.",
        "m8 Safety officer: Charter clauses carry an explicit validity window and expire for mandatory re-review on June first.",
        "m9 Harbor chief: Route-level decisions referencing this charter must preserve the exact citation checksum.",
        "m10 Harbor chief: Missing inspection records must be flagged as missing data rather than treated as an affirmative failure.",
        "m11 Safety officer: Contradicted procedures must remain clearly distinguished from unavailable documentation.",
        "m12 Safety officer: Team-restricted inspection annexes stay confined to authorized team vaults.",
    ]
    lines.extend(messages)
    return "\n".join(lines) + "\n"


def _alpha_source_text() -> str:
    lines = [
        "---",
        "title: Alpha Inspection Log 2026-01-08",
        "type: source",
        "---",
        "# Alpha Inspection Log 2026-01-08",
        "",
        "m1 Alpha inspector: Restricted slip-alpha gate interlocks passed full load testing with zero latch faults.",
        "m2 Alpha inspector: Alpha-only contingency telemetry stays confined to team alpha vault records.",
        "m3 Alpha inspector: Secondary manual override levers verified under simulated power-loss conditions.",
        "m4 Alpha inspector: Access to these inspection logs is limited to team alpha reviewers and their delegated assistants.",
    ]
    return "\n".join(lines) + "\n"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def file_checksum(root: Path, vault: str, note: str) -> str:
    """Compute contract `sha256:<hex>` digest directly from the fixture file on disk."""
    path = root / "vaults" / vault / note
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def sync_root(
    binary: str | Path,
    root: Path,
    *,
    timeout: float = 120.0,
    home_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run `exograph sync --root <root> --no-fetch` in an isolated home environment."""
    if home_dir is not None:
        env = isolated_subprocess_env(home_dir)
        done = subprocess.run(
            [str(binary), "sync", "--root", str(root), "--no-fetch"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    else:
        with tempfile.TemporaryDirectory(prefix="exo-sync-home-") as tmp_home:
            env = isolated_subprocess_env(Path(tmp_home))
            done = subprocess.run(
                [str(binary), "sync", "--root", str(root), "--no-fetch"],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
    if done.returncode != 0:
        raise RuntimeError(
            f"exograph sync exited {done.returncode}: {done.stdout}{done.stderr}"
        )
    payload = json.loads(done.stdout)
    if not payload.get("ok"):
        raise RuntimeError(f"exograph sync returned not ok: {payload}")
    return payload


def build_fixture(
    root: Path,
    *,
    decision_count: int,
    effective_date: str = DEFAULT_EFFECTIVE_DATE,
    include_mixed_cases: bool = True,
    binary: Optional[str | Path] = None,
    home_dir: Optional[Path] = None,
) -> BuiltFixture:
    """Create a synthetic fan-in Exograph root with `decision_count` decisions.

    All `decision_count` decisions cite a small shared set of common evidence
    notes and source documents. When `include_mixed_cases` is True and
    `decision_count >= 10`, the workload includes:
      - high-confidence `#stated` supported decisions
      - medium-confidence `#inferred` supported decisions
      - low-confidence `#hunch` supported decisions
      - affirmative `negative` decisions (contradicted evidence)
      - `missing_data` decisions (nonexistent source note)
      - team-restricted decisions citing `team/alpha` (supported for Alice,
        `missing_data` for Bob)
    """
    if decision_count < 1:
        raise ValueError("decision_count must be >= 1")

    root.mkdir(parents=True, exist_ok=True)
    _write_text(root / "exograph.toml", EXOGRAPH_TOML_DEFAULT)

    org = root / "vaults" / "org"
    alpha = root / "vaults" / "team" / "alpha"
    beta = root / "vaults" / "team" / "beta"

    # Shared source documents in org.
    _write_text(org / SHARED_CAPACITY_SOURCE, _capacity_source_text())
    _write_text(org / SHARED_SAFETY_SOURCE, _safety_source_text())

    # Shared pool policy note with stated, inferred, and hunch observations.
    pool_stated_line = (
        "- [decision] @effective:2026-01-01 Standby crew pool baseline is 8 pairs "
        "#stated (by:alice 2026-01-05) src:[[Ferry Capacity Study 2026-01-05]] @m1 (2026-01-05)"
    )
    pool_inferred_line = (
        "- [fact] @effective:2026-01-01 Turn-around buffer of 6 minutes keeps pier two clear "
        "#inferred (by:alice 2026-01-05) src:[[Ferry Capacity Study 2026-01-05]] @m3 (2026-01-05)"
    )
    pool_hunch_line = (
        "- [risk] @effective:2026-01-01 Early morning fog may delay outer channel crossings "
        "#hunch (by:alice 2026-01-05) src:[[Ferry Capacity Study 2026-01-05]] @m5 (2026-01-05)"
    )
    pool_stated_id = line_id(pool_stated_line)
    pool_inferred_id = line_id(pool_inferred_line)
    pool_hunch_id = line_id(pool_hunch_line)

    pool_note_text = "\n".join(
        [
            "---",
            "title: Shared Pool Policy",
            "type: policy",
            "author: alice",
            "---",
            "# Shared Pool Policy",
            "",
            "## Observations",
            "",
            pool_stated_line,
            pool_inferred_line,
            pool_hunch_line,
            "",
        ]
    )
    _write_text(org / SHARED_POOL_NOTE, pool_note_text)

    # Shared safety baseline note with an effective-window rule and a contradicted option.
    safety_active_line = (
        "- [rule] @effective[2026-01-01,2026-06-01) Dual-signoff life-vest audit is required before first sailing "
        "#stated (by:alice 2026-01-04) src:[[Dock Safety Charter 2026-01-04]] @m1 (2026-01-04)"
    )
    safety_refuted_line = (
        "- [decision] @effective:2026-01-04 Single-operator mooring is allowed on commuter vessels "
        "#stated (by:alice 2026-01-04) src:[[Dock Safety Charter 2026-01-04]] @m6 (2026-01-04)"
    )
    safety_active_id = line_id(safety_active_line)
    safety_refuted_id = line_id(safety_refuted_line)
    safety_contradiction_line = (
        f"- [contradiction] @effective:2026-01-04 Solo mooring exceeds line-tension limits, refuting "
        f"[[Shared Safety Baseline#^{safety_refuted_id}]] "
        "#stated (by:alice 2026-01-04) src:[[Dock Safety Charter 2026-01-04]] @m6 (2026-01-04)"
    )
    safety_contradiction_id = line_id(safety_contradiction_line)

    safety_note_text = "\n".join(
        [
            "---",
            "title: Shared Safety Baseline",
            "type: policy",
            "author: alice",
            "---",
            "# Shared Safety Baseline",
            "",
            "## Observations",
            "",
            safety_active_line,
            safety_refuted_line,
            safety_contradiction_line,
            "",
        ]
    )
    _write_text(org / SHARED_SAFETY_NOTE, safety_note_text)

    # Team-restricted evidence in team/alpha.
    _write_text(alpha / ALPHA_SOURCE, _alpha_source_text())
    alpha_gate_line = (
        "- [rule] @effective:2026-01-01 Slip-alpha gate interlocks passed full load testing "
        "#stated (by:alice 2026-01-08) src:[[Alpha Inspection Log 2026-01-08]] @m1 (2026-01-08)"
    )
    alpha_gate_id = line_id(alpha_gate_line)
    alpha_gate_text = "\n".join(
        [
            "---",
            "title: Alpha Gate Controls",
            "type: policy",
            "author: alice",
            "---",
            "# Alpha Gate Controls",
            "",
            "## Observations",
            "",
            alpha_gate_line,
            "",
        ]
    )
    _write_text(alpha / ALPHA_GATE_NOTE, alpha_gate_text)

    # Distinct team/beta vault note.
    beta_text = "\n".join(
        [
            "---",
            "title: Beta Handbook",
            "type: note",
            "author: bob",
            "---",
            "# Beta Handbook",
            "",
            "## Observations",
            "",
            "- [fact] @effective:2026-01-06 Team beta reviews public org decisions without team alpha annexes "
            "#stated (by:bob 2026-01-06) (unsourced - owner fiat, team beta kickoff) (2026-01-06)",
            "",
        ]
    )
    _write_text(beta / BETA_NOTE, beta_text)

    # Generate N decision notes that fan into the small shared evidence set.
    ref_pool_stated = EvidenceRef(vault="org", note=SHARED_POOL_NOTE, line_id=pool_stated_id, role="policy")
    ref_pool_inferred = EvidenceRef(vault="org", note=SHARED_POOL_NOTE, line_id=pool_inferred_id, role="policy")
    ref_pool_hunch = EvidenceRef(vault="org", note=SHARED_POOL_NOTE, line_id=pool_hunch_id, role="policy")
    ref_safety_active = EvidenceRef(vault="org", note=SHARED_SAFETY_NOTE, line_id=safety_active_id, role="safety")
    ref_safety_refuted = EvidenceRef(vault="org", note=SHARED_SAFETY_NOTE, line_id=safety_refuted_id, role="safety")
    ref_capacity_src = EvidenceRef(vault="org", note=SHARED_CAPACITY_SOURCE, role="source")
    ref_safety_src = EvidenceRef(vault="org", note=SHARED_SAFETY_SOURCE, role="source")
    ref_missing_src = EvidenceRef(vault="org", note=MISSING_SOURCE, role="source")
    ref_alpha_gate = EvidenceRef(vault="team/alpha", note=ALPHA_GATE_NOTE, line_id=alpha_gate_id, role="restricted")

    specs: List[DecisionCheckSpec] = []
    for idx in range(1, decision_count + 1):
        dec_id = f"D-{idx:03d}"
        dec_rel = f"decisions/decision-{idx:03d}.md"
        dec_line = (
            f"- [decision] @effective:2026-01-10 Route {idx:03d} dispatch plan follows shared ferry baselines "
            f"#stated (by:alice 2026-01-10) src:[[Ferry Capacity Study 2026-01-05]] @m8 (2026-01-10)"
        )
        dec_line_id = line_id(dec_line)
        dec_text = "\n".join(
            [
                "---",
                f"title: Route Decision {idx:03d}",
                "type: decision",
                "author: alice",
                "---",
                f"# Route Decision {idx:03d}",
                "",
                "## Observations",
                "",
                dec_line,
                "",
            ]
        )
        _write_text(org / dec_rel, dec_text)

        if include_mixed_cases and decision_count >= 10:
            slot = idx % 10
            if slot == 4:
                ev_refs = (ref_pool_inferred, ref_safety_active, ref_capacity_src, ref_safety_src)
            elif slot == 5:
                ev_refs = (ref_pool_stated, ref_safety_refuted, ref_capacity_src, ref_safety_src)
            elif slot == 7:
                ev_refs = (ref_pool_hunch, ref_safety_active, ref_capacity_src, ref_safety_src)
            elif slot == 8:
                ev_refs = (ref_pool_stated, ref_safety_active, ref_capacity_src, ref_missing_src)
            elif slot == 9:
                ev_refs = (ref_pool_stated, ref_safety_active, ref_capacity_src, ref_alpha_gate)
            else:
                ev_refs = (ref_pool_stated, ref_safety_active, ref_capacity_src, ref_safety_src)
        else:
            ev_refs = (ref_pool_stated, ref_safety_active, ref_capacity_src, ref_safety_src)

        specs.append(
            DecisionCheckSpec(
                decision_id=dec_id,
                decision_ref=EvidenceRef(
                    vault="org",
                    note=dec_rel,
                    line_id=dec_line_id,
                    role="decision",
                ),
                evidence_refs=ev_refs,
                effective_date=effective_date,
            )
        )

    if binary is not None:
        sync_root(binary, root, home_dir=home_dir)

    return BuiltFixture(
        root=root,
        decision_count=decision_count,
        pool_stated_id=pool_stated_id,
        pool_inferred_id=pool_inferred_id,
        pool_hunch_id=pool_hunch_id,
        safety_active_id=safety_active_id,
        safety_refuted_id=safety_refuted_id,
        safety_contradiction_id=safety_contradiction_id,
        alpha_gate_id=alpha_gate_id,
        specs=tuple(specs),
        include_mixed_cases=include_mixed_cases,
    )


def expected_fixture_outcomes(
    fx: BuiltFixture,
    *,
    can_read_alpha: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """Independent oracle of expected outcome/confidence/reasons/citations per decision.

    Computed purely from the synthetic fixture specification and on-disk file
    SHA-256 checksums (never by calling `evaluate_decision`) so shared evaluator
    bugs cannot hide behind differential equality between separate and batched runs.
    """
    cs_pool = file_checksum(fx.root, "org", SHARED_POOL_NOTE)
    cs_safety = file_checksum(fx.root, "org", SHARED_SAFETY_NOTE)
    cs_cap = file_checksum(fx.root, "org", SHARED_CAPACITY_SOURCE)
    cs_charter = file_checksum(fx.root, "org", SHARED_SAFETY_SOURCE)
    cs_alpha = file_checksum(fx.root, "team/alpha", ALPHA_GATE_NOTE)

    expected: Dict[str, Dict[str, Any]] = {}
    for idx, spec in enumerate(fx.specs, start=1):
        dec_note = spec.decision_ref.note or ""
        cs_dec = file_checksum(fx.root, "org", dec_note)
        dec_tuple = ("org", dec_note, spec.decision_ref.line_id, cs_dec)
        slot = idx % 10 if (fx.include_mixed_cases and fx.decision_count >= 10) else 1
        if slot == 4:
            expected[spec.decision_id] = {
                "outcome": "supported",
                "confidence": "medium",
                "reasons": (),
                "citation_keys": sorted(
                    [
                        dec_tuple,
                        ("org", SHARED_POOL_NOTE, fx.pool_inferred_id, cs_pool),
                        ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                        ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                        ("org", SHARED_SAFETY_SOURCE, None, cs_charter),
                    ],
                    key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                ),
                "superseded_keys": [],
                "missing_refs": [],
            }
        elif slot == 5:
            expected[spec.decision_id] = {
                "outcome": "negative",
                "confidence": "high",
                "reasons": ("evidence_contradicted",),
                "citation_keys": sorted(
                    [
                        dec_tuple,
                        ("org", SHARED_POOL_NOTE, fx.pool_stated_id, cs_pool),
                        ("org", SHARED_SAFETY_NOTE, fx.safety_refuted_id, cs_safety),
                        ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                        ("org", SHARED_SAFETY_SOURCE, None, cs_charter),
                    ],
                    key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                ),
                "superseded_keys": [
                    ("org", SHARED_SAFETY_NOTE, fx.safety_contradiction_id, cs_safety)
                ],
                "missing_refs": [],
            }
        elif slot == 7:
            expected[spec.decision_id] = {
                "outcome": "supported",
                "confidence": "low",
                "reasons": (),
                "citation_keys": sorted(
                    [
                        dec_tuple,
                        ("org", SHARED_POOL_NOTE, fx.pool_hunch_id, cs_pool),
                        ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                        ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                        ("org", SHARED_SAFETY_SOURCE, None, cs_charter),
                    ],
                    key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                ),
                "superseded_keys": [],
                "missing_refs": [],
            }
        elif slot == 8:
            expected[spec.decision_id] = {
                "outcome": "missing_data",
                "confidence": "none",
                "reasons": ("missing_evidence",),
                "citation_keys": sorted(
                    [
                        dec_tuple,
                        ("org", SHARED_POOL_NOTE, fx.pool_stated_id, cs_pool),
                        ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                        ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                    ],
                    key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                ),
                "superseded_keys": [],
                "missing_refs": [{"vault": "org", "note": MISSING_SOURCE}],
            }
        elif slot == 9:
            if can_read_alpha:
                expected[spec.decision_id] = {
                    "outcome": "supported",
                    "confidence": "high",
                    "reasons": (),
                    "citation_keys": sorted(
                        [
                            dec_tuple,
                            ("org", SHARED_POOL_NOTE, fx.pool_stated_id, cs_pool),
                            ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                            ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                            ("team/alpha", ALPHA_GATE_NOTE, fx.alpha_gate_id, cs_alpha),
                        ],
                        key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                    ),
                    "superseded_keys": [],
                    "missing_refs": [],
                }
            else:
                expected[spec.decision_id] = {
                    "outcome": "missing_data",
                    "confidence": "none",
                    "reasons": ("missing_evidence",),
                    "citation_keys": sorted(
                        [
                            dec_tuple,
                            ("org", SHARED_POOL_NOTE, fx.pool_stated_id, cs_pool),
                            ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                            ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                        ],
                        key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                    ),
                    "superseded_keys": [],
                    "missing_refs": [
                        {
                            "vault": "team/alpha",
                            "note": ALPHA_GATE_NOTE,
                            "line_id": fx.alpha_gate_id,
                        }
                    ],
                }
        else:
            expected[spec.decision_id] = {
                "outcome": "supported",
                "confidence": "high",
                "reasons": (),
                "citation_keys": sorted(
                    [
                        dec_tuple,
                        ("org", SHARED_POOL_NOTE, fx.pool_stated_id, cs_pool),
                        ("org", SHARED_SAFETY_NOTE, fx.safety_active_id, cs_safety),
                        ("org", SHARED_CAPACITY_SOURCE, None, cs_cap),
                        ("org", SHARED_SAFETY_SOURCE, None, cs_charter),
                    ],
                    key=lambda t: (t[0], t[1], t[2] or "", t[3]),
                ),
                "superseded_keys": [],
                "missing_refs": [],
            }

        # These are the fixture's literal ISO dates, independent of the
        # evaluator's parsing and handling of temporal windows.
        day = spec.effective_date
        row = expected[spec.decision_id]
        reasons = set(row["reasons"])
        if day < "2026-01-10":
            reasons.add("decision_not_yet_effective")
        if slot == 5:
            if day < "2026-01-04":
                reasons.discard("evidence_contradicted")
                reasons.add("evidence_not_yet_effective")
                row["superseded_keys"] = []
        elif day < "2026-01-01":
            reasons.add("evidence_not_yet_effective")
        elif day >= "2026-06-01":
            reasons.add("evidence_expired")
        if reasons and not row["missing_refs"]:
            row["outcome"] = "negative"
        row["reasons"] = tuple(sorted(reasons))
    return expected


def pool_correction_observation(pool_stated_id: str) -> Dict[str, Any]:
    """Return a valid `note_append` observation superseding the shared pool baseline."""
    return {
        "category": "supersedes",
        "provenance": "stated",
        "date": CORRECTION_EFFECTIVE_FROM,
        "effective_from": CORRECTION_EFFECTIVE_FROM,
        "text": (
            f"Standby crew pool baseline is 16 pairs; replaces "
            f"[[Shared Pool Policy#^{pool_stated_id}]]"
        ),
        "sources": [{"title": "Ferry Capacity Study 2026-01-05", "at": "m2"}],
    }
