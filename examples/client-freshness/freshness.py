"""Check note_append receipts and multi-read answers through an existing reader. Python 3.9+."""

from collections import Counter, defaultdict
from hashlib import sha256
import math
import queue
import re
import threading
import time

_VAULT_RE = re.compile(r"org|(?:team|agent|person)/[a-z0-9][a-z0-9-]*")
_CHECKSUM_RE = re.compile(r"sha256:[0-9a-f]{64}")
_LINE_ID_RE = re.compile(r"[0-9a-f]{12}")
_NOTE_RE = re.compile(r"[^*?\\\[\]\x00-\x1f]+\.md")
_READ_ONLY_TOOLS = frozenset({"search", "read", "symbol", "map", "history", "links", "status"})
_TRUNCATED_TOOLS = frozenset({"read", "map"})
_PAGED_TOOLS = frozenset({"search", "links", "history", "symbol"})
_RETRY_WAIT = 0.1
_MAX_TARGETS = 50
_MAX_DEPTH = 64
_MAX_NODES = 1000


class _Stop(Exception):
    """Immediate non-retryable failure inside a check."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _SampleFailure(Exception):
    """Failure of one sample pass; may be retryable within budget."""

    def __init__(self, status, reason, *, retryable):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.retryable = retryable


def _valid_vault(value):
    return isinstance(value, str) and bool(_VAULT_RE.fullmatch(value))


def _valid_checksum(value):
    return isinstance(value, str) and bool(_CHECKSUM_RE.fullmatch(value))


def _valid_line_id(value):
    return isinstance(value, str) and bool(_LINE_ID_RE.fullmatch(value))


def _valid_note(note):
    return (isinstance(note, str) and bool(_NOTE_RE.fullmatch(note))
            and len(note) <= 1024 and len(note.split("/")) <= 64
            and not any(p.startswith((".", "-")) or not p for p in note.split("/")))


def _valid_server_note(note):
    """Server-returned note paths may carry characters that search globs reject."""
    return (isinstance(note, str) and bool(note) and note.endswith(".md")
            and "\\" not in note and len(note) <= 1024)


def _valid_line_loc(loc):
    if not isinstance(loc, dict):
        return False
    lines = loc.get("lines")
    return (_valid_vault(loc.get("vault"))
            and _valid_server_note(loc.get("note"))
            and _valid_checksum(loc.get("checksum"))
            and _valid_line_id(loc.get("line_id"))
            and isinstance(lines, list) and len(lines) == 2
            and type(lines[0]) is int and type(lines[1]) is int
            and lines[0] > 0 and lines[0] == lines[1])


def _loc_key(loc):
    return (loc["vault"], loc["note"], loc["checksum"], loc["lines"][0], loc["line_id"])


def _loc_order(loc):
    return (loc["vault"], loc["note"], loc["lines"][0], loc["line_id"], loc["checksum"])


def _split_lines(text):
    if not text:
        return []
    parts = text.split("\n")
    if parts[-1] == "":
        parts.pop()
    return parts


def _line_id_of(line):
    body = line.lstrip()
    if body.startswith("- "):
        body = body[2:]
    return sha256(body.rstrip().encode()).hexdigest()[:12]


def _valid(ack):
    try:
        return (_valid_vault(ack["vault"])
                and _valid_checksum(ack["checksum"])
                and _valid_note(ack["note"])
                and not ack.get("unresolved") and not ack.get("cut")
                and isinstance(ack["written"], list) and 0 < len(ack["written"]) <= 50
                and len({w["line"] for w in ack["written"]}) == len(ack["written"])
                and all(type(w["line"]) is int and w["line"] > 0
                        and _valid_line_id(w["line_id"]) for w in ack["written"]))
    except (KeyError, TypeError, AttributeError):
        return False


def _normalize_targets(targets):
    if not isinstance(targets, (list, tuple)) or not 0 < len(targets) <= _MAX_TARGETS:
        return None
    normalized = []
    seen = {}
    expected_by_note = {}
    for item in targets:
        if not isinstance(item, dict):
            return None
        if not set(item) <= {"vault", "note", "line_id", "checksum"}:
            return None
        vault = item.get("vault")
        note = item.get("note")
        line_id = item.get("line_id")
        expected = item.get("checksum")
        if not (_valid_vault(vault) and _valid_note(note)):
            return None
        if line_id is not None and not _valid_line_id(line_id):
            return None
        if expected is not None and not _valid_checksum(expected):
            return None
        note_key = (vault, note)
        if expected is not None:
            prior = expected_by_note.get(note_key)
            if prior is not None and prior != expected:
                return None
            expected_by_note[note_key] = expected
        key = (vault, note, line_id)
        if key not in seen:
            entry = dict(vault=vault, note=note, line_id=line_id, checksum=expected)
            seen[key] = entry
            normalized.append(entry)
    for entry in normalized:
        note_key = (entry["vault"], entry["note"])
        if entry["checksum"] is None and note_key in expected_by_note:
            entry["checksum"] = expected_by_note[note_key]
    return normalized


def _validate_budgets(timeout, attempts, *, check_incoming=False,
                      max_depth=32, max_nodes=200, settle=0):
    if (type(timeout) not in (int, float) or not math.isfinite(timeout)
            or not 0 < timeout <= 300
            or type(attempts) is not int or not 1 <= attempts <= 100):
        raise ValueError("timeout must be in (0, 300] and attempts in [1, 100]")
    if type(check_incoming) is not bool:
        raise ValueError("check_incoming must be a bool")
    if type(max_depth) is not int or not 1 <= max_depth <= _MAX_DEPTH:
        raise ValueError(f"max_depth must be an int in [1, {_MAX_DEPTH}]")
    if type(max_nodes) is not int or not 1 <= max_nodes <= _MAX_NODES:
        raise ValueError(f"max_nodes must be an int in [1, {_MAX_NODES}]")
    if (type(settle) not in (int, float) or not math.isfinite(settle)
            or not 0 <= settle < timeout):
        raise ValueError("settle must be in [0, timeout)")


def _versions(value, subject):
    """Include nested locations, but never print checksums of other notes."""
    if isinstance(value, list):
        for item in value:
            yield from _versions(item, subject)
    elif isinstance(value, dict):
        if (value.get("vault"), value.get("note")) == subject:
            if _valid_checksum(value.get("checksum", "")):
                yield value["checksum"]
        for item in value.values():
            yield from _versions(item, subject)


def _relations(read, edges, lines, quotes, locations, incoming_depth1=None):
    """Match citations per origin and corrections by both endpoints."""
    if not edges:
        return False
    citations = defaultdict(list)
    replacements = defaultdict(list)
    for i, line in lines.items():
        if any(source["resolved"] is not True for source in line["sources"]):
            return False
        titles = re.findall(r"src:\[\[([^\]]+)\]\]", quotes[i])
        if titles != [source["target"] for source in line["sources"]]:
            return False
        if line["category"] == "supersedes":
            targets = re.findall(r"\[\[([^\]]+)#\^([a-f0-9]{12})\]\]", quotes[i])
            if not targets or targets != [(p["target"], p["line_id"]) for p in line["pointers"]]:
                return False
            for pointer in line["pointers"]:
                matches = [n for n, loc in locations.items()
                           if loc["line_id"] == pointer["line_id"]]
                if (not matches or pointer["type"] != "supersedes"
                        or pointer["resolved"] is not True):
                    return False
                for n in matches:
                    replacements[n].append(locations[i])
        elif (line["pointers"] or line["category"] in ("endorsed", "contradiction")
              or "#^" in quotes[i]):
            return False

    corrections = Counter((loc["lines"][0], i) for i, by in replacements.items() for loc in by)
    if incoming_depth1 is not None:
        note_key = (read["loc"]["vault"], read["loc"]["note"])
        same_note_keys = {n: {_loc_key(loc) for loc in by} for n, by in replacements.items()}
        combined = {n: list(by) for n, by in replacements.items()}
        by_line_id = defaultdict(list)
        for n, loc in locations.items():
            by_line_id[loc["line_id"]].append(n)
        seen_by_line = {n: set(keys) for n, keys in same_note_keys.items()}
        for target_lid, from_locs in incoming_depth1.items():
            for n in by_line_id.get(target_lid, ()):
                for loc in from_locs:
                    key = _loc_key(loc)
                    if (loc["vault"], loc["note"]) == note_key:
                        if key not in same_note_keys.get(n, ()):
                            return False
                    elif key not in seen_by_line.setdefault(n, set()):
                        seen_by_line[n].add(key)
                        combined.setdefault(n, []).append(loc)
        replacements = {n: sorted(by, key=_loc_order) for n, by in combined.items() if by}

    expected = [dict(line=i, by=replacements[i]) for i in sorted(replacements)]
    if read.get("superseded", []) != expected:
        return False
    if any(line.get("superseded_by", []) != replacements.get(i, []) for i, line in lines.items()):
        return False

    sources = {}
    for edge in edges:
        origin, dest = edge["from"], edge["to"]
        i = origin["lines"][0]
        if edge["kind"] != "relation" or origin != locations[i] or dest["vault"] != origin["vault"]:
            return False
        if edge["name"] == "src":
            if (not dest["note"].startswith("sources/")
                    or not _valid_checksum(dest["checksum"])
                    or sources.setdefault(dest["note"], dest["checksum"]) != dest["checksum"]):
                return False
            citations[i].append(dest["note"])
        elif edge["name"] == "supersedes":
            n = dest["lines"][0]
            if dest != locations[n]:
                return False
            corrections[i, n] -= 1
        else:
            return False
    # Titles need not be filenames. Identical citations must resolve alike.
    resolved = {}
    for i, line in lines.items():
        titles = tuple(sorted(source["target"] for source in line["sources"]))
        paths = sorted(citations[i])
        if len(titles) != len(paths) or resolved.setdefault(titles, paths) != paths:
            return False
    return not any(corrections.values())


def _consistent(ack, read, search, links, incoming_depth1=None):
    """Use the acknowledged bytes as the oracle for both indexed views."""
    note = {key: ack[key] for key in ("vault", "note", "checksum")}
    digest = "sha256:" + sha256(read["text"].encode()).hexdigest()
    if read["loc"] != note or digest != note["checksum"]:
        return False
    quotes = {i: s for i, s in enumerate(read["text"].split("\n"), 1) if s.startswith("- [")}
    lines = {line["loc"]["lines"][0]: line for line in read["lines"]}
    if lines.keys() != quotes.keys() or len(lines) != len(read["lines"]):
        return False
    locations = {}
    for i, s in quotes.items():
        line_id = sha256(s[2:].strip().encode()).hexdigest()[:12]
        locations[i] = dict(note, lines=[i, i], line_id=line_id)
        if lines[i]["loc"] != locations[i] or not s.startswith(f"- [{lines[i]['category']}] "):
            return False
    for written in ack["written"]:
        i = written["line"]
        if (locations[i]["line_id"] != written["line_id"]
                or not (lines[i]["sources"] or lines[i]["pointers"])):
            return False

    remaining = set(lines)
    for hit in search["hits"]:
        i = hit["loc"]["lines"][0]
        if (hit["scope"] != "notes" or hit["loc"] != locations[i] or hit["line"] != lines[i]
                or hit["text"] != [quotes[i]]
                or hit.get("superseded_by") != lines[i].get("superseded_by")):
            return False
        remaining.remove(i)
    return not remaining and _relations(
        read, links["edges"], lines, quotes, locations, incoming_depth1=incoming_depth1
    )


def _bounded(call, tool, args, deadline):
    # A synchronous transport can block even before receiving the first byte.
    reply = queue.Queue()

    def invoke():
        try:
            if time.monotonic() < deadline:
                reply.put(call(tool, args))
        except Exception:
            reply.put(None)  # Never echo a transport exception or tool payload.

    threading.Thread(target=invoke, daemon=True).start()
    return reply.get(timeout=max(0, deadline - time.monotonic()))


def _invoke_tool(call, tool, args, deadline):
    if time.monotonic() >= deadline:
        raise _Stop("unknown", "budget_exhausted")
    try:
        answer = _bounded(call, tool, args, deadline)
    except queue.Empty:
        raise _Stop("unknown", "deadline") from None
    if answer is None:
        raise _Stop("unknown", "transport")
    if not isinstance(answer, (tuple, list)) or len(answer) < 2:
        raise _Stop("unknown", "invalid_reply")
    ok, body = answer[0], answer[1]
    if type(ok) is not bool or not isinstance(body, dict):
        raise _Stop("unknown", "invalid_reply")
    return ok, body, answer


def _handle_tool_error(body):
    try:
        code = body["error"]["code"]
        if not isinstance(code, str):
            raise TypeError
    except (KeyError, TypeError, AttributeError):
        raise _Stop("unknown", "invalid_reply") from None
    if code == "not_indexed":
        raise _SampleFailure("stale", "not_indexed", retryable=True)
    if code == "not_found":
        raise _SampleFailure("unknown", "not_found", retryable=True)
    reason = code if code in ("refused", "internal") else "tool_error"
    raise _Stop("unknown", reason)


def _check_vaults(body, vault):
    vaults = body.get("vaults")
    if not isinstance(vaults, list) or vault not in vaults:
        raise _Stop("unknown", "vault_unavailable")


def _record_note_rev(note_revs, target_notes, note_key, checksum):
    prior = note_revs.get(note_key)
    if prior is not None and prior != checksum:
        reason = "inconsistent_target_revision" if note_key in target_notes else "changed_chain"
        raise _SampleFailure("stale", reason, retryable=True)
    note_revs[note_key] = checksum


def _validate_read_body(body, vault, note, target_notes, note_revs, expected_checksum):
    if body.get("unindexed"):
        raise _SampleFailure("stale", "not_indexed", retryable=True)
    if any(body.get(k) for k in ("cut", "partial", "cursor")) or body.get("truncated") is not False:
        raise _SampleFailure("unknown", "incomplete_page", retryable=False)
    loc = body.get("loc")
    text = body.get("text")
    if not isinstance(loc, dict) or not isinstance(text, str):
        raise _Stop("unknown", "invalid_reply")
    digest = loc.get("checksum")
    if (loc.get("vault") != vault or loc.get("note") != note or not _valid_checksum(digest)
            or set(loc) != {"vault", "note", "checksum"}):
        raise _Stop("unknown", "invalid_reply")
    if "sha256:" + sha256(text.encode()).hexdigest() != digest:
        raise _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
    if expected_checksum is not None and digest != expected_checksum:
        raise _SampleFailure("stale", "revision_mismatch", retryable=True)
    _record_note_rev(note_revs, target_notes, (vault, note), digest)

    read_sup_by_lid = defaultdict(set)
    present_line_ids = set()
    line_num_to_id = {}
    raw_lines = body.get("lines")
    raw_sup = body.get("superseded")
    if raw_lines is not None:
        if not isinstance(raw_lines, list):
            raise _Stop("unknown", "invalid_reply")
        text_lines = _split_lines(text)
        by_line_num = {}
        for entry in raw_lines:
            if not isinstance(entry, dict) or not _valid_line_loc(entry.get("loc")):
                raise _Stop("unknown", "invalid_reply")
            line_loc = entry["loc"]
            if line_loc["vault"] != vault or line_loc["note"] != note:
                raise _Stop("unknown", "invalid_reply")
            if line_loc["checksum"] != digest:
                raise _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
            num = line_loc["lines"][0]
            if num in by_line_num or not 1 <= num <= len(text_lines):
                raise _Stop("unknown", "invalid_reply")
            if _line_id_of(text_lines[num - 1]) != line_loc["line_id"]:
                raise _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
            lid = line_loc["line_id"]
            present_line_ids.add(lid)
            line_num_to_id[num] = lid
            sup_list = entry.get("superseded_by", [])
            if not isinstance(sup_list, list):
                raise _Stop("unknown", "invalid_reply")
            keys = []
            for by_loc in sup_list:
                if not _valid_line_loc(by_loc):
                    raise _Stop("unknown", "invalid_reply")
                if by_loc["vault"] != vault:
                    raise _Stop("unknown", "invalid_reply")
                _record_note_rev(note_revs, target_notes,
                                 (by_loc["vault"], by_loc["note"]), by_loc["checksum"])
                key = _loc_key(by_loc)
                keys.append(key)
                read_sup_by_lid[lid].add(key)
            by_line_num[num] = keys
        if raw_sup is not None:
            if not isinstance(raw_sup, list):
                raise _Stop("unknown", "invalid_reply")
            top_map = {}
            for item in raw_sup:
                if (not isinstance(item, dict) or type(item.get("line")) is not int
                        or not isinstance(item.get("by"), list) or not item["by"]):
                    raise _Stop("unknown", "invalid_reply")
                num = item["line"]
                if num in top_map or num not in by_line_num:
                    raise _Stop("unknown", "invalid_reply")
                keys = []
                for by_loc in item["by"]:
                    if not _valid_line_loc(by_loc):
                        raise _Stop("unknown", "invalid_reply")
                    keys.append(_loc_key(by_loc))
                top_map[num] = keys
            expected_top = {num: keys for num, keys in by_line_num.items() if keys}
            if top_map != expected_top:
                raise _SampleFailure("stale", "changed_chain", retryable=True)
        elif any(by_line_num.values()):
            raise _SampleFailure("stale", "changed_chain", retryable=True)
    elif raw_sup:
        raise _Stop("unknown", "invalid_reply")
    return digest, present_line_ids, line_num_to_id, read_sup_by_lid


def _record_target_versions(body, target_notes, observed, note_revs):
    for nk in target_notes:
        found = set(_versions(body, nk))
        if found:
            observed[f"{nk[0]}:{nk[1]}"].update(found)
            for digest in found:
                _record_note_rev(note_revs, target_notes, nk, digest)


def _sample_targets(call, targets, deadline, *, check_incoming, max_depth, max_nodes,
                    observed_out=None):
    """Capture target revisions and, if enabled, the full scoped incoming replacement chain."""
    target_notes = {(t["vault"], t["note"]) for t in targets}
    observed = observed_out if observed_out is not None else {
        f"{t['vault']}:{t['note']}": set() for t in targets
    }
    for t in targets:
        observed.setdefault(f"{t['vault']}:{t['note']}", set())
    note_revs = {}
    target_revs = {}
    present_by_note = {}
    line_num_to_id_by_note = {}
    read_sup_by_note = {}

    seen_notes = set()
    for target in targets:
        note_key = (target["vault"], target["note"])
        if note_key in seen_notes:
            continue
        seen_notes.add(note_key)
        vault, note = note_key
        ok, body, _ = _invoke_tool(
            call, "read", dict(vault=vault, note=note, verbosity="detailed"), deadline
        )
        if not ok:
            _handle_tool_error(body)
        _check_vaults(body, vault)
        observed[f"{vault}:{note}"].update(_versions(body, note_key))
        digest, present_lids, num_map, read_sup = _validate_read_body(
            body, vault, note, target_notes, note_revs, target["checksum"]
        )
        _record_target_versions(body, target_notes, observed, note_revs)
        target_revs[note_key] = digest
        present_by_note[note_key] = present_lids
        line_num_to_id_by_note[note_key] = num_map
        read_sup_by_note[note_key] = read_sup

    for target in targets:
        if target["line_id"] is not None:
            note_key = (target["vault"], target["note"])
            if target["line_id"] not in present_by_note[note_key]:
                raise _SampleFailure("unknown", "not_found", retryable=True)

    edges_found = set()
    depth1_pairs = defaultdict(set)
    depth1_locs = defaultdict(lambda: defaultdict(list))
    chain_nodes = set()
    max_hop = 0

    if check_incoming:
        frontier = [(t["vault"], t["note"], t["line_id"]) for t in targets]
        visited = set(frontier)
        chain_nodes.update(visited)
        nodes_expanded = 0
        hop = 0
        while frontier:
            hop += 1
            next_frontier = []
            for vault, note, line_id in frontier:
                if nodes_expanded >= max_nodes:
                    raise _SampleFailure("unknown", "chain_limit", retryable=False)
                nodes_expanded += 1
                args = dict(vault=vault, note=note, direction="in",
                            kind=["relation"], depth=1, limit=200)
                if line_id is not None:
                    args["line_id"] = line_id
                ok, body, _ = _invoke_tool(call, "links", args, deadline)
                if not ok:
                    _handle_tool_error(body)
                _check_vaults(body, vault)
                if body.get("unindexed"):
                    raise _SampleFailure("stale", "not_indexed", retryable=True)
                if (any(body.get(k) for k in ("cut", "partial", "cursor"))
                        or body.get("more") is not False):
                    raise _SampleFailure("unknown", "incomplete_page", retryable=False)
                raw_edges = body.get("edges")
                if not isinstance(raw_edges, list):
                    raise _Stop("unknown", "invalid_reply")
                _record_target_versions(body, target_notes, observed, note_revs)

                root_key = (vault, note, line_id)
                for edge in raw_edges:
                    if not isinstance(edge, dict) or edge.get("kind") != "relation":
                        raise _Stop("unknown", "invalid_reply")
                    edge_name = edge.get("name")
                    if not isinstance(edge_name, str) or not edge_name:
                        raise _Stop("unknown", "invalid_reply")
                    from_loc = edge.get("from")
                    to_loc = edge.get("to")
                    if not isinstance(from_loc, dict) or not isinstance(to_loc, dict):
                        raise _Stop("unknown", "invalid_reply")
                    if (to_loc.get("vault"), to_loc.get("note")) == (vault, note):
                        to_sum = to_loc.get("checksum")
                        if not _valid_checksum(to_sum):
                            raise _Stop("unknown", "invalid_reply")
                        _record_note_rev(note_revs, target_notes, (vault, note), to_sum)
                    if edge_name != "supersedes":
                        continue
                    if hop > max_depth:
                        raise _SampleFailure("unknown", "chain_limit", retryable=False)
                    if not (_valid_line_loc(from_loc) and _valid_line_loc(to_loc)):
                        raise _Stop("unknown", "invalid_reply")
                    if (to_loc["vault"] != vault or to_loc["note"] != note
                            or from_loc["vault"] != vault):
                        raise _Stop("unknown", "invalid_reply")
                    if line_id is not None and to_loc["line_id"] != line_id:
                        raise _Stop("unknown", "invalid_reply")
                    _record_note_rev(note_revs, target_notes,
                                     (to_loc["vault"], to_loc["note"]), to_loc["checksum"])
                    _record_note_rev(note_revs, target_notes,
                                     (from_loc["vault"], from_loc["note"]), from_loc["checksum"])
                    from_key = _loc_key(from_loc)
                    to_key = _loc_key(to_loc)
                    edges_found.add((from_key, to_key))
                    if hop > max_hop:
                        max_hop = hop
                    if hop == 1:
                        depth1_pairs[root_key].add((to_loc["line_id"], from_key))
                        depth1_locs[root_key][to_loc["line_id"]].append(from_loc)
                    nxt = (from_loc["vault"], from_loc["note"], from_loc["line_id"])
                    chain_nodes.add(nxt)
                    whole = (from_loc["vault"], from_loc["note"], None)
                    if nxt not in visited and whole not in visited:
                        visited.add(nxt)
                        next_frontier.append(nxt)
            if hop == 1:
                for target in targets:
                    vault, note, lid = target["vault"], target["note"], target["line_id"]
                    read_sup = read_sup_by_note[(vault, note)]
                    if lid is not None:
                        expected_pairs = {(lid, key) for key in read_sup.get(lid, ())}
                    else:
                        expected_pairs = {(k, key) for k, keys in read_sup.items() for key in keys}
                    if depth1_pairs[(vault, note, lid)] != expected_pairs:
                        raise _SampleFailure("stale", "changed_chain", retryable=True)
            frontier = next_frontier

    return dict(
        target_revs=target_revs,
        note_revs=note_revs,
        edges=frozenset(edges_found),
        depth1_pairs=dict(depth1_pairs),
        depth1_locs=depth1_locs,
        chain_nodes=chain_nodes,
        line_num_to_id=line_num_to_id_by_note,
        read_sup_by_note=read_sup_by_note,
        max_hop=max_hop,
        observed=observed,
    )


def _format_observed(observed_sets):
    return {key: sorted(vals) for key, vals in observed_sets.items() if vals}


def _check_intermediate_reply(tool, args, body, norm_targets, target_notes, target_vaults,
                              before_snap, check_incoming, mid_obs, round_obs, lock):
    """Validate an intermediate tool reply during check_answer's callback.

    Returns an optional _SampleFailure; raises _Stop on terminal failures.
    """
    arg_vault = args.get("vault")
    arg_note = args.get("note")
    is_target_call = (isinstance(arg_vault, str) and isinstance(arg_note, str)
                      and (arg_vault, arg_note) in target_notes)

    if body.get("unindexed"):
        return _SampleFailure("stale", "not_indexed", retryable=True)
    if any(body.get(k) for k in ("cut", "partial", "cursor")):
        raise _Stop("unknown", "incomplete_page")
    if tool in _TRUNCATED_TOOLS and body.get("truncated") is not False:
        raise _Stop("unknown", "incomplete_page")
    if tool in _PAGED_TOOLS and body.get("more") is not False:
        raise _Stop("unknown", "incomplete_page")

    if is_target_call:
        _check_vaults(body, arg_vault)
    elif (tool == "search" and isinstance(arg_vault, list)
            and any(v in target_vaults for v in arg_vault)
            and "notes" in (args.get("scope") or ["code", "notes"])):
        vaults = body.get("vaults")
        if not isinstance(vaults, list) or any(
            v in target_vaults and v not in vaults for v in arg_vault
        ):
            raise _Stop("unknown", "vault_unavailable")

    with lock:
        for nk in target_notes:
            found = set(_versions(body, nk))
            if found:
                mid_obs[nk].update(found)
                round_obs[f"{nk[0]}:{nk[1]}"].update(found)

    failure = None
    if tool == "read":
        loc = body.get("loc")
        loc_nk = (loc.get("vault"), loc.get("note")) if isinstance(loc, dict) else None
        if is_target_call or loc_nk in target_notes:
            nk = (arg_vault, arg_note) if is_target_call else loc_nk
            text = body.get("text")
            if not isinstance(loc, dict) or not isinstance(text, str):
                raise _Stop("unknown", "invalid_reply")
            if "lines" in loc:
                raise _Stop("unknown", "incomplete_page")
            digest = loc.get("checksum")
            if (loc.get("vault") != nk[0] or loc.get("note") != nk[1]
                    or not _valid_checksum(digest)
                    or set(loc) != {"vault", "note", "checksum"}):
                raise _Stop("unknown", "invalid_reply")
            with lock:
                mid_obs[nk].add(digest)
                round_obs[f"{nk[0]}:{nk[1]}"].add(digest)
            if "sha256:" + sha256(text.encode()).hexdigest() != digest:
                return _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
            if digest != before_snap["target_revs"][nk]:
                return _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
            if check_incoming:
                num_map = before_snap["line_num_to_id"][nk]
                raw_lines = body.get("lines")
                if raw_lines is not None:
                    if not isinstance(raw_lines, list):
                        raise _Stop("unknown", "invalid_reply")
                    mid_sup_by_lid = defaultdict(set)
                    for entry in raw_lines:
                        if not isinstance(entry, dict) or not _valid_line_loc(entry.get("loc")):
                            raise _Stop("unknown", "invalid_reply")
                        if entry["loc"]["checksum"] != digest:
                            return _SampleFailure(
                                "stale", "inconsistent_target_revision", retryable=True
                            )
                        lid = entry["loc"]["line_id"]
                        sup_list = entry.get("superseded_by", [])
                        if not isinstance(sup_list, list):
                            raise _Stop("unknown", "invalid_reply")
                        for by_loc in sup_list:
                            if not _valid_line_loc(by_loc):
                                raise _Stop("unknown", "invalid_reply")
                            mid_sup_by_lid[lid].add(_loc_key(by_loc))
                    for t in norm_targets:
                        if (t["vault"], t["note"]) != nk:
                            continue
                        tlid = t["line_id"]
                        if tlid is not None:
                            got = {(tlid, k) for k in mid_sup_by_lid.get(tlid, ())}
                        else:
                            got = {(k, v) for k, vs in mid_sup_by_lid.items() for v in vs}
                        if got != before_snap["depth1_pairs"].get((nk[0], nk[1], tlid), set()):
                            return _SampleFailure("stale", "changed_chain", retryable=True)
                raw_sup = body.get("superseded")
                if raw_sup is not None:
                    if not isinstance(raw_sup, list):
                        raise _Stop("unknown", "invalid_reply")
                    mid_sup_by_lid = defaultdict(set)
                    for item in raw_sup:
                        if (not isinstance(item, dict) or type(item.get("line")) is not int
                                or not isinstance(item.get("by"), list)):
                            raise _Stop("unknown", "invalid_reply")
                        lid = num_map.get(item["line"])
                        if lid is None:
                            return _SampleFailure("stale", "changed_chain", retryable=True)
                        for by_loc in item["by"]:
                            if not _valid_line_loc(by_loc):
                                raise _Stop("unknown", "invalid_reply")
                            mid_sup_by_lid[lid].add(_loc_key(by_loc))
                    for t in norm_targets:
                        if (t["vault"], t["note"]) != nk:
                            continue
                        tlid = t["line_id"]
                        if tlid is not None:
                            got = {(tlid, k) for k in mid_sup_by_lid.get(tlid, ())}
                        else:
                            got = {(k, v) for k, vs in mid_sup_by_lid.items() for v in vs}
                        if got != before_snap["depth1_pairs"].get((nk[0], nk[1], tlid), set()):
                            return _SampleFailure("stale", "changed_chain", retryable=True)
                else:
                    for t in norm_targets:
                        if (t["vault"], t["note"]) != nk:
                            continue
                        if before_snap["depth1_pairs"].get((nk[0], nk[1], t["line_id"])):
                            return _SampleFailure("stale", "changed_chain", retryable=True)

    elif tool == "search":
        hits = body.get("hits")
        if hits is not None:
            if not isinstance(hits, list):
                raise _Stop("unknown", "invalid_reply")
            for hit in hits:
                if not isinstance(hit, dict) or hit.get("scope") != "notes":
                    continue
                hloc = hit.get("loc")
                if not isinstance(hloc, dict):
                    raise _Stop("unknown", "invalid_reply")
                hnk = (hloc.get("vault"), hloc.get("note"))
                if hnk not in target_notes:
                    continue
                if not _valid_checksum(hloc.get("checksum")):
                    raise _Stop("unknown", "invalid_reply")
                if hloc["checksum"] != before_snap["target_revs"][hnk]:
                    failure = _SampleFailure(
                        "stale", "inconsistent_target_revision", retryable=True
                    )
                if check_incoming and "line_id" in hloc:
                    hlid = hloc["line_id"]
                    scoped = any(
                        (t["vault"], t["note"]) == hnk and t["line_id"] in (None, hlid)
                        for t in norm_targets
                    )
                    if scoped:
                        expected_by = before_snap["read_sup_by_note"][hnk].get(hlid, set())
                        for container in (hit, hit.get("line")):
                            if not isinstance(container, dict):
                                continue
                            sup_list = container.get("superseded_by", [])
                            if not isinstance(sup_list, list):
                                raise _Stop("unknown", "invalid_reply")
                            got_keys = set()
                            for by_loc in sup_list:
                                if not _valid_line_loc(by_loc):
                                    raise _Stop("unknown", "invalid_reply")
                                got_keys.add(_loc_key(by_loc))
                            if got_keys != expected_by:
                                return _SampleFailure("stale", "changed_chain", retryable=True)

    elif tool == "links" and check_incoming:
        raw_edges = body.get("edges")
        if raw_edges is not None:
            if not isinstance(raw_edges, list):
                raise _Stop("unknown", "invalid_reply")
            in_pairs = set()
            req_root = None
            req_dir = args.get("direction", "both")
            req_kinds = args.get("kind")
            if (req_dir in ("in", "both") and isinstance(arg_vault, str)
                    and isinstance(arg_note, str)
                    and (req_kinds is None or "relation" in req_kinds)):
                candidate_root = (arg_vault, arg_note, args.get("line_id"))
                if candidate_root in before_snap["depth1_pairs"]:
                    req_root = candidate_root
            for edge in raw_edges:
                if not isinstance(edge, dict) or edge.get("kind") != "relation":
                    continue
                ename = edge.get("name")
                if not isinstance(ename, str) or not ename:
                    raise _Stop("unknown", "invalid_reply")
                if ename != "supersedes":
                    continue
                frm, to = edge.get("from"), edge.get("to")
                if not (_valid_line_loc(frm) and _valid_line_loc(to)):
                    raise _Stop("unknown", "invalid_reply")
                to_node = (to["vault"], to["note"], to["line_id"])
                to_whole = (to["vault"], to["note"], None)
                if to_node in before_snap["chain_nodes"] or to_whole in before_snap["chain_nodes"]:
                    if (_loc_key(frm), _loc_key(to)) not in before_snap["edges"]:
                        return _SampleFailure("stale", "changed_chain", retryable=True)
                if (req_root is not None and (to["vault"], to["note"]) == req_root[:2]
                        and req_root[2] in (None, to["line_id"])):
                    in_pairs.add((to["line_id"], _loc_key(frm)))
            if req_root is not None and in_pairs != before_snap["depth1_pairs"][req_root]:
                return _SampleFailure("stale", "changed_chain", retryable=True)

    if check_incoming and failure is None:
        for nk, rev in before_snap["note_revs"].items():
            if nk in target_notes:
                continue
            if any(c != rev for c in _versions(body, nk)):
                return _SampleFailure("stale", "changed_chain", retryable=True)
    return failure


def check(call, ack, *, timeout=5, attempts=20,
          check_incoming=False, max_depth=32, max_nodes=200):
    """call(tool, args) returns (ok, body) or (ok, body, seconds). Discard a timed-out session."""
    start = time.monotonic()
    observed = {}
    count = 0
    incoming_info = (dict(checked=False, edges=None, depth=None, changed=None)
                     if check_incoming else None)

    def result(status, reason):
        elapsed = time.monotonic() - start
        if status == "fresh" and elapsed >= timeout:
            status, reason = "unknown", "budget_exhausted"
        report = dict(status=status, reason=reason, attempts=count,
                      observed=observed, elapsed_ms=round(elapsed * 1000, 3))
        if check_incoming:
            report["guarantee"] = "observed_stability" if status == "fresh" else "none"
            report["atomic_snapshot"] = False
            report["incoming"] = (
                incoming_info if status in ("fresh", "stale") and incoming_info["checked"]
                else dict(checked=False, edges=None, depth=None, changed=None)
            )
        return report

    _validate_budgets(timeout, attempts, check_incoming=check_incoming,
                      max_depth=max_depth, max_nodes=max_nodes)
    if not _valid(ack):
        return result("unknown", "invalid_reference")
    deadline = start + timeout
    vault, note = ack["vault"], ack["note"]
    target = [dict(vault=vault, note=note, line_id=None, checksum=ack["checksum"])]
    probes = {
        "read": dict(vault=vault, note=note, verbosity="detailed"),
        "search": dict(vault=[vault], path=note, scope=["notes"], mode="literal",
                       query="- [", verbosity="detailed", limit=200),
        "links": dict(vault=vault, note=note, direction="out", kind=["relation"], limit=200),
    }
    status, reason = "unknown", "budget_exhausted"
    while count < attempts and time.monotonic() < deadline:
        count += 1
        observed, responses = {}, {}
        if check_incoming:
            incoming_info = dict(checked=False, edges=None, depth=None, changed=None)
        status, reason = "unknown", "incomplete"
        before_snap = None
        if check_incoming:
            before_obs_map = {f"{vault}:{note}": set()}
            try:
                before_snap = _sample_targets(
                    call, target, deadline, check_incoming=True,
                    max_depth=max_depth, max_nodes=max_nodes,
                    observed_out=before_obs_map,
                )
            except _Stop as stop:
                before_obs = sorted(before_obs_map[f"{vault}:{note}"])
                if before_obs:
                    observed["incoming_before"] = before_obs
                return result(stop.status, stop.reason)
            except _SampleFailure as fail:
                before_obs = sorted(before_obs_map[f"{vault}:{note}"])
                if before_obs:
                    observed["incoming_before"] = before_obs
                status, reason = fail.status, fail.reason
                if not fail.retryable:
                    return result(status, reason)
                if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
                    break
                time.sleep(_RETRY_WAIT)
                continue
            before_obs = sorted(before_obs_map[f"{vault}:{note}"])
            if before_obs:
                observed["incoming_before"] = before_obs

        for tool, args in probes.items():
            if time.monotonic() >= deadline:
                return result("unknown", "budget_exhausted")
            try:
                answer = _bounded(call, tool, args, deadline)
                if answer is None:
                    return result("unknown", "transport")
                ok, body = answer[:2]
                if ok is not True:
                    code = body["error"]["code"]
                    if code == "not_indexed":
                        status, reason = "stale", code
                    elif code == "not_found":
                        reason = code
                    else:
                        reason = code if code in ("refused", "internal") else "tool_error"
                        return result("unknown", reason)
                    break
                if not isinstance(body["vaults"], list) or vault not in body["vaults"]:
                    return result("unknown", "vault_unavailable")
                observed[tool] = sorted(set(_versions(body, (vault, note))))
                if any(body.get(k) for k in ("cut", "partial", "unindexed", "cursor")):
                    break
                if body["truncated" if tool == "read" else "more"] is not False:
                    break
                responses[tool] = body
            except queue.Empty:
                return result("unknown", "deadline")
            except (KeyError, TypeError, ValueError, RecursionError, AttributeError):
                return result("unknown", "invalid_reply")
        else:
            if any(v != ack["checksum"] for versions in observed.values() for v in versions):
                status, reason = "stale", "revision_mismatch"
            else:
                after_snap = None
                if check_incoming:
                    after_obs_map = {f"{vault}:{note}": set()}
                    try:
                        after_snap = _sample_targets(
                            call, target, deadline, check_incoming=True,
                            max_depth=max_depth, max_nodes=max_nodes,
                            observed_out=after_obs_map,
                        )
                    except _Stop as stop:
                        after_obs = sorted(after_obs_map[f"{vault}:{note}"])
                        if after_obs:
                            observed["incoming_after"] = after_obs
                        return result(stop.status, stop.reason)
                    except _SampleFailure as fail:
                        after_obs = sorted(after_obs_map[f"{vault}:{note}"])
                        if after_obs:
                            observed["incoming_after"] = after_obs
                        status, reason = fail.status, fail.reason
                        if not fail.retryable:
                            return result(status, reason)
                        if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
                            break
                        time.sleep(_RETRY_WAIT)
                        continue
                    after_obs = sorted(after_obs_map[f"{vault}:{note}"])
                    if after_obs:
                        observed["incoming_after"] = after_obs
                    if before_snap["target_revs"] != after_snap["target_revs"]:
                        status, reason = "stale", "inconsistent_target_revision"
                    elif before_snap["edges"] != after_snap["edges"]:
                        status, reason = "stale", "changed_chain"
                        incoming_info = dict(
                            checked=True, edges=len(after_snap["edges"]),
                            depth=after_snap["max_hop"], changed=True,
                        )
                    else:
                        incoming_info = dict(
                            checked=True, edges=len(after_snap["edges"]),
                            depth=after_snap["max_hop"], changed=False,
                        )
                        depth1 = before_snap["depth1_locs"][(vault, note, None)]
                        try:
                            if _consistent(ack, **responses, incoming_depth1=depth1):
                                return result("fresh", "consistent")
                        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                            pass
                else:
                    try:
                        if _consistent(ack, **responses):
                            return result("fresh", "consistent")
                    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                        pass  # Missing evidence cannot establish a negative.
        # An idle reader can serve the next receipt. Preserve the last
        # completed result when there isn't time to start another round.
        if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
            break
        time.sleep(_RETRY_WAIT)
    return result(status, reason)


def check_answer(call, targets, answer, *, check_incoming=True,
                 timeout=5, attempts=20, settle=0, max_depth=32, max_nodes=200):
    """Bracket a read-only multi-read answer with scoped checks at both ends.

    Guarantees observed stability between the start and end of an attempt, not an
    atomic snapshot. Refuses writes and never retries a write.
    """
    start = time.monotonic()
    count = 0
    observed = {}
    incoming_info = (dict(checked=False, edges=None, depth=None, changed=None)
                     if check_incoming else None)

    def result(status, reason, value=None):
        elapsed = time.monotonic() - start
        if status == "stable" and elapsed >= timeout:
            status, reason, value = "unknown", "budget_exhausted", None
        if status == "stable":
            guarantee = "observed_stability" if check_incoming else "target_revision_only"
        else:
            guarantee = "none"
            value = None
        if not check_incoming:
            inc = None
        elif status in ("stable", "stale") and incoming_info and incoming_info["checked"]:
            inc = incoming_info
        else:
            inc = dict(checked=False, edges=None, depth=None, changed=None)
        return dict(
            status=status,
            reason=reason,
            guarantee=guarantee,
            atomic_snapshot=False,
            answer=value,
            attempts=count,
            observed=observed,
            incoming=inc,
            elapsed_ms=round(elapsed * 1000, 3),
        )

    _validate_budgets(timeout, attempts, check_incoming=check_incoming,
                      max_depth=max_depth, max_nodes=max_nodes, settle=settle)
    if not callable(answer):
        raise ValueError("answer must be callable")
    norm_targets = _normalize_targets(targets)
    if norm_targets is None:
        return result("unknown", "invalid_reference")

    deadline = start + timeout
    target_notes = {(t["vault"], t["note"]) for t in norm_targets}
    target_vaults = {t["vault"] for t in norm_targets}
    status, reason = "unknown", "budget_exhausted"

    while count < attempts and time.monotonic() < deadline:
        count += 1
        observed = {}
        if check_incoming:
            incoming_info = dict(checked=False, edges=None, depth=None, changed=None)
        status, reason = "unknown", "incomplete"
        round_obs = {f"{v}:{n}": set() for v, n in target_notes}

        try:
            before_snap = _sample_targets(
                call, norm_targets, deadline, check_incoming=check_incoming,
                max_depth=max_depth, max_nodes=max_nodes, observed_out=round_obs,
            )
            observed = _format_observed(round_obs)
        except _Stop as stop:
            observed = _format_observed(round_obs)
            return result(stop.status, stop.reason)
        except _SampleFailure as fail:
            observed = _format_observed(round_obs)
            status, reason = fail.status, fail.reason
            if not fail.retryable:
                return result(status, reason)
            if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
                break
            time.sleep(_RETRY_WAIT)
            continue

        mid_obs = {note_key: set() for note_key in target_notes}
        mid_failure = None
        mid_stop = None
        cancelled = threading.Event()
        obs_lock = threading.Lock()

        def record_stop(stop):
            nonlocal mid_stop
            with obs_lock:
                if mid_stop is None:
                    mid_stop = stop
            raise stop

        def record_failure(fail):
            nonlocal mid_failure
            with obs_lock:
                if mid_failure is None:
                    mid_failure = fail

        def session(tool, args):
            if cancelled.is_set() or time.monotonic() >= deadline:
                record_stop(_Stop("unknown", "deadline"))
            if not isinstance(tool, str) or tool not in _READ_ONLY_TOOLS:
                record_stop(_Stop("unknown", "write_refused"))
            if not isinstance(args, dict):
                record_stop(_Stop("unknown", "invalid_reference"))
            try:
                ok, body, raw = _invoke_tool(call, tool, args, deadline)
            except _Stop as stop:
                record_stop(stop)
            arg_vault = args.get("vault")
            arg_note = args.get("note")
            is_target_call = (isinstance(arg_vault, str) and isinstance(arg_note, str)
                              and (arg_vault, arg_note) in target_notes)
            touches_target_vault = (
                is_target_call
                or (isinstance(arg_vault, str) and arg_vault in target_vaults)
                or (isinstance(arg_vault, list) and any(v in target_vaults for v in arg_vault))
            )
            if ok:
                try:
                    fail = _check_intermediate_reply(
                        tool, args, body, norm_targets, target_notes, target_vaults,
                        before_snap, check_incoming, mid_obs, round_obs, obs_lock,
                    )
                    if fail is not None:
                        record_failure(fail)
                except _Stop as stop:
                    record_stop(stop)
            elif touches_target_vault:
                try:
                    _handle_tool_error(body)
                except _Stop as stop:
                    record_stop(stop)
                except _SampleFailure as fail:
                    if is_target_call or fail.reason == "not_indexed":
                        record_failure(fail)
            return raw

        ans_reply = queue.Queue()

        def run_answer():
            try:
                ans_reply.put(("ok", answer(session)))
            except _Stop as stop:
                ans_reply.put(("stop", stop))
            except Exception:
                ans_reply.put(("err", None))

        threading.Thread(target=run_answer, daemon=True).start()
        try:
            outcome, payload = ans_reply.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            cancelled.set()
            with obs_lock:
                observed = _format_observed(round_obs)
                stop_seen = mid_stop
            if stop_seen is not None:
                return result(stop_seen.status, stop_seen.reason)
            return result("unknown", "deadline")

        with obs_lock:
            observed = _format_observed(round_obs)
            stop_seen = mid_stop
            fail_seen = mid_failure

        if stop_seen is not None:
            return result(stop_seen.status, stop_seen.reason)
        if outcome == "stop":
            return result(payload.status, payload.reason)
        if outcome == "err":
            return result("unknown", "answer_failed")
        candidate = payload

        if fail_seen is not None:
            status, reason = fail_seen.status, fail_seen.reason
            if check_incoming and reason == "changed_chain":
                incoming_info = dict(checked=True, edges=None, depth=None, changed=True)
            if not fail_seen.retryable:
                return result(status, reason)
            if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
                break
            time.sleep(_RETRY_WAIT)
            continue

        if settle > 0:
            if deadline - time.monotonic() <= settle:
                return result("unknown", "budget_exhausted")
            time.sleep(settle)

        try:
            after_snap = _sample_targets(
                call, norm_targets, deadline, check_incoming=check_incoming,
                max_depth=max_depth, max_nodes=max_nodes, observed_out=round_obs,
            )
            observed = _format_observed(round_obs)
        except _Stop as stop:
            observed = _format_observed(round_obs)
            return result(stop.status, stop.reason)
        except _SampleFailure as fail:
            observed = _format_observed(round_obs)
            status, reason = fail.status, fail.reason
            if not fail.retryable:
                return result(status, reason)
            if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
                break
            time.sleep(_RETRY_WAIT)
            continue

        revs_ok = (before_snap["target_revs"] == after_snap["target_revs"]
                   and all(c == before_snap["target_revs"][nk]
                           for nk, seen in mid_obs.items() for c in seen)
                   and all(
                       all(c == before_snap["target_revs"][nk]
                           for c in round_obs[f"{nk[0]}:{nk[1]}"])
                       for nk in target_notes
                   ))
        if not revs_ok:
            status, reason = "stale", "inconsistent_target_revision"
        elif check_incoming and before_snap["edges"] != after_snap["edges"]:
            status, reason = "stale", "changed_chain"
            incoming_info = dict(
                checked=True, edges=len(after_snap["edges"]),
                depth=after_snap["max_hop"], changed=True,
            )
        else:
            if check_incoming:
                incoming_info = dict(
                    checked=True, edges=len(after_snap["edges"]),
                    depth=after_snap["max_hop"], changed=False,
                )
            ok_reason = "observed_stability" if check_incoming else "target_revision_only"
            return result("stable", ok_reason, candidate)

        if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
            break
        time.sleep(_RETRY_WAIT)

    return result(status, reason)
