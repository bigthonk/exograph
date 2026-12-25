#!/usr/bin/env python3
"""Does the Cargo binary list a vault as the proved native listing does?

Writes synthetic roots, serves each with a real binary, lists every vault for every
caller and compares the answers with the fixture in both directions. Then breaks a real
answer in known ways and checks that each fault is found. With `--faults` it also builds
faulty binaries and judges those. Prints the report; `PASS` or `FAIL` goes to standard
error. README.md says what the report means. Python standard library, git and Cargo; no
model, no key, no network but the loopback address.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

import checker
import clauses
import fixtures

REPO = Path(__file__).resolve().parents[2]
BUILD = ["cargo", "build", "--locked", "--manifest-path", "rattle/rust/Cargo.toml", "-p", "exograph"]
# What a build reads: the workspace, the toolchain pin and Cargo's settings, if any.
INPUTS = ["rattle/rust", "rust-toolchain.toml", "rust-toolchain", ".cargo", "rattle/.cargo"]
MOST_PAGES = 50

# One edit each in a copy of rattle/rust: (what it does, file, old text, new text, the kinds
# that must be among those reported).
FAULTS = (
    ("no change", None, "", "", set()),
    ("a vault's first note is left out", "exo_notes/src/gate.rs",
     "for id in first..end {", "for id in (first + 1).min(end)..end {", {"missing"}),
    ("the next vault's first note is listed too", "exo_notes/src/gate.rs",
     "for id in first..end {",
     "for id in first..(end + 1).min(self.gate.index.notes().len() as u32) {", {"hidden"}),
    ("the gate admits every vault", "exo_notes/src/gate.rs",
     "Ok(id) => reach.can_read(&id),", "Ok(id) => reach.can_read(&id) || true,", {"hidden"}),
    ("the graph route takes any vault's name", "exo_tools/src/graph.rs",
     "if readable.iter().any(|id| id == vault) {",
     "if readable.iter().any(|id| id == vault) || true {", {"served"}),
)


def output(*command, **options):
    options = {"cwd": REPO, **options}
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True,
                          **options).stdout.strip()


def source_state():
    """HEAD, the tree of rattle/rust in it, and what differs from it in the inputs."""
    return (output("git", "rev-parse", "HEAD"), output("git", "rev-parse", "HEAD:rattle/rust"),
            output("git", "status", "--porcelain", "--untracked-files=all", "--", *INPUTS))


def build_environment(**changes):
    """The environment without what chooses another compiler or other settings for it, so
    that the recorded command and compiler are those used."""
    chosen = re.compile(r"RUSTC\w*|RUSTFLAGS|RUSTUP_TOOLCHAIN|CARGO_ENCODED_RUSTFLAGS|CARGO_INCREMENTAL"
                        r"|CARGO_(BUILD|PROFILE|UNSTABLE)_\w+|CARGO_TARGET_(?!DIR$)\w+")
    env = {**os.environ, **changes}
    return {k: v for k, v in env.items() if v is not None and not chosen.fullmatch(k)}


def cargo(directory, **options):
    """Builds in a checkout, or a copy of what it needs, and returns the executable."""
    lines = output(*BUILD, "--message-format=json", cwd=directory,
                   env=build_environment(**options)).splitlines()
    made = [m["executable"] for m in map(json.loads, lines)
            if m.get("reason") == "compiler-artifact" and m["target"]["name"] == "exograph"
            and m.get("executable")]
    if len(made) != 1:
        raise RuntimeError(f"cargo named {len(made)} executables")
    return made[0]


def build():
    """Builds the binary and returns it with the revision it was built from."""
    before = source_state()
    binary = cargo(REPO)
    if source_state() != before:
        raise RuntimeError("the sources changed during the build")
    revision, tree, changes = before
    return binary, {
        "Source revision": f"`{revision}`" + (", **with uncommitted changes**" if changes else ""),
        "`rattle/rust` tree": f"`{tree}`" + (" at that revision" if changes else ""),
        "Built with": f"`{' '.join(BUILD)}`, "
                      f"{output('rustc', '--version', env=build_environment())}. Compiler and profile "
                      "settings in the environment were left out; those of a Cargo config file "
                      "outside the repository would not show here",
    }


# ---- one server, many callers ----

class Client:
    """Asks a running server as one caller."""

    def __init__(self, address, token):
        self.address, self.token = address, token

    def ask(self, method, path, body=None):
        connection = http.client.HTTPConnection(self.address, timeout=60)
        try:
            connection.request(method, path, body and json.dumps(body), {
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read()
        finally:
            connection.close()
        if response.status != 200:
            return checker.Refusal(response.status, json.loads(body))
        answer = checker.Answer(json.loads(body))
        answer.size = len(body)
        return answer

    def overview(self):
        return self.ask("GET", "/api/graph")

    def listing(self, vault):
        return self.pages({"vault": vault}, lambda q: self.ask("GET", "/api/graph?" + urlencode(q)))

    def search(self):
        return self.pages({"query": fixtures.PHRASE, "mode": "literal", "scope": ["notes"], "limit": 200},
                          lambda q: self.ask("POST", "/api/search", q))

    @staticmethod
    def pages(query, ask):
        """Every page, or the refusal of the first."""
        pages, cursors = [], set()
        while True:
            page = ask(query)
            if isinstance(page, checker.Refusal):
                if pages:
                    raise RuntimeError(f"{query}: page {len(pages) + 1} was refused: {page.body}")
                return page
            pages.append(page)
            if not page.get("more"):
                return pages
            cursor = page.get("cursor")
            if not cursor or cursor in cursors or len(pages) == MOST_PAGES:
                raise RuntimeError(f"{query}: page {len(pages)} leads nowhere")
            cursors.add(cursor)
            query = {**query, "cursor": cursor}


def environment():
    return {k: v for k, v in os.environ.items() if not k.startswith("EXOGRAPH_")}


def exograph(binary, *args):
    return output(binary, *args, env=environment(), timeout=60, stderr=subprocess.DEVNULL)


@contextmanager
def serve(binary, directory, log):
    with open(log, "wb") as errors:
        server = subprocess.Popen([binary, "serve", "--root", directory, "--http", "127.0.0.1:0", "--ui"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=errors, env=environment())
    try:
        deadline = time.monotonic() + 30
        while True:
            found = re.search(r"http://(127\.0\.0\.1:\d+)/mcp", log.read_text(encoding="utf-8"))
            if found:
                break
            if server.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"the server did not start: {log.read_text(encoding='utf-8')}")
            time.sleep(0.02)
        yield found[1]
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def ask(binary, root, work):
    """Every answer of one root, for each caller: the overview, the search, each vault."""
    directory = work / root.name
    fixtures.write(root, directory)
    exograph(binary, "sync", "--root", directory, "--no-fetch")
    answers = {}
    with serve(binary, directory, work / f"{root.name}.log") as address:
        for caller, chain in root.callers.items():
            flags = ["--as", chain[-1]] + [a for name in chain[:-1] for a in ("--for", name)]
            issued = json.loads(exograph(binary, "credential", "issue", "--root", directory, *flags))
            client = Client(address, issued["token"])
            answers[caller, "overview"] = client.overview()
            answers[caller, "search"] = client.search()
            for vault in root.vaults:
                answers[caller, vault.id] = client.listing(vault.id)
    return answers


# ---- judging ----

def given(answer):
    return [] if isinstance(answer, checker.Refusal) else answer


def judge(root, answers):
    """What was given, and every problem as (caller, asked, kind, text)."""
    seen, problems = Counter(), []
    for caller in root.callers:
        never = answers[caller, fixtures.NEVER]
        found = {"overview": checker.check_overview(root, caller, answers[caller, "overview"]),
                 "search": checker.check_search(root, caller, answers[caller, "search"])}
        seen["callers"] += 1
        seen["overviews"] += not isinstance(answers[caller, "overview"], checker.Refusal)
        seen["searches"] += not isinstance(answers[caller, "search"], checker.Refusal)
        for page in given(answers[caller, "search"]):
            seen["search pages"] += 1
            seen["hits"] += len(page["hits"])
        seen["hits expected"] += len(root.all_expected(caller))
        for vault in root.vaults:
            answer = answers[caller, vault.id]
            expected = root.expected(caller, vault.id)
            found[vault.id] = checker.check_listing(root, caller, vault.id, answer, never)
            seen["notes expected"] += len(expected or ())
            if isinstance(answer, checker.Refusal):
                seen["refusals"] += 1
                continue
            sources, derived, _ = checker.parse(vault.id, answer)
            notes = len(sources) + sum(map(len, derived))
            seen["listings"] += 1
            seen["notes"] += notes
            seen["empty"] += not notes
            seen["paged"] += len(answer) > 1
        problems += [(f"{root.name}, {caller}", asked, kind, text)
                     for asked, here in found.items() for kind, text in here]
    return seen, problems


def judge_all(binary):
    """The verdict on each root, and the answers of `paged`."""
    with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor() as pool:
        answers = dict(zip([r.name for r in fixtures.ROOTS],
                           pool.map(lambda root: ask(binary, root, Path(directory)), fixtures.ROOTS)))
    return {r.name: judge(r, answers[r.name]) for r in fixtures.ROOTS}, answers["paged"]


def run_controls(answers):
    """Each planted fault, what must be reported, and what was."""
    root, caller, name, private = fixtures.PAGED, "alice", "org", "person/bob"
    planted = checker.controls(root, caller, name, answers[caller, name], private)
    never = answers[caller, fixtures.NEVER]
    rows = [("listing", what, wanted,
             {k for k, _ in checker.check_listing(root, caller, vault, answer, never)})
            for what, vault, answer, wanted in planted]
    hits = checker.search_controls(root, caller, answers[caller, "search"], private)
    return rows + [("search", what, wanted, {k for k, _ in checker.check_search(root, caller, pages)})
                   for what, pages, wanted in hits]


def run_faults():
    """Builds a copy of rattle/rust once for each fault and judges it. Each row: what was
    changed, the kinds that must be reported, those of the graph route, those of search."""
    judged = []
    # One copy, so that each build compiles only what an edit touches. A binary is judged
    # while the next is built.
    with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(max_workers=2) as pool:
        copy = Path(directory)
        shutil.copytree(REPO / "rattle/rust", copy / "rattle/rust", ignore=shutil.ignore_patterns("target"))
        shutil.copy(REPO / "rust-toolchain.toml", copy)
        for number, (_, name, old, new, _) in enumerate(FAULTS):
            if name:
                file = copy / "rattle/rust/crates" / name
                right = file.read_text(encoding="utf-8")
                if right.count(old) != 1:
                    raise RuntimeError(f"{name}: {old!r} stands there {right.count(old)} times")
                file.write_text(right.replace(old, new), encoding="utf-8")
            binary = shutil.copy(cargo(copy, CARGO_TARGET_DIR=None), copy / f"exograph-{number}")
            if name:
                file.write_text(right, encoding="utf-8")
            judged.append(pool.submit(judge_all, binary))
        rows = []
        for (what, _, _, _, wanted), verdict in zip(FAULTS, judged):
            problems = [p for _, found in verdict.result()[0].values() for p in found]
            rows.append((what, wanted, {k for _, a, k, _ in problems if a != "search"},
                         {k for _, a, k, _ in problems if a == "search"}))
        return rows


# ---- the report ----

def table(head, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in
                     [head, ["---"] * len(head)] + [[str(c) for c in r] for r in rows])


def proof_record():
    sources = output("git", "rev-parse", "HEAD:rattle/rt/crates")
    changed = output("git", "status", "--porcelain", "--untracked-files=all", "--", "rattle/rt/crates")
    same = sources == clauses.PROOF["sources"] and not changed
    targets = " and ".join(f"`{t}`" for t in clauses.PROOF["targets"])
    return (f"`bazel test` of {targets} passed at Exograph `{clauses.PROOF['exograph']}` with Rattle "
            f"`{clauses.PROOF['rattle']}`. This checkout has "
            + ("the same `rattle/rt/crates`." if same else
               "**another `rattle/rt/crates`, for which this evaluation has no recorded proof run.**"))


def shown(clause, problems, seen):
    """What the answers of the clause's operations showed. They hold it up only when none of
    them has a problem of any kind."""
    if not clause.shown_by:
        return "nothing"
    wrong = {}
    for _, asked, kind, _ in problems:
        operation = asked if asked in clauses.OPERATIONS else "listing"
        if operation in clause.shown_by:
            wrong.setdefault(operation, set()).add(kind)
    if wrong:
        return "**Not shown.** " + "; ".join(f"{o}: {words(kinds)}" for o, kinds in sorted(wrong.items()))
    counts = {"listing": f"{seen['notes']} notes in {seen['listings'] - seen['empty']} listings"
                         + f", and {seen['empty']} empty listings" * clause.empty,
              "overview": f"{seen['overviews']} overviews",
              "search": f"{seen['hits']} hits in {seen['searches']} searches"}
    return "Held for " + "; ".join(counts[o] for o in clause.shown_by)


def words(kinds):
    return ", ".join(sorted(kinds)) or "nothing"


def report(record, asked, planted, faults, built=True):
    seen = sum((s for s, _ in asked.values()), Counter())
    problems = [p for _, found in asked.values() for p in found]
    missed = [what for _, what, wanted, got in planted if got != wanted]
    missed += [what for what, wanted, graph, search in faults
               if not wanted <= graph | search or bool(wanted) != bool(graph | search)]
    parts = [
        "# Vault listing: proved, seen and not shown",
        "Written by `run.py`. [README.md](README.md) says how to read it.",
        ("**No proof covers this binary, which Cargo built.** " if built else
         "**This file was given, not built here. Nothing below says what built it, or whether a "
         "proof covers it.** ")
        + "\"Proved\" is about the native `Gate::notes`. \"Seen\" is what this one binary answered on "
          "three synthetic roots.",
        "## The binary", table(["", ""], record.items()),
        "## The proof", proof_record()
        + " The run found every text that `clauses.py` quotes: the contract, the definitions it "
          "names and the names of its proofs. It read no proof body and ran no proof.",
        "## Clause by clause",
        table(["Clause of `Gate::notes`", "Proved (native)", "Public operation",
               "Seen (finite examples)", "Gap"],
              [(c.id, c.proved, c.operation, shown(c, problems, seen), c.gap)
               for c in clauses.CLAUSES]),
        "What the proof takes as given:",
        table(["Assumption", "What this run checks of it"], clauses.ASSUMPTIONS),
        "## What was asked",
        table(["Root", "Holds", "Callers", "Listings", "of them empty", "of several pages",
               "Notes listed (expected)", "Refusals", "Search hits (expected)", "Search pages",
               "Problems"],
              [(root.name, root.about, s["callers"], s["listings"], s["empty"], s["paged"],
                f"{s['notes']} ({s['notes expected']})", s["refusals"],
                f"{s['hits']} ({s['hits expected']})", s["search pages"], len(found))
               for root in fixtures.ROOTS for s, found in [asked[root.name]]]),
        "A clause is held up only when no answer of its operations has a problem of any kind. "
        "Otherwise the table says \"Not shown\" and names the kinds. It does not say that the "
        "clause is broken: the fault may lie in the route, the reach or the fixture's files.",
        table(["Kind of problem", "Meaning"], checker.KINDS.items()),
        "## Does the checker notice?",
        "**Changed answers.** Each row changes what Alice was given in the `paged` root: her "
        "listing of `org`, the refusal of Bob's private vault, or her search. The counts in a "
        "listing agree with the change.",
        table(["Answer", "Change", "Must report", "Reported"],
              [(asked, what, words(wanted), words(got) + ("" if got == wanted else " **(wrong)**"))
               for asked, what, wanted, got in planted]),
        "**Faulty builds.** " + ("Each row is one edit in a copy of `rattle/rust` (`FAULTS` in `run.py`), "
                                 "built and judged like the binary above." if faults else
                                 "Not run. `--faults` runs them."),
        *([table(["Edit", "Must report", "`/api/graph`", "`search`"],
                 [(what, words(wanted), words(graph), words(search))
                  for what, wanted, graph, search in faults])] if faults else []),
        "## Result",
    ]
    if problems:
        parts.append("\n".join(f"- **{kind}** ({where}, {asked}): {text[:300]}"
                               for where, asked, kind, text in problems[:50]))
        parts.append(f"FAIL: {len(problems)} problems, of which the first 50 are above."
                     if len(problems) > 50 else f"FAIL: {len(problems)} problems.")
    if missed:
        parts.append(f"FAIL: the checker misjudged: {'; '.join(missed)}.")
    if not problems and not missed:
        parts.append("PASS on these examples. That is no proof about other vaults.")
    return "\n\n".join(parts) + "\n", not problems and not missed


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", type=Path,
                        help="judge this file instead of building one; what built it stays unknown")
    parser.add_argument("--faults", action="store_true",
                        help="also build and judge five copies of the sources, four of them faulty")
    args = parser.parse_args()
    stale = clauses.check_sources(REPO)
    if stale:
        print("The proof text changed. Read it again and update clauses.py:", *stale, "FAIL",
              sep="\n", file=sys.stderr)
        return 1
    if args.binary:
        binary = str(args.binary.resolve(strict=True))
        made = {"Source revision": "**unknown**, as is what built it: the file was given with `--binary`"}
    else:
        binary, made = build()
    digest = hashlib.sha256(Path(binary).read_bytes()).hexdigest()
    asked, paged = judge_all(binary)
    if hashlib.sha256(Path(binary).read_bytes()).hexdigest() != digest:
        raise RuntimeError("the binary changed during the run")
    record = {**made, "Binary": f"SHA-256 `{digest}`, `--version` says `{exograph(binary, '--version')}`",
              "Ran on": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
              "Commands": "<br>".join(f"`{c}`" for c in (
                  "exograph sync --root ROOT --no-fetch",
                  "exograph serve --root ROOT --http 127.0.0.1:0 --ui",
                  "exograph credential issue --root ROOT --as IDENTITY [--for IDENTITY]",
                  "GET /api/graph", "GET /api/graph?vault=V[&cursor=C]",
                  'POST /api/search {"query": "%s", "mode": "literal", "scope": ["notes"], '
                  '"limit": 200[, "cursor": C]}' % fixtures.PHRASE))}
    # An answer that is wrong already cannot carry a planted fault.
    planted = [] if asked["paged"][1] else run_controls(paged)
    text, passed = report(record, asked, planted, run_faults() if args.faults else [],
                          built=not args.binary)
    print(text, end="")
    print("PASS" if passed else "FAIL", file=sys.stderr)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
