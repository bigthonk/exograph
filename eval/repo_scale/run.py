#!/usr/bin/env python3
"""Is a decision that spans services still found, and its drift seen, when one of 8, 32 or
100 repositories changes? And what do sync, search and finding the drift cost?

    python3 eval/repo_scale/run.py [--sizes 8 [32] [100]] [--binary target/release/exograph]
                                   [--revision COMMIT] [--out report.json] [--keep DIR]
                                   [--timeout 900]

Python standard library and git only. No model, no network, no key. Each size is a profile
of its own, in a root of its own (`corpus.py`):

1. the mirrors are written, and `sync --no-fetch` indexes them; then it runs three times
   with nothing to do;
2. every question is asked, and each answer must be what the generator expects;
3. one repository changes. Before the next sync the answers must still be the old ones and
   score as wrong: the control;
4. it is synced, and changed and synced twice more. All answers must be right for the
   last head;
5. searches and ways of finding the drift are timed;
6. `index/` is deleted and rebuilt, twice, and every answer must be the same, byte for byte.

Only 8 runs unless `--sizes` asks for more. The report always lists all three sizes, and a
size without a full run says so. Exits 1 when a profile that was asked for fails.
"""

import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import corpus  # noqa: E402
import mcp  # noqa: E402

BINARY = os.path.join(os.path.dirname(os.path.dirname(HERE)), "target", "release", "exograph")
INTERRUPTED = "interrupted"
REPEATS = 3         # of each kind of sync, and of starting a server
READERS = 4         # servers that share the questions whose answers are checked, not timed
SAMPLES = 60        # calls of each timed question
SWEEPS = 10         # of the anchors into every repository
# The indexer lease of the original and of the rewrite.
LEASES = ("index/lease.lock", "index/rattle-v1/sync.lock")


# ---- the right answers, from the generator alone ----

def expected(size, pins, revision, head):
    """Question -> answer, once `corpus.CHANGED` is at `revision` with the commit `head`."""
    heads = list(pins)
    heads[corpus.CHANGED] = head
    repo = corpus.repo_id
    code = [corpus.files(i, revision if i == corpus.CHANGED else 0) for i in range(size)]
    notes = corpus.decisions(size, pins)
    drift = {a.url: corpus.drift_of(a, revision) for d in notes for a in d.anchors}
    cited, packages, calls = ([[] for _ in range(size)] for _ in range(3))
    out = {}
    for d in notes:
        out["search for decision %s" % d.word] = [[d.path], d.line_ids[0]]
        rows = sorted([a.line, a.url, drift[a.url], a.basis, heads[a.service]] for a in d.anchors)
        out["note of decision %s" % d.word] = [d.text, rows, [r for r in rows if r[2] != "none"]]
        for a in d.anchors:
            out["text at %s" % a.url] = [a.text, a.pin]
            cited[a.service].append([d.path, a.line, d.line_ids[a.line - 9], a.url, drift[a.url], heads[a.service]])
    for i in range(size):
        for needed in corpus.depends_on(i):
            line = code[i]["Cargo.toml"].split("\n").index('%s = "1"' % corpus.service(needed)) + 1
            edge = [corpus.service(needed), repo(i), line, heads[i], repo(needed), heads[needed]]
            packages[i].append(edge)
            packages[needed].append(edge)
        for n, line in enumerate(code[i]["src/api.rs"].split("\n"), 1):
            for j in {i, *corpus.depends_on(i)}:
                if "quote_%03d(" % j in line:
                    calls[j].append([repo(i), "src/api.rs", n, heads[i]])
    for i in range(size):
        out["anchors into %s" % repo(i)] = sorted(cited[i])
        out["packages of %s" % repo(i)] = sorted(packages[i])
        out["definition and calls of quote_%03d" % i] = sorted(calls[i])
        for name, path in (("quote_%03d" % i, "src/api.rs"), ("legacy_%03d" % i, "src/legacy.rs")):
            out["definition of %s" % name] = [
                [repo(i), path, list(corpus.span(code[i][path], name)), heads[i]]] if path in code[i] else []
    out["status"] = {"role": "reader", "heads": {repo(i): heads[i] for i in range(size)}, "notes": len(notes),
                     "lines": 2 * len(notes), "defects": 0,
                     "drifted": sum(drift[a.url] != "none" for d in notes for a in d.anchors)}
    return out


# ---- the answers of the server ----

class Answers:
    """Asks one server its share of the questions, once each. `given` is what `expected`
    words the same way, and `raw` every answer as it came, for the comparison after a
    rebuild."""

    def __init__(self, server, size, pins, share):
        self.server, self.given, self.raw = server, {}, []
        for d in corpus.decisions(size, pins)[share::READERS]:
            self.decision(d)
        for i in range(size)[share::READERS]:
            self.repository(i)
        if share == 0:
            self.status()

    def status(self):
        body = self.call("status", {"verbosity": "detailed"}, keep=False)
        self.given["status"] = dict(
            {k: body["vault"][k] for k in ("notes", "lines", "defects", "drifted")},
            role=body["server"]["role"], heads={r["repo"]: r.get("indexed") for r in body["repos"]})

    def call(self, tool, args, keep=True):
        ok, body, _ = self.server.call(tool, args)
        if keep:        # `status` tells the time of the last index
            self.raw.append([tool, args, ok, body])
        if tool == "symbol" and not ok and body["error"]["code"] == "not_found":
            return {"symbols": [], "more": False}       # how a name nobody defines is answered
        if not ok:
            raise RuntimeError("%s %s: %s" % (tool, json.dumps(args), json.dumps(body)))
        return body

    def pages(self, tool, args, key):
        items, more = [], args
        while more:
            body = self.call(tool, more)
            items += body[key]
            more = dict(args, cursor=body["cursor"]) if body["more"] else None
        return items

    def decision(self, d):
        hits = self.pages("search", {"query": "rounding " + d.word}, "hits")
        found = [h["loc"] for h in hits if h["loc"].get("line_id") == d.line_ids[0]]
        self.given["search for decision %s" % d.word] = [
            sorted({h["loc"].get("note") for h in hits}, key=str), found[0]["line_id"] if found else None]
        body = self.call("read", {"vault": "org", "note": d.path, "verbosity": "detailed"})

        def rows(found):
            return sorted([a["line"], a["anchor"], a["drift"], a["basis"], a.get("head")] for a in found)
        self.given["note of decision %s" % d.word] = [
            body["text"], rows(a for line in body["lines"] for a in line["anchors"]), rows(body.get("drift", []))]
        for a in d.anchors:
            body = self.call("read", {"anchor": a.url})
            self.given["text at %s" % a.url] = [body["text"], body["loc"]["commit"]]

    def repository(self, i):
        repo = corpus.repo_id(i)
        self.given["anchors into %s" % repo] = sorted(
            [e["from"]["note"], e["from"]["lines"][0], e["from"]["line_id"], e["drift"]["anchor"],
             e["drift"]["drift"], e["drift"].get("head")]
            for e in self.pages("links", anchors_into(i), "edges"))
        self.given["packages of %s" % repo] = sorted(
            [e["name"], e["from"]["repo"], e["from"]["lines"][0], e["from"]["commit"], e["to"]["repo"], e["to"]["commit"]]
            for e in self.pages("links", {"repo": repo, "kind": ["package"]}, "edges"))
        self.given["definition and calls of quote_%03d" % i] = sorted(
            [h["loc"]["repo"], h["loc"]["path"], h["loc"]["lines"][0], h["loc"]["commit"]] for h in self.pages(
                "search", {"query": "quote_%03d(" % i, "mode": "literal", "scope": ["code"]}, "hits"))
        for name in ("quote_%03d" % i, "legacy_%03d" % i):
            self.given["definition of %s" % name] = sorted(
                [s["loc"]["repo"], s["loc"]["path"], s["loc"]["lines"], s["loc"]["commit"]]
                for s in self.pages("symbol", {"op": "definitions", "name": name}, "symbols"))


def anchors_into(i):
    return {"repo": corpus.repo_id(i), "kind": ["anchor"], "direction": "in"}


def differing(a, b):
    """The questions that two sets of answers do not answer alike."""
    return sorted(q for q in set(a) | set(b) if a.get(q) != b.get(q) or (q in a) != (q in b))


# ---- one profile ----

class Failed(Exception):
    """The profile gave a wrong answer or could not be run."""


def tree_bytes(path):
    """Without SQLite's journal files: how much of them is left depends on who closed last."""
    return sum(os.path.getsize(os.path.join(base, name)) for base, _, names in os.walk(path)
               for name in names if not name.endswith(("-wal", "-shm")))


class Profile:
    def __init__(self, binary, root, size, timeout):
        self.binary, self.root, self.size, self.timeout = binary, root, size, timeout
        self.measured = {}      # filled as the run goes, so a failed one shows how far it came
        self.questions = 0

    def sync(self, kind, moved):
        """Syncs, times it, and checks that it saw exactly the repositories that `moved`."""
        start = time.perf_counter()
        done = subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                              capture_output=True, text=True, timeout=self.timeout)
        self.measured.setdefault("sync_seconds", {}).setdefault(kind, []).append(round(time.perf_counter() - start, 3))
        try:
            report = json.loads(done.stdout)
        except ValueError:
            report = {}
        if done.returncode or not report.get("ok"):
            raise Failed("%s sync failed (exit %d): %s%s" % (kind, done.returncode, done.stdout[:1000], done.stderr[:1000]))
        if any(r["cloned"] or r["fetched"] or r["missing_refs"] for r in report["repos"]):
            raise Failed("%s sync cloned, fetched or missed a ref" % kind)
        got = {r["repo"]: ref["new_head"] for r in report["repos"] for ref in r["refs"] if ref["moved"]}
        if got != moved:
            raise Failed("%s sync was to move %d repositories and moved %r" % (kind, len(moved), sorted(got)))

    def delete_index(self):
        shutil.rmtree(os.path.join(self.root, "index"))

    @contextlib.contextmanager
    def reading(self):
        """Holds the indexer lease, so that a server only reads: it neither asks the remotes,
        which do not exist, nor indexes while its calls are timed."""
        with contextlib.ExitStack() as held:
            for lease in LEASES:
                path = os.path.join(self.root, lease)
                if os.path.isdir(os.path.dirname(path)):
                    fcntl.flock(held.enter_context(open(path, "a")), fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    @contextlib.contextmanager
    def serving(self):
        server = mcp.Server(self.binary, self.root, corpus.CALLER, check_shapes=True)
        late = threading.Timer(self.timeout, server.proc.kill)      # a call has no deadline of its own
        late.start()
        try:
            server.handshake("exograph-eval-repo-scale", "1")
            yield server
        finally:
            late.cancel()
            server.close()
        if server.violations:
            raise Failed("an answer breaks the contract's shapes: " + server.violations[0])

    def ask(self, pins):
        """Every question, shared among the readers. Returns (given, raw)."""
        def one(share):
            with self.serving() as server:
                return Answers(server, self.size, pins, share)

        with self.reading(), concurrent.futures.ThreadPoolExecutor(READERS) as pool:
            shares = list(pool.map(one, range(READERS)))
        return {q: a for s in shares for q, a in s.given.items()}, [s.raw for s in shares]

    def judge(self, when, given, right):
        wrong = differing(given, right)
        self.questions += len(right)
        if wrong:
            q = wrong[0]
            raise Failed("%s, %d of %d answers are wrong. First, %s: expected %s, got %s" % (
                when, len(wrong), len(right), q, json.dumps(right.get(q))[:1500], json.dumps(given.get(q))[:1500]))

    def time_calls(self, server):
        """What a client waits for each question, in milliseconds, after the last change."""
        words = [corpus.codename(i) for i in range(corpus.FIRST_DECISION, self.size)]
        every = range(self.size)

        def timed(tool, args):
            ok, body, took = server.call(tool, args)
            if not ok:
                raise Failed("%s %s: %s" % (tool, args, body))
            return 1000 * took, body

        def sweep():
            total = 0
            for i in every:
                more = anchors_into(i)
                while more:
                    took, body = timed("links", more)
                    total += took
                    more = dict(more, cursor=body["cursor"]) if body["more"] else None
            return total

        def spread(took):
            took = sorted(took)
            return {"samples": len(took), "p50": round(statistics.median(took), 2),
                    "p95": round(took[int(round(0.95 * (len(took) - 1)))], 2), "max": round(took[-1], 2)}

        def sampled(tool, args):
            return spread([timed(tool, args(n))[0] for n in range(SAMPLES)])

        self.measured["search_ms"] = {
            "one decision, in the notes": sampled(
                "search", lambda n: {"query": "rounding " + words[n % len(words)], "scope": ["notes"]}),
            "one decision, in code and notes": sampled(
                "search", lambda n: {"query": "rounding " + words[n % len(words)]}),
            "a name in one repository": sampled(
                "search", lambda n: {"query": "BATCH_%03d" % every[n % len(every)], "mode": "literal", "scope": ["code"]}),
            "a name in every repository, first page": sampled(
                "search", lambda n: {"query": "settle", "mode": "literal", "scope": ["code"]}),
        }
        self.measured["drift_ms"] = {
            "how many anchors drifted (status)": sampled("status", lambda n: {}),
            "one decision with its drift (read)": sampled(
                "read", lambda n: {"vault": "org", "note": "decisions/%s.md" % words[n % len(words)]}),
            "anchors into the changed repository (links)": sampled("links", lambda n: anchors_into(corpus.CHANGED)),
            "anchors into every repository (links, all of them)": spread([sweep() for _ in range(SWEEPS)]),
        }

    def time_starts(self):
        """From starting a server to its answer to a first search."""
        took = []
        for _ in range(REPEATS):
            start = time.perf_counter()
            with self.serving() as server:
                ok, body, _ = server.call("search", {"query": "rounding " + corpus.codename(corpus.CHANGED)})
                took.append(round(1000 * (time.perf_counter() - start), 1))
            if not ok or not body["hits"]:
                raise Failed("a new server did not find the decision: %r" % body)
        self.measured["new_server_to_first_search_ms"] = took

    def sizes(self, when):
        self.measured.setdefault("index_bytes", {})[when] = tree_bytes(os.path.join(self.root, "index"))

    def run(self):
        start = time.perf_counter()
        pins = corpus.build(self.root, self.size)
        repos = [corpus.repo_id(i) for i in range(self.size)]
        everything, changed = dict(zip(repos, pins)), repos[corpus.CHANGED]
        self.measured.update(
            generate_seconds=round(time.perf_counter() - start, 2), corpus=corpus.digest(pins),
            text_bytes=sum(len(t) for i in range(self.size) for t in corpus.files(i).values()),
            mirror_bytes=tree_bytes(os.path.join(self.root, "mirrors")), decisions=self.size - corpus.FIRST_DECISION)
        if corpus.digest(pins) != corpus.DIGESTS[self.size]:
            raise Failed("the generated commits are not those of corpus.DIGESTS: %s" % corpus.digest(pins))

        self.sync("from nothing", everything)
        self.sizes("after the first sync")
        for _ in range(REPEATS):
            self.sync("nothing changed", {})
        old = expected(self.size, pins, 0, pins[corpus.CHANGED])
        self.judge("before any change", self.ask(pins)[0], old)

        heads = list(pins)
        for revision in range(1, REPEATS + 1):
            heads[corpus.CHANGED] = corpus.change(self.root, revision, heads)
            right = expected(self.size, pins, revision, heads[corpus.CHANGED])
            if revision == 1:
                # The control: the index is a commit behind, and the score must say so.
                stale = self.ask(pins)[0]
                self.judge("before the changed repository is synced", stale, old)
                missed = differing(stale, right)
                if missed != differing(old, right) or "status" not in missed:
                    raise Failed("a stale index was to be scored as wrong, and was not")
                self.measured["answers_the_change_makes_wrong"] = len(missed)
            self.sync("one repository changed", {changed: heads[corpus.CHANGED]})
        given, raw = self.ask(pins)
        self.judge("after the last change", given, right)
        self.measured["drifted_anchors"] = right["status"]["drifted"]
        self.sizes("after the changes")

        with self.reading():
            self.time_starts()
            with self.serving() as server:
                self.time_calls(server)

        everything[changed] = heads[corpus.CHANGED]
        for _ in range(REPEATS - 1):
            self.delete_index()
            self.sync("from nothing", everything)
        given, again = self.ask(pins)
        self.judge("after a rebuild", given, right)
        if again != raw:
            raise Failed("the answers changed when the index was rebuilt")


# ---- the report ----

def run_profiles(sizes, run):
    """One entry for each size there is. `run(size)` returns (measured, what failed or None)."""
    out, stopped = [], False
    for size in corpus.SIZES:
        entry = {"repositories": size, "status": "not run", "reason": "not asked for: --sizes %d" % size}
        if size in sizes and stopped:
            entry["reason"] = "the run was interrupted before it"
        elif size in sizes:
            measured, why = run(size)
            entry = dict({"repositories": size, "status": "failed" if why else "passed"}, **measured)
            if why:
                entry["reason"] = why
            stopped = why == INTERRUPTED
        out.append(entry)
    return out


def times(values, form="%.2f"):
    return "%s (%s to %s)" % tuple(form % v for v in (statistics.median(values), min(values), max(values)))


def spreads(m):
    return "%.1f / %.1f" % (m["p50"], m["p95"])


def table(profiles):
    """A label and a cell for each profile. One that did not finish shows its status in
    every cell, and never a figure."""
    def row(label, show):
        return [label] + [show(p) if p["status"] == "passed" else p["status"] for p in profiles]

    out = [["Repositories"] + [str(p["repositories"]) for p in profiles],
           ["Result"] + [p["status"] for p in profiles]]
    done = next((p for p in profiles if p["status"] == "passed"), None)
    if not done:
        return out
    for label, key in (("Decisions", "decisions"), ("Text at the first heads, bytes", "text_bytes"),
                       ("Mirrors, bytes", "mirror_bytes")):
        out.append(row(label, lambda p: "{:,}".format(p[key])))
    for k in done["index_bytes"]:
        out.append(row("Index %s, bytes" % k, lambda p: "{:,}".format(p["index_bytes"][k])))
    for k in done["sync_seconds"]:
        out.append(row("Sync, %s, s" % k, lambda p: times(p["sync_seconds"][k])))
    out.append(row("New server to its first answer, ms", lambda p: times(p["new_server_to_first_search_ms"], "%.0f")))
    for title, group in (("Search", "search_ms"), ("Drift", "drift_ms")):
        for k in done[group]:
            out.append(row("%s: %s, ms" % (title, k), lambda p: spreads(p[group][k])))
    return out


def summary(profiles):
    """The last line. A size that was not run is named, never passed over."""
    by = {s: [str(p["repositories"]) for p in profiles if p["status"] == s] for s in ("passed", "failed", "not run")}
    parts = ["%s: %s" % (s, ", ".join(n)) for s, n in by.items() if n]
    return "%s  (repositories %s)" % ("FAIL" if by["failed"] or not by["passed"] else "PASS", "; ".join(parts))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sizes", type=int, nargs="+", choices=corpus.SIZES, default=[corpus.SIZES[0]])
    parser.add_argument("--binary", default=BINARY)
    parser.add_argument("--revision", help="the commit the binary was built from, copied into the report")
    parser.add_argument("--out", help="write the report as JSON")
    parser.add_argument("--keep", help="build the roots in this new directory and leave them there")
    parser.add_argument("--timeout", type=float, default=900, help="seconds for one sync or one session")
    args = parser.parse_args()
    binary = os.path.abspath(args.binary)
    out = os.path.abspath(args.out) if args.out else None
    if out and os.path.exists(out):
        os.remove(out)      # a run that breaks off leaves no older report behind
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip()
        with open(binary, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
    except (OSError, subprocess.SubprocessError) as e:
        sys.exit("%s\nFAIL  (nothing was run)" % e)
    if args.keep:
        work = os.path.abspath(args.keep)
        os.makedirs(work)
    else:
        work = tempfile.mkdtemp(prefix="exograph-repo-scale-")
    # The person's own git settings must not reach the fixture.
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        del os.environ[name]
    os.environ.update(HOME=work, XDG_CONFIG_HOME=work, GIT_CONFIG_NOSYSTEM="1", TZ="UTC")

    def run(size):
        root = os.path.join(work, "root-%d" % size)
        os.makedirs(root)
        profile, why = Profile(binary, root, size, args.timeout), None
        start = time.perf_counter()
        try:
            profile.run()
        except KeyboardInterrupt:
            why = INTERRUPTED
        except Exception as e:
            why = "%s: %s" % (type(e).__name__, e)
        measured = dict(profile.measured, questions=profile.questions, seconds=round(time.perf_counter() - start, 1))
        print("%4d repositories: %s, %d answers checked in %.0f s" % (
            size, "failed: " + why if why else "passed", profile.questions, measured["seconds"]), flush=True)
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
        return measured, why

    print("%s, sha256 %s" % (version, digest[:12]), flush=True)
    load = [round(x, 1) for x in os.getloadavg()]
    try:
        profiles = run_profiles(args.sizes, run)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    if out:
        with open(out, "w") as f:
            json.dump({"binary": {"version": version, "sha256": digest, "revision": args.revision},
                       "machine": {"system": platform.system(), "arch": platform.machine(), "cpus": os.cpu_count(),
                                   "load_average_before": load}, "profiles": profiles}, f, indent=1)
            f.write("\n")
    print()
    for n, line in enumerate(table(profiles)):
        print("| %s |" % " | ".join(line))
        if not n:
            print("|%s" % ("---|" * len(line)))
    print()
    for p in profiles:
        if p["status"] != "passed":
            print("%s: %d repositories: %s" % (p["status"].upper(), p["repositories"], p["reason"]))
    print(summary(profiles))
    sys.exit(0 if summary(profiles).startswith("PASS") else 1)


if __name__ == "__main__":
    main()
