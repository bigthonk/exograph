"""Read-only follow-up suggestion engine consuming the #1253 Kestrel evaluator."""

from dataclasses import dataclass
import hashlib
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
MAX_LINK_EDGES = 32
MAX_LINE_NUMBER = 100_000
MAX_NOTE_PATH_BYTES = 256
TIMEOUT_SECONDS = 15.0

READ_ONLY_TOOLS = frozenset({"status", "search", "read", "links"})
PROVENANCES = frozenset({"stated", "inferred", "hunch"})
RESERVED_PLAN_NAMES = frozenset({"neither", "abstain", "unsettled"})
ARG_KEYS = frozenset({"choice", "query", "evidence", "vault"})
REF_KEYS = frozenset({"vault", "note", "lines", "line_id", "checksum"})

VAULT_RE = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
OBS_MARKER_RE = re.compile(r"^\s*-\s*\[([a-z][a-z0-9_-]*)\]\s")
WIKI_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
CITATION_AT_RE = re.compile(
    r" (?:@m[0-9]+\b|@[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\b|p\.[0-9]+\b)"
)
ASCII_WS = frozenset(" \t\n\x0c\r")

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
    supersedes_pointers: tuple
    endorses_pointers: tuple
    resolved_sources: tuple


def _compute_line_id(line_text):
    """Match exo_hash::line_id: strip leading ws, one '- ', trailing ws, SHA-256[:12]."""
    body = line_text.lstrip()
    if body.startswith("- "):
        body = body[2:]
    body = body.rstrip()
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def _canonical_observation_text(line_text):
    """Return the '- ' marker plus exo_hash::line_body, the text a line_id stands for.

    Exograph reads an observation at any indentation and leaves indentation and
    trailing whitespace out of its line_id. The fixed-sentence vocabulary is
    matched on this form, so a verified line is classified by the same text
    that its canonical line_id was checked against.
    """
    body = line_text.lstrip()
    if not body.startswith("- ["):
        raise BackendError("observation text does not start with a list marker")
    return "- " + body[2:].rstrip()


def _is_dispatch_log(vault, note):
    return vault == "org" and note == "dispatch.md"


def _parse_wiki_target(inner):
    target = inner.split("|", 1)[0].strip()
    if "#^" in target:
        title, ident = target.rsplit("#^", 1)
        if LINE_ID_RE.fullmatch(ident):
            return title.strip(), ident
    return target, None


def _find_anchor_spans(line_text):
    """Locate whitespace-delimited code:// anchor spans matching exo_vault::parse."""
    spans = []
    pos = 0
    n = len(line_text)
    while True:
        idx = line_text.find("code://", pos)
        if idx == -1:
            break
        if spans and idx < spans[-1][1]:
            pos = idx + 7
            continue
        if idx > 0 and line_text[idx - 1].isalnum():
            pos = idx + 7
            continue
        end = idx + 7
        while end < n and not line_text[end].isspace():
            end += 1
        spans.append((idx, end))
        pos = end
    return spans


def _parse_observation_tokens(line_text, text_start):
    """Extract declared src targets, line pointers, and masked text per exo_vault::parse."""
    anchor_spans = _find_anchor_spans(line_text)
    link_spans = []
    declared_sources = []
    textual_line_pointer_ids = []
    next_anchor = 0

    for match in WIKI_LINK_RE.finditer(line_text):
        whole_start, whole_end = match.span()
        while next_anchor < len(anchor_spans) and anchor_spans[next_anchor][1] <= whole_start:
            next_anchor += 1
        if (next_anchor < len(anchor_spans)
                and whole_start < anchor_spans[next_anchor][1]
                and whole_end > anchor_spans[next_anchor][0]):
            continue
        if link_spans and whole_start < link_spans[-1][1]:
            continue
        target, to_line_id = _parse_wiki_target(match.group(1))
        if not target:
            continue
        start, end = whole_start, whole_end
        is_src = (
            whole_start >= 4
            and line_text[whole_start - 4:whole_start] == "src:"
            and (whole_start == 4
                 or not (line_text[whole_start - 5].isalnum() or line_text[whole_start - 5] == "_"))
        )
        if is_src:
            start -= 4
            declared_sources.append(target)
            at_match = CITATION_AT_RE.match(line_text, whole_end)
            if at_match:
                end = at_match.end()
        elif to_line_id is not None:
            textual_line_pointer_ids.append(to_line_id)
        link_spans.append((start, end))

    chars = list(line_text)
    for spans in (anchor_spans, link_spans):
        for span_start, span_end in spans:
            for idx in range(span_start, min(span_end, len(chars))):
                chars[idx] = " "
    masked = "".join(chars[text_start:])
    return declared_sources, textual_line_pointer_ids, masked


def _extract_text_provenance(masked):
    """Match exo_vault::parse::provenance_in: last #stated/#inferred/#hunch token."""
    found = None
    for pos, ch in enumerate(masked):
        if ch != "#":
            continue
        if pos > 0 and masked[pos - 1] not in ASCII_WS:
            continue
        tail = masked[pos + 1:]
        for prov in ("stated", "inferred", "hunch"):
            if tail.startswith(prov):
                after = tail[len(prov):]
                if not after or not (after[0].isalnum() or after[0] in ("_", "-")):
                    found = prov
    return found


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
    if "defects" not in vault_info:
        raise BackendError("missing vault defects")
    defects = vault_info["defects"]
    if type(defects) is not int or defects != 0:
        raise BackendError("vault defects")
    if "rejected_authors" not in vault_info:
        raise BackendError("missing rejected authors")
    rejected_authors = vault_info["rejected_authors"]
    if type(rejected_authors) is not int or rejected_authors != 0:
        raise BackendError("rejected authors")
    if "skipped" not in vault_info:
        raise BackendError("missing vault skipped")
    skipped = vault_info["skipped"]
    if (not isinstance(skipped, dict)
            or not {"oversize", "unreadable"} <= skipped.keys()
            or any(type(v) is not int or v != 0 for v in skipped.values())):
        raise BackendError("malformed or non-zero skipped files")
    if "failed_commits" in vault_info:
        failed_commits = vault_info["failed_commits"]
        if type(failed_commits) is not int or failed_commits != 0:
            raise BackendError("failed commits")
    notes_count = vault_info.get("notes")
    lines_count = vault_info.get("lines")
    if type(notes_count) is not int or type(lines_count) is not int or notes_count < 0 or lines_count < 0:
        raise BackendError("malformed vault counts")
    return tuple(chain), frozenset(vaults), notes_count, lines_count


def _sources_accessible(
    command, vault, obs, declared_targets, note_checksums, source_resolutions, deadline
):
    sources = obs.get("sources")
    if not isinstance(sources, list):
        raise BackendError("malformed observation sources")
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
        return False, ()
    resolved_entries = []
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
            return False, ()
        loc = body.get("loc")
        if (body.get("truncated") is not False or "next" in body
                or body.get("vaults") != [vault] or not isinstance(loc, dict)
                or loc.get("vault") != vault
                or not _valid_note_path(loc.get("note"))
                or loc.get("lines") != [1, 1]
                or not isinstance(body.get("text"), str)
                or not isinstance(loc.get("checksum"), str)
                or not CHECKSUM_RE.fullmatch(loc["checksum"])):
            raise BackendError("malformed source read")
        if not loc["note"].startswith("sources/"):
            return False, ()
        _record_note_checksum(note_checksums, vault, loc["note"], loc["checksum"])
        res_key = (vault, target)
        res_val = (loc["vault"], loc["note"], loc["checksum"])
        prior = source_resolutions.get(res_key)
        if prior is not None and prior != res_val:
            raise BackendError("source target resolution changed during call")
        source_resolutions[res_key] = res_val
        resolved_entries.append((target, loc["vault"], loc["note"], loc["checksum"]))
    return True, tuple(resolved_entries)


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


def _extract_review_pointers(obs, category, textual_line_pointer_ids):
    if "pointers" not in obs or not isinstance(obs["pointers"], list):
        raise BackendError("malformed pointers")
    supersedes_entries = []
    endorses_entries = []
    for ptr in obs["pointers"]:
        if not isinstance(ptr, dict):
            raise BackendError("malformed pointer entry")
        ptr_type = ptr.get("type")
        resolved = ptr.get("resolved")
        if not isinstance(ptr_type, str) or not ptr_type or type(resolved) is not bool:
            raise BackendError("malformed pointer metadata")
        line_id = ptr.get("line_id")
        if line_id is not None and (not isinstance(line_id, str) or not LINE_ID_RE.fullmatch(line_id)):
            raise BackendError("malformed pointer line_id")
        if ptr_type == "supersedes":
            if line_id is None:
                raise BackendError("missing supersedes pointer line_id")
            supersedes_entries.append((resolved, line_id))
        elif ptr_type == "endorses":
            if line_id is None:
                raise BackendError("missing endorses pointer line_id")
            target = ptr.get("target")
            if not _valid_text(target, MAX_NOTE_PATH_BYTES):
                raise BackendError("malformed endorses pointer target")
            endorses_entries.append((resolved, line_id, target))

    if category == "supersedes":
        structured_ids = [lid for _, lid in supersedes_entries]
        for tid in set(textual_line_pointer_ids):
            if structured_ids.count(tid) < textual_line_pointer_ids.count(tid):
                raise BackendError("missing structured supersedes pointer")
    elif category == "endorsed":
        structured_ids = [lid for _, lid, _ in endorses_entries]
        for tid in set(textual_line_pointer_ids):
            if structured_ids.count(tid) < textual_line_pointer_ids.count(tid):
                raise BackendError("missing structured endorses pointer")
    return tuple(supersedes_entries), tuple(endorses_entries)


def _named_endorsed_note(command, vault, target, note_checksums, source_resolutions, deadline):
    """Return the note that `read` answers for a pointer's note name in its own vault.

    This lookup never chooses the target of an endorsement. That is taken from
    the server's index (`_indexed_endorsement_target`). `read` matches a name by
    path, by exact title and then by a title ignoring case, and the index by
    path, by exact title and then by file name, so the two can answer with
    different notes that hold the same line. The answer of `read` is kept so
    that such a name is refused: an endorsement counts only where both answers
    are one note. A name that `read` cannot resolve to exactly one note fails
    closed.
    """
    # Exograph's pointer resolver drops a leading "./" or "/" and `read` does not.
    if target != target.strip() or target.startswith(("./", "/")):
        raise BackendError("unsupported endorses pointer target")
    ok, body = _call_exograph(
        command,
        "read",
        {"vault": vault, "note": target, "lines": [1, 1], "verbosity": "detailed"},
        deadline,
    )
    if not ok:
        raise BackendError("endorses pointer target did not resolve")
    loc = body.get("loc")
    if (body.get("truncated") is not False or "next" in body
            or body.get("vaults") != [vault] or not isinstance(loc, dict)
            or loc.get("vault") != vault
            or not _valid_note_path(loc.get("note"))
            or loc.get("lines") != [1, 1]
            or not isinstance(body.get("text"), str)
            or not isinstance(loc.get("checksum"), str)
            or not CHECKSUM_RE.fullmatch(loc["checksum"])):
        raise BackendError("malformed endorses pointer target read")
    _record_note_checksum(note_checksums, vault, loc["note"], loc["checksum"])
    res_key = (vault, "pointer", target)
    res_val = (loc["vault"], loc["note"], loc["checksum"])
    prior = source_resolutions.get(res_key)
    if prior is not None and prior != res_val:
        raise BackendError("pointer target resolution changed during call")
    source_resolutions[res_key] = res_val
    return loc["note"]


def _valid_edge_end(end, vault):
    """A line of a note of `vault` as one end of a `links` edge."""
    return (isinstance(end, dict)
            and end.get("vault") == vault
            and _valid_note_path(end.get("note"))
            and isinstance(end.get("lines"), list)
            and len(end["lines"]) == 2
            and type(end["lines"][0]) is int
            and type(end["lines"][1]) is int
            and 1 <= end["lines"][0] == end["lines"][1] <= MAX_LINE_NUMBER
            and isinstance(end.get("line_id"), str)
            and LINE_ID_RE.fullmatch(end["line_id"]) is not None
            and isinstance(end.get("checksum"), str)
            and CHECKSUM_RE.fullmatch(end["checksum"]) is not None)


def _indexed_endorsement_target(
    command, readable_vaults, obs_loc, target_line_id, note_checksums, deadline
):
    """Return (note, line) of the line the server's index resolved an endorsement to.

    A pointer is written as a note name and a line_id. Which note of the vault
    that name means is decided by Exograph's index and by nothing here: the
    answer is the `endorses` edge that `links` gives for exactly this line, with
    the canonical vault, note, line and line_id of its far end. No such edge,
    more than one, an incomplete answer, or an end that is not a line of this
    vault with the line_id of the pointer means the server gave no resolved
    target, and the call fails closed.
    """
    vault = obs_loc["vault"]
    ok, body = _call_exograph(
        command,
        "links",
        {
            "vault": vault,
            "note": obs_loc["note"],
            "line_id": obs_loc["line_id"],
            "direction": "out",
            "kind": ["relation"],
            "depth": 1,
            "limit": MAX_LINK_EDGES,
        },
        deadline,
    )
    if not ok:
        raise BackendError("links failed")
    if body.get("more") is not False or "cursor" in body:
        raise BackendError("incomplete links answer")
    answer_vaults = body.get("vaults")
    if (not isinstance(answer_vaults, list)
            or not all(isinstance(v, str) for v in answer_vaults)
            or set(answer_vaults) != readable_vaults):
        raise BackendError("links answered for other vaults than the caller reads")
    edges = body.get("edges", [])
    if not isinstance(edges, list) or len(edges) > MAX_LINK_EDGES:
        raise BackendError("malformed links edges")
    targets = []
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("kind") != "relation" or edge.get("depth") != 1:
            raise BackendError("unexpected links edge")
        start = edge.get("from")
        # The answer is for one note and one line_id: every edge starts there.
        if (not _valid_edge_end(start, vault)
                or start["note"] != obs_loc["note"]
                or start["line_id"] != obs_loc["line_id"]):
            raise BackendError("links edge does not start at the line asked for")
        if start["lines"] != obs_loc["lines"]:
            # The same text on another line of the note has the same line_id.
            continue
        if start["checksum"] != obs_loc["checksum"]:
            raise BackendError("links answered for another text of the note than read")
        if edge.get("name") != "endorses":
            continue
        end = edge.get("to")
        if not _valid_edge_end(end, vault) or end["line_id"] != target_line_id:
            raise BackendError("endorses edge does not end at a line of the pointer")
        targets.append(end)
    if len(targets) != 1:
        raise BackendError("the index holds no single resolved target for the endorsement")
    (end,) = targets
    # The note of the target is the text that was indexed: a later read of the
    # proposal with another checksum fails closed. Both read passes look the
    # link up, and a target that differs between them fails their comparison.
    _record_note_checksum(note_checksums, vault, end["note"], end["checksum"])
    return end["note"], end["lines"][0]


def _read_verified_ref(
    command,
    ref,
    readable_vaults,
    note_checksums,
    source_resolutions,
    deadline,
    *,
    allow_missing_ref=True,
):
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
        allow_not_found=allow_missing_ref,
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
    if "expected_text" in ref and line_text != ref["expected_text"]:
        raise BackendError("read text disagreed with search hit text")

    if not lines:
        if line_text.lstrip().startswith("- ["):
            raise BackendError("observation line missing structured metadata")
        if "checksum" in ref and loc["checksum"] != ref["checksum"]:
            if not allow_missing_ref:
                raise BackendError("read checksum disagreed with search hit")
            return "stale", None
        if "line_id" in ref:
            if not allow_missing_ref:
                raise BackendError("search observation missing metadata on read")
            return "stale", None
        return "ignored", None
    if len(lines) != 1:
        raise BackendError("unexpected line count in single-line read")

    obs = lines[0]
    obs_loc = obs.get("loc") if isinstance(obs, dict) else None
    category = obs.get("category") if isinstance(obs, dict) else None
    provenance = obs.get("provenance") if isinstance(obs, dict) else None
    text_marker = OBS_MARKER_RE.match(line_text)
    text_category = None
    if text_marker is not None:
        raw_cat = text_marker.group(1)
        text_category = "supersedes" if raw_cat == "superseded" else raw_cat
    if (not isinstance(obs_loc, dict)
            or obs_loc.get("vault") != ref["vault"]
            or obs_loc.get("note") != ref["note"]
            or obs_loc.get("lines") != ref["lines"]
            or obs_loc.get("checksum") != loc["checksum"]
            or not isinstance(obs_loc.get("line_id"), str)
            or not LINE_ID_RE.fullmatch(obs_loc["line_id"])
            or not isinstance(category, str) or not category
            or text_marker is None or text_category != category
            or not isinstance(provenance, str) or provenance not in PROVENANCES):
        raise BackendError("malformed observation metadata")

    if _compute_line_id(line_text) != obs_loc["line_id"]:
        raise BackendError("observation text does not match canonical line_id")

    declared_sources, textual_line_pointer_ids, masked = _parse_observation_tokens(
        line_text, text_marker.end()
    )
    if _extract_text_provenance(masked) != provenance:
        raise BackendError("contradictory observation provenance")

    # Check source accessibility BEFORE staleness so an observation unavailable
    # via a restricted or missing source behaves identically to an absent ref.
    src_ok, resolved_sources = _sources_accessible(
        command,
        ref["vault"],
        obs,
        declared_sources,
        note_checksums,
        source_resolutions,
        deadline,
    )
    if not src_ok:
        return "unavailable", None

    if "checksum" in ref and loc["checksum"] != ref["checksum"]:
        if not allow_missing_ref:
            raise BackendError("read checksum disagreed with search hit")
        return "stale", None
    if "line_id" in ref and obs_loc["line_id"] != ref["line_id"]:
        if not allow_missing_ref:
            raise BackendError("read line_id disagreed with search hit")
        return "stale", None

    if provenance != "stated":
        return "ignored", None

    superseded_by = _extract_superseded_by(obs)
    supersedes_pointers, endorses_entries = _extract_review_pointers(
        obs, category, textual_line_pointer_ids
    )

    # Tie each resolved endorsement pointer of the Dispatch log to the line the
    # server's index resolved it to: (resolved, line_id, vault, indexed note,
    # indexed line, note that `read` answers for the name). Only a lone pointer
    # can count for a proposal, so only that one is looked up.
    resolve_target = (
        category == "endorsed"
        and _is_dispatch_log(ref["vault"], ref["note"])
        and len(endorses_entries) == 1
    )
    endorses_pointers = []
    for resolved, target_line_id, target in endorses_entries:
        indexed_note = indexed_line = named_note = None
        if resolve_target and resolved:
            indexed_note, indexed_line = _indexed_endorsement_target(
                command, readable_vaults, obs_loc, target_line_id, note_checksums, deadline
            )
            named_note = _named_endorsed_note(
                command, ref["vault"], target, note_checksums, source_resolutions, deadline
            )
        endorses_pointers.append(
            (resolved, target_line_id, ref["vault"], indexed_note, indexed_line, named_note)
        )
    endorses_pointers = tuple(endorses_pointers)

    canonical_loc = {
        "vault": obs_loc["vault"],
        "note": obs_loc["note"],
        "lines": list(obs_loc["lines"]),
        "line_id": obs_loc["line_id"],
        "checksum": obs_loc["checksum"],
    }
    return "ok", VerifiedLine(
        loc=canonical_loc,
        text=_canonical_observation_text(line_text),
        category=category,
        vault=ref["vault"],
        note=ref["note"],
        line=ref["lines"][0],
        superseded_by=superseded_by,
        supersedes_pointers=supersedes_pointers,
        endorses_pointers=endorses_pointers,
        resolved_sources=resolved_sources,
    )


def _read_pass(
    command,
    refs,
    readable_vaults,
    note_checksums,
    source_resolutions,
    deadline,
    *,
    allow_missing_ref=True,
):
    results = []
    for ref in refs:
        results.append(
            _read_verified_ref(
                command,
                ref,
                readable_vaults,
                note_checksums,
                source_resolutions,
                deadline,
                allow_missing_ref=allow_missing_ref,
            )
        )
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
    seen = {}
    for hit in hits:
        if not isinstance(hit, dict):
            raise BackendError("malformed hit")
        loc = hit.get("loc")
        if not isinstance(loc, dict):
            raise BackendError("malformed hit loc")
        h_vault = loc.get("vault")
        h_note = loc.get("note")
        h_lines = loc.get("lines")
        h_checksum = loc.get("checksum")
        hit_text = hit.get("text")
        if (not isinstance(h_vault, str) or h_vault not in page_vault_set
                or (vault is not None and h_vault != vault)
                or not _valid_note_path(h_note)
                or not isinstance(h_lines, list) or len(h_lines) != 2
                or type(h_lines[0]) is not int or type(h_lines[1]) is not int
                or not (1 <= h_lines[0] == h_lines[1] <= MAX_LINE_NUMBER)
                or not isinstance(h_checksum, str) or not CHECKSUM_RE.fullmatch(h_checksum)
                or not isinstance(hit_text, list) or len(hit_text) != 1
                or not isinstance(hit_text[0], str)):
            raise BackendError("unexpected hit location or text")
        expected_text = hit_text[0].rstrip("\r\n")
        if "\n" in expected_text or "\r" in expected_text:
            raise BackendError("multi-line text in search hit")

        loc_line_id = loc.get("line_id")
        if loc_line_id is not None and (
            not isinstance(loc_line_id, str) or not LINE_ID_RE.fullmatch(loc_line_id)
        ):
            raise BackendError("malformed search hit line_id")

        hit_line_id = loc_line_id
        line_meta = hit.get("line")
        if line_meta is not None:
            if not isinstance(line_meta, dict):
                raise BackendError("malformed search hit line metadata")
            meta_loc = line_meta.get("loc")
            if (not isinstance(meta_loc, dict)
                    or meta_loc.get("vault") != h_vault
                    or meta_loc.get("note") != h_note
                    or meta_loc.get("lines") != h_lines
                    or meta_loc.get("checksum") != h_checksum
                    or not isinstance(meta_loc.get("line_id"), str)
                    or not LINE_ID_RE.fullmatch(meta_loc["line_id"])):
                raise BackendError("malformed search hit line loc")
            if hit_line_id is not None and hit_line_id != meta_loc["line_id"]:
                raise BackendError("contradictory search hit line_id")
            hit_line_id = meta_loc["line_id"]

        if hit_line_id is not None and _compute_line_id(expected_text) != hit_line_id:
            raise BackendError("search hit text does not match canonical line_id")

        ref = {
            "vault": h_vault,
            "note": h_note,
            "lines": [h_lines[0], h_lines[0]],
            "checksum": h_checksum,
            "expected_text": expected_text,
        }
        if hit_line_id is not None:
            ref["line_id"] = hit_line_id
        key = (h_vault, h_note, h_lines[0])
        prior = seen.get(key)
        if prior is not None:
            if prior != ref:
                raise BackendError("contradictory duplicate search hit")
            continue
        seen[key] = ref
        refs.append(ref)
    return refs


def _ref_sort_key(ref):
    return (
        ref["vault"],
        ref["note"],
        ref["lines"][0],
        ref.get("line_id", ""),
        ref.get("checksum", ""),
        ref.get("expected_text", ""),
    )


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
        if any(not resolved for resolved, _ in item.supersedes_pointers):
            return False
        if _is_dispatch_log(item.vault, item.note) and item.category == "endorsed":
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
                    or rep.supersedes_pointers != ((True, item.loc["line_id"]),)):
                return False
            if item_endorse:
                rep_withdraw = WITHDRAW_RE.match(rep.text)
                if not rep_withdraw or rep_withdraw.group(1) != item_endorse.group(1):
                    return False

    # Reverse check: every withdrawal must have exactly one well-formed,
    # resolved supersedes pointer to an included verified endorsement for the
    # same plan whose superseded_by points back to it.
    for item in official_items:
        if item.vault == "org" and item.note == "dispatch.md" and item.category == "supersedes":
            m_wd = WITHDRAW_RE.match(item.text)
            if not m_wd:
                return False
            if len(item.supersedes_pointers) != 1:
                return False
            ((resolved, target_id),) = item.supersedes_pointers
            if not resolved:
                return False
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


def _validate_endorsements(plans, dispatch_lines):
    """Tie each endorsement to one proposal by vault, note, line and line_id.

    A line_id alone is equal for equal text, so a copy of an endorsed proposal
    in another vault or note would pass for the original. The target of a
    pointer is the line that the server's index resolved it to, as `links`
    gives it, and the proposal must be that line. Where `read` answers the
    note name of the pointer with another note than the index did, the two
    answers of the server disagree about what the name means: nothing here
    settles that, so no proposal is cleared.
    """
    plan_by_name = {plan: item for item, plan, _ in plans}
    plan_ids = {item.loc["line_id"] for item, _, _ in plans}

    for row in dispatch_lines:
        m_end = ENDORSE_RE.match(row.text)
        if not m_end:
            continue
        proposal = plan_by_name.get(m_end.group(1))
        if proposal is not None:
            if row.endorses_pointers:
                if len(row.endorses_pointers) != 1:
                    return "incomplete_retrieval"
                ((resolved, target_id, target_vault, indexed_note, indexed_line, named_note),) = (
                    row.endorses_pointers
                )
                if not resolved or indexed_note is None or indexed_line is None or named_note is None:
                    return "incomplete_retrieval"
                if named_note != indexed_note:
                    return "ambiguous_alternatives"
                if ((target_vault, indexed_note, indexed_line, target_id)
                        != (proposal.vault, proposal.note, proposal.line, proposal.loc["line_id"])):
                    return "ambiguous_alternatives"
            elif proposal.vault != "org":
                # An endorsement without a pointer names a plan and no line: it
                # is matched by name to an organizational proposal only.
                return "ambiguous_alternatives"
        elif any(entry[1] in plan_ids for entry in row.endorses_pointers):
            return "ambiguous_alternatives"
    return None


def _suggest_impl(launch, args, choice):
    binary, root, who = launch
    expected_chain = _expected_chain_from_who(who)
    command = [binary, "call", "--root", root, *who]
    deadline = time.monotonic() + TIMEOUT_SECONDS

    status_before = _check_status(command, expected_chain, deadline)
    _, readable_vaults, _, _ = status_before

    is_query_mode = "query" in args
    if is_query_mode:
        refs = _search_refs(command, args["query"], args.get("vault"), readable_vaults, deadline)
    else:
        seen = set()
        refs = []
        for item in args["evidence"]:
            key = (item["vault"], item["note"], item["lines"][0])
            if key not in seen:
                seen.add(key)
                refs.append(item)

    # Two-pass verification with shared note-checksum and source-resolution
    # tracking, repeated query search, and pre/post status check.
    note_checksums = {}
    source_resolutions = {}
    allow_missing_ref = not is_query_mode
    pass1 = _read_pass(
        command,
        refs,
        readable_vaults,
        note_checksums,
        source_resolutions,
        deadline,
        allow_missing_ref=allow_missing_ref,
    )
    pass2 = _read_pass(
        command,
        refs,
        readable_vaults,
        note_checksums,
        source_resolutions,
        deadline,
        allow_missing_ref=allow_missing_ref,
    )
    if pass1 != pass2:
        raise BackendError("inconsistent reads across passes")
    if is_query_mode:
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

    endorsement_err = _validate_endorsements(plans, dispatch_lines)
    if endorsement_err is not None:
        return unavailable(endorsement_err, choice, omitted)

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
