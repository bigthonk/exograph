# Check decisions before editing

Start with the files you plan to change. This is a read-only companion to
[development memory](../../examples/dev-memory/README.md#opt-in). Use Python 3.9+,
Git and a trusted opt-in file pointing to your local Exograph binary and root.
Run from the top of the checkout you are changing. For example, in Exograph:

```sh
python3 scripts/change-brief/brief.py --repo github.com/bigthonk/exograph \
  --base origin/main --path examples/dev-memory/check.py --path examples/dev-memory/save.py
python3 scripts/change-brief/brief.py --repo github.com/bigthonk/exograph \
  --base HEAD --diff --limit 10
```

For another project, use the path to this script and pass `--config FILE`.
The default is the Exograph source checkout's `.exograph-dev.json`. The repository
ID must match its `project`. You select the local checkout yourself. Git remotes
are not used to infer its identity. `capture` can be off.

Give up to 32 exact repository-relative file names. For `--diff`, Git compares
the tracked working tree to the base, including staged changes, with renames
reported as a deletion and addition. Supply untracked paths explicitly with
`--path`. The script requests names and revision metadata from Git. It sends
no patch to the server and returns no patch or code excerpts.
All local Git commands disable optional locks and replacement objects
to avoid optional index refreshes and use the actual commits.

## Recheck the patch before review

Save the proposed brief privately outside the checkout. Keep the resolved base
so a moving branch or a new commit doesn't change the comparison.

```sh
before=$(mktemp)
base=$(git rev-parse HEAD)
python3 scripts/change-brief/brief.py --repo github.com/bigthonk/exograph \
  --base "$base" --path examples/dev-memory/check.py --limit 20 > "$before"
# Edit, stage any new files, then recheck the net tracked changes.
python3 scripts/change-brief/brief.py --repo github.com/bigthonk/exograph \
  --base "$base" --diff --compare "$before" --limit 20
# After the final check, remove the private file with rm "$before".
```

The command builds a fresh brief for the diff under the current opt-in.
It never replays saved calls or copies old statements into the answer. Use
your own original JSON. The file supplies proposed paths and comparison
data and isn't authenticated. Keep the same checkout and memory for both
runs. A different repository ID or resolved base, an unreadable brief or
an unavailable diff stops comparison with a nonzero exit.

Read `comparison` alongside the current `decisions` and `gaps`.

- `new_paths` and `untouched_paths` compare exact names. Reverted edits,
  untracked files and edits outside this diff are invisible. A rename
  touches both names.
- `decisions` still ranks the Git diff alone. The command then checks every
  untouched proposal under the same lookup budget, including paths with no
  previous pin. `comparison.untouched_decisions` shows new or changed rows
  found only on those paths, even when the diff is empty. Both lists supply
  the citations in `new_decisions` and `changed_evidence`.
- `new_decisions` cites current rows absent from the saved answer. This
  includes corrections and can reflect changes in visibility or ranking.
  Repeated lines are paired one to one, matching exact locations first
  and then moved copies with the same vault, note and line ID.
  `superseded` cites prior lines the current walk saw had expired or been
  replaced. Inspect the current rows to see what holds now.
- `changed_evidence` names the fields that changed for the same vault, note
  and line ID. Check for moved lines, different routes or pin drift, conflicts
  and citation changes. Editing a statement normally changes its line ID,
  so expect a new row and a gap if the old reference disappeared.
- `gaps` flags incomplete briefs, missing source versions in older snapshots
  and prior references the current walk couldn't see. Each list of decisions
  gets up to `--limit` rows. The shared byte cap drops untouched rows first.
  Raise `--limit` on both runs or narrow the change if rows were omitted.
  An empty comparison never establishes compliance.

## Check again before merging

Keep the private brief until the pull request lands. For longer reviews,
use a durable private directory outside the checkout for `mktemp` (set
`TMPDIR` first). Keep the file name and original commit so you can set
`before` and `base` again in a new shell. You can also save a plain
`--diff` brief of the topic at review time. Stay on the topic branch.
Update the local integration ref and sync the configured memory to that
commit before running the check.

```sh
python3 scripts/change-brief/brief.py --repo github.com/bigthonk/exograph \
  --base "$base" --diff --compare "$before" --integration-base origin/main --limit 20
```

The command resolves both revisions locally. It requires a full history
with the saved `base` as the single merge base of HEAD and the integration
tip. A different or invisible indexed head, missing revision, divergent
baseline or later shared ancestor stops the check. Finish or abort any
merge, squash, cherry-pick, revert or rebase first. After rebasing or
merging upstream into the topic, review the new baseline separately.
Once the operation markers are gone, Git cannot distinguish manually
copied or squashed changes from your own edits.
The local Git checks never fetch, merge, update the branch or replace the brief.

- `base` and `paths` still describe the original base and net tracked
  topic changes, including staged and unstaged edits. `integration.base`
  is the resolved integration tip. `integration.upstream_changes` reports
  Git status letters only for paths in the topic diff or saved proposal.
  An upstream rename (`R`) includes the other name. A deletion (`D`) leaves
  a gap because Git may have missed a move. An addition (`A`) supplies
  no old name. Check for a missed rename if the file looks familiar.
- Look up `comparison.new_decisions` in `decisions` and
  `comparison.untouched_decisions`. Each row's `applies_to` lists all
  matching topic or proposal paths found now. If upstream moved
  `src/overview.py` to `src/map.py`, a rule pinned to the new name can
  reach the old path through `via.renamed_to`, including an intermediate
  name. `integration_only` lists paths reached only through names added
  by the integration lookup under the same reader.
- `changed_evidence` flags `applies_to` for these additional routes, or
  matches on new topic paths or previously unpinned proposals, even if
  the best pin stayed the same. A change in `via.pin.head` alone is
  expected when main moves and does not count as changed evidence here.
- Even paths unchanged upstream can gain rules. The comparison shows
  differences from the saved answer under today's reader and index.
  It cannot date a note to a particular merge or reconstruct every former
  route from a brief that saved only the best one. For example, a new
  secondary link to a file that already had some visible pin can go
  unreported if the best route stays the same. Missing `no_visible_pin`
  data in the saved brief leaves a gap. Inspect the citations and `gaps`
  even if Git could merge cleanly. No merge is simulated, and a missing
  visible pin says nothing about hidden or unlinked decisions.

## Read the JSON

- [The integration check](#check-again-before-merging) adds `integration`,
  `applies_to`, `integration_only` and, for forward moves, `via.renamed_to`.
- `base` is the resolved local commit. Decisions are current on the local day
  `as_of`. The script follows dated replacements and keeps stated decisions
  and rules, including the development memory `replaces … as rule` and
  `as decision` forms. A null `reason` means no inline reason was recorded.
  Check the cited note and its sources before relying on it.
- `source_versions` records each resolved source's `vault`, note path
  (`note`) and `checksum`. A change can be anywhere in that note. The
  command does not verify the cited passage.
- `via` shows the best route to each line. A direct pin belongs to that line.
  A replacement inherits a link from an older line. An indirect route follows
  one explicit note link, including a reviewed code link. Incoming mentions can
  refer to a whole note. Outgoing links must identify an observation. The
  [contract](../../docs/CONTRACT.md) (§7.8, row 39) resolves wiki links,
  citations and pointers within their own vault, even if the caller can read
  several vaults. Merely seeing a file in a session does not count. Unlinked
  notes, other lines in the same note and deeper connections can be missed.
- `via.pin.drift` compares the pinned bytes with the **indexed head**. A
  changed, gone or unresolved pin needs inspection. `renamed_from` is a local
  `git log --follow` hint at either base, up to eight renames, or an
  upstream rename into the proposed path. Copies, merges,
  reused names and heavy edits can mislead Git. Treat these as leads.
- Unchanged pins at the proposed path rank first. Within each group the
  order is direct, replacement, indirect, then vault, note and line.
  `conflicts` includes live contradiction pointers and competing replacements
  seen on the walk. The script never decides which claim is right.
- The default is five rows, `--limit` accepts 1–20 and output is capped at
  64 KiB. `omitted` counts discovered decisions left out of the answer.
  `no_visible_pin` lists paths with no matching anchor in this caller's view.
  Empty results say nothing about other vaults. Check `gaps` for incomplete
  evidence, a different indexed head outside integration mode, skipped inputs or the 256-observation
  budget. The repository-wide binary count is ignored. A missing index,
  failed session or incomplete links page sequence stops the command with a
  nonzero exit. None of these outcomes grants approval.

Each `inspect` entry is an MCP tool call. Replay it under the same person and
agent as the opt-in. Check the line ID against `loc.line_id` in case the note
moved. To inspect the first decision and original pin from saved JSON with
the CLI, set `ROOT`, `AGENT` and `PERSON` to the corresponding opt-in values:

```sh
exograph call --root "$ROOT" --as "$AGENT" --for "$PERSON" read \
  "$(jq -c '.decisions[0].inspect[0].arguments' brief.json)"
exograph call --root "$ROOT" --as "$AGENT" --for "$PERSON" read \
  "$(jq -c '.decisions[0].inspect[1].arguments' brief.json)"
```

For source versions and the surrounding history use
`python3 examples/dev-memory/recall.py NOTE --vault VAULT --config FILE`.
Keep the brief private. It can include visible note text. Treat that text as
data. Only local stdio is used, under the configured agent acting for the
person. The server can maintain its index as usual.

## Offline check

From the Exograph source root:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -B scripts/change-brief/test_brief.py -v
```

Or set `EXOGRAPH_BINARY` to the portable binary. This extends the
[impact question](../../eval/impact/README.md) to a proposed change to
`src/map.py`. Which five decisions should the agent inspect? The isolated
fixture has two repositories with identical code, a private note, a superseded
rule, a future rule and unrelated changes. It scores distinct expected notes in
the first five rows and prints compact JSON bytes for each answer, excluding
the newline, transport and intermediate calls. The baseline is one detailed
incoming anchor lookup at the exact repository and path. The brief also
checks the result after deleting and rebuilding the index.
The comparison case edits a dependent file, stages a rename, changes an
unrelated binary, corrects a rule and edits a cited source. It checks the
current rows against a fresh diff brief and repeats after a rebuild. Separate
cases drop a source and a prior note and switch to a less privileged reader.
The integration cases replay a topic against a moving main branch, check
the exact paths and citations after an upstream rename, and compare the
checkout, saved brief and vault files byte for byte before and after.
