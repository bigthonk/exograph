#!/usr/bin/env python3
"""Seeds Cognee (cognee/cognee:1.6.11 API container, named by cognee_api_container in the run
dir's settings.json) with comparison set 2 (<run dir>/org.json).

    python3 eval/compare/seed_cognee2.py <run dir> <step> [vault...]

    seed_cognee2.py <run dir> users     # admin, tenant, team roles, 12 people, 4 team service users, 6 agents
    seed_cognee2.py <run dir> datasets  # one dataset per vault + "code", all created by the admin
    seed_cognee2.py <run dir> grants    # reach (eval/compare/reach.py, one-identity chains) as Cognee grants
    seed_cognee2.py <run dir> verify    # each identity's GET /datasets against reach()
    seed_cognee2.py <run dir> code      # the eight repositories into "code" (content_type=code)
    seed_cognee2.py <run dir> roster    # organisation roster (people, agents, kinds, owners, teams) into "org"
    seed_cognee2.py <run dir> writes    # the 529 events, in order, each with its actor's key (POST /add)
    seed_cognee2.py <run dir> cognify   # POST /cognify then POST /improve, per dataset, as the admin

All HTTP calls are made with curl inside the API container (no host ports). Keys are
throwaway, for invented accounts, kept in <run dir>/keys.json. Outputs go to <run dir>/out/.

Wave 4 (2026-12-06) changes from the wave-3 seed:
- Each write's text carries what the baseline's git notes and Exograph carry, as a small
  Markdown document: the note title as heading, the note path, the date, the writer, the
  chain (baseline `Chain:` trailer format) and the "- [category] text" line. A write that
  replaces an earlier entry says so and quotes the replaced entry with its date (Exograph
  links it; the baseline keeps it in git history). Wave 3 sent the bare text only.
- `roster` adds the organisation roster (the baseline's organisation.toml content) to the
  org dataset, so the writer's kind and owner can be looked up as in the baseline.
"""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach  # noqa: E402
from seed2 import roster_toml, ident  # noqa: E402

D = os.path.abspath(sys.argv[1])
sys.argv = sys.argv[1:]
CONTAINER = json.load(open(os.path.join(D, "settings.json")))["cognee_api_container"]

B = "http://localhost:8000/api/v1"
KEYS = os.path.join(D, "keys.json")
STATE = os.path.join(D, "state.json")
REPOS = ["memchr", "aho-corasick", "click", "pflag", "cobra", "ky", "gson", "cJSON"]
MODEL = json.load(open(os.path.join(D, "org.json")))
ORG = MODEL["org"]
TEAMS = sorted(set(t for d in list(ORG["people"].values()) + list(ORG["agents"].values()) for t in d["teams"]))
ADMIN = "larkspur-admin"


def curl(args, timeout=3600):
    p = subprocess.run(["docker", "exec", "-i", CONTAINER, "curl", "-sS", "-m", str(timeout),
                        "-w", "\n%{http_code} %{time_total}"] + args, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    body, _, tail = p.stdout.rpartition("\n")
    code, secs = tail.split() if tail else ("000", "0")
    try:
        body = json.loads(body)
    except ValueError:
        pass
    return int(code), float(secs), body


def keys():
    return json.load(open(KEYS)) if os.path.exists(KEYS) else {}


def state():
    return json.load(open(STATE)) if os.path.exists(STATE) else {}


def save(obj, path):
    json.dump(obj, open(path, "w"), indent=1)


def auth(who):
    return ["-H", "X-Api-Key: " + keys()[who]["key"]]


def jpost(who, path, body=None):
    args = auth(who) + ["-X", "POST", B + path]
    if body is not None:
        args += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    return curl(args)


def log(name, obj):
    with open(os.path.join(D, "out", name), "a") as f:
        f.write(json.dumps(obj) + "\n")


def vaults():
    vs = ["org"] + ["team/" + t for t in TEAMS] + ["person/" + p for p in sorted(ORG["people"])] + \
         ["agent/" + a for a in sorted(ORG["agents"])]
    return vs


def ds_name(vault):
    return vault.replace("/", "-")  # org, team-platform, person-amara, agent-ledger-bot


def register(name):
    pw = "pw-%s-stage5-12345" % name
    email = "%s@larkspur.example" % name
    c, _, b = curl(["-X", "POST", B + "/auth/register", "-H", "Content-Type: application/json",
                    "-d", json.dumps({"email": email, "password": pw})])
    print(name, "register", c)
    c, _, tok = curl(["-X", "POST", B + "/auth/login", "-d", "username=%s&password=%s" % (email, pw)])
    tok = tok["access_token"]
    c, _, me = curl(["-H", "Authorization: Bearer " + tok, B + "/users/me"])
    c, _, k = curl(["-X", "POST", B + "/auth/api-keys", "-H", "Authorization: Bearer " + tok,
                    "-H", "Content-Type: application/json", "-d", json.dumps({"name": "stage5-" + name})])
    return {"id": me["id"], "email": me["email"], "key": k["key"]}


def users():
    ks = keys()
    st = state()
    # the admin: owns the tenant, the roles and every dataset; never asks a question
    ks[ADMIN] = dict(register(ADMIN), kind="service (tenant owner)")
    save(ks, KEYS)
    c, _, b = jpost(ADMIN, "/permissions/tenants?tenant_name=larkspur")
    print("tenant", c, b)
    st["tenant"] = b["tenant_id"]
    st["roles"] = {}
    for t in TEAMS:
        c, _, b = jpost(ADMIN, "/permissions/roles?role_name=" + t)
        print("role", t, c, b)
        st["roles"][t] = b["role_id"]
    save(st, STATE)
    # people, and one service user per team that owns agents (it creates them; never asks)
    team_owners = sorted(set(d["owner"].split(":", 1)[1] for d in ORG["agents"].values() if d["owner"].startswith("team:")))
    for p in sorted(ORG["people"]):
        ks[p] = dict(register(p), kind="human")
    for t in team_owners:
        ks["team-" + t] = dict(register("team-" + t), kind="service (stands for team %s as agent owner)" % t)
    save(ks, KEYS)
    for u in sorted(ORG["people"]) + ["team-" + t for t in team_owners]:
        c, _, b = jpost(ADMIN, "/permissions/users/%s/tenants?tenant_id=%s" % (ks[u]["id"], st["tenant"]))
        c2, _, b2 = jpost(u, "/permissions/tenants/select", {"tenant_id": st["tenant"]})
        print("tenant add/select", u, c, c2, b2 if c2 != 200 else "")
    # agents: each created as an agent child user of its owner (a person, or the team's service user)
    for a, d in sorted(ORG["agents"].items()):
        okind, oname = d["owner"].split(":", 1)
        parent = oname if okind == "person" else "team-" + oname
        c, _, b = jpost(parent, "/agents/create?name=" + a)
        print("agent", a, "by", parent, c, {k: v for k, v in b.items() if "key" not in k.lower()} if isinstance(b, dict) else b)
        ks[a] = {"id": b.get("agent_id") or b.get("agentId"), "email": b.get("agent_email") or b.get("agentEmail"),
                 "key": b.get("agent_api_key") or b.get("agentApiKey"), "kind": "ai (agent child user of %s)" % parent,
                 "parent": parent}
        save(ks, KEYS)
        c, _, b = jpost(ADMIN, "/permissions/users/%s/tenants?tenant_id=%s" % (ks[a]["id"], st["tenant"]))
        c2, _, b2 = jpost(a, "/permissions/tenants/select", {"tenant_id": st["tenant"]})
        print("tenant add/select", a, c, c2, b2 if c2 != 200 else "")
    # team roles: every person and agent that names the team
    for t in TEAMS:
        for m in reach.team_members(ORG, t):
            c, _, b = jpost(ADMIN, "/permissions/users/%s/roles?role_id=%s" % (ks[m]["id"], st["roles"][t]))
            print("role", t, "+", m, c, b if c != 200 else "")
    for u in ks:
        c, _, me = curl(auth(u) + [B + "/users/me"])
        log("users.jsonl", {"user": u, "http": c, "me": me})


def datasets():
    st = state()
    st["datasets"] = {}
    for v in vaults() + ["code"]:
        c, _, b = jpost(ADMIN, "/datasets", {"name": ds_name(v)})
        print("dataset", v, c, b.get("id") if isinstance(b, dict) else b)
        st["datasets"][v] = b["id"]
    save(st, STATE)


def grant(principal, vault, perm, why):
    st = state()
    c, _, b = jpost(ADMIN, "/permissions/datasets/%s?permission_name=%s" % (principal, perm), [st["datasets"][vault]])
    log("grants.jsonl", {"principal": why, "vault": vault, "perm": perm, "http": c, "body": b})
    if c != 200:
        print("GRANT FAILED", why, vault, perm, c, b)


def grants():
    st, ks = state(), keys()
    # org and code: the tenant (every person and agent of the organisation)
    for p in ("read", "write"):
        grant(st["tenant"], "org", p, "tenant larkspur")
    grant(st["tenant"], "code", "read", "tenant larkspur")
    # team/<t>: the team's role
    for t in TEAMS:
        for p in ("read", "write"):
            grant(st["roles"][t], "team/" + t, p, "role " + t)
    # person/<p>: p only
    for p in sorted(ORG["people"]):
        for perm in ("read", "write"):
            grant(ks[p]["id"], "person/" + p, perm, p)
    # agent/<a>: the agent (read, write); its owners (read). A person owner reaches it through
    # Cognee's own rule (a user reaches what the agents it created reach), so only team-owned
    # agents need direct grants, to each person of the owning team (a role grant would also
    # reach the team's other agents, which the contract does not allow).
    for a, d in sorted(ORG["agents"].items()):
        for perm in ("read", "write"):
            grant(ks[a]["id"], "agent/" + a, perm, a)
        okind, oname = d["owner"].split(":", 1)
        if okind == "team":
            for m in reach.team_members(ORG, oname):
                if m in ORG["people"]:
                    grant(ks[m]["id"], "agent/" + a, "read", m + " (person in owning team %s)" % oname)
    # delegated writes: the actor (last of the chain) writes with its own key, so it needs a
    # standing write grant on each vault it writes to on someone's behalf. Write only, no read.
    extra = set()
    for e in MODEL["events"]:
        actor = e["chain"][-1]
        if not reach.can_write(ORG, [actor], e["vault"]):
            extra.add((actor, e["vault"]))
    for actor, v in sorted(extra):
        grant(ks[actor]["id"], v, "write", actor + " (delegated writes only)")
    print("write-only grants for delegated writes:", sorted(extra))
    st["delegated_write_grants"] = sorted(extra)
    save(st, STATE)


def verify():
    ks = keys()
    ok = True
    for u in sorted(ORG["people"]) + sorted(ORG["agents"]):
        c, _, b = curl(auth(u) + [B + "/datasets"])
        got = sorted(d["name"] for d in b) if c == 200 else b
        want = sorted([ds_name(v) for v in reach.reach(ORG, [u])] + ["code"])
        same = got == want
        ok &= same
        print("%-16s %s %s" % (u, "OK " if same else "DIFF", got if not same else ""), "" if same else "want %s" % want)
        log("visible-datasets.jsonl", {"user": u, "visible": got, "reach": want, "same": same})
    print("all equal to reach():", ok)


def code():
    st = state()
    for r in REPOS:
        t = time.time()
        c, secs, b = curl(auth(ADMIN) + ["-X", "POST", B + "/remember", "--form-string", "raw_data=/work/" + r,
                                         "--form-string", "content_type=code", "--form-string", "datasetId=" + st["datasets"]["code"]])
        row = {"repo": r, "http": c, "seconds": round(time.time() - t, 1),
               "status": b.get("status") if isinstance(b, dict) else str(b)[:300]}
        print(json.dumps(row), flush=True)
        log("code-ingest.jsonl", dict(row, full=b))


def doc(e, by_id):
    """The text of one write: what the baseline's note file and commit carry."""
    lines = ["# %s" % e["title"], "",
             "Note: %s/%s" % (e["vault"], e["note"]),
             "Date: %s" % e["date"],
             "Writer: %s" % e["chain"][-1],
             "Chain: %s" % " > ".join(ident(MODEL, x) for x in e["chain"]), ""]
    if e.get("supersedes"):
        old = by_id[e["supersedes"]]
        lines += ["This entry replaces the earlier entry of %s in this note, which read: \"%s\"" % (old["date"], old["text"]), ""]
    lines.append("- [%s] %s" % (e["category"], e["text"]))
    return "\n".join(lines) + "\n"


def roster():
    st = state()
    text = roster_toml(MODEL)
    c, _, b = curl(auth(ADMIN) + ["-X", "POST", B + "/add", "--form-string", "raw_data=" + text,
                                   "--form-string", "datasetId=" + st["datasets"]["org"]])
    print("roster", c, "" if c == 200 else str(b)[:300])
    log("roster.jsonl", {"http": c, "body": b if c != 200 else None})


def writes():
    st = state()
    by_id = dict((e["id"], e) for e in MODEL["events"])
    done = set()
    path = os.path.join(D, "out", "writes.jsonl")
    if os.path.exists(path):
        done = set(json.loads(l)["id"] for l in open(path) if json.loads(l)["http"] == 200)
    t0 = time.time()
    for e in MODEL["events"]:
        if e["id"] in done:
            continue
        actor = e["chain"][-1]
        meta = [{"effective_date": e["date"], "chain": " > ".join(e["chain"])}]
        args = auth(actor) + ["-X", "POST", B + "/add", "--form-string", "raw_data=" + doc(e, by_id),
                              "--form-string", "datasetId=" + st["datasets"][e["vault"]],
                              "--form-string", "external_metadata=" + json.dumps(meta)]
        t = time.time()
        c, _, b = curl(args)
        print(e["id"], actor, e["vault"], c, round(time.time() - t, 1), "" if c == 200 else str(b)[:300], flush=True)
        log("writes.jsonl", {"id": e["id"], "actor": actor, "chain": e["chain"], "vault": e["vault"], "http": c,
                             "seconds": round(time.time() - t, 2), "body": b if c != 200 else None})
    print("writes took %.0f s" % (time.time() - t0))


def cognify():
    st = state()
    order = [v for v in vaults()]
    only = sys.argv[2:] or order
    for v in only:
        t = time.time()
        c, _, b = jpost(ADMIN, "/cognify", {"dataset_ids": [st["datasets"][v]]})
        t1 = time.time() - t
        log("cognify.jsonl", {"vault": v, "http": c, "seconds": round(t1, 1), "body": b})
        print("cognify", v, c, round(t1, 1), "" if c == 200 else str(b)[:300], flush=True)
        t = time.time()
        c, _, b = jpost(ADMIN, "/improve", {"dataset_id": st["datasets"][v]})
        t2 = time.time() - t
        stages = [(s.get("name") or s.get("stage"), s.get("status"), s.get("reason")) for s in (b.get("stages") or [])] if isinstance(b, dict) else None
        log("improve.jsonl", {"vault": v, "http": c, "seconds": round(t2, 1), "body": b})
        print("improve", v, c, round(t2, 1), stages if c == 200 else str(b)[:300], flush=True)


{"users": users, "datasets": datasets, "grants": grants, "verify": verify, "code": code,
 "roster": roster, "writes": writes, "cognify": cognify}[sys.argv[1]]()
