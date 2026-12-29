"""Replay the fixture's explicit links using only sources visible to one caller."""

import hashlib
import json
import re

THREAD = r"https://[a-z0-9.-]+/[\w.-]+/[\w.-]+/(?:issues|pull)/[1-9][0-9]*"


class Source:
    """One complete read of a rendered source. Only front matter identifies the item."""

    def __init__(self, vault, note, body):
        self.place = {k: body["loc"][k] for k in ("vault", "note", "checksum")}
        text = body["text"]
        checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
        if self.place != dict(vault=vault, note=note, checksum=checksum):
            raise RuntimeError("source read disagrees with its location or checksum")
        front, self.content = text.split("\n---\n", 1)
        fields = dict(row.split(": ", 1) for row in front.splitlines()[1:])
        self.url = json.loads(fields["url"])
        self.kind = fields["kind"]
        self.review = fields.get("review")
        self.event = fields.get("event")
        self.written = json.loads(fields["written"])
        self.at = json.loads(fields.get("edited", fields["written"]))
        self.author = fields["by"]
        self.commit = fields.get("commit")

    def link(self, prefix):
        links = [line[len(prefix):] for line in self.content.splitlines() if line.startswith(prefix)]
        return links[0] if len(links) == 1 else ""

    def comment(self):
        # The renderer puts a fenced diff before the review comment.
        fence = re.search(r"^(`{3,})diff\n", self.content, re.M)
        return self.content.split("\n" + fence[1] + "\n", 1)[1]


def attribute(sources, threads, url):
    """Return an exact origin and the affected thread, or withhold both."""
    ambiguous = {"status": "ambiguous"}
    unavailable = {"status": "unavailable"}
    if not re.fullmatch(THREAD + r"(?:#(?:issuecomment-|discussion_r)[0-9]+)?", url):
        return ambiguous
    found = [s for s in sources if s.url == url]
    if len(found) != 1:
        return ambiguous if found else unavailable
    origin, = found
    if origin.kind == "comment":
        target = origin.link("Affects ")
    elif origin.kind == "description":
        target = origin.link("Transferred to ")
        if not re.fullmatch(THREAD, target) or target == url:
            return ambiguous
        if not any(s.url.partition("#")[0] == url and s.event == "transferred" for s in sources):
            return unavailable
        destinations = [s for s in sources if s.url == target]
        if len(destinations) > 1:
            return ambiguous
        if not destinations or destinations[0].link("Transferred from ") != url:
            return unavailable
    elif origin.kind == "review_comment":
        review = url.partition("#")[0] + "#pullrequestreview-" + origin.review
        reviews = [s for s in sources if s.url == review]
        if len(reviews) != 1:
            return ambiguous if reviews else unavailable
        original = reviews[0].link("Copied from ")
        if not re.fullmatch(THREAD + r"#discussion_r[0-9]+", original) or original == url:
            return ambiguous
        # A later edit cannot have supplied the words copied earlier.
        if reviews[0].at > origin.at or reviews[0].commit != origin.commit:
            return unavailable
        matches = [s for s in sources if s.url == original and s.at <= origin.at
                   and s.comment() == origin.comment()]
        if len(matches) != 1:
            return ambiguous if matches else unavailable
        origin, = matches
        target = original.partition("#")[0]
    else:
        return unavailable
    if not re.fullmatch(THREAD, target):
        return ambiguous
    if target not in threads:
        return unavailable
    return {"status": "attributed", "origin": origin.place, "affects": target}


def recommendation(source):
    """The fixture expresses each recommendation in one fixed form."""
    waits = re.findall(r"(?:^|\. )Keep the wait at ([1-9][0-9]{0,3}) seconds[.:]", source.comment().strip())
    if len(waits) != 1:
        return None
    return {"place": source.place, "seconds": int(waits[0])}


def local_decision(sources, copy):
    """Only the receiving PR author's explicit decision for this copy counts."""
    thread = copy.url.partition("#")[0]
    owners = {s.author for s in sources if s.url == thread}
    if len(owners) != 1:
        return {"status": "ambiguous" if owners else "unavailable"}
    marker = "Decision for " + copy.url
    comments = [s for s in sources if s.kind == "comment" and s.url.partition("#")[0] == thread]
    decisions = [s for s in comments if s.author in owners and copy.at <= s.written <= s.at
                 and marker in s.content.splitlines()]
    if not decisions:
        return {"status": "unrecorded"}
    if len(decisions) != 1 or sum(s.url == decisions[0].url for s in comments) != 1:
        return {"status": "ambiguous"}
    decision, = decisions
    body = decision.content.split("\n\n", 2)[-1]
    match = re.fullmatch(re.escape(marker) + r"\nKeep the wait at ([1-9][0-9]{0,3}) seconds\.\n", body)
    if not match:
        return {"status": "ambiguous"}
    return {"status": "adopted", "place": decision.place, "seconds": int(match[1])}


def advice(sources, quote, as_of, require_edit):
    """Follow a quote at an inclusive UTC cutoff. Never fill a missing edit with the copy."""
    visible = [s for s in sources if s.at <= as_of]
    copies = [s for s in visible if s.url == quote and s.kind == "review_comment"]
    if len(copies) != 1:
        return {"status": "ambiguous" if copies else "unavailable"}
    copy, = copies
    answer = {"quote": recommendation(copy)}
    threads = {s.url for s in visible if s.kind == "description"}
    link = attribute(visible, threads, quote)
    if link["status"] != "attributed":
        return dict(answer, status=link["status"])
    original, = [s for s in visible if s.place == link["origin"]]
    answer["original"] = recommendation(original)
    revisions = [s for s in visible if s.url == original.url]
    # A shared URL alone cannot settle a changed author or a tie in edit times.
    if (not answer["original"] or any(s.at < s.written for s in revisions)
            or len({s.at for s in revisions}) != len(revisions)
            or len({(s.author, s.written, s.review, s.commit) for s in revisions}) != 1):
        return dict(answer, status="ambiguous")
    latest = max(revisions, key=lambda s: s.at)
    if require_edit and latest.at <= copy.at:
        return dict(answer, status="unavailable")
    upstream = recommendation(latest)
    if not upstream:
        return dict(answer, status="ambiguous")
    return dict(answer, status="traced", upstream=upstream, local=local_decision(visible, copy))
