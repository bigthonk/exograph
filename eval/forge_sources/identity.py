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
        # Even the right URL may have several revisions. Never substitute the latest.
        matches = [s for s in sources if s.url == original and s.comment() == origin.comment()]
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
