"""Read-only verifier for explicit executor-to-receiving project mappings."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "eval"))
import mcp  # noqa: E402

MAX_JSON_BYTES = 65536
MAX_ALIASES = 16
MAX_PROJECTS = 8
MAX_LINK_PAGES = 8

PRINCIPAL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
VAULT_RE = re.compile(r"org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*")
PROJECT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
ALIAS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
OPERATION_RE = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
PERSON_RE = re.compile(r"person:[a-z0-9][A-Za-z0-9-]*")
IDENTITY_RE = re.compile(r"(?:person|agent):[a-z0-9][A-Za-z0-9-]*")
NOTE_PATH_RE = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.md")
LINE_ID_RE = re.compile(r"[0-9a-f]{12}")
CHECKSUM_RE = re.compile(r"sha256:[0-9a-f]{64}")
SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
REF_RE = re.compile(
    r"^(org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*)/"
    r"((?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.md)#\^([0-9a-f]{12})$"
)
APPROVAL_BODY_RE = re.compile(
    r"^Map mapping (?P<mapping_id>[A-Za-z0-9][A-Za-z0-9._-]{0,127}) "
    r"set (?P<alias_set>[A-Za-z0-9_-]+(?:,[A-Za-z0-9_-]+)*) "
    r"dest (?P<dest_alias>[A-Za-z0-9][A-Za-z0-9_-]{0,63}) "
    r"alias (?P<alias>[A-Za-z0-9][A-Za-z0-9_-]{0,63}) "
    r"from (?P<exec>[A-Za-z0-9._-]+:(?:org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*):[A-Za-z0-9_-]+) "
    r"to (?P<recv>[A-Za-z0-9._-]+:(?:org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*):[A-Za-z0-9_-]+) "
    r"for (?P<op>[a-z0-9]+(?:[_-][a-z0-9]+)*) "
    r"citing (?P<source_id>sha256:[0-9a-f]{64})$"
)


class InputError(ValueError):
    """Malformed input file or schema violation."""


class IncompleteError(RuntimeError):
    """Session, protocol, or snapshot could not be verified completely."""


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InputError("duplicate JSON key")
    return result


def reject_constant(_token):
    raise InputError("non-finite JSON number")


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def parse_day(value):
    if not matches(DATE_RE, value):
        raise InputError("expected YYYY-MM-DD date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise InputError("invalid calendar date") from exc
    if parsed.isoformat() != value:
        raise InputError("non-canonical date")
    return parsed


def parse_ref(value):
    if not isinstance(value, str) or len(value) > 512:
        raise InputError("invalid reference")
    match = REF_RE.fullmatch(value)
    if not match:
        raise InputError("invalid reference")
    return match.group(1), match.group(2), match.group(3)


def format_ref(vault, note, line_id):
    return f"{vault}/{note}#^{line_id}"


def parse_scoped_project(value):
    if not isinstance(value, dict) or value.keys() != {"principal", "vault", "project"}:
        raise InputError("invalid scoped project")
    principal, vault, project = value["principal"], value["vault"], value["project"]
    if (not matches(PRINCIPAL_RE, principal)
            or not matches(VAULT_RE, vault)
            or not matches(PROJECT_RE, project)
            or project.lower() == "history"):
        raise InputError("invalid scoped project fields")
    return (principal, vault, project)


def format_scoped_project(scoped):
    principal, vault, project = scoped
    return f"{principal}:{vault}:{project}"


def scoped_project_dict(scoped):
    principal, vault, project = scoped
    return {"principal": principal, "vault": vault, "project": project}


def is_scoped_visible(scoped, server_principal, readable_vaults):
    principal, vault, _ = scoped
    return principal == server_principal and vault in readable_vaults


def parse_projects(value):
    if not isinstance(value, list) or not (1 <= len(value) <= MAX_PROJECTS):
        raise InputError("invalid project list")
    if not all(matches(PROJECT_RE, p) and p.lower() != "history" for p in value):
        raise InputError("invalid project name")
    if len(set(value)) != len(value):
        raise InputError("duplicate project name")
    return tuple(value)


def decode_json_bytes(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_JSON_BYTES:
        raise InputError("input exceeds size limit")
    try:
        data = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError("invalid JSON") from exc
    if not isinstance(data, dict):
        raise InputError("expected JSON object")
    return data


def load_json_file(path):
    file_path = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(file_path, flags)
    except OSError as exc:
        raise InputError("cannot open input file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
            raise InputError("invalid input file")
        with os.fdopen(fd, "rb") as stream:
            fd = None
            raw = stream.read(MAX_JSON_BYTES + 1)
    finally:
        if fd is not None:
            os.close(fd)
    return decode_json_bytes(raw)


def validate_handoff(data):
    keys = {"version", "operation", "request_id", "test_id", "executor", "receiving", "aliases"}
    if not isinstance(data, dict) or data.keys() != keys:
        raise InputError("invalid handoff shape")
    if type(data["version"]) is not int or data["version"] != 1:
        raise InputError("unsupported handoff version")
    if (not matches(OPERATION_RE, data["operation"]) or len(data["operation"]) > 64
            or not matches(SLUG_RE, data["request_id"])
            or not matches(SLUG_RE, data["test_id"])):
        raise InputError("invalid handoff metadata")

    executor = data["executor"]
    if not isinstance(executor, dict) or executor.keys() != {"principal", "vault", "projects"}:
        raise InputError("invalid executor register")
    if not matches(PRINCIPAL_RE, executor["principal"]) or not matches(VAULT_RE, executor["vault"]):
        raise InputError("invalid executor scope")
    exec_projects = parse_projects(executor["projects"])

    receiving = data["receiving"]
    recv_keys = {"principal", "vault", "projects", "request_ref", "destination"}
    if not isinstance(receiving, dict) or receiving.keys() != recv_keys:
        raise InputError("invalid receiving register")
    if not matches(PRINCIPAL_RE, receiving["principal"]) or not matches(VAULT_RE, receiving["vault"]):
        raise InputError("invalid receiving scope")
    recv_projects = parse_projects(receiving["projects"])
    request_ref = parse_ref(receiving["request_ref"])
    destination = parse_scoped_project(receiving["destination"])

    raw_aliases = data["aliases"]
    if not isinstance(raw_aliases, list) or not (1 <= len(raw_aliases) <= MAX_ALIASES):
        raise InputError("invalid handoff aliases")
    alias_keys = {
        "alias", "executor_project", "executor_finding_ref",
        "receiving_project", "receiving_finding_ref",
    }
    aliases = []
    for item in raw_aliases:
        if not isinstance(item, dict) or item.keys() != alias_keys:
            raise InputError("invalid handoff alias item")
        if not matches(ALIAS_RE, item["alias"]):
            raise InputError("invalid alias identifier")
        aliases.append({
            "alias": item["alias"],
            "executor_project": parse_scoped_project(item["executor_project"]),
            "executor_finding_ref": parse_ref(item["executor_finding_ref"]),
            "receiving_project": parse_scoped_project(item["receiving_project"]),
            "receiving_finding_ref": parse_ref(item["receiving_finding_ref"]),
        })

    return {
        "version": 1,
        "operation": data["operation"],
        "request_id": data["request_id"],
        "test_id": data["test_id"],
        "executor": {
            "principal": executor["principal"],
            "vault": executor["vault"],
            "projects": exec_projects,
        },
        "receiving": {
            "principal": receiving["principal"],
            "vault": receiving["vault"],
            "projects": recv_projects,
            "request_ref": request_ref,
            "destination": destination,
        },
        "aliases": aliases,
    }


def validate_mapping(data):
    keys = {
        "version", "mapping_id", "issuer", "allowed_operation",
        "valid_from", "valid_to", "destination", "aliases",
    }
    if not isinstance(data, dict) or data.keys() != keys:
        raise InputError("invalid mapping shape")
    if type(data["version"]) is not int or data["version"] != 1:
        raise InputError("unsupported mapping version")
    if (not matches(SLUG_RE, data["mapping_id"])
            or not matches(PERSON_RE, data["issuer"])
            or not matches(OPERATION_RE, data["allowed_operation"])
            or len(data["allowed_operation"]) > 64):
        raise InputError("invalid mapping metadata")
    start = parse_day(data["valid_from"])
    end = parse_day(data["valid_to"])
    if not (start < end):
        raise InputError("invalid validity interval")

    dest = data["destination"]
    if not isinstance(dest, dict) or dest.keys() != {"alias", "executor_project", "receiving_project"}:
        raise InputError("invalid mapping destination")
    if not matches(ALIAS_RE, dest["alias"]):
        raise InputError("invalid destination alias")
    destination = {
        "alias": dest["alias"],
        "executor_project": parse_scoped_project(dest["executor_project"]),
        "receiving_project": parse_scoped_project(dest["receiving_project"]),
    }

    raw_aliases = data["aliases"]
    if not isinstance(raw_aliases, list) or not (1 <= len(raw_aliases) <= MAX_ALIASES):
        raise InputError("invalid mapping aliases")
    ev_keys = {"vault", "note", "line_id", "checksum", "source_id"}
    aliases = []
    for item in raw_aliases:
        if (not isinstance(item, dict)
                or item.keys() != {"alias", "executor_project", "receiving_project", "evidence"}):
            raise InputError("invalid mapping alias item")
        if not matches(ALIAS_RE, item["alias"]):
            raise InputError("invalid mapping alias identifier")
        ev = item["evidence"]
        if not isinstance(ev, dict) or ev.keys() != ev_keys:
            raise InputError("invalid mapping evidence pin")
        if (not matches(VAULT_RE, ev["vault"])
                or not matches(NOTE_PATH_RE, ev["note"])
                or not matches(LINE_ID_RE, ev["line_id"])
                or not matches(CHECKSUM_RE, ev["checksum"])
                or not matches(CHECKSUM_RE, ev["source_id"])):
            raise InputError("invalid mapping evidence fields")
        aliases.append({
            "alias": item["alias"],
            "executor_project": parse_scoped_project(item["executor_project"]),
            "receiving_project": parse_scoped_project(item["receiving_project"]),
            "evidence": dict(ev),
        })

    return {
        "version": 1,
        "mapping_id": data["mapping_id"],
        "issuer": data["issuer"],
        "allowed_operation": data["allowed_operation"],
        "valid_from": data["valid_from"],
        "valid_to": data["valid_to"],
        "destination": destination,
        "aliases": aliases,
    }


def was_cut(value):
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def note_append_suffix(obs):
    """Rebuild the canonical note_append suffix from detailed observation fields."""
    author = obs["author"]
    actor_name = author["actor"].partition(":")[2]
    parts = [f" #stated (by:{actor_name}@{author['id']} {obs['written']})"]
    for source in obs["sources"]:
        parts.append(f" src:[[{source['target']}]]")
        at = source.get("at")
        if at:
            parts.append((" " if at.startswith("p.") else " @") + at)
    if "unsourced" in obs:
        parts.append(f" (unsourced - owner fiat, {obs['unsourced']})")
    parts.append(f" ({obs['date']})")
    return "".join(parts)


def extract_register_body(obs, raw_line, today):
    """Return ('ok', body), ('unavailable', None), or ('mismatch', None) for a register line."""
    if obs.get("provenance") != "stated":
        return "mismatch", None
    if obs.get("anchors") or obs.get("pointers"):
        return "mismatch", None
    if any(not src.get("resolved") for src in obs.get("sources", [])):
        return "unavailable", None
    obs_date = obs.get("date")
    if not matches(DATE_RE, obs_date):
        return "mismatch", None
    try:
        if parse_day(obs_date) > today:
            return "mismatch", None
    except InputError:
        return "mismatch", None
    category = obs.get("category")
    prefix = f"- [{category}] "
    if not raw_line.startswith(prefix):
        return "mismatch", None
    author = obs.get("author", {})
    if author.get("origin") == "record":
        written = obs.get("written")
        if not matches(DATE_RE, written):
            return "mismatch", None
        try:
            if parse_day(written) > today:
                return "mismatch", None
        except InputError:
            return "mismatch", None
        if not (obs.get("sources") or obs.get("unsourced")):
            return "mismatch", None
        suffix = note_append_suffix(obs)
        if not raw_line.endswith(suffix):
            return "mismatch", None
        return "ok", raw_line[len(prefix):-len(suffix)]
    if author.get("origin") == "implicit":
        if obs.get("sources") or "unsourced" in obs:
            return "mismatch", None
        suffix = f" #stated ({obs_date})"
        if not raw_line.endswith(suffix):
            return "mismatch", None
        return "ok", raw_line[len(prefix):-len(suffix)]
    return "mismatch", None


def read_status(server, expected_chain):
    ok, body, _ = server.call("status", {})
    if not ok or mcp.check("status", {}, ok, body) or was_cut(body):
        raise IncompleteError("status check failed")
    info = body.get("server")
    skipped = body.get("vault", {}).get("skipped")
    if (not isinstance(info, dict) or "config_error" in info
            or info.get("chain") != expected_chain
            or skipped != {"oversize": 0, "unreadable": 0}):
        raise IncompleteError("unverified server state")
    principal = info.get("principal")
    identity_trust = info.get("identity_trust")
    reads = info.get("vaults")
    writes = info.get("write_vaults")
    if (not matches(PRINCIPAL_RE, principal)
            or identity_trust not in ("local", "credential")
            or not isinstance(reads, list) or not isinstance(writes, list)
            or not all(isinstance(v, str) and v for v in reads + writes)
            or not set(writes).issubset(reads)):
        raise IncompleteError("invalid status scope")
    status_info = {
        "principal": principal,
        "caller_chain": list(info["chain"]),
        "identity_trust": identity_trust,
        "readable_vaults": sorted(reads),
        "writable_vaults": sorted(writes),
    }
    return status_info, body


def read_note_and_links(server, vault, note, cache):
    """Read a complete detailed note and all its direct relations within one vault."""
    key = (vault, note)
    if key in cache:
        return cache[key]
    read_args = {"vault": vault, "note": note, "verbosity": "detailed", "max_lines": 2000}
    ok, body, _ = server.call("read", read_args)
    if not ok:
        result = ("unavailable", None)
        cache[key] = result
        return result
    if (mcp.check("read", read_args, ok, body)
            or body.get("truncated") is not False
            or "next" in body
            or was_cut(body)
            or body.get("vaults") != [vault]
            or body.get("loc", {}).get("vault") != vault
            or body.get("loc", {}).get("note") != note
            or body.get("drift")
            or "lines" not in body
            or "sha256:" + sha256_hex(body["text"]) != body["loc"].get("checksum")):
        result = ("incomplete", None)
        cache[key] = result
        return result

    raw_lines = body["text"].replace("\r\n", "\n").split("\n")
    obs_by_line = {}
    expected_superseded = []
    for obs in body["lines"]:
        loc = obs["loc"]
        start, end = loc["lines"]
        if (loc["vault"] != vault or loc["note"] != note
                or loc["checksum"] != body["loc"]["checksum"]
                or not (1 <= start == end <= len(raw_lines))
                or not raw_lines[start - 1].startswith("- ")
                or sha256_hex(raw_lines[start - 1][2:])[:12] != loc["line_id"]):
            result = ("incomplete", None)
            cache[key] = result
            return result
        obs_by_line[start] = (obs, raw_lines[start - 1])
        if obs.get("superseded_by"):
            expected_superseded.append({"line": start, "by": obs["superseded_by"]})

    # Cross-check top-level superseded summary against per-line superseded_by metadata.
    if body.get("superseded", []) != expected_superseded:
        result = ("incomplete", None)
        cache[key] = result
        return result

    edges = []
    link_args = {
        "vault": vault, "note": note, "direction": "both",
        "kind": ["relation"], "depth": 1, "limit": 100,
    }
    for _ in range(MAX_LINK_PAGES):
        ok_l, page, _ = server.call("links", link_args)
        if (not ok_l or mcp.check("links", link_args, ok_l, page)
                or was_cut(page)
                or vault not in page.get("vaults", [])
                or not isinstance(page.get("edges"), list)):
            result = ("incomplete", None)
            cache[key] = result
            return result
        edges.extend(page["edges"])
        if page.get("more") is False:
            break
        cursor = page.get("cursor")
        if not cursor:
            result = ("incomplete", None)
            cache[key] = result
            return result
        link_args = dict(link_args, cursor=cursor)
    else:
        result = ("incomplete", None)
        cache[key] = result
        return result

    note_data = {
        "checksum": body["loc"]["checksum"],
        "raw_lines": raw_lines,
        "lines": body["lines"],
        "obs_by_line": obs_by_line,
        "superseded": body.get("superseded", []),
        "edges": edges,
    }
    result = ("ok", note_data)
    cache[key] = result
    return result


def loc_identity(item):
    if not isinstance(item, dict):
        return None
    return (item.get("vault"), item.get("note"), item.get("line_id"))


def line_relations(note_data, obs):
    """Return incoming supersedes, incoming contradicts, and outgoing src edges for obs.

    Matches stable (vault, note, line_id) first and returns None (incomplete) if any
    matching edge carries inconsistent location metadata (such as a stale checksum).
    """
    loc = obs["loc"]
    target_id = loc_identity(loc)
    supersedes, contradicts, sources = [], [], []
    for edge in note_data["edges"]:
        if edge.get("kind") != "relation" or edge.get("depth") != 1:
            continue
        name = edge.get("name")
        if name == "src" and loc_identity(edge.get("from")) == target_id:
            if edge.get("from") != loc:
                return None
            sources.append(edge["to"])
        if name in ("supersedes", "contradicts") and loc_identity(edge.get("to")) == target_id:
            if edge.get("to") != loc:
                return None
            if name == "supersedes":
                supersedes.append(edge["from"])
            else:
                contradicts.append(edge["from"])
    sup_key = lambda item: (item.get("vault", ""), item.get("note", ""), item.get("line_id", ""))
    reported_sup = obs.get("superseded_by", [])
    if sorted(supersedes, key=sup_key) != sorted(reported_sup, key=sup_key):
        return None
    return supersedes, contradicts, sources


def inspect_source_doc(server, vault, src_loc, source_cache):
    """Read a complete source note, verify its SHA-256 checksum, and check edge consistency."""
    key = (vault, src_loc["note"])
    expected_checksum = src_loc.get("checksum")
    if key in source_cache:
        cached_state, cached_checksum = source_cache[key]
        if cached_state != "ok":
            return cached_state, None
        if cached_checksum != expected_checksum:
            return "incomplete", None
        return cached_state, cached_checksum

    args = {"vault": vault, "note": src_loc["note"], "max_lines": 2000}
    ok, body, _ = server.call("read", args)
    if not ok:
        result = ("unavailable", None)
        source_cache[key] = result
        return result
    if (mcp.check("read", args, ok, body)
            or body.get("truncated") is not False
            or "next" in body
            or was_cut(body)
            or body.get("drift")
            or body.get("vaults") != [vault]
            or body.get("loc", {}).get("vault") != vault
            or body.get("loc", {}).get("note") != src_loc["note"]
            or "sha256:" + sha256_hex(body["text"]) != body["loc"].get("checksum")):
        result = ("incomplete", None)
        source_cache[key] = result
        return result

    verified_checksum = body["loc"]["checksum"]
    source_cache[key] = ("ok", verified_checksum)
    if verified_checksum != expected_checksum:
        return "incomplete", None
    return "ok", verified_checksum


def verify_register(server, reg_cfg, readable_vaults, server_principal, today,
                    note_cache, *, request_check=None):
    """Verify an exploration register's [scope], [project], [finding], and optional [request]."""
    vault = reg_cfg["vault"]
    principal = reg_cfg["principal"]
    projects = reg_cfg["projects"]
    if principal != server_principal or vault not in readable_vaults:
        return {"status": "unknown", "reason": "unavailable"}, {}, None

    if request_check is not None:
        req_vault, req_note, _ = request_check["request_ref"]
        if req_vault not in readable_vaults:
            return {"status": "unknown", "reason": "unavailable"}, {}, None
        if req_vault != vault or req_note != "exploration/history.md":
            return {"status": "rejected", "reason": "register_mismatch"}, {}, None

    state, history_note = read_note_and_links(server, vault, "exploration/history.md", note_cache)
    if state != "ok":
        return {"status": "unknown", "reason": state}, {}, None
    if not history_note["raw_lines"] or history_note["raw_lines"][0] != "# history":
        return {"status": "rejected", "reason": "register_mismatch"}, {}, None
    if not history_note["lines"]:
        return {"status": "unknown", "reason": "unavailable"}, {}, None

    first_obs = history_note["lines"][0]
    first_num = first_obs["loc"]["lines"][0]
    first_raw = history_note["raw_lines"][first_num - 1]
    rels = line_relations(history_note, first_obs)
    if rels is None:
        return {"status": "unknown", "reason": "incomplete"}, {}, None
    sup, contra, _ = rels
    if contra:
        return {"status": "unknown", "reason": "disputed"}, {}, None
    if sup or first_obs["category"] != "scope":
        return {"status": "rejected", "reason": "register_mismatch"}, {}, None
    scope_state, scope_body = extract_register_body(first_obs, first_raw, today)
    if scope_state == "unavailable":
        return {"status": "unknown", "reason": "unavailable"}, {}, None
    if scope_state != "ok" or sorted(scope_body.split()) != sorted(projects):
        return {"status": "rejected", "reason": "register_mismatch"}, {}, None
    scope_ref = format_ref(vault, "exploration/history.md", first_obs["loc"]["line_id"])

    request_ref_str = None
    request_evidence_refs = None
    if request_check is not None:
        req_vault, req_note, req_line_id = request_check["request_ref"]
        matches_req = [
            obs for obs in history_note["lines"] if obs["loc"]["line_id"] == req_line_id
        ]
        if not matches_req:
            return {"status": "unknown", "reason": "unavailable"}, {}, None
        if len(matches_req) != 1:
            return {"status": "unknown", "reason": "incomplete"}, {}, None
        req_obs = matches_req[0]
        req_rels = line_relations(history_note, req_obs)
        if req_rels is None:
            return {"status": "unknown", "reason": "incomplete"}, {}, None
        req_sup, req_contra, _ = req_rels
        if req_contra:
            return {"status": "unknown", "reason": "disputed"}, {}, None
        if req_sup or req_obs["category"] != "request":
            return {"status": "rejected", "reason": "register_mismatch"}, {}, None
        req_raw = history_note["raw_lines"][req_obs["loc"]["lines"][0] - 1]
        req_state, req_body = extract_register_body(req_obs, req_raw, today)
        if req_state == "unavailable":
            return {"status": "unknown", "reason": "unavailable"}, {}, None
        if req_state != "ok":
            return {"status": "rejected", "reason": "register_mismatch"}, {}, None
        try:
            payload = decode_json_bytes(req_body.encode("utf-8"))
        except InputError:
            return {"status": "rejected", "reason": "register_mismatch"}, {}, None
        ev_refs = payload.get("evidence_refs")
        if (type(payload.get("version")) is not int or payload.get("version") != 1
                or payload.get("id") != request_check["request_id"]
                or payload.get("test_id") != request_check["test_id"]
                or not isinstance(ev_refs, list)
                or not all(isinstance(r, str) for r in ev_refs)):
            return {"status": "rejected", "reason": "register_mismatch"}, {}, None
        request_evidence_refs = frozenset(ev_refs)
        if request_check["all_handoff_rows_visible"]:
            if sorted(ev_refs) != sorted(request_check["expected_evidence_refs"]):
                return {"status": "rejected", "reason": "register_mismatch"}, {}, request_evidence_refs
        request_ref_str = format_ref(req_vault, req_note, req_line_id)

    findings = {}
    for project in projects:
        note_path = f"exploration/{project}.md"
        p_state, p_note = read_note_and_links(server, vault, note_path, note_cache)
        if p_state != "ok":
            return {"status": "unknown", "reason": p_state}, {}, request_evidence_refs
        if not p_note["raw_lines"] or p_note["raw_lines"][0] != f"# {project}":
            return {"status": "rejected", "reason": "register_mismatch"}, {}, request_evidence_refs
        if not p_note["lines"]:
            return {"status": "unknown", "reason": "unavailable"}, {}, request_evidence_refs

        marker = p_note["lines"][0]
        m_rels = line_relations(p_note, marker)
        if m_rels is None:
            return {"status": "unknown", "reason": "incomplete"}, {}, request_evidence_refs
        m_sup, m_contra, _ = m_rels
        if m_contra:
            return {"status": "unknown", "reason": "disputed"}, {}, request_evidence_refs
        marker_raw = p_note["raw_lines"][marker["loc"]["lines"][0] - 1]
        marker_state, marker_body = extract_register_body(marker, marker_raw, today)
        if marker_state == "unavailable":
            return {"status": "unknown", "reason": "unavailable"}, {}, request_evidence_refs
        if m_sup or marker["category"] != "project" or marker_state != "ok" or marker_body != project:
            return {"status": "rejected", "reason": "register_mismatch"}, {}, request_evidence_refs

        counts = Counter(obs["loc"]["line_id"] for obs in p_note["lines"])
        for obs in p_note["lines"][1:]:
            lid = obs["loc"]["line_id"]
            ref_key = (vault, note_path, lid)
            if counts[lid] != 1:
                findings[ref_key] = {"status": "unknown", "reason": "incomplete"}
                continue
            f_rels = line_relations(p_note, obs)
            if f_rels is None:
                findings[ref_key] = {"status": "unknown", "reason": "incomplete"}
                continue
            f_sup, f_contra, _ = f_rels
            if f_contra:
                findings[ref_key] = {"status": "unknown", "reason": "disputed"}
                continue
            if f_sup:
                findings[ref_key] = {"status": "rejected", "reason": "register_mismatch"}
                continue
            if obs["category"] != "finding":
                findings[ref_key] = {"status": "rejected", "reason": "register_mismatch"}
                continue
            f_raw = p_note["raw_lines"][obs["loc"]["lines"][0] - 1]
            f_state, f_body = extract_register_body(obs, f_raw, today)
            if f_state == "unavailable":
                findings[ref_key] = {"status": "unknown", "reason": "unavailable"}
                continue
            if f_state != "ok":
                findings[ref_key] = {"status": "rejected", "reason": "register_mismatch"}
                continue
            parts = f_body.split()
            if len(parts) != 3 or not re.fullmatch(r"[0-9]+", parts[0]):
                findings[ref_key] = {"status": "rejected", "reason": "register_mismatch"}
                continue
            findings[ref_key] = {
                "status": "ok",
                "seq": int(parts[0]),
                "trigger": parts[1],
                "symptom": parts[2],
            }

    reg_report = {
        "status": "verified",
        "principal": principal,
        "vault": vault,
        "scope_ref": scope_ref,
        "projects": sorted(projects),
    }
    if request_ref_str is not None:
        reg_report["request_ref"] = request_ref_str
    return reg_report, findings, request_evidence_refs


def find_visible_ambiguities(visible_handoff_aliases, visible_mapping_aliases):
    """Detect duplicate, many-to-one, and one-to-many conflicts strictly among visible rows."""
    ambiguous = set()

    def check_table(entries, key_fns):
        for key_fn in key_fns:
            groups = {}
            for entry in entries:
                groups.setdefault(key_fn(entry), []).append(entry)
            for group in groups.values():
                if len(group) > 1:
                    ambiguous.update(item["alias"] for item in group)

    check_table(visible_handoff_aliases, [
        lambda e: ("alias", e["alias"]),
        lambda e: ("exec", e["executor_project"]),
        lambda e: ("recv", e["receiving_project"]),
        lambda e: ("exec_ref", e["executor_finding_ref"]),
        lambda e: ("recv_ref", e["receiving_finding_ref"]),
    ])
    check_table(visible_mapping_aliases, [
        lambda e: ("alias", e["alias"]),
        lambda e: ("exec", e["executor_project"]),
        lambda e: ("recv", e["receiving_project"]),
    ])
    return ambiguous


def verify_approval_evidence(server, m_alias, mapping, expected_op, expected_alias_set,
                             today, note_cache, source_cache):
    """Verify the Exograph observation and cited source backing one alias mapping."""
    ev = m_alias["evidence"]
    ev_vault, ev_note, ev_line_id = ev["vault"], ev["note"], ev["line_id"]
    state, note_data = read_note_and_links(server, ev_vault, ev_note, note_cache)
    if state != "ok":
        return {"status": "unknown", "reason": state}

    matched = [obs for obs in note_data["lines"] if obs["loc"]["line_id"] == ev_line_id]
    if len(matched) > 1:
        return {"status": "unknown", "reason": "incomplete"}
    if not matched:
        return {"status": "unknown", "reason": "unavailable"}

    obs = matched[0]
    rels = line_relations(note_data, obs)
    if rels is None:
        return {"status": "unknown", "reason": "incomplete"}
    supersedes, contradicts, src_locs = rels

    # Check dispute before checksum drift so an in-note contradiction cannot be masked as rejected.
    if contradicts:
        return {"status": "unknown", "reason": "disputed"}

    if note_data["checksum"] != ev["checksum"]:
        return {"status": "rejected", "reason": "checksum_mismatch"}

    ev_ref = format_ref(ev_vault, ev_note, ev_line_id)
    if supersedes:
        revoked_by = sorted(
            format_ref(loc["vault"], loc["note"], loc["line_id"])
            for loc in supersedes
            if "line_id" in loc
        )
        return {
            "status": "rejected",
            "reason": "revoked",
            "evidence": {
                "ref": ev_ref,
                "checksum": note_data["checksum"],
                "revoked_by": revoked_by,
            },
        }

    author = obs.get("author", {})
    if (obs.get("category") != "approval"
            or obs.get("provenance") != "stated"
            or author.get("origin") != "record"
            or author.get("kind") != "human"
            or author.get("actor") != mapping["issuer"]
            or author.get("chain") != [mapping["issuer"]]):
        return {"status": "rejected", "reason": "issuer_mismatch"}

    if (obs.get("anchors") or obs.get("pointers")
            or "unsourced" in obs or len(obs.get("sources", [])) != 1):
        return {"status": "rejected", "reason": "evidence_mismatch"}
    if not obs["sources"][0].get("resolved"):
        return {"status": "unknown", "reason": "unavailable"}
    if len(src_locs) != 1 or src_locs[0].get("vault") != ev_vault:
        return {"status": "unknown", "reason": "incomplete"}

    src_loc = src_locs[0]
    src_state, src_checksum = inspect_source_doc(server, ev_vault, src_loc, source_cache)
    if src_state != "ok":
        return {"status": "unknown", "reason": src_state}
    if src_checksum != ev["source_id"]:
        return {"status": "rejected", "reason": "source_mismatch"}

    written = obs.get("written")
    obs_date = obs.get("date")
    valid = obs.get("valid", {})
    if (not matches(DATE_RE, written) or not matches(DATE_RE, obs_date)
            or not matches(DATE_RE, valid.get("from")) or not matches(DATE_RE, valid.get("to"))):
        return {"status": "rejected", "reason": "interval_mismatch"}
    try:
        written_day = parse_day(written)
        stated_day = parse_day(obs_date)
        v_from = parse_day(valid["from"])
        v_to = parse_day(valid["to"])
    except InputError:
        return {"status": "rejected", "reason": "interval_mismatch"}
    if written_day > today or stated_day > today:
        return {"status": "rejected", "reason": "evidence_mismatch"}
    if not (v_from < v_to) or (valid["from"], valid["to"]) != (mapping["valid_from"], mapping["valid_to"]):
        return {"status": "rejected", "reason": "interval_mismatch"}

    raw_line = note_data["raw_lines"][obs["loc"]["lines"][0] - 1]
    suffix = note_append_suffix(obs)
    prefix = f"- [approval] @effective[{valid['from']},{valid['to']}) "
    if not (raw_line.startswith(prefix) and raw_line.endswith(suffix)):
        return {"status": "rejected", "reason": "evidence_mismatch"}
    statement = raw_line[len(prefix):-len(suffix)]
    parsed = APPROVAL_BODY_RE.fullmatch(statement)
    if not parsed:
        return {"status": "rejected", "reason": "evidence_mismatch"}
    if parsed.group("mapping_id") != mapping["mapping_id"]:
        return {"status": "rejected", "reason": "evidence_mismatch"}
    if parsed.group("op") != expected_op:
        return {"status": "rejected", "reason": "operation_mismatch"}
    if parsed.group("source_id") != src_checksum:
        return {"status": "rejected", "reason": "source_mismatch"}
    expected_exec = format_scoped_project(m_alias["executor_project"])
    expected_recv = format_scoped_project(m_alias["receiving_project"])
    if (parsed.group("alias") != m_alias["alias"]
            or parsed.group("exec") != expected_exec
            or parsed.group("recv") != expected_recv
            or parsed.group("alias_set") != expected_alias_set):
        return {"status": "rejected", "reason": "endpoint_mismatch"}

    approved_dest_alias = parsed.group("dest_alias")
    evidence_report = {
        "ref": ev_ref,
        "checksum": note_data["checksum"],
        "author": author["actor"],
        "provenance": obs["provenance"],
        "valid_from": valid["from"],
        "valid_to": valid["to"],
        "approved_destination_alias": approved_dest_alias,
        "source": {
            "ref": f"{src_loc['vault']}/{src_loc['note']}",
            "checksum": src_checksum,
        },
    }
    if today < v_from:
        return {"status": "rejected", "reason": "not_yet_valid", "evidence": evidence_report}
    if today >= v_to:
        return {"status": "rejected", "reason": "expired", "evidence": evidence_report}

    return {
        "status": "supported",
        "approved_dest_alias": approved_dest_alias,
        "evidence": evidence_report,
    }


def run_pass(server, expected_chain, handoff, mapping, today):
    """Execute one complete read-only verification pass and return (report, snapshot_key)."""
    status_info, status_body = read_status(server, expected_chain)
    readable_vaults = set(status_info["readable_vaults"])
    server_principal = status_info["principal"]
    note_cache = {}
    source_cache = {}

    def handoff_row_visible(row):
        return (is_scoped_visible(row["executor_project"], server_principal, readable_vaults)
                and is_scoped_visible(row["receiving_project"], server_principal, readable_vaults)
                and row["executor_finding_ref"][0] in readable_vaults
                and row["receiving_finding_ref"][0] in readable_vaults)

    def mapping_row_visible(row):
        return (is_scoped_visible(row["executor_project"], server_principal, readable_vaults)
                and is_scoped_visible(row["receiving_project"], server_principal, readable_vaults)
                and row["evidence"]["vault"] in readable_vaults)

    handoff_by_alias = {}
    for row in handoff["aliases"]:
        handoff_by_alias.setdefault(row["alias"], []).append(row)
    mapping_by_alias = {}
    for entry in mapping["aliases"]:
        mapping_by_alias.setdefault(entry["alias"], []).append(entry)

    all_handoff_rows_visible = all(handoff_row_visible(row) for row in handoff["aliases"])
    exec_reg, exec_findings, _ = verify_register(
        server, handoff["executor"], readable_vaults, server_principal, today, note_cache
    )
    recv_reg, recv_findings, request_evidence_refs = verify_register(
        server, handoff["receiving"], readable_vaults, server_principal, today, note_cache,
        request_check={
            "request_ref": handoff["receiving"]["request_ref"],
            "request_id": handoff["request_id"],
            "test_id": handoff["test_id"],
            "all_handoff_rows_visible": all_handoff_rows_visible,
            "expected_evidence_refs": [
                format_ref(*a["receiving_finding_ref"]) for a in handoff["aliases"]
            ],
        },
    )

    # Determine per-row visibility BEFORE any endpoint-value grouping to prevent oracles.
    visible_handoff_rows = [
        row for row in handoff["aliases"]
        if all(handoff_row_visible(peer) for peer in handoff_by_alias[row["alias"]])
    ]
    visible_mapping_rows = [
        row for row in mapping["aliases"]
        if all(mapping_row_visible(peer) for peer in mapping_by_alias[row["alias"]])
    ]
    has_hidden_mapping_row = len(visible_mapping_rows) < len(mapping["aliases"])

    ambiguous_aliases = find_visible_ambiguities(visible_handoff_rows, visible_mapping_rows)
    handoff_alias_ids = {row["alias"] for row in handoff["aliases"]}
    extra_visible_mapping_rows = [
        row for row in visible_mapping_rows if row["alias"] not in handoff_alias_ids
    ]
    expected_alias_set = ",".join(sorted(a["alias"] for a in mapping["aliases"]))

    alias_results = []
    evidenced_dest_votes = {}

    for h_alias in handoff["aliases"]:
        alias_id = h_alias["alias"]
        m_entries = mapping_by_alias.get(alias_id, [])
        m_alias = m_entries[0] if len(m_entries) == 1 else None

        if (any(not handoff_row_visible(peer) for peer in handoff_by_alias[alias_id])
                or any(not mapping_row_visible(e) for e in m_entries)):
            alias_results.append({
                "alias": alias_id,
                "status": "unknown",
                "reason": "unavailable",
            })
            continue

        visible_base = {
            "alias": alias_id,
            "executor_project": scoped_project_dict(h_alias["executor_project"]),
            "executor_finding_ref": format_ref(*h_alias["executor_finding_ref"]),
            "receiving_project": scoped_project_dict(h_alias["receiving_project"]),
            "receiving_finding_ref": format_ref(*h_alias["receiving_finding_ref"]),
        }

        if alias_id in ambiguous_aliases:
            alias_results.append({**visible_base, "status": "rejected", "reason": "ambiguous_alias"})
            continue

        if m_alias is None:
            alias_results.append({**visible_base, "status": "rejected", "reason": "unmapped_alias"})
            continue

        if mapping["allowed_operation"] != handoff["operation"]:
            alias_results.append({
                **visible_base, "status": "rejected", "reason": "operation_mismatch",
            })
            continue

        exec_scope = (handoff["executor"]["principal"], handoff["executor"]["vault"])
        recv_scope = (handoff["receiving"]["principal"], handoff["receiving"]["vault"])
        ef_vault, ef_note, _ = h_alias["executor_finding_ref"]
        rf_vault, rf_note, _ = h_alias["receiving_finding_ref"]
        if (h_alias["executor_project"] != m_alias["executor_project"]
                or h_alias["receiving_project"] != m_alias["receiving_project"]
                or h_alias["executor_project"][:2] != exec_scope
                or h_alias["executor_project"][2] not in handoff["executor"]["projects"]
                or h_alias["receiving_project"][:2] != recv_scope
                or h_alias["receiving_project"][2] not in handoff["receiving"]["projects"]
                or (ef_vault, ef_note) != (
                    handoff["executor"]["vault"],
                    f"exploration/{h_alias['executor_project'][2]}.md",
                )
                or (rf_vault, rf_note) != (
                    handoff["receiving"]["vault"],
                    f"exploration/{h_alias['receiving_project'][2]}.md",
                )):
            alias_results.append({
                **visible_base, "status": "rejected", "reason": "endpoint_mismatch",
            })
            continue

        if exec_reg["status"] == "unknown":
            alias_results.append({
                "alias": alias_id, "status": "unknown", "reason": exec_reg["reason"],
            })
            continue
        if recv_reg["status"] == "unknown":
            alias_results.append({
                "alias": alias_id, "status": "unknown", "reason": recv_reg["reason"],
            })
            continue
        if exec_reg["status"] == "rejected" or recv_reg["status"] == "rejected":
            alias_results.append({
                **visible_base, "status": "rejected", "reason": "register_mismatch",
            })
            continue

        if (request_evidence_refs is None
                or format_ref(*h_alias["receiving_finding_ref"]) not in request_evidence_refs):
            alias_results.append({
                **visible_base, "status": "rejected", "reason": "register_mismatch",
            })
            continue

        ef_info = exec_findings.get(h_alias["executor_finding_ref"])
        rf_info = recv_findings.get(h_alias["receiving_finding_ref"])
        if ef_info is None or rf_info is None:
            alias_results.append({
                **visible_base, "status": "unknown", "reason": "unavailable",
            })
            continue
        if ef_info["status"] == "unknown":
            alias_results.append({
                **visible_base, "status": "unknown", "reason": ef_info["reason"],
            })
            continue
        if rf_info["status"] == "unknown":
            alias_results.append({
                **visible_base, "status": "unknown", "reason": rf_info["reason"],
            })
            continue
        if (ef_info["status"] != "ok" or rf_info["status"] != "ok"
                or ef_info["trigger"] != handoff["test_id"]
                or rf_info["trigger"] != handoff["test_id"]):
            alias_results.append({
                **visible_base, "status": "rejected", "reason": "register_mismatch",
            })
            continue

        ev_result = verify_approval_evidence(
            server, m_alias, mapping, handoff["operation"], expected_alias_set,
            today, note_cache, source_cache,
        )
        if ev_result["status"] == "unknown":
            alias_results.append({
                **visible_base, "status": "unknown", "reason": ev_result["reason"],
            })
            continue
        if ev_result["status"] == "rejected":
            entry_out = {**visible_base, "status": "rejected", "reason": ev_result["reason"]}
            if "evidence" in ev_result:
                entry_out["evidence"] = ev_result["evidence"]
            alias_results.append(entry_out)
            continue

        voted_dest = ev_result["approved_dest_alias"]
        evidenced_dest_votes[alias_id] = voted_dest
        alias_results.append({
            **visible_base,
            "status": "supported",
            "is_destination": voted_dest == alias_id,
            "evidence": ev_result["evidence"],
        })

    # Destination verification (require principal + vault visibility before echoing anything).
    dest_alias_id = mapping["destination"]["alias"]
    dest_m_entries = mapping_by_alias.get(dest_alias_id, [])
    dest_visible = (
        is_scoped_visible(handoff["receiving"]["destination"], server_principal, readable_vaults)
        and is_scoped_visible(mapping["destination"]["executor_project"], server_principal, readable_vaults)
        and is_scoped_visible(mapping["destination"]["receiving_project"], server_principal, readable_vaults)
        and all(mapping_row_visible(e) for e in dest_m_entries)
    )
    alias_by_id = {row["alias"]: row for row in alias_results}

    if not dest_visible or recv_reg["status"] == "unknown" or exec_reg["status"] == "unknown":
        dest_result = {"status": "unknown", "reason": "unavailable"}
    else:
        proposed_dest = handoff["receiving"]["destination"]
        claimed_dest = mapping["destination"]["receiving_project"]
        claimed_exec = mapping["destination"]["executor_project"]
        dest_alias_row = alias_by_id.get(dest_alias_id)
        unique_votes = set(evidenced_dest_votes.values())
        evidenced_dest_row = None
        if len(unique_votes) == 1:
            sole_dest_alias = next(iter(unique_votes))
            candidate = alias_by_id.get(sole_dest_alias)
            if candidate is not None and candidate["status"] == "supported":
                evidenced_dest_row = candidate

        def dest_mismatch_report():
            out = {
                "alias": dest_alias_id,
                "executor_project": scoped_project_dict(claimed_exec),
                "receiving_project": scoped_project_dict(proposed_dest),
                "claimed_receiving_project": scoped_project_dict(claimed_dest),
                "proposed_receiving_project": scoped_project_dict(proposed_dest),
                "status": "rejected",
                "reason": "destination_mismatch",
            }
            if evidenced_dest_row is not None:
                out["evidenced_receiving_project"] = evidenced_dest_row["receiving_project"]
            return out

        dest_base = {
            "alias": dest_alias_id,
            "executor_project": scoped_project_dict(claimed_exec),
            "receiving_project": scoped_project_dict(proposed_dest),
        }
        if dest_alias_row is None:
            dest_result = dest_mismatch_report()
        elif dest_alias_row["status"] == "unknown":
            dest_result = {"status": "unknown", "reason": dest_alias_row["reason"]}
        elif (proposed_dest != claimed_dest
              or proposed_dest[:2] != (handoff["receiving"]["principal"], handoff["receiving"]["vault"])
              or proposed_dest[2] not in handoff["receiving"]["projects"]):
            dest_result = dest_mismatch_report()
        elif dest_alias_row["status"] == "rejected":
            dest_result = {**dest_base, "status": "rejected", "reason": dest_alias_row["reason"]}
        elif (len(dest_m_entries) != 1
              or dest_m_entries[0]["executor_project"] != claimed_exec
              or dest_m_entries[0]["receiving_project"] != claimed_dest
              or unique_votes != {dest_alias_id}):
            dest_result = dest_mismatch_report()
        else:
            dest_result = {**dest_base, "status": "supported"}

    supported_aliases = [row["alias"] for row in alias_results if row["status"] == "supported"]
    rejected_aliases = [row["alias"] for row in alias_results if row["status"] == "rejected"]
    unknown_aliases = [row["alias"] for row in alias_results if row["status"] == "unknown"]

    # Require exact alias-set correspondence: unreferenced mapping rows cannot pass unchecked.
    extra_states = []
    if has_hidden_mapping_row:
        extra_states.append({"status": "unknown", "reason": "unavailable"})
    for extra_row in extra_visible_mapping_rows:
        if extra_row["alias"] in ambiguous_aliases:
            extra_states.append({"status": "rejected", "reason": "ambiguous_alias"})
        else:
            extra_states.append({"status": "rejected", "reason": "endpoint_mismatch"})

    all_states = [exec_reg, recv_reg, dest_result, *alias_results, *extra_states]
    if any(item["status"] == "unknown" for item in all_states):
        overall_status = "unknown"
        coverage = "incomplete"
        reasons = sorted({item["reason"] for item in all_states if item["status"] == "unknown"})
    elif any(item["status"] == "rejected" for item in all_states):
        overall_status = "rejected"
        coverage = "complete"
        reasons = sorted({item["reason"] for item in all_states if item["status"] == "rejected"})
    else:
        overall_status = "verified"
        coverage = "complete"
        reasons = []

    mapping_evidence = {
        "supported_aliases": supported_aliases,
        "rejected_aliases": rejected_aliases,
        "unknown_aliases": unknown_aliases,
        "destination": dest_result,
        "aliases": alias_results,
        "registers": {
            "executor": exec_reg,
            "receiving": recv_reg,
        },
    }
    all_mapping_visible = (
        not has_hidden_mapping_row
        and is_scoped_visible(mapping["destination"]["executor_project"], server_principal, readable_vaults)
        and is_scoped_visible(mapping["destination"]["receiving_project"], server_principal, readable_vaults)
    )
    if all_mapping_visible:
        mapping_evidence.update({
            "mapping_id": mapping["mapping_id"],
            "issuer": mapping["issuer"],
            "allowed_operation": mapping["allowed_operation"],
            "valid_from": mapping["valid_from"],
            "valid_to": mapping["valid_to"],
        })
    if recv_reg["status"] != "unknown":
        mapping_evidence["request_id"] = handoff["request_id"]
    if exec_reg["status"] != "unknown" and recv_reg["status"] != "unknown":
        mapping_evidence["test_id"] = handoff["test_id"]
        mapping_evidence["proposed_operation"] = handoff["operation"]

    report = {
        "version": 1,
        "status": overall_status,
        "coverage": coverage,
        "reasons": reasons,
        "mapping_evidence": mapping_evidence,
        "access_rights": {
            **status_info,
            "grants_access": False,
            "note": (
                "Observed read-only session visibility from status. "
                "A verified mapping grants no vault access or sharing rights."
            ),
        },
        "execution_permission": {
            "authorized": False,
            "grant_created": False,
            "allowed_operation": mapping["allowed_operation"] if overall_status == "verified" else None,
            "note": (
                "Read-only mapping verification only. "
                "Obtain independent sharing and execution authorization separately."
            ),
        },
    }

    snapshot_key = {
        "status": status_body,
        "notes": sorted(
            (vault, note, state, None if data is None else (data["checksum"], data["edges"]))
            for (vault, note), (state, data) in note_cache.items()
        ),
        "sources": sorted(
            (vault, note, state, digest)
            for (vault, note), (state, digest) in source_cache.items()
        ),
    }
    return report, snapshot_key


def unknown_report(reason="unavailable"):
    return {
        "version": 1,
        "status": "unknown",
        "coverage": "incomplete",
        "reasons": [reason],
        "mapping_evidence": {
            "supported_aliases": [],
            "rejected_aliases": [],
            "unknown_aliases": [],
            "destination": {"status": "unknown", "reason": reason},
            "aliases": [],
            "registers": {
                "executor": {"status": "unknown", "reason": reason},
                "receiving": {"status": "unknown", "reason": reason},
            },
        },
        "access_rights": {
            "grants_access": False,
            "note": (
                "Session visibility could not be verified. "
                "No vault access or sharing rights were granted."
            ),
        },
        "execution_permission": {
            "authorized": False,
            "grant_created": False,
            "allowed_operation": None,
            "note": (
                "Read-only mapping verification only. "
                "Obtain independent sharing and execution authorization separately."
            ),
        },
    }


def verify(binary, root, actor, handoff_data, mapping_data, *, owners=(), today=None):
    """Run two read-only verification passes over a fresh Exograph stdio session."""
    if not matches(IDENTITY_RE, actor) or not all(matches(IDENTITY_RE, o) for o in owners):
        return unknown_report("invalid_input")
    try:
        handoff = validate_handoff(handoff_data)
        mapping = validate_mapping(mapping_data)
    except InputError:
        return unknown_report("invalid_input")

    check_day = today if today is not None else datetime.now(timezone.utc).date()
    caller = ["--as", actor]
    for owner in owners:
        caller.extend(["--for", owner])
    expected_chain = [*owners, actor]

    try:
        resolved_root = Path(root).resolve(strict=True)
        server = mcp.Server(str(binary), str(resolved_root), caller)
        try:
            server.handshake("executor-mapping", "1")
            report1, snap1 = run_pass(server, expected_chain, handoff, mapping, check_day)
            report2, snap2 = run_pass(server, expected_chain, handoff, mapping, check_day)
        finally:
            server.close()
            if server.proc.stdout is not None:
                server.proc.stdout.close()
    except (IncompleteError, OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError):
        return unknown_report("incomplete")

    if report1 != report2 or snap1 != snap2:
        return unknown_report("incomplete")
    return report1


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--handoff", required=True, help="JSON file with the proposed handoff")
    parser.add_argument("--mapping", required=True, help="JSON file with the approved mapping")
    args = parser.parse_args()

    try:
        handoff_data = load_json_file(args.handoff)
        mapping_data = load_json_file(args.mapping)
        report = verify(
            args.binary, args.root, args.actor, handoff_data, mapping_data, owners=args.owners
        )
    except InputError:
        report = unknown_report("invalid_input")
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError):
        report = unknown_report("incomplete")

    print(json.dumps(report, indent=2, sort_keys=True))
    return {"verified": 0, "rejected": 1, "unknown": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
