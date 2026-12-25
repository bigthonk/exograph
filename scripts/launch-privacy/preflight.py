#!/usr/bin/env python3
"""Check public launch assets for private data before anyone publishes them.

    preflight.py check MANIFEST FOLDER [--review FILE] [--private-words FILE]
    preflight.py record MANIFEST FOLDER [--private-words FILE]

`check` reads every file in FOLDER and holds it against MANIFEST. `record` prints an empty
review record for the pictures and recordings, which a person fills in. README.md has the
manifest, the review and what no check can see.

Exit status: 0 good, 1 a check failed, 2 could not run, 3 a person still has to look.
Standard library only. Reads local files and nothing else. A value that fails is never printed.
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import stat
import sys

import readers
import text_rules
from readers import Unreadable

GOOD, FAILED, CANNOT_RUN, NEEDS_REVIEW = range(4)

TEXT = {".html", ".css", ".js", ".mjs", ".txt", ".md", ".json", ".vtt", ".svg"}
PICTURES = {".png", ".svg"}
RECORDINGS = {".mp4"}
MAX_BYTES = 256 * 1024 * 1024
MAX_TEXT = 8 * 1024 * 1024

# What a person confirms, one by one. README.md says how to look at each.
RECORDING_CHECKS = ("frames", "captions", "thumbnails", "real_activity", "network")
PICTURE_CHECKS = ("picture", "real_activity")


class CannotRun(Exception):
    """The message is fixed text and names no value."""


# --- JSON, strictly ---------------------------------------------------------------------


def no_repeats(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise Unreadable("a JSON object names a field twice")
    return found


def no_constant(_):
    raise Unreadable("not a JSON number")


def parse(text):
    try:
        return json.loads(text, object_pairs_hook=no_repeats, parse_constant=no_constant)
    except ValueError:
        raise Unreadable("not a JSON file") from None


def version_one(data):
    return type(data.get("version")) is int and data["version"] == 1


def load(path, what):
    """A file of the operator. What is wrong with it stops the run."""
    try:
        return pathlib.Path(path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise CannotRun(f"cannot read the {what}") from None


# --- the manifest -----------------------------------------------------------------------

FIELD_TYPES = ("text", "id", "identity", "number", "boolean", "date")
FIELD_PATH = re.compile(r"(?:\[\])*[A-Za-z_][\w-]*(?:\[\])*(?:\.[A-Za-z_][\w-]*(?:\[\])*)*|(?:\[\])+")


class Manifest:
    def __init__(self, text, private_terms):
        def need(true, message):
            if not true:
                raise CannotRun(f"the manifest is not valid: {message}")

        def strings(value):
            return isinstance(value, list) and all(isinstance(one, str) and one for one in value)

        try:
            data = parse(text)
        except Unreadable as error:
            raise CannotRun(f"the manifest is not valid: {error}") from None
        need(isinstance(data, dict) and version_one(data), "it needs `version` 1")
        need(set(data) <= {"version", "identities", "hosts", "known_tokens", "assets"},
             "a field at the top is not known")
        identities = data.get("identities", {})
        need(isinstance(identities, dict)
             and all(re.fullmatch(r"(?:person|agent|team):[a-z0-9][a-z0-9_-]*", ref) and strings(names)
                     for ref, names in identities.items()),
             "`identities` maps ids such as person:alice to lists of names")
        hosts = data.get("hosts", [])
        need(strings(hosts) and all(text_rules.public_host(host) for host in hosts),
             "`hosts` lists full public host names in lower case, each perhaps with a path")
        known = data.get("known_tokens", {})
        need(isinstance(known, dict) and all(len(token) >= 20 and isinstance(why, str) and why.strip()
                                             for token, why in known.items()),
             "`known_tokens` maps whole values of 20 characters or more to the reason each is public")
        self.policy = text_rules.Policy(identities, hosts, known, private_terms)
        need(not text_rules.check(text, self.policy, "json"),
             "it holds something that an asset may not hold. Keep private words out of it")
        assets = data.get("assets")
        need(isinstance(assets, dict) and assets, "`assets` lists the files")
        self.assets, self.recordings, thumbnails = assets, {}, set()
        for name, about in assets.items():
            parts = name.split("/")
            need(name.isprintable() and all(part not in ("", ".", "..") for part in parts) and "\\" not in name,
                 "an asset is named by its path in the folder, with forward slashes")
            need(isinstance(about, dict), "each asset has an object, which may be empty")
            kind = suffix(name)
            if kind == ".json":
                need(set(about) == {"fields"} and self.fields_good(about["fields"]),
                     "a JSON asset has `fields`: paths such as nodes[].label, each with a type")
            elif kind in RECORDINGS:
                need(set(about) == {"captions", "thumbnails"} and strings(about["captions"])
                     and strings(about["thumbnails"]),
                     "a recording has `captions` and `thumbnails`, which are lists of assets")
                need(all(one in assets and suffix(one) == ".vtt" for one in about["captions"])
                     and all(one in assets and suffix(one) in PICTURES for one in about["thumbnails"]),
                     "captions are .vtt assets, and thumbnails are .png or .svg assets")
                self.recordings[name] = [name, *about["captions"], *about["thumbnails"]]
                thumbnails.update(about["thumbnails"])
            else:
                need(not about, "only JSON assets and recordings have fields of their own")
        # What a person has to look at: (files, checks) for each recording and each other picture.
        self.reviews = {name: (files, RECORDING_CHECKS) for name, files in self.recordings.items()}
        self.reviews.update({name: ([name], PICTURE_CHECKS) for name in assets
                             if suffix(name) in PICTURES and name not in thumbnails})

    @staticmethod
    def fields_good(fields):
        def good(rule):
            if isinstance(rule, str):
                return rule in FIELD_TYPES
            if isinstance(rule, list):
                return bool(rule) and all(isinstance(one, str) for one in rule)
            return (isinstance(rule, dict) and set(rule) == {"identity_when"}
                    and isinstance(rule["identity_when"], dict) and len(rule["identity_when"]) == 1
                    and all(isinstance(values, list) and values and all(isinstance(v, str) for v in values)
                            for values in rule["identity_when"].values()))

        return (isinstance(fields, dict) and bool(fields)
                and all(FIELD_PATH.fullmatch(path) and good(rule) for path, rule in fields.items()))


def suffix(name):
    return pathlib.PurePosixPath(name).suffix


# --- the graph data ---------------------------------------------------------------------


def data_problems(value, fields, policy):
    """Every field must be on the manifest's list and hold what the list says."""
    problems = []
    inside = {path[:end] for path in fields for end in range(len(path))
              if path[end] == "." or path[end:end + 2] == "[]"}

    def leaf(value, rule, parent):
        if isinstance(rule, list):
            return isinstance(value, str) and value in rule
        if isinstance(rule, dict):
            (field, kinds), = rule["identity_when"].items()
            if not isinstance(value, str) or not isinstance((parent or {}).get(field), str):
                return False
            return parent[field] not in kinds or leaf(value, "identity", None)
        if rule == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if rule == "boolean":
            return isinstance(value, bool)
        if not isinstance(value, str):
            return False
        if rule == "identity":
            return value in policy.identities or value in policy.names
        if rule == "id":
            return bool(re.fullmatch(r"[A-Za-z0-9][\w:./-]{0,79}", value))
        return rule == "text" or readers.date(value)

    def walk(value, path, place, parent):
        if path in fields:
            if not leaf(value, fields[path], parent):
                problems.append((f"field {place}", "a value that is not what the manifest says"))
        elif path in inside or path == "":
            if isinstance(value, dict) and any(
                    one.startswith(f"{path}." if path else "") and (path or one[0] != "[") for one in fields):
                for number, (key, one) in enumerate(value.items(), 1):
                    child = f"{path}.{key}" if path else key
                    if re.fullmatch(r"[A-Za-z_][\w-]*", key) and (child in fields or child in inside):
                        walk(one, child, f"{place}.{key}" if place else key, value)
                    else:
                        problems.append((f"field number {number} of {place or 'the top'}",
                                         "a field that the manifest does not list"))
            elif isinstance(value, list) and (f"{path}[]" in fields or f"{path}[]" in inside):
                for number, one in enumerate(value, 1):
                    walk(one, f"{path}[]", f"{place}[{number}]", parent)
            else:
                problems.append((f"field {place}" if place else "the top", "a value that is not what the manifest says"))

    walk(value, "", "", None)
    return problems


# --- one asset --------------------------------------------------------------------------


def read_file(path):
    """The bytes of a regular file, never through a link."""
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise Unreadable("not a regular file")
    with open(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as file:
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Unreadable("too large for this check")
    if not data:
        raise Unreadable("empty")
    return data


def asset_problems(name, data, manifest):
    kind, policy, problems = suffix(name), manifest.policy, []
    if kind == ".png":
        return readers.png(data)
    if kind in RECORDINGS:
        return readers.mp4(data)
    if kind not in TEXT:
        raise Unreadable("a kind of file that this check does not read")
    if len(data) > MAX_TEXT:
        raise Unreadable("too large for this check")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unreadable("not UTF-8 text") from None
    problems = [(f"line {line}" if line else "the whole text", rule)
                for line, rule in text_rules.check(text, policy, kind[1:])]
    shown = None
    if kind == ".json":
        problems += data_problems(parse(text), manifest.assets[name]["fields"], policy)
    elif kind == ".css":
        problems += [(f"line {number}", "loads from or sends to another host")
                     for number, line in enumerate(text.split("\n"), 1) if readers.loads(line)]
    elif kind in (".html", ".svg", ".vtt"):
        more, shown = (readers.page(text) if kind == ".html" else readers.svg(data) if kind == ".svg"
                       else readers.vtt(text, policy.names))
        problems += more
        # A name can be cut up by tags and by the times of captions. A viewer still sees it whole.
        known = {rule for _, rule in problems}
        problems += [("the text as shown", rule) for rule in
                     sorted({rule for _, rule in text_rules.check(shown, policy, kind[1:])} - known)]
    return problems


# --- a run ------------------------------------------------------------------------------


def listing(folder):
    """Every file under a folder, by its path in it. A folder that cannot be read is an error."""
    def fail(error):
        raise CannotRun("cannot read the whole folder") from None

    if not os.path.isdir(folder):
        raise CannotRun("the folder is not there")
    names = []
    for place, folders, files in os.walk(folder, onerror=fail):
        for name in files + [one for one in folders if os.path.islink(os.path.join(place, one))]:
            names.append(pathlib.Path(place, name).relative_to(folder).as_posix())
    return sorted(names)


def examine(manifest, folder):
    """(problems by asset, digest by asset, problems with the folder)"""
    found = listing(folder)
    around = []
    for number, name in enumerate((name for name in found if name not in manifest.assets), 1):
        shown = name if text_rules.clean_name(name, manifest.policy) else f"file {number} (name withheld)"
        around.append((shown, "", "not in the manifest"))
    problems, digests = {}, {}
    for name in manifest.assets:
        problems[name] = []
        if name not in found:
            problems[name] = [("", "in the manifest but not in the folder")]
            continue
        try:
            data = read_file(os.path.join(folder, name))
            digests[name] = hashlib.sha256(data).hexdigest()
            problems[name] = asset_problems(name, data, manifest)
        except Unreadable as error:
            problems[name] = [("", f"cannot be checked: {error}")]
        except Exception:  # Damaged input can fail in any way, and the message may quote it.
            problems[name] = [("", "cannot be checked: unreadable or damaged")]
    return problems, digests, around


def review_state(entry, files, checks, digests):
    """What a review record lacks, or None if a person has cleared these very files."""
    if entry is None:
        return "nobody has recorded a review"
    if entry.get("files") != {name: digests[name] for name in files}:
        return "the files are not the ones that were reviewed"
    if not isinstance(entry.get("reviewer"), str) or not entry["reviewer"].strip():
        return "the review names no reviewer"
    if not isinstance(entry.get("date"), str) or not readers.date(entry["date"]):
        return "the review has no date such as 2026-12-24"
    given = entry.get("checks")
    if not isinstance(given, dict) or set(given) != set(checks):
        return "the review does not list the right checks"
    left = [check for check in checks if given[check] is not True]
    return f"not confirmed: {', '.join(left)}" if left else None


def read_reviews(path, manifest):
    if path is None:
        return {}
    try:
        data = parse(load(path, "review record"))
    except Unreadable as error:
        raise CannotRun(f"the review record is not valid: {error}") from None
    if (not isinstance(data, dict) or set(data) != {"version", "reviews"} or not version_one(data)
            or not isinstance(data["reviews"], dict)
            or not all(isinstance(entry, dict) and set(entry) == {"files", "reviewer", "date", "checks"}
                       for entry in data["reviews"].values())):
        raise CannotRun("the review record is not valid: start from what `record` prints")
    if not set(data["reviews"]) <= set(manifest.reviews):
        raise CannotRun("the review record names something that the manifest has no review for")
    return data["reviews"]


def read_private_terms(path):
    """(line, word) for each line of the operator's list. The words are never printed."""
    if path is None:
        return []
    lines = enumerate((line.strip() for line in load(path, "list of private words").splitlines()), 1)
    terms = [(number, line) for number, line in lines if line]
    if not terms or any(len(text_rules.fold(term)) < 3 for _, term in terms):
        raise CannotRun("the list of private words needs one word or name per line, of 3 letters or more")
    return terms


def run(args):
    terms = read_private_terms(args.private_words)
    manifest = Manifest(load(args.manifest, "manifest"), terms)
    if not terms:
        print("note     no list of private words: names of people, customers and machines that only "
              "you know were not looked for", file=sys.stderr)
    problems, digests, around = examine(manifest, args.folder)
    lines = [(name, place, what) for name, found in problems.items() for place, what in found] + around
    # What `record` prints on standard output is the record alone, ready for a file.
    out = sys.stderr if args.command == "record" else sys.stdout
    for name, place, what in lines:
        print(f"FAILED   {name}: {f'{place}: ' if place else ''}{what}", file=out)
    if args.command == "record":
        if lines:
            print("There is nothing to review until these are fixed.", file=out)
            return FAILED
        blank = {name: {"files": {one: digests[one] for one in files}, "reviewer": "", "date": "",
                        "checks": dict.fromkeys(checks, False)}
                 for name, (files, checks) in manifest.reviews.items()}
        print(json.dumps({"version": 1, "reviews": blank}, indent=2))
        return GOOD
    reviews = read_reviews(args.review, manifest)
    # Captions and thumbnails are looked at with their recording, so they get no line of their own.
    beside = {one for files in manifest.recordings.values() for one in files[1:]}
    waiting = 0
    for name, found in problems.items():
        if found or name in beside:
            continue
        files, checks = manifest.reviews.get(name, ((), ()))
        if not files:
            print(f"ok       {name}")
            continue
        if any(problems[one] for one in files):
            state = "a file that belongs to it failed"
        else:
            state = review_state(reviews.get(name), files, checks, digests)
        if state:
            waiting += 1
            print(f"LOOK     {name}: a person has to look at it ({state})")
        else:
            print(f"reviewed {name}: cleared by the person named in the review record")
    print(f"{len(problems)} assets, {len(lines)} problems, {waiting} waiting for a person")
    return FAILED if lines else NEEDS_REVIEW if waiting else GOOD


class Parser(argparse.ArgumentParser):
    def error(self, message):  # The message would repeat what was typed, such as a home path.
        self.print_usage(sys.stderr)
        print("preflight.py: these arguments are not right", file=sys.stderr)
        sys.exit(CANNOT_RUN)


def main(argv=None):
    parser = Parser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, about in (("check", "check the assets"), ("record", "print an empty review record")):
        one = commands.add_parser(name, help=about)
        one.add_argument("manifest")
        one.add_argument("folder")
        one.add_argument("--private-words", metavar="FILE", help="your own list, one per line, kept out of the repository")
        if name == "check":
            one.add_argument("--review", metavar="FILE", help="the record a person filled in")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except CannotRun as error:
        print(f"preflight.py: {error}", file=sys.stderr)
    except Exception as error:  # A traceback could show a value.
        print(f"preflight.py: stopped by a {type(error).__name__}", file=sys.stderr)
    return CANNOT_RUN


if __name__ == "__main__":
    sys.exit(main())
