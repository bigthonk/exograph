"""Conservative offline checks for one logged append. No filesystem access."""

from datetime import date
import hashlib
import re


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def checksum(text):
    return None if text is None else "sha256:" + sha(text)


def author_name(record, identifier):
    """Check simple server-written author records (contract 5.1 and 7.5)."""
    lines = record.splitlines()
    if not lines or lines[0] != "---" or lines[-1] != "---":
        return None
    fields = {}
    for line in lines[1:-1]:
        key, separator, value = line.partition(": ")
        if not separator or key in fields:
            return None
        fields[key] = value
    if (fields.get("type") != "author" or fields.get("id") != identifier
            or fields.get("kind") not in ("human", "ai", "mixed", "unknown")):
        return None
    if "chain" in fields:
        actor = fields.get("actor", "")
        if ("principal" in fields or "agent" in fields
                or fields.get("identity_trust") not in ("local", "credential")
                or fields["chain"].split(" > ")[-1] != actor
                or not actor.startswith(("agent:", "person:"))):
            return None
        name = actor.partition(":")[2]
        version = 2
        keys = ["kind", "chain", "owners", "identity_trust"]
    else:
        if not fields.get("principal") or not fields.get("agent") or "salt" in fields:
            return None
        name = fields["agent"]
        version = 1
        keys = ["kind", "principal", "agent"]
    keys.extend(["model", "model_trust", "harness", "harness_trust"])
    if "salt" in fields:
        if not re.fullmatch("[a-f0-9]{16}", fields["salt"]):
            return None
        keys.append("salt")
    for key in ("model", "harness"):
        if key in fields and fields.get(key + "_trust") not in ("configured", "client-reported"):
            return None
    block = f"exograph-author/{version}\n" + "".join(f"{k}={fields.get(k, '')}\n" for k in keys)
    return name if sha(block)[:8] == identifier else None


def observations(text):
    """Select observation candidates outside frontmatter and fenced examples."""
    lines = text.split("\n")
    if lines[0].lstrip("\ufeff").rstrip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.rstrip() in ("---", "..."):
                lines = lines[i + 1:]
                break
    fence = None
    for line in lines:
        line = line.strip()
        marker = re.match(r"\x60{3,}|~{3,}", line)
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = None
        elif marker:
            if line[0] == "~" or "\x60" not in line[marker.end():]:
                fence = marker.group()
        elif line.startswith("- [") and "] " in line:
            yield line


STAMP = re.compile(r" #(stated|inferred|hunch) \(by:([a-z0-9][a-zA-Z0-9-]*)@"
                   r"([a-f0-9]{8}) (\d{4}-\d\d-\d\d)\)")
SOURCE = re.compile(r" src:\[\[([^\[\]|]+)\]\](?: @m[0-9]+| @(\d{4}(?:-\d\d){0,2})| p\.[0-9]+)?")
ANCHOR = re.compile(r"(?:^|\s)code://[^\s@]+@(?:[0-9a-f]{40}|[0-9a-f]{64})(?=\s|$)")
POINTER = re.compile(r"#\^([0-9a-f]{12})\s*(?:\||\]\])")


def check_date(value):
    # Fill only the absent components of a year or month for calendar validation.
    date.fromisoformat((value + "-01-01")[:10])


def complete(line, name, identifier):
    category, _, body = line[3:].partition("] ")
    stamp = STAMP.search(body)
    if (not line.startswith("- [") or not category.strip() or category in ("x", "X", "-")
            or not stamp or stamp[2] != name or stamp[3] != identifier
            or body.count("(by:") != 1 or not body[:stamp.start()].strip()
            or re.search(r"(?:^|\s)#(?:stated|inferred|hunch)\b", body[:stamp.start()])):
        return False
    text = body[:stamp.start()]
    if ("src:[[" in text or "(unsourced " in text
            or text.count("code://") != len(ANCHOR.findall(text))):
        return False
    evidence = body[stamp.end():]
    try:
        date.fromisoformat(stamp[4])
        if observed := re.search(r" \((\d{4}(?:-\d\d){0,2})\)$", evidence):
            check_date(observed[1])
            evidence = evidence[:observed.start()]
        if not evidence:
            return bool(ANCHOR.search(text))
        if re.fullmatch(r" \(unsourced - owner fiat, [^()\[\]\s][^()\[\]]*\)", evidence):
            return True
        pos = 0
        while match := SOURCE.match(evidence, pos):
            if not match[1].strip():
                return False
            if match[2]:
                check_date(match[2])
            pos = match.end()
        return pos == len(evidence)
    except ValueError:
        return False


def claim(line):
    body = line.partition("] ")[2]
    return re.split(r" #(?:stated|inferred|hunch)\b| \(by:| src:\[\[", body, 1)[0].strip()


def landed(data, write, current):
    """Walk back from the actual bytes. Ambiguous retries cannot establish credit."""
    by_sum = {}
    for entry in data.writes:
        if entry.note == write.note:
            by_sum.setdefault(entry.after, []).append(entry)
    while current in by_sum:
        candidates = by_sum.pop(current)
        if len(candidates) != 1:
            return False
        entry = candidates[0]
        if entry == write:
            return True
        current = entry.before
    return False


def compare(old, current, attempt):
    write = list(old.writes)[attempt - 1]
    _, lines = old.writes[write]
    if (not isinstance(lines, list) or not lines
            or not all(isinstance(line, str) and line for line in lines)
            or len(set(lines)) != len(lines)
            or sum(w.id == write.id for w in old.writes) != 1):
        return "unknown", None
    source = old.notes.get(write.note)
    actual = checksum(source)
    held = set(observations(source or ""))
    if actual == write.before and not held.intersection(lines) and actual is not None:
        return "interrupted", None
    if (not held.issuperset(lines) or not landed(old, write, actual)
            or write.before == write.after):
        return "unknown", None
    record = old.authors.get(write.author, "")
    name = author_name(record, write.author)
    if not name or not all(complete(line, name, write.author) for line in lines):
        return "incomplete_provenance", None

    ids = [sha(line[2:].strip())[:12] for line in lines]
    pointers = set(ids)
    selected = set(lines)
    texts = {claim(line) for line in lines}
    found = set()
    different = False
    possible_conflict = False
    for data in (old, current):
        for path, note in data.notes.items():
            for line in observations(note):
                category = line[3:].partition("] ")[0]
                if category in ("supersedes", "superseded", "contradiction"):
                    if not pointers.isdisjoint(POINTER.findall(line)):
                        return "contradicted", None
                if data is old:
                    continue
                if line in selected:
                    found.add(line)
                elif claim(line) in texts:
                    different = True
                elif path == write.note and category == "decision" and line not in held:
                    # No pointer: another decision may be unrelated. Don't propose a copy.
                    possible_conflict = True
    if len(found) == len(lines):
        return "present", None
    if different:
        return "different_attribution", None
    if possible_conflict:
        return "possible_conflict", None
    if found:
        return "partial", None
    destination = current.notes.get(write.note)
    if write in current.writes or (destination is None and any(
            w.note == write.note for w in current.writes)):
        # A matching attempt with no surviving lines may indicate deletion or loss.
        return "unknown", None
    return "missing", dict(source=dict(write._asdict(), lines=lines, line_ids=ids),
                           destination=dict(note=write.note, checksum=checksum(destination)))
