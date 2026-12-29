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
ARG_KEYS = frozenset({"choice", "query", "evidence", "vault"})
REF_KEYS = frozenset({"vault", "note", "lines", "line_id", "checksum"})

VAULT_RE = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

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
    """Raised when Exograph returns an incomplete, cut, or failed response."""


@dataclass(frozen=True)
class VerifiedLine:
    loc: dict
    text: str
    category: str
    vault: str
    note: str
    line: int
    superseded_by: tuple


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def _reject_cut(obj):
    if obj.get("cut"):
        raise BackendError("cut response")
    return obj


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


def _call_exograph(command, tool, tool_args, deadline):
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
        return False, None
    try:
        body = json.loads(
            proc.stdout.decode("utf-8"),
            object_pairs_hook=_unique_fields,
            object_hook=_reject_cut,
        )
    except (ValueError, UnicodeDecodeError) as exc:
        raise BackendError("invalid backend JSON") from exc
    if not isinstance(body, dict):
        raise BackendError("expected object from backend")
    return True, body


def _check_status(command, deadline):
    ok, body = _call_exograph(command, "status", {}, deadline)
    if not ok:
        raise BackendError("status failed")
    server = body.get("server")
    vault_info = body.get("vault")
    if not isinstance(server, dict) or not isinstance(vault_info, dict):
        raise BackendError("malformed status")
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
    return set(vaults)


def _sources_accessible(command, vault, obs, deadline):
    sources = obs.get("sources")
    if not isinstance(sources, list) or len(sources) > MAX_SOURCES_PER_LINE:
        return False
    for src in sources:
        if not isinstance(src, dict) or src.get("resolved") is not True:
            return False
        target = src.get("target")
        if not isinstance(target, str) or not target.strip() or "\0" in target:
            return False
        ok, body = _call_exograph(
            command,
            "read",
            {"vault": vault, "note": target, "lines": [1, 1], "verbosity": "detailed"},
            deadline,
        )
        if not ok:
            return False
        loc = body.get("loc")
        if (body.get("truncated") is not False or "next" in body
                or body.get("vaults") != [vault] or not isinstance(loc, dict)
                or loc.get("vault") != vault
                or not isinstance(loc.get("note"), str)
                or not loc["note"].startswith("sources/")):
            return False
    return True


def _read_verified_ref(command, ref, deadline):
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
    )
    if not ok:
        return "unavailable", None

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
            or not isinstance(lines, list) or len(lines) != 1
            or not isinstance(text, str)):
        return "unavailable", None

    obs = lines[0]
    obs_loc = obs.get("loc") if isinstance(obs, dict) else None
    if (not isinstance(obs_loc, dict)
            or obs_loc.get("vault") != ref["vault"]
            or obs_loc.get("note") != ref["note"]
            or obs_loc.get("lines") != ref["lines"]
            or obs_loc.get("checksum") != loc["checksum"]
            or not isinstance(obs_loc.get("line_id"), str)
            or not LINE_ID_RE.fullmatch(obs_loc["line_id"])):
        return "unavailable", None

    if "checksum" in ref and loc["checksum"] != ref["checksum"]:
        return "stale", None
    if "line_id" in ref and obs_loc["line_id"] != ref["line_id"]:
        return "stale", None

    line_text = text.rstrip("\r\n")
    if "\n" in line_text or "\r" in line_text:
        return "unavailable", None

    if obs.get("provenance") != "stated":
        return "ignored", None

    if not _sources_accessible(command, ref["vault"], obs, deadline):
        return "unavailable", None

    superseded_keys = []
    sup_by = obs.get("superseded_by", [])
    if not isinstance(sup_by, list):
        return "unavailable", None
    for target in sup_by:
        if (not isinstance(target, dict)
                or not isinstance(target.get("vault"), str)
                or not isinstance(target.get("note"), str)
                or not isinstance(target.get("lines"), list)
                or len(target["lines"]) != 2
                or type(target["lines"][0]) is not int):
            return "unavailable", None
        superseded_keys.append((target["vault"], target["note"], target["lines"][0]))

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
        category=obs.get("category", ""),
        vault=ref["vault"],
        note=ref["note"],
        line=ref["lines"][0],
        superseded_by=tuple(superseded_keys),
    )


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
    if not isinstance(page_vaults, list) or not set(page_vaults) <= readable_vaults:
        raise BackendError("unexpected vaults in search")
    hits = page.get("hits")
    if not isinstance(hits, list):
        raise BackendError("malformed search hits")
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
        if (not isinstance(h_vault, str) or h_vault not in readable_vaults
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


def _is_shared_vault(vault):
    return vault == "org" or vault.startswith("team/")


def _evaluator_key(item):
    if item.vault == "org":
        return f"org/{item.note}:{item.line}"
    if item.note in ("dispatch.md", "safety.md"):
        return f"org/{item.note}:{item.vault}:{item.line}"
    return f"{item.vault}/{item.note}:{item.line}"


def _build_alternatives(plans, dispatch_lines, safety_lines):
    alternatives = []
    for item, plan, berth in plans:
        negative = []
        for row in dispatch_lines:
            if f"withdraws its endorsement of {plan}." in row.text:
                negative.append({
                    "kind": "withdrawal",
                    "authority": "Dispatch",
                    "subject": plan,
                    "ref": row.loc,
                })
        for row in safety_lines:
            if f"{berth}: fail." in row.text:
                negative.append({
                    "kind": "failed_inspection",
                    "authority": "Safety",
                    "subject": berth,
                    "ref": row.loc,
                })
        unresolved = []
        if not negative:
            if not any(f"endorses {plan}." in row.text for row in dispatch_lines):
                unresolved.append(f"Dispatch:{plan}")
            if not any(f"{berth}: pass." in row.text for row in safety_lines):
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


def _outcome_choices(plans, evaluator_hits, extra_key=None, extra_line=None):
    sim_hits = dict(evaluator_hits)
    if extra_key is not None and extra_line is not None:
        sim_hits[extra_key] = extra_line
    decision = control.decide(sim_hits)
    remaining = list(dict.fromkeys(decision["missing"]))
    if remaining:
        return ["unsettled"], remaining
    dispatch = [sim_hits[c] for c in decision["evidence"] if c.startswith("org/dispatch.md:")]
    safety = [sim_hits[c] for c in decision["evidence"] if c.startswith("org/safety.md:")]
    cleared = []
    for _, plan, berth in plans:
        if any(f"withdraws its endorsement of {plan}." in row for row in dispatch):
            continue
        if any(f"{berth}: fail." in row for row in safety):
            continue
        if (any(f"endorses {plan}." in row for row in dispatch)
                and any(f"{berth}: pass." in row for row in safety)):
            if plan not in cleared:
                cleared.append(plan)
    return (cleared if cleared else ["neither"]), []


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
            f"- [inspection] Kestrel Safety {subject}: pass. #stated (2026-04-02)",
        )
        fail_choices, fail_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/safety.md:sim",
            f"- [inspection] Kestrel Safety {subject}: fail. #stated (2026-04-02)",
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
            f"- [endorsed] Kestrel Dispatch endorses {subject}. #stated (2026-04-02)",
        )
        withdraw_choices, withdraw_rem = _outcome_choices(
            plans,
            evaluator_hits,
            "org/dispatch.md:sim",
            f"- [supersedes] Kestrel Dispatch withdraws its endorsement of {subject}. #stated (2026-04-03)",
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


def suggest(launch, args):
    """Recheck access on a local Exograph root and return one bounded suggestion."""
    choice = args.get("choice", DEFAULT_CHOICE)
    binary, root, who = launch
    command = [binary, "call", "--root", root, *who]
    deadline = time.monotonic() + TIMEOUT_SECONDS

    try:
        readable_vaults = _check_status(command, deadline)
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

        verified = []
        omitted = 0
        for ref in refs:
            state, item = _read_verified_ref(command, ref, deadline)
            if state == "ok":
                verified.append(item)
            elif state == "unavailable":
                omitted += 1
            elif state == "stale":
                return unavailable("stale_evidence", choice, omitted)
    except BackendError:
        return unavailable("incomplete_retrieval", choice)

    verified.sort(key=lambda item: (item.vault, item.note, item.line))

    rules = []
    plans = []
    dispatch_lines = []
    safety_lines = []
    official_items = []

    for item in verified:
        if not _is_shared_vault(item.vault) or item.note == "rumour.md" or item.category == "claim":
            continue
        if item.category == "rule" and RULE_RE.match(item.text):
            rules.append(item)
            official_items.append(item)
        elif item.category == "plan":
            match = PLAN_RE.match(item.text)
            if match:
                plans.append((item, match.group(1), match.group(2)))
                official_items.append(item)
        elif item.note == "dispatch.md" and item.category in ("endorsed", "supersedes"):
            if ENDORSE_RE.match(item.text) or WITHDRAW_RE.match(item.text):
                dispatch_lines.append(item)
                official_items.append(item)
        elif item.note == "safety.md" and item.category == "inspection":
            if INSPECT_RE.match(item.text):
                safety_lines.append(item)
                official_items.append(item)

    if not rules or not plans:
        return unavailable("no_supported_alternatives", choice, omitted)

    verified_keys = {(item.vault, item.note, item.line) for item in official_items}
    for item in official_items:
        if any(sup_key not in verified_keys for sup_key in item.superseded_by):
            return unavailable("superseded_evidence", choice, omitted)

    evaluator_hits = {_evaluator_key(item): item.text for item in official_items}
    decision = control.decide(evaluator_hits)
    request = followup_control.choose("discriminate", evaluator_hits)
    alternatives = _build_alternatives(plans, dispatch_lines, safety_lines)
    unresolved = list(dict.fromkeys(decision["missing"]))

    if request is None:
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

    authority, subject = request.split(":", 1)
    question, impact = _build_impact(choice, request, plans, evaluator_hits)
    affected = [
        alt["name"] for alt in alternatives
        if request in alt["unresolved_prerequisites"]
    ]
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
            "cited_evidence": [item.loc for item in official_items],
            "choice_impact": impact,
        },
        "alternatives": alternatives,
        "unresolved_prerequisites": unresolved,
        "omitted_unavailable_count": omitted,
        "boundaries": dict(BOUNDARIES),
        "guidance": GUIDANCE,
    }
