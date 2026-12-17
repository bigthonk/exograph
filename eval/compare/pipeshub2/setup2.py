#!/usr/bin/env python3 -I
"""Set 2 setup: the generated organisation of org.json mapped onto PipesHub.

    python3 -I setup2.py

- org "Larkspur", an admin (not part of the organisation, asks nothing);
- people (12) and "alice" (the set-1 identity that asks the code questions; not in org.json,
  in no team, no vault) -> member users, each with a personal access token (all scopes on offer);
- agents (6) -> service accounts (slug = agent name); owner and kind can only go in the
  free-text description ("AI agent (kind ai). Owner: person:amara"); service token each;
- teams (4) -> PipesHub teams, people and agents as members;
- vaults -> collections named by vault id:
    org            admin-owned, shared to each of the 18 identities as WRITER
    team/<t>       admin-owned, shared to team <t> (teams carry no role: access or not)
    person/<p>     created by p with p's own token (p is OWNER, nobody else has access)
    agent/<a>      created by a with its own token (a is OWNER), shared to its owner:
                   a person as READER, a team as a team share (teams carry no role)
Idempotent: what exists in state.json is skipped. Secrets in secrets/ (mode 600).
"""
import json, os, secrets as rnd, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ph import req, login, secret, SECRETS

ADMIN = "admin@larkspur.example"
EMAIL = "%s@acme-demo.example"  # starting passwords are allowed only for this demo domain
model = json.load(open(os.path.join(HERE, "org.json")))
ORG = model["org"]
PEOPLE = dict((p, d["name"]) for p, d in ORG["people"].items())
PEOPLE["alice"] = "Alice"  # set-1 identity of the code questions; not in the organisation
AGENTS = ORG["agents"]
TEAMS = sorted(set(t for d in list(ORG["people"].values()) + list(AGENTS.values()) for t in d["teams"]))

STATE = os.path.join(HERE, "state.json")
state = json.load(open(STATE)) if os.path.exists(STATE) else {}
def save():
    json.dump(state, open(STATE, "w"), indent=1, sort_keys=True)

log = open(os.path.join(HERE, "logs", "setup2.log"), "a")
def note(*a):
    s = " ".join(str(x) for x in a)
    print(s[:600], flush=True); log.write(s + "\n"); log.flush()

def pw():
    return "Aa1!" + rnd.token_urlsafe(14)

def must(code, body, what):
    if code >= 300:
        raise SystemExit("%s: %s %s" % (what, code, str(body)[:600]))
    return body

def find_token(obj):
    if isinstance(obj, str):
        return obj if obj.startswith(("phpat_", "phsvc_", "ey")) or len(obj) > 40 and " " not in obj else None
    if isinstance(obj, dict):
        for k in ("token", "accessToken", "access_token", "plaintext", "value", "data"):
            if k in obj:
                t = find_token(obj[k])
                if t: return t
    return None

# org and admin
if not os.path.exists(os.path.join(SECRETS, "admin.pw")):
    secret("admin.pw", pw())
    code, body = req("POST", "/api/v1/org", {"accountType": "business", "registeredName": "Larkspur",
                     "shortName": "larkspur", "contactEmail": ADMIN, "adminFullName": "Eval Admin",
                     "password": secret("admin.pw"), "sendEmail": False})
    note("create org", code, json.dumps(body)[:300])
admin = secret("admin.jwt", login(ADMIN, secret("admin.pw")))
req("PUT", "/api/v1/org/onboarding-status", {"status": "skipped"}, admin)

# people
state.setdefault("ids", {})
code, users = req("GET", "/api/v1/users?page=1&limit=100", token=admin)
by_email = dict((u.get("email"), u) for u in (users.get("users", []) if isinstance(users, dict) else users))
for p, name in sorted(PEOPLE.items()):
    if EMAIL % p not in by_email:
        secret(p + ".pw", pw())
        code, body = req("POST", "/api/v1/users/", {"fullName": name, "email": EMAIL % p, "role": "member",
                                                     "password": secret(p + ".pw")}, admin)
        note("create user", p, code, json.dumps(body)[:200])
code, users = req("GET", "/api/v1/users?page=1&limit=100", token=admin)
by_email = dict((u.get("email"), u) for u in users["users"])
for p in PEOPLE:
    state["ids"][p] = by_email[EMAIL % p]["id"]
state["org_id"] = users["users"][0]["orgId"]
save()

# agents
code, sa = req("GET", "/api/v1/service-accounts", token=admin)
have = dict((a["slug"], a) for a in sa.get("serviceAccounts", []))
for a, d in sorted(AGENTS.items()):
    if a not in have:
        desc = "AI agent (kind %s). Owner: %s" % (d["kind"], d["owner"])
        code, body = req("POST", "/api/v1/service-accounts", {"slug": a, "fullName": a, "description": desc}, admin)
        note("create service account", a, code, json.dumps(body)[:300])
        have[a] = must(code, body, "service account " + a)
    state["ids"][a] = have[a]["id"]
save()

code, pc = req("GET", "/api/v1/personal-access-tokens/scopes", token=admin)
ALL = [x["name"] for x in pc["scopes"]]
note("token scopes on offer", ALL)

# tokens: people (session JWT for local-repos, PAT for MCP), agents (service token)
for p in sorted(PEOPLE):
    jwt = secret(p + ".jwt", login(EMAIL % p, secret(p + ".pw")))
    if not os.path.exists(os.path.join(SECRETS, p + ".pat")):
        code, body = req("POST", "/api/v1/personal-access-tokens", {"name": "eval-" + p, "scopes": ALL, "expiryDays": 30}, jwt)
        tok = find_token(body)
        if not tok:
            raise SystemExit("PAT for %s: %s %s" % (p, code, str(body)[:300]))
        secret(p + ".pat", tok)
        note("pat", p, code)
for a in sorted(AGENTS):
    if not os.path.exists(os.path.join(SECRETS, a + ".token")):
        code, body = req("POST", "/api/v1/service-tokens", {"serviceAccountId": state["ids"][a], "name": "eval-" + a,
                                                           "scopes": [x for x in ALL if x != "agent:execute"], "expiryDays": 30}, admin)
        tok = find_token(body)
        if not tok:
            raise SystemExit("service token for %s: %s %s" % (a, code, str(body)[:300]))
        secret(a + ".token", tok)
        note("service token", a, code)

# teams
state.setdefault("teams", {})
for t in TEAMS:
    if t in state["teams"]:
        continue
    members = sorted([p for p, d in ORG["people"].items() if t in d["teams"]] + [a for a, d in AGENTS.items() if t in d["teams"]])
    code, body = req("POST", "/api/v1/teams", {"name": t, "description": "the %s team" % t,
        "userRoles": [{"userId": state["ids"][m], "role": "WRITER"} for m in members]}, admin)
    must(code, body, "team " + t)
    state["teams"][t] = body["data"]["id"]; save()
    note("team", t, members, state["teams"][t])

def token_of(who):
    return secret(who + (".token" if who in AGENTS else ".pat"))

def create_kb(name, tok):
    code, body = req("POST", "/api/v1/knowledgeBase/", {"kbName": name}, tok)
    must(code, body, "collection " + name)
    return body.get("id") or body.get("_key") or (body.get("data") or {}).get("id")

def share(kb, tok, users=None, teams=None, role=None):
    b = {}
    if users: b["userIds"] = [state["ids"][u] for u in users]; b["role"] = role
    if teams:
        b["teamIds"] = [state["teams"][t] for t in teams]
        if role: b["role"] = role
    code, body = req("POST", "/api/v1/knowledgeBase/%s/permissions" % kb, b, tok)
    note("share", kb, users, teams, role, code, json.dumps(body)[:300])
    return must(code, body, "share %s" % kb)

# collections
state.setdefault("kb", {}); state.setdefault("kb_owner", {})
everyone = sorted(ORG["people"]) + sorted(AGENTS)
if "org" not in state["kb"]:
    kb = create_kb("org", admin); state["kb"]["org"] = kb; state["kb_owner"]["org"] = "admin"; save()
    share(kb, admin, users=everyone, role="WRITER")
for t in TEAMS:
    v = "team/" + t
    if v not in state["kb"]:
        kb = create_kb(v, admin); state["kb"][v] = kb; state["kb_owner"][v] = "admin"; save()
        # a team share without a role is stored as READER; WRITER lets members upload.
        # (The first run shared without a role and then removed and re-added the team share
        # with WRITER; see logs/setup2.log.)
        share(kb, admin, teams=[t], role="WRITER")
for p in sorted(ORG["people"]):
    v = "person/" + p
    if v not in state["kb"]:
        kb = create_kb(v, token_of(p)); state["kb"][v] = kb; state["kb_owner"][v] = p; save()
        note("collection", v, kb, "owner", p)
for a, d in sorted(AGENTS.items()):
    v = "agent/" + a
    if v not in state["kb"]:
        try:
            kb = create_kb(v, token_of(a)); owner = a
        except SystemExit as e:
            note("agent could not create its collection:", e, "-> admin creates it and shares WRITER to the agent")
            kb = create_kb(v, admin); owner = "admin"
            share(kb, admin, users=[a], role="WRITER")
        state["kb"][v] = kb; state["kb_owner"][v] = owner; save()
        tok = admin if owner == "admin" else token_of(a)
        okind, oname = d["owner"].split(":", 1)
        if okind == "person":
            share(kb, tok, users=[oname], role="READER")
        else:
            share(kb, tok, teams=[oname])
# The admin becomes a co-OWNER of every person and agent collection, so it can grant and
# remove the temporary write permissions of seed2_pipeshub.py (removal needs kb:delete,
# which no token on offer carries). The admin asks no question. (Done by hand on the first
# run, after the first revoke failed; logged in logs/setup2.log.)
state["ids"]["admin"] = [u["id"] for u in users["users"] if u["email"] == ADMIN][0]
for v, o in sorted(state["kb_owner"].items()):
    if o != "admin" and not state.get("admin_coowner", {}).get(v):
        share(state["kb"][v], token_of(o), users=["admin"], role="OWNER")
        state.setdefault("admin_coowner", {})[v] = True
save()
note("state", json.dumps(state))
