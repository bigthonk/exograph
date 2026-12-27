"""Preview, save or compare experiment results and corrections in a local Exograph vault."""

import argparse
from collections import Counter, defaultdict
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
REVIEW = "experiment-review-v1"
RELATIONS = {"withdraw": "contradiction", "uphold": "endorsed"}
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


def validate_fields(data, fields):
    if not isinstance(data, dict) or set(data) != fields:
        raise Stop("Expected exactly these fields: " + ", ".join(sorted(fields)))
    sources = data["sources"]
    if (not isinstance(sources, list) or not 1 <= len(sources) <= 20
            or not all(isinstance(p, str) and len(p) <= 500 and SOURCE.fullmatch(p)
                       for p in sources)
            or len(set(sources)) != len(sources)):
        raise Stop("Give 1 to 20 distinct Markdown paths under sources/ in this vault.")


def validate_correction(data):
    validate_fields(data, {"line_id", "verdict", "reason", "sources"})
    if not isinstance(data["line_id"], str) or not re.fullmatch("[0-9a-f]{12}", data["line_id"]):
        raise Stop("Give the measurement's line ID as 12 lowercase hexadecimal characters.")
    if not isinstance(data["verdict"], str) or data["verdict"] not in RELATIONS:
        raise Stop("Choose withdraw or uphold.")
    check_words([data["reason"]])


def validate(data, *, capture):
    validate_fields(data, PREMISES | {"outcome", "result"} if capture else PREMISES)
    conditions = data["conditions"]
    if not isinstance(conditions, dict) or not conditions:
        raise Stop("Give at least one test condition.")
    check_words([data["hypothesis"], data["model"], *conditions, *conditions.values()])
    for key, lower in (("sample", 0), ("minimum", 1)):
        if type(data[key]) is not int or data[key] < lower:
            raise Stop(f"{key} must be an integer of at least {lower}.")
    if capture:
        check_words([data["result"]])
        if data["outcome"] not in ("refuted", "failed", "inconclusive"):
            raise Stop("Choose refuted, failed or inconclusive.")
        if data["outcome"] == "refuted" and data["sample"] < data["minimum"]:
            raise Stop("Sample below minimum. Record a failed or inconclusive run.")


def check_words(words):
    if not all(isinstance(s, str) and s.strip() and s == s.strip() and s.isprintable()
               for s in words):
        raise Stop("Use nonempty single-line strings without outer whitespace.")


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


def pointer(data):
    return f"[[{NOTE}#^{data['line_id']}]]"


def draft(session, vault, note, data):
    session.writable(vault)
    pins = revisions(session, vault, data["sources"])
    if None in pins.values():
        raise Stop("A source is unavailable in this vault.")
    record = dict(data, revisions=pins)
    category = CATEGORY
    replacements = []
    if "verdict" in data:
        category = RELATIONS[data["verdict"]]
        reviews = corrections_by_run(note["lines"])
        for line, prior, versions in reviews[data["line_id"]]:
            if (line.get("superseded_by") or recorded_actor(line) != session.chain[-1]
                    or prior != data):
                continue
            if versions == pins:
                raise Stop("Correction already recorded at " + line["loc"]["line_id"])
            # Refresh only this writer's identical claim. The new review and
            # its supersessions share the preview and one checksum-guarded append.
            replacements.append(pointer(line["loc"]))
        # Even a same-day reissue needs a distinct line ID. Otherwise the old
        # supersession pointer would also resolve to the new correction (§4.4).
        record["reviewed_checksum"] = note["checksum"]
        text = f"{REVIEW} {encode(record)} {pointer(data)}"
    else:
        text = encode(record)
    if len(text) > 2000:
        raise Stop("This record exceeds the 2,000 character observation limit.")
    observation = dict(category=category, text=text, provenance="stated",
                       sources=[{"title": path} for path in data["sources"]])
    observations = [observation]
    for old in replacements:
        observations.append(dict(observation, category="supersedes",
                                 text=f"Rechecked this review against revised evidence {old}"))
    args = dict(vault=vault, note=NOTE, observations=observations)
    if note is None:
        args["title"] = "Negative results"
    else:
        args["expected_checksum"] = note["checksum"]
    return args


def decode(line, *, correction=False):
    # Match the server's typed observation to its exact Markdown line (§4.4).
    content = line["text"].strip().removeprefix("- ")
    if hashlib.sha256(content.encode()).hexdigest()[:12] != line["loc"]["line_id"]:
        raise Stop("Experiment location and text disagree.")
    prefix = f"[{line['category']}] " + (REVIEW + " " if correction else "")
    raw = content.removeprefix(prefix)
    obj, end = json.JSONDecoder(object_pairs_hook=unique).raw_decode(raw)
    if not isinstance(obj, dict) or not isinstance(obj.get("revisions"), dict):
        raise Stop("Missing source revisions.")
    pins = obj.pop("revisions")
    suffix = ""
    if correction:
        if "reviewed_checksum" in obj:
            checksum = obj.pop("reviewed_checksum")
            if not isinstance(checksum, str) or not re.fullmatch("sha256:[0-9a-f]{64}", checksum):
                raise Stop("Invalid reviewed note checksum.")
        validate_correction(obj)
        suffix = " " + pointer(obj)
        if line["category"] != RELATIONS[obj["verdict"]]:
            raise Stop("Correction and relation disagree.")
    else:
        validate(obj, capture=True)
    if (not raw[end:].startswith(suffix + " #stated ") or line["provenance"] != "stated"
            or [s["target"] for s in line["sources"]] != obj["sources"]
            or set(pins) != set(obj["sources"])
            or not all(isinstance(v, str) and re.fullmatch("sha256:[0-9a-f]{64}", v)
                       for v in pins.values())):
        raise Stop("Invalid experiment record or citations.")
    return obj, pins


def recorded_actor(line):
    author = line["author"]
    actor = author["actor"]
    if author["origin"] == "record" and line.get("write_id") and author["chain"] == [actor]:
        return actor
    return None


def author_of_record(line):
    actor = recorded_actor(line)
    if actor and actor.startswith("person:") and line["author"]["kind"] == "human":
        return actor
    return None


def current_run(line):
    return line["category"] == CATEGORY and not line.get("superseded_by")


def target(lines, line_id):
    # Identical lines in a note share an ID and a pointer would affect both (§4.4).
    matches = [line for line in lines if current_run(line) and line["loc"]["line_id"] == line_id]
    if len(matches) != 1:
        raise Stop("Expected one current measurement with that ID in this vault.")
    return matches[0]


def corrections_by_run(lines):
    reviews = defaultdict(list)
    for line in lines:
        if (line["category"] in RELATIONS.values()
                and line["text"].strip().startswith(f"- [{line['category']}] {REVIEW} ")):
            data, pins = decode(line, correction=True)
            reviews[data["line_id"]].append((line, data, pins))
    return reviews


def check_correction(session, vault, run, review, current):
    line, data, pins = review
    superseded = bool(line.get("superseded_by"))
    if not superseded:
        current.update(revisions(session, vault, pins.keys() - current.keys()))
    relation = "contradicts" if data["verdict"] == "withdraw" else "endorses"
    expected = dict(type=relation, target=NOTE, line_id=run["loc"]["line_id"], resolved=True)
    verified = (not superseded and line["pointers"] == [expected]
                and all(s["resolved"] for s in line["sources"])
                and all(current[path] == pin for path, pin in pins.items()))
    writer = author_of_record(run)
    return dict(line_id=line["loc"]["line_id"], actor=line["author"]["actor"],
                reason=data["reason"], verdict=data["verdict"], sources=data["sources"],
                written=line.get("written"), revisions=pins, verified=verified, superseded=superseded,
                by_original_writer=writer is not None and author_of_record(line) == writer)


def premises(data, versions):
    return {
        "model": data["model"], "minimum": data["minimum"], "sample": data["sample"],
        **{"conditions." + key: value for key, value in data["conditions"].items()},
        **{path: versions[path] for path in data["sources"]},
    }


def lookup(session, vault, note, proposal):
    runs = []
    current = {}
    lines = note["lines"] if note else []
    reviews = corrections_by_run(lines)
    counts = Counter(line["loc"]["line_id"] for line in lines if current_run(line))
    for line in lines:
        if not current_run(line):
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
        line_id = line["loc"]["line_id"]
        corrections = [check_correction(session, vault, line, review, current)
                       for review in reviews[line_id]]
        active = [c for c in corrections if not c["superseded"]]
        verdicts = {c["verdict"] for c in active}
        if (missing or any(not s["resolved"] for s in line["sources"])
                or (active and counts[line_id] != 1)
                or any(not c["verified"] for c in active)):
            assessment = "unknown"
        elif "withdraw" in verdicts:
            settled = "uphold" not in verdicts and any(c["by_original_writer"] for c in active)
            assessment = "invalidated" if settled else "disputed"
        elif changed:
            assessment = "new question"
        elif run["outcome"] == "refuted":
            assessment = "previously refuted under these premises"
        else:
            assessment = "open"
        runs.append(dict(run=run, revisions=pins, line_id=line_id, corrections=corrections,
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
    correction = args.action != "lookup" and isinstance(data, dict) and "verdict" in data
    if correction:
        validate_correction(data)
        data["sources"].sort()
    else:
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
        preview = dict(root=config["root"], actor=args.actor, run=data)
        if correction:
            line = target(note["lines"] if note else [], data["line_id"])
            run, pins = decode(line)
            preview.update(run=run, revisions=pins, original_actor=line["author"]["actor"],
                           correction=data)
        write = draft(session, args.vault, note, data)
        preview["note_append"] = write
        token = hashlib.sha256(json.dumps(preview, sort_keys=True).encode()).hexdigest()
        if args.action == "preview":
            return dict(preview, confirmation=token)
        if args.confirm != token:
            raise Stop("Confirmation does not match. Preview again.")
        reply = session.must("note_append", **write)
        if reply.get("unresolved"):
            raise Stop("Saved with an unresolved pointer. Check the note before retrying.")
        return dict(vault=args.vault, note=NOTE, line_id=reply["written"][0]["line_id"])


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, sort_keys=True))
    except (Stop, ValueError, RecursionError, OSError) as error:
        sys.exit(str(error))
