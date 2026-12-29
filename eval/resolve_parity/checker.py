"""Judge only complete observations. Never put subprocess output in diagnostics."""

import json


class Missing(Exception):
    """No usable observation for this call."""


def key(value):
    # Unlike Python equality, keep JSON false distinct from 0.
    return json.dumps(value, sort_keys=True)


def require(condition, field):
    if not condition:
        raise Missing(field)


def complete(reply, tool):
    require(isinstance(reply, dict) and "error" not in reply, tool)
    for field in ("cut", "partial", "next", "cursor", "unindexed"):
        require(field not in reply, field)
    if tool == "links":
        require(reply.get("more") is False, "more")
        require(isinstance(reply.get("edges"), list), "edges")
        for edge in reply["edges"]:
            require(isinstance(edge, dict) and "cut" not in edge, "edge")
    else:
        require(reply.get("truncated") is False, "truncated")


def check_read(case, note, reply, expected_vaults=None):
    complete(reply, "read")
    issues = []

    def compare(row, field, expected, where="note"):
        require(field in row, where + "." + field)
        if key(row[field]) != key(expected):
            issues.append(where + "." + field)

    compare(reply, "loc", note.loc())
    compare(reply, "text", note.text)
    compare(reply, "vaults", [note.vault] if expected_vaults is None else expected_vaults)
    rows = reply.get("lines", [] if not note.lines else None)
    require(isinstance(rows, list) and len(rows) == len(note.lines), "lines")
    lines = {line.name: (n, line) for n in case.notes for line in n.lines}
    summary = []
    for line, row in zip(note.lines, rows):
        require(isinstance(row, dict), "line")
        name = line.name
        compare(row, "loc", note.loc(line), name)
        compare(row, "category", "supersedes" if line.target else "rule", name)
        pointers = []
        if line.target:
            # link_target in exo_vault strips whitespace before resolution.
            pointers.append(dict(type="supersedes", target=line.target.strip(), line_id=line.pin,
                                 resolved=name in dict(case.edges)))
        sources = []
        if line.source:
            sources.append(dict(target=line.source, resolved=name in dict(case.citations)))
        compare(row, "pointers", pointers, name)
        compare(row, "sources", sources, name)

        incoming = [lines[src] for src, dst in case.edges if dst == name]
        valid = {"from": line.day}
        if incoming:
            by = [n.loc(edit) for n, edit in incoming]
            compare(row, "superseded_by", by, name)
            summary.append(dict(line=note.loc(line)["lines"][0], by=by))
            valid["to"] = min(edit.day for _, edit in incoming)
        elif "superseded_by" in row:
            issues.append(name + ".superseded_by")
        compare(row, "valid", valid, name)
    if summary:
        compare(reply, "superseded", summary)
    elif "superseded" in reply:
        issues.append("note.superseded")
    return issues


def check_links(case, note, reply, visible, direction="out"):
    if direction not in ("out", "in"):
        raise ValueError(f"unsupported direction: {direction}")
    complete(reply, "links")
    require("vaults" in reply, "vaults")
    issues = [] if reply["vaults"] == visible else ["vaults"]
    # Only translate known, in-scope locations. An unexpected location is
    # counted, never printed. A multiset comparison catches duplicates too.
    names = {}
    lines = {}
    for n in case.notes:
        names[key(n.loc())] = f"{n.vault}/{n.path}"
        for line in n.lines:
            names[key(n.loc(line))] = line.name
            lines[line.name] = (n, line)
    here = {line.name for line in note.lines}
    if direction == "out":
        expected = [f"{a} supersedes {b}" for a, b in case.edges if a in here]
        expected += [f"{a} src {note.vault}/{b}" for a, b in case.citations if a in here]
    else:
        expected = [f"{a} supersedes {b}" for a, b in case.edges if b in here]
        expected += [
            f"{a} src {note.vault}/{note.path}"
            for a, b in case.citations
            if b == note.path and a in lines and lines[a][0].vault == note.vault
        ]
    actual = []
    for edge in reply["edges"]:
        for field in ("from", "to", "kind", "name", "depth"):
            require(field in edge, "edge." + field)
        if (edge["kind"] != "relation" or key(edge["depth"]) != "1"
                or edge["name"] not in ("supersedes", "src")):
            issues.append("unexpected edge kind, name or depth")
            continue
        a = names.get(key(edge["from"]), "?")
        b = names.get(key(edge["to"]), "?")
        actual.append(f"{a} {edge['name']} {b}")
    if sorted(expected) != sorted(actual):
        issues.append(f"expected {sorted(expected)}, got {sorted(actual)}")
    return issues


def _error(reply, code, *extra):
    require(isinstance(reply, dict) and set(reply) == {"error"}, "expected " + code)
    error = reply["error"]
    require(isinstance(error, dict) and error.get("code") == code, "expected " + code)
    require(set(error) == {"code", "message", *extra} and isinstance(error["message"], str),
            "incomplete or unexpected error fields")
    return error


def check_not_found(reply):
    _error(reply, "not_found")


def check_ambiguous(reply, expected_notes):
    error = _error(reply, "ambiguous", "candidates")
    candidates = error.get("candidates")
    require(isinstance(candidates, list) and len(candidates) >= 2, "ambiguous.candidates")
    expected = [note.loc() for note in expected_notes]
    return [] if key(candidates) == key(expected) else ["ambiguous.candidates"]


def check_no_leak(text, forbidden):
    """Report labels of any hidden tokens found in `text` without quoting them."""
    issues = []
    for label, token in sorted(forbidden.items()):
        if token and token in text:
            issues.append(f"leaked hidden {label}")
    return issues
