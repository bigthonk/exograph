"""Strict JSON parsing and schema validation for the v1 investigation exchange.

Reads local JSON files strictly without executing any test or command named in input.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any

MAX_ENVELOPE_BYTES = 64 * 1024
MAX_RECEIPT_BYTES = 1024 * 1024
MAX_ATTEMPTS = 100
# Shared v1 schema imposes no artificial reference-array count cap beyond MAX_ENVELOPE_BYTES,
# matching Exograph #915. Factory #110's stricter 32-entry cap is enforced in the Factory adapter.
FACTORY_MAX_REFS = 32
MAX_TEXT_LEN = 1000
MAX_REF_LEN = 256

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
# Attempt IDs have canonical form `<request_id>:<1..100>`, up to 100 + 1 + 3 = 104 chars.
ATTEMPT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,103}")
SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
SHA256_REF_RE = re.compile(r"sha256:([0-9a-f]{64})")
EXOGRAPH_REF_RE = re.compile(r"[0-9a-f]{32}")
ATTEMPT_NUM_RE = re.compile(r"[1-9][0-9]*")

RULE_OUTCOMES = ("supported", "refuted", "inconclusive")
RESULT_OUTCOMES = ("supported", "refuted", "inconclusive", "failed")
EXECUTIONS = ("completed", "timeout", "error", "interrupted", "not_started")

# Known observation vocabularies for documented v1 tests.
# This table is static data; no test is ever executed from it.
KNOWN_TEST_OBSERVATIONS: dict[str, tuple[str, ...]] = {
    "retry_after_ack_loss": ("duplicate_save", "single_save"),
}

REQUEST_FIELDS = frozenset({
    "version",
    "id",
    "question",
    "decision_refs",
    "evidence_refs",
    "hypotheses",
    "test_id",
    "outcome_rules",
    "max_attempts",
})

RESULT_FIELDS = frozenset({
    "version",
    "request_id",
    "attempt_id",
    "outcome",
    "result_refs",
    "limitations",
})


def canonical_json(value: Any) -> str:
    """Deterministic ASCII JSON representation."""
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_canonical(value: Any) -> str:
    return sha256_bytes(canonical_json(value).encode("ascii"))


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object key")
        obj[key] = val
    return obj


def _reject_constant(literal: str) -> Any:
    raise ValueError(f"non-standard JSON constant {literal!r}")


def parse_json_bytes(raw: bytes) -> Any:
    """Parse UTF-8 JSON strictly, rejecting duplicate keys and NaN/Infinity."""
    try:
        text = raw.decode("utf-8")
        return json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"invalid JSON: {exc}") from None


def _open_dir_nofollow(path_or_part: str | Path, dir_fd: int | None = None) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    if dir_fd is None:
        return os.open(path_or_part, flags)
    return os.open(path_or_part, flags, dir_fd=dir_fd)


def _open_file_nofollow_nonblock(name: str, dir_fd: int) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    return os.open(name, flags, dir_fd=dir_fd)


def _resolve_walk_start(path: Path) -> tuple[int, tuple[str, ...]]:
    """Open the starting directory safely and return (dir_fd, remaining_parts).

    Never consults TMPDIR. On macOS only, maps the fixed system root aliases
    /tmp -> /private/tmp and /var -> /private/var while still checking every
    subsequent component with O_NOFOLLOW.
    """
    if path.is_absolute():
        parts = path.parts[1:]
        if sys.platform == "darwin" and parts and parts[0] in ("tmp", "var"):
            return _open_dir_nofollow(Path("/private") / parts[0]), parts[1:]
        return _open_dir_nofollow(path.anchor or os.sep), parts
    return _open_dir_nofollow("."), path.parts


def _open_dir_safe(directory: Path) -> int:
    """Open a directory descriptor-by-descriptor without following any symlink component."""
    directory = Path(directory)
    label = directory.name or "directory"
    try:
        cur_fd, parts = _resolve_walk_start(directory)
    except OSError:
        raise ValueError(f"cannot open directory safely: {label}") from None
    if any(p in ("", ".", "..") for p in parts):
        os.close(cur_fd)
        raise ValueError(f"invalid directory path: {label}")
    try:
        for part in parts:
            try:
                next_fd = _open_dir_nofollow(part, dir_fd=cur_fd)
            except OSError:
                raise ValueError(f"refusing symlink or inaccessible directory: {label}") from None
            os.close(cur_fd)
            cur_fd = next_fd
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd


def _walk_and_open_regular(path: Path, base_dir: Path | None) -> int:
    """Traverse components descriptor-by-descriptor without following symlinks or blocking on FIFOs."""
    path = Path(path)
    label = path.name or "path"

    if base_dir is not None:
        base_path = Path(base_dir)
        try:
            rel = path.relative_to(base_path)
        except ValueError:
            raise ValueError(f"path escapes boundary: {label}") from None
        parts = rel.parts
        if not parts or any(p in ("", ".", "..") for p in parts):
            raise ValueError(f"invalid relative path: {label}")
        cur_fd = _open_dir_safe(base_path)
    else:
        try:
            cur_fd, parts = _resolve_walk_start(path)
        except OSError:
            raise ValueError(f"cannot open path safely: {label}") from None
        if not parts or any(p in ("", ".", "..") for p in parts):
            os.close(cur_fd)
            raise ValueError(f"invalid path: {label}")

    try:
        for part in parts[:-1]:
            try:
                next_fd = _open_dir_nofollow(part, dir_fd=cur_fd)
            except OSError:
                raise ValueError(f"refusing symlink or inaccessible parent for: {label}") from None
            os.close(cur_fd)
            cur_fd = next_fd

        try:
            fd = _open_file_nofollow_nonblock(parts[-1], dir_fd=cur_fd)
        except OSError:
            raise ValueError(f"cannot open file safely (missing or symlink): {label}") from None
    finally:
        os.close(cur_fd)

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise ValueError(f"not a regular file: {label}")
    except OSError:
        os.close(fd)
        raise ValueError(f"cannot stat file: {label}") from None

    return fd


def read_safe_file(
    path: Path,
    limit: int = MAX_ENVELOPE_BYTES,
    base_dir: Path | None = None,
) -> bytes:
    """Read a regular local file within size and directory bounds, refusing symlinks and FIFOs."""
    path = Path(path)
    fd = _walk_and_open_regular(path, base_dir=base_dir)
    try:
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(limit + 1)
    except OSError:
        raise ValueError(f"cannot read file: {path.name}") from None
    finally:
        if fd >= 0:
            os.close(fd)

    if len(data) > limit:
        raise ValueError(f"file exceeds {limit} byte limit: {path.name}")
    return data


def load_json_file(
    path: Path,
    limit: int = MAX_ENVELOPE_BYTES,
    base_dir: Path | None = None,
) -> tuple[Any, bytes]:
    """Read and strictly parse one local JSON file, returning (parsed, raw_bytes)."""
    raw = read_safe_file(path, limit=limit, base_dir=base_dir)
    return parse_json_bytes(raw), raw


def is_id(value: Any) -> bool:
    return type(value) is str and ID_RE.fullmatch(value) is not None


def is_attempt_id(value: Any) -> bool:
    return type(value) is str and ATTEMPT_ID_RE.fullmatch(value) is not None


def is_sha256_hex(value: Any) -> bool:
    return type(value) is str and SHA256_HEX_RE.fullmatch(value) is not None


def is_exograph_ref(value: Any) -> bool:
    return type(value) is str and EXOGRAPH_REF_RE.fullmatch(value) is not None


def extract_sha256_ref(value: Any) -> str | None:
    if type(value) is not str:
        return None
    match = SHA256_REF_RE.fullmatch(value)
    return match.group(1) if match else None


def is_text(value: Any, max_len: int = MAX_TEXT_LEN) -> bool:
    return (
        type(value) is str
        and bool(value.strip())
        and len(value) <= max_len
        and "\x00" not in value
    )


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def is_opaque_id(value: Any, max_len: int | None = None, *, allow_nul: bool = False) -> bool:
    """Opaque decision/evidence identifier: non-empty string, never opened as a path."""
    if type(value) is not str or not value.strip() or (not allow_nul and "\x00" in value):
        return False
    if max_len is not None and len(value) > max_len:
        return False
    return True


def is_opaque_ref(value: Any, max_len: int = MAX_REF_LEN) -> bool:
    """Path-safe opaque reference (for scopes and handles): no control chars or path traversal."""
    if type(value) is not str or not value or len(value) > max_len:
        return False
    if value != value.strip() or _has_control_chars(value):
        return False
    if "\\" in value or value.startswith("/"):
        return False
    segments = value.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        return False
    return True


def is_result_ref(value: Any, max_len: int = MAX_REF_LEN) -> bool:
    """Opaque result receipt handle: no path separators; reserved sha256: prefix must carry 64 hex."""
    if not (is_opaque_ref(value, max_len=max_len) and "/" not in value):
        return False
    if value.startswith("sha256:"):
        return extract_sha256_ref(value) is not None
    return True


def parse_attempt_number(request_id: str, attempt_id: Any) -> int | None:
    """Parse canonical `<request_id>:<positive_int>` without splitting on colons inside request_id."""
    if type(attempt_id) is not str or type(request_id) is not str:
        return None
    prefix = f"{request_id}:"
    if not attempt_id.startswith(prefix):
        return None
    suffix = attempt_id[len(prefix):]
    if ATTEMPT_NUM_RE.fullmatch(suffix) is None:
        return None
    return int(suffix)


def _finding(code: str, field: str, message: str) -> dict[str, str]:
    return {"code": code, "field": field, "message": message}


def validate_request(
    value: Any,
    *,
    max_refs: int | None = None,
    max_ref_len: int | None = None,
    exograph_ledger: bool = False,
) -> list[dict[str, str]]:
    """Validate a documented JSON v1 investigation request.

    decision_refs and evidence_refs are treated strictly as opaque strings and are
    never opened as filesystem paths. Factory's stricter 32-item / 256-char limits
    are enforced via max_refs and max_ref_len in the Factory parser.
    Set exograph_ledger only for #915 local records. It permits escaped NULs
    in evidence_refs, matching the producer's nonblank record ID check.
    """
    findings: list[dict[str, str]] = []
    if type(value) is not dict:
        return [_finding("invalid_request", "$", "Request must be a JSON object.")]

    keys = set(value)
    missing = sorted(REQUEST_FIELDS - keys)
    extra = sorted(keys - REQUEST_FIELDS)
    if missing:
        findings.append(_finding("invalid_request", "$", f"Missing required request fields: {', '.join(missing)}."))
    if extra:
        findings.append(_finding("invalid_request", "$", "Request contains unknown fields."))

    if "version" in value and not (type(value["version"]) is int and value["version"] == 1):
        findings.append(_finding("invalid_request", "version", "Request version must be integer 1."))

    if "id" in value and not is_id(value["id"]):
        findings.append(_finding("invalid_request", "id", "Request id must match opaque identifier syntax."))

    if "question" in value and not is_text(value["question"]):
        findings.append(_finding("invalid_request", "question", "Request question must be a non-empty string."))

    for field in ("decision_refs", "evidence_refs"):
        if field not in value:
            continue
        refs = value[field]
        if type(refs) is not list or (max_refs is not None and len(refs) > max_refs):
            limit_msg = f" of at most {max_refs} strings" if max_refs is not None else " of strings"
            findings.append(_finding("invalid_request", field, f"{field} must be an array{limit_msg}."))
            continue
        seen: set[str] = set()
        for item in refs:
            # #915 assess() treats record IDs as opaque JSON strings, even
            # with an escaped NUL. This never applies to path or result handles.
            allow_nul = exograph_ledger and field == "evidence_refs"
            if not is_opaque_id(item, max_len=max_ref_len, allow_nul=allow_nul):
                findings.append(_finding("invalid_request", field, f"{field} contains an invalid opaque reference."))
                break
            if item in seen:
                findings.append(_finding("invalid_request", field, f"{field} contains duplicate references."))
                break
            seen.add(item)

    if "hypotheses" in value:
        hyps = value["hypotheses"]
        if type(hyps) is not list or len(hyps) < 1 or (max_refs is not None and len(hyps) > max_refs):
            findings.append(_finding("invalid_request", "hypotheses", "hypotheses must be a non-empty array of strings."))
        else:
            seen_hyps: set[str] = set()
            for hyp in hyps:
                if not is_text(hyp):
                    findings.append(_finding("invalid_request", "hypotheses", "Each hypothesis must be a non-empty string."))
                    break
                norm = hyp.strip()
                if norm in seen_hyps:
                    findings.append(_finding("invalid_request", "hypotheses", "hypotheses contains duplicate entries."))
                    break
                seen_hyps.add(norm)

    test_id = value.get("test_id")
    if "test_id" in value and not is_id(test_id):
        findings.append(_finding("invalid_request", "test_id", "test_id must be a safe opaque identifier."))

    if "outcome_rules" in value:
        rules = value["outcome_rules"]
        if type(rules) is not dict or len(rules) < 1 or (max_refs is not None and len(rules) > max_refs):
            findings.append(_finding("invalid_request", "outcome_rules", "outcome_rules must be a non-empty object."))
        else:
            known_obs = KNOWN_TEST_OBSERVATIONS.get(test_id) if is_id(test_id) else None
            for obs_key, mapped in rules.items():
                if not is_id(obs_key):
                    findings.append(_finding("invalid_request", "outcome_rules", "outcome_rules contains an invalid observation key."))
                    break
                if type(mapped) is not str or mapped not in RULE_OUTCOMES:
                    findings.append(
                        _finding(
                            "invalid_outcome_rule",
                            f"outcome_rules.{obs_key}",
                            f"outcome_rules values must be one of {', '.join(RULE_OUTCOMES)}.",
                        )
                    )
                elif known_obs is not None and obs_key not in known_obs:
                    findings.append(
                        _finding(
                            "unknown_rule_observation",
                            f"outcome_rules.{obs_key}",
                            f"Observation {obs_key!r} is not produced by documented test {test_id!r}.",
                        )
                    )

    if "max_attempts" in value:
        ma = value["max_attempts"]
        if not (type(ma) is int and 1 <= ma <= MAX_ATTEMPTS):
            findings.append(
                _finding("invalid_request", "max_attempts", f"max_attempts must be an integer between 1 and {MAX_ATTEMPTS}.")
            )

    return findings


def validate_result(value: Any, *, max_refs: int | None = None) -> list[dict[str, str]]:
    """Validate a documented JSON v1 investigation result envelope."""
    findings: list[dict[str, str]] = []
    if type(value) is not dict:
        return [_finding("invalid_result", "$", "Result must be a JSON object.")]

    keys = set(value)
    missing = sorted(RESULT_FIELDS - keys)
    extra = sorted(keys - RESULT_FIELDS)
    if missing:
        findings.append(_finding("invalid_result", "$", f"Missing required result fields: {', '.join(missing)}."))
    if extra:
        findings.append(_finding("invalid_result", "$", "Result contains unknown fields."))

    if "version" in value and not (type(value["version"]) is int and value["version"] == 1):
        findings.append(_finding("invalid_result", "version", "Result version must be integer 1."))

    if "request_id" in value and not is_id(value["request_id"]):
        findings.append(_finding("invalid_result", "request_id", "Result request_id must match opaque identifier syntax."))

    if "attempt_id" in value and not is_attempt_id(value["attempt_id"]):
        findings.append(_finding("invalid_result", "attempt_id", "Result attempt_id must match opaque identifier syntax."))

    if "outcome" in value:
        outcome = value["outcome"]
        if type(outcome) is not str or outcome not in RESULT_OUTCOMES:
            findings.append(
                _finding("invalid_result", "outcome", f"Result outcome must be one of {', '.join(RESULT_OUTCOMES)}.")
            )

    if "result_refs" in value:
        refs = value["result_refs"]
        if type(refs) is not list:
            findings.append(_finding("invalid_result", "result_refs", "result_refs must be an array of opaque receipt handles."))
        elif len(refs) == 0:
            findings.append(_finding("missing_receipt", "result_refs", "Result has no supporting receipt reference."))
        elif max_refs is not None and len(refs) > max_refs:
            findings.append(_finding("invalid_result", "result_refs", f"result_refs exceeds limit of {max_refs}."))
        else:
            seen: set[str] = set()
            for ref in refs:
                if not is_result_ref(ref):
                    findings.append(
                        _finding(
                            "invalid_result",
                            "result_refs",
                            "result_refs contains an invalid, malformed sha256:, or path-like reference.",
                        )
                    )
                    break
                if ref in seen:
                    findings.append(_finding("invalid_result", "result_refs", "result_refs contains duplicate references."))
                    break
                seen.add(ref)

    if "limitations" in value:
        lims = value["limitations"]
        if (
            type(lims) is not list
            or (max_refs is not None and len(lims) > max_refs)
            or not all(is_text(item) for item in lims)
        ):
            findings.append(_finding("invalid_result", "limitations", "limitations must be an array of non-empty strings."))

    return findings
