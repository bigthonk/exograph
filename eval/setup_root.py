#!/usr/bin/env python3
"""Builds the evaluation root: config, invented vaults, and the first sync.

    python3 eval/setup_root.py <root> [--mirrors <other root>]
                                      [--binary target/release/exograph]

Python standard library only. The corpus is the eight public repositories listed in
docs/EVAL.md, fetched over https by `exograph sync` (system git).

The Rattle build of `rattle/` cannot clone or fetch yet (issue #7): with `--binary`
naming it, pass `--mirrors` with a root that the reference binary built. When the first
sync clones nothing because the binary cannot (its report says a repository "has no
mirror yet" although fetching was on), the script stops and says so.

The root is of config schema 2 (docs/CONTRACT.md, section 7): vaults per scope and a
caller with an identity.

    vaults/team/tooling   a copy of fixtures/vault plus four invented notes whose
                          `code://` anchors are pinned to real commits of the mirrors:
                          the head at set-up time (no drift), and a fixed commit from
                          before 2023 (drifted or gone)
    vaults/team/firmware  one invented note, in a team the session's caller is not in
    vaults/person/alex    not made here: the session's first write to it creates it

The caller of the session is `person:alex > agent:claude-code` (`CALLER` below).

`--mirrors <other root>` copies the mirrors of a root built before instead of cloning,
and indexes them without fetching: the second root has the same heads and is built
without the network.

The script prints one JSON object with the wall time of the first sync.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)

# (repository id, licence as stated in the repository, language, a commit on the
# first-parent chain from before 2023-01-01)
CORPUS = [
    ("github.com/BurntSushi/memchr", "Unlicense OR MIT", "Rust", "8037d11b4357b0f07be2bb66dc2659d9cf28ad32"),
    ("github.com/BurntSushi/aho-corasick", "Unlicense OR MIT", "Rust", "7e231db4b4ac192ebc674078f2b03cd37b9ed5b9"),
    ("github.com/pallets/click", "BSD-3-Clause", "Python", "5e75fe7f9c1b820d71f482599cd6996523332d06"),
    ("github.com/spf13/pflag", "BSD-3-Clause", "Go", "d5e0c0615acee7028e1e2740a11102313be88de1"),
    ("github.com/spf13/cobra", "Apache-2.0", "Go", "bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5"),
    ("github.com/sindresorhus/ky", "MIT", "TypeScript", "b322f7cddb6c9a1687a1775224cd0690bd406a95"),
    ("github.com/google/gson", "Apache-2.0", "Java", "1a2170b99c9d293e825bf8f511b191196326ea03"),
    ("github.com/DaveGamble/cJSON", "MIT", "C", "b45f48e600671feade0b6bd65d1c69de7899f2be"),
]
OLD = {repo: commit for repo, _, _, commit in CORPUS}



# Who the session is, as `exograph serve` flags, and where the notes it reads live.
CALLER = ["--as", "agent:claude-code", "--for", "person:alex"]
NOTES_VAULT = "team/tooling"
VAULT_DIR = os.path.join("vaults", "team", "tooling")
# A vault the caller does not reach, and a word only its note holds.
OTHER_VAULT = "team/firmware"
OTHER_NOTE = "decisions/firmware-json-budget.md"
OTHER_WORD = "quokkabudget"


def config():
    lines = ['schema       = 2', 'organisation = "example"', '']
    for repo, _, _, _ in CORPUS:
        lines += ['[[repo]]', 'url  = "https://%s.git"' % repo, 'refs = ["HEAD"]', '']
    lines += ['[people.alex]', 'teams = ["tooling"]', '',
              '[people.priya]', 'teams = ["tooling", "firmware"]', '',
              '[people.sam]', 'teams = ["firmware"]', '',
              '[agents.claude-code]', 'kind  = "ai"', 'owner = "person:alex"', '']
    lines += ['[legacy]', 'claude = "ai"', 'alex   = "human"', '']
    return "\n".join(lines)


def other_note():
    """The note of the vault the session's caller does not reach."""
    return (
        "---\ntitle: Firmware JSON Budget\ntype: decision\nauthor: sam\n---\n# Firmware JSON Budget\n\n"
        "## Observations\n\n"
        "- [rule] The firmware parser keeps its %s under 4 KiB of heap #stated (by:sam 2026-11-20) "
        "(unsourced - owner fiat, firmware review 2026-11-20) (2026-11-20)\n" % OTHER_WORD
    )


def mirror_of(root, repo):
    return os.path.join(root, "mirrors", repo + ".git")


def head_of(root, repo):
    return subprocess.check_output(["git", "-C", mirror_of(root, repo), "rev-parse", "HEAD"], text=True).strip()


def not_cloned(root):
    """The repositories of the corpus that have no mirror under `root`."""
    return [repo for repo, _, _, _ in CORPUS if not os.path.isfile(os.path.join(mirror_of(root, repo), "HEAD"))]


# The error of a repository that `sync` did not try to clone: the reference's under
# `--no-fetch`, and the Rattle build's always (rattle/crates/exo_tools/src/sync.rs).
NO_MIRROR_YET = "has no mirror yet"


def not_tried(report):
    """The repositories that a fetching sync reports as never cloned, not as failed."""
    repos = report.get("repos", []) if isinstance(report, dict) else []
    return [r.get("repo", "?") for r in repos if isinstance(r, dict) and NO_MIRROR_YET in str(r.get("error", ""))]


NOT_CLONED = (
    "sync made no mirror of %s. A binary that cannot clone, such as the Rattle build of "
    "rattle/ (issue #7), needs the mirrors of a root the reference binary built: run this "
    "script again with --mirrors <that root>."
)


def notes(root):
    """The invented notes: path -> text."""
    head = {repo: head_of(root, repo) for repo, _, _, _ in CORPUS}

    def at_head(repo, rest):
        return "code://%s/%s@%s" % (repo, rest, head[repo])

    def at_old(repo, rest):
        return "code://%s/%s@%s" % (repo, rest, OLD[repo])

    memchr, aho = "github.com/BurntSushi/memchr", "github.com/BurntSushi/aho-corasick"
    click, pflag, cobra = "github.com/pallets/click", "github.com/spf13/pflag", "github.com/spf13/cobra"
    ky, gson, cjson = "github.com/sindresorhus/ky", "github.com/google/gson", "github.com/DaveGamble/cJSON"
    source = (
        "---\ntitle: Tooling review 2026-11-18\ntype: meeting\n---\n# Tooling review 2026-11-18\n\n"
        "m1 Alex: which of our command line tools still parse flags by hand?\n"
        "m2 Priya: none; the Go ones use cobra, and cobra takes its flags from pflag.\n"
        "m3 Alex: and the search service?\n"
        "m4 Priya: aho-corasick for the pattern sets, which leans on memchr for the prefilter.\n"
        "m5 Sam: the JSON side is gson on the JVM and cJSON in the firmware.\n"
    )
    search_stack = (
        "---\ntitle: Search Stack\ntype: project\nauthor: claude\n---\n# Search Stack\n\n"
        "How the invented search service finds bytes. See [[CLI Tooling]].\n\n"
        "## Observations\n\n"
        "- [fact] Multi-pattern search enters at %s #inferred (by:claude 2026-11-19) src:[[Tooling review 2026-11-18]] @m4 (2026-11-18)\n"
        "- [fact] The packed searcher has its own iterator %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [fact] The prefilter was first read in %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [fact] The crate root documented the three search routines at %s #stated (by:claude 2026-11-19) (2026-11-19)\n"
        "- [note] memchr was read whole at %s (by:claude 2026-11-19)\n"
        "- [fact] aho-corasick declares its memchr requirement in %s #stated (by:claude 2026-11-19) src:[[Tooling review 2026-11-18]] @m4 (2026-11-18)\n"
        "\n## Relations\n\n- depends_on [[CLI Tooling]]\n- discussed_in [[Tooling review 2026-11-18]]\n"
    ) % (
        at_head(aho, "src/ahocorasick.rs#AhoCorasick.find_iter"),
        at_head(aho, "src/packed/api.rs#Searcher.find_iter"),
        at_old(aho, "src/prefilter.rs"),
        at_old(memchr, "src/lib.rs#L1-L40"),
        "code://%s@%s" % (memchr, OLD[memchr]),
        at_head(aho, "Cargo.toml"),
    )
    cli = (
        "---\ntitle: CLI Tooling\ntype: project\nauthor: claude\n---\n# CLI Tooling\n\n"
        "## Observations\n\n"
        "- [fact] Every Go tool starts in %s #stated (by:claude 2026-11-19) src:[[Tooling review 2026-11-18]] @m2 (2026-11-18)\n"
        "- [fact] Flags are held by %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [fact] An older reading of the flag set %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [fact] The Python tools dispatch through %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [rule] New tools take their flags from pflag, never from the standard library #stated (by:alex 2026-11-18) (unsourced - owner fiat, tooling review 2026-11-18) (2026-11-18)\n"
        "- [idea] The HTTP client could move to %s #hunch (by:claude 2026-11-20) (2026-11-20)\n"
        "\n## Relations\n\n- discussed_in [[Tooling review 2026-11-18]]\n"
    ) % (
        at_head(cobra, "command.go#Command.Execute"),
        at_head(pflag, "flag.go#FlagSet"),
        at_old(pflag, "flag.go#FlagSet"),
        at_head(click, "src/click/core.py#Command.invoke"),
        at_head(ky, "source/core/Ky.ts#Ky"),
    )
    json_note = (
        "---\ntitle: JSON Handling\ntype: decision\nauthor: claude\n---\n# JSON Handling\n\n"
        "## Observations\n\n"
        "- [fact] The JVM services serialise through %s #stated (by:claude 2026-11-19) src:[[Tooling review 2026-11-18]] @m5 (2026-11-18)\n"
        "- [fact] The firmware parses with %s #stated (by:claude 2026-11-19) src:[[Tooling review 2026-11-18]] @m5 (2026-11-18)\n"
        "- [fact] The parser's entry was read earlier at %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "- [fact] The header's version block %s #inferred (by:claude 2026-11-19) (2026-11-19)\n"
        "\n## Relations\n\n- relates_to [[CLI Tooling]]\n"
    ) % (
        at_head(gson, "gson/src/main/java/com/google/gson/Gson.java#Gson.toJson"),
        at_head(cjson, "cJSON.c#cJSON_Parse"),
        at_old(cjson, "cJSON.c#cJSON_Parse"),
        at_head(cjson, "cJSON.h#L80-L90"),
    )
    return {
        "sources/meetings/tooling-review-2026-11-18.md": source,
        "projects/search-stack.md": search_stack,
        "projects/cli-tooling.md": cli,
        "decisions/json-handling.md": json_note,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "release", "exograph"))
    parser.add_argument("--mirrors", help="a root built before: copy its mirrors instead of cloning")
    args = parser.parse_args()
    root = os.path.abspath(args.root)

    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(config())
    vault = os.path.join(root, VAULT_DIR)
    if not os.path.isdir(vault):
        os.makedirs(os.path.dirname(vault), exist_ok=True)
        shutil.copytree(os.path.join(REPO_ROOT, "fixtures", "vault"), vault)
    other = os.path.join(root, "vaults", OTHER_VAULT, OTHER_NOTE)
    os.makedirs(os.path.dirname(other), exist_ok=True)
    with open(other, "w") as f:
        f.write(other_note())

    sync = [args.binary, "sync", "--root", root]
    if args.mirrors:
        source = os.path.join(os.path.abspath(args.mirrors), "mirrors")
        if not os.path.isdir(os.path.join(root, "mirrors")):
            shutil.copytree(source, os.path.join(root, "mirrors"), symlinks=True)
        sync.append("--no-fetch")
    start = time.perf_counter()
    done = subprocess.run(sync, stdout=subprocess.PIPE, text=True)
    first = time.perf_counter() - start
    try:
        report = json.loads(done.stdout)
    except ValueError:
        report = None
    if not args.mirrors and not_tried(report):
        sys.exit(NOT_CLONED % ", ".join(not_tried(report)))
    if done.returncode != 0 or not isinstance(report, dict) or not report.get("ok"):
        sys.exit("sync failed (exit %d): %s" % (done.returncode, done.stdout[:2000]))
    missing = [] if args.mirrors else not_cloned(root)
    if missing:
        sys.exit(NOT_CLONED % ", ".join(missing))

    for path, text in notes(root).items():
        full = os.path.join(vault, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
    start = time.perf_counter()
    subprocess.check_output([args.binary, "sync", "--root", root, "--no-fetch"])
    second = time.perf_counter() - start
    print(json.dumps({"root": root, "cloned": not args.mirrors,
                      "first_sync_seconds": round(first, 2),
                      "sync_after_notes_seconds": round(second, 2)}))


if __name__ == "__main__":
    main()
