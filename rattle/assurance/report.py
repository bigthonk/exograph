#!/usr/bin/env python3
"""Print a local Markdown report of the recorded memory guarantees."""

import argparse
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

RATTLE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("native_check", RATTLE / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

REPO = "https://github.com/bigthonk/exograph"
REVISION = "6f237a48849f7f5d64165c9940e45452145b93eb"
COMPILER = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
CRATES = ("exo_notes_gate", "exo_notes", "exo_graph")
EXE = "exograph.exe" if os.name == "nt" else "exograph"
RELEASE = "original Rust v0.1.0 at `a7041dd5e16ea144b6397e6aa8dd697a7ef82b04`"
NATIVE = "1ffff06189573468bb1710f7d0123ee303800434633794ac33baefd526a0d82f"
# Hash the executable inside each distribution archive, then the two Bazel binaries.
BINARIES = {
    "d31f88c73edb766f257e0177c9f33525765fc6400a56cf40e9bb03dac544f3db": RELEASE + " (arm64 macOS)",
    "931feb9a30717cf06bcd668daaf018c32564a547edc349485e1b058a1f4beecc": RELEASE + " (arm64 Linux)",
    "346952e42494de96909d46cc0b4ca60dae410d8dae2577023ef1870e8735c5ee": RELEASE + " (x86-64 macOS)",
    "abf15d659a15d1d9b1616184bea069a106bc51f355e37213202c110a7b93bfad": RELEASE + " (x86-64 Linux)",
    NATIVE: f"native Rattle (//rt/crates/exograph:exograph_rt) at `{REVISION}`",
    "780a15448529a8a3a84eff1e4345db1a9c69eea4b141731a9b6f380957970bcb":
        f"Rust dialect built by Rattle (//rust/crates/exograph:exograph) at `{REVISION}`",
}


def digest(path):
    sha = hashlib.sha256()
    if not path.is_file():
        raise ValueError("expected a regular binary file")
    with path.open("rb") as binary:
        for chunk in iter(lambda: binary.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def identify(path):
    if path is None:
        return "Binary unknown. No exograph on PATH. Use --binary to select a file."
    fingerprint = digest(path)
    match = BINARIES.get(fingerprint)
    if match:
        result = f"Matches the recorded build of {match}."
        if fingerprint == NATIVE:
            result += " This build depends on the three libraries below. The proofs cover only their contracts."
        else:
            result += " None of the native proofs below apply to this binary."
    else:
        result = "Build and revision unknown."
        for folder, kind in [(RATTLE.parent, "portable Rust")]:
            for profile in ("debug", "release"):
                candidate = folder / "target" / profile / EXE
                try:
                    location = f"the default {kind} Cargo {profile} output location (hint only)."
                    if path.samefile(candidate):
                        result += f" This is the file at {location}"
                    elif candidate.is_file() and digest(candidate) == fingerprint:
                        result += f" Same bytes as the file at {location}"
                except OSError:
                    # A missing or unreadable optional hint cannot identify the selected file.
                    continue
    return f"{result} SHA-256 `{fingerprint}`."


@lru_cache(None)
def original(path):
    """Read from local history. Never silently substitute HEAD for a measured build."""
    result = subprocess.run(
        ["git", "show", f"{REVISION}:rattle/{path}"], cwd=RATTLE.parent,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1"), capture_output=True, encoding="utf-8",
    )
    if result.returncode:
        raise ValueError(f"need {path} in local history. For a shallow clone try git fetch origin {REVISION}")
    return result.stdout


def versions(path):
    # Paths in the report and its permalinks belong to the measured revision.
    base, rel = path.split("/", 1)
    if base not in ("rt", "rust"):
        raise ValueError(f"invalid evidence path {path}")
    folder = {"rt": RATTLE, "rust": RATTLE.parent}[base]
    file = (folder / rel).resolve()
    if not file.is_relative_to(folder) or Path(path).is_absolute() or ".." in Path(path).parts:
        raise ValueError(f"invalid evidence path {path}")
    return {"checkout": file.read_text(encoding="utf-8"), REVISION: original(path)}


def link(label, path, anchor, *, test=False):
    """Check the local reference too, but link to the measured revision's line."""
    lines = {}
    for version, text in versions(path).items():
        # Prose in NOTES may be rewrapped. Code references start a line.
        pattern = r"^[ \t]*" + re.escape(anchor)
        if path.endswith(".md"):
            pattern = r"\s+".join(map(re.escape, anchor.split()))
        matches = list(re.finditer(pattern, text, re.M))
        if len(matches) != 1:
            raise ValueError(f"{version}: expected one {anchor!r} in {path}")
        start = matches[0].start()
        if test:
            attrs = []
            for line in reversed(text[:start].splitlines()):
                line = line.strip()
                if not line or line.startswith("//"):
                    continue
                if not line.startswith("#["):
                    break
                attrs.append(line)
            if "#[test]" not in attrs or set(attrs) - {"#[test]", "#[partial]", "#[unconfined]"}:
                raise ValueError(f"{version}: check test attributes for {anchor} in {path}")
        lines[version] = text.count("\n", 0, start) + 1
    line = lines[REVISION]
    view = "?plain=1" if path.endswith(".md") else ""
    return f"[{label}]({REPO}/blob/{REVISION}/rattle/{path}{view}#L{line})"


def issue(number):
    return f"[#{number}]({REPO}/issues/{number})"


def example(label, path, name):
    return link(label, path, f"fn {name}()", test=True)


def dependencies(crate, kind, required):
    """Check the two steps of the actual dependency path, excluding test_deps."""
    path = f"rt/crates/{crate}/BUILD.bazel"
    for version, text in versions(path).items():
        prefix = "rattle" if version == "checkout" else "rt"
        labels = {f"//{prefix}/crates/{name}:{name}_rt" for name in required}
        rules = [kw for rule, kw in check.rules(text)
                 if rule == kind and kw.get("name") == crate + "_rt"]
        deps = rules[0].get("deps") if len(rules) == 1 else None
        if not isinstance(deps, list) or not labels.issubset(deps):
            raise ValueError(f"{version}: check native dependencies in {path}")
    return link(crate + "_rt", path, f'name = "{crate}_rt"')


def targets(crate):
    root = f"rt/crates/{crate}"
    library = f"//rattle/crates/{crate}:{crate}_rt"
    test = library + "_test"
    problems = check.check_crate(crate)
    if problems:
        raise ValueError("\n".join(problems))
    actual, tests = check.targets(crate)
    if actual != library or test not in tests:
        raise ValueError(f"expected {library} and {test}")
    build = link(f"`{library}`", root + "/BUILD.bazel", f'name = "{crate}_rt"')
    run = link(f"`{test}`", root + "/BUILD.bazel", f'name = "{crate}_rt_test"')
    return f"| `{crate}` | {build} | {run} |"


def guarantees():
    gate = "rt/crates/exo_notes_gate/"
    notes = "rt/crates/exo_notes/"
    graph = "rt/crates/exo_graph/"
    twin = "rust/crates/exo_notes/src/tests/"
    listing = link("Gate::notes", gate + "src/gate.rt", "pub fn notes(&self, vault:")
    note = link("NoteOf", gate + "specs/Lib.antt", "NoteOf g id v =")
    visible = link("Visible", gate + "specs/Lib.antt", "Visible g v =")
    empty = link("all", gate + "specs/Lib.antt", "all _ [] = ⊤")
    page = link("Ranking::page", gate + "src/search.rt", "pub fn page(&self, gate:")
    hit = link("HitOf", gate + "specs/Lib.antt", "HitOf g h =")
    seal = link("Index::seal", notes + "src/rows.rt", "pub fn seal(parts: Parts)")
    fits = link("fits", notes + "src/rows.rt", "ghost fits:")
    trip = link("round_trip", graph + "src/codec.rt", "pub(crate) fn round_trip(graph:")
    complete = link("decode", graph + "src/codec.rt", "pub fn decode(bytes:")
    proof = link("proof", graph + "proofs/Complete.antt", "pub codec-decode-returns-clause-complete ")
    mutation = link("recorded experiment", graph + "NOTES.md", "exactly 7 edges")
    gate_test = example("both gates", gate + "src/tests.rt", "both_gates_show_the_same_rows")
    page_test = example("pages", gate + "src/tests/search.rt", "searches_are_the_twins")
    seal_test = example("index bytes", notes + "src/differential.rt", "whole_indexes_round_trip_against_the_twin")
    graph_test = example("graphs", graph + "src/tests.rt", "a_graph_survives_encoding_and_decoding")
    visibility = example("vault answers", twin + "visibility.rs",
                         "a_caller_gets_what_the_vaults_it_reads_give_and_nothing_else")
    index = example("index round trip", twin + "props.rs", "an_index_goes_through_bytes_unchanged")
    codec = example("graph round trip", "rust/crates/exo_graph/src/tests.rs", "a_graph_survives_encoding_and_decoding")

    binary = dependencies("exograph", "rattle_binary", ["exo_tools"])
    tools = dependencies("exo_tools", "rattle_library", CRATES)
    rows = "\n".join(targets(crate) for crate in CRATES)
    return f"""## Recorded results at [{REVISION}]({REPO}/commit/{REVISION})

The native {binary} target depends on {tools}, which depends on all three
libraries below. The contracts apply only to those libraries. They give no end-to-end guarantee
about a server, installed package, access configuration or individual vault.
No native proof is attributed to unknown binaries, original Rust releases, Cargo
builds or the Rust dialect.
The checks below ran on x86-64 Linux with Bazel 9.3.1 and Rattle checkout
`{COMPILER}`. This report checks references only. It runs no proofs or tests.

| Question | Native proof at this revision | Native differential test | Cargo test of Rust twin | Boundary at this revision |
|---|---|---|---|---|
| Can a listing return another vault's note? | {listing} proves {note} for every result. The row belongs to the requested vault and that vault is {visible} under the supplied read list. | {gate_test} | {visibility} | Assumes the caller supplied the right snapshot and reach. Authentication is outside this claim. |
| Does it list every eligible note? | **Open.** {listing} uses {empty}, which also holds for an empty list. | {gate_test} | {visibility} | Membership in both directions for one admitted vault {issue(429)}. No search completeness claim. |
| Does a page include every eligible hit? | **Open.** {page} proves {hit} for each hit on success, relative to the supplied gate. It can skip rows. | {page_test} | No direct paging test cited | Ordered eligible slice and meaning of more {issue(433)}. Ranking is separate. |
| Does sealing preserve the rows? | **Open.** {seal} is total and the {fits} invariant bounds row counts. No equality with the supplied parts on success. | {seal_test} | {index} | Row preservation {issue(430)} excludes eight derived offsets and four orders. Rejection rules and the active notes codec round trip also remain open. |
| Does a saved code graph round trip? | {trip} proves decode(encode(g)) = Ok(g) for every native Graph satisfying its invariant, via {complete} completeness and its {proof}. | {graph_test} | {codec} | This concerns in-memory graph bytes. It says nothing about disk durability, note indexes or whether the linker chose the right edges. |

**After this build**, [PR #524]({REPO}/pull/524) closed {issue(429)}.
Its stronger listing contract covers every matching row of one admitted
vault in the sealed snapshot. That proof does not transfer to this build.

### Evidence and reproduction

The proved build and each test target below passed. Bazel reused cached build
actions. The three test targets also passed with test result caching disabled.
From the repository root, use `bazel build` and `bazel test` with the respective labels.

| Crate | Proved build | Test run |
|---|---|---|
{rows}

In `rattle/rust/`, `cargo test --locked -p exo_notes -p exo_graph` passed
(48 notes tests and 61 graph tests).
Both test columns exercise examples. Passing them cannot establish a universal
claim. Native proofs assume the checked contracts, Rattle and AnTT toolchain,
target model and sufficient resources. For per-build records see {issue(432)}.

**Failed mutation.** In a separate {mutation}, forcing {complete} to return
an Edges error for exactly seven edges left its complete obligation unproved.
A valid graph can have that count. The proof must rule out every early error
on its encoding. See {issue(431)} for reproduction work. This report does
not apply the mutation.
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=shutil.which("exograph"),
                        help="file to fingerprint without executing (default exograph on PATH)")
    args = parser.parse_args()
    try:
        text = guarantees()
        binary = identify(args.binary)
    except (OSError, ValueError, SyntaxError) as error:
        parser.error(str(error))
    print(f"# Memory guarantees\n\n{binary}\n\n{text}")


if __name__ == "__main__":
    main()
