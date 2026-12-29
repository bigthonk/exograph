#!/usr/bin/env python3
"""Which visible rounding decisions need review after quote_003 changes?"""

import argparse
from collections import deque
import json
import os
from pathlib import Path
import tempfile

import corpus
import run

START = corpus.repo_id(corpus.CHANGED)
PRIVATE = 6
OWNER = "person/sam"
BUDGET = 200
PAGE = 6


def expected(size, owner):
    """Expand by layers over the generator's dependency list, without consulting MCP."""
    needs = {i: set(corpus.depends_on(i)) for i in range(size)}
    needs[4].add(5)
    hops = {corpus.CHANGED: 0}
    while True:
        layer = {i: 1 + min(hops[j] for j in deps if j in hops)
                 for i, deps in needs.items() if i not in hops and deps.intersection(hops)}
        if not layer:
            break
        hops.update(layer)
    decisions = {(OWNER if i == PRIVATE else "org", "decisions/%s.md" % corpus.codename(i)): depth
                 for i, depth in hops.items() if owner or i != PRIVATE}
    edges = {(corpus.repo_id(i), corpus.repo_id(j)) for i, deps in needs.items() for j in deps if j in hops}
    return decisions, edges


def score(found, right):
    hits = len(found.keys() & right.keys())
    return dict(expected=len(right), found=len(found), missed=len(right) - hits,
                spurious=len(found) - hits, coverage=hits / len(right) if right else None)


def walk(server, vaults, budget, direct=False):
    """Only incoming one-hop links. Charge every page, including errors, to this walk."""
    queue = deque([START])
    seen = {START: 0}
    found, packages, calls = {}, set(), 0
    stop = "frontier_empty"
    while queue:
        repo = queue.popleft()
        depth = seen[repo]
        args = dict(repo=repo, direction="in", kind=["package", "anchor"], depth=1, limit=PAGE)
        while True:
            if calls >= budget:
                return found, packages, calls, "budget"
            calls += 1
            ok, body, _ = server.call("links", args)
            if not ok or not run.whole(body) or "edges" not in body or body.get("cut"):
                return found, packages, calls, "unavailable"
            if set(body.get("vaults", [])) != vaults:
                raise run.Failed("unexpected links scope")
            if len(body["edges"]) > PAGE or (body["more"] and not body.get("cursor")):
                return found, packages, calls, "unavailable"
            for edge in body["edges"]:
                src, dst = edge["from"], edge["to"]
                if edge.get("cut") or edge["depth"] != 1 or dst.get("repo") != repo:
                    return found, packages, calls, "unavailable"
                if edge["kind"] == "package":
                    consumer = src["repo"]
                    packages.add((consumer, repo))
                    if consumer not in seen:
                        if direct and depth:
                            stop = "depth"
                        else:
                            seen[consumer] = depth + 1
                            queue.append(consumer)
                elif edge["kind"] == "anchor" and src["vault"] in vaults:
                    # The other anchors cite limits, settle, legacy or the manifest.
                    if dst.get("symbol") == "quote_" + repo[-3:] and dst["path"] == "src/api.rs":
                        state = edge["drift"]
                        corrected = (state["drift"], state.get("head")) == ("changed", corpus.CHANGED_HEADS[0])
                        if repo == START and not corrected:
                            return found, packages, calls, "unavailable"
                        found.setdefault((src["vault"], src["note"]), depth)
                else:
                    raise run.Failed("unexpected link kind or inaccessible source")
            if not body["more"]:
                break
            args = dict(args, cursor=body["cursor"])
        if repo == START and not found:
            return found, packages, calls, "unavailable"
    return found, packages, calls, stop


def measure(profile, owner=False):
    """Keep the reader's oracle, traversal and result inside that reader's scope."""
    right, required = expected(profile.size, owner)
    caller = ["--as", "person:sam"] if owner else corpus.CALLER
    vaults = {"org", OWNER if owner else "person/alex"}
    report = {}
    with profile.reading(), profile.serving(caller) as server:
        for name, budget in (("direct", BUDGET), ("limited", 2), ("walk", BUDGET)):
            found, edges, calls, stop = walk(server, vaults, budget, name == "direct")
            result = dict(score(found, right), calls=calls, budget=budget, stop=stop)
            candidates = [dict(vault=v, note=n, hops=h) for (v, n), h in sorted(found.items())]
            report[name] = dict(result, candidates=candidates)
            if name == "direct":
                valid = stop == "depth" and found == {k: h for k, h in right.items() if h <= 1}
            elif name == "limited":
                valid = stop == "budget" and calls == budget and result["missed"] > 0 and found.items() <= right.items()
            else:
                # Even when all notes were found, dropping a cycle edge or a last page fails.
                valid = stop == "frontier_empty" and found == right and edges == required
            if not valid:
                if owner:
                    raise run.Failed("private control failed")
                raise run.Failed("%s impact check failed: %s" % (name, result))
    return report


def evaluate(binary, root, size):
    profile = run.Profile(binary, str(root), size, 900)
    pins = corpus.build(root, size)
    if corpus.digest(pins) != corpus.DIGESTS[size]:
        raise run.Failed("unexpected corpus")
    # Add an unrelated decision, a real cycle in the indexed manifests and a private
    # project decision. Leave the original benchmark's generated history untouched.
    extra = corpus.Decision(2, pins)
    org = root / "vaults" / "org"
    (org / extra.path).write_text(extra.text)
    private = corpus.Decision(PRIVATE, pins)
    hidden = root / "vaults" / OWNER / private.path
    hidden.parent.mkdir(parents=True)
    (org / private.path).rename(hidden)
    with (root / "exograph.toml").open("a") as config:
        config.write("\n[people.sam]\n")
    tree = corpus.files(4)
    tree["Cargo.toml"] += 'svc-005 = "1"\n'
    heads = {corpus.repo_id(i): pin for i, pin in enumerate(pins)}
    heads[corpus.repo_id(4)] = corpus.commit(root, 4, [tree], pins[4], corpus.HISTORY)
    profile.sync("first", heads)
    heads[START] = corpus.change(root, 1, pins)
    if heads[START] != corpus.CHANGED_HEADS[0]:
        raise run.Failed("unexpected correction")
    profile.sync("correction", {START: heads[START]})
    # The negative control must itself be readable, independently of the walks.
    with profile.reading(), profile.serving() as server:
        ok, body, _ = server.call("read", {"vault": "org", "note": extra.path})
        if not ok or body["text"] != extra.text:
            raise run.Failed("unrelated decision unavailable")
    reader, owner = measure(profile), measure(profile, True)
    profile.delete_index()
    profile.sync("rebuild", heads)
    if reader != measure(profile) or owner != measure(profile, True):
        raise run.Failed("impact changed after rebuilding")
    hidden.unlink()
    profile.delete_index()
    profile.sync("absent", heads)
    if reader != measure(profile):
        raise run.Failed("hidden and absent gave different reader reports")
    return reader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=run.BINARY)
    parser.add_argument("--sizes", type=int, nargs="+", choices=corpus.SIZES, default=[8])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="repo-impact-") as home:
        path = os.environ.get("PATH", os.defpath)
        os.environ.clear()
        os.environ.update(corpus.environment(home), PATH=path, TMPDIR=home)
        for size in sorted(set(args.sizes)):
            reader = evaluate(os.path.abspath(args.binary), Path(home) / str(size), size)
            print(json.dumps(dict(repositories=size, scope="person:alex", results=reader)), flush=True)


if __name__ == "__main__":
    main()
