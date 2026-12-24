#!/usr/bin/env python3
"""Plants eval set 2's organisation (org.json) into a Letta V1 server 0.16.8 through its REST
API, one agent and one archive per set of vaults an asker may read, or removes them again.

    python3 eval/compare/seed_letta.py <run dir> [--url http://127.0.0.1:8283]
        [--password-file FILE] [--embedding-url http://127.0.0.1:11434/v1]
        [--embedding-model nomic-embed-text] [--embedding-dim 768] [--allow-host HOST ...]
    python3 eval/compare/seed_letta.py <run dir> --reset [--password-file FILE] [--allow-host HOST ...]

<run dir> holds org.json and questions.json. Python standard library only. The server and the
embedding model must be running (docs/landscape/tools/letta-eligibility.md); nothing is installed
or started here.

Money. The only model Letta calls here is the embedding model. --embedding-url is the address of
an OpenAI-compatible endpoint as the Letta server sees it, and it must be on this machine: any
other host is refused unless named with --allow-host, since Letta's own default embedding model
(letta/letta-free) is a hosted service. The same rule holds for --url. The agents are created
with a language model on a closed local port and are never sent a message.

How each event is written, as one passage of archival memory:
  - text: the event's text, as the writer wrote it.
  - created_at: the event's date, 09:00 UTC plus one minute per earlier event that day. Letta
    shows it on every result and filters on it (start_datetime, end_datetime).
  - tags: Letta's own way to label a passage, shown on every result: vault:<vault>, note:<path>,
    category:<category>, written-by:<writer> and chain:<first> > ... > <writer>.
  - a write that replaces an earlier one is a further passage. Letta has no link between
    passages and no way to edit one, so the older value stays beside the newer one and only
    their dates order them.
  - read-sets are not recorded: Letta has nowhere to put what a writer had read.
The organisation itself (the baseline's organisation.toml) is one passage per person and agent,
tagged `organisation`, dated the start of the first event's day, for whoever reads the org vault.

An archive cannot be shared here: an agent holds one archive only, so a vault is copied into the
archive of every reach that includes it.

<run dir>/letta-state.json names the run and everything it is about to create, and is written
before anything is created, so that --reset also cleans up after a seeding that stopped half way.
Objects are named exo-eval-<run id>-<reach>. --reset deletes the ids that were recorded, and by
name whatever an interrupted seeding created and did not come to record.
"""
import argparse, concurrent.futures, json, os, sys, threading, time, urllib.parse, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach
from system_letta import STATE, VERSION, Client, LettaError, chain_of, id_of, in_our_words, local_only, reach_key, read_org

BATCH = 100
WORKERS = 4  # agents built at once; one server gains little from more
# Letta requires a language model on every agent. Nothing listens on this port.
NO_MODEL = {"model": "none", "model_endpoint_type": "openai", "model_endpoint": "http://127.0.0.1:9/v1",
            "context_window": 8192}


def roster(org, day):
    """One passage per person and agent: the facts of the baseline's organisation.toml."""
    out = []
    for p, d in sorted(org["people"].items()):
        out.append("%s (%s) is a person. Teams: %s." % (p, d["name"], ", ".join(d["teams"]) or "none"))
    for a, d in sorted(org["agents"].items()):
        okind, oname = d["owner"].split(":", 1)
        text = "%s is an %s agent. Owner, accountable for it: %s %s. Teams: %s." % (
            a, "AI" if d["kind"] == "ai" else d["kind"], okind, oname, ", ".join(d["teams"]) or "none")
        if sorted(d["ceiling"]) != sorted(reach.KINDS):
            text += " It may reach only %s vaults." % " and ".join(d["ceiling"])
        out.append(text)
    return [{"text": t, "tags": ["vault:org", "organisation", "written-by:eval-harness"],
             "created_at": day + "T00:00:00+00:00"} for t in out]


def passages(model):
    """[(vault, passage)] for the whole organisation, in the order of the events."""
    events, per_day = model["events"], {}
    out = [("org", p) for p in roster(model["org"], min(e["date"] for e in events))]
    for e in events:
        n = per_day.get(e["date"], 0)
        per_day[e["date"]] = n + 1
        out.append((e["vault"], {
            "text": e["text"], "created_at": "%sT%02d:%02d:00+00:00" % (e["date"], 9 + n // 60, n % 60),
            "tags": ["vault:" + e["vault"], "note:" + e["note"], "category:" + e["category"],
                     "written-by:" + e["by"], "chain:" + " > ".join(e["chain"])]}))
    return out


def save(path, state):
    with open(path + ".tmp", "w") as f:
        json.dump(state, f, indent=1)
    os.replace(path + ".tmp", path)


def object_name(state, key):
    return "exo-eval-%s-%s" % (state["run_id"], key)


def build(client, name, mine, embedding, record):
    """One archive holding `mine`, and the one agent that searches it. `record` keeps each id as
    soon as it is known, for --reset."""
    archive = id_of(client.request("the creation of an archive", "POST", "/v1/archives/",
                                   {"name": name, "embedding_config": embedding}), "archive")
    record(archive_id=archive)
    for i in range(0, len(mine), BATCH):
        part = mine[i:i + BATCH]
        made = client.request("the storing of passages", "POST", "/v1/archives/%s/passages/batch" % archive, {"passages": part})
        stored = [p for p in made if isinstance(p, dict) and p.get("embedding")] if isinstance(made, list) else []
        if sorted(str(p.get("text")) for p in stored) != sorted(p["text"] for p in part) or len(stored) != len(made):
            raise LettaError("Letta did not store and embed every passage of %s" % name)
    agent = id_of(client.request("the creation of an agent", "POST", "/v1/agents/", {
        "name": name, "llm_config": NO_MODEL, "embedding_config": embedding, "include_base_tools": False,
        "memory_blocks": [], "initial_message_sequence": [], "timezone": "UTC"}), "agent")
    record(agent_id=agent)
    client.request("the attaching of an archive", "PATCH", "/v1/agents/%s/archives/attach/%s" % (agent, archive))
    found = client.request("the test search", "GET", "/v1/agents/%s/archival-memory/search" % agent,
                           query={"query": mine[0]["text"] if mine else "anything", "top_k": 1})
    if not isinstance(found, dict) or found.get("count") != min(1, len(mine)):
        raise LettaError("the agent %s does not find what was stored for it" % name)
    record(passages=len(mine))


def seed(run_dir, client, embedding):
    path = os.path.join(run_dir, STATE)
    if os.path.exists(path):
        raise LettaError("%s exists: this run directory is seeded, or a seeding stopped half way; run --reset first" % STATE)
    model, sha256 = read_org(run_dir)
    with open(os.path.join(run_dir, "questions.json")) as f:
        questions = json.load(f)["questions"]
    client.check()
    reaches = {}
    for q in questions:
        vaults = sorted(reach.reach(model["org"], chain_of(q)))
        reaches[reach_key(vaults)] = vaults
    state = {"complete": False, "run_id": uuid.uuid4().hex[:12], "url": client.url, "letta": VERSION,
             "embedding": embedding, "org_sha256": sha256, "planned": sorted(reaches), "agents": {}}
    whole = "%s.%s" % (path, state["run_id"])
    save(whole, state)
    try:
        os.link(whole, path)  # never half written, and of two seedings started together one stops here
    except FileExistsError:
        raise LettaError("another seeding of this run directory has just started") from None
    finally:
        os.remove(whole)
    everything, t0 = passages(model), time.time()
    lock, pool = threading.Lock(), concurrent.futures.ThreadPoolExecutor(WORKERS)

    def one(key):
        name, vaults = object_name(state, key), reaches[key]

        def record(**known):
            with lock:
                state["agents"].setdefault(key, {"vaults": vaults}).update(known)
                save(path, state)
        mine = [p for v, p in everything if v in vaults]
        build(client, name, mine, embedding, record)
        print("%s: %d passages from %d vaults" % (name, len(mine), len(vaults)), flush=True)

    try:
        for done in concurrent.futures.as_completed([pool.submit(one, key) for key in sorted(reaches)]):
            done.result()
    finally:  # after a failure, start no further agent
        pool.shutdown(cancel_futures=True)
    state["complete"], state["seconds"] = True, round(time.time() - t0, 1)
    save(path, state)
    return state


def reset(run_dir, client, state):
    """Deletes this run's agents and archives (an archive takes its passages with it), checks
    that they are gone, and only then forgets the run."""
    client.check()
    deleted = 0
    for key in state["planned"]:
        name, entry = object_name(state, key), state["agents"].get(key, {})
        for kind, field in (("agents", "agent_id"), ("archives", "archive_id")):  # an agent refers to its archive

            def here():
                if field not in entry:  # not recorded, so found by its name
                    listed = client.request("the lookup by name", "GET", "/v1/%s/" % kind, query={"name": name})
                    if not isinstance(listed, list) or not all(isinstance(x, dict) for x in listed):
                        raise LettaError("Letta did not list its %s" % kind)
                    return [id_of(x, kind[:-1]) for x in listed if x.get("name") == name]
                try:
                    return [id_of(client.request("the lookup by id", "GET", "/v1/%s/%s" % (kind, entry[field])), kind[:-1])]
                except LettaError as e:
                    if e.status != 404:
                        raise
                    return []

            for ident in here():
                client.request("the deletion", "DELETE", "/v1/%s/%s" % (kind, ident))
                deleted += 1
            if here():
                raise LettaError("Letta still has %s %s after deleting it" % (kind, name))
    os.remove(os.path.join(run_dir, STATE))
    return deleted


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("--url", default="http://127.0.0.1:8283")
    ap.add_argument("--password-file")
    ap.add_argument("--embedding-url", default="http://127.0.0.1:11434/v1")
    ap.add_argument("--embedding-model", default="nomic-embed-text")
    ap.add_argument("--embedding-dim", type=int, default=768)
    ap.add_argument("--allow-host", action="append", default=[], metavar="HOST")
    ap.add_argument("--reset", action="store_true", help="delete what this run directory's seeding created")
    a = ap.parse_args(argv)
    failure = None
    try:
        run(a)
    except Exception as e:
        failure = in_our_words(e, "stopped by an unexpected failure")
    if failure:  # raised here, so that no traceback carries what was caught
        raise SystemExit("seed_letta: " + failure.full()) from None


def run(a):
    run_dir = os.path.abspath(a.run_dir)
    if a.reset:
        path = os.path.join(run_dir, STATE)
        if not os.path.exists(path):
            print("nothing to reset: no %s in the run directory" % STATE)
            return
        with open(path) as f:
            state = json.load(f)
        local_only(state["url"], "the seeded Letta server", a.allow_host)
        n = reset(run_dir, Client(state["url"], a.password_file), state)  # the server that was seeded
        print("deleted %d agents and archives of run %s" % (n, state["run_id"]))
        return
    local_only(a.url, "the Letta server", a.allow_host)
    local_only(a.embedding_url, "the embedding endpoint", a.allow_host)
    embedding = {"embedding_endpoint_type": "openai", "embedding_endpoint": a.embedding_url,
                 "embedding_model": a.embedding_model, "embedding_dim": a.embedding_dim}
    state = seed(run_dir, Client(a.url, a.password_file), embedding)
    print(json.dumps({"run_id": state["run_id"], "agents": len(state["agents"]), "seconds": state["seconds"],
                      "passages": sum(x["passages"] for x in state["agents"].values())}))


if __name__ == "__main__":
    main()
