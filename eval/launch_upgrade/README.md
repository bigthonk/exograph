# The upgrade of someone who already uses Exograph

The question: can a person with a memory made by the published 0.1.0 upgrade to a packaged
candidate, be interrupted on the way, and go back, without losing or doubling a note and
without losing a setting of their AI clients?

[recipe.md](recipe.md) is the answer for that person. `run.py` takes its commands out of that
file and runs them as they stand, with both released archives, on invented data.

## Run it

Python 3.9 or later, git, and an archive of each version for this computer. Nothing is
installed and no model is called. From the repository's root:

```sh
gh release download v0.1.0 -R bigthonk/exograph -D target/launch-upgrade/original
gh run download <run of release.yml> -R bigthonk/exograph -D target/launch-upgrade/candidate
```

Each folder must hold the archive, `install.sh` and `SHA256SUMS` side by side. Move them up if
the download put them in folders of their own. Then:

```sh
python3 eval/launch_upgrade/run_test.py
python3 eval/launch_upgrade/run.py --name <the candidate's name, as in its archives> \
  --release target/launch-upgrade/candidate --original target/launch-upgrade/original
python3 eval/launch_upgrade/run_test.py --name <name> \
  --release target/launch-upgrade/candidate --original target/launch-upgrade/original
```

The first takes a second and needs no archive. The second is the drill. It prints its report as
JSON and ends with 1 if anything is wrong. The third plants nine faults in the candidate, and
each must fail the drill for its own reason. It also makes the first try of each cut-off write
too late, and the drill must then make another, but fail when the line is lost, is not what was
asked for or goes to another note, or when the server had ended by itself. The last two take
about 30 seconds each on an idle computer, and minutes on a busy one. `TMPDIR` on a memory disk
makes them faster.

A run that fails prints, for each group of checks that failed, what it had reached: every phase,
every point at which a program was killed and what was on disk then. Keep that output: it is
what explains the failure.

`--browser <folder>` also opens the upgraded memory in Chromium and leaves two pictures there.
It needs Node, `npm ci` in `ui/` and Playwright's `chromium-headless-shell`.

## It never touches your own memory

Each group of checks has a home of its own in a temporary folder, and the environment holds
only `HOME`, `PATH`, `USER`, `TMPDIR` and a git setting. `claude` and `codex` are
[stand-ins](stub.py), and the real ones are not on its `PATH`. `curl` is one too:
it serves the two releases from disk and refuses every other address.

## What it checks

The old memory is made by 0.1.0 alone: `init` for four clients, notes by two of them, a file
by hand, a decision that a person corrected, a line that cites code which changed since, links,
an index, and settings the person changed in three of the four clients.

| | Must hold |
|---|---|
| Upgrade (steps 1 to 3) | Each step changes only the files it says. 16 answers (search, notes, provenance, links, history, code) equal those of 0.1.0, apart from scores, times and who indexes |
| Clients | Each starts by its own entry and acts as itself. The lines they write are there once. A client of 0.1.0 that was left open does no harm |
| Web UI | The same answers, and the map has the notes and links |
| `init` | Again, for one client, over the person's own entries, over a file with comments, and after an `init` that was killed: no entry changes |
| Interrupted | The installer; the first index, killed at 12 points; 12 writes, killed around their answer; `sync` and a client, each killed while it writes the refs of its copy of the repository; a repository that cannot be read for a while. The next start mends it, with no line lost or doubled |
| Back (steps 4 and 5) | 0.1.0 reads what the candidate wrote. The backup gives the first day's answers, and the later lines are in the folder set aside |
| The recipe itself | Steps typed twice, too early, offline or with a wrong name stop, say why and change nothing. All five work on a memory behind a link |

To kill the first index at a chosen point, the drill lets the program run in very short turns
and looks at the files while it stands still. On a busy computer a turn can still go past the
point, to the end of the index. Then it tries again, at least 20 times and for at least two
minutes. A program that ends by itself on the way, or is not there after two minutes, is a
fault and gets no other try.

A write has to be cut off before the first index is whole as well, and now and then its answer
takes longer than that: on GitHub's arm64 Linux machine it came 205 and 478 ms after the start in 2
of 150 tries, and an index took 107 to 141. The line of such a write must be there once like any
other, and then the drill makes another try, within the same limits. The report has the number of
tries. A server that ends by itself is a fault here too.

Two controls run each time: `init` of 0.1.0 does overwrite Codex's entry, and the check must see
it; and a linked settings file does become a plain file, as the recipe says.

## Result

2026-12-25, Linux x86-64: **pass**, for `v0.1.0` (program `sha256:abf15d65…`) and
`v0.1.0-dev.cb3afc6018bc` (program `sha256:16685de6…`, from release run 51815718677). All nine
planted faults were caught. On `v0.1.0-dev.57d5d5685eea` Chromium showed the correction, the
replaced line, the link and the map. `v0.1.0-dev.d4fd6344209d` fails: it never gets over a sync
that was killed while it wrote the refs (#822). Before the drill aimed at that moment, it hit it
by chance in about half of its runs on macOS Intel.

## Limits

- The clients are stand-ins. Their manners were compared with Claude Code 2.1.354 and Codex
  0.179.0 in empty homes, on one point only: what `mcp add` does when the name is taken.
- 600 small files and one local repository. It says nothing about the speed of a large first
  index, nor about a remote behind a login.
- A kill is not a power cut, and only Linux x86-64 and macOS Intel were run for this page. The
  recipe [lists the rest](recipe.md#limits).
- A sync that fails once is tried again by the program after `poll_seconds`: 90 by default, 30 in
  the drill. The drill waits up to two minutes and names the failure in its report, so read the
  report of a slow run.
