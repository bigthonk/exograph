#!/usr/bin/env python3
"""Seed or reset a disposable Zep Cloud project for set 2 (requires approval).

    python3 eval/compare/seed_zep.py RUN_DIR [--reset]

Only the checked-in synthetic corpus is sent. Keep the private run directory
and the same project key until reset finishes. See zep-eligibility.md.
"""
import argparse
import json
import time
from pathlib import Path
from uuid import UUID, uuid4

from seed_graphiti import describe, ref_times
from system_zep import CORPUS, Cloud, TaskFailed


def save(cloud, state):
    tmp = cloud.path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "signature": cloud.signature(state)}, indent=2))
    tmp.replace(cloud.path)


def task_from(result):
    if not result.get("task"):
        raise TaskFailed("Zep returned no task")
    return result["task"]


def wait(cloud, task):
    """Both indexing and deletion are asynchronous. A partial task is a failure."""
    deadline = time.monotonic() + 900
    while task.get("status") in (None, "pending", "processing"):
        if not task.get("uuid"):
            raise TaskFailed("Zep returned an untrackable task")
        if time.monotonic() >= deadline:
            raise RuntimeError("timed out waiting for Zep task")
        time.sleep(2)
        task = cloud.request("GET", "tasks/%s" % UUID(task["uuid"]))
    if task["status"] != "succeeded":
        raise TaskFailed("Zep task did not succeed")


def seed(cloud):
    events = json.loads(CORPUS.read_text())["events"]
    times = ref_times(events)
    started = time.monotonic()
    state = {"run": uuid4().hex, "status": "seeding", "graphs": {}}
    # Reserve the run before creating anything remotely. Never append or reuse.
    try:
        cloud.path.touch(exist_ok=False)
    except FileExistsError:
        raise RuntimeError("Zep run already exists: choose a fresh directory") from None
    save(cloud, state)
    for vault in sorted({e["vault"] for e in events}):
        # A lost create reply must leave enough information to find the graph.
        state["creating"] = "exograph-%s-%s" % (state["run"], vault.replace("/", "-"))
        save(cloud, state)
        graph = cloud.request("POST", "graphs", {"name": state["creating"]})
        state["graphs"][vault] = str(UUID(graph["uuid"]))
        del state["creating"]
        save(cloud, state)

    for event in events:
        graph = state["graphs"][event["vault"]]
        body = {"type": "text", "data": event["text"], "reference_time": times[event["id"]],
                "source_description": describe(event)}
        result = cloud.request("POST", "graphs/%s/episodes" % graph, body)
        wait(cloud, task_from(result))
    state.update(status="ready", events=len(events), seconds=round(time.monotonic() - started, 1))
    save(cloud, state)
    print("Zep ready: %d events in %.1fs" % (len(events), state["seconds"]))


def reset(cloud):
    state = cloud.load()
    state["status"] = "resetting"
    save(cloud, state)
    if "creating" in state:
        name = state["creating"]
        page = cloud.request("POST", "graphs/list", {"search": name})
        matches = [g for g in (page.get("items") or []) if g.get("name") == name]
        if len(matches) > 1 or page.get("next_cursor") or any(g.get("type") == "user" for g in matches):
            raise RuntimeError("ambiguous Zep graph creation: inspect disposable project")
        if matches:
            state["graphs"]["pending"] = str(UUID(matches[0]["uuid"]))
            del state["creating"]
            save(cloud, state)

    # A delayed create can change the graph list between reset attempts.
    deleting = state.setdefault("deleting", {})
    for vault, graph in list(state["graphs"].items()):
        if graph not in deleting:
            result = cloud.request("DELETE", "graphs/%s" % UUID(graph))
            deleting[graph] = task_from(result) if result is not None else None
            save(cloud, state)
        if deleting[graph] is not None:
            try:
                wait(cloud, deleting[graph])
            except TaskFailed:
                del deleting[graph]  # permit another deletion attempt
                save(cloud, state)
                raise
        del state["graphs"][vault], deleting[graph]
        save(cloud, state)
    if "creating" in state:
        # The create may still be in flight. Keep the name so a retry can find it.
        raise RuntimeError("creation unresolved: retry reset or inspect project for " + state["creating"])
    state["status"] = "reset"
    save(cloud, state)
    print("Zep reset complete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    if not args.run_dir.is_dir():
        parser.error("create a private run directory first")
    try:
        cloud = Cloud(args.run_dir)
        if args.reset:
            reset(cloud)
        else:
            seed(cloud)
    except (RuntimeError, KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
