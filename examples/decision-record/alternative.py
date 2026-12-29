"""Find a proposal by its own words, even before it belongs to a decision."""

from collections import defaultdict, deque
import re

import record

MAX_MATCHES = 5
MAX_BYTES = 64 * 1024
CATEGORIES = record.CATEGORIES + ["contradiction"]
PROPOSALS = ("alternative", "rejected", "decision")
VAULT = re.compile(r"org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*")
DIRECTORY = re.compile(r"[\w-][\w.-]*(/[\w-][\w.-]*)*")


def project_notes(client, vault, project):
    """Enumerate a small, literal directory through the caller's search. Include
    superseded lines, since the proposal may have been renamed since the decision."""
    if not VAULT.fullmatch(vault) or not DIRECTORY.fullmatch(project) or project.split("/")[0] == "sources":
        raise record.Stop("expected a vault and a project directory")
    body = client.must("search", scope=["notes"], vault=[vault], path=project, mode="regex",
                       query=".", kind=CATEGORIES, limit=200)
    if record.was_cut(body) or body.get("partial") or body.get("unindexed") or body.get("more"):
        raise record.Stop("incomplete project")
    notes = {}
    for hit in body.get("hits", []):
        loc = hit["loc"]
        if loc["vault"] != vault or not loc["note"].startswith(project + "/"):
            raise record.Stop("outside the project")
        notes[loc["note"]] = loc["checksum"]
    if not notes:
        raise record.Stop("no visible decision data")
    return notes


class Project(record.Memory):
    """Keep only the project's lines in reach of pointers. As in show, cited
    messages are looked up separately in the line's own vault."""

    def __init__(self, client, vault, project):
        super().__init__(client)
        self.vault, self.prefix = vault, project + "/"
        self.lines = {}
        self.remaining = 100
        for path, checksum in sorted(project_notes(client, vault, project).items()):
            note = self.note(vault, path)
            if not note or note["note"] != path or note["vault"] != vault or note["checksum"] != checksum:
                raise record.Stop("the project changed during lookup")
            for line in note["by_id"].values():
                if line["category"] in CATEGORIES:
                    self.lines[record.key_of(line)] = line

        # Follow replacements in the project, oldest first. Check for
        # missing or ambiguous versions only in histories we actually show.
        self.parts = {}
        self.owners = defaultdict(set)
        for key, line in self.lines.items():
            if line["category"] == "supersedes":
                continue
            self.parts[key] = []
            todo = deque([key])
            while todo:
                current = todo.popleft()
                if current not in self.lines or key in self.owners[current]:
                    continue
                self.owners[current].add(key)
                self.parts[key].append(self.lines[current])
                todo.extend(self.lines[current]["replaced_by"])

    def line(self, key):
        # A correction may be about a fact in a note with no decision
        # categories. Allow those originals only inside the project.
        if key[0] == self.vault and key[1].startswith(self.prefix):
            return super().line(key)
        return None

    def incomplete_links(self, line):
        """Check each written pointer against its directed edge. A line ID
        alone can also occur in another note with a different title."""
        note = self.note(line["vault"], line["note"])
        key = record.key_of(line)
        resolved = set()
        for target in note["named"].get(key, ()):
            if not self.line(target):
                return True
            vault, path, line_id = target
            resolved.add((path, line_id))
            resolved.add((self.note(vault, path)["title"], line_id))
        return any(pointer not in resolved for pointer in record.POINTER.findall(line["text"]))

    def originals_outside_record(self, line):
        """Ignore a matching correction only if all branches lead back to
        in-project lines such as facts. A single known fact is not enough."""
        todo, seen = [line], set()
        while todo:
            current = todo.pop()
            key = record.key_of(current)
            if key in seen:
                continue
            seen.add(key)
            if current["category"] != "supersedes":
                if current["category"] in CATEGORIES:
                    return False
                continue
            older = self.note(current["vault"], current["note"])["replaces"].get(key)
            if not older or self.incomplete_links(current):
                return False
            todo.extend(self.line(k) for k in older)
        return True

    def linked(self, versions, category):
        """A pointer in either direction, to or from any version of this part."""
        roots = {key for version in versions for other in self.tied(version)
                 for key in self.owners.get(record.key_of(other), ())}
        return [part for key, part in self.parts.items() if key in roots and part[0]["category"] == category]

    def describe(self, line, reason=False):
        out = self.evidence(line, reason)
        # A contradiction disputes this version without replacing it. Do
        # not recursively follow disputes of disputes.
        objections = [self.evidence(v) for part in self.linked([line], "contradiction")
                      if self.points_at(part[0], line) for v in part]
        if objections:
            out["contradictions"] = objections
        return out

    def evidence(self, line, reason=False):
        key = record.key_of(line)
        owners = self.owners[key]
        if len(owners) != 1 or any(k not in self.lines for k in line["replaced_by"]):
            raise record.Stop("ambiguous or incomplete correction")
        incomplete = self.incomplete_links(line)
        if line["category"] == "supersedes":
            # A correction can also point outside the project or at a non-record
            # line. Neither contributes a root above. Only allow joins of
            # branches of the same part, without reading outside the project.
            older = self.note(line["vault"], line["note"])["replaces"].get(key)
            if incomplete or not older or any(self.owners.get(k) != owners for k in older):
                raise record.Stop("correction of another part")
        self.remaining -= 1
        if self.remaining < 0:
            raise record.Stop("too many lines to show")
        out = {k: line[k] for k in ("note", "line_id", "date", "written", "valid", "label", "category", "by")}
        out["latest"] = not line["replaced_by"]
        if incomplete:
            out["incomplete_links"] = True
        if reason and line["label"] != "stated":
            return dict(out, status="guess")
        entry = self.entry(line, set(), reasons=False)
        if reason:
            if record.not_borne_out(entry) or (entry["unsourced"] and entry["cites"]):
                return dict(out, status="unverified")
            out["status"] = "direct" if entry["unsourced"] else "cited"
        if entry["unsourced"]:
            out["unsourced"] = entry["unsourced"]
        out["text"] = entry["words"]
        out["sources"] = [{k: c[k] for k in ("target", "at") if k in c} for c in entry["cites"]
                          if c["resolved"] and c["source"] and c["says"] and not c["twice"]]
        if len(out["sources"]) != len(entry["cites"]) or not (entry["cites"] or entry["unsourced"]):
            out["missing_source"] = True
        return out

    def with_reasons(self, versions):
        # Only a reason pointing at this exact version counts. A reason for
        # choosing the winner need not explain why the proposal lost.
        result = []
        for line in versions:
            reasons = []
            for part in self.linked([line], "reason"):
                if self.points_at(part[0], line):
                    reasons.extend(self.describe(v, reason=True) for v in part)
            result.append(dict(self.describe(line), reasons=reasons))
        return result

    def context(self, versions, category):
        return [self.describe(line) for part in self.linked(versions, category) for line in part]

    def proposal(self, option):
        return {"recorded_as": recorded_as(option[0]), "option": self.with_reasons(option),
                "questions": self.context(option, "question"), "next": self.context(option, "next"),
                "decisions": [{"versions": self.with_reasons(plan),
                               "questions": self.context(plan, "question"), "next": self.context(plan, "next")}
                              for plan in self.linked(option, "decision")]}

    def match(self, option):
        # One hop only. An option pointing at another is not necessarily
        # a rename, so keep both histories and both classifications.
        related = self.linked(option, "rejected") + self.linked(option, "alternative")
        return dict(self.proposal(option), related_options=[
            self.proposal(other) for other in related if other is not option])


def recorded_as(first):
    if first["category"] == "decision":
        return "decision"
    if first["category"] == "alternative":
        return "discussed"
    return "rejected" if first["label"] == "stated" else "unconfirmed"


def lookup(client, vault, project, words):
    asked = {record.fold(w) for w in record.question_words.words_of(words)}
    if not asked:
        raise record.Stop("give words of an option")
    memory = Project(client, vault, project)
    found = set()
    for key, line in memory.lines.items():
        if line["category"] not in PROPOSALS and line["category"] != "supersedes":
            continue
        if asked <= set(record.question_words.words_of(record.fold(line["words"]))):
            if key not in memory.owners:
                if memory.originals_outside_record(line):
                    continue
                raise record.Stop("no original for this correction")
            found.update(memory.owners[key])
    options = [part for key, part in memory.parts.items()
               if key in found and part[0]["category"] in PROPOSALS]
    options.sort(key=lambda part: recorded_as(part[0]) != "rejected")
    matches = [memory.match(part) for part in options[:MAX_MATCHES]]
    answer = {"status": "found" if matches else "no_match", "vault": vault, "project": project,
              "matches": matches, "more": len(options) > MAX_MATCHES}
    if len(record.dump(answer)) >= MAX_BYTES:     # record.dump escapes non-ASCII
        raise record.Stop("answer too large")
    return answer
