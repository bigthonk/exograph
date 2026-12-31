"""Choose which heavy jobs of one CI run go to the self-hosted runners.

Runs in the placement job. Each runs-on checks trust again, so this only balances
load. Any doubt or error leaves every job on GitHub's hosted runners.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import re
import sys
import time
from urllib.request import Request, urlopen

LABEL = "rattle-builder"
SCOPE = "CI scope"
PLACE = "CI placement"
HOSTED_SLOTS = 20
MAX_RUNS = 16
DEADLINE = 20

WEB_PARTS = ["checks", "journeys --project=local --shard=1/2",
             "journeys --project=local --shard=2/2",
             "journeys --project=hosted --shard=1/2",
             "journeys --project=hosted --shard=2/2"]

# Minutes each job takes on a hosted runner and on a self-hosted one.
COST = {
    "rewrite": (14.5, 16.5),
    "rust": (9.0, 7.5),
    "props": (3.5, 2.0),
    "content": (1.5, 1.5),
    "checks": (9.0, 5.0),
    "web0": (8.5, 4.0),
    "web1": (7.0, 5.5),
    "web2": (5.0, 4.0),
    "web3": (9.0, 8.0),
    "web4": (5.0, 4.5),
}
NAMES = {
    "Portable Rust (fmt, clippy, build, test)": "rewrite",
    "Default product and native layout": "rust",
    "property tests (audit P1 harness, 64 cases)": "props",
    "site and README contracts": "content",
    "web (editorial checks)": "checks",
    **{f"web / web ({part})": f"web{i}" for i, part in enumerate(WEB_PARTS)},
}
OTHER = {"demo (setup, tour --check, viz check)": 3.5}
WEB = [f"web{i}" for i in range(len(WEB_PARTS))]
ROUTES = {
    "full": ["rust", "rewrite", "props", *WEB],
    "ui": ["content", *WEB],
    "editorial": ["content", "checks"],
}


def slots_from(value):
    """The number of self-hosted runners in use; anything but 1-99 means none."""
    value = value.strip()
    return int(value) if re.fullmatch(r"[1-9][0-9]?", value) else 0


class Pool:
    """When each runner of a pool is expected to be free, in minutes from now."""

    def __init__(self, slots, running=(), queued=()):
        self.free = sorted(running, reverse=True)[:slots]
        self.free += [0.0] * (slots - len(self.free))
        for minutes in [*sorted(running, reverse=True)[slots:], *sorted(queued, reverse=True)]:
            self.take(minutes)

    def finish(self, minutes):
        return min(self.free) + minutes

    def take(self, minutes):
        slot = self.free.index(min(self.free))
        self.free[slot] += minutes


def place(route, hosted, local, others=0):
    """Give each job, largest first, to the pool expected to finish it sooner.

    others is how many other runs are choosing right now. They are taken to
    make the same choices, so each choice claims that many runners more.
    """
    chosen = []
    for job in sorted(ROUTES[route], key=lambda j: -COST[j][0]):
        there, here = COST[job]
        if local.finish(here) < hosted.finish(there):
            chosen.append(job)
            for _ in range(others + 1):
                local.take(here)
        else:
            for _ in range(others + 1):
                hosted.take(there)
    return chosen


def minutes_since(stamp, now):
    if not stamp:
        return 0.0
    started = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return max(0.0, (now - started).total_seconds() / 60)


def trusted_run(run):
    """Whether another run can place jobs on the self-hosted runners.

    Same limits as the workflow and the runner gate: a push to main or a
    pull request from this repository, started by the owner.
    """
    if run.get("event") not in ("push", "pull_request"):
        return False
    actor = (run.get("actor") or {}).get("login")
    triggering = (run.get("triggering_actor") or {}).get("login") or actor
    if actor != "bigthonk" or triggering != "bigthonk":
        return False
    if run.get("event") == "push":
        return run.get("head_branch") == "main"
    head = (run.get("head_repository") or {}).get("full_name")
    return head == "bigthonk/exograph"


def observe(runs, slots, now):
    """Pools filled with the unfinished jobs of other runs, and how many runs are undecided."""
    running = {False: [], True: []}
    queued = {False: [], True: []}
    undecided = 0
    for item in runs:
        if isinstance(item, dict):
            jobs = item.get("jobs") or []
            trusted = item.get("trusted", True)
        else:
            jobs = item
            trusted = True
        # A trusted run is still choosing while CI scope or CI placement has not
        # finished, and also before its jobs are listed. Untrusted runs never
        # take the self-hosted runners, so they are not counted as choosing.
        choosing = trusted and not jobs
        for job in jobs:
            if job["status"] == "completed":
                continue
            if trusted and job["name"] in (SCOPE, PLACE):
                choosing = True
            local = LABEL in (job.get("labels") or [])
            key = NAMES.get(job["name"])
            cost = COST[key][local] if key else OTHER.get(job["name"], 0.5)
            if job["status"] == "in_progress":
                running[local].append(max(0.5, cost - minutes_since(job.get("started_at"), now)))
            else:
                queued[local].append(cost)
        if choosing:
            undecided += 1
    return Pool(HOSTED_SLOTS, running[False], queued[False]), Pool(slots, running[True], queued[True]), undecided


def fetch(path, token, end):
    left = end - time.monotonic()
    if left <= 0:
        raise TimeoutError("reading the queue took too long")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    request = Request(f"{api}/repos/{os.environ['GITHUB_REPOSITORY']}/actions/{path}", headers={
        "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "exograph-ci"})
    with urlopen(request, timeout=min(left, 8)) as response:
        return json.load(response)


def observe_queue(token, this_run):
    end = time.monotonic() + DEADLINE
    found = {}
    for status in ("in_progress", "queued"):
        page = fetch(f"workflows/ci.yml/runs?status={status}&per_page=100", token, end)
        for run in page["workflow_runs"]:
            if str(run["id"]) != this_run and run["id"] not in found:
                found[run["id"]] = trusted_run(run)
    # Each run read costs one request of the hourly allowance of GITHUB_TOKEN.
    # Read an even spread of at most MAX_RUNS and let them stand for the rest.
    ids = sorted(found)
    if len(ids) <= MAX_RUNS:
        sample = ids
    else:
        sample = [ids[i * len(ids) // MAX_RUNS] for i in range(MAX_RUNS)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = list(pool.map(lambda i: fetch(f"runs/{i}/jobs?per_page=50", token, end)["jobs"], sample))
    by_id = dict(zip(sample, jobs))
    # Repeat a sampled run together with its own trust flag. Pairing a sampled
    # job list with a different run's trust can hide a busy self-hosted pool
    # or count a hosted-only run as local load.
    return [{"jobs": by_id[sample[i % len(sample)]],
             "trusted": found[sample[i % len(sample)]]}
            for i in range(len(ids))]


def choose(env, read=observe_queue):
    slots = slots_from(env.get("SLOTS", ""))
    route = env.get("ROUTE", "")
    if not slots or env.get("TRUSTED") != "true" or route not in ROUTES:
        return []
    try:
        runs = read(env["GH_TOKEN"], env["GITHUB_RUN_ID"])
        hosted, local, undecided = observe(runs, slots, datetime.now(timezone.utc))
        return place(route, hosted, local, undecided)
    except Exception as error:  # Placement must never fail CI.
        print(f"No placement ({type(error).__name__}); using hosted runners.", file=sys.stderr)
        return []


def encode(chosen):
    """',rust,web0,': each name between commas, as the runs-on conditions look for it."""
    return "," + ",".join(chosen) + "," if chosen else ""


if __name__ == "__main__":
    chosen = choose(os.environ)
    print("Self-hosted jobs: " + (", ".join(chosen) or "none"))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("self_hosted=" + encode(chosen), file=output)
