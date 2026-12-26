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

## Read the JSON

- `base` is the resolved local commit. Decisions are current on the local day
  `as_of`. The script follows dated replacements and keeps stated decisions
  and rules, including the development memory `replaces … as rule` and
  `as decision` forms. A null `reason` means no inline reason was recorded.
  Check the cited note and its sources before relying on it.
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
  `git log --follow` hint at the base, up to eight renames. Copies, merges,
  reused names and heavy edits can mislead Git. Treat these as leads.
- Unchanged pins at the proposed path rank first. Within each group the
  order is direct, replacement, indirect, then vault, note and line.
  `conflicts` includes live contradiction pointers and competing replacements
  seen on the walk. The script never decides which claim is right.
- The default is five rows, `--limit` accepts 1–20 and output is capped at
  64 KiB. `omitted` counts discovered decisions left out of the answer.
  `no_visible_pin` lists paths with no matching anchor in this caller's view.
  Empty results say nothing about other vaults. Check `gaps` for incomplete
  evidence, a different indexed head, skipped inputs or the 256-observation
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
