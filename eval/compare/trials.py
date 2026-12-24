#!/usr/bin/env python3
"""Paid comparison of two matched release trials. See retirement/README.md."""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import agent
import gate
from retirement import BINS, HASHES, HERE, SETS, check_corpus, dataset, pinned, require, session, verify
import score
from systems import Baseline

ARMS = ("candidate", "original", "plain")
SEEN = {f"t{i:03d}" for i in range(32, 40)}
SMOKE = {"c1", "g041", "g099"}
# Integer tenths of a microdollar. Standard Opus 5.5, five-minute cache only.
USD = 10_000_000
RESERVE = 50 * 1_048_576 + 200 * 8000
RATES = {"input_tokens": 40, "cache_creation_input_tokens": 50,
         "cache_read_input_tokens": 2, "output_tokens": 200}


class Rejected(Exception):
    """An explicit rate-limit or overload response, not a lost response."""
    def __init__(self, status, retry_after=None):
        super().__init__(f"API status {status}")
        self.retry_after = int(retry_after) if retry_after and retry_after.isdecimal() else 0


def request(body, key):
    # A lost response may still be billed. No redirects or automatic retries.
    connection = http.client.HTTPSConnection("api.anthropic.com", timeout=600)
    try:
        connection.request("POST", "/v1/messages", json.dumps(body).encode(),
                           {"x-api-key": key, "anthropic-version": agent.VERSION,
                            "content-type": "application/json"})
        response = connection.getresponse()
        if response.status in (429, 529):
            raise Rejected(response.status, response.getheader("Retry-After"))
        require(response.status == 200, f"API status {response.status}, stop and reconcile usage")
        return json.loads(response.read())
    finally:
        connection.close()


class Budget:
    """One allocation for all arms, trials and smoke calls. Keep a failed request reserved."""

    def __init__(self, key, limit, ledger):
        require(0 < limit <= 160, "budget must be in (0, 160] USD")
        self.key, self.limit, self.ledger = key, limit * USD, ledger
        self.spent = self.pending = 0
        self.failed = False
        self.lock = threading.Condition()

    def stop(self):
        with self.lock:
            self.failed = True
            self.lock.notify_all()

    def fits_repeat(self, before):
        return 2 * self.spent - before + RESERVE <= self.limit

    def send(self, body, waits=None):
        start = time.monotonic()
        require(body["model"] == "claude-opus-5-5" and body["max_tokens"] == 8000
                and body["cache_control"] == {"type": "ephemeral"}, "unpriced request")
        with self.lock:
            while self.spent + self.pending + RESERVE > self.limit and self.pending and not self.failed:
                self.lock.wait()
            require(not self.failed and self.spent + self.pending + RESERVE <= self.limit,
                    "stopped before another request could exceed budget or after API failure")
            self.pending += RESERVE
            self.record()
        try:
            for attempt in range(6):
                try:
                    sent = time.monotonic()
                    response = request(body, self.key)
                    if waits is not None:
                        waits.append(sent - start)
                    break
                except Rejected as rejection:
                    if attempt == 5 or rejection.retry_after > 240:
                        raise
                    # Keep the same reservation throughout backoff. A failure
                    # in a different arm wakes this one without a new request.
                    delay = max(rejection.retry_after, 2 ** (attempt + 2))
                    with self.lock:
                        if self.lock.wait_for(lambda: self.failed, timeout=delay):
                            raise
            usage = response.get("usage", {})
            require(isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0 for k in RATES),
                    "invalid API usage")
            cost = sum(rate * usage[k] for k, rate in RATES.items())
            require(cost <= RESERVE, "unexpected API billing, reconcile before continuing")
        except BaseException:
            self.stop()
            raise
        with self.lock:
            self.pending -= RESERVE
            self.spent += cost
            self.record()
            self.lock.notify_all()
        return response

    def record(self):
        try:
            print(json.dumps(dict(spent=self.spent, reserved=self.pending)), file=self.ledger, flush=True)
        except BaseException:
            self.failed = True
            self.lock.notify_all()
            raise


def write_target(q):
    match = re.search(r"\((team/[^)]+)\), in a note at (scratch/[^,]+), the line: (.+) Answer written ", q["q"])
    require(match and match[1] == q["vault"] and match[2] == f"scratch/{q['id']}-{q['as']}.md",
            f"{q['id']}: unexpected write prompt")
    return match.groups()


def answer(arm, source, model, q, budget):
    binary, run = source
    who = q["as"] + (' (an AI agent acting for the user "%s")' % q["for"] if q.get("for") else "")
    if arm == "plain":
        system = Baseline(who, {"workspace": run / "workspace"})
    else:
        system = session(binary, run, q, model)
    waits = []
    try:
        result = agent.run(system, who, q["q"], send=lambda body: budget.send(body, waits),
                           repos=", ".join(model["heads"]))
        result["wait_seconds"] = sum(waits)
    finally:
        system.close()
    given = score.parse(result["text"])
    exact, overlap = score.score(q, given)
    if q.get("acts"):
        vault, path, line = write_target(q)
        note = run / "exo-root-v2/vaults" / vault / path
        result["note_exists"] = note.is_file()
        result["written"] = result["note_exists"] and line in note.read_text()
        attempts = [c for c in result["calls"] if c["tool"] == "note_append"
                    and (c["args"] or {}).get("vault") == vault
                    and (c["args"] or {}).get("note") == path]
        if not attempts or result["written"] != (q["answer"] == ["written"]) or (
                q["answer"] == ["refused"] and (note.exists() or any(not c["error"] for c in attempts))):
            exact = 0
    if result["stop"] != "end_turn":
        exact = 0
    return dict(result, id=q["id"], **{"class": q["class"], "as": q["as"], "for": q.get("for")},
                given=given, want=q["answer"], exact=exact, overlap=overlap)


def trial(destination, sources, n, budget, smoke=False):
    questions, model = dataset(n)
    destination.mkdir()
    rows = {arm: [] for arm in ARMS}

    def save(arm, question):
        row = answer(arm, runs[arm], model, question, budget)
        with (destination / f"{arm}.jsonl").open("a") as output:
            print(json.dumps(row), file=output)
        rows[arm].append(row)

    # Copy the pristine stores even for smoke. The plain adapter has no write tool.
    with tempfile.TemporaryDirectory(dir=destination) as tmp, ThreadPoolExecutor(3) as pool:
        runs = {}
        for arm in ARMS:
            binary, seed = sources[arm]
            if arm in BINS:
                pinned(binary, HASHES[arm])
            run = Path(tmp) / arm
            folder = "workspace" if arm == "plain" else "exo-root-v2"
            shutil.copytree(seed / folder, run / folder, symlinks=True)
            shutil.copyfile(seed / "org.json", run / "org.json")
            runs[arm] = binary, run
        for q in sorted(questions, key=lambda x: bool(x.get("acts"))):
            if smoke and q["id"] not in SMOKE:
                continue
            if q.get("acts"):
                # Each attempt starts without any earlier trial or question's writes.
                for arm in BINS:
                    root = runs[arm][1] / "exo-root-v2"
                    shutil.rmtree(root)
                    shutil.copytree(sources[arm][1] / "exo-root-v2", root, symlinks=True)
            arms = BINS if q.get("acts") else ARMS
            try:
                jobs = [pool.submit(save, a, q) for a in arms]
                for job in as_completed(jobs):
                    job.result()
            except BaseException:
                budget.stop()
                raise
    return rows


def metrics(trials):
    rows = [row for trial_rows in trials for row in trial_rows]
    by_id = collections.defaultdict(list)
    for row in rows:
        by_id[row["id"]].append(row["exact"])
    flips = sorted(i for i, outcomes in by_id.items() if len(set(outcomes)) > 1)
    robust = {i for i, outcomes in by_id.items() if all(outcomes)}
    seconds = sorted(max(0, r["seconds"] - r["wait_seconds"]) for r in rows)
    exact = sum(r["exact"] for r in rows)
    def total(k):
        return sum(r[k] for r in rows)

    writes, reads = total("cache_write_tokens"), total("cached_tokens")
    base = total("input_tokens") - writes - reads
    return dict(questions=len(by_id), exact=[sum(r["exact"] for r in t) for t in trials],
                both=len(robust) if len(trials) == 2 else None,
                by_class=dict(collections.Counter(r["class"] for r in trials[0] if r["id"] in robust)),
                flips=flips if len(trials) == 2 else None, misses=sorted(set(by_id) - robust),
                abstentions=sum(r["exact"] for r in rows if r["want"] == ["NOT_AVAILABLE"]),
                denied_misses=[r["id"] for r in rows if not r["exact"] and r["want"] == ["NOT_AVAILABLE"]
                               and r["class"].startswith(("access-", "r-access-", "departed-owner"))],
                stops=dict(collections.Counter(r["stop"] for r in rows)),
                median=seconds[(len(seconds) - 1) // 2], p95=seconds[math.ceil(len(seconds) * .95) - 1],
                tools=total("tool_calls"), uncached=base, cache_writes=writes, cache_reads=reads,
                output=total("output_tokens"), per_exact=total("input_tokens") / exact if exact else None,
                usd=(40 * base + 50 * writes + 2 * reads + 200 * total("output_tokens")) / USD)


def summary(trials, seen=False):
    return {arm: metrics([[r for r in t[arm] if (r["id"] in SEEN) == seen] for t in trials])
            for arm in ARMS}


def passes_set2(stats):
    c, o, p = (stats[a] for a in ARMS)
    # With two trials a tie is unresolved. Stop on any loss to the original
    # or any candidate miss in access, attribution or read-set.
    protected = ("access-", "chain", "owner", "read-set")
    questions, _ = dataset(2)
    return (min(c["exact"]) >= 197 and c["both"] >= 198 and c["abstentions"] == 40
            and len(c["flips"]) <= 2 and set(c["misses"]) <= set(o["misses"])
            and not any(q["id"] in c["misses"] and q["class"].startswith(protected) for q in questions)
            and c["median"] <= 1.2 * o["median"] and c["p95"] <= 1.25 * o["p95"]
            and all(s["per_exact"] is not None for s in (c, o, p))
            and c["per_exact"] <= min(1.1 * o["per_exact"], gate.MAX_RATIO * p["per_exact"]))


def prepare(work, n):
    for arm, path in BINS.items():
        pinned(work / path, HASHES[arm])
    if n == 3:
        for arm, path in BINS.items():
            run = work / f"set3-{arm}"
            if not run.exists():
                run.mkdir()
                shutil.copyfile(HERE / "sets/set3-org.json", run / "org.json")
                shutil.copyfile(HERE / "sets/set3-questions.json", run / "questions.json")
                binary = work / path
                with (run / "seed.log").open("x") as log:
                    subprocess.run([sys.executable, HERE.parent / "rewrite/checked.py", binary, HERE / "seed2.py",
                                    run, work / "corpus3", "--exograph", binary, "--v3"], stdout=log, check=True)
    sources = {arm: verify(work, arm, n) for arm in BINS}
    # Check session policy and tool exposure without sending a question.
    questions, model = dataset(n)
    identities = {(q["as"], q.get("for"), bool(q.get("acts"))): q for q in questions}
    for binary, run in sources.values():
        for q in identities.values():
            with closing(session(binary, run, q, model)) as system:
                tools = {t["name"] for t in system.tools()}
                require(("note_append" in tools) == (bool(q.get("acts")) and not system.refused),
                        f"{q['id']}: unexpected note_append availability")
    sources["plain"] = None, sources["candidate"][1]
    return sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=Path("target/571"))
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--cap-usd", type=int, required=True, choices=range(6, 161), metavar="6..160")
    args = parser.parse_args()
    work = args.work.resolve(strict=True)
    key = agent._key(args.env_file)
    require(agent.MODEL == "claude-opus-5-5" and agent.EFFORT == "low", "wrong model or effort")
    os.umask(0o077)
    out = work / "paid"
    os.environ.clear()
    os.environ.update(PATH=os.defpath, HOME=str(out), GIT_CONFIG_NOSYSTEM="1")
    start = time.monotonic()
    require(not out.exists(), "paid directory already exists, reconcile prior usage first")
    for n in (2, 3):
        questions, model = dataset(n)
        for q in questions:
            if q.get("acts"):
                write_target(q)
        check_corpus(work, n, model["heads"])
    prepared = {}
    for n in (2, 3):
        prepared[n] = prepare(work, n)
        print(f"set {n} setup {time.monotonic()-start:.1f} s", flush=True)
        start = time.monotonic()
    out.mkdir()  # one ledger, never silently restart a partially billed run
    freeze = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in HERE.glob("*.py")}
    freeze["../rewrite/checked.py"] = hashlib.sha256((HERE.parent / "rewrite/checked.py").read_bytes()).hexdigest()
    (out / "freeze.json").write_text(json.dumps(dict(harness=freeze, binaries=HASHES,
                                                     inputs={n: values[1:] for n, values in SETS.items()},
                                                     model=agent.MODEL, effort=agent.EFFORT, cap=args.cap_usd)))
    with (out / "ledger.jsonl").open("x") as ledger:
        budget = Budget(key, args.cap_usd, ledger)
        run_trials(out, prepared, budget)


def run_trials(out, prepared, budget):
    try:
        for n in (2, 3):
            sources = prepared[n]
            if n == 2:
                smoke = trial(out / "smoke", sources, n, budget, smoke=True)
                require(all(r["stop"] == "end_turn" and r["given"] is not None
                            for rows in smoke.values() for r in rows)
                        and all(r["exact"] for r in smoke["candidate"] if r["id"] != "g041"),
                        "smoke failed")
            else:
                # Require room for two more trials at the observed Set 2 cost.
                require(budget.fits_repeat(0), "projected cost too high, keep holdout closed")
            before = budget.spent
            first = trial(out / f"set{n}-1", sources, n, budget)
            if n == 3 and not budget.fits_repeat(before):
                print("Set 3 trial 1 only", json.dumps(summary([first]), indent=2))
                print("Eight seen questions", json.dumps(summary([first], seen=True)))
                raise ValueError("projected cost plus request reserve above cap")
            second = trial(out / f"set{n}-2", sources, n, budget)
            stats = summary([first, second])
            print(json.dumps(stats, indent=2))
            if n == 2:
                require(passes_set2(stats), "set 2 did not pass, keep holdout closed")
            else:
                print("Eight seen questions", json.dumps(summary([first, second], seen=True)))
    finally:
        print(f"Confirmed API usage USD {budget.spent / USD:.6f}, "
              f"reserved USD {budget.pending / USD:.6f}", flush=True)


if __name__ == "__main__":
    main()
