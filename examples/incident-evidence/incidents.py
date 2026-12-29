"""Group explicitly attributed incident reports from selected Exograph sources."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decision-watch"))
import watch  # noqa: E402
from record import Client, Stop, was_cut  # noqa: E402
from watch import require  # noqa: E402


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(line):
    row = json.loads(line, object_pairs_hook=unique_fields)
    require(isinstance(row, dict))
    labels = {"component", "cause"}
    if row.get("kind") == "blocked":
        labels.update(("origin", "decision"))
    else:
        require(row.get("kind") == "verified_recovery")
    require(set(row) - {"text"} == labels | {"kind", "start", "at"})
    require(isinstance(row.get("text", ""), str))
    for key in labels:
        value = row[key]
        require(isinstance(value, str) and value.isprintable()
                and 0 < len(value) <= 128 and value == value.strip())
    require(type(row["at"]) is int and type(row["start"]) is int
            and 0 <= row["start"] <= row["at"])
    if row["kind"] == "verified_recovery":
        require(row["start"] < row["at"])
    return row


def read_source(client, vault, note):
    """Reject the entire source on a cut, path mismatch or malformed row."""
    require(note.startswith("sources/") and note.endswith(".md") and "\\" not in note
            and all(part not in ("", ".", "..") for part in note.split("/")))
    body = client.must("read", vault=vault, note=note, max_lines=2000)
    require(not was_cut(body) and body["truncated"] is False and "next" not in body
            and body["vaults"] == [vault])
    text = body["text"]
    require(isinstance(text, str))
    checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    loc = dict(vault=vault, note=note, checksum=checksum)
    require(all(body["loc"].get(k) == v for k, v in loc.items()))
    lines = text.split("\n")
    require(lines[0].removesuffix("\r") == "# Incident evidence")
    return [(parse(line), dict(loc, lines=[i, i]))
            for i, line in enumerate(lines[1:], 2) if line.strip()]


def summarize(rows, complete=True):
    by_interval = defaultdict(list)
    for row, loc in rows:
        by_interval[row["component"], row["cause"], row["start"]].append((row, loc))

    incidents = []
    previous_pair = None
    for (component, cause, start), events in sorted(by_interval.items()):
        reports = [r for r, _ in events if r["kind"] == "blocked"]
        ends = sorted({r["at"] for r, _ in events if r["kind"] == "verified_recovery"})
        origins = sorted({r["origin"] for r in reports})
        state = "recovered" if ends else "open"
        last = max((r["at"] for r in reports), default=start)
        if not reports or len(ends) > 1 or (ends and last >= ends[0]):
            state = "ambiguous"
        item = dict(
            component=component, cause=cause, start=start, verified_recoveries=ends,
            state=state, observations=len(reports), independent_origins=len(origins),
            origins=origins, decisions=sorted({r["decision"] for r in reports}),
            evidence=[loc for _, loc in events])
        incidents.append(item)

        # The interval reaching furthest overlaps every later start before
        # its end, even if a shorter intervening incident has already closed.
        pair = component, cause
        # A late poll disputes its own interval but cannot undo a verified close.
        end = ends[-1] if ends else float("inf")
        if pair != previous_pair or start >= until:
            furthest, until = item, end
        else:
            item["state"] = furthest["state"] = "ambiguous"
            if end > until:
                furthest, until = item, end
        previous_pair = pair

    blocked = {d for i in incidents if i["state"] == "open" for d in i["decisions"]}
    ambiguous = any(i["state"] == "ambiguous" for i in incidents)
    return dict(complete=complete, ambiguous=ambiguous, incidents=incidents,
                blocked=sorted(blocked) if complete else None)


def inspect(client, sources):
    visible = set(watch.readable_vaults(client))
    rows = []
    complete = True
    for vault, note in sorted(set(map(tuple, sources))):
        try:
            require(vault in visible)
            rows.extend(read_source(client, vault, note))
        except (Stop, ValueError, RecursionError):
            complete = False
    require(visible == set(watch.readable_vaults(client)))
    return summarize(rows, complete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--source", nargs=2, action="append", required=True,
                        metavar=("VAULT", "NOTE"))
    args = parser.parse_args()
    try:
        chain = args.owners + [args.actor]
        with Client(args.binary, args.root, chain, name="incident-evidence") as client:
            result = inspect(client, args.source)
    except (Stop, OSError, RuntimeError, ValueError, LookupError, TypeError, AttributeError):
        result = summarize([], complete=False)
    print(json.dumps(result, indent=2))
    return 0 if result["complete"] and not result["ambiguous"] else 1


if __name__ == "__main__":
    sys.exit(main())
