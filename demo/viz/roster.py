"""The roster of a schema-2 root, from its exograph.toml. No tool lists people, teams and
agents, so the viz reads them here, and only them.

The parser takes the TOML subset that demo/seed.py and eval/compare/seed2.py write:
[table] and [a.b] headers, [[array]] tables, bare and dotted-free keys, basic strings,
integers, booleans, arrays of strings, and comments. Anything else raises ValueError
with the line number. Python 3.9 has no tomllib.
"""
import re

_KEY = r"[A-Za-z0-9_-]+"
_STR = r'"(?:[^"\\]|\\.)*"'


def _string(tok, n):
    body = tok[1:-1]
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c == "\\":
            nxt = body[i + 1:i + 2]
            m = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
            if nxt not in m:
                raise ValueError("exograph.toml line %d: unsupported escape \\%s" % (n, nxt))
            out.append(m[nxt])
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _strip_comment(line):
    out, q = [], False
    for i, c in enumerate(line):
        if c == '"' and (i == 0 or line[i - 1] != "\\"):
            q = not q
        if c == "#" and not q:
            break
        out.append(c)
    return "".join(out).strip()


def _value(text, n):
    text = text.strip()
    if re.fullmatch(_STR, text):
        return _string(text, n)
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if text in ("true", "false"):
        return text == "true"
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        items = re.findall(_STR + r"|[^,\s][^,]*", inner)
        vals = []
        for it in items:
            it = it.strip()
            if not re.fullmatch(_STR, it):
                raise ValueError("exograph.toml line %d: only arrays of strings are supported" % n)
            vals.append(_string(it, n))
        return vals
    raise ValueError("exograph.toml line %d: unsupported value %r" % (n, text[:40]))


def parse(text):
    doc, cur = {}, None
    cur = doc
    pending = None     # (key, buffer, start line) for a multi-line array
    for n, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if pending:
            pending[1].append(line)
            if line.endswith("]"):
                key, buf, start = pending
                cur[key] = _value(" ".join(buf), start)
                pending = None
            continue
        if not line:
            continue
        m = re.fullmatch(r"\[\[\s*(%s)\s*\]\]" % _KEY, line)
        if m:
            cur = {}
            doc.setdefault(m.group(1), []).append(cur)
            continue
        m = re.fullmatch(r"\[\s*(%s(?:\.%s)*)\s*\]" % (_KEY, _KEY), line)
        if m:
            cur = doc
            for part in m.group(1).split("."):
                nxt = cur.setdefault(part, {})
                if not isinstance(nxt, dict):
                    raise ValueError("exograph.toml line %d: table %s redefines a value" % (n, m.group(1)))
                cur = nxt
            continue
        m = re.fullmatch(r"(%s)\s*=\s*(.+)" % _KEY, line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if key in cur:
                raise ValueError("exograph.toml line %d: duplicate key %s" % (n, key))
            if val.startswith("[") and not val.endswith("]"):
                pending = (key, [val], n)
                continue
            cur[key] = _value(val, n)
            continue
        raise ValueError("exograph.toml line %d: unsupported TOML: %r" % (n, raw.strip()[:60]))
    if pending:
        raise ValueError("exograph.toml line %d: unterminated array" % pending[2])
    return doc


class Roster:
    """people, teams, agents and owners of a schema-2 root."""

    def __init__(self, doc):
        if doc.get("schema") != 2:
            raise ValueError("the viz needs a schema-2 root (exograph.toml: schema = 2)")
        self.organisation = doc.get("organisation", "org")
        self.hosted = "hosted" in doc
        self.people = {}       # name -> [teams]
        for name, t in sorted((doc.get("people") or {}).items()):
            self.people[name] = list((t or {}).get("teams") or [])
        self.agents = {}       # name -> {"owner": "person:x"|"team:y", "teams": [...], "kind": ...}
        for name, t in sorted((doc.get("agents") or {}).items()):
            t = t or {}
            self.agents[name] = {"owner": t.get("owner"), "teams": list(t.get("teams") or []),
                                 "kind": t.get("kind", "ai")}
        teams = set((doc.get("teams") or {}).keys())
        for ts in self.people.values():
            teams.update(ts)
        for a in self.agents.values():
            teams.update(a["teams"])
            if (a["owner"] or "").startswith("team:"):
                teams.add(a["owner"][5:])
        self.teams = sorted(teams)
        self.repos = [r.get("id") or r.get("url") for r in doc.get("repo") or [] if isinstance(r, dict)]

    def members(self, team):
        return sorted(p for p, ts in self.people.items() if team in ts)

    def identities(self):
        return ["person:" + p for p in self.people] + ["agent:" + a for a in self.agents]

    def default_lenses(self):
        """Every person; every agent as itself; every person-owned agent for its owner;
        every team-owned agent for each member of its team. A lens is {as, for:[...]}."""
        out = [{"as": "person:" + p, "for": []} for p in self.people]
        for a, info in self.agents.items():
            owner = info["owner"] or ""
            if owner.startswith("person:"):
                out.append({"as": "agent:" + a, "for": [owner]})
            elif owner.startswith("team:"):
                for p in self.members(owner[5:]):
                    out.append({"as": "agent:" + a, "for": ["person:" + p]})
            out.append({"as": "agent:" + a, "for": []})
        return out

    def to_json(self):
        return {"organisation": self.organisation, "people": self.people, "teams": self.teams,
                "agents": self.agents, "repos": self.repos, "lenses": self.default_lenses()}


def load(root):
    import os
    with open(os.path.join(root, "exograph.toml"), encoding="utf-8") as f:
        return Roster(parse(f.read()))


def lens_key(lens):
    """A lens's stable name: 'agent:a>person:p' style, the chain read caller-last."""
    return ">".join(list(lens.get("for") or []) + [lens["as"]])


def lens_from_key(key):
    parts = [p.strip() for p in (key or "").split(">") if p.strip()]
    if not parts:
        raise ValueError("empty lens")
    for p in parts:
        if not re.fullmatch(r"(person|agent):[A-Za-z0-9_.-]+", p):
            raise ValueError("bad identity %r" % p[:40])
    return {"as": parts[-1], "for": parts[:-1]}


def lens_argv(lens):
    argv = ["--as", lens["as"]]
    for f in lens.get("for") or []:
        argv += ["--for", f]
    return argv
