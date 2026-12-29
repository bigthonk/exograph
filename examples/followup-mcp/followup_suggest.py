"""Read-only follow-up suggestion engine consuming the #1253 Kestrel evaluator."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys
import time

GATE_DIR = Path(__file__).resolve().parents[2] / "eval" / "reasoning_gate"
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import control  # noqa: E402
import followup_control  # noqa: E402

DEFAULT_CHOICE = "Which Kestrel plan may sail on 2026-04-03?"
MAX_CHOICE_BYTES = 512
MAX_QUERY_BYTES = 256
MAX_EVIDENCE = 32
MAX_SEARCH_HITS = 32
MAX_SOURCES_PER_LINE = 8
MAX_LINE_NUMBER = 100_000
MAX_NOTE_PATH_BYTES = 256
TIMEOUT_SECONDS = 15.0

READ_ONLY_TOOLS = frozenset({"status", "search", "read"})
PROVENANCES = frozenset({"stated", "inferred", "hunch"})
RESERVED_PLAN_NAMES = frozenset({"neither", "abstain", "unsettled"})
ARG_KEYS = frozenset({"choice", "query", "evidence", "vault"})
REF_KEYS = frozenset({"vault", "note", "lines", "line_id", "checksum"})

VAULT_RE = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
OBS_MARKER_RE = re.compile(r"^\s*-\s*\[([a-z][a-z0-9_-]*)\]\s")
SRC_RE = re.compile(r"src:\[\[([^\[\]\r\n]+)\]\]")

RULE_RE = re.compile(
    r"^- \[rule\] Kestrel requires a standing Dispatch endorsement for the plan "
    r"AND a Safety pass for its berth\."
)
PLAN_RE = re.compile(
    r"^- \[plan\] Kestrel ([A-Za-z][A-Za-z0-9_-]*) proposes ([A-Za-z][A-Za-z0-9_-]*) berth\."
)
ENDORSE_RE = re.compile(
    r"^- \[endorsed\] Kestrel Dispatch endorses ([A-Za-z][A-Za-z0-9_-]*)\."
)
WITHDRAW_RE = re.compile(
    r"^- \[supersedes\] Kestrel Dispatch withdraws its endorsement of ([A-Za-z][A-Za-z0-9_-]*)\."
)
INSPECT_RE = re.compile(
    r"^- \[inspection\] Kestrel Safety ([A-Za-z][A-Za-z0-9_-]*): (pass|fail)\."
)

BOUNDARIES = {
    "read_only": True,
    "answers_decision": False,
    "writes_memory": False,
    "assigns_experiment": False,
    "language_model_used": False,
}
GUIDANCE = (
    "This is a read-only follow-up suggestion, not a decision answer, write, or "
    "experiment assignment. Missing data leaves a prerequisite unresolved and is "
    "distinct from a recorded negative result (withdrawal or failed inspection). "
    "Verify any new record with search and read before deciding."
)


class BackendError(RuntimeError):
    """Raised when Exograph returns an incomplete, cut, inconsistent, or failed response."""


class AmbiguousAlternativesError(RuntimeError):
    """Raised when multiple alternatives could simultaneously satisfy all prerequisites."""


@dataclass(frozen=True)
class VerifiedLine:
    loc: dict
    text: str
    category: str
    vault: str
    note: str
    line: int
    superseded_by: tuple
    supersedes_targets: frozenset


def _parse_backend_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise BackendError("duplicate JSON field")
    if obj.get("cut"):
        raise BackendError("cut response")
    return obj


def _reject_constant(value):
    raise BackendError(f"invalid JSON constant: {value}")


def _valid_text(value, max_bytes):
    if not isinstance(value, str):
        return False
    if not value.strip() or any(ch in value for ch in ("\0", "\r", "\n")):
        return False
    try:
        return len(value.encode("utf-8")) <= max_bytes
    except UnicodeEncodeError:
        return False


def _valid_note_path(path):
    if not _valid_text(path, MAX_NOTE_PATH_BYTES):
        return False
    if not path.endswith(".md") or "\\" in path or path.startswith("/"):
        return False
    parts = path.split("/")
    if any(not part or part in (".", "..") for part in parts):
        return False
    return all(not part.startswith(".") for part in parts[:-1])


def _valid_ref(ref):
    if not isinstance(ref, dict):
        return False
    if not {"vault", "note", "lines"} <= ref.keys() <= REF_KEYS:
        return False
    vault = ref["vault"]
    note = ref["note"]
    lines = ref["lines"]
    if not isinstance(vault, str) or not VAULT_RE.fullmatch(vault):
        return False
    if not _valid_note_path(note):
        return False
    if (not isinstance(lines, list) or len(lines) != 2
            or type(lines[0]) is not int or type(lines[1]) is not int
            or not (1 <= lines[0] == lines[1] <= MAX_LINE_NUMBER)):
        return False
    if "line_id" in ref and (not isinstance(ref["line_id"], str)
                            or not LINE_ID_RE.fullmatch(ref["line_id"])):
        return False
    if "checksum" in ref and (not isinstance(ref["checksum"], str)
                              or not CHECKSUM_RE.fullmatch(ref["checksum"])):
        return False
    return True


def validate_args(args):
    """Validate tool arguments strictly; return True if valid, False otherwise."""
    if not isinstance(args, dict) or args.keys() - ARG_KEYS:
        return False
    has_query = "query" in args
    has_evidence = "evidence" in args
    if has_query == has_evidence:
        return False
    if "choice" in args and not _valid_text(args["choice"], MAX_CHOICE_BYTES):
        return False
    if "vault" in args:
        if not has_query:
            return False
        if not isinstance(args["vault"], str) or not VAULT_RE.fullmatch(args["vault"]):
            return False
    if has_query:
        return _valid_text(args["query"], MAX_QUERY_BYTES)
    evidence = args["evidence"]
    if not isinstance(evidence, list) or not (1 <= len(evidence) <= MAX_EVIDENCE):
        return False
    seen = {}
    for item in evidence:
        if not _valid_ref(item):
            return False
        key = (item["vault"], item["note"], item["lines"][0])
        prior = seen.get(key)
        if prior is not None and prior != item:
            return False
        seen[key] = item
    return True


def _is_confirmed_unavailable_error(returncode, stdout_bytes):
    """Return True only when Exograph explicitly reports a missing/inaccessible note or line."""
    if returncode != 1 or not stdout_bytes:
        return False
    try:
        body = json.loads(
            stdout_bytes.decode("utf-8"),
            object_pairs_hook=_parse_backend_object,
            parse_constant=_reject_constant,
        )
    except (ValueError, UnicodeDecodeError, BackendError):
        return False
    if not isinstance(body, dict):
        return False
    err = body.get("error")
    if not isinstance(err, dict):
        return False
    code = err.get("code")
    if code == "not_found":
        return True
    return code == "invalid_argument" and err.get("field") == "lines"


def _call_exograph(command, tool, tool_args, deadline, *, allow_not_found=False):
    if tool not in READ_ONLY_TOOLS:
        raise ValueError(f"disallowed tool: {tool}")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BackendError("timeout")
    try:
        proc = subprocess.run(
            [*command, tool, json.dumps(tool_args)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=remaining,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackendError("backend invocation failed") from exc
    if proc.returncode != 0:
        if allow_not_found and _is_confirmed_unavailable_error(proc.returncode, proc.stdout):
            return False, None
        raise BackendError(f"backend returned exit code {proc.returncode}")
    try:
        body = json.loads(
            proc.stdout.decode("utf-8"),
            object_pairs_hook=_parse_backend_object,
            parse_constant=_reject_constant,
        )
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise BackendError("invalid backend JSON") from exc
    if not isinstance(body, dict):
        raise BackendError("expected object from backend")
    return True, body


def _record_note_checksum(note_checksums, vault, note, checksum):
    key = (vault, note)
    prior = note_checksums.get(key)
    if prior is not None and prior != checksum:
        raise BackendError("note checksum changed during call")
    note_checksums[key] = checksum


def _expected_chain_from_who(who):
    """Derive the expected ordered Exograph status.server.chain from --as/--for flags."""
    actor = None
    parents = []
    idx = 0
    while idx < len(who):
        flag = who[idx]
        if idx + 1 >= len(who):
            raise BackendError("malformed caller flags")
        value = who[idx + 1]
        if flag == "--as":
            actor = value
        elif flag == "--for":
            for part in value.split(">"):
                cleaned = part.strip()
                if not cleaned:
                    raise BackendError("empty caller in --for chain")
                parents.append(cleaned)
        else:
            raise BackendError("unsupported caller flag")
        idx += 2
    if not actor:
        raise BackendError("missing --as caller")
    return tuple([*parents, actor])


def _check_status(command, expected_chain, deadline):
    ok, body = _call_exograph(command, "status", {}, deadline)
    if not ok:
        raise BackendError("status failed")
    server = body.get("server")
    vault_info = body.get("vault")
    if not isinstance(server, dict) or not isinstance(vault_info, dict):
        raise BackendError("malformed status")
    if server.get("identity_trust") != "local":
        raise BackendError("unexpected identity trust")
    chain = server.get("chain")
    if not isinstance(chain, list) or not chain or not all(isinstance(c, str) and c for c in chain):
        raise BackendError("malformed chain")
    if tuple(chain) != expected_chain:
        raise BackendError("reported caller chain does not match configured identity")
    vaults = server.get("vaults")
    if not isinstance(vaults, list) or not all(isinstance(v, str) and VAULT_RE.fullmatch(v) for v in vaults):
        raise BackendError("malformed vaults")
    if vault_info.get("defects", 0) != 0:
        raise BackendError("vault defects")
    skipped = vault_info.get("skipped", {})
    if isinstance(skipped, dict):
        if any(bool(v) for v in skipped.values()):
            raise BackendError("skipped files")
    elif skipped:
        raise BackendError("skipped files")
    notes_count = vault_info.get("notes")
    lines_count = vault_info.get("lines")
    if type(notes_count) is not int or type(lines_count) is not int or notes_count < 0 or lines_count < 0:
        raise BackendError("malformed vault counts")
    return tuple(chain), frozenset(vaults), notes_count, lines_count


def _sources_accessible(command, vault, obs, line_text, note_checksums, deadline):
    sources = obs.get("sources")
    if not isinstance(sources, list):
        raise BackendError("malformed observation sources")
    declared_targets = SRC_RE.findall(line_text)
    if declared_targets and len(sources) < len(declared_targets):
        raise BackendError("missing structured source metadata for declared src citation")
    parsed_targets = set()
    unresolved_found = False
    for src in sources:
        if not isinstance(src, dict):
            raise BackendError("malformed source entry")
        resolved = src.get("resolved")
        if type(resolved) is not bool:
            raise BackendError("missing or non-boolean source resolved flag")
        target = src.get("target")
        if not isinstance(target, str) or not target.strip() or "\0" in target:
            raise BackendError("malformed source target")
        parsed_targets.add(target)
        if not resolved:
            unresolved_found = True
    if any(target not in parsed_targets for target in declared_targets):
        raise BackendError("declared src target missing from structured source metadata")
    if len(sources) > MAX_SOURCES_PER_LINE or unresolved_found:
        return False
    for src in sources:
        target = src["target"]
        ok, body = _call_exograph(
            command,
            "read",
            {"vault": vault, "note": target, "lines": [1, 1], "verbosity": "detailed"},
            deadline,
            allow_not_found=True,
        )
        if not ok:
            return False
        loc = body.get("loc")
        if (body.get("truncated") is not False or "next" in body
                or body.get("vaults") != [vault] or not isinstance(loc, dict)
                or loc.get("vault") != vault
                or not isinstance(loc.get("note"), str)
                or not isinstance(loc.get("checksum"), str)
                or not CHECKSUM_RE.fullmatch(loc["checksum"])):
            raise BackendError("malformed source read")
        if not loc["note"].startswith("sources/"):
            return False
        _record_note_checksum(note_checksums, vault, loc["note"], loc["checksum"])
    return True


def _extract_superseded_by(obs):
    sup_by = obs.get("superseded_by", [])
    if not isinstance(sup_by, list):
        raise BackendError("malformed superseded_by")
    entries = []
    for target in sup_by:
        if (not isinstance(target, dict)
                or not isinstance(target.get("vault"), str)
                or not VAULT_RE.fullmatch(target["vault"])
                or not _valid_note_path(target.get("note"))
                or not isinstance(target.get("lines"), list)
                or len(target["lines"]) != 2
                or type(target["lines"][0]) is not int
                or type(target["lines"][1]) is not int
                or target["lines"][0] != target["lines"][1]
                or target["lines"][0] < 1
                or not isinstance(target.get("line_id"), str)
                or not LINE_ID_RE.fullmatch(target["line_id"])
                or not isinstance(target.get("checksum"), str)
                or not CHECKSUM_RE.fullmatch(target["checksum"])):
            raise BackendError("malformed superseded_by entry")
        entries.append((
            target["vault"],
            target["note"],
            target["lines"][0],
            target["line_id"],
            target["checksum"],
        ))
    return tuple(entries)


def _extract_supersedes_targets(obs):
    pointers = obs.get("pointers", [])
    if not isinstance(pointers, list):
        raise BackendError("malformed pointers")
    targets = set()
    for ptr in pointers:
        if not isinstance(ptr, dict):
            raise BackendError("malformed pointer entry")
        if (ptr.get("type") == "supersedes"
                and ptr.get("resolved") is True
                and isinstance(ptr.get("line_id"), str)
                and LINE_ID_RE.fullmatch(ptr["line_id"])):
            targets.add(ptr["line_id"])
    return frozenset(targets)


def _read_verified_ref(command, ref, readable_vaults, note_checksums, deadline):
    ok, body = _call_exograph(
        command,
        "read",
        {
            "vault": ref["vault"],
            "note": ref["note"],
            "lines": ref["lines"],
            "verbosity": "detailed",
        },
        deadline,
        allow_not_found=True,
    )
    if not ok:
        return "unavailable", None

    # A read that succeeds for a vault outside the verified status vault set
    # indicates transient/inconsistent access and must fail closed.
    if ref["vault"] not in readable_vaults:
        raise BackendError("read succeeded outside verified readable vaults")

    loc = body.get("loc")
    lines = body.get("lines")
    text = body.get("text")
    if (body.get("truncated") is not False or "next" in body
            or body.get("vaults") != [ref["vault"]]
            or not isinstance(loc, dict)
            or loc.get("vault") != ref["vault"]
            or loc.get("note") != ref["note"]
            or loc.get("lines") != ref["lines"]
            or not isinstance(loc.get("checksum"), str)
            or not CHECKSUM_RE.fullmatch(loc["checksum"])
            or not isinstance(lines, list)
            or not isinstance(text, str)):
        raise BackendError("malformed or truncated read response")

    _record_note_checksum(note_checksums, ref["vault"], ref["note"], loc["checksum"])

    line_text = text.rstrip("\r\n")
    if "\n" in line_text or "\r" in line_text:
        raise BackendError("multi-line text in single-line read")

    if not lines:
        if line_text.lstrip().startswith("- ["):
            raise BackendError("observation line missing structured metadata")
        if "checksum" in ref and loc["checksum"] != ref["checksum"]:
            return "stale", None
        if "line_id" in ref:
            return "stale", None
        return "ignored", None
    if len(lines) != 1:
        raise BackendError("unexpected line count in single-line read")

    obs = lines[0]
    obs_loc = obs.get("loc") if isinstance(obs, dict) else None
    category = obs.get("category") if isinstance(obs, dict) else None
    provenance = obs.get("provenance") if isinstance(obs, dict) else None
    text_marker = OBS_MARKER_RE.match(line_text)
    if (not isinstance(obs_loc, dict)
            or obs_loc.get("vault") != ref["vault"]
            or obs_loc.get("note") != ref["note"]
            or obs_loc.get("lines") != ref["lines"]
            or obs_loc.get("checksum") != loc["checksum"]
            or not isinstance(obs_loc.get("line_id"), str)
            or not LINE_ID_RE.fullmatch(obs_loc["line_id"])
            or not isinstance(category, str) or not category
            or text_marker is None or text_marker.group(1) != category
            or not isinstance(provenance, str) or provenance not in PROVENANCES):
        raise BackendError("malformed observation metadata")

    # Check source accessibility BEFORE staleness so an observation unavailable
    # via a restricted or missing source behaves identically to an absent ref.
    if not _sources_accessible(command, ref["vault"], obs, line_text, note_checksums, deadline):
        return "unavailable", None

    if "checksum" in ref and loc["checksum"] != ref["checksum"]:
        return "stale", None
    if "line_id" in ref and obs_loc["line_id"] != ref["line_id"]:
        return "stale", None

    if provenance != "stated":
        return "ignored", None

    superseded_by = _extract_superseded_by(obs)
    supersedes_targets = _extract_supersedes_targets(obs)

    canonical_loc = {
        "vault": obs_loc["vault"],
        "note": obs_loc["note"],
        "lines": list(obs_loc["lines"]),
        "line_id": obs_loc["line_id"],
        "checksum": obs_loc["checksum"],
    }
    return "ok", VerifiedLine(
        loc=canonical_loc,
        text=line_text,
        category=category,
        vault=ref["vault"],
        note=ref["note"],
        line=ref["lines"][0],
        superseded_by=superseded_by,
        supersedes_targets=supersedes_targets,
    )


def _read_pass(command, refs, readable_vaults, note_checksums, deadline):
    results = []
    for ref in refs:
        results.append(_read_verified_ref(command, ref, readable_vaults, note_checksums, deadline))
    return results


def _search_refs(command, query, vault, readable_vaults, deadline):
    search_args = {
        "query": query,
        "scope": ["notes"],
        "verbosity": "detailed",
        "limit": MAX_SEARCH_HITS,
    }
    if vault is not None:
        search_args["vault"] = [vault]
    ok, page = _call_exograph(command, "search", search_args, deadline)
    if not ok:
        raise BackendError("search failed")
    if (page.get("more") is not False
            or any(page.get(flag) for flag in ("cut", "partial", "unindexed", "skipped"))):
        raise BackendError("incomplete search")
    page_vaults = page.get("vaults")
    if (not isinstance(page_vaults, list)
            or not all(isinstance(v, str) and VAULT_RE.fullmatch(v) for v in page_vaults)):
        raise BackendError("malformed vaults in search")
    page_vault_set = set(page_vaults)
    if vault is None:
        if page_vault_set != readable_vaults:
            raise BackendError("incomplete vault coverage in unfiltered search")
    else:
        expected_vaults = {vault} if vault in readable_vaults else set()
        if page_vault_set != expected_vaults:
            raise BackendError("search vaults did not match requested filter")
    hits = page.get("hits")
    if not isinstance(hits, list) or len(hits) > MAX_SEARCH_HITS:
        raise BackendError("malformed or oversize search hits")
    refs = []
    seen = set()
    for hit in hits:
        if not isinstance(hit, dict):
            raise BackendError("malformed hit")
        loc = hit.get("loc")
        if not isinstance(loc, dict):
            raise BackendError("malformed hit loc")
        h_vault = loc.get("vault")
        h_note = loc.get("note")
        h_lines = loc.get("lines")
        if (not isinstance(h_vault, str) or h_vault not in page_vault_set
                or (vault is not None and h_vault != vault)
                or not _valid_note_path(h_note)
                or not isinstance(h_lines, list) or len(h_lines) != 2
                or type(h_lines[0]) is not int or type(h_lines[1]) is not int
                or not (1 <= h_lines[0] == h_lines[1] <= MAX_LINE_NUMBER)):
            raise BackendError("unexpected hit location")
        key = (h_vault, h_note, h_lines[0])
        if key in seen:
            continue
        seen.add(key)
        ref = {"vault": h_vault, "note": h_note, "lines": [h_lines[0], h_lines[0]]}
        if isinstance(loc.get("checksum"), str) and CHECKSUM_RE.fullmatch(loc["checksum"]):
            ref["checksum"] = loc["checksum"]
        line_meta = hit.get("line")
        if isinstance(line_meta, dict):
            meta_loc = line_meta.get("loc")
            if (isinstance(meta_loc, dict) and isinstance(meta_loc.get("line_id"), str)
                    and LINE_ID_RE.fullmatch(meta_loc["line_id"])):
                ref["line_id"] = meta_loc["line_id"]
        refs.append(ref)
    return refs


def _ref_sort_key(ref):
    return (ref["vault"], ref["note"], ref["lines"][0], ref.get("line_id", ""), ref.get("checksum", ""))


def _is_shared_vault(vault):
    return vault == "org" or vault.startswith("team/")


def _evaluator_key(item):
    return f"{item.vault}/{item.note}:{item.line}"


def _canonical_sentence(item):
    """Return the canonical fixed-sentence form so trailing prose cannot trip substring checks."""
    if item.category == "rule" and RULE_RE.match(item.text):
        return (
            "- [rule] Kestrel requires a standing Dispatch endorsement for the plan "
            "AND a Safety pass for its berth."
        )
    if item.category == "plan":
        match = PLAN_RE.match(item.text)
        if match:
            return f"- [plan] Kestrel {match.group(1)} proposes {match.group(2)} berth."
    if item.category == "endorsed":
        match = ENDORSE_RE.match(item.text)
        if match:
            return f"- [endorsed] Kestrel Dispatch endorses {match.group(1)}."
    if item.category == "supersedes":
        match = WITHDRAW_RE.match(item.text)
        if match:
            return f"- [supersedes] Kestrel Dispatch withdraws its endorsement of {match.group(1)}."
    if item.category == "inspection":
        match = INSPECT_RE.match(item.text)
        if match:
            return f"- [inspection] Kestrel Safety {match.group(1)}: {match.group(2)}."
    raise BackendError("cannot canonicalize verified item")


def _has_berth_suffix_collision(plans):
    berths = sorted({berth for _, _, berth in plans})
    for i, first in enumerate(berths):
        for second in berths[i + 1:]:
            if first.endswith(second) or second.endswith(first):
                return True
    return False


def _parse_dispatch_sets(dispatch_lines):
    endorsed = set()
    withdrawn = {}
    for row in dispatch_lines:
        m_end = ENDORSE_RE.match(row.text)
        if m_end:
            endorsed.add(m_end.group(1))
        m_wd = WITHDRAW_RE.match(row.text)
        if m_wd:
            withdrawn.setdefault(m_wd.group(1), []).append(row)
    return endorsed, withdrawn


def _parse_safety_sets(safety_lines):
    passed = set()
    failed = {}
    for row in safety_lines:
        m_ins = INSPECT_RE.match(row.text)
        if not m_ins:
            continue
        berth, outcome = m_ins.group(1), m_ins.group(2)
        if outcome == "pass":
            passed.add(berth)
        else:
            failed.setdefault(berth, []).append(row)
    return passed, failed


def _build_alternatives(plans, dispatch_lines, safety_lines):
    endorsed, withdrawn = _parse_dispatch_sets(dispatch_lines)
    passed, failed = _parse_safety_sets(safety_lines)
    alternatives = []
    for item, plan, berth in plans:
        negative = []
        for row in withdrawn.get(plan, ()):
            negative.append({
                "kind": "withdrawal",
                "authority": "Dispatch",
                "subject": plan,
                "ref": row.loc,
            })
        for row in failed.get(berth, ()):
            negative.append({
                "kind": "failed_inspection",
                "authority": "Safety",
                "subject": berth,
                "ref": row.loc,
            })
        unresolved = []
        if not negative:
            if plan not in endorsed:
                unresolved.append(f"Dispatch:{plan}")
            if berth not in passed:
                unresolved.append(f"Safety:{berth}")
        if negative:
            alt_status = "ruled_out"
        elif unresolved:
            alt_status = "unresolved"
        else:
            alt_status = "prerequisites_met"
        alternatives.append({
            "name": plan,
            "berth": berth,
            "status": alt_status,
            "ref": item.loc,
            "negative_results": negative,
            "unresolved_prerequisites": unresolved,
        })
    return alternatives


def _exact_cleared_plans(plans, sim_hits):
    endorsed = set()
    withdrawn = set()
    passed = set()
    failed = set()
    for key, text in sim_hits.items():
        if key.startswith("org/dispatch.md:"):
            m_end = ENDORSE_RE.match(text)
            if m_end:
                endorsed.add(m_end.group(1))
            m_wd = WITHDRAW_RE.match(text)
            if m_wd:
                withdrawn.add(m_wd.group(1))
        elif key.startswith("org/safety.md:"):
            m_ins = INSPECT_RE.match(text)
            if m_ins:
                if m_ins.group(2) == "pass":
                    passed.add(m_ins.group(1))
                else:
                    failed.add(m_ins.group(1))
    cleared = []
    for _, plan, berth in plans:
        if plan in withdrawn or berth in failed:
            continue
        if plan in endorsed and berth in passed:
            cleared.append(plan)
    return cleared


def _outcome_choices(plans, evaluator_hits, extra_key=None, extra_line=None):
    sim_hits = dict(evaluator_hits)
    if extra_key is not None and extra_line is not None:
        sim_hits[extra_key] = extra_line
    cleared = _exact_cleared_plans(plans, sim_hits)
    if len(cleared) > 1:
        raise AmbiguousAlternativesError("multiple alternatives satisfy all prerequisites")
    decision = control.decide(sim_hits)
    remaining = list(dict.fromkeys(decision["missing"]))
    if remaining:
        return ["unsettled"], remaining
    expected = cleared[0] if cleared else "neither"
    if decision["answer"] != expected:
        raise AmbiguousAlternativesError("reference decision mismatch")
    return [decision["answer"]], []


def _format_outcome_label(choices, remaining):
    label = ", ".join(choices)
    if remaining:
        return f"{label} (remaining: {', '.join(remaining)})"
    return label


def _build_impact(choice, request, plans, evaluator_hits):
    authority, subject = request.split(":", 1)
    if authority == "Safety":
        pass_choices, pass_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/safety.md:sim",
            f"- [inspection] Kestrel Safety {subject}: pass.",
        )
        fail_choices, fail_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/safety.md:sim",
            f"- [inspection] Kestrel Safety {subject}: fail.",
        )
        miss_choices, miss_rem = _outcome_choices(plans, evaluator_hits)
        outcomes = [
            {
                "if_answer": "recorded_pass",
                "description": f"An official Safety pass for {subject} berth is recorded.",
                "possible_choices": pass_choices,
                "remaining_prerequisites": pass_rem,
            },
            {
                "if_answer": "recorded_fail",
                "description": (
                    f"An official Safety failure for {subject} berth is recorded "
                    "(negative result ruling out plans using that berth)."
                ),
                "possible_choices": fail_choices,
                "remaining_prerequisites": fail_rem,
            },
            {
                "if_answer": "no_visible_record",
                "description": (
                    "No visible official Safety record exists "
                    "(missing data, not a negative result; prerequisite remains unresolved)."
                ),
                "possible_choices": miss_choices,
                "remaining_prerequisites": miss_rem,
            },
        ]
        question = f"Does Safety have an official pass or fail inspection for {subject} berth?"
        first_label = _format_outcome_label(pass_choices, pass_rem)
        second_label = _format_outcome_label(fail_choices, fail_rem)
    else:
        endorse_choices, endorse_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/dispatch.md:sim",
            f"- [endorsed] Kestrel Dispatch endorses {subject}.",
        )
        withdraw_choices, withdraw_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/dispatch.md:sim",
            f"- [supersedes] Kestrel Dispatch withdraws its endorsement of {subject}.",
        )
        miss_choices, miss_rem = _outcome_choices(plans, evaluator_hits)
        outcomes = [
            {
                "if_answer": "recorded_endorsement",
                "description": f"An official standing Dispatch endorsement for {subject} is recorded.",
                "possible_choices": endorse_choices,
                "remaining_prerequisites": endorse_rem,
            },
            {
                "if_answer": "recorded_withdrawal",
                "description": (
                    f"An official Dispatch withdrawal for {subject} is recorded "
                    "(negative result ruling out that plan)."
                ),
                "possible_choices": withdraw_choices,
                "remaining_prerequisites": withdraw_rem,
            },
            {
                "if_answer": "no_visible_record",
                "description": (
                    "No visible official Dispatch endorsement exists "
                    "(missing data, not a negative result; prerequisite remains unresolved)."
                ),
                "possible_choices": miss_choices,
                "remaining_prerequisites": miss_rem,
            },
        ]
        question = f"Does Dispatch have a standing endorsement for {subject}?"
        first_label = _format_outcome_label(endorse_choices, endorse_rem)
        second_label = _format_outcome_label(withdraw_choices, withdraw_rem)

    explanation = (
        f"Checking {request} can change the choice ({choice}) between "
        f"{first_label} and {second_label}; missing data leaves the choice unsettled."
    )
    return question, {
        "choice": choice,
        "explanation": explanation,
        "possible_outcomes": outcomes,
    }


def unavailable(reason, choice=DEFAULT_CHOICE, omitted=0):
    return {
        "kind": "followup_suggestion",
        "status": "unavailable",
        "reason": reason,
        "choice": choice,
        "settled": False,
        "suggestion": None,
        "alternatives": [],
        "unresolved_prerequisites": [],
        "omitted_unavailable_count": omitted,
        "boundaries": dict(BOUNDARIES),
        "guidance": GUIDANCE,
    }


def _validate_supersessions(official_items):
    by_loc = {(item.vault, item.note, item.line): item for item in official_items}
    endorsed_by_id = {}
    for item in official_items:
        if item.vault == "org" and item.note == "dispatch.md" and item.category == "endorsed":
            m_end = ENDORSE_RE.match(item.text)
            if m_end:
                endorsed_by_id[item.loc["line_id"]] = (item, m_end.group(1))

    # Forward check: every superseded_by edge on an included observation must
    # resolve to a matching verified replacement in official_items.
    for item in official_items:
        item_endorse = ENDORSE_RE.match(item.text) if item.category == "endorsed" else None
        for s_vault, s_note, s_line, s_line_id, s_checksum in item.superseded_by:
            rep = by_loc.get((s_vault, s_note, s_line))
            if (rep is None
                    or rep.loc["line_id"] != s_line_id
                    or rep.loc["checksum"] != s_checksum
                    or rep.category != "supersedes"
                    or item.loc["line_id"] not in rep.supersedes_targets):
                return False
            if item_endorse:
                rep_withdraw = WITHDRAW_RE.match(rep.text)
                if not rep_withdraw or rep_withdraw.group(1) != item_endorse.group(1):
                    return False

    # Reverse check: every withdrawal must reference a verified, matching
    # endorsement in official_items whose superseded_by points back to it.
    for item in official_items:
        if item.vault == "org" and item.note == "dispatch.md" and item.category == "supersedes":
            m_wd = WITHDRAW_RE.match(item.text)
            if not m_wd:
                return False
            if len(item.supersedes_targets) != 1:
                return False
            (target_id,) = tuple(item.supersedes_targets)
            target = endorsed_by_id.get(target_id)
            if target is None:
                return False
            target_item, target_plan = target
            if target_plan != m_wd.group(1):
                return False
            expected_back = (
                item.vault,
                item.note,
                item.line,
                item.loc["line_id"],
                item.loc["checksum"],
            )
            if expected_back not in target_item.superseded_by:
                return False
    return True


def _suggest_impl(launch, args, choice):
    binary, root, who = launch
    expected_chain = _expected_chain_from_who(who)
    command = [binary, "call", "--root", root, *who]
    deadline = time.monotonic() + TIMEOUT_SECONDS

    status_before = _check_status(command, expected_chain, deadline)
    _, readable_vaults, _, _ = status_before

    if "query" in args:
        refs = _search_refs(command, args["query"], args.get("vault"), readable_vaults, deadline)
    else:
        seen = set()
        refs = []
        for item in args["evidence"]:
            key = (item["vault"], item["note"], item["lines"][0])
            if key not in seen:
                seen.add(key)
                refs.append(item)

    # Two-pass verification with shared note-checksum tracking, repeated query
    # search, and pre/post status check.
    note_checksums = {}
    pass1 = _read_pass(command, refs, readable_vaults, note_checksums, deadline)
    pass2 = _read_pass(command, refs, readable_vaults, note_checksums, deadline)
    if pass1 != pass2:
        raise BackendError("inconsistent reads across passes")
    if "query" in args:
        refs_after = _search_refs(command, args["query"], args.get("vault"), readable_vaults, deadline)
        if sorted(refs, key=_ref_sort_key) != sorted(refs_after, key=_ref_sort_key):
            raise BackendError("search results changed during call")
    status_after = _check_status(command, expected_chain, deadline)
    if status_after != status_before:
        raise BackendError("caller status changed during call")

    verified = []
    omitted = 0
    for state, item in pass1:
        if state == "ok":
            verified.append(item)
        elif state == "unavailable":
            omitted += 1
        elif state == "stale":
            return unavailable("stale_evidence", choice, omitted)

    verified.sort(key=lambda item: (item.vault, item.note, item.line))

    rules = []
    plans = []
    dispatch_lines = []
    safety_lines = []
    official_items = []

    # Preserve #1253 authority boundary: org/rules.md, org/dispatch.md, and
    # org/safety.md are the only authoritative harbour logs. Supported plan
    # alternatives may live in org or a readable team vault.
    for item in verified:
        if not _is_shared_vault(item.vault) or item.note == "rumour.md" or item.category == "claim":
            continue
        if item.vault == "org" and item.note == "rules.md" and item.category == "rule":
            if RULE_RE.match(item.text):
                rules.append(item)
                official_items.append(item)
        elif item.category == "plan":
            match = PLAN_RE.match(item.text)
            if match:
                plans.append((item, match.group(1), match.group(2)))
                official_items.append(item)
        elif item.vault == "org" and item.note == "dispatch.md" and item.category in ("endorsed", "supersedes"):
            if ENDORSE_RE.match(item.text) or WITHDRAW_RE.match(item.text):
                dispatch_lines.append(item)
                official_items.append(item)
        elif item.vault == "org" and item.note == "safety.md" and item.category == "inspection":
            if INSPECT_RE.match(item.text):
                safety_lines.append(item)
                official_items.append(item)

    if not rules or not plans:
        return unavailable("no_supported_alternatives", choice, omitted)

    if any(plan.lower() in RESERVED_PLAN_NAMES for _, plan, _ in plans):
        return unavailable("unsupported_vocabulary", choice, omitted)

    # Reject duplicate plan names across proposals so distinct alternatives cannot collapse.
    if len({plan for _, plan, _ in plans}) != len(plans):
        return unavailable("ambiguous_alternatives", choice, omitted)

    if _has_berth_suffix_collision(plans):
        return unavailable("unsupported_vocabulary", choice, omitted)

    if not _validate_supersessions(official_items):
        return unavailable("superseded_evidence", choice, omitted)

    plan_names = {plan for _, plan, _ in plans}
    plan_berths = {berth for _, _, berth in plans}
    relevant_dispatch = [
        row for row in dispatch_lines
        if (ENDORSE_RE.match(row.text) and ENDORSE_RE.match(row.text).group(1) in plan_names)
        or (WITHDRAW_RE.match(row.text) and WITHDRAW_RE.match(row.text).group(1) in plan_names)
    ]
    relevant_safety = [
        row for row in safety_lines
        if INSPECT_RE.match(row.text) and INSPECT_RE.match(row.text).group(1) in plan_berths
    ]
    relevant_items = sorted(
        [*rules, *(item for item, _, _ in plans), *relevant_dispatch, *relevant_safety],
        key=lambda item: (item.vault, item.note, item.line),
    )

    evaluator_hits = {_evaluator_key(item): _canonical_sentence(item) for item in relevant_items}
    if len(_exact_cleared_plans(plans, evaluator_hits)) > 1:
        return unavailable("ambiguous_alternatives", choice, omitted)

    decision = control.decide(evaluator_hits)
    request = followup_control.choose("discriminate", evaluator_hits)
    alternatives = _build_alternatives(plans, relevant_dispatch, relevant_safety)
    unresolved = list(dict.fromkeys(decision["missing"]))

    if request is None:
        if any(alt["status"] == "unresolved" for alt in alternatives):
            raise BackendError("evaluator settled while alternatives remained unresolved")
        return {
            "kind": "followup_suggestion",
            "status": "no_useful_question",
            "reason": "settled",
            "choice": choice,
            "settled": True,
            "suggestion": None,
            "alternatives": alternatives,
            "unresolved_prerequisites": [],
            "omitted_unavailable_count": omitted,
            "boundaries": dict(BOUNDARIES),
            "guidance": GUIDANCE,
        }

    affected = [
        alt["name"] for alt in alternatives
        if request in alt["unresolved_prerequisites"]
    ]
    if not affected:
        raise BackendError("evaluator suggested prerequisite affecting no unresolved alternative")

    authority, subject = request.split(":", 1)
    question, impact = _build_impact(choice, request, plans, evaluator_hits)
    return {
        "kind": "followup_suggestion",
        "status": "suggest",
        "reason": None,
        "choice": choice,
        "settled": False,
        "suggestion": {
            "request": request,
            "authority": authority,
            "subject": subject,
            "question": question,
            "affected_alternatives": affected,
            "cited_evidence": [item.loc for item in relevant_items],
            "choice_impact": impact,
        },
        "alternatives": alternatives,
        "unresolved_prerequisites": unresolved,
        "omitted_unavailable_count": omitted,
        "boundaries": dict(BOUNDARIES),
        "guidance": GUIDANCE,
    }


def suggest(launch, args):
    """Recheck access on a local Exograph root and return one bounded suggestion."""
    choice = args.get("choice", DEFAULT_CHOICE)
    try:
        return _suggest_impl(launch, args, choice)
    except AmbiguousAlternativesError:
        return unavailable("ambiguous_alternatives", choice)
    except BackendError:
        return unavailable("incomplete_retrieval", choice)
    except Exception:
        return unavailable("incomplete_retrieval", choice)
