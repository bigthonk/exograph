"""Explain the visible evidence groups for one decision. Reads JSON on stdin."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

EXAMPLES = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(EXAMPLES / "decision-watch"))
import watch  # noqa: E402
from record import Client, Stop, key_of, was_cut  # noqa: E402
from watch import require  # noqa: E402

MAX_BYTES = 65536
MAX_GROUPS = 16
MAX_LEAVES = 64
UNAVAILABLE = {"status": "unknown", "groups": [], "qualifying": []}


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def label(value):
    require(isinstance(value, str) and value.isprintable() and 0 < len(value) <= 128)
    require(value == value.strip())


def parse(data, decision):
    """Exactly two operators, any_of over nonempty all_of lists. No recursive refs."""
    require(len(data) <= MAX_BYTES)
    rule = json.loads(data, object_pairs_hook=unique_object)
    require(set(rule) == {"decision", "any_of"} and rule["decision"] == decision)
    key = watch.parse(decision)
    groups = rule["any_of"]
    require(isinstance(groups, list) and 1 <= len(groups) <= MAX_GROUPS)
    seen = set()
    remaining = MAX_LEAVES
    for group in groups:
        require(set(group) == {"id", "all_of"})
        label(group["id"])
        require(group["id"] not in seen)
        seen.add(group["id"])
        leaves = group["all_of"]
        require(isinstance(leaves, list) and 1 <= len(leaves) <= remaining)
        remaining -= len(leaves)
        for leaf in leaves:
            label(leaf["role"])
            if leaf["ref"] is None:
                require(set(leaf) <= {"role", "ref", "kind"})
                if "kind" in leaf:
                    require(leaf["kind"] in ("observation", "human_choice"))
                continue
            require(set(leaf) == {"role", "ref", "source_id", "origin", "result"})
            watch.parse(leaf["ref"])
            require(leaf["ref"] != decision)
            label(leaf["origin"])
            require(re.fullmatch(r"sha256:[0-9a-f]{64}", leaf["source_id"]))
            require(leaf["result"] in ("met", "unmet"))
    return key, groups


def day(value):
    require(re.fullmatch(r"[0-9]{4}(-[0-9]{2}){0,2}", value))
    return date.fromisoformat(value + "-01" * (2 - value.count("-")))


def inspect(client, key, today):
    """Read one exact line and its direct relations in the same vault."""
    _, path, ident = key
    notes = {}
    obs, _ = watch.read_line(client, key, notes)
    require(sum(row["loc"]["line_id"] == ident for row in notes[path]["lines"]) == 1)
    sources, replacements = [], []
    disputed = False
    for edge in watch.relations(client, key):
        if edge["name"] == "src" and edge["from"] == obs["loc"]:
            sources.append(edge["to"])
        if "line_id" in edge["to"] and key_of(edge["to"]) == key:
            require(edge["to"] == obs["loc"])
            if edge["name"] == "contradicts":
                disputed = True
            if edge["name"] == "supersedes":
                replacements.append(edge["from"])
    require(sorted(replacements, key=key_of)
            == sorted(obs.get("superseded_by", []), key=key_of))
    valid = obs["valid"]
    start = day(valid["from"])
    end = day(valid["to"]) if "to" in valid else None
    if replacements:
        # A future replacement warrants review. Don't report an early withdrawal.
        require(end and end <= today)
        return obs, sources, "superseded"
    if today < start:
        return obs, sources, "not_yet_valid"
    if end and today >= end:
        return obs, sources, "expired"
    require(all(x["resolved"] for x in obs["sources"] + obs["pointers"]))
    require(all(x["drift"] == "none" for x in obs["anchors"]))
    return obs, sources, "disputed" if disputed else None


def check_leaf(client, leaf, vaults, today):
    unknown = dict(role=leaf["role"], status="unknown", reason="unavailable")
    if leaf["ref"] is None:
        if "kind" in leaf:
            unknown["kind"] = leaf["kind"]
        return dict(unknown, reason="unrecorded")
    key = watch.parse(leaf["ref"])
    if key[0] not in vaults:
        return unknown
    try:
        obs, sources, issue = inspect(client, key, today)
        require(len(obs["sources"]) == len(sources) == 1)
        source = sources[0]
        require(source["vault"] == key[0] and source["note"].startswith("sources/"))
        require(source["checksum"] == leaf["source_id"])
        body = client.must("read", vault=key[0], note=source["note"], max_lines=1)
        require(not was_cut(body) and body["loc"] == dict(source, lines=[1, 1]))
    except (Stop, KeyError, TypeError, ValueError, IndexError):
        return unknown
    reason = issue or leaf["result"]
    status = {"met": "qualifies", "disputed": "unknown"}.get(reason, "fails")
    return dict(leaf, source=source, provenance=obs["provenance"], status=status, reason=reason)


def check_group(client, group, vaults, today):
    checks = [check_leaf(client, leaf, vaults, today) for leaf in group["all_of"]]
    result = dict(id=group["id"], requirements=checks)
    # One witness per slot. Never combine partial alternatives.
    used = set()
    for check in checks:
        if check["status"] != "qualifies":
            continue
        source = check["source"]
        identities = {("origin", check["origin"]), ("bytes", check["source_id"]),
                      ("document", source["vault"], source["note"])}
        if used & identities:
            return dict(result, status="fails", reason="shared_origin")
        used.update(identities)
    states = {check["status"] for check in checks}
    return dict(result, status=next(s for s in ("fails", "unknown", "qualifies") if s in states))


def evaluate(client, key, groups, extra_vaults):
    today = date.today()
    visible = set(watch.readable_vaults(client))
    require(key[0] in visible)
    vaults = visible.intersection({key[0], *extra_vaults})
    obs, _, issue = inspect(client, key, today)
    require(obs["category"] == "decision" and not issue)
    results = [check_group(client, group, vaults, today) for group in groups]
    require(visible == set(watch.readable_vaults(client)))
    qualifying = [group["id"] for group in results if group["status"] == "qualifies"]
    states = {group["status"] for group in results}
    status = next(s for s in ("qualifies", "unknown", "fails") if s in states)
    return dict(decision=watch.ref(key), status=status, qualifying=qualifying, groups=results)


def review(groups, limit):
    """Each undecided all_of needs exactly its unknown slots. Use only reader-visible data."""
    routes = [(g["id"], [r for r in g["requirements"] if r["status"] == "unknown"])
              for g in groups if g["status"] == "unknown"]
    routes.sort(key=lambda route: len(route[1]))
    truncated = len(routes) > limit
    partial = truncated
    conditions, shared, alternatives = {}, {}, []
    for group, gaps in routes[:limit]:
        needs = []
        occurrences = {}
        for gap in gaps:
            condition = {k: gap[k] for k in ("role", "reason", "kind", "ref", "source_id")
                         if k in gap}
            if gap["reason"] == "unavailable":
                # Even equality of hidden references could disclose information.
                partial = True
                key = (group, len(needs))
            else:
                # Never let a shared prerequisite fill two slots in the same group.
                identity = tuple(condition.items()), gap.get("origin"), gap.get("result")
                count = occurrences.get(identity, 0)
                occurrences[identity] = count + 1
                key = (identity, count)
            if key not in shared:
                shared[key] = f"c{len(conditions) + 1}"
                conditions[shared[key]] = condition
            needs.append(shared[key])
        alternatives.append(dict(group=group, needs=needs))
    return dict(partial=partial, truncated=truncated, conditions=conditions, alternatives=alternatives)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--decision", required=True, help="vault:note.md#^line_id")
    parser.add_argument("--vault", action="append", default=[], help="additional evidence vault")
    parser.add_argument("--limit", type=int, choices=range(1, MAX_GROUPS + 1), default=MAX_GROUPS,
                        help="maximum alternatives in the review summary")
    args = parser.parse_args()
    try:
        key, groups = parse(sys.stdin.buffer.read(MAX_BYTES + 1), args.decision)
        with Client(args.binary, args.root, args.owners + [args.actor], name="joint-evidence") as client:
            report = evaluate(client, key, groups, args.vault)
        report["review"] = review(report["groups"], args.limit)
    except (Stop, OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        report = UNAVAILABLE
    print(json.dumps(report, indent=2))
    return {"qualifies": 0, "fails": 1, "unknown": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
