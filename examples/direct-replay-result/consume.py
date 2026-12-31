"""Read-only fresh-reader consumer for a #1308 direct replay v1 result."""

import argparse
from datetime import date
from hashlib import sha256
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(EXAMPLES / "gap-priority"),
    str(EXAMPLES / "decision-watch"),
    str(EXAMPLES / "decision-record"),
    str(EXAMPLES / "decision-policy"),
]
import evaluate  # noqa: E402
import priority  # noqa: E402
import record  # noqa: E402
from watch import parse, readable_vaults, relations, require, valid_note_path  # noqa: E402


def _load_derive():
    spec = importlib.util.spec_from_file_location(
        "disagreement_gaps_derive", EXAMPLES / "disagreement-gaps/derive.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


derive = _load_derive()

MAX_JSON_BYTES = 64 * 1024
MAX_REFS = 32
MAX_REF_LEN = 256
MAX_TEXT_LEN = 1000
MAX_OUTCOME_KEY_LEN = 100

SHA256_HEX = re.compile(r"[0-9a-f]{64}")
HEX_32 = re.compile(r"[0-9a-f]{32}")
SHA256_REF = re.compile(r"sha256:([0-9a-f]{64})")
PIN_LINE = re.compile(
    r"(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):(.+\.md)#\^([a-f0-9]{12})@sha256:([0-9a-f]{64})"
)
PIN_RECEIPT = re.compile(
    r"(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):(.+\.md)#L([1-9][0-9]*)@sha256:([0-9a-f]{64})"
)
REQUEST_FIELDS = frozenset({
    "version", "id", "question", "decision_refs", "evidence_refs",
    "hypotheses", "test_id", "outcome_rules", "max_attempts",
})
RESULT_FIELDS = frozenset({
    "version", "request_id", "attempt_id", "outcome", "result_refs", "limitations",
})
PLAN_FIELDS = frozenset({"name", "replace", "cost", "max_cost", "failed", "controls"})
HYPOTHESIS_FIELDS = frozenset({"answer", "cause", "predict"})
CAUSE_FIELDS = frozenset({"kind", "name"})
CAUSE_KINDS = frozenset({"fixture", "test", "assumption", "output"})
EVIDENCE_REQUIRED = frozenset({
    "version", "request_sha256", "request_id", "attempt_id",
    "inputs", "observation", "limitations",
})
EVIDENCE_OPTIONAL = frozenset({"result_ref", "scope"})
SCOPE_FIELDS = frozenset({
    "human_approved", "disposable", "max_attempts", "max_cost", "cost_unit", "expires_at",
})
FACTORY_RECEIPT_FIELDS = frozenset({"status", "result_ref", "sha256", "approval_sha256"})
OUTCOMES = frozenset({"supported", "refuted", "inconclusive", "failed"})
EXPECTED_INSTRUCTIONS = (
    "For review only. Substitute only the listed direct inputs in the failed "
    "runs. Repeat controls unchanged. Leave the question open unless all "
    "readings match one full prediction."
)


class ConsumerFailure(Exception):
    """Structured non-leaking refusal for exit 1."""

    def __init__(self, status, reason, extra=None):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.extra = extra or {}


def authorization_boundary():
    """Explicit invariant: reading a replay never grants permission or alters state."""
    return {
        "measurement_only": True,
        "decision_change_authorized": False,
        "operational_clearance_granted": False,
        "work_commissioned": False,
        "approval_changed": False,
        "vault_modified": False,
    }


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object key")
        obj[key] = value
    return obj


def _reject_constant(literal):
    raise ValueError(f"non-standard JSON constant {literal!r}")


def _parse_finite_float(literal):
    value = float(literal)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON float {literal!r}")
    return value


def parse_json_bytes(raw):
    text = raw.decode("utf-8")
    return json.loads(
        text,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
        parse_float=_parse_finite_float,
    )


def _label(value, max_len=MAX_TEXT_LEN):
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and len(value) <= max_len
        and "\x00" not in value
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    )


def _text(value, max_len=MAX_TEXT_LEN):
    return (
        type(value) is str
        and bool(value.strip())
        and len(value) <= max_len
        and "\x00" not in value
    )


def _open_dir_nofollow(part, dir_fd=None):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    if dir_fd is None:
        return os.open(part, flags)
    return os.open(part, flags, dir_fd=dir_fd)


def _resolve_walk_start(path):
    if path.is_absolute():
        parts = path.parts[1:]
        if sys.platform == "darwin" and parts and parts[0] in ("tmp", "var"):
            return _open_dir_nofollow(Path("/private") / parts[0]), parts[1:]
        return _open_dir_nofollow(path.anchor or os.sep), parts
    return _open_dir_nofollow("."), path.parts


def open_dir_safe(directory):
    directory = Path(directory)
    cur_fd, parts = _resolve_walk_start(directory)
    if any(p in ("", ".", "..") for p in parts):
        os.close(cur_fd)
        raise ValueError("invalid directory path")
    try:
        for part in parts:
            nxt = _open_dir_nofollow(part, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd


def read_regular_from_dir(dir_fd, filename, limit=MAX_JSON_BYTES):
    if not filename or "/" in filename or "\\" in filename or filename in (".", "..") or "\x00" in filename:
        raise ValueError("invalid filename")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(filename, flags, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            data = stream.read(limit + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > limit:
        raise ValueError("file exceeds size limit")
    return data


def read_safe_file(path, limit=MAX_JSON_BYTES):
    path = Path(path)
    cur_fd, parts = _resolve_walk_start(path)
    if not parts or any(p in ("", ".", "..") for p in parts):
        os.close(cur_fd)
        raise ValueError("invalid path")
    try:
        for part in parts[:-1]:
            nxt = _open_dir_nofollow(part, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
        return read_regular_from_dir(cur_fd, parts[-1], limit=limit)
    finally:
        os.close(cur_fd)


def _valid_limitations(items):
    return (
        type(items) is list
        and len(items) <= MAX_REFS
        and all(_text(item, MAX_TEXT_LEN) for item in items)
    )


def parse_request_artifact(raw):
    """Strictly parse and validate a #1308 gap_direct_replay v1 request."""
    try:
        data = parse_json_bytes(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ConsumerFailure("invalid_request", "malformed_request_json") from None

    if type(data) is not dict or data.keys() != REQUEST_FIELDS:
        raise ConsumerFailure("invalid_request", "invalid_request_schema")
    if raw != (canonical(data) + "\n").encode("ascii"):
        raise ConsumerFailure("invalid_request", "noncanonical_request_bytes")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ConsumerFailure("invalid_request", "unsupported_request_version")
    if data["test_id"] != "gap_direct_replay":
        raise ConsumerFailure("invalid_request", "unsupported_test_id")
    if type(data["max_attempts"]) is not int or data["max_attempts"] != 1:
        raise ConsumerFailure("invalid_request", "unsupported_max_attempts")

    fields_no_id = {k: v for k, v in data.items() if k != "id"}
    expected_id = "gap-" + sha256(canonical(fields_no_id).encode("ascii")).hexdigest()
    if data["id"] != expected_id:
        raise ConsumerFailure("invalid_request", "request_id_mismatch")

    question_text = data["question"]
    if not _text(question_text, MAX_TEXT_LEN) or "\r" in question_text:
        raise ConsumerFailure("invalid_request", "invalid_question")
    q_lines = question_text.split("\n")
    if len(q_lines) != 3 or not q_lines[0].startswith("measurable: "):
        raise ConsumerFailure("invalid_request", "invalid_question_format")
    if q_lines[1] != EXPECTED_INSTRUCTIONS:
        raise ConsumerFailure("invalid_request", "invalid_procedure_instructions")

    try:
        plan = parse_json_bytes(q_lines[2].encode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ConsumerFailure("invalid_request", "invalid_procedure_plan") from None

    if type(plan) is not dict or plan.keys() != PLAN_FIELDS or q_lines[2] != canonical(plan):
        raise ConsumerFailure("invalid_request", "invalid_procedure_plan")
    if not _label(plan["name"]):
        raise ConsumerFailure("invalid_request", "invalid_procedure_plan")
    cost, max_cost = plan["cost"], plan["max_cost"]
    if type(cost) is not int or type(max_cost) is not int or not (0 < cost <= max_cost):
        raise ConsumerFailure("invalid_request", "invalid_cost_bounds")

    failed, controls = plan["failed"], plan["controls"]
    if (
        type(failed) is not list or len(failed) < 2 or not all(_label(r) for r in failed)
        or failed != sorted(set(failed))
        or type(controls) is not list or len(controls) < 1 or not all(_label(r) for r in controls)
        or controls != sorted(set(controls))
        or not set(failed).isdisjoint(controls)
    ):
        raise ConsumerFailure("invalid_request", "invalid_plan_runs")
    expected_runs = set(failed) | set(controls)

    hyps_raw = data["hypotheses"]
    if type(hyps_raw) is not list or len(hyps_raw) != 2 or not all(_text(h, MAX_TEXT_LEN) for h in hyps_raw):
        raise ConsumerFailure("invalid_request", "invalid_hypotheses")

    hypotheses = {}
    for expected_answer, entry in zip(("yes", "no"), hyps_raw):
        try:
            parsed = parse_json_bytes(entry.encode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
            raise ConsumerFailure("invalid_request", "invalid_hypotheses") from None
        if type(parsed) is not dict or parsed.keys() != HYPOTHESIS_FIELDS or entry != canonical(parsed):
            raise ConsumerFailure("invalid_request", "invalid_hypotheses")
        if parsed["answer"] != expected_answer:
            raise ConsumerFailure("invalid_request", "invalid_hypotheses")
        cause = parsed["cause"]
        if (
            type(cause) is not dict or cause.keys() != CAUSE_FIELDS
            or type(cause["kind"]) is not str or cause["kind"] not in CAUSE_KINDS
            or not _label(cause["name"])
        ):
            raise ConsumerFailure("invalid_request", "invalid_hypotheses")
        predict = parsed["predict"]
        if (
            type(predict) is not dict or set(predict.keys()) != expected_runs
            or not all(type(v) is str and v in ("pass", "fail") for v in predict.values())
            or any(predict[c] != "pass" for c in controls)
        ):
            raise ConsumerFailure("invalid_request", "invalid_predictions")
        hypotheses[expected_answer] = parsed

    if hypotheses["yes"]["cause"] == hypotheses["no"]["cause"]:
        raise ConsumerFailure("invalid_request", "duplicate_causes")
    if hypotheses["yes"]["predict"] == hypotheses["no"]["predict"]:
        raise ConsumerFailure("invalid_request", "identical_predictions")

    replace = plan["replace"]
    if type(replace) is not dict or not replace or not set(replace.keys()) <= {"yes", "no"}:
        raise ConsumerFailure("invalid_request", "invalid_replacements")
    for key, replacement in replace.items():
        cause = hypotheses[key]["cause"]
        if (
            not _label(replacement)
            or replacement == cause["name"]
            or cause["kind"] == "output"
            or (cause["kind"] == "fixture" and replacement.startswith("output:"))
        ):
            raise ConsumerFailure("invalid_request", "invalid_replacements")

    expected_rules = {
        canonical(hypotheses["yes"]["predict"]): "supported",
        canonical(hypotheses["no"]["predict"]): "refuted",
    }
    rules = data["outcome_rules"]
    if (
        type(rules) is not dict
        or rules != expected_rules
        or any(len(k) > MAX_OUTCOME_KEY_LEN for k in rules)
    ):
        raise ConsumerFailure("invalid_request", "invalid_outcome_rules")

    decision_refs = data["decision_refs"]
    evidence_refs = data["evidence_refs"]
    for refs in (decision_refs, evidence_refs):
        if (
            type(refs) is not list or not (1 <= len(refs) <= MAX_REFS)
            or not all(type(item) is str and len(item) <= MAX_REF_LEN for item in refs)
            or refs != sorted(set(refs))
        ):
            raise ConsumerFailure("invalid_request", "invalid_references")

    decisions = []
    vault = None
    for item in decision_refs:
        match = PIN_LINE.fullmatch(item)
        if not match:
            raise ConsumerFailure("invalid_request", "invalid_decision_pin")
        v, note, line_id, digest = match.groups()
        if not valid_note_path(note):
            raise ConsumerFailure("invalid_request", "invalid_decision_pin")
        if vault is None:
            vault = v
        elif vault != v:
            raise ConsumerFailure("invalid_request", "cross_vault_references")
        decisions.append({
            "pin": item,
            "ref": f"{v}:{note}#^{line_id}",
            "vault": v,
            "note": note,
            "line_id": line_id,
            "checksum": f"sha256:{digest}",
        })

    question_pins = []
    receipt_pins = []
    for item in evidence_refs:
        m_line = PIN_LINE.fullmatch(item)
        if m_line:
            v, note, line_id, digest = m_line.groups()
            if not valid_note_path(note):
                raise ConsumerFailure("invalid_request", "invalid_evidence_pin")
            if v != vault:
                raise ConsumerFailure("invalid_request", "cross_vault_references")
            question_pins.append({
                "pin": item,
                "ref": f"{v}:{note}#^{line_id}",
                "vault": v,
                "note": note,
                "line_id": line_id,
                "checksum": f"sha256:{digest}",
            })
            continue
        m_rec = PIN_RECEIPT.fullmatch(item)
        if m_rec:
            v, note, line_no, digest = m_rec.groups()
            if not valid_note_path(note):
                raise ConsumerFailure("invalid_request", "invalid_evidence_pin")
            if v != vault:
                raise ConsumerFailure("invalid_request", "cross_vault_references")
            receipt_pins.append({
                "pin": item,
                "ref": f"{v}:{note}#L{line_no}",
                "vault": v,
                "note": note,
                "line_number": int(line_no),
                "checksum": f"sha256:{digest}",
            })
            continue
        raise ConsumerFailure("invalid_request", "invalid_evidence_pin")

    if len(question_pins) != 1:
        raise ConsumerFailure("invalid_request", "invalid_question_pin")
    if len(receipt_pins) != len(expected_runs):
        raise ConsumerFailure("invalid_request", "invalid_receipt_pins")
    receipt_notes = {(r["note"], r["checksum"]) for r in receipt_pins}
    if len(receipt_notes) != 1:
        raise ConsumerFailure("invalid_request", "invalid_receipt_pins")

    return {
        "request": data,
        "request_sha256": sha256(raw).hexdigest(),
        "vault": vault,
        "question_line": q_lines[0],
        "plan": plan,
        "hypotheses": hypotheses,
        "decisions": decisions,
        "question_pin": question_pins[0],
        "receipt_pins": receipt_pins,
    }


def _parse_result_ref(value):
    if type(value) is not str or len(value) > MAX_REF_LEN:
        return None
    m_sha = SHA256_REF.fullmatch(value)
    if m_sha:
        return ("sha256", m_sha.group(1), f"{m_sha.group(1)}.json")
    if HEX_32.fullmatch(value):
        return ("hex32", value, f"{value}.json")
    return None


def parse_result_envelope(raw, parsed_request):
    try:
        data = parse_json_bytes(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ConsumerFailure("invalid_result", "malformed_result_json") from None

    if type(data) is not dict or data.keys() != RESULT_FIELDS:
        raise ConsumerFailure("invalid_result", "invalid_result_schema")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ConsumerFailure("invalid_result", "unsupported_result_version")

    req_id = parsed_request["request"]["id"]
    if data["request_id"] != req_id:
        raise ConsumerFailure("invalid_result", "request_id_mismatch")
    if data["attempt_id"] != f"{req_id}:1":
        raise ConsumerFailure("invalid_result", "attempt_id_mismatch")
    if type(data["outcome"]) is not str or data["outcome"] not in OUTCOMES:
        raise ConsumerFailure("invalid_result", "invalid_outcome")
    if not _valid_limitations(data["limitations"]):
        raise ConsumerFailure("invalid_result", "invalid_limitations")
    if data["outcome"] in ("inconclusive", "failed") and not data["limitations"]:
        raise ConsumerFailure("invalid_result", "missing_limitations")

    refs = data["result_refs"]
    if type(refs) is not list or len(refs) != 1:
        raise ConsumerFailure("invalid_result", "invalid_result_refs")
    parsed_ref = _parse_result_ref(refs[0])
    if parsed_ref is None:
        raise ConsumerFailure("invalid_result", "invalid_result_ref_format")

    return data, parsed_ref


def parse_factory_receipt(raw):
    try:
        data = parse_json_bytes(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ConsumerFailure("invalid_result", "malformed_factory_receipt") from None

    if type(data) is not dict or data.keys() != FACTORY_RECEIPT_FIELDS:
        raise ConsumerFailure("invalid_result", "invalid_factory_receipt")
    if type(data["status"]) is not str or data["status"] != "exported":
        raise ConsumerFailure("invalid_result", "factory_receipt_not_exported")
    if type(data["result_ref"]) is not str or not HEX_32.fullmatch(data["result_ref"]):
        raise ConsumerFailure("invalid_result", "invalid_factory_receipt")
    for field in ("sha256", "approval_sha256"):
        if type(data[field]) is not str or not SHA256_HEX.fullmatch(data[field]):
            raise ConsumerFailure("invalid_result", "invalid_factory_receipt")
    return data


def resolve_and_classify(parsed_request, evidence_dir, result_raw=None, receipt_raw=None):
    """Resolve result_ref to raw east/west/tank readings and recompute classification."""
    if result_raw is None and receipt_raw is None:
        raise ConsumerFailure("invalid_result", "missing_result_and_receipt")

    receipt = parse_factory_receipt(receipt_raw) if receipt_raw is not None else None
    result = None
    parsed_ref = None
    if result_raw is not None:
        result, parsed_ref = parse_result_envelope(result_raw, parsed_request)
        if receipt is not None and result["result_refs"][0] != receipt["result_ref"]:
            raise ConsumerFailure("invalid_result", "receipt_result_ref_mismatch")
    else:
        ref_str = receipt["result_ref"]
        parsed_ref = ("hex32", ref_str, f"{ref_str}.json")

    ref_kind, ref_hex, filename = parsed_ref
    raw_ref_str = result["result_refs"][0] if result is not None else receipt["result_ref"]

    # 32-hex handles are Factory direct-replay references and must be verified with a receipt.
    if ref_kind == "hex32" and receipt is None:
        raise ConsumerFailure("invalid_result", "factory_receipt_required")

    try:
        dir_fd = open_dir_safe(evidence_dir)
    except (OSError, ValueError):
        raise ConsumerFailure("invalid_result", "evidence_dir_unavailable") from None
    try:
        ev_raw = read_regular_from_dir(dir_fd, filename, limit=MAX_JSON_BYTES)
    except (OSError, ValueError):
        raise ConsumerFailure("invalid_result", "evidence_unavailable") from None
    finally:
        os.close(dir_fd)

    ev_sha256 = sha256(ev_raw).hexdigest()
    if ref_kind == "sha256" and ev_sha256 != ref_hex:
        raise ConsumerFailure("invalid_result", "evidence_digest_mismatch")
    if receipt is not None and ev_sha256 != receipt["sha256"]:
        raise ConsumerFailure("invalid_result", "factory_receipt_digest_mismatch")

    try:
        ev = parse_json_bytes(ev_raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ConsumerFailure("invalid_result", "malformed_evidence_json") from None

    if type(ev) is not dict:
        raise ConsumerFailure("invalid_result", "invalid_evidence_schema")
    if not (EVIDENCE_REQUIRED <= ev.keys() <= (EVIDENCE_REQUIRED | EVIDENCE_OPTIONAL)):
        raise ConsumerFailure("invalid_result", "invalid_evidence_schema")
    if type(ev["version"]) is not int or ev["version"] != 1:
        raise ConsumerFailure("invalid_result", "unsupported_evidence_version")

    req = parsed_request["request"]
    plan = parsed_request["plan"]
    expected_attempt = f"{req['id']}:1"

    if ev["request_id"] != req["id"]:
        raise ConsumerFailure("invalid_result", "evidence_request_id_mismatch")
    if ev["request_sha256"] != parsed_request["request_sha256"]:
        raise ConsumerFailure("invalid_result", "evidence_request_digest_mismatch")
    if ev["attempt_id"] != expected_attempt:
        raise ConsumerFailure("invalid_result", "evidence_attempt_id_mismatch")
    if not _valid_limitations(ev["limitations"]):
        raise ConsumerFailure("invalid_result", "invalid_evidence_limitations")

    if ref_kind == "sha256":
        if "result_ref" in ev:
            raise ConsumerFailure("invalid_result", "unexpected_embedded_result_ref")
    else:
        if ev.get("result_ref") != raw_ref_str:
            raise ConsumerFailure("invalid_result", "evidence_result_ref_mismatch")

    if receipt is not None:
        if ev_raw != (canonical(ev) + "\n").encode("ascii"):
            raise ConsumerFailure("invalid_result", "noncanonical_factory_artifact")
        if "scope" not in ev:
            raise ConsumerFailure("invalid_result", "missing_factory_scope")

    if "scope" in ev:
        scope = ev["scope"]
        if type(scope) is not dict or scope.keys() != SCOPE_FIELDS:
            raise ConsumerFailure("invalid_result", "invalid_evidence_scope")
        if scope["human_approved"] is not True or scope["disposable"] is not True:
            raise ConsumerFailure("invalid_result", "invalid_evidence_scope")
        if type(scope["max_attempts"]) is not int or scope["max_attempts"] != req["max_attempts"]:
            raise ConsumerFailure("invalid_result", "invalid_evidence_scope")
        if type(scope["max_cost"]) is not int or not (plan["cost"] <= scope["max_cost"] <= plan["max_cost"]):
            raise ConsumerFailure("invalid_result", "invalid_evidence_scope")
        if not _label(scope["cost_unit"]) or type(scope["expires_at"]) is not int or scope["expires_at"] <= 0:
            raise ConsumerFailure("invalid_result", "invalid_evidence_scope")

    failed = plan["failed"]
    controls = plan["controls"]
    expected_runs = set(failed) | set(controls)

    inputs = ev["inputs"]
    if type(inputs) is not dict or set(inputs.keys()) != expected_runs:
        raise ConsumerFailure("invalid_result", "invalid_inputs")
    expected_replacement = (
        next(iter(plan["replace"].values())) if len(plan["replace"]) == 1 else plan["replace"]
    )
    for c in controls:
        if inputs[c] != "unchanged":
            raise ConsumerFailure("invalid_result", "control_input_modified")
    for f in failed:
        if inputs[f] != expected_replacement:
            raise ConsumerFailure("invalid_result", "replacement_input_mismatch")

    obs = ev["observation"]
    if type(obs) is not dict or not (set(obs.keys()) <= expected_runs):
        raise ConsumerFailure("invalid_result", "invalid_observation")

    normalized_readings = {}
    missing_runs = []
    for run in sorted(expected_runs):
        if run not in obs or obs[run] is None:
            normalized_readings[run] = None
            missing_runs.append(run)
        elif type(obs[run]) is str and obs[run] in ("pass", "fail"):
            normalized_readings[run] = obs[run]
        else:
            raise ConsumerFailure("invalid_result", "invalid_observation")

    claimed = result["outcome"] if result is not None else None
    controls_passed = None
    settled_answer = None
    open_reason = None

    if missing_runs:
        if receipt is not None:
            raise ConsumerFailure("invalid_result", "incomplete_factory_observation")
        # Independently derive the measurement outcome from the readings alone; never let the
        # executor's claimed outcome change the recomputed classification.
        recomputed = "inconclusive"
        classification = "missing_data"
        is_negative = False
        open_reason = "missing_readings"
        if claimed in ("supported", "refuted"):
            raise ConsumerFailure(
                "mismatch",
                "claimed_result_mismatch",
                {"mismatch": {"claimed_outcome": claimed, "recomputed_outcome": "inconclusive"}},
            )
    else:
        controls_passed = all(normalized_readings[c] == "pass" for c in controls)
        if not controls_passed:
            recomputed = "inconclusive"
            classification = "open_observation"
            is_negative = False
            open_reason = "failed_control"
        else:
            mapped = req["outcome_rules"].get(canonical(normalized_readings))
            if mapped == "supported":
                recomputed = "supported"
                classification = "decisive_support"
                is_negative = False
                settled_answer = "yes"
            elif mapped == "refuted":
                recomputed = "refuted"
                classification = "decisive_refutation"
                is_negative = True
                settled_answer = "no"
            else:
                recomputed = "inconclusive"
                classification = "open_observation"
                is_negative = False
                open_reason = "conflicting_observations"

        if claimed is not None and claimed != recomputed:
            raise ConsumerFailure(
                "mismatch",
                "claimed_result_mismatch",
                {"mismatch": {"claimed_outcome": claimed, "recomputed_outcome": recomputed}},
            )

    result_limitations = list(result["limitations"]) if result is not None else None
    evidence_limitations = list(ev["limitations"])
    combined_limitations = []
    for item in (result_limitations or []) + evidence_limitations:
        if item not in combined_limitations:
            combined_limitations.append(item)
    return {
        "request_id": req["id"],
        "request_sha256": parsed_request["request_sha256"],
        "attempt_id": expected_attempt,
        "result_ref": raw_ref_str,
        "evidence_sha256": ev_sha256,
        "factory_artifact": receipt is not None,
        "claimed_outcome": claimed,
        "executor_reported_failure": claimed == "failed",
        "recomputed_outcome": recomputed,
        "classification": classification,
        "is_negative_result": is_negative,
        "open_reason": open_reason,
        "settled_answer": settled_answer,
        "controls_passed": controls_passed,
        "missing_runs": missing_runs,
        "inputs": {k: inputs[k] for k in sorted(inputs)},
        "readings": normalized_readings,
        "limitations": combined_limitations,
        "result_limitations": result_limitations,
        "evidence_limitations": evidence_limitations,
    }


def _read_note_cached(reader, vault, note, notes):
    if note not in notes:
        body = reader.must("read", vault=vault, note=note, verbosity="detailed", max_lines=2000)
        loc = body["loc"]
        require(
            vault in body["vaults"]
            and body["truncated"] is False
            and not record.was_cut(body)
            and (loc["vault"], loc["note"]) == (vault, note)
        )
        notes[note] = body
    return notes[note]


def _verify_live_pins(reader, parsed_request, today):
    """Verify current note checksums, receipt lines, and decision currency in the live vault."""
    vault = parsed_request["vault"]
    notes = {}
    stale_pins = []
    verified_decisions = []
    verified_evidence = []
    observed_supersessions = {}

    for dec in parsed_request["decisions"]:
        body = _read_note_cached(reader, vault, dec["note"], notes)
        live_checksum = body["loc"]["checksum"]
        key = (vault, dec["note"], dec["line_id"])
        obs = next((o for o in body.get("lines", []) if record.key_of(o["loc"]) == key), None)
        superseded = False
        if obs is not None:
            sup_locs = []
            for loc in obs.get("superseded_by", []):
                sup_locs.append(loc)
            for edge in relations(reader, key):
                if edge["to"] == obs["loc"] and edge["name"] == "supersedes":
                    sup_locs.append(edge["from"])
            if sup_locs:
                observed_supersessions[dec["pin"]] = sorted({
                    (loc["vault"], loc["note"], loc.get("line_id"), loc["checksum"])
                    for loc in sup_locs
                })
                # Match priority.Graph.node(): a future valid.to is not effective yet.
                end = obs.get("valid", {}).get("to")
                if not (end and date.fromisoformat(end) > today):
                    superseded = True
        if live_checksum != dec["checksum"] or obs is None or superseded:
            stale_pins.append(dec["pin"])
        else:
            verified_decisions.append({
                "pin": dec["pin"],
                "ref": dec["ref"],
                "note": dec["note"],
                "checksum": live_checksum,
                "verified": True,
            })

    qpin = parsed_request["question_pin"]
    q_body = _read_note_cached(reader, vault, qpin["note"], notes)
    q_live_checksum = q_body["loc"]["checksum"]
    q_key = (vault, qpin["note"], qpin["line_id"])
    q_obs = next((o for o in q_body.get("lines", []) if record.key_of(o["loc"]) == q_key), None)
    if q_live_checksum != qpin["checksum"] or q_obs is None:
        stale_pins.append(qpin["pin"])
    else:
        rows = record.lines_of(q_body["text"])
        line_no = q_obs["loc"]["lines"][0]
        require(1 <= line_no <= len(rows))
        line_text = rows[line_no - 1]
        require(
            q_obs["category"] == "question"
            and q_obs["provenance"] == "stated"
            and record.line_id(line_text) == qpin["line_id"]
            and record.words_of(line_text) == parsed_request["question_line"]
        )
        verified_evidence.append({
            "pin": qpin["pin"],
            "ref": qpin["ref"],
            "note": qpin["note"],
            "kind": "question",
            "checksum": q_live_checksum,
            "verified": True,
        })

    plan = parsed_request["plan"]
    failed_set = set(plan["failed"])
    controls_set = set(plan["controls"])
    seen_runs = {}
    for rpin in parsed_request["receipt_pins"]:
        r_body = _read_note_cached(reader, vault, rpin["note"], notes)
        r_live_checksum = r_body["loc"]["checksum"]
        if r_live_checksum != rpin["checksum"]:
            stale_pins.append(rpin["pin"])
            continue
        rows = record.lines_of(r_body["text"])
        require(1 <= rpin["line_number"] <= len(rows))
        receipt_line = rows[rpin["line_number"] - 1]
        entry = parse_json_bytes(receipt_line.encode("utf-8"))
        require(isinstance(entry, dict) and _label(entry.get("run")) and entry.get("result") in ("pass", "fail"))
        run_name = entry["run"]
        require(run_name not in seen_runs)
        if run_name in failed_set:
            require(entry["result"] == "fail")
        elif run_name in controls_set:
            require(entry["result"] == "pass")
        else:
            raise record.Stop("unexpected receipt run")
        seen_runs[run_name] = entry["result"]
        verified_evidence.append({
            "pin": rpin["pin"],
            "ref": rpin["ref"],
            "kind": "receipt",
            "run": run_name,
            "original_result": entry["result"],
            "checksum": r_live_checksum,
            "verified": True,
        })

    observed_notes = {note: body["loc"]["checksum"] for note, body in notes.items()}
    for sup_list in observed_supersessions.values():
        for sup_vault, sup_note, _sup_lid, sup_checksum in sup_list:
            if sup_vault == vault:
                if sup_note in observed_notes:
                    require(observed_notes[sup_note] == sup_checksum)
                else:
                    observed_notes[sup_note] = sup_checksum

    if stale_pins:
        return {
            "stale": True,
            "stale_pins": sorted(set(stale_pins)),
            "observed_notes": observed_notes,
            "observed_supersessions": observed_supersessions,
        }

    require(set(seen_runs.keys()) == (failed_set | controls_set))
    return {
        "stale": False,
        "decision_refs": verified_decisions,
        "evidence_refs": verified_evidence,
        "observed_notes": observed_notes,
        "observed_supersessions": observed_supersessions,
    }


def _reconcile_note_checksums(vault, note_checksums, locations):
    """Ensure every observed location in one pass agrees on (vault, note) -> checksum."""
    for loc in locations:
        if loc["vault"] == vault:
            note = loc["note"]
            checksum = loc["checksum"]
            if note in note_checksums:
                require(note_checksums[note] == checksum)
            else:
                note_checksums[note] = checksum


def _resolved_premise_citations(paths, checks, locations, question_ref):
    """Cite each other premise that has an answer in force: its effective answer line and note revision."""
    cited = []
    for premise in sorted(paths):
        item = checks[premise]
        if premise == question_ref or item["state"] not in ("yes", "no"):
            continue
        # Graph.question() ends its chain of dated answers at the one in force today.
        require(item["history"])
        answer_ref = item["history"][-1]
        checksum = locations[parse(answer_ref)]["checksum"]
        cited.append({
            "question_ref": premise,
            "question": item["question"],
            "state": item["state"],
            "answer_ref": answer_ref,
            "answer_pin": f"{answer_ref}@{checksum}",
            "checksum": checksum,
        })
    return cited


def _evaluate_disagreement(
    reader, vault, disagreement_packet, policy, parsed_request, decisions, graph_locations, note_checksums
):
    """Verify a disagreement-gaps packet with derive.derive(), reconcile all revisions, and bind it."""
    require(type(disagreement_packet) is dict and type(disagreement_packet.get("case")) is dict)
    require(type(policy) is dict)
    require(disagreement_packet["case"].get("vault") == vault)
    derived, derived_revisions = derive.derive(reader, policy, disagreement_packet)
    question_ref = parsed_request["question_pin"]["ref"]
    pinned_decisions = {d["ref"] for d in parsed_request["decisions"]}

    # Reconcile ALL revisions observed by derive.derive() — both decision graph revisions
    # and observation locations from positions() — against the main graph and all pinned notes.
    for key, loc in derived_revisions.items():
        if key in graph_locations:
            require(graph_locations[key] == loc)
    _reconcile_note_checksums(vault, note_checksums, derived_revisions.values())
    _reconcile_note_checksums(vault, note_checksums, derived["locations"].values())

    matched = [
        item for item in (derived["candidates"] + derived["blocked"])
        if (
            item["question_ref"] == question_ref
            and item["question"] == parsed_request["question_line"]
            and item["effect"]["decision"] in pinned_decisions
            and (item["choice"][2], item["choice"][3])
            == (decisions[item["effect"]["decision"]][1], decisions[item["effect"]["decision"]][2])
        )
    ]
    require(len(matched) >= 1)
    matched_decisions = {item["effect"]["decision"] for item in matched}
    case = derived["case"]
    positions = {
        "scope": case["scope"],
        "participants": list(case["participants"]),
        "claims": case["claims"],
        "matched_decisions": sorted(matched_decisions),
        "matched_measurements": [item["measurement"] for item in matched],
        "verified_sources": {
            src: {"checksum": loc["checksum"], "lines": loc["lines"]}
            for src, loc in sorted(derived["locations"].items())
        },
    }
    return positions, derived_revisions, derived["locations"], matched_decisions


def _live_pass(reader, parsed_request, measurement, choices, limit, disagreement_packet=None, policy=None):
    vault = parsed_request["vault"]
    require(vault in readable_vaults(reader))
    require(1 <= limit <= 64 and 1 <= len(choices) <= 16)

    parsed_choices = []
    seen_choice_refs = set()
    for weight, name, yes, no in choices:
        key = parse(name)
        require(type(weight) is int or (type(weight) is str and weight.isdigit()))
        weight_int = int(weight)
        require(key[0] == vault and name not in seen_choice_refs and 1 <= weight_int <= 100)
        require(yes.strip() == yes and no.strip() == no and yes and no)
        seen_choice_refs.add(name)
        parsed_choices.append((weight_int, name, key, yes, no))

    pinned_decision_refs = [d["ref"] for d in parsed_request["decisions"]]
    for dref in pinned_decision_refs:
        require(dref in seen_choice_refs)

    today = date.today()
    pin_report = _verify_live_pins(reader, parsed_request, today)
    if pin_report["stale"]:
        require(vault in readable_vaults(reader))
        return (
            "stale",
            pin_report["stale_pins"],
            pin_report["observed_notes"],
            pin_report["observed_supersessions"],
        )

    note_checksums = dict(pin_report["observed_notes"])
    graph = priority.Graph(reader, vault, limit)
    graph.today = today
    decisions = {}
    for weight_int, name, key, yes, no in parsed_choices:
        require(graph.read(key)[0]["category"] == "decision")
        decisions[name] = (weight_int, yes, no, graph.walk(key))

    # Reconcile all graph note and location revisions against pinned note revisions.
    _reconcile_note_checksums(vault, note_checksums, [b["loc"] for b in graph.notes.values()])
    _reconcile_note_checksums(vault, note_checksums, graph.locations.values())
    for dec in pin_report["decision_refs"]:
        require(dec["note"] in graph.notes and graph.notes[dec["note"]]["loc"]["checksum"] == dec["checksum"])
    qpin = parsed_request["question_pin"]
    require(qpin["note"] in graph.notes and graph.notes[qpin["note"]]["loc"]["checksum"] == qpin["checksum"])

    question_ref = qpin["ref"]
    require(question_ref in graph.checks)
    for dref in pinned_decision_refs:
        require(question_ref in decisions[dref][3])

    before = priority.rank(graph.checks, decisions)

    live_q = graph.checks[question_ref]
    # Any effective dated answer (undisputed or disputed) makes the pinned question stale;
    # never overwrite or bypass a live effective answer.
    if live_q["state"] in ("yes", "no") or live_q["history"]:
        require(vault in readable_vaults(reader))
        return ("stale", [qpin["pin"]], note_checksums, pin_report["observed_supersessions"], graph.locations)

    live_disputes = list(live_q["disputes"])
    eff_measurement = dict(measurement)
    if live_q["state"] == "disputed":
        if eff_measurement["settled_answer"] is not None:
            eff_measurement["settled_answer"] = None
            eff_measurement["open_reason"] = "live_dispute"
            eff_measurement["classification"] = "open_observation"
            eff_measurement["is_negative_result"] = False

    def rank_with_answer(answer):
        checks_copy = {
            k: dict(v, history=list(v["history"]), disputes=list(v["disputes"]))
            for k, v in graph.checks.items()
        }
        if answer in ("yes", "no"):
            checks_copy[question_ref]["state"] = answer
        return priority.rank(checks_copy, decisions), checks_copy

    settled_answer = eff_measurement["settled_answer"]
    after, after_checks = rank_with_answer(settled_answer)
    hyp_ranks = {
        "yes": rank_with_answer("yes")[0],
        "no": rank_with_answer("no")[0],
    }

    disagreement_positions = None
    derived_revisions = None
    derived_locations = None
    matched_disagreement_decisions = set()
    if disagreement_packet is not None:
        (
            disagreement_positions,
            derived_revisions,
            derived_locations,
            matched_disagreement_decisions,
        ) = _evaluate_disagreement(
            reader, vault, disagreement_packet, policy, parsed_request, decisions, graph.locations, note_checksums
        )

    require(vault in readable_vaults(reader))

    # Build per-pinned-decision recommendations.
    recommendations = []
    for dref in pinned_decision_refs:
        before_possible = before["choices"][dref]["possible"]
        after_possible = after["choices"][dref]["possible"]
        open_other = sorted(
            q for q in after["choices"][dref]["paths"]
            if q != question_ref and after_checks[q]["state"] in ("missing", "disputed")
        )
        blocked_other = open_other if len(after_possible) > 1 else []
        recommended_action = after_possible[0] if len(after_possible) == 1 else None
        recommendations.append({
            "decision": dref,
            "priority": decisions[dref][0],
            "before_possible": before_possible,
            "after_possible": after_possible,
            "recommended_action": recommended_action,
            "changes_proposed_route": after_possible != before_possible,
            "open_other_premises": open_other,
            "blocked_by_other_premises": blocked_other,
            "decision_change_authorized": False,
            "caller_supplied_action_mapping": {
                "all_yes": decisions[dref][1],
                "any_no": decisions[dref][2],
                "verified_by_request": False,
                "verified_by_disagreement_packet": dref in matched_disagreement_decisions,
            },
            "citations": {
                "question_ref": qpin["pin"],
                "decision_ref": next(d["pin"] for d in parsed_request["decisions"] if d["ref"] == dref),
                "evidence_refs": [e["pin"] for e in pin_report["evidence_refs"]],
                "request_id": eff_measurement["request_id"],
                "attempt_id": eff_measurement["attempt_id"],
                "result_ref": eff_measurement["result_ref"],
                "evidence_sha256": eff_measurement["evidence_sha256"],
                # The route also rests on every other answered premise of this decision.
                "resolved_premises": _resolved_premise_citations(
                    after["choices"][dref]["paths"], after_checks, graph.locations, question_ref
                ),
            },
        })

    # Build retained disagreement (both hypotheses + original failed receipts + live disputes).
    hyp_entries = []
    for answer in ("yes", "no"):
        hyp = parsed_request["hypotheses"][answer]
        if settled_answer is None:
            hyp_status = "open"
        elif settled_answer == answer:
            hyp_status = "supported"
        else:
            hyp_status = "contradicted"
        implied_actions = {
            dref: hyp_ranks[answer]["choices"][dref]["possible"]
            for dref in pinned_decision_refs
        }
        hyp_entries.append({
            "answer": answer,
            "cause": hyp["cause"],
            "predict": hyp["predict"],
            "implied_actions": implied_actions,
            "status": hyp_status,
        })

    retained_disagreement = {
        "question_ref": question_ref,
        "question": parsed_request["question_line"],
        "hypotheses": hyp_entries,
        "original_receipts": [
            {"pin": e["pin"], "run": e["run"], "original_result": e["original_result"]}
            for e in pin_report["evidence_refs"]
            if e["kind"] == "receipt"
        ],
        "live_disputes": live_disputes,
    }
    if disagreement_positions is not None:
        retained_disagreement["positions"] = disagreement_positions

    # Separate remaining measurable missing premises from all open non-measurable questions
    # (human-review items such as Safety clearance, preserved regardless of action impact).
    other_missing_premises = []
    outstanding_human_reviews = []
    for item in after["ranked"]:
        if item["ref"] == question_ref:
            continue
        is_measurable = item["question"].startswith("measurable: ")
        entry = {
            "ref": item["ref"],
            "question": item["question"],
            "state": item["state"],
            "disputes": item["disputes"],
            "priority": item["priority"],
            "affected": item["affected"],
            "effects": item["effects"],
        }
        if is_measurable:
            other_missing_premises.append(entry)
        else:
            entry["requires_human_review"] = True
            entry["cleared_by_measurement"] = False
            entry["affects_selected_decision"] = bool(item["affected"] > 0)
            outstanding_human_reviews.append(entry)

    additional_decisions = sorted(set(decisions) - set(pinned_decision_refs))
    affecting_human_reviews = sum(1 for item in outstanding_human_reviews if item["affects_selected_decision"])
    approval_coverage = {
        "status": "selected_choices_checked" if additional_decisions else "measurement_decisions_only",
        "inspected_decisions": sorted(decisions),
        "additional_decisions_inspected": additional_decisions,
        "outstanding_human_review_count": len(outstanding_human_reviews),
        "affecting_human_review_count": affecting_human_reviews,
        "uninspected_external_approvals_possible": True,
        "scope_note": (
            "Inspected selected choices only; uninspected operational or Safety approvals may still apply."
            if additional_decisions
            else "Only the pinned measurement decision(s) were supplied via --choice; separate "
                 "operational or Safety clearance decisions were not inspected."
        ),
    }

    choices_summary = {}
    for dref in sorted(decisions):
        choices_summary[dref] = {
            "priority": decisions[dref][0],
            "before_possible": before["choices"][dref]["possible"],
            "after_possible": after["choices"][dref]["possible"],
            "paths": after["choices"][dref]["paths"],
        }

    overall_status = "settled" if settled_answer in ("yes", "no") else "open"
    report = {
        "coverage": "complete",
        "status": overall_status,
        "measurement": eff_measurement,
        "pins": {
            "decision_refs": [
                {"pin": d["pin"], "ref": d["ref"], "checksum": d["checksum"], "verified": d["verified"]}
                for d in pin_report["decision_refs"]
            ],
            "evidence_refs": [
                {k: v for k, v in e.items() if k != "note"}
                for e in pin_report["evidence_refs"]
            ],
        },
        "recommendations": recommendations,
        "retained_disagreement": retained_disagreement,
        "other_missing_premises": other_missing_premises,
        "outstanding_human_reviews": outstanding_human_reviews,
        "approval_coverage": approval_coverage,
        "choices": choices_summary,
        "authorization": authorization_boundary(),
    }
    return (
        "ok",
        report,
        graph.locations,
        note_checksums,
        pin_report["observed_supersessions"],
        derived_revisions,
        derived_locations,
    )


def consume(
    reader,
    request_raw,
    evidence_dir,
    choices,
    limit=64,
    result_raw=None,
    receipt_raw=None,
    disagreement_packet=None,
    policy=None,
):
    if (disagreement_packet is None) != (policy is None):
        raise ValueError("disagreement_packet and policy must be provided together")
    if disagreement_packet is not None and (type(disagreement_packet) is not dict or type(policy) is not dict):
        raise ValueError("disagreement_packet and policy must be JSON objects")
    parsed_request = parse_request_artifact(request_raw)

    # Check reader vault authorization BEFORE leaking result/pin details across vaults.
    vault = parsed_request["vault"]
    if vault not in readable_vaults(reader):
        raise record.Stop("unavailable")

    measurement = resolve_and_classify(
        parsed_request, evidence_dir, result_raw=result_raw, receipt_raw=receipt_raw
    )

    first = _live_pass(
        reader, parsed_request, measurement, choices, limit,
        disagreement_packet=disagreement_packet, policy=policy,
    )
    second = _live_pass(
        reader, parsed_request, measurement, choices, limit,
        disagreement_packet=disagreement_packet, policy=policy,
    )
    require(first == second)

    if first[0] == "stale":
        raise ConsumerFailure("stale", "stale_pin", {"stale_pins": first[1]})
    return first[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--limit", type=int, default=64)
    parser.add_argument("--request", type=Path, required=True,
                        help="path to the caller's #1308 exported v1 request JSON")
    parser.add_argument("--result", type=Path,
                        help="path to the disposable v1 result JSON")
    parser.add_argument("--evidence-dir", type=Path, required=True,
                        help="local directory containing raw reading artifacts keyed by result_ref")
    parser.add_argument("--factory-receipt", type=Path,
                        help="optional Factory direct-replay export receipt JSON")
    parser.add_argument("--disagreement", type=Path,
                        help="optional disagreement-gaps packet JSON to verify and retain")
    parser.add_argument("--policy", type=Path,
                        help="policy JSON (required with --disagreement)")
    parser.add_argument("--choice", nargs=4, action="append", required=True,
                        metavar=("PRIORITY", "REF", "ALL_YES", "ANY_NO"))
    args = parser.parse_args()

    if args.result is None and args.factory_receipt is None:
        parser.error("requires --result or --factory-receipt")
    if (args.disagreement is None) != (args.policy is None):
        parser.error("--disagreement and --policy must be provided together")

    try:
        request_raw = read_safe_file(args.request, limit=MAX_JSON_BYTES)
        result_raw = read_safe_file(args.result, limit=MAX_JSON_BYTES) if args.result else None
        receipt_raw = (
            read_safe_file(args.factory_receipt, limit=MAX_JSON_BYTES)
            if args.factory_receipt
            else None
        )
        disagreement_packet = None
        policy = None
        if args.disagreement is not None:
            disagreement_packet = parse_json_bytes(
                read_safe_file(args.disagreement, limit=MAX_JSON_BYTES)
            )
            if type(disagreement_packet) is not dict:
                raise ValueError("disagreement packet must be a JSON object")
            policy = parse_json_bytes(
                read_safe_file(args.policy, limit=MAX_JSON_BYTES)
            )
            if type(policy) is not dict:
                raise ValueError("policy must be a JSON object")
    except (evaluate.Hold, OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        print(json.dumps({
            "coverage": "incomplete",
            "status": "invalid_result",
            "reason": "unreadable_input",
            "recommendations": None,
            "authorization": authorization_boundary(),
        }, sort_keys=True, indent=2))
        return 1

    try:
        reader = priority.Reader(args)
        report = consume(
            reader,
            request_raw,
            args.evidence_dir,
            args.choice,
            limit=args.limit,
            result_raw=result_raw,
            receipt_raw=receipt_raw,
            disagreement_packet=disagreement_packet,
            policy=policy,
        )
    except ConsumerFailure as err:
        body = {
            "coverage": "incomplete",
            "status": err.status,
            "reason": err.reason,
            "recommendations": None,
            "authorization": authorization_boundary(),
        }
        body.update(err.extra)
        print(json.dumps(body, sort_keys=True, indent=2))
        return 1
    except (record.Stop, evaluate.Hold, OSError, subprocess.SubprocessError, ValueError, LookupError,
            TypeError, AttributeError, RecursionError):
        print(json.dumps({
            "coverage": "incomplete",
            "status": "incomplete",
            "reason": "unavailable",
            "recommendations": None,
            "authorization": authorization_boundary(),
        }, sort_keys=True, indent=2))
        return 1

    print(json.dumps(report, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
