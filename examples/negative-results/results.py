"""Preview, save or compare experiment results in a local Exograph vault."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dev-memory"))
from memory import Session, Stop  # noqa: E402

NOTE = "experiments/negative-results.md"
CATEGORY = "experiment-v1"
PREMISES = {"hypothesis", "model", "conditions", "sample", "minimum", "sources"}
SOURCE = re.compile(r"sources/(?:[\w-][\w .-]*/)*[\w-][\w .-]*\.md")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Stop("Duplicate JSON field.")
    return obj


def encode(data):
    # Keep the words searchable without letting values introduce Markdown tokens
    # such as src:[[...]], code:// or a second author stamp.
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (text.replace("[[", r"\u005b\u005b").replace("#", r"\u0023")
            .replace("(", r"\u0028").replace("@", r"\u0040")
            .replace("code://", r"code\u003a//"))


def validate(data, *, capture):
    fields = PREMISES | {"outcome", "result"} if capture else PREMISES
    if not isinstance(data, dict) or set(data) != fields:
        raise Stop("Expected exactly these fields: " + ", ".join(sorted(fields)))
    conditions = data["conditions"]
    if not isinstance(conditions, dict) or not conditions:
        raise Stop("Give at least one test condition.")
    words = [data["hypothesis"], data["model"], *conditions, *conditions.values()]
    if capture:
        words.append(data["result"])
    if not all(isinstance(s, str) and s.strip() and s == s.strip() and s.isprintable()
               for s in words):
        raise Stop("Use nonempty single-line strings without outer whitespace.")
    for key, lower in (("sample", 0), ("minimum", 1)):
        if type(data[key]) is not int or data[key] < lower:
            raise Stop(f"{key} must be an integer of at least {lower}.")
    sources = data["sources"]
    if (not isinstance(sources, list) or not 1 <= len(sources) <= 20
            or not all(isinstance(p, str) and len(p) <= 500 and SOURCE.fullmatch(p)
                       for p in sources)
            or len(set(sources)) != len(sources)):
        raise Stop("Give 1 to 20 distinct Markdown paths under sources/ in this vault.")
    if capture:
        if data["outcome"] not in ("refuted", "failed", "inconclusive"):
            raise Stop("Choose refuted, failed or inconclusive.")
        if data["outcome"] == "refuted" and data["sample"] < data["minimum"]:
            raise Stop("Sample below minimum. Record a failed or inconclusive run.")


def revisions(session, vault, paths):
    """Even a one-line read gives the checksum of the entire note."""
    versions = {}
    for path in sorted(paths):
        body = session.found("read", vault=vault, note=path, max_lines=1)
        loc = body and body["loc"]
        if not loc or body.get("cut") or loc["vault"] != vault or loc["note"] != path:
            versions[path] = None
        else:
            versions[path] = loc["checksum"]
    return versions


def draft(session, vault, note, data):
    session.writable(vault)
    pins = revisions(session, vault, data["sources"])
    if None in pins.values():
        raise Stop("A source is unavailable in this vault.")
    text = encode(dict(data, revisions=pins))
    if len(text) > 2000:
        raise Stop("This record exceeds the 2,000 character observation limit.")
    observation = dict(category=CATEGORY, text=text, provenance="stated",
                       sources=[{"title": path} for path in data["sources"]])
    args = dict(vault=vault, note=NOTE, observations=[observation])
    if note is None:
        args["title"] = "Negative results"
    else:
        args["expected_checksum"] = note["checksum"]
    return args


def decode(line):
    # Match the server's typed observation to its exact Markdown line (§4.4).
    content = line["text"].strip().removeprefix("- ")
    if hashlib.sha256(content.encode()).hexdigest()[:12] != line["loc"]["line_id"]:
        raise Stop("Experiment location and text disagree.")
    raw = content.removeprefix(f"[{CATEGORY}] ")
    obj, end = json.JSONDecoder(object_pairs_hook=unique).raw_decode(raw)
    if not isinstance(obj, dict) or not isinstance(obj.get("revisions"), dict):
        raise Stop("Missing source revisions.")
    pins = obj.pop("revisions")
    validate(obj, capture=True)
    if (not raw[end:].startswith(" #stated ") or line["provenance"] != "stated"
            or [s["target"] for s in line["sources"]] != obj["sources"]
            or set(pins) != set(obj["sources"])
            or not all(isinstance(v, str) and re.fullmatch("sha256:[0-9a-f]{64}", v)
                       for v in pins.values())):
        raise Stop("Invalid experiment record or citations.")
    return obj, pins


def premises(data, versions):
    return {
        "model": data["model"], "minimum": data["minimum"], "sample": data["sample"],
        **{"conditions." + key: value for key, value in data["conditions"].items()},
        **{path: versions[path] for path in data["sources"]},
    }


def lookup(session, vault, note, proposal):
    runs = []
    current = {}
    for line in note["lines"] if note else []:
        if line["category"] != CATEGORY or line.get("superseded_by"):
            continue
        run, pins = decode(line)
        if run["hypothesis"] != proposal["hypothesis"]:
            continue
        paths = set(pins) | set(proposal["sources"])
        current.update(revisions(session, vault, paths - current.keys()))
        old = premises(run, pins)
        new = premises(proposal, current)
        missing = sorted(p for p in paths if current[p] is None)
        changed = {k: {"recorded": old.get(k), "proposed": new.get(k)}
                   for k in sorted(old.keys() | new.keys())
                   if k not in missing and old.get(k) != new.get(k)}
        matched = sorted(k for k in old.keys() & new.keys() if old[k] == new[k])
        if missing or any(not s["resolved"] for s in line["sources"]):
            assessment = "unknown"
        elif changed:
            assessment = "new question"
        elif run["outcome"] == "refuted":
            assessment = "previously refuted under these premises"
        else:
            assessment = "open"
        runs.append(dict(run=run, revisions=pins, line_id=line["loc"]["line_id"],
                         actor=line["author"]["actor"], written=line.get("written"),
                         matched=matched, changed=changed, unavailable=missing,
                         assessment=assessment))
    return dict(status="found" if runs else "unknown", runs=runs,
                sufficient_sample=proposal["sample"] >= proposal["minimum"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=["preview", "save", "lookup"])
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--vault", required=True)
    parser.add_argument("--confirm")
    args = parser.parse_args()
    if (args.action == "save") != (args.confirm is not None):
        parser.error("Only save requires --confirm from preview.")
    data = json.load(sys.stdin, object_pairs_hook=unique)
    validate(data, capture=args.action != "lookup")
    binary = shutil.which(os.environ.get("EXOGRAPH_BINARY", "exograph"))
    if not binary:
        raise Stop("Set EXOGRAPH_BINARY to the executable or put exograph on PATH.")
    config = dict(root=str(args.root.resolve()), project=None, binary=binary)
    with Session(config, [args.actor]) as session:
        note = session.note(args.vault, NOTE)
        if note and note["path"] != NOTE:
            raise Stop("The result note resolved to a different path.")
        if args.action == "lookup":
            return lookup(session, args.vault, note, data)
        write = draft(session, args.vault, note, data)
        preview = dict(root=config["root"], actor=args.actor, run=data, note_append=write)
        token = hashlib.sha256(json.dumps(preview, sort_keys=True).encode()).hexdigest()
        if args.action == "preview":
            return dict(preview, confirmation=token)
        if args.confirm != token:
            raise Stop("Confirmation does not match. Preview again.")
        reply = session.must("note_append", **write)
        return dict(vault=args.vault, note=NOTE, line_id=reply["written"][0]["line_id"])


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, sort_keys=True))
    except (Stop, ValueError, RecursionError, OSError) as error:
        sys.exit(str(error))
