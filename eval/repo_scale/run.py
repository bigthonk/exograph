#!/usr/bin/env python3
"""Is a decision that spans services still found, and its drift seen, when one of 8, 32 or
100 repositories changes? And what do sync, search and finding the drift cost?

    python3 eval/repo_scale/run.py [--sizes 8 [32] [100]] [--binary target/release/exograph]
                                   [--revision COMMIT] [--out report.json] [--keep DIR]
                                   [--timeout 900]

Python standard library and git only. No model, no network, no key. Each size is a profile
of its own, in a root of its own (`corpus.py`):

1. the mirrors are written, and `sync --no-fetch` indexes them from nothing, three times;
2. every question is asked each time, and each answer must be what the generator expects;
   then it syncs three times with nothing to do, and is asked again each time;
3. one repository changes. Before the next sync the answers must still be the old ones and
   score as wrong: the control;
4. it is synced, and changed and synced twice more. After each sync all answers must be
   right for the new head;
5. searches and ways of finding the drift are timed, and their answers checked;
6. `index/` is deleted and rebuilt, and every answer must be the same JSON.

Only 8 runs unless `--sizes` asks for more. The report always lists all three sizes, and a
size without a full run says so, also when the run is cut short. Exits 1 when a profile that was asked for fails.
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
# Servers that share the questions whose answers are checked, not timed.
READERS = min(8, os.cpu_count() or 1)
PAGE = 20
SAMPLES = 60        # calls of each timed question
SWEEPS = 10         # of the anchors into every repository
# The indexer lease of the original and of the rewrite.
LEASES = ("index/lease.lock", "index/rattle-v1/sync.lock")


# ---- the right answers, from the generator alone ----

def ordered(items):
    return sorted(items, key=lambda x: json.dumps(x, sort_keys=True))


def place(i, commit, path, first, last, symbol=None):
    loc = {"repo": corpus.repo_id(i), "commit": commit, "path": path, "lines": [first, last]}
    return dict(loc, symbol=symbol) if symbol else loc


def expected(size, pins, revision, head):
    """Question -> answer, once `corpus.CHANGED` is at `revision` with the commit `head`."""
    heads = list(pins)
    heads[corpus.CHANGED] = head
    code = [corpus.files(i, revision if i == corpus.CHANGED else 0) for i in range(size)]
    notes = corpus.decisions(size, pins)
    cited, packages, calls = ([[] for _ in range(size)] for _ in range(3))
    drifted, out = 0, {}
    for d in notes:
        found = []
        for a in d.anchors:
            state = {"anchor": a.url, "line": a.line, "drift": corpus.drift_of(a, revision),
                     "basis": a.basis, "head": heads[a.service]}
            found.append(state)
            cited[a.service].append(["anchor", d.line_loc(a.line), a.target, state])
            out["text at %s of svc-%03d, as decision %d cites it" % (a.kind, a.service, d.number)] = [a.text, a.read_at]
        surfaced = [x for x in found if x["drift"] != "none"]
        drifted += len(surfaced)
        out["search for decision %d" % d.number] = ordered(
            [["notes", d.loc], ["notes", d.line_loc(9)],
             ["code", place(d.number, heads[d.number], "README.md", 4, 4)]])
        out["note of decision %d" % d.number] = [
            d.loc, d.text, [[d.line_loc(n), ordered(x for x in found if x["line"] == n)] for n in (9, 10)],
            ordered(surfaced)]
    for i in range(size):
        manifest = code[i]["Cargo.toml"].split("\n")
        for needed in corpus.depends_on(i):
            line = manifest.index('%s = "1"' % corpus.service(needed)) + 1
            edge = ["package", corpus.service(needed), place(i, heads[i], "Cargo.toml", line, line),
                    place(needed, heads[needed], "Cargo.toml", 2, 2)]
            packages[i].append(edge)
            packages[needed].append(edge)
        for n, line in enumerate(code[i]["src/api.rs"].split("\n"), 1):
            for j in {i, *corpus.depends_on(i)}:
                if "quote_%03d(" % j in line:
                    calls[j].append(["code", place(i, heads[i], "src/api.rs", n, n, "quote_%03d" % i)])
    settles, batches = [], []
    for i in range(size):
        line = code[i]["src/api.rs"].split("\n").index("pub fn settle(amount: u64) -> u64 {") + 1
        settles.append(["code", place(i, heads[i], "src/api.rs", line, line, "settle")])
        batch = "BATCH_%03d" % i
        line = next(n for n, text in enumerate(code[i]["src/limits.rs"].split("\n"), 1) if batch in text)
        batches.append(["code", place(i, heads[i], "src/limits.rs", line, line, batch)])
        out["anchors into %s" % corpus.repo_id(i)] = ordered(cited[i])
        out["packages of %s" % corpus.repo_id(i)] = ordered(packages[i])
        out["definition and calls of quote_%03d" % i] = ordered(calls[i])
        for name, path in (("quote_%03d" % i, "src/api.rs"), ("legacy_%03d" % i, "src/legacy.rs")):
            out["definition of %s" % name] = [
                [name, "function", place(i, heads[i], path, *corpus.span(code[i][path], name), name)]
            ] if path in code[i] else []
    out["every settle"], out["every BATCH"] = ordered(settles), ordered(batches)
    out["status"] = {
        "role": "reader", "heads": [[corpus.repo_id(i), heads[i]] for i in range(size)],
        "totals": {"repos": size, "behind": 0, "max_lag_seconds": 0},
        "vault": {"notes": len(notes), "lines": 2 * len(notes), "drifted": drifted, "defects": 0,
                  "rejected_authors": 0, "skipped": {"oversize": 0, "unreadable": 0}}}
    return out


# ---- the answers of the server ----

def counts(status):
    """What a concise `status` tells too: all but the heads."""
    return {"role": status["server"]["role"], "totals": status["totals"], "vault": status["vault"]}


def tells_counts(status, right):
    """A concise `status`: it lists the repositories that are behind, and here none is."""
    return status["repos"] == [] and dict(counts(status), heads=right["status"]["heads"]) == right["status"]


def whole(body):
    """False for a search that says it left something out, or found no line with every word."""
    return not {"skipped", "partial", "unindexed", "match"} & set(body)


def all_pages(call, tool, args, key):
    """The items of every page. `call(tool, args)` returns the body of one."""
    items, more = [], args
    while more:
        body = call(tool, more)
        if len(body[key]) > args.get("limit", len(body[key])):
            raise RuntimeError("%s %s: a page of %d" % (tool, json.dumps(args), len(body[key])))
        items += body[key]
        more = dict(args, cursor=body["cursor"]) if body["more"] else None
    # The order must hold across the pages too, not only inside each.
    problems = mcp.check(tool, args, True, dict(body, **{key: items}))
    if problems:
        raise RuntimeError("%s %s, all pages: %s" % (tool, json.dumps(args), problems[0]))
    return items


def link(e):
    return [e["kind"], e["from"], e["to"], e.get("drift")]


def package(e):
    return [e["kind"], e["name"], e["from"], e["to"]]


def hit(h):
    return [h["scope"], h["loc"]]


class Answers:
    """Asks one server its share of the questions, once each. `given` is what `expected`
    words the same way, and `raw` every answer whole, for the comparison after a rebuild."""

    def __init__(self, server, size, pins, share):
        self.server, self.given, self.raw = server, {}, []
        for d in corpus.decisions(size, pins)[share::READERS]:
            self.decision(d)
        for i in range(size)[share::READERS]:
            self.repository(i)
        if share == 0:
            for name, args in (("every settle", EVERY_SETTLE), ("every BATCH", literal("pub const BATCH_", limit=PAGE))):
                self.given[name] = self.places(args)
            self.status()

    def places(self, args):
        return ordered(map(hit, self.pages("search", args, "hits")))

    def status(self):
        body = self.call("status", {"verbosity": "detailed"}, keep=False)
        self.given["status"] = dict(counts(body), heads=sorted([r["repo"], r.get("indexed")] for r in body["repos"]))

    def call(self, tool, args, keep=True):
        ok, body, _ = self.server.call(tool, args)
        if keep:        # `status` tells the time of the last index
            self.raw.append([tool, args, ok, body])
        if tool == "symbol" and not ok and body["error"]["code"] == "not_found":
            return {"symbols": [], "more": False, "exhaustive": False}       # how a name nobody defines is answered
        if not ok or not whole(body):
            raise RuntimeError("%s %s: %s" % (tool, json.dumps(args), json.dumps(body)[:1500]))
        return body

    def pages(self, tool, args, key):
        return all_pages(self.call, tool, args, key)

    def decision(self, d):
        self.given["search for decision %d" % d.number] = self.places({"query": "rounding " + d.word})
        body = self.call("read", {"vault": "org", "note": d.path, "verbosity": "detailed"})
        self.given["note of decision %d" % d.number] = [
            body["loc"], body["text"], [[line["loc"], ordered(line["anchors"])] for line in body["lines"]],
            ordered(body.get("drift", []))]
        for a in d.anchors:
            body = self.call("read", {"anchor": a.url})
            self.given["text at %s of svc-%03d, as decision %d cites it" % (a.kind, a.service, d.number)] = [
                body["text"], body["loc"]]

    def repository(self, i):
        repo = corpus.repo_id(i)
        self.given["anchors into %s" % repo] = ordered(link(e) for e in self.pages("links", anchors_into(i), "edges"))
        self.given["packages of %s" % repo] = ordered(
            package(e) for e in self.pages("links", {"repo": repo, "kind": ["package"]}, "edges"))
        self.given["definition and calls of quote_%03d" % i] = self.places(literal("quote_%03d(" % i))
        for name, where in (("quote_%03d" % i, {}), ("legacy_%03d" % i, {"repo": [repo]})):
            self.given["definition of %s" % name] = ordered(
                [s["name"], s["kind"], s["loc"]]
                for s in self.pages("symbol", dict(where, op="definitions", name=name), "symbols"))


def literal(text, **more):
    return dict({"query": text, "mode": "literal", "scope": ["code"]}, **more)


EVERY_SETTLE = literal("fn settle(", limit=PAGE)


def finds_decision(i, body, right):
    """A search over code and notes: the note, its line, and the README that names it."""
    return not body["more"] and ordered(map(hit, body["hits"])) == right["search for decision %d" % i]


def anchors_into(i):
    return {"repo": corpus.repo_id(i), "kind": ["anchor"], "direction": "in"}


def merged(shares):
    """The answers of all readers. Two answers to one question would hide one of them."""
    out = {}
    for given in shares:
        twice = set(out) & set(given)
        if twice:
            raise Failed("asked twice: %s" % sorted(twice))
        out.update(given)
    return out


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
        if sorted(r["repo"] for r in report["repos"]) != [corpus.repo_id(i) for i in range(self.size)]:
            raise Failed("%s sync did not report each repository once" % kind)
        got = sorted([r["repo"], ref["new_head"]] for r in report["repos"] for ref in r["refs"] if ref["moved"])
        if got != sorted(map(list, moved.items())):
            raise Failed("%s sync was to move %d repositories, and moved %r" % (kind, len(moved), got))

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
    def serving(self, caller=corpus.CALLER):
        server = mcp.Server(self.binary, self.root, caller, check_shapes=True)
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
        return merged(s.given for s in shares), [s.raw for s in shares]

    def judge(self, when, given, right):
        wrong = differing(given, right)
        self.questions += len(right)
        if wrong:
            q = wrong[0]
            raise Failed("%s, %d of %d answers are wrong. First, %s: expected %s, got %s" % (
                when, len(wrong), len(right), q, json.dumps(right.get(q))[:1500], json.dumps(given.get(q))[:1500]))

    def timed(self, server, tool, args, is_right):
        """One call, in milliseconds. A fast answer that is wrong is no measurement."""
        ok, body, took = server.call(tool, args)
        if not ok or not whole(body) or not is_right(body):
            raise Failed("a timed call was answered wrongly: %s %s: %s" % (
                tool, json.dumps(args), json.dumps(body)[:1500]))
        return 1000 * took, body

    def time_calls(self, server, pins, right):
        """What a client waits for each question, after the last change."""
        notes = corpus.decisions(self.size, pins)
        surfaced = [d for d in notes if right["note of decision %d" % d.number][3]]

        def spread(took):
            took = sorted(took)
            return {"samples": len(took), "p50": round(statistics.median(took), 2),
                    "p95": round(took[int(round(0.95 * (len(took) - 1)))], 2), "max": round(took[-1], 2)}

        def sampled(tool, subjects, args, is_right):
            return spread([self.timed(server, tool, args(x), lambda body: is_right(x, body))[0]
                           for x in (subjects[n % len(subjects)] for n in range(SAMPLES))])

        def finds(d, body):
            return finds_decision(d.number, body, right)

        def finds_note(d, body):
            return not body["more"] and ordered(map(hit, body["hits"])) == ordered(
                [["notes", d.loc], ["notes", d.line_loc(9)]])

        def finds_name(i, body):
            return not body["more"] and [hit(h) for h in body["hits"]] == [
                x for x in right["every BATCH"] if x[1]["repo"] == corpus.repo_id(i)]

        # Not timed. A longer file ranks lower, so the first page is known from the listing.
        listing = [hit(h) for h in all_pages(
            lambda tool, args: self.timed(server, tool, args, lambda body: True)[1], "search", EVERY_SETTLE, "hits")]
        if ordered(listing) != right["every settle"]:
            raise Failed("the listing of every settle is wrong")

        def fills_a_page(_, body):
            return [hit(h) for h in body["hits"]] == listing[:PAGE] and body["more"] == (self.size > PAGE)

        def is_note(d, body):
            loc, text, _, surfaced = right["note of decision %d" % d.number]
            return [body["loc"], body["text"], ordered(body.get("drift", []))] == [loc, text, surfaced]

        def sweep():
            total = 0
            for i in range(self.size):
                def call(tool, args):
                    nonlocal total
                    took, body = self.timed(server, tool, args, lambda body: True)
                    total += took
                    return body

                edges = all_pages(call, "links", anchors_into(i), "edges")
                if ordered(map(link, edges)) != right["anchors into %s" % corpus.repo_id(i)]:
                    raise Failed("the timed links into %s are wrong" % corpus.repo_id(i))
            return total

        every, changed = range(self.size), corpus.CHANGED
        search = self.measured["search_ms"] = {}     # filled one by one, to survive an interrupt
        search["one decision, in the notes"] = sampled(
            "search", notes, lambda d: {"query": "rounding " + d.word, "scope": ["notes"]}, finds_note)
        search["one decision, in code and notes"] = sampled(
            "search", notes, lambda d: {"query": "rounding " + d.word}, finds)
        search["a name in one repository"] = sampled("search", every, lambda i: literal("BATCH_%03d" % i), finds_name)
        search["a name in every repository, first page"] = sampled(
            "search", every, lambda i: EVERY_SETTLE, fills_a_page)
        drift = self.measured["drift_ms"] = {}
        drift["how many anchors drifted (status)"] = sampled(
            "status", every, lambda i: {}, lambda _, body: tells_counts(body, right))
        drift["a decision with drifted anchors (read)"] = sampled(
            "read", surfaced, lambda d: {"vault": "org", "note": d.path}, is_note)
        drift["any decision (read)"] = sampled("read", notes, lambda d: {"vault": "org", "note": d.path}, is_note)
        drift["anchors into the changed repository (links)"] = sampled(
            "links", [changed], anchors_into, lambda i, body: not body["more"]
            and ordered(map(link, body["edges"])) == right["anchors into %s" % corpus.repo_id(i)])
        drift["anchors into every repository (links, all of them)"] = spread([sweep() for _ in range(SWEEPS)])

    def time_starts(self, right):
        """From starting a server to its answer to a first search."""
        took = self.measured["new_server_to_first_search_ms"] = []
        for _ in range(REPEATS):
            start = time.perf_counter()
            with self.serving() as server:
                ready = 1000 * (time.perf_counter() - start)
                answered, _ = self.timed(server, "search", {"query": "rounding " + corpus.codename(corpus.CHANGED)},
                                         lambda body: finds_decision(corpus.CHANGED, body, right))
            took.append(round(ready + answered, 1))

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

        # Each index is judged before anything can mend it: another sync, or its deletion.
        old = expected(self.size, pins, 0, pins[corpus.CHANGED])
        for n in range(REPEATS):
            if n:
                self.delete_index()
            self.sync("first", everything)
            if not n:
                self.sizes("after the first sync")
            self.judge("after first sync %d" % (n + 1), self.ask(pins)[0], old)
        for n in range(REPEATS):
            self.sync("nothing changed", {})
            self.judge("after unchanged sync %d" % (n + 1), self.ask(pins)[0], old)

        heads = list(pins)
        for revision in range(1, REPEATS + 1):
            heads[corpus.CHANGED] = corpus.change(self.root, revision, heads)
            if heads[corpus.CHANGED] != corpus.CHANGED_HEADS[revision - 1]:
                raise Failed("change %d is not the commit of corpus.CHANGED_HEADS" % revision)
            right = expected(self.size, pins, revision, heads[corpus.CHANGED])
            if revision == 1:
                # The control: the index is a commit behind, and the score must say so.
                stale = self.ask(pins)[0]
                self.judge("before the changed repository is synced", stale, old)
                if differing(stale, right) != corpus.AFFECTED:
                    raise Failed("a stale index was to be scored wrong on corpus.AFFECTED, and was on %r"
                                 % differing(stale, right))
            self.sync("one repository changed", {changed: heads[corpus.CHANGED]})
            given, raw = self.ask(pins)
            self.judge("after change %d" % revision, given, right)
        self.measured["drifted_anchors"] = right["status"]["vault"]["drifted"]
        self.sizes("after the changes")

        with self.reading():
            self.time_starts(right)
            with self.serving() as server:
                self.time_calls(server, pins, right)

        everything[changed] = heads[corpus.CHANGED]
        self.delete_index()
        self.sync("rebuild after the changes", everything)
        given, again = self.ask(pins)
        self.judge("after a rebuild", given, right)
        if again != raw:
            raise Failed("the answers changed when the index was rebuilt")


# ---- the report ----

def planned(sizes):
    """The report before anything ran: every size is missing."""
    return [{"repositories": size, "status": "not run",
             "reason": "the run ended before it" if size in sizes else "not asked for: --sizes %d" % size}
            for size in corpus.SIZES]


def run_profiles(sizes, run, save=lambda profiles: None):
    """One entry for each size there is. `run(size)` returns (measured, what failed or None).
    `save` gets all entries after each run, so that one which is killed leaves a report of
    what is missing."""
    out = planned(sizes)
    for n, size in enumerate(corpus.SIZES):
        if size not in sizes:
            continue
        measured, why = run(size)
        out[n] = dict({"repositories": size, "status": "failed" if why else "passed"}, **measured)
        if why:
            out[n]["reason"] = why
        save(out)
        if why == INTERRUPTED:
            break
    return out


def times(values, form="%.2f"):
    if len(values) == 1:
        return form % values[0]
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
    report = {"binary": {"version": None, "sha256": None, "revision": args.revision},
              "machine": {"system": platform.system(), "arch": platform.machine(), "cpus": os.cpu_count(),
                          "load_average_before": [round(x, 1) for x in os.getloadavg()]}}

    def save(profiles):
        if out:
            with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(out), delete=False) as f:
                json.dump(dict(report, profiles=profiles), f, indent=1)
                f.write("\n")
            os.replace(f.name, out)

    save(planned(args.sizes))
    home = os.path.expanduser("~")
    if args.keep:
        work = os.path.abspath(args.keep)
        if os.path.exists(work):
            sys.exit("--keep must name a new directory\nFAIL  (nothing was run)")
        os.makedirs(work)
    else:
        work = tempfile.mkdtemp(prefix="exograph-repo-scale-")
    clean = corpus.environment(work)
    os.environ.clear()
    os.environ.update(clean)

    def told(e):
        """What went wrong, without the paths of the binary, the work directory and the home."""
        text = "%s: %s" % (type(e).__name__, e)
        for path, name in ((work, "<work>"), (binary, "<binary>"), (home, "<home>")):
            text = text.replace(path, name) if len(path) > 1 else text
        return text

    broken = None
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True,
                                 timeout=args.timeout).stdout.strip()
        with open(binary, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        report["binary"].update(version=version, sha256=digest)
        print("%s, sha256 %s" % (version, digest[:12]), flush=True)
    except (OSError, subprocess.SubprocessError) as e:
        broken = "the binary does not run: " + told(e)

    def run(size):
        if broken:
            return {}, broken
        root = os.path.join(work, "root-%d" % size)
        os.makedirs(root)
        profile, why = Profile(binary, root, size, args.timeout), None
        start = time.perf_counter()
        try:
            profile.run()
        except KeyboardInterrupt:
            why = INTERRUPTED
        except Exception as e:
            why = told(e)
        measured = dict(profile.measured, questions=profile.questions, seconds=round(time.perf_counter() - start, 1))
        print("%4d repositories: %s, %d answers checked in %.0f s" % (
            size, "failed: " + why if why else "passed", profile.questions, measured["seconds"]), flush=True)
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
        return measured, why

    try:
        profiles = run_profiles(args.sizes, run, save)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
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
