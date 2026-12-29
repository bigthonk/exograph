"""Check note_append receipts and multi-read answers through an existing reader. Python 3.9+."""

from collections import Counter, defaultdict
import fnmatch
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
_LINK_KINDS = frozenset({"package", "schema", "route", "anchor", "relation", "evidence"})
_NOTE_LINK_KINDS = frozenset({"anchor", "relation", "evidence"})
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


def _ordered_markers(record, field="superseded_by"):
    """Canonicalize replacement order without changing the wire reply or dropping repeats."""
    if field not in record:
        return record
    markers = record[field]
    if not isinstance(markers, list) or not all(map(_valid_line_loc, markers)):
        raise ValueError("invalid replacement list")
    return {**record, field: sorted(markers, key=_loc_order)}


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
        same_counts = {n: Counter(_loc_key(loc) for loc in by) for n, by in replacements.items()}
        incoming_same = defaultdict(Counter)
        combined = {n: list(by) for n, by in replacements.items()}
        by_line_id = defaultdict(list)
        for n, loc in locations.items():
            by_line_id[loc["line_id"]].append(n)
        for target_lid, from_locs in incoming_depth1.items():
            for n in by_line_id.get(target_lid, ()):
                for loc in from_locs:
                    if (loc["vault"], loc["note"]) == note_key:
                        incoming_same[n][_loc_key(loc)] += 1
                    else:
                        combined.setdefault(n, []).append(loc)
        # Same-note replacements expected from pointers must match incoming depth-1 links.
        for n in lines:
            if incoming_same.get(n, Counter()) != same_counts.get(n, Counter()):
                return False
        replacements = {n: sorted(by, key=_loc_order) for n, by in combined.items() if by}

    expected = [dict(line=i, by=replacements[i]) for i in sorted(replacements)]
    summary = read.get("superseded", [])
    if incoming_depth1 is not None:
        summary = sorted((_ordered_markers(item, "by") for item in summary),
                         key=lambda item: item["line"])
    if summary != expected:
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
    if incoming_depth1 is not None:
        lines = {n: _ordered_markers(line) for n, line in lines.items()}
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
        if incoming_depth1 is not None:
            hit = dict(_ordered_markers(hit), line=_ordered_markers(hit["line"]))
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


def _incomplete(tool, body):
    if any(body.get(k) for k in ("cut", "partial", "cursor", "next", "truncated", "more")):
        return True
    if tool in _TRUNCATED_TOOLS and body.get("truncated") is not False:
        return True
    if tool in _PAGED_TOOLS and body.get("more") is not False:
        return True
    for key in ("hits", "edges", "blame"):
        entries = body.get(key)
        if isinstance(entries, list) and any(isinstance(e, dict) and e.get("cut") for e in entries):
            return True
    return False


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
    if ok and _incomplete(tool, body):
        raise _Stop("unknown", "incomplete_page")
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
    if not isinstance(vaults, list) or not all(isinstance(v, str) for v in vaults):
        raise _Stop("unknown", "invalid_reply")
    if vault not in vaults:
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
    loc = body.get("loc")
    text = body.get("text")
    if not isinstance(loc, dict) or not isinstance(text, str):
        raise _Stop("unknown", "invalid_reply")
    digest = loc.get("checksum")
    if (loc.get("vault") != vault or loc.get("note") != note or not _valid_checksum(digest)
            or set(loc) != {"vault", "note", "checksum"}):
        raise _Stop("unknown", "invalid_reply")
    try:
        computed = "sha256:" + sha256(text.encode()).hexdigest()
    except UnicodeEncodeError:
        raise _Stop("unknown", "invalid_reply") from None
    if computed != digest:
        raise _SampleFailure("stale", "inconsistent_target_revision", retryable=True)
    if expected_checksum is not None and digest != expected_checksum:
        raise _SampleFailure("stale", "revision_mismatch", retryable=True)
    _record_note_rev(note_revs, target_notes, (vault, note), digest)

    read_sup_by_lid = {}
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
                if not _valid_line_loc(by_loc) or by_loc["vault"] != vault:
                    raise _Stop("unknown", "invalid_reply")
                key = _loc_key(by_loc)
                keys.append(key)
            # Identical observations have one id and the same replacement list (§4.4).
            counts = Counter(keys)
            if read_sup_by_lid.setdefault(lid, counts) != counts:
                raise _SampleFailure("stale", "changed_chain", retryable=True)
            by_line_num[num] = counts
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
                top_map[num] = Counter(keys)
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

    edges_found = Counter()
    incoming_by_node = {}
    depth1_locs = defaultdict(lambda: defaultdict(list))
    chain_nodes = set()
    chain_line_num_to_id = {nk: dict(m) for nk, m in line_num_to_id_by_note.items()}
    chain_node_lines = defaultdict(set)
    for nk, m in line_num_to_id_by_note.items():
        for num, lid in m.items():
            chain_node_lines[(nk[0], nk[1], lid)].add(num)
    max_hop = 0

    if check_incoming:
        # A whole-note walk already covers its individual line targets.
        whole_notes = {(t["vault"], t["note"]) for t in targets if t["line_id"] is None}
        frontier = [(t["vault"], t["note"], t["line_id"]) for t in targets
                    if t["line_id"] is None or (t["vault"], t["note"]) not in whole_notes]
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
                raw_edges = body.get("edges")
                if not isinstance(raw_edges, list):
                    raise _Stop("unknown", "invalid_reply")
                _record_target_versions(body, target_notes, observed, note_revs)

                node_key = (vault, note, line_id)
                node_pairs = Counter()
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
                    to_num = to_loc["lines"][0]
                    to_lid = to_loc["line_id"]
                    if (vault, note) in line_num_to_id_by_note:
                        if line_num_to_id_by_note[(vault, note)].get(to_num) != to_lid:
                            raise _SampleFailure(
                                "stale", "inconsistent_target_revision", retryable=True
                            )
                    else:
                        known_nums = chain_node_lines.get((vault, note, to_lid))
                        if known_nums is not None and to_num not in known_nums:
                            raise _SampleFailure("stale", "changed_chain", retryable=True)
                        mapped = chain_line_num_to_id.get((vault, note), {}).get(to_num)
                        if mapped is not None and mapped != to_lid:
                            raise _SampleFailure("stale", "changed_chain", retryable=True)
                    _record_note_rev(note_revs, target_notes,
                                     (to_loc["vault"], to_loc["note"]), to_loc["checksum"])
                    _record_note_rev(note_revs, target_notes,
                                     (from_loc["vault"], from_loc["note"]), from_loc["checksum"])
                    from_nk = (from_loc["vault"], from_loc["note"])
                    from_num = from_loc["lines"][0]
                    from_lid = from_loc["line_id"]
                    prev_lid = chain_line_num_to_id.setdefault(from_nk, {}).get(from_num)
                    if (prev_lid != from_lid
                            and (prev_lid is not None or from_nk in target_notes)):
                        reason = ("inconsistent_target_revision"
                                  if from_nk in target_notes else "changed_chain")
                        raise _SampleFailure("stale", reason, retryable=True)
                    chain_line_num_to_id[from_nk][from_num] = from_lid
                    chain_node_lines[(from_nk[0], from_nk[1], from_lid)].add(from_num)

                    from_key = _loc_key(from_loc)
                    to_key = _loc_key(to_loc)
                    edges_found[(from_key, to_key)] += 1
                    node_pairs[(to_lid, from_key)] += 1
                    if hop > max_hop:
                        max_hop = hop
                    if hop == 1:
                        depth1_locs[node_key][to_lid].append(from_loc)
                    nxt = (from_nk[0], from_nk[1], from_lid)
                    chain_nodes.add(nxt)
                    whole = (from_nk[0], from_nk[1], None)
                    if nxt not in visited and whole not in visited:
                        visited.add(nxt)
                        next_frontier.append(nxt)
                incoming_by_node[node_key] = node_pairs
            if hop == 1:
                for target in targets:
                    vault, note, lid = target["vault"], target["note"], target["line_id"]
                    if lid is not None and (vault, note) in whole_notes:
                        continue
                    read_sup = read_sup_by_note[(vault, note)]
                    expected_pairs = Counter()
                    if lid is not None:
                        for fk, cnt in read_sup.get(lid, Counter()).items():
                            expected_pairs[(lid, fk)] += cnt
                    else:
                        for k, cnts in read_sup.items():
                            for fk, cnt in cnts.items():
                                expected_pairs[(k, fk)] += cnt
                    if incoming_by_node[(vault, note, lid)] != expected_pairs:
                        raise _SampleFailure("stale", "changed_chain", retryable=True)
            frontier = next_frontier

    return dict(
        target_revs=target_revs,
        note_revs=note_revs,
        edges=edges_found,
        edge_count=sum(edges_found.values()),
        incoming_by_node=incoming_by_node,
        depth1_locs=depth1_locs,
        chain_nodes=chain_nodes,
        line_num_to_id=chain_line_num_to_id,
        max_hop=max_hop,
        observed=observed,
    )


def _format_observed(observed_sets):
    return {key: sorted(vals) for key, vals in observed_sets.items() if vals}


def _covered_target_vaults(tool, args, target_vaults):
    """Return the subset of target_vaults that a read-only tool call reaches."""
    arg_vault = args.get("vault")
    if tool == "search":
        scope = args.get("scope")
        if scope is None:
            reads_notes = True
        elif isinstance(scope, list):
            reads_notes = "notes" in scope
        else:
            reads_notes = False
        if not reads_notes:
            return set()
        if arg_vault is None:
            return set(target_vaults)
        if isinstance(arg_vault, list):
            return {tv for tv in target_vaults
                    if any(isinstance(p, str) and p.count("/") == tv.count("/")
                           and re.fullmatch(r"[a-z0-9*/-]+", p) and fnmatch.fnmatchcase(tv, p)
                           for p in arg_vault)}
        return set()
    if tool == "read":
        if "note" not in args:
            return set()
        if arg_vault is None:
            return set(target_vaults)
        return {arg_vault} & target_vaults if isinstance(arg_vault, str) else set()
    if tool == "links":
        kinds = args.get("kind")
        reads_notes = "note" in args or kinds is None or (
            isinstance(kinds, list) and any(k in _NOTE_LINK_KINDS for k in kinds)
        )
        if not reads_notes:
            return set()
        if arg_vault is None:
            return set(target_vaults)
        return {arg_vault} & target_vaults if isinstance(arg_vault, str) else set()
    if tool in ("map", "status"):
        return set(target_vaults)
    return set()


def _check_verifiable_query(tool, args, covered_vaults, check_incoming, tracked):
    """Fail closed on intermediate queries whose replies cannot verify replacement stability."""
    if "cursor" in args:
        raise _Stop("unknown", "incomplete_page")
    if not (check_incoming and covered_vaults):
        return
    if tool == "search" and "group_by" in args:
        raise _Stop("unknown", "unverifiable_query")
    if tool == "links":
        if "group_by" in args:
            raise _Stop("unknown", "unverifiable_query")
        req_kinds = args.get("kind")
        wants_rel = req_kinds is None or (isinstance(req_kinds, list) and "relation" in req_kinds)
        if wants_rel and "note" in args:
            arg_vault = args.get("vault")
            arg_note = args.get("note")
            if not (isinstance(arg_vault, str) and isinstance(arg_note, str)
                    and (arg_vault, arg_note) in tracked):
                raise _Stop("unknown", "unverifiable_query")
            depth = args.get("depth", 1)
            if type(depth) is not int or depth != 1:
                raise _Stop("unknown", "unverifiable_query")


def _expected_sup_for_line(before_snap, note_key, line_id):
    """Expected incoming superseding loc Counter for a scoped (vault, note, line_id), or None."""
    node = (note_key[0], note_key[1], line_id)
    whole = (note_key[0], note_key[1], None)
    if node in before_snap["incoming_by_node"]:
        return Counter({fk: cnt for (lid, fk), cnt in before_snap["incoming_by_node"][node].items()
                        if lid == line_id})
    if whole in before_snap["incoming_by_node"]:
        return Counter({fk: cnt for (lid, fk), cnt in before_snap["incoming_by_node"][whole].items()
                        if lid == line_id})
    return None


def _check_scoped_superseded(before_snap, note_key, mid_sup_by_lid):
    """Compare observed depth-1 incoming replacements on note_key against before_snap."""
    for (cv, cn, clid), expected in before_snap["incoming_by_node"].items():
        if (cv, cn) != note_key:
            continue
        got = Counter()
        if clid is not None:
            for fk, cnt in mid_sup_by_lid.get(clid, Counter()).items():
                got[(clid, fk)] += cnt
        else:
            for lid, cnts in mid_sup_by_lid.items():
                for fk, cnt in cnts.items():
                    got[(lid, fk)] += cnt
        if got != expected:
            return _SampleFailure("stale", "changed_chain", retryable=True)
    return None


def _check_intermediate_reply(tool, args, body, target_notes, target_vaults,
                              before_snap, check_incoming, round_obs):
    """Validate an intermediate tool reply during check_answer's callback.

    Returns an optional _SampleFailure; raises _Stop on terminal failures.
    """
    arg_vault = args.get("vault")
    arg_note = args.get("note")

    if body.get("unindexed"):
        return _SampleFailure("stale", "not_indexed", retryable=True)
    covered_vaults = _covered_target_vaults(tool, args, target_vaults)
    if covered_vaults:
        scope = body.get("server") if tool == "status" else body
        if not isinstance(scope, dict):
            raise _Stop("unknown", "invalid_reply")
        vaults = scope.get("vaults")
        if not isinstance(vaults, list) or not all(isinstance(v, str) for v in vaults):
            raise _Stop("unknown", "invalid_reply")
        if not covered_vaults <= set(vaults):
            raise _Stop("unknown", "vault_unavailable")

    for nk in target_notes:
        round_obs[f"{nk[0]}:{nk[1]}"].update(_versions(body, nk))

    failure = None
    if tool == "read" and "note" in args:
        loc = body.get("loc")
        text = body.get("text")
        if not isinstance(loc, dict) or not isinstance(text, str):
            raise _Stop("unknown", "invalid_reply")
        rv, rn, digest = loc.get("vault"), loc.get("note"), loc.get("checksum")
        if not (_valid_vault(rv) and _valid_server_note(rn) and _valid_checksum(digest)):
            raise _Stop("unknown", "invalid_reply")
        nk = (rv, rn)
        explicit_tracked = (
            isinstance(arg_vault, str) and isinstance(arg_note, str)
            and (arg_vault, arg_note) in before_snap["note_revs"]
        )
        if explicit_tracked and nk != (arg_vault, arg_note):
            raise _Stop("unknown", "invalid_reply")
        if nk in before_snap["note_revs"]:
            is_target = nk in target_notes
            if "lines" in loc:
                raise _Stop("unknown", "incomplete_page")
            if set(loc) != {"vault", "note", "checksum"}:
                raise _Stop("unknown", "invalid_reply")
            if "sha256:" + sha256(text.encode()).hexdigest() != digest:
                reason = "inconsistent_target_revision" if is_target else "changed_chain"
                return _SampleFailure("stale", reason, retryable=True)
            if digest != before_snap["note_revs"][nk]:
                reason = "inconsistent_target_revision" if is_target else "changed_chain"
                return _SampleFailure("stale", reason, retryable=True)
            if check_incoming:
                num_map = before_snap["line_num_to_id"].get(nk, {})
                if "lines" in body or args.get("verbosity") == "detailed":
                    _, _, mid_map, mid_sup = _validate_read_body(
                        body, rv, rn, target_notes, {}, digest
                    )
                    if any(mid_map.get(n) != lid for n, lid in num_map.items()):
                        raise _Stop("unknown", "invalid_reply")
                else:
                    # Concise reads carry only a line-numbered summary. A chain note
                    # may have unrelated lines outside the observed replacement path.
                    summary = body.get("superseded", [])
                    if not isinstance(summary, list):
                        raise _Stop("unknown", "invalid_reply")
                    by_number = {}
                    for item in summary:
                        if (not isinstance(item, dict) or type(item.get("line")) is not int
                                or item["line"] in by_number
                                or not isinstance(item.get("by"), list) or not item["by"]):
                            raise _Stop("unknown", "invalid_reply")
                        counts = Counter()
                        for by_loc in item["by"]:
                            if not _valid_line_loc(by_loc) or by_loc["vault"] != rv:
                                raise _Stop("unknown", "invalid_reply")
                            counts[_loc_key(by_loc)] += 1
                        by_number[item["line"]] = counts
                    if is_target and not by_number.keys() <= num_map.keys():
                        raise _Stop("unknown", "invalid_reply")
                    mid_sup = {}
                    for n, lid in num_map.items():
                        counts = by_number.get(n, Counter())
                        if mid_sup.setdefault(lid, counts) != counts:
                            return _SampleFailure("stale", "changed_chain", retryable=True)
                failure = _check_scoped_superseded(before_snap, nk, mid_sup)

    elif tool == "search":
        if "group_by" in args:
            if not isinstance(body.get("groups"), list):
                raise _Stop("unknown", "invalid_reply")
        else:
            hits = body.get("hits")
            if not isinstance(hits, list):
                raise _Stop("unknown", "invalid_reply")
            for hit in hits:
                if not isinstance(hit, dict) or hit.get("scope") not in (
                    "notes", "code", "commits", "diffs"
                ):
                    raise _Stop("unknown", "invalid_reply")
                if hit["scope"] != "notes":
                    continue
                hloc = hit.get("loc")
                if not isinstance(hloc, dict):
                    raise _Stop("unknown", "invalid_reply")
                hnk = (hloc.get("vault"), hloc.get("note"))
                in_targets = hnk in target_notes
                in_chain = check_incoming and hnk in before_snap["note_revs"]
                if not (in_targets or in_chain):
                    continue
                if not _valid_checksum(hloc.get("checksum")):
                    raise _Stop("unknown", "invalid_reply")
                if "line" in hit:
                    if not isinstance(hit["line"], dict) or hit["line"].get("loc") != hloc:
                        raise _Stop("unknown", "invalid_reply")
                    if not _valid_line_loc(hloc):
                        raise _Stop("unknown", "invalid_reply")
                known = before_snap["line_num_to_id"].get(hnk, {})
                if ("line_id" in hloc or "superseded_by" in hit
                        or ("lines" in hloc and known)):
                    if not _valid_line_loc(hloc):
                        raise _Stop("unknown", "invalid_reply")
                    num, lid = hloc["lines"][0], hloc["line_id"]
                    if known.get(num) != lid and (in_targets or num in known
                                                  or lid in known.values()):
                        raise _Stop("unknown", "invalid_reply")
                if hloc["checksum"] != before_snap["note_revs"][hnk]:
                    reason = "inconsistent_target_revision" if in_targets else "changed_chain"
                    failure = _SampleFailure("stale", reason, retryable=True)
                if check_incoming and "line_id" in hloc:
                    expected_by = _expected_sup_for_line(before_snap, hnk, hloc["line_id"])
                    if expected_by is not None:
                        for container in (hit, hit.get("line")):
                            if not isinstance(container, dict):
                                continue
                            sup_list = container.get("superseded_by", [])
                            if not isinstance(sup_list, list):
                                raise _Stop("unknown", "invalid_reply")
                            got_keys = Counter()
                            for by_loc in sup_list:
                                if not _valid_line_loc(by_loc):
                                    raise _Stop("unknown", "invalid_reply")
                                got_keys[_loc_key(by_loc)] += 1
                            if got_keys != expected_by:
                                return _SampleFailure("stale", "changed_chain", retryable=True)

    elif tool == "links":
        if "group_by" in args:
            if not isinstance(body.get("groups"), list):
                raise _Stop("unknown", "invalid_reply")
        else:
            raw_edges = body.get("edges")
            if not isinstance(raw_edges, list):
                raise _Stop("unknown", "invalid_reply")
            seen_edges = Counter()
            for edge in raw_edges:
                if not isinstance(edge, dict) or edge.get("kind") not in _LINK_KINDS:
                    raise _Stop("unknown", "invalid_reply")
                if edge["kind"] != "relation":
                    continue
                ename = edge.get("name")
                frm, to = edge.get("from"), edge.get("to")
                if (not isinstance(ename, str) or not ename
                        or not isinstance(frm, dict) or not isinstance(to, dict)):
                    raise _Stop("unknown", "invalid_reply")
                if ename != "supersedes":
                    continue
                if not (_valid_line_loc(frm) and _valid_line_loc(to)):
                    raise _Stop("unknown", "invalid_reply")
                if check_incoming:
                    to_node = (to["vault"], to["note"], to["line_id"])
                    to_whole = (to["vault"], to["note"], None)
                    if (to_node in before_snap["chain_nodes"]
                            or to_whole in before_snap["chain_nodes"]):
                        seen_edges[(_loc_key(frm), _loc_key(to))] += 1
            if check_incoming and "relation" in args.get("kind", ["relation"]):
                direction = args.get("direction", "both")
                line_id = args.get("line_id")

                def subject(key):
                    return (key[:2] == (arg_vault, arg_note)
                            and (line_id is None or key[-1] == line_id))

                # A complete one-hop page must include every tracked edge for
                # this subject, even when looking outward from a replacement.
                expected = Counter()
                for (source, dest), count in before_snap["edges"].items():
                    if ((direction in ("both", "in") and subject(dest))
                            or (direction in ("both", "out") and subject(source))):
                        expected[source, dest] = count
                if seen_edges != expected:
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
                if check_incoming and _incomplete(tool, body):
                    return result("unknown", "incomplete_page")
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
                            checked=True, edges=after_snap["edge_count"],
                            depth=after_snap["max_hop"], changed=True,
                        )
                    else:
                        incoming_info = dict(
                            checked=True, edges=after_snap["edge_count"],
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


def _run_answer(call, answer, deadline, target_notes, target_vaults,
                before_snap, check_incoming, round_obs):
    """Give one attempt its own session, including its lock and terminal state."""
    closed = threading.Event()
    call_lock = threading.Lock()
    replies = queue.Queue()
    terminal = failure = None

    def session(tool, args):
        nonlocal terminal, failure
        if closed.is_set():
            raise RuntimeError("session is closed")
        with call_lock:
            if closed.is_set():
                raise RuntimeError("session is closed")
            if terminal is not None:
                raise terminal
            try:
                if not isinstance(tool, str) or tool not in _READ_ONLY_TOOLS:
                    raise _Stop("unknown", "write_refused")
                if not isinstance(args, dict):
                    raise _Stop("unknown", "invalid_reference")
                covered = _covered_target_vaults(tool, args, target_vaults)
                _check_verifiable_query(tool, args, covered, check_incoming,
                                        before_snap["note_revs"])
                ok, body, raw = _invoke_tool(call, tool, args, deadline)
                if ok:
                    mismatch = _check_intermediate_reply(
                        tool, args, body, target_notes, target_vaults,
                        before_snap, check_incoming, round_obs,
                    )
                    failure = failure or mismatch
                else:
                    try:
                        _handle_tool_error(body)
                    except _Stop as stop:
                        if covered or stop.reason in ("refused", "internal", "invalid_reply"):
                            raise
                    except _SampleFailure as fail:
                        # not_found can mask lost access to an entire vault.
                        if covered:
                            failure = failure or fail
                return raw
            except _SampleFailure as fail:
                failure = failure or fail
                return raw
            except _Stop as stop:
                terminal = stop
                raise
            except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
                terminal = _Stop("unknown", "invalid_reply")
                raise terminal from None

    def run():
        try:
            value = answer(session)
            error = None
        except Exception:
            value = None
            error = _Stop("unknown", "answer_failed")
        finally:
            closed.set()
        # Drain a call already in progress before starting any closing probes.
        with call_lock:
            replies.put((terminal or error or failure, value))

    threading.Thread(target=run, daemon=True).start()
    try:
        error, value = replies.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        closed.set()
        raise _Stop("unknown", "deadline") from None
    if error is not None:
        raise error
    return value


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

        try:
            candidate = _run_answer(call, answer, deadline, target_notes, target_vaults,
                                    before_snap, check_incoming, round_obs)
        except _Stop as stop:
            # A timed-out callback may still be running. Keep the opening observations.
            if stop.reason != "deadline":
                observed = _format_observed(round_obs)
            return result(stop.status, stop.reason)
        except _SampleFailure as fail:
            observed = _format_observed(round_obs)
            status, reason = fail.status, fail.reason
            if check_incoming and reason == "changed_chain":
                incoming_info = dict(checked=True, edges=None, depth=None, changed=True)
            if not fail.retryable:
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
                checked=True, edges=after_snap["edge_count"],
                depth=after_snap["max_hop"], changed=True,
            )
        else:
            if check_incoming:
                incoming_info = dict(
                    checked=True, edges=after_snap["edge_count"],
                    depth=after_snap["max_hop"], changed=False,
                )
            ok_reason = "observed_stability" if check_incoming else "target_revision_only"
            return result("stable", ok_reason, candidate)

        if count == attempts or deadline - time.monotonic() <= _RETRY_WAIT:
            break
        time.sleep(_RETRY_WAIT)

    return result(status, reason)
