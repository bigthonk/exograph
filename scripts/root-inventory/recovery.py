"""Conservative offline checks for one logged append. No filesystem access."""

from collections import Counter, defaultdict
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
LINK = re.compile(r"\[\[([^\[\]]+)\]\]")
REVIEWS = {"endorsed", "supersedes", "contradiction"}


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


def line_id(line):
    return sha(line[2:].strip())[:12]


def category(line):
    kind = line[3:].partition("] ")[0]
    return "supersedes" if kind == "superseded" else kind


def targets(line):
    """Contract 4.4 line pointers, excluding citations and link display text."""
    ids = set()
    malformed = False
    for link in LINK.finditer(line):
        start = link.start()
        if line.endswith("src:", 0, start) and (
                start == 4 or not (line[start - 5].isalnum() or line[start - 5] == "_")):
            continue
        title, marker, ident = link[1].partition("|")[0].strip().rpartition("#^")
        if title.strip() and re.fullmatch("[0-9a-f]{12}", ident):
            ids.add(ident)
        elif marker:
            malformed = True
    return ids, malformed


class Lineage:
    """Index only the observations captured in one selected vault."""

    def __init__(self, data, conflicting_writes):
        self.lines = {}
        self.duplicates = set()
        self.ambiguous = set()
        self.claims = defaultdict(set)
        self.parents = {}
        self.reviews = defaultdict(set)
        self.reversed_ids = set()
        self.gaps = set()
        self.unlinked = False
        for path, note in data.notes.items():
            for line in observations(note):
                ident = line_id(line)
                if ident in self.lines:
                    self.duplicates.add(ident)
                self.lines[ident] = (path, line)
                self.claims[claim(line)].add(ident)
                kind = category(line)
                if kind in REVIEWS:
                    parents, malformed = targets(line)
                    self.parents[ident] = parents
                    if malformed:
                        self.gaps.add(ident)
                    if kind != "endorsed":
                        if malformed or not parents:
                            self.unlinked = True
                        self.reversed_ids.update(parents)
                    for parent in parents:
                        self.reviews[parent].add((kind, ident))

        # An attempt is never evidence of a reversal. If its line disappeared
        # we cannot distinguish an interruption from a loss or rollback.
        for entry, (_, lines) in data.writes.items():
            if not isinstance(lines, list) or not lines:
                self.unlinked = True
                continue
            for line in lines:
                if not isinstance(line, str) or not line:
                    self.unlinked = True
                    continue
                if not line.startswith("- ["):
                    continue
                ident = line_id(line)
                if entry.id in conflicting_writes:
                    self.ambiguous.add(ident)
                if self.lines.get(ident) != (entry.note, line):
                    self.gaps.add(ident)
                    if category(line) in REVIEWS:
                        parents, malformed = targets(line)
                        self.gaps.update(parents)
                        if malformed or not parents:
                            self.unlinked = True


def assess(line, source, destination, unlinked):
    """A fork can replace a predecessor, without pointing at the selected tip."""
    selected = line_id(line)
    matches = destination.claims.get(claim(line), set())
    if selected in matches and destination.lines[selected][1] == line:
        representation = "present"
    elif matches:
        representation = "different_attribution"
    else:
        representation = "absent"

    reasons = set()
    lineage = set()
    pending = [selected]
    while pending:
        ident = pending.pop()
        if ident in lineage:
            continue
        lineage.add(ident)
        if ident not in source.lines or (ident != selected and ident not in destination.lines):
            reasons.add("incomplete_lineage")
        if ident in source.parents:
            if not source.parents[ident]:
                reasons.add("incomplete_lineage")
            pending.extend(source.parents[ident])

    # An endorsement may survive only in the source and its withdrawal
    # only in the destination. Look on both sides at every step.
    visited = set()
    pending = list(lineage | matches)
    while pending:
        ident = pending.pop()
        if ident in visited:
            continue
        visited.add(ident)
        if (ident in source.lines and ident in destination.lines
                and source.lines[ident][1] != destination.lines[ident][1]):
            reasons.add("duplicate_line_id")
        for side, index in (("source", source), ("destination", destination)):
            if ident in index.duplicates:
                reasons.add("duplicate_line_id")
            if ident in index.ambiguous:
                reasons.add("duplicate_write_id")
            if ident in index.gaps:
                reasons.add("incomplete_lineage")
            for kind, reviewer in index.reviews.get(ident, ()):
                if kind != "endorsed" and reviewer not in lineage:
                    reasons.add(f"{side}_{kind}")
                pending.append(reviewer)
    if unlinked and representation == "absent" and not reasons:
        reasons.add("incomplete_lineage")
    return dict(representation=representation, review=sorted(reasons))


def landed(data, write, current):
    """Walk back from the actual bytes. Ambiguous retries cannot establish credit."""
    by_sum = {}
    for entry in data.writes:
        if entry.note == write.note:
            by_sum.setdefault(entry.after, []).append(entry)
    counts = Counter(w.id for w in data.writes)
    while current in by_sum:
        candidates = by_sum.pop(current)
        if len(candidates) != 1:
            return False
        entry = candidates[0]
        if counts[entry.id] != 1:
            return False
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
        return dict(state="unknown"), None
    source = old.notes.get(write.note)
    actual = checksum(source)
    held = set(observations(source or ""))
    if actual == write.before and not held.intersection(lines) and actual is not None:
        return dict(state="interrupted"), None
    if (not held.issuperset(lines) or not landed(old, write, actual)
            or write.before == write.after):
        return dict(state="unknown"), None
    record = old.authors.get(write.author, "")
    name = author_name(record, write.author)
    if not name or not all(complete(line, name, write.author) for line in lines):
        return dict(state="incomplete_provenance"), None

    counts = Counter(w.id for w in old.writes.keys() | current.writes.keys())
    conflicts = {key for key, n in counts.items() if n > 1}
    conflicts.update(w.id for w in old.writes.keys() & current.writes.keys()
                     if old.writes[w] != current.writes[w])
    prior, live = Lineage(old, conflicts), Lineage(current, conflicts)
    # A correction with no identifiable target could close any missing line.
    # An ID held only on the other side is useful evidence in a divergent pair.
    unlinked = prior.unlinked or live.unlinked or any(
        parent not in prior.lines and parent not in live.lines
        for parent in prior.reversed_ids | live.reversed_ids)
    items = [assess(line, prior, live, unlinked) for line in lines]
    reasons = {reason for item in items for reason in item["review"]}
    matches = {item["representation"] for item in items}
    destination = current.notes.get(write.note)
    if reasons.intersection(("duplicate_line_id", "duplicate_write_id", "incomplete_lineage")):
        state = "unknown"
    elif reasons:
        state = "contradicted"
    elif matches == {"present"}:
        state = "present"
    elif "different_attribution" in matches:
        state = "different_attribution"
    elif any(category(line) == "decision" and line not in held
             for line in observations(destination or "")):
        state = "possible_conflict"
    elif "present" in matches:
        state = "partial"
    elif write in current.writes or (destination is None and any(
            w.note == write.note for w in current.writes)):
        # A matching attempt with no surviving lines may indicate deletion or loss.
        state = "unknown"
    elif any(category(line) in REVIEWS for line in lines):
        # ID matches alone cannot establish how a title will resolve after a move.
        state = "possible_conflict"
    else:
        state = "missing"
    plan = None
    if state == "missing":
        plan = dict(source=dict(write._asdict(), lines=lines, line_ids=list(map(line_id, lines))),
                    destination=dict(note=write.note, checksum=checksum(destination)))
    return dict(state=state, items=items), plan
