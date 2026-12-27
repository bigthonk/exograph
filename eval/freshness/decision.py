"""A synthetic timetable. Derive the expected answers from the acknowledged file."""

from hashlib import sha256

NOTE = dict(vault="org", note="schedule.md")
PROBES = {
    "read": dict(NOTE, verbosity="detailed"),
    "search": dict(scope=["notes"], query="Alder", verbosity="detailed"),
    "links": dict(NOTE, direction="out", kind=["relation"]),
}
STEPS = [
    ("first", "Alder departs at noon."),
    ("append", "Alder uses platform two."),
    ("correction", "Alder departs at dusk."),
    ("after_exit", "Alder boards at gate six."),
    ("after_restart", "Alder allows bicycles."),
]
SOURCE = ("---\ntitle: Dispatch\ntype: source\n---\n"
          + "".join(f"m{i} {text.removeprefix('Alder ')}\n" for i, (_, text) in enumerate(STEPS, 1)))
SOURCE_PATH = "sources/dispatch.md"


def checksum(data):
    return "sha256:" + sha256(data).hexdigest()


def seed(root):
    config = 'schema = 2\norganisation = "rail"\n'
    for name in ("lee", "ana", "ben", "cy", "pat"):
        config += f"[people.{name}]\n"
    (root / "exograph.toml").write_text(config)
    source = root / "vaults/org" / SOURCE_PATH
    source.parent.mkdir(parents=True)
    source.write_bytes(SOURCE.encode())


def append_args(i, previous):
    phase, text = STEPS[i]
    args = dict(NOTE)
    if previous:
        args["expected_checksum"] = previous.digest
    else:
        args.update(title="Schedule", type="project")
    category = "decision"
    if phase == "correction":
        category = "supersedes"
        text += f" [[Schedule#^{previous.locations[0]['line_id']}]]"
    observation = dict(category=category, text=text, date=f"2026-12-{i+1:02}",
                       provenance="stated", sources=[dict(title="Dispatch", at=f"m{i+1}")])
    return dict(args, observations=[observation])


class Note:
    """One acknowledged version, including the entire previous history."""

    def __init__(self, data, ack, previous, args):
        self.digest = checksum(data)
        self.text = data.decode()
        self.note = dict(vault=args["vault"], note=args["note"], checksum=self.digest)
        self.locations = []
        self.quotes = []
        for n, line in enumerate(self.text.splitlines(), 1):
            if line.startswith("- ["):
                line_id = sha256(line[2:].strip().encode()).hexdigest()[:12]
                self.locations.append(dict(self.note, lines=[n, n], line_id=line_id))
                self.quotes.append(line)
        old = previous.quotes if previous else []
        if (ack["note"] != self.note["note"] or ack["checksum"] != self.digest
                or not self.quotes or self.quotes[:-1] != old):
            raise ValueError("acknowledgement or observation history disagrees with the file")
        obs, = args["observations"]
        last = self.locations[-1]
        if (not self.quotes[-1].startswith(f"- [{obs['category']}] {obs['text']} #stated ")
                or ack["written"] != [dict(line=last["lines"][0], line_id=last["line_id"])]):
            raise ValueError("wrong observation or acknowledged location")


class Decision(Note):
    def __init__(self, data, ack, previous):
        i = len(previous.quotes) if previous else 0
        super().__init__(data, ack, previous, append_args(i, previous))
        self.replacements = [self.locations[2]] if len(self.locations) >= 3 else []

    def correct(self, tool, body):
        if body.get("cut") or body.get("more") or body.get("truncated"):
            return False
        if tool == "links":
            target = dict(vault="org", note=SOURCE_PATH, checksum=checksum(SOURCE.encode()))
            expected = [("src", loc, target) for loc in self.locations]
            if self.replacements:
                expected.append(("supersedes", self.locations[2], self.locations[0]))
            edges = body.get("edges", [])
            actual = [(e.get("name"), e.get("from"), e.get("to"))
                      for e in edges if e.get("kind") == "relation"]
            return len(edges) == len(expected) and all(edge in actual for edge in expected)

        if tool == "read":
            replaced = ([dict(line=self.locations[0]["lines"][0], by=self.replacements)]
                        if self.replacements else [])
            if (body.get("loc") != self.note or body.get("text") != self.text
                    or body.get("superseded", []) != replaced):
                return False
            lines = body.get("lines", [])
        else:
            lines = []
            for hit in body.get("hits", []):
                line = hit.get("line", {})
                loc = hit.get("loc")
                if (loc not in self.locations or line.get("loc") != loc
                        or hit.get("text") != [self.quotes[self.locations.index(loc)]]
                        or hit.get("superseded_by") != line.get("superseded_by")):
                    return False
                lines.append(line)
        expected = [(loc, self.replacements if i == 0 else []) for i, loc in enumerate(self.locations)]
        actual = [(line.get("loc"), line.get("superseded_by", [])) for line in lines]
        return len(actual) == len(expected) and all(row in actual for row in expected)
