"""Event records for the viz: one JSON object per line, one file per session.

tap.py and server.py both write them; server.py reads them. The format is in
demo/viz/README.md. Events hold locations, never line text.
Python standard library only, 3.9 or later.
"""
import datetime
import json
import os

VERSION = 1
MAX_TOUCHED = 300
MAX_ARG_TEXT = 200
MAX_ARGS_BYTES = 2048


def now_iso():
    t = datetime.datetime.now(datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


def chain_from_argv(argv):
    """The chain as status.chain gives it: the --for values in order (each may hold
    'a > b'), then --as. --agent <name> is taken as agent:<name>."""
    fors, who = [], None
    for k, v in zip(argv, argv[1:]):
        if k == "--for":
            fors += [p.strip() for p in v.split(">") if p.strip()]
        elif k == "--as":
            who = v
        elif k == "--agent":
            who = "agent:" + v
    return fors + ([who] if who else [])


def cap_args(args, tool=None):
    """Strings cut to 200 characters; the whole object at most 2 KB. A note_append's
    line text (observations[].text, .unsourced) is replaced by its length: the event
    file is not a second copy of what was written, and a lens that may not read the
    vault must not learn it from the stream."""
    if tool == "note_append" and isinstance(args, dict) and isinstance(args.get("observations"), list):
        args = dict(args)
        obs = []
        for o in args["observations"][:50]:
            if isinstance(o, dict):
                o = dict(o)
                for k in ("text", "unsourced"):
                    if isinstance(o.get(k), str):
                        o[k] = {"chars": len(o[k])}
            obs.append(o)
        args["observations"] = obs

    def cut(x):
        if isinstance(x, str):
            return x[:MAX_ARG_TEXT]
        if isinstance(x, list):
            return [cut(v) for v in x[:50]]
        if isinstance(x, dict):
            return {str(k)[:MAX_ARG_TEXT]: cut(v) for k, v in list(x.items())[:50]}
        return x
    out = cut(args if isinstance(args, dict) else {})
    if len(json.dumps(out, separators=(",", ":"))) > MAX_ARGS_BYTES:
        return {"_truncated": True}
    return out


def walk_touched(body, tool):
    """A generic walk of structuredContent: every location it names, deduplicated.
    Returns (touched[:300], true count)."""
    seen, out = set(), []
    rank = [0]

    def add(entry):
        key = tuple(sorted((k, v) for k, v in entry.items() if k != "rank"))
        if key in seen:
            return
        seen.add(key)
        out.append(entry)

    def loc(o, r=None):
        if not isinstance(o, dict):
            return
        e = None
        if isinstance(o.get("vault"), str) and isinstance(o.get("note"), str):
            e = {"k": "line" if o.get("line_id") else "note", "vault": o["vault"], "note": o["note"]}
            if o.get("line_id"):
                e["line_id"] = o["line_id"]
        elif isinstance(o.get("vault"), str) and isinstance(o.get("path"), str) and "repo" not in o:
            e = {"k": "note", "vault": o["vault"], "note": o["path"]}       # served.notes[]
        elif isinstance(o.get("repo"), str) and isinstance(o.get("path"), str):
            e = {"k": "code", "repo": o["repo"], "path": o["path"]}
            for k in ("symbol", "commit"):
                if isinstance(o.get(k), str):
                    e[k] = o[k]
        elif isinstance(o.get("repo"), str) and isinstance(o.get("commit"), str):
            e = {"k": "commit", "repo": o["repo"], "commit": o["commit"]}
        if e is not None:
            if r is not None:
                e["rank"] = r
            add(e)

    def walk(o, r=None):
        if isinstance(o, dict):
            loc(o, r)
            for k, v in o.items():
                walk(v, r)
        elif isinstance(o, list):
            for v in o:
                walk(v, r)

    if tool == "search" and isinstance(body, dict) and isinstance(body.get("hits"), list):
        for i, h in enumerate(body["hits"]):     # the hits themselves first, with their rank
            if isinstance(h, dict):
                loc(h.get("loc"), i)
        walk(body)
    else:
        walk(body)
    return out[:MAX_TOUCHED], len(out)


def call_event(tool, args, result, ms):
    """The fields of a `call` event from one tools/call request and its result."""
    result = result if isinstance(result, dict) else {}
    body = result.get("structuredContent")
    if body is None:
        try:
            body = json.loads(result["content"][0]["text"])
        except Exception:
            body = {}
    is_error = bool(result.get("isError")) or (isinstance(body, dict) and isinstance(body.get("error"), dict))
    touched, n = ([], 0) if is_error else walk_touched(body, tool)
    ev = {"type": "call", "tool": tool, "args": cap_args(args, tool), "ms": round(ms, 1), "ok": not is_error,
          "error": ((body.get("error") or {}).get("code") if is_error and isinstance(body, dict) else None),
          "touched": touched, "n_touched": n, "write": None}
    if tool == "note_append" and not is_error and isinstance(body, dict):
        ev["write"] = {"write_id": body.get("write_id"), "vault": body.get("vault"), "note": body.get("note"),
                       "line_ids": [w.get("line_id") for w in body.get("written") or [] if isinstance(w, dict)]}
    return ev


class Writer:
    """Appends events to <dir>/<session>.jsonl. One writer per file, so no locking.
    The directory is 0700 and the file 0600. Never raises."""

    def __init__(self, directory, session, chain, source):
        self.session, self.chain, self.source, self.seq = session, list(chain), source, 0
        self.f = None
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass
            path = os.path.join(directory, session + ".jsonl")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            self.f = os.fdopen(fd, "a", buffering=1)
        except Exception:
            self.f = None

    def emit(self, ev):
        self.seq += 1
        rec = {"v": VERSION, "session": self.session, "seq": self.seq, "t": now_iso(), "source": self.source,
               "chain": self.chain}
        rec.update(ev)
        if self.f is None:
            return rec
        try:
            self.f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        except Exception:
            pass
        return rec

    def close(self):
        try:
            if self.f:
                self.f.close()
        except Exception:
            pass
