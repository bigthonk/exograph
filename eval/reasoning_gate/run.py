"""Run the Kestrel gate over released search or a candidate command."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from fixtures import QUESTION, SNAPSHOTS, seed
from score import KEY, score


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def invoke(argv, home, payload=None):
    home = home.resolve()
    result = subprocess.run(
        argv, cwd=home, env={"HOME": str(home), "PATH": os.environ["PATH"]},
        input=json.dumps(payload) if payload is not None else "",
        stdout=subprocess.PIPE, check=True, timeout=30, encoding="utf-8",
    )
    return json.loads(result.stdout, object_pairs_hook=unique_fields)


def search(binary, root, public):
    report = invoke([binary, "sync", "--root", root, "--no-fetch"], root)
    if not report["ok"] or report["vault"]["defects"]:
        raise RuntimeError("fixture sync failed")
    args = dict(query="Kestrel", scope=["notes"], verbosity="detailed", limit=20)
    page = invoke([binary, "call", "--root", root, "--as", "person:reader",
                   "search", json.dumps(args)], root)
    if (page["more"] or any(page.get(k) for k in ("cut", "partial", "unindexed", "skipped"))
            or page["vaults"] != ["org", "person/reader"]):
        raise RuntimeError("incomplete search or unexpected vault reach")

    hits = {}
    for hit in page["hits"]:
        loc = hit["loc"]
        start, end = loc["lines"]
        cite = f"{loc['vault']}/{loc['note']}:{start}"
        if (hit.get("cut") or start != end or cite in hits or cite not in public
                or hit["text"] != [public[cite]]):
            raise RuntimeError("unexpected source or text in search results")
        hits[cite] = hit["text"][0]
    if hits != public:
        raise RuntimeError("search omitted a public observation")
    return {"question": QUESTION, "hits": hits}


def retrieve(binary, name):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        public = seed(root, **SNAPSHOTS[name])
        request = search(binary, root, public)
        shutil.rmtree(root / "index")
        replay = search(binary, root, public)
        if json.dumps(request) != json.dumps(replay):
            raise RuntimeError("search changed after rebuilding the index")
        return request


def baseline(request):
    """Project the first proposal in search order and return every citation."""
    hits = request["hits"]
    first = next(text for text in hits.values() if text.startswith("- [plan]"))
    return dict(answer=first.split()[3], evidence=list(hits), missing=[])


def candidate(command, request):
    with tempfile.TemporaryDirectory() as directory:
        return invoke(command, Path(directory), request)


def run(binary, command):
    if KEY.keys() != SNAPSHOTS.keys():
        raise RuntimeError("snapshot/key mismatch")
    requests = {name: retrieve(binary, name) for name in SNAPSHOTS}
    if json.dumps(requests["absent"]) != json.dumps(requests["restricted"]):
        raise RuntimeError("restricted data affected the reader's input")

    totals = {key: [] for key in ("answer", "evidence", "abstention", "missing_authority")}
    passed = True
    for name, request in requests.items():
        reply = candidate(command, request) if command else baseline(request)
        grades = score(name, reply)
        misses = [key for key, ok in grades.items() if not ok]
        print(name, "missed " + ", ".join(misses) if misses else "PASS")
        for key, ok in grades.items():
            totals[key].append(ok)
        passed &= not misses
    for key, results in totals.items():
        print(f"{key} {sum(results)}/{len(results)}")
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--candidate", nargs=argparse.REMAINDER, metavar="COMMAND")
    args = parser.parse_args()
    if args.candidate == []:
        parser.error("--candidate needs a command")
    binary = shutil.which(args.binary)
    if not binary:
        parser.error("cannot find the Exograph binary")
    try:
        return run(Path(binary).resolve(), args.candidate)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError,
            KeyError, TypeError) as error:
        print(f"gate error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
