#!/usr/bin/env python3
"""Measurements on the evaluation root: sizes, row counts, sync and query times.

    python3 eval/measure.py <root> sizes
    python3 eval/measure.py <root> sync           # idle sync, and three full rebuilds
    python3 eval/measure.py <root> queries        # selective queries across all shards
    python3 eval/measure.py <root> push <scratch> # push to queryable on a local origin

Python standard library only. Everything printed is measured on this machine and this
corpus; nothing is extrapolated. `sync` deletes `<root>/index` (always safe, contract
section 1) and rebuilds it without fetching.
"""

import argparse
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp  # noqa: E402
import oracle  # noqa: E402
import setup_root  # noqa: E402

BINARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "target", "release", "exograph")


def tree_bytes(path):
    total = 0
    for base, _, names in os.walk(path):
        for name in names:
            total += os.path.getsize(os.path.join(base, name))
    return total


def percentile(values, q):
    ordered = sorted(values)
    return ordered[int(round((len(ordered) - 1) * q))]


def status(binary, root):
    out = subprocess.check_output([binary, "call", "--root", root, "status", '{"verbosity": "detailed"}'])
    return json.loads(out)


def sizes(binary, root):
    rows, tables = [], {}
    for repo in status(binary, root)["repos"]:
        rid = repo["repo"]
        shard = os.path.join(root, "index", "shards", rid + "-v1.sqlite")
        db = sqlite3.connect("file:%s?mode=ro" % shard, uri=True)
        for (name,) in db.execute("select name from sqlite_master where type = 'table' order by name").fetchall():
            if name.startswith(("blob_text_", "commit_text_")):
                continue    # the shadow tables of the two full-text tables
            tables[name] = tables.get(name, 0) + db.execute('select count(*) from "%s"' % name).fetchone()[0]
        pages = dict(db.execute("select name, sum(pgsize) from dbstat group by name").fetchall())
        text_index = sum(v for k, v in pages.items() if k.startswith("blob_text"))
        db.close()
        shard_bytes = os.path.getsize(shard)
        rows.append({
            "repo": rid, "mirror_bytes": tree_bytes(os.path.join(root, "mirrors", rid + ".git")),
            "files": repo["blobs"], "text_bytes": repo["text_bytes"], "commits": repo["commits"],
            "symbols": repo["symbols"], "shard_bytes": shard_bytes, "text_index_bytes": text_index,
            "ratio_shard_to_text": round(shard_bytes / repo["text_bytes"], 3),
            "ratio_text_index_to_text": round(text_index / repo["text_bytes"], 3),
            "skipped": repo["skipped"],
        })
    catalog = os.path.join(root, "index", "catalog-v1.sqlite")
    db = sqlite3.connect("file:%s?mode=ro" % catalog, uri=True)
    catalog_tables = {}
    for (name,) in db.execute("select name from sqlite_master where type = 'table' order by name").fetchall():
        if name.startswith("note_text_"):
            continue
        catalog_tables[name] = db.execute('select count(*) from "%s"' % name).fetchone()[0]
    db.close()
    text = sum(r["text_bytes"] for r in rows)
    shards = sum(r["shard_bytes"] for r in rows)
    return {
        "repos": rows,
        "total": {
            "repositories": len(rows), "mirror_bytes": sum(r["mirror_bytes"] for r in rows),
            "text_bytes": text, "shard_bytes": shards, "catalog_bytes": os.path.getsize(catalog),
            "index_bytes": shards + os.path.getsize(catalog),
            "text_index_bytes": sum(r["text_index_bytes"] for r in rows),
            "ratio_index_to_text": round((shards + os.path.getsize(catalog)) / text, 3),
            "ratio_text_index_to_text": round(sum(r["text_index_bytes"] for r in rows) / text, 3),
        },
        "shard_rows": tables, "catalog_rows": catalog_tables,
    }


def timed(argv):
    start = time.perf_counter()
    out = subprocess.check_output(argv)
    return time.perf_counter() - start, json.loads(out)


def sync(binary, root):
    result = {"idle_sync_with_fetch_seconds": [], "idle_sync_no_fetch_seconds": [], "full_rebuild_seconds": []}
    for _ in range(3):
        took, report = timed([binary, "sync", "--root", root])
        assert report["ok"]
        result["idle_sync_with_fetch_seconds"].append(round(took, 3))
        took, _ = timed([binary, "sync", "--root", root, "--no-fetch"])
        result["idle_sync_no_fetch_seconds"].append(round(took, 3))
    for _ in range(3):
        shutil.rmtree(os.path.join(root, "index"))
        took, report = timed([binary, "sync", "--root", root, "--no-fetch"])
        assert report["ok"], report
        result["full_rebuild_seconds"].append(round(took, 3))
    return result


def queries(binary, root):
    """Selective queries, each asked of every shard at once (no `repo` argument), timed
    at the client around one MCP round trip. A query is selective when the brute-force
    oracle finds it on at most 20 lines of the repository it was drawn from. The caller
    is the session's, so the default scope searches the vaults that caller reads."""
    server = mcp.Server(binary, root, caller=setup_root.CALLER)
    server.handshake()
    ok, st, _ = server.call("status", {"verbosity": "detailed"})
    drawn = []
    for row in st["repos"]:
        repo = oracle.Repo(root, row["repo"])
        files, _ = repo.files()
        rng = random.Random("measure:" + repo.id + ":" + repo.head)
        plan = ([("literal", False, "rare token")] * 12 + [("literal", False, "medium token")] * 8
                + [("literal", True, "token, case-sensitive")] * 6 + [("literal", False, "phrase")] * 4
                + [("regex", True, r"\bT\b")] * 5 + [("regex", False, r"T\w*\(")] * 5
                + [("words", False, "two words")] * 5)
        for q, mode, cs, kind, expected in oracle.generate_queries(repo, files, rng, plan):
            if len(expected) <= 20 or mode == "words":
                drawn.append((q, mode, cs))
    random.Random("measure").shuffle(drawn)
    result = {"queries": len(drawn), "repositories": len(st["repos"])}
    for label, extra in (("code, all shards", {"scope": ["code"]}),
                         ("default scope (code and notes), all shards", {})):
        by_mode, hits = {}, 0
        for q, mode, cs in drawn:
            args = dict({"query": q, "mode": mode, "case_sensitive": cs, "limit": 20}, **extra)
            ok, body, took = server.call("search", args)
            if not ok:
                raise RuntimeError("%s: %s" % (args, body))
            hits += len(body["hits"])
            by_mode.setdefault(mode, []).append(took * 1000)
        everything = [t for times in by_mode.values() for t in times]
        result[label] = {
            "queries": len(everything), "hits_returned": hits,
            "p50_ms": round(percentile(everything, 0.5), 2), "p95_ms": round(percentile(everything, 0.95), 2),
            "max_ms": round(max(everything), 2),
            "by_mode": {m: {"queries": len(t), "p50_ms": round(percentile(t, 0.5), 2),
                            "p95_ms": round(percentile(t, 0.95), 2), "max_ms": round(max(t), 2)}
                        for m, t in sorted(by_mode.items())},
        }
    server.close()
    return result


def push(binary, root, scratch):
    """Push to queryable, on a local origin cloned from one of the public mirrors.

    Two ways: `exograph sync` run right after the commit (the cost of following one
    push), and a running `exograph serve` left to find the push by polling, with the
    default `[fetch] poll_seconds` of 90."""
    source = os.path.join(root, "mirrors", "github.com", "spf13", "cobra.git")
    origin = os.path.join(scratch, "origin")
    fixture = os.path.join(scratch, "root")
    for path in (origin, fixture):
        if os.path.exists(path):
            shutil.rmtree(path)
    os.makedirs(fixture)
    subprocess.check_call(["git", "clone", "-q", source, origin])
    env = dict(os.environ, GIT_AUTHOR_NAME="Eval", GIT_AUTHOR_EMAIL="eval@example.test",
               GIT_COMMITTER_NAME="Eval", GIT_COMMITTER_EMAIL="eval@example.test")
    with open(os.path.join(fixture, "exograph.toml"), "w") as f:
        f.write('schema = 2\norganisation = "example"\n\n[[repo]]\nurl = "file://%s"\n'
                'id = "example.test/fixture/cobra"\nrefs = ["HEAD"]\n' % origin)
    took, report = timed([binary, "sync", "--root", fixture])
    assert report["ok"], report
    result = {"origin": "a clone of the public spf13/cobra mirror", "first_sync_seconds": round(took, 3),
              "by_sync": [], "by_polling": []}

    def commit(n):
        token = "pushtoqueryable%dzq" % n
        with open(os.path.join(origin, "eval_push_%d.go" % n), "w") as f:
            f.write("package cobra\n\n// %s marks push %d of the measurement.\nfunc %s() int { return %d }\n"
                    % (token, n, token, n))
        subprocess.check_call(["git", "-C", origin, "add", "-A"], env=env)
        subprocess.check_call(["git", "-C", origin, "commit", "-q", "-m", "eval push %d" % n], env=env)
        return token, time.perf_counter()

    def found(call, token):
        ok, body = call({"query": token, "mode": "literal", "scope": ["code"]})
        return ok and len(body.get("hits", [])) >= 2

    for n in range(1, 4):
        token, start = commit(n)
        sync_took, report = timed([binary, "sync", "--root", fixture])
        assert report["ok"], report

        def call(args):
            proc = subprocess.run([binary, "call", "--root", fixture, "search", json.dumps(args)],
                                  stdout=subprocess.PIPE)
            return proc.returncode == 0, json.loads(proc.stdout)
        assert found(call, token), "the push is not searchable after a sync"
        result["by_sync"].append({"sync_seconds": round(sync_took, 3),
                                  "commit_to_answer_seconds": round(time.perf_counter() - start, 3)})

    server = mcp.Server(binary, fixture)
    server.handshake()
    ok, st, _ = server.call("status", {})
    result["server_role"] = st["server"]["role"]
    for n in range(4, 6):
        token, start = commit(n)

        def call(args):
            ok, body, _ = server.call("search", args)
            return ok, body
        while not found(call, token):
            if time.perf_counter() - start > 300:
                raise RuntimeError("the push was not queryable after 300 s")
            time.sleep(0.25)
        result["by_polling"].append(round(time.perf_counter() - start, 2))
    server.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("what", choices=["sizes", "sync", "queries", "push"])
    parser.add_argument("scratch", nargs="?")
    parser.add_argument("--binary", default=BINARY)
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    if args.what == "sizes":
        result = sizes(args.binary, root)
    elif args.what == "sync":
        result = sync(args.binary, root)
    elif args.what == "queries":
        result = queries(args.binary, root)
    else:
        if not args.scratch:
            sys.exit("push needs a scratch directory")
        result = push(args.binary, root, os.path.abspath(args.scratch))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
