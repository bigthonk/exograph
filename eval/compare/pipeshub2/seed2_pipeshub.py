#!/usr/bin/env python3 -I
"""Writes the 529 events of org.json into PipesHub, in event order, each as its writer.

    python3 -I seed2_pipeshub.py [--limit N]

- Uploader: the last identity of the chain (the one making the call), with its own token
  (people: personal access token; agents: service token). Stage 5: through the REST upload
  (POST /api/v1/knowledgeBase/<kb>/upload, multipart) instead of the MCP pipeshub_upload tool,
  because only REST takes `files_metadata` with the file's last-modified time, which is set
  to the event's date (noon UTC + event number in seconds). PipesHub shows it as the record's
  "created" date in search and as "File Last Modified" in record content. The rest of the chain is lost:
  PipesHub has no acting-for.
- Target: the collection named by the event's vault (setup2.py).
- Document: one small Markdown document per event,
      name  "<note file stem>-<6 hex of sha1(event id)>.md"   (no order, no date in the name)
      text  "# <note title>\n\n- [<category>] <text>\n"         (as the baseline's note line)
  Stage 5 (2026-12-06): the text now starts with header lines carrying what the baseline
  keeps in git: "Date: <event date>", "Chain: person:x > agent:y" (the commit trailer), and,
  for a replacing write, "Supersedes: <replaced document name> (<its date>)" (the pointer
  Exograph v2 writes). PipesHub still records the uploader and its own upload time (today).
- Uploads are strictly sequential, about a second apart, so PipesHub's timestamps keep the
  order of the year (but not its dates).
- A writer the mapping does not let write into the vault (an agent writing into its
  owner's private collection, or into a team it is not in, acting for someone) gets a
  WRITER grant from the collection's owner just for that upload, removed right after: the
  closest PipesHub has to a delegated write. 21 events.
- `supersedes`: a "Supersedes:" header line naming the replaced document. Both documents stay.
- `read` (read-set): not expressed; PipesHub has nowhere to record it.
Results: logs/seed2.jsonl, one line per event. Rerunning skips events already uploaded.
"""
import calendar, hashlib, json, os, sys, time, urllib.error, urllib.request, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ph import BASE, Mcp, req, secret

model = json.load(open(os.path.join(HERE, "org.json")))
ORG = model["org"]
state = json.load(open(os.path.join(HERE, "state.json")))
OUT = os.path.join(HERE, "logs", "seed2.jsonl")
limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None

done = set()
if os.path.exists(OUT):
    for l in open(OUT):
        d = json.loads(l)
        if not d.get("error"):
            done.add(d["id"])

def token(who):
    if who == "admin":
        return secret("admin.jwt")
    return secret(who + (".token" if who in ORG["agents"] else ".pat"))

def writable(who):
    d = ORG["people"].get(who) or ORG["agents"][who]
    v = {"org"} | {"team/" + t for t in d["teams"]}
    v.add(("person/" if who in ORG["people"] else "agent/") + who)
    return v

clients = {}
def mcp(who):
    if who not in clients:
        clients[who] = Mcp(token(who))
    return clients[who]

byid = dict((e["id"], e) for e in model["events"])
names = {}
def kind(x):
    return ("agent:" if x in ORG["agents"] else "person:") + x

def stamp(e):
    """The event's date as the file's last-modified time (ms): noon UTC plus the event's
    position in the year in seconds, so events of one day keep their order."""
    i = int(e["id"][1:])
    return (calendar.timegm(time.strptime(e["date"], "%Y-%m-%d")) + 12 * 3600 + i) * 1000

def upload(who, kb, name, body, last_modified):
    """REST upload (multipart, field `files`) with files_metadata, as PipesHub's own web
    uploader sends a file's last-modified time; PipesHub stores it as the record's
    sourceCreatedAtTimestamp / sourceLastModifiedTimestamp."""
    bnd = "----stage5" + uuid.uuid4().hex
    meta = json.dumps([{"file_path": name, "last_modified": last_modified}])
    parts = [("--%s\r\nContent-Disposition: form-data; name=\"files_metadata\"\r\n\r\n%s\r\n" % (bnd, meta)).encode(),
             ("--%s\r\nContent-Disposition: form-data; name=\"files\"; filename=\"%s\"\r\nContent-Type: text/markdown\r\n\r\n" % (bnd, name)).encode()
             + body.encode() + b"\r\n", ("--%s--\r\n" % bnd).encode()]
    data = b"".join(parts)
    r = urllib.request.Request(BASE + "/api/v1/knowledgeBase/%s/upload" % kb, data=data, method="POST",
        headers={"Authorization": "Bearer " + token(who), "Content-Type": "multipart/form-data; boundary=" + bnd})
    try:
        resp = urllib.request.urlopen(r, timeout=300); code, text = resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as x:
        code, text = x.code, x.read().decode(errors="replace")
    bad = code >= 300 or "\"succeeded\":1," not in text.replace(" ", "")
    return bad, "%d %s" % (code, text)

out = open(OUT, "a")
n = 0
for e in model["events"]:
    if e["id"] in done:
        names[e["id"]] = "%s-%s.md" % (os.path.splitext(os.path.basename(e["note"]))[0], hashlib.sha1(e["id"].encode()).hexdigest()[:6])
        continue
    if limit is not None and n >= limit:
        break
    n += 1
    who = e["chain"][-1]
    kb = state["kb"][e["vault"]]
    stem = os.path.splitext(os.path.basename(e["note"]))[0]
    name = "%s-%s.md" % (stem, hashlib.sha1(e["id"].encode()).hexdigest()[:6])
    names[e["id"]] = name
    # Stage 5: the metadata the baseline keeps in git (commit date, Chain trailer) and the
    # supersedes pointer Exograph v2 writes, as plain header lines in the document itself,
    # since PipesHub stores only its own upload time and the uploader.
    head = ["Date: " + e["date"], "Chain: " + " > ".join(kind(x) for x in e["chain"])]
    if e.get("supersedes"):
        old = byid[e["supersedes"]]
        head.append("Supersedes: %s (%s)" % (names[old["id"]], old["date"]))
    body = "# %s\n\n%s\n\n- [%s] %s\n" % (e["title"], "\n".join(head), e["category"], e["text"])
    grant = e["vault"] not in writable(who)
    owner = state["kb_owner"][e["vault"]]
    if grant:
        c, b = req("POST", "/api/v1/knowledgeBase/%s/permissions" % kb, {"userIds": [state["ids"][who]], "role": "WRITER"}, token("admin"))
        if c >= 300:
            raise SystemExit("grant %s on %s by %s: %s %s" % (who, e["vault"], owner, c, str(b)[:300]))
    try:
        err, text = upload(who, kb, name, body, stamp(e))
    finally:
        if grant:
            c, b = req("DELETE", "/api/v1/knowledgeBase/%s/permissions" % kb, {"userIds": [state["ids"][who]]}, token("admin"))
            if c >= 300:
                raise SystemExit("revoke %s on %s by %s: %s %s" % (who, e["vault"], owner, c, str(b)[:300]))
    rec = {"id": e["id"], "chain": e["chain"], "by": who, "vault": e["vault"], "kb": kb, "name": name,
           "temporary_grant": (owner if grant else None), "supersedes": e.get("supersedes"),
           "read": len(e.get("read", [])), "error": err, "result": text[:400],
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    out.write(json.dumps(rec) + "\n"); out.flush()
    print(e["id"], " > ".join(e["chain"]), e["vault"], name, "GRANT" if grant else "", "ERROR" if err else "ok",
          "" if not err else text[:200].replace("\n", " "), flush=True)
    if err:
        raise SystemExit("upload failed for %s" % e["id"])
    time.sleep(1)
