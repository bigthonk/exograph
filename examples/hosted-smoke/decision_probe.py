"""Compare one public decision and endorsement in B's view of a single vault."""

from datetime import date, datetime, timezone
import hashlib
from pathlib import Path
import re
import sys

from mcp_http import Failure, dig, wrong

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "current-answer"))
from endorsement import is_endorsement

LINE_ID, CHECKSUM = re.compile(r"[0-9a-f]{12}"), re.compile(r"sha256:[0-9a-f]{64}")


def require(condition):
    if not condition:
        raise wrong("decision_unverified", "the decision evidence is incomplete, ambiguous or inconsistent")


def line_number(loc, vault):
    require(dig(loc, "vault") == vault and "cut" not in loc
            and isinstance(loc.get("note"), str) and loc["note"].endswith(".md")
            and isinstance(loc.get("line_id"), str) and LINE_ID.fullmatch(loc["line_id"])
            and isinstance(loc.get("checksum"), str) and CHECKSUM.fullmatch(loc["checksum"]))
    span = loc.get("lines")
    require(isinstance(span, list) and len(span) == 2 and all(type(n) is int for n in span)
            and 1 <= span[0] == span[1])
    return span[0]


def selected(body, line_id, role, today):
    """Bind detailed metadata to one physical line of the checksum-verified note."""
    rows = body.get("lines")
    require(isinstance(rows, list))
    matches = [row for row in rows if dig(row, "loc", "line_id") == line_id]
    require(len(matches) == 1)
    row = matches[0]
    loc = row["loc"]
    n = line_number(loc, body["loc"]["vault"])
    lines = body["text"].split("\n")
    require(n <= len(lines) and "cut" not in row and loc == dict(body["loc"], line_id=line_id, lines=[n, n]))
    text = lines[n - 1].lstrip().removeprefix("- ").rstrip()
    require(hashlib.sha256(text.encode()).hexdigest()[:12] == line_id)
    category = row.get("category")
    require(isinstance(category, str) and (text.startswith("[" + category + "]")
            or category == "supersedes" and text.startswith("[superseded]")))
    categories = ("decision", "supersedes") if role == "decision" else ("endorsed",)
    if category not in categories:
        raise Failure("decision", "wrong_category", "a selected line has the wrong category for its role")

    if role == "endorsement":
        require(is_endorsement(text, line_id, row.get("pointers", [])))

    replaced = row.get("superseded_by", [])
    summary = body.get("superseded", [])
    require(isinstance(replaced, list) and isinstance(summary, list))
    require([dig(item, "by") for item in summary if dig(item, "line") == n]
            == ([replaced] if replaced else []))
    for replacement in replaced:
        line_number(replacement, loc["vault"])
    valid = row.get("valid")
    require(isinstance(valid, dict))
    try:
        first = date.fromisoformat(valid["from"])
        until = date.fromisoformat(valid["to"]) if "to" in valid else None
    except (KeyError, TypeError, ValueError):
        raise wrong("decision_unverified", "a selected line has no usable validity dates") from None
    if replaced or today < first or (until and today >= until):
        raise Failure("decision", role + "_inactive", "a selected line is superseded or outside its validity dates")
    if category == "decision":
        return loc, None
    kind = "supersedes" if category == "supersedes" else "endorses"
    return loc, pointer(row, kind, text)


def pointer(row, kind, text):
    pointers = row.get("pointers")
    require(isinstance(pointers, list) and len(pointers) == 1)
    link = pointers[0]
    require(dig(link, "type") == kind and link.get("resolved") is True
            and isinstance(link.get("line_id"), str) and LINE_ID.fullmatch(link["line_id"])
            and isinstance(link.get("target"), str) and link["target"] and "cut" not in link
            and "[[%s#^%s]]" % (link["target"], link["line_id"]) in text)
    return link["line_id"]


def verify_decision(client, vaults, rule, rule_id, review, review_id):
    today = datetime.now(timezone.utc).date()
    decision, _ = selected(rule, rule_id, "decision", today)
    endorsement, target_id = selected(review, review_id, "endorsement", today)

    # A pointer names a title, and identical lines in different notes share an id.
    # Ask for the resolved endpoints, never look up a note named by the response.
    links = client.tool("links", dict(vault=decision["vault"], note=review["loc"]["note"],
                                      line_id=review_id, direction="out", kind=["relation"]))
    edges = links.get("edges")
    require(links.get("vaults") == vaults and links.get("more") is False
            and "cursor" not in links and "cut" not in links and isinstance(edges, list))
    matches = [edge for edge in edges if dig(edge, "name") == "endorses"]
    require(len(matches) == 1)
    edge = matches[0]
    target = edge.get("to")
    line_number(target, decision["vault"])
    require(edge.get("kind") == "relation" and "cut" not in edge and edge.get("from") == endorsement
            and target["line_id"] == target_id)
    if target["note"] == decision["note"]:
        require(target["checksum"] == decision["checksum"])
    if target["note"] != decision["note"] or target_id != rule_id:
        raise Failure("decision", "different_target", "the endorsement points to a different note or line")
    require(target == decision)
