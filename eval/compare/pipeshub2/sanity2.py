#!/usr/bin/env python3 -I
"""Checks the mapping as each identity sees it: the collections it can see (pipeshub_sources),
whoami, and the indexing status of every collection. Output: logs/sanity2.txt."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ph import Mcp, secret

model = json.load(open(os.path.join(HERE, "org.json")))
ORG = model["org"]
state = json.load(open(os.path.join(HERE, "state.json")))
names = dict((v, k) for k, v in state["kb"].items())
out = open(os.path.join(HERE, "logs", "sanity2.txt"), "w")
def say(*a):
    s = " ".join(str(x) for x in a); print(s); out.write(s + "\n")

ids = ["alice"] + sorted(ORG["people"]) + sorted(ORG["agents"])
for who in ids:
    m = Mcp(secret(who + (".token" if who in ORG["agents"] else ".pat")))
    err, text = m.call("pipeshub_sources", {})
    try:
        src = json.loads(text)["sources"]
        seen = sorted(s["name"] for s in src if s.get("kind") == "knowledgeBase")
        other = sorted("%s:%s" % (s.get("kind"), s.get("name")) for s in src if s.get("kind") != "knowledgeBase")
    except Exception:
        seen, other = text[:300], []
    say("%-16s collections=%s other=%d" % (who, seen, len(other)))
m = Mcp(secret("ledger-bot.token"))
say("whoami ledger-bot:", m.call("pipeshub_directory", {"action": "whoami"})[1][:400])
say("list_users as ledger-bot:", m.call("pipeshub_directory", {"action": "list_users", "search": "bot"})[1][:400])
adm = Mcp(secret("amara.pat"))
for v, kb in sorted(state["kb"].items()):
    who = state["kb_owner"][v]
    mm = Mcp(secret("admin.jwt") if who == "admin" else secret(who + (".token" if who in ORG["agents"] else ".pat")))
    say("index %-24s %s" % (v, mm.call("pipeshub_indexing_status", {"collectionId": kb})[1][:200].replace("\n", " ")))
