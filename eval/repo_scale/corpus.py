"""The generated organisation: small Rust services as bare mirrors, and the notes on them.

Everything is a function of the service's number and its revision, so the right answer to
every question of `run.py` is worked out here, from the generated text, and never read from
Exograph. Service `i` depends only on services before it, so its commits are the same at
every size: the 8 repositories are the first 8 of the 32, and those the first of the 100.

    mirrors/example.test/scale/svc-000.git ...    10 commits each, 12 files at the head
    vaults/org/decisions/<word>.md                one decision for each service from svc-003 on

Each decision spans three services, and each note holds five anchors, pinned to the first
heads. `CHANGED` is the one service that changes, `revision` times: `drift_of` says what
that does to each kind of anchor.
"""

import hashlib
import os
import subprocess

SIZES = (8, 32, 100)
# SHA-256 over the commit ids of the first heads. They hold as long as the generator does
# not change; a run on other commits is not comparable, and `run.py` refuses it.
DIGESTS = {
    8: "2d2447e3fb2b77011bd5a660b03a63e73bda2476c87702d05db2c79eead4f213",
    32: "339ee65b774cf23e18766bed55ca1ac830de7f34806c4f4811258ce7cdb91fac",
    100: "0e52274686e1c014d492f375d44ba3bfcf819f4687ce2e3ab118c309ff5f4c30",
}
# The commits of the three changes. They are the same at every size too.
CHANGED_HEADS = [
    "82b7bfa221eed303ba42667b255be8968a81ad94",
    "f1e041052df17302a6983df47d840543a6e780fe",
    "31a0cb078d8196bcafca140995cdad68de58e8e8",
]
CHANGED = 3             # cited by decisions 3, 4, 6 and 7, so by four at every size
FIRST_DECISION = 3      # from here on, the three services of a decision are three
PARTS = 6
HISTORY = 10            # commits before any change
EPOCH = 1767225600      # 2026-01-01T00:00:00Z, the time of each first commit
CONFIG = """schema = 2
organisation = "scale"

[people.alex]
"""
CALLER = ["--as", "person:alex"]
# The questions of `run.expected` whose right answer the first change alters, by hand and at
# every size: what names svc-003 or its commit, and nothing else.
AFFECTED = sorted(
    ["status", "anchors into example.test/scale/svc-003", "definition of quote_003", "definition of legacy_003",
     "search for decision 3", "every BATCH", "every settle"]
    + ["note of decision %d" % i for i in (3, 4, 6, 7)]
    + ["packages of example.test/scale/svc-%03d" % i for i in (0, 1, 2, 3, 4, 6, 7)]
    + ["definition and calls of quote_%03d" % i for i in (0, 1, 2, 3)])


def service(i):
    return "svc-%03d" % i


def repo_id(i):
    return "example.test/scale/" + service(i)


def depends_on(i):
    """The services whose code service `i` calls and whose packages it requires."""
    return sorted({0, i // 2, i - 1}) if i else []


def codename(i):
    """A word only decision `i` holds."""
    return "".join("bdfgklmnprstvz"[n % 14] + "aeiou"[n % 5] for n in (i // 70, i % 70, 3 * i + 1)) + "n"


# ---- the code ----

def files(i, revision=0, history=HISTORY - 1):
    """Service `i`: path -> text, at one commit of its history or after `revision` changes."""
    n = "%03d" % i
    calls = "".join("    total += svc_%03d::api::quote_%03d(base);\n" % (d, d) for d in depends_on(i))
    out = {
        "Cargo.toml": '[package]\nname = "%s"\nversion = "1.0.0"\nedition = "2021"\n\n[dependencies]\n%s' % (
            service(i), "".join('%s = "1"\n' % service(d) for d in depends_on(i))),
        # From the first decision on, the code names the decision too, on its last line.
        "README.md": "# %s\n\nAn invented service that quotes and settles amounts.\n" % service(i) + (
            "Rounding %s says how.\n" % codename(i) if i >= FIRST_DECISION else ""),
        "src/api.rs": (
            "//! Quotes and settlements of service %s.\n" % n
            + "".join("// Revision %d changed how amounts are quoted.\n" % r for r in range(1, revision + 1))
            + "\npub fn quote_%s(amount: u64) -> u64 {\n    let base = amount + %d;\n"
              "    let mut total = base;\n%s    total\n}\n" % (n, i + 1000 * revision, calls)
            + "\npub fn settle(amount: u64) -> u64 {\n    amount / 2 + %d\n}\n" % i),
        "src/limits.rs": (
            "//! Limits of service %s.\n\npub const RETRIES_%s: u32 = %d;\npub const BATCH_%s: u32 = %d;\n"
            % (n, n, 3 + revision, n, 100 + i)),
    }
    if not revision:
        out["src/legacy.rs"] = "pub fn legacy_%s(amount: u64) -> u64 {\n    amount * 2 + %d\n}\n" % (n, i)
    modules = ["api", "limits"] + ["legacy"] * (not revision)
    for p in range(PARTS):
        touched = sum(1 for h in range(1, history + 1) if h % PARTS == p)
        out["src/part_%d.rs" % p] = "".join(
            "/// Step %d of part %d of service %s.\npub fn step_%s_%d_%d(value: u64) -> u64 {\n"
            "    let scaled = value * %d;\n    scaled + %d\n}\n\n" % (s, p, n, n, p, s, s + 2, i + p + touched)
            for s in range(8))
        modules.append("part_%d" % p)
    out["src/lib.rs"] = "".join("pub mod %s;\n" % m for m in modules)
    return out


def span(text, name):
    """The first and last line of the function `name`."""
    lines = text.split("\n")
    first = next(n for n, line in enumerate(lines, 1) if line.startswith("pub fn %s(" % name))
    return first, first + lines[first - 1:].index("}")


def cut(text, first, last):
    return "".join(text.splitlines(True)[first - 1:last])


# ---- the notes ----

class Anchor:
    """One anchor as pinned: what it cites, the text and place there, and its note line."""

    def __init__(self, i, kind, line, heads):
        path, fragment, self.basis = {
            "quote": ("src/api.rs", "quote_%03d" % i, "symbol"),
            "settle": ("src/api.rs", "settle", "symbol"),
            "legacy": ("src/legacy.rs", "legacy_%03d" % i, "symbol"),
            "limits": ("src/limits.rs", "L3-L4", "lines"),
            "manifest": ("Cargo.toml", "", "blob"),
        }[kind]
        self.service, self.kind, self.line, self.pin = i, kind, line, heads[i]
        self.url = "code://%s/%s%s@%s" % (repo_id(i), path, fragment and "#" + fragment, heads[i])
        text = files(i)[path]
        lines = {"symbol": lambda: span(text, fragment), "lines": lambda: (3, 4), "blob": lambda: None}[self.basis]()
        self.text = cut(text, *lines) if lines else text
        # Where a link says the anchor points, and where a read of it says the text is.
        self.target = {"repo": repo_id(i), "commit": heads[i], "path": path}
        if self.basis == "symbol":
            self.target["symbol"] = fragment
        elif lines:
            self.target["lines"] = list(lines)
        self.read_at = dict(self.target, lines=list(lines)) if lines else self.target


def drift_of(anchor, revision):
    """What the change does to an anchor. `settle` moves down and keeps its bytes, and the
    manifest is not touched: both still hold."""
    if anchor.service != CHANGED or not revision:
        return "none"
    return {"quote": "changed", "limits": "changed", "legacy": "gone"}.get(anchor.kind, "none")


class Decision:
    """The note of decision `i`, on services `i`, `i - 1` and `i // 2`."""

    def __init__(self, i, heads):
        self.number, self.word = i, codename(i)
        self.path = "decisions/%s.md" % self.word
        self.anchors = [Anchor(i, "quote", 9, heads), Anchor(i - 1, "limits", 9, heads),
                        Anchor(i // 2, "settle", 9, heads),
                        Anchor(i, "legacy", 10, heads), Anchor(i, "manifest", 10, heads)]
        quote, limits, settle, legacy, manifest = (a.url for a in self.anchors)
        stamp = "#stated (by:alex 2026-01-20) (2026-01-20)"
        self.lines = [
            "[decision] Rounding %s: %s quotes %s, within the retries of %s, before %s settles %s %s" % (
                self.word, service(i), quote, limits, service(i // 2), settle, stamp),
            "[fact] Until then callers used %s, and the package was %s %s" % (legacy, manifest, stamp)]
        self.text = "---\ntitle: Rounding %s\ntype: decision\nauthor: alex\n---\n# Rounding %s\n\n" % (
            self.word, self.word) + "## Observations\n" + "".join("- %s\n" % line for line in self.lines)
        self.loc = {"vault": "org", "note": self.path,
                    "checksum": "sha256:" + hashlib.sha256(self.text.encode()).hexdigest()}

    def line_loc(self, line):
        """The location of the observation on this line of the note, 9 or 10."""
        return dict(self.loc, lines=[line, line],
                    line_id=hashlib.sha256(self.lines[line - 9].encode()).hexdigest()[:12])


def decisions(size, heads):
    return [Decision(i, heads) for i in range(FIRST_DECISION, size)]


# ---- the root ----

def environment(home):
    """This process's environment without the person's own git settings: a `GIT_DIR` would
    send the fixture's commits into another repository."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return dict(kept, HOME=home, XDG_CONFIG_HOME=home, GIT_CONFIG_NOSYSTEM="1", TZ="UTC")


def git(directory, *args, **more):
    return subprocess.run(("git", "-C", directory) + args, check=True, stdout=subprocess.PIPE,
                          env=environment(directory), **more).stdout


def mirror(root, i):
    return os.path.join(root, "mirrors", repo_id(i) + ".git")


def commit(root, i, trees, parent=None, number=0):
    """Adds one commit to the mirror for each of `trees`, and returns the new head. This is
    what a fetch would have brought: the mirror moves, and nothing is told of it."""
    stream = []
    for k, tree in enumerate(trees, number):
        message = "Revise %s, step %d\n" % (service(i), k) if k else "Start %s\n" % service(i)
        who = "Fixture <fixture@example.test> %d +0000" % (EPOCH + 86400 * k + 60 * i)
        stream.append("commit refs/heads/main\nauthor %s\ncommitter %s\ndata %d\n%s" % (who, who, len(message), message))
        if parent and k == number:
            stream.append("from %s\n" % parent)
        stream.append("deleteall\n" + "".join(
            "M 100644 inline %s\ndata %d\n%s\n" % (path, len(text), text) for path, text in sorted(tree.items())))
    git(mirror(root, i), "-c", "fastimport.unpackLimit=1", "fast-import", "--quiet", input="".join(stream).encode())
    return git(mirror(root, i), "rev-parse", "HEAD").decode().strip()


def build(root, size):
    """Writes the config, the mirrors and the notes. Returns the first heads."""
    heads = []
    for i in range(size):
        os.makedirs(mirror(root, i))
        git(mirror(root, i), "init", "-q", "--bare", "--template=", "--object-format=sha1", "-b", "main")
        heads.append(commit(root, i, [files(i, 0, h) for h in range(HISTORY)]))
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        # The address is reserved never to exist (RFC 2606): nothing here may fetch.
        f.write(CONFIG + "".join('\n[[repo]]\nid = "%s"\nurl = "https://%s.invalid/repo.git"\nrefs = ["HEAD"]\n'
                                 % (repo_id(i), service(i)) for i in range(size)))
    folder = os.path.join(root, "vaults", "org", "decisions")
    os.makedirs(folder)
    for d in decisions(size, heads):
        with open(os.path.join(root, "vaults", "org", d.path), "w") as f:
            f.write(d.text)
    return heads


def change(root, revision, heads):
    """Commits revision `revision` of the one service that changes."""
    return commit(root, CHANGED, [files(CHANGED, revision)], heads[CHANGED], HISTORY + revision - 1)


def digest(heads):
    return hashlib.sha256("\n".join(heads).encode()).hexdigest()
