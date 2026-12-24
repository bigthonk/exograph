"""Scoring: exact match or set overlap, no model in the loop."""
import json, re

def parse(text):
    """The last `ANSWER: [...]` line of the agent's final message, or None."""
    found = None
    for m in re.finditer(r"ANSWER:\s*(\[.*?\])\s*$", text or "", re.M):
        try:
            v = json.loads(m.group(1))
            if isinstance(v, list):
                found = [str(x) for x in v]
        except (ValueError, RecursionError):  # not JSON, or nested past what Python reads
            pass
    return found

def norm(s, kind):
    s = s.strip().strip("`'\"").lower()
    # An identity may be given as `person:amara`, `agent:review-bot` or with an author id
    # (`hana@ec2bc62d`); the name is what is asked for.
    s = re.sub(r"^(person|agent|team):", "", s)
    s = re.sub(r"@[0-9a-f]{8}$", "", s)
    # or as the user a harness made for it in a system with accounts (`hana@larkspur.example`)
    s = re.sub(r"@[a-z0-9-]+\.example$", "", s)
    if kind == "path":
        s = re.sub(r"^(\./|repos/|workspace/)+", "", s)
        s = re.sub(r"^github\.com/[^/]+/", "", s)
    return s

def score(question, given):
    """(exact 0/1, overlap 0..1)."""
    kind = question.get("kind", "set")
    want = [norm(a, kind) for a in question["answer"]]
    if given is None:
        return 0, 0.0
    got = sorted(set(norm(g, kind) for g in given if g.strip()))
    if kind == "sha":
        ok = len(got) == 1 and len(got[0]) >= 10 and re.fullmatch(r"[0-9a-f]+", got[0]) and want[0].startswith(got[0])
        return (1, 1.0) if ok else (0, 0.0)
    if kind == "contains":
        # each wanted item must appear inside some given item, and nothing else may be given
        hit = sum(1 for w in want if any(w in g for g in got))
        extra = sum(1 for g in got if not any(w in g for w in want))
        overlap = hit / float(len(want) + extra)
        return (1 if overlap == 1.0 else 0), overlap
    a, b = set(want), set(got)
    overlap = len(a & b) / float(len(a | b)) if a | b else 1.0
    return (1 if a == b else 0), overlap
