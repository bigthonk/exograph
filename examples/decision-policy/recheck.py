"""Compare pinned claims, their relations and marked source passages in one vault."""

import hashlib
import re

from evaluate import Hold, fields, require, valid_name
from mcp_http import Failure


def checked(condition):
    require(condition, "unverifiable_evidence")


def note_path(path):
    return (valid_name(path) and path.endswith(".md") and "\\" not in path
            and all(part and not part.startswith(".") for part in path.split("/")))


def complete(value):
    if isinstance(value, dict):
        return "cut" not in value and all(complete(v) for v in value.values())
    if isinstance(value, list):
        return all(complete(v) for v in value)
    return True


def read(client, vault, path, notes):
    if path not in notes:
        body = client.tool("read", dict(vault=vault, note=path, verbosity="detailed", max_lines=2000))
        checked(complete(body) and body["vaults"] == [vault] and body["truncated"] is False
                and "next" not in body and isinstance(body["text"], str))
        checksum = "sha256:" + hashlib.sha256(body["text"].encode()).hexdigest()
        checked(body["loc"] == dict(vault=vault, note=path, checksum=checksum))
        notes[path] = body
    return notes[path]


def claim_line(note, key, actor, policy):
    matches = [line for line in note["lines"] if line["loc"]["line_id"] == key]
    require(len(matches) == 1, "unverifiable_claim")
    line = matches[0]
    number = line["loc"]["lines"][0]
    rows = note["text"].split("\n")
    checked(type(number) is int and 1 <= number <= len(rows)
            and line["loc"] == dict(note["loc"], lines=[number, number], line_id=key))
    quote = rows[number - 1].lstrip()
    checked(quote.startswith("- [") and hashlib.sha256(quote[2:].strip().encode()).hexdigest()[:12] == key)
    author = line["author"]
    principal = policy["principals"][actor]
    checked(author["actor"] == actor and author["kind"] == principal["kind"]
            and author["origin"] == "record"
            and (principal["kind"] != "ai" or author["owners"] == {actor: principal["owner"]}))
    return line


def relations(client, loc):
    result = client.tool("links", dict(vault=loc["vault"], note=loc["note"], line_id=loc["line_id"],
                                       kind=["relation"], direction="both", limit=100))
    checked(complete(result) and isinstance(result["vaults"], list) and loc["vault"] in result["vaults"]
            and result["more"] is False and "cursor" not in result and isinstance(result["edges"], list))
    for edge in result["edges"]:
        checked(edge["kind"] == "relation" and edge["depth"] == 1
                and edge["from"]["vault"] == edge["to"]["vault"] == loc["vault"]
                and loc in (edge["from"], edge["to"]))
    return result["edges"]


def reviews(key, lines, edges):
    loc = lines[key]["loc"]
    incoming = set()
    for edge in edges:
        if edge["to"] != loc:
            continue
        origin, name = edge["from"], edge["name"]
        if name == "mentions":
            continue
        other = lines.get(origin.get("line_id"))
        if not other:
            changes = {"contradicts": "new_contradiction", "endorses": "new_endorsement",
                       "supersedes": "claim_superseded"}
            checked(name in changes)
            return dict(status="reconsider", reason=changes[name])
        checked(other["loc"] == origin)
        incoming.add((origin["line_id"], name))
    checked(incoming == {(other, p["type"]) for other, line in lines.items()
                         for p in line["pointers"] if p["line_id"] == key})


def check_claim(client, case, key, lines, notes):
    claim, line = case["claims"][key], lines[key]
    if line.get("superseded_by"):
        reason = "endorsement_superseded" if line["category"] == "endorsed" else "claim_superseded"
        return dict(status="reconsider", reason=reason)
    checked(line["category"] in ("decision", "endorsed", "contradiction")
            and not line["anchors"] and "to" not in line.get("valid", {}))
    edges = relations(client, line["loc"])
    change = reviews(key, lines, edges)
    if change:
        return change
    outgoing = [edge for edge in edges if edge["from"] == line["loc"]]

    # One direct citation per line at most. Endorsements may inherit their source.
    checked(len(line["sources"]) == len(claim["sources"]) <= 1)
    if claim["sources"]:
        source = claim["sources"][0]
        path, sep, marker = source.rpartition("@")
        checked(sep and path.startswith("sources/") and note_path(path)
                and re.fullmatch(r"[A-Za-z0-9_-]+", marker)
                and line["sources"][0]["resolved"] is True and line["sources"][0]["at"] == marker)
        source_note = read(client, case["vault"], path, notes)
        checked(any(e["name"] == "src" and e["to"] == source_note["loc"] for e in outgoing))
        messages = [row for row in source_note["text"].split("\n") if row.split(maxsplit=1)[:1] == [marker]]
        require(len(messages) == 1 and messages[0].startswith(marker + " ")
                and messages[0][len(marker):].strip(), "unverifiable_observation")
        if messages[0] != marker + " " + case["observations"][source]:
            return dict(status="reconsider", reason="changed_observation", marker=marker)

    # Check the actual targets as well as the pointer IDs. A title can move.
    pointers = line["pointers"]
    checked(len(outgoing) == len(pointers) + len(claim["sources"]))
    expected = {"endorsed": "endorses", "contradiction": "contradicts"}.get(line["category"])
    checked(bool(pointers) == bool(expected))
    for pointer in pointers:
        parent = pointer["line_id"]
        checked(pointer["resolved"] is True and pointer["type"] == expected and parent in lines
                and any(e["name"] == expected and e["to"] == lines[parent]["loc"] for e in outgoing))
    parents = {p["line_id"] for p in pointers if p["type"] == "endorses"}
    checked(parents == set(claim["depends_on"])
            and all(case["claims"][p]["option"] == claim["option"] for p in parents))


def check_evidence(client, policy, case, aliases, paths):
    notes, lines = {}, {}
    try:
        for key, path in sorted(paths.items()):
            note = read(client, case["vault"], path, notes)
            lines[key] = claim_line(note, key, aliases[case["claims"][key]["by"]], policy)
        for key in lines:
            change = check_claim(client, case, key, lines, notes)
            if change:
                return dict(change, claim=key)
    except Hold as exc:
        return dict(status="hold", reason=str(exc), claim=key)
    except (Failure, KeyError, TypeError, ValueError, IndexError, AttributeError):
        return dict(status="hold", reason="unverifiable_evidence", claim=key)


def recheck(client, policy, case, aliases, assessment, history):
    fields(history, "assessment notes", "invalid_history")
    prior, paths = history["assessment"], history["notes"]
    require(any(prior == dict(assessment, reason=reason)
                for reason in ("verified_caller", "verified_delegation")), "invalid_history")
    require(isinstance(paths, dict) and paths.keys() == case["claims"].keys()
            and all(re.fullmatch("[0-9a-f]{12}", key) and note_path(path)
                    for key, path in paths.items()), "invalid_history")

    # MCP has no transaction spanning reads and links. Confirm a positive result
    # with another complete pass, without carrying any cached notes across it.
    for _ in range(2):
        change = check_evidence(client, policy, case, aliases, paths)
        if change:
            return dict(change, previous_assessment=prior)
    return dict(assessment, status="current", previous_assessment=prior)
