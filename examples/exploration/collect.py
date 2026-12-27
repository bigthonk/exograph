"""Propose questions from one reader's current, explicitly selected exploration notes."""

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import explore
from explore import require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "investigations"))


def checked(value):
    """Cuts can occur at any level, including inside a link or observation."""
    if isinstance(value, dict):
        require("cut" not in value)
        for child in value.values():
            checked(child)
    elif isinstance(value, list):
        for child in value:
            checked(child)
    return value


def reference(loc):
    return f'{loc["vault"]}/{loc["note"]}#^{loc["line_id"]}'


def read_note(call, vault, name):
    """Match every physical entry to exactly one indexed hit and one detailed line."""
    path = f"exploration/{name}.md"
    target = dict(vault=vault, note=path)
    search = checked(call("search", dict(vault=[vault], scope=["notes"], path=path,
                                         mode="literal", query="- [", verbosity="detailed",
                                         limit=100)))
    require(search["vaults"] == [vault] and search["more"] is False)
    require(not {"partial", "unindexed", "skipped", "cursor", "match"} & search.keys())
    # read also accepts titles. Do not try it without an exact path match.
    hits = {}
    for hit in search["hits"]:
        require(hit["scope"] == "notes")
        require(hit["loc"]["vault"] == vault and hit["loc"]["note"] == path)
        number = hit["loc"]["lines"][0]
        require(number not in hits)
        hits[number] = hit
    require(0 < len(hits) <= 100)

    read = checked(call("read", dict(target, verbosity="detailed", max_lines=200)))
    require(read["vaults"] == [vault] and read["truncated"] is False and "next" not in read)
    require(not read.get("drift"))
    digest = sha256(read["text"].encode()).hexdigest()
    note = dict(target, checksum="sha256:" + digest)
    require(read["loc"] == note)
    raw = read["text"].split("\n")
    require(raw[0] == "# " + name)
    entries = [(i, s) for i, s in enumerate(raw, 1) if i > 1 and s]
    require(len(entries) == len(hits) == len(read["lines"]))
    result, superseded = [], []
    for (i, quote), line in zip(entries, read["lines"]):
        hit = hits[i]
        loc = dict(note, lines=[i, i], line_id=sha256(quote[2:].encode()).hexdigest()[:12])
        require(hit["loc"] == loc == line["loc"] and hit["line"] == line and hit["text"] == [quote])
        require(line["provenance"] == "stated")
        require(line["sources"] == [] and line["anchors"] == [])
        by = line.get("superseded_by", [])
        require(hit.get("superseded_by", []) == by)
        valid = {"from": line["date"]}
        if by:
            require(line["category"] in ("premise", "supersedes") and len(by) == 1)
            superseded.append(dict(line=i, by=by))
            valid["to"] = line["valid"]["to"]
        require(line["valid"] == valid)
        require(date.fromisoformat(line["date"]) <= date.today())
        prefix = f'- [{line["category"]}] '
        suffix = f' #stated ({line["date"]})'
        require(quote.startswith(prefix) and quote.endswith(suffix))
        result.append((loc, line["category"], quote[len(prefix):-len(suffix)], line))
    require(read.get("superseded", []) == superseded)
    return note["checksum"], result


def check_links(call, vault, paths, locations, copies, replacements):
    """Cross-check each typed pointer against the exact edge in both directions."""
    relations = [("endorses", start, end) for start, end in copies.items()]
    relations.extend(("supersedes", new, old) for old, new in replacements.items())
    for path in paths:
        expected = {(kind, start, end) for kind, start, end in relations
                    if path in (locations[start]["note"], locations[end]["note"])}
        reply = checked(call("links", dict(vault=vault, note=path, direction="both",
                                            kind=["relation"], depth=1, limit=100)))
        require(isinstance(reply["vaults"], list) and vault in reply["vaults"])
        require(reply["more"] is False and "cursor" not in reply)
        # Ungrouped replies must include the list even when empty (eval/mcp.py).
        require(isinstance(reply["edges"], list))
        for edge in reply["edges"]:
            require(edge["kind"] == "relation" and edge["depth"] == 1)
            start, end = edge["from"], edge["to"]
            require(start == locations[reference(start)] and end == locations[reference(end)])
            expected.remove((edge["name"], reference(start), reference(end)))
        require(not expected)


def recover(request, request_ref, receipt, result):
    """Check the disposable retry handoff without opening its private ledger."""
    import investigate

    require(set(receipt) == {"request_ref", "attempt"} and receipt["request_ref"] == request_ref)
    require(request["test_id"] == investigate.TEST and request["decision_refs"] == [])
    require(request["outcome_rules"] == investigate.PLAN["outcome_rules"])
    require(explore.count(request["max_attempts"]) == 1)
    explore.text(request["question"])
    require(len(explore.strings(request["hypotheses"])) == len(request["hypotheses"]) == 2)
    attempt = receipt["attempt"]
    require(set(attempt) == {"id", "ref", "counts", "error"})
    for key in ("id", "ref"):
        require(re.fullmatch(r"[a-f0-9]{32}", attempt[key]))
    if attempt["error"] is not None:
        require(attempt["counts"] is None)
        explore.text(attempt["error"])
    expected = investigate.result(request, attempt)
    require(investigate.canonical(result) == investigate.canonical(expected))
    return dict(request_ref=request_ref, result_ref=attempt["ref"], counts=attempt["counts"])


def history(entries, projects, receipts, premises, replacements):
    """An explicit scope entry distinguishes an empty register from missing history."""
    requests, request_refs, recovered = {}, {}, {}
    attempts, outputs, used = set(), set(), set()
    for i, (loc, kind, data, line) in enumerate(entries):
        require(line["pointers"] == [])
        if i == 0:
            require(kind == "scope" and sorted(data.split()) == sorted(projects))
            continue
        item = json.loads(data, object_pairs_hook=explore.unique_object)
        if kind == "request":
            require(item["id"] not in requests)
            requests[item["id"]] = {"request": item}
            request_refs[item["id"]] = reference(loc)
            continue
        if kind == "premises":
            # Bind an existing closure without rewriting its line or receipt.
            entry = recovered[item.pop("closed_ref")]
            recovery = entry["recovery"]
            require("conditions" not in recovery)
            recovery["premises_ref"] = reference(loc)
            recovery["conditions"] = compare(item, explore.count(entry["closed_seq"]),
                                              premises, replacements)
            continue
        require(kind == "closed")
        result = item["result"]
        key = result["request_id"]
        entry = requests[key]
        require("result" not in entry and result["attempt_id"] not in attempts)
        attempts.add(result["attempt_id"])
        if "receipt_ref" in item:
            ref = item.pop("receipt_ref")
            verified = recover(entry["request"], request_refs[key], receipts[ref], result)
            require(verified["result_ref"] not in outputs)
            outputs.add(verified["result_ref"])
            used.add(ref)
            entry["recovery"] = dict(verified, closed_ref=reference(loc))
            recovered[reference(loc)] = entry
            # Only the shared line is readable here. The executor ID is opaque.
            result["result_refs"] = [ref]
        else:
            require(receipts.keys().isdisjoint(result["result_refs"]))
        require(set(item) == {"closed_seq", "result"})
        entry.update(item)
    require(used == receipts.keys())
    return list(requests.values())


# The two conditions of the disposable executor in investigations/retry.py.
# Only an explicit replacement can change one. Never infer a policy from prose.
CONDITIONS = {"retry_policy": ("refresh_once", "check_first"),
              "measurement_point": ("after_rebuild", "before_rebuild")}


def premise(data, line):
    seq, key, value = data.split()
    require(re.fullmatch(r"[0-9]+", seq) and key in CONDITIONS)
    require(value in CONDITIONS[key] or value == "revoked")
    return dict(seq=int(seq), key=key, value=value, line=line)


def check_replacements(premises, replacements, locations):
    """Increasing event numbers make the verified chains acyclic."""
    for ref, source in premises.items():
        line = source["line"]
        if ref not in replacements:
            require(not line.get("superseded_by"))
            continue
        new = replacements[ref]
        successor = premises[new]
        require(line["superseded_by"] == [locations[new]])
        require(line["date"] <= line["valid"]["to"] == successor["line"]["date"])
        require(source["key"] == successor["key"] and source["seq"] < successor["seq"])
    require(replacements.keys() <= premises.keys())


def compare(pins, closed, premises, replacements):
    require(isinstance(pins, dict) and pins.keys() == CONDITIONS.keys())
    conditions = {}
    for key, values in CONDITIONS.items():
        ref = explore.text(pins[key])
        if ref not in premises:
            # Do not echo arbitrary register text or probe another vault.
            conditions[key] = dict(status="unverified")
            continue
        original = premises[ref]
        require(original["key"] == key and original["value"] == values[0])
        require(original["seq"] <= closed)
        current = ref
        while current in replacements:
            current = replacements[current]
            require(premises[current]["seq"] > closed)
        value = premises[current]["value"]
        status = "holds" if value == original["value"] else "changed"
        conditions[key] = dict(original_ref=ref, original=original["value"],
                               current_ref=current, current=value,
                               status="unverified" if value == "revoked" else status)
    return conditions


def _snapshot(call, vault, chain, policy):
    status = checked(call("status", {}))
    server = status["server"]
    require(server["chain"] == chain and "config_error" not in server)
    require(isinstance(server["vaults"], list) and vault in server["vaults"])
    require(status["vault"]["skipped"] == {"oversize": 0, "unreadable": 0})
    projects = policy["projects"]
    revision, register = read_note(call, vault, "history")
    receipts = {}
    revisions = [revision]
    records, context, locations, copies = [], [], {}, {}
    premises, replacements = {}, {}
    for project in projects:
        revision, entries = read_note(call, vault, project)
        revisions.append(revision)
        for i, (loc, kind, data, line) in enumerate(entries):
            pointers = line["pointers"]
            ref = reference(loc)
            require(ref not in locations)
            locations[ref] = loc
            if i == 0:
                require(kind == "project" and data == project and pointers == [])
            elif kind in ("endorsed", "supersedes"):
                pointer, = pointers
                require(pointer["resolved"] is True)
                target = f'{pointer["target"]}#^{pointer["line_id"]}'
                old = f"{vault}/{target}"
                if kind == "endorsed":
                    require(pointer["type"] == "endorses" and data == f"repeats [[{target}]]")
                    copies[ref] = old
                else:
                    suffix = f" [[{target}]]"
                    require(pointer["type"] == "supersedes" and data.endswith(suffix))
                    require(old not in replacements)
                    replacements[old] = ref
                    premises[ref] = premise(data[:-len(suffix)], line)
            elif kind == "premise":
                require(pointers == [])
                premises[ref] = premise(data, line)
            elif kind == "receipt":
                require(pointers == [])
                receipts[ref] = json.loads(data, object_pairs_hook=explore.unique_object)
                context.append(ref)
            elif kind == "context":
                require(pointers == [] and data.strip())
                context.append(ref)
            else:
                require(kind == "finding" and pointers == [])
                seq, trigger, symptom = data.split()
                require(re.fullmatch(r"[0-9]+", seq))
                records.append(dict(ref=ref, project=project, seq=int(seq),
                                    trigger=trigger, symptom=symptom))
    paths = [f"exploration/{p}.md" for p in ["history", *projects]]
    check_replacements(premises, replacements, locations)
    check_links(call, vault, paths, locations, copies, replacements)
    # Copies of conditions are neither observations nor policy changes.
    aliases = {ref: dict(ref=ref, repeats=old) for ref, old in copies.items()}
    roots = explore.origins({**premises, **{r["ref"]: r for r in records}, **aliases})
    records.extend(row for ref, row in aliases.items() if roots[ref] not in premises)
    prior = history(register, projects, receipts, premises, replacements)
    refs = [row["ref"] for row in records]
    return revisions, dict(policy=policy, complete=True, records=records, history=prior,
                           readable_refs=refs, readable_context_refs=context + refs)


def retry_reviews(entries):
    """A pinned closure replaces the ordinary fresh-failure rule for this test."""
    key = "retry_after_ack_loss"
    trials = [entry for entry in entries if entry["request"]["test_id"] == key]
    if not any("conditions" in entry.get("recovery", {}) for entry in trials):
        return {}
    if any("result" not in entry for entry in trials):
        return {key: None}
    closed = max(explore.count(entry["closed_seq"]) for entry in trials)
    latest, = [entry for entry in trials if entry["closed_seq"] == closed]
    recovery = latest.get("recovery", {})
    if "conditions" not in recovery:
        return {}
    changes = {name: check for name, check in recovery["conditions"].items()
               if check["status"] == "changed"}
    if not changes:
        return {key: None}
    return {key: dict(
        review=dict(test_id=key, request_id=latest["request"]["id"],
                    closed_ref=recovery["closed_ref"],
                    evidence_refs=[check["current_ref"] for check in changes.values()]),
        novelty_reason="Review applicability after a change in " + ", ".join(changes) + ".",
        estimated_resources=dict(minutes=explore.TESTS[key].minutes),
        stop_condition="Stop at review. A different procedure needs separate approval.")}


def collect(call, vault, chain, policy, *, allow_cross_project=False):
    """Run two bounded passes. A changed answer invalidates the entire proposal."""
    try:
        projects = policy["projects"]
        require(0 < len(explore.strings(projects)) == len(projects) <= 8)
        require(len(projects) == 1 or allow_cross_project is True)
        require(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", p)
                    and p.lower() != "history" for p in projects))
        require(re.fullmatch(r"org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*", vault))
        revisions, data = _snapshot(call, vault, chain, policy)
        require(_snapshot(call, vault, chain, policy) == (revisions, data))
        report = explore.select(data, reviews=retry_reviews(data["history"]))
        recovered = {entry["request"]["id"]: entry["recovery"]
                     for entry in data["history"] if "recovery" in entry}
        # Check the whole register even if topic selection hides some results.
        if any(check["status"] == "unverified" for recovery in recovered.values()
               for check in recovery.get("conditions", {}).values()):
            report.update(coverage="incomplete", candidates=[])
        for item in report["prior"]:
            if item["request_id"] in recovered:
                item["recovery"] = recovered[item["request_id"]]
        return report
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError,
            ImportError, OSError, subprocess.SubprocessError):
        return explore.propose({"complete": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="chain", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--project", action="append", required=True)
    parser.add_argument("--allow-cross-project", action="store_true")
    parser.add_argument("--topic", action="append", required=True)
    parser.add_argument("--minutes", type=int, required=True)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--per-topic", type=int, default=1)
    args = parser.parse_args()
    command = [args.binary, "call", "--root", args.root, "--as", args.actor]
    for identity in args.chain:
        command.extend(["--for", identity])

    def call(tool, params):
        try:
            run = subprocess.run([*command, tool, json.dumps(params)], stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            print(f"Exograph {tool} failed. Check the binary, root and caller.", file=sys.stderr)
            raise
        return json.loads(run.stdout, object_pairs_hook=explore.unique_object)

    policy = dict(projects=args.project, topics=args.topic, minutes=args.minutes,
                  limit=args.limit, per_topic=args.per_topic)
    report = collect(call, args.vault, args.chain + [args.actor], policy,
                     allow_cross_project=args.allow_cross_project)
    print(json.dumps(report, indent=2))
    return 0 if report["coverage"] == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
