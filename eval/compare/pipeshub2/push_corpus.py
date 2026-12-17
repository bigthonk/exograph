#!/usr/bin/env python3 -I
"""Push the eight corpus repositories to PipesHub's local-repos API, as one user.

    EXO_CORPUS=<corpus dir> python3 -I push_corpus.py <who> [repo ...]

What `pipeshub index` does: register, manifest, upload in batches, commit. The tracked files
of the current checkout (git ls-files) are sent; files over the server's per-file limit and
files that are not UTF-8 text are not sent and are listed in logs/push-<repo>.json.
Needs the code:write scope, which no personal access token on offer carries, so the user's
session JWT is used (secrets/<who>.jwt).
"""
import hashlib, json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ph import req, secret

CORPUS = os.environ["EXO_CORPUS"]  # the set-2 corpus folder, as seed2.py takes it
REPOS = ["memchr", "aho-corasick", "click", "pflag", "cobra", "ky", "gson", "cJSON"]
who = sys.argv[1]
repos = sys.argv[2:] or REPOS
tok = secret(who + ".jwt")
state_path = os.path.join(HERE, "state.json")

def call(method, path, body=None):
    code, out = req(method, "/api/v1/local-repos/" + path, body, tok, timeout=600)
    if code >= 300:
        raise RuntimeError("%s %s -> %s %s" % (method, path, code, str(out)[:500]))
    return out

for name in repos:
    root = os.path.join(CORPUS, name)
    key = "%s-%s" % (name.lower(), who)
    paths = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, check=True).stdout.decode().split("\0")
    reg = call("PUT", key, {"name": name})
    lim = reg["limits"]
    files, skipped = [], []
    for p in filter(None, paths):
        full = os.path.join(root, p)
        if os.path.islink(full) or not os.path.isfile(full):
            skipped.append([p, "not a regular file"]); continue
        data = open(full, "rb").read()
        if len(data) > lim["maxFileBytes"]:
            skipped.append([p, "over %d bytes (%d)" % (lim["maxFileBytes"], len(data))]); continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append([p, "not UTF-8 text"]); continue
        files.append({"path": p, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "content": text})
    man = call("POST", key + "/manifest", {"files": [{k: f[k] for k in ("path", "sha256", "size")} for f in files], "complete": True})
    want = set(man.get("upload", []))
    rejected = list(man.get("rejected", []))
    batch, size, stored = [], 0, 0
    todo = [f for f in files if f["path"] in want]
    for i, f in enumerate(todo + [None]):
        b = len(f["content"].encode()) if f else 0
        if f is None or len(batch) >= lim["maxBatchFiles"] or size + b > lim["maxBatchBytes"]:
            if batch:
                out = call("PUT", key + "/files", {"files": [{k: x[k] for k in ("path", "sha256", "content")} for x in batch]})
                stored += len(out.get("stored", [])); rejected += out.get("rejected", [])
            batch, size = [], 0
        if f:
            batch.append(f); size += b
    com = call("POST", key + "/commit", {"excluded": {}})
    rec = {"repo": name, "key": key, "tracked": len([p for p in paths if p]), "sent": stored,
           "skipped": skipped, "rejected": rejected, "commit": com, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    json.dump(rec, open(os.path.join(HERE, "logs", "push-%s.json" % name), "w"), indent=1)
    st = json.load(open(state_path)); st.setdefault("repos", {})[name] = key; json.dump(st, open(state_path, "w"), indent=1)
    print(name, "tracked", rec["tracked"], "sent", stored, "skipped", len(skipped), "rejected", len(rejected), "state", com.get("state"), flush=True)
