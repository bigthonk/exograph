#!/usr/bin/env python3
"""Replays eval set 2's writes (org.json events, as seed2.py plants them) into
mcp-memory-service 13.2.1 (sqlite-vec backend, local ONNX embeddings), in its own terms.

    python3 eval/compare/seed2_mms.py <run dir>

<run dir> holds org.json, Dockerfile (image stage5-mms:13.2.1) and secrets/server.env
(MCP_API_KEY and MCP_DCR_REGISTRATION_KEY, throwaway). data/ must hold only the embedding
model, at data/.cache/mcp_memory/onnx_models/all-MiniLM-L6-v2/onnx/model.onnx (let the server
download it once on the real clock: under the fake clock its TLS download fails and the tool
silently falls back to hash vectors). Python standard library only. The server container is stage5-mms-server on 127.0.0.1:18490.

Mapping:
- A vault is a store (the tool's named partition): org, team-<t>, person-<p>, agent-<a>.
- Each event is one memory: content is the event's text; `agent_id` (the tool's
  authorship field, metadata.agent_id) and the tag `agent:<writer>` (what the REST
  transport derives from X-Agent-ID, and what search results show) name the writer, the
  last identity of the chain; the other tags are the category and the note's file name;
  memory_type is decision or meeting for those categories, observation otherwise. The
  call also carries X-Agent-ID: <writer>.
- A write that replaces an earlier one is `memory_update {content_hash, versioned: true,
  updates: {content, tags, metadata: {agent_id}, reason}}`: the old memory is kept and
  marked superseded by the new one, the tool's own lineage.
- Dates: the tool has no created-at a caller can set on a store, so the server runs under
  libfaketime reading <run dir>/clock/now, set before each write to the event's date at
  09:00 plus a minute per earlier event that day (as for Krimto). created_at and
  superseded_at therefore carry the event's date. After seeding the server is restarted
  on the real clock.
- Semantic deduplication is off (MCP_SEMANTIC_DEDUP_ENABLED=false): its default refuses a
  new memory that is similar to one from the last 24 hours, which would drop sibling
  events ("Retro 28 ..." after "Retro 27 ..."). Replacements are expressed explicitly.
  Exact duplicates are still refused (the content hash is global); such an event is
  mapped to the memory that already holds its text, and logged.
- Not stored, since the tool has no place for them: the chain beyond the writer (acting
  for), the read-set, and the organisation (who is a person or an agent, owners, teams).
- Access: one OAuth client per identity (gated dynamic registration, client_credentials),
  whose scope ceiling is `read:<store>` for each vault the identity reaches on its own
  (reach.py, contract 7.3, chain [identity]). The server enforces store scopes on
  memory_search, memory_list, memory_explore and memory_detail. Credentials go to
  <run dir>/creds/<identity>.json (throwaway).
Outputs: seed-log.json (event -> hash, outcome), seed-summary.json, creds/.
"""
import json, os, subprocess, sys, time, urllib.request, urllib.error, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach

URL = "http://127.0.0.1:18490"
NAME = "stage5-mms-server"
IMAGE = "stage5-mms:13.2.1"
FAKE = ["-e", "LD_PRELOAD=/usr/lib/aarch64-linux-gnu/faketime/libfaketimeMT.so.1", "-e", "FAKETIME_TIMESTAMP_FILE=/clock/now",
        "-e", "FAKETIME_NO_CACHE=1", "-e", "FAKETIME_DONT_FAKE_MONOTONIC=1"]
TYPES = {"decision": "decision", "meeting": "meeting"}


def store_of(vault):
    return vault.replace("/", "-")


def start(run_dir, fake):
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
    cmd = ["docker", "run", "-d", "--name", NAME, "-p", "127.0.0.1:18490:8000",
           "-v", os.path.join(run_dir, "data") + ":/data", "-v", os.path.join(run_dir, "clock") + ":/clock:ro",
           "--env-file", os.path.join(run_dir, "secrets", "server.env")] + (FAKE if fake else []) + [
           "-e", "HOME=/data", "-e", "MCP_OAUTH_ENABLED=true", "-e", "MCP_ALLOW_ANONYMOUS_ACCESS=false",
           "-e", "MCP_OAUTH_STORAGE_BACKEND=sqlite", "-e", "MCP_OAUTH_SQLITE_PATH=/data/oauth.db",
           "-e", "MCP_OAUTH_ACCESS_TOKEN_EXPIRE_MINUTES=240", "-e", "MCP_SEMANTIC_DEDUP_ENABLED=false",
           IMAGE, "memory", "server", "--http", "--http-host", "0.0.0.0", "--http-port", "8000"]
    subprocess.run(cmd, check=True, capture_output=True)
    for _ in range(300):
        try:
            if urllib.request.urlopen(URL + "/api/health", timeout=5).status == 200:
                return
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("server did not come up")


def secret(run_dir, name):
    for line in open(os.path.join(run_dir, "secrets", "server.env")):
        k, _, v = line.strip().partition("=")
        if k == name:
            return v
    raise KeyError(name)


def http(method, path, body=None, headers=None, form=False):
    h = dict(headers or {})
    data = None
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
    req = urllib.request.Request(URL + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw


def tool(name, args, headers):
    s, r = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": name, "arguments": args}}, headers)
    if s != 200 or "result" not in r:
        return False, json.dumps(r)
    text = "\n".join(c.get("text", "") for c in r["result"].get("content", []) if c.get("type") == "text")
    return not r["result"].get("isError"), text


def find_hash(key, store, text):
    """The hash of the live memory in `store` whose content is exactly `text`."""
    for page in range(1, 100):
        ok, out = tool("memory_list", {"store": store, "page_size": 100, "page": page}, key)
        mems = json.loads(out).get("memories", []) if ok else []
        for m in mems:
            if m["content"] == text:
                return m["content_hash"]
        if len(mems) < 100:
            return None
    return None


def main():
    run_dir = os.path.abspath(sys.argv[1])
    model = json.load(open(os.path.join(run_dir, "org.json")))
    org = model["org"]
    if os.path.exists(os.path.join(run_dir, "data", ".local")):
        raise SystemExit("data/.local exists; remove it to seed again")
    if not os.path.exists(os.path.join(run_dir, "data", ".cache", "mcp_memory", "onnx_models", "all-MiniLM-L6-v2",
                                       "onnx", "model.onnx")):
        raise SystemExit("the embedding model is not cached in data/.cache (see the docstring)")
    os.makedirs(os.path.join(run_dir, "clock"), exist_ok=True)
    clock = os.path.join(run_dir, "clock", "now")

    def set_clock(text):  # atomically: libfaketime kills the server if it reads a half-written file
        open(clock + ".tmp", "w").write(text + "\n")
        os.replace(clock + ".tmp", clock)
    set_clock("2026-01-04 09:00:00")
    t0 = time.time()
    start(run_dir, fake=True)
    t1 = time.time()
    key = {"X-API-Key": secret(run_dir, "MCP_API_KEY")}
    s, r = http("GET", "/api/health/model", headers=key)
    print("embedding model:", s, r, flush=True)
    if s != 200 or "hash_fallback" in json.dumps(r):
        raise SystemExit("the server is not using the ONNX model")
    hashes, log, per_day = {}, [], {}
    for e in model["events"]:
        n = per_day.get(e["date"], 0)
        per_day[e["date"]] = n + 1
        set_clock("%s %02d:%02d:00" % (e["date"], 9 + n // 60, n % 60))
        writer, store = e["by"], store_of(e["vault"])
        tags = ["agent:" + writer, e["category"], os.path.basename(e["note"])[:-3]]
        h = dict(key, **{"X-Agent-ID": writer})
        if e.get("supersedes"):
            ok, out = tool("memory_update", {"content_hash": hashes[e["supersedes"]], "versioned": True, "updates": {
                "content": e["text"], "tags": tags, "memory_type": TYPES.get(e["category"], "observation"),
                "metadata": {"agent_id": writer}, "reason": "replaced by %s" % writer}}, h)
            new = out.split("New hash: ", 1)[1].split(",")[0].strip() if ok and "New hash: " in out else None
            outcome = "versioned" if new else "failed"
        else:
            ok, out = tool("memory_store", {"content": e["text"], "agent_id": writer, "store": store,
                                            "metadata": {"tags": tags, "type": TYPES.get(e["category"], "observation")}}, h)
            new = out.split("hash: ", 1)[1].split(")")[0].strip() if ok and "hash: " in out else None
            outcome = "stored" if new else "failed"
            if not new and "uplicate" in out:
                new = find_hash(key, store, e["text"])
                outcome = "duplicate: mapped to the existing memory" if new else "refused: exact duplicate of a memory not live in this store (superseded)"
        hashes[e["id"]] = new
        log.append({"id": e["id"], "store": store, "writer": writer, "outcome": outcome, "hash": new,
                    "detail": None if outcome in ("stored", "versioned") else out[:300]})
        if outcome not in ("stored", "versioned"):
            print("%s %s: %s" % (e["id"], outcome, out[:200]), flush=True)
    s, r = http("GET", "/api/health/model", headers=key)
    print("embedding model after the writes:", s, r, flush=True)
    if s != 200 or "hash_fallback" in json.dumps(r):
        raise SystemExit("the server fell back to hash vectors")
    t2 = time.time()
    # stop, then start again on the real clock, and register one client per identity
    subprocess.run(["docker", "stop", "-t", "30", NAME], check=True, capture_output=True)
    start(run_dir, fake=False)
    reg = {"Authorization": "Bearer " + secret(run_dir, "MCP_DCR_REGISTRATION_KEY")}
    os.makedirs(os.path.join(run_dir, "creds"), exist_ok=True)
    scopes = {}
    for ident in sorted(org["people"]) + sorted(org["agents"]):
        scope = " ".join("read:" + store_of(v) for v in sorted(reach.reach(org, [ident])))
        s, r = http("POST", "/oauth/register", {"client_name": ident, "grant_types": ["client_credentials"],
                                                "token_endpoint_auth_method": "client_secret_post", "scope": scope}, reg)
        if s != 201:
            raise SystemExit("register %s: %s %s" % (ident, s, r))
        json.dump({"client_id": r["client_id"], "client_secret": r["client_secret"], "scope": r["scope"]},
                  open(os.path.join(run_dir, "creds", ident + ".json"), "w"))
        scopes[ident] = scope
    t3 = time.time()
    json.dump(log, open(os.path.join(run_dir, "seed-log.json"), "w"), indent=1)
    count = {}
    for x in log:
        count[x["outcome"]] = count.get(x["outcome"], 0) + 1
    summary = {"events": len(log), "outcomes": count, "scopes": scopes,
               "seconds": {"start_fake": round(t1 - t0, 1), "writes": round(t2 - t1, 1),
                           "restart_and_register": round(t3 - t2, 1), "total": round(t3 - t0, 1)}}
    json.dump(summary, open(os.path.join(run_dir, "seed-summary.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
