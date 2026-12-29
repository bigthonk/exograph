# Preview import audience and metadata exposure

`examples/import/plan` (#377) tells you which Markdown files would become
searchable. Before moving a private collection into a vault with
`examples/import/apply`, this read-only report shows **who is configured to read
the destination vault** and **which private filenames and source titles** would
become newly discoverable there.

It consumes the existing version-1 plan JSON without modifying `examples/import/plan`
or `examples/import/apply`. It creates no files, acquires no locks, never copies
notes, never runs `sync`, and never broadens access.

Requires Python 3.11 or later (standard library only).

## Workflow

Run the exposure check between planning and copying:

```sh
# 1. Build and generate the existing version-1 import plan (keep plan.json private)
cargo build --locked --example import
examples/import/plan ~/private-notes ~/exograph/vaults/team/maps research > plan.json

# 2. Local preview (keep private: shows paths, filenames, source titles, and readers)
python3 examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps

# Or pipe directly from the planner without writing plan.json to disk:
examples/import/plan ~/private-notes ~/exograph/vaults/team/maps research \
  | python3 examples/import/exposure/exposure.py - ~/private-notes ~/exograph/vaults/team/maps

# 3. Count-only shareable report (no names, paths, titles, vault IDs, or hashes)
python3 examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps --shareable
python3 examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps --shareable --json

# 4. Only after reviewing the exposure, preview and apply the copy:
target/debug/examples/import-apply plan.json ~/private-notes ~/exograph/vaults/team/maps
```

Optional flags:

- `--root PATH`: specify the Exograph root holding `exograph.toml`. Without it,
  the report checks only a standard schema-2 vault layout (`<root>/vaults/org`
  or `<root>/vaults/{person,team,agent}/<name>`) and marks any vault without an
  enclosing `exograph.toml` as having an **unresolved audience**.
- `--as IDENTITY` (and repeatable `--for IDENTITY`): enforce Exograph's read
  reach rules (Contract 7.3) for a caller identity chain. If the caller cannot
  read the destination vault, the report does not read existing vault files or
  disclose vault readers, returning the same unresolved result whether the vault
  is configured for other readers or does not exist.
- `--json`: emit structured JSON instead of text (in either local or
  `--shareable` mode).

## Reading the report

### Local preview (private)

Keep local output as private as `plan.json`: it names source files, destination
paths, parsed source titles, existing destination titles, and configured readers.
Terminal text output escapes control characters and doubles backslashes.

The report separates:

- **Destination & Audience**: destination vault ID, vault kind (`person`,
  `team`, `org`, `agent`, or `unknown`), `audience_status` (`resolved` or
  `unresolved`), `audience_kind` (`personal`, `shared`, or `unresolved`), and
  known readers (`people`, direct `agents`, and `delegated_agents` whose owner
  and `ceiling` permit reading that vault kind when acting for a reader).
- **Existing Shared / Personal / Unresolved Entries**: Markdown notes already in
  the destination vault, parsed with Exograph's exact title precedence
  (frontmatter `title`, else first ATX heading outside fenced code blocks, else
  filename stem) and tagged with their relation to the plan (`vault_only`,
  `identical_in_plan`, `changed_in_plan`).
- **Proposed Additions**: `status == "copy"` files from the plan, showing
  whether each filename and title is newly discoverable compared to existing
  vault entries, plus any existing title matches.
- **Already Present** (`identical`), **Refused** (`changed`, `case_collision`,
  `blocked`), and **Excluded** (`ignored` files and directories that will not
  become searchable).
- **Unresolved Audience**: populated whenever `audience_status == "unresolved"`.
  An unknown, missing, invalid, or unrecognized reader policy is **never**
  treated as private.

### Shareable report (`--shareable`)

The shareable report contains only counts, booleans, `null` for missing data,
and fixed vocabulary status/reason codes. It omits all filenames, file paths,
subtree names, note titles, note bodies, SHA-256 checksums, vault IDs,
organisation names, team names, person names, and agent names.

### Missing data vs. negative results

| Signal | Confirmed negative result | Missing data |
| --- | --- | --- |
| Audience | `audience_status: "resolved"`, `audience_kind: "personal"`, `known_readers.people: ["person:alex"]` (or count `1`) | `audience_status: "unresolved"`, `audience_kind: "unresolved"`, `known_readers: null`, `existing_shared_entries: null` |
| Existing vault entries | `completeness.complete: true`, `existing_shared_entries: []` (count `0`) | `completeness.complete: false`, `missing_data_reasons` non-empty, `existing_shared_entries: null` when access-denied or audience-unresolved |
| Newly discoverable filenames / titles | Exact count `0` (or `false` per file) when vault scan is complete and all planned files match their plan checksums | `null` when vault scan is incomplete/denied or a planned source file changed (`stale_plan`), disappeared, or could not be read |

## Limitations

- **Static local check only**: reflects `exograph.toml` and disk state at the
  moment you run it. Later edits to `exograph.toml` (adding a person or agent to
  a team or organisation) change who can read shared vaults.
- **Local access rules are not an OS lock**: on a local machine, anyone who can
  read the vault directory on disk can read imported files regardless of
  `exograph.toml`.
- **Hosted credentials are not inspected**: the report never reads
  `credentials/` or tokens. If `[hosted]` or `credentials/` is present, review
  active credentials separately with `exograph credential list`.
- **No body scanning**: only note titles and plan metadata are read; note bodies
  are never printed, and secrets inside note text are not scanned here.
- **Re-check before copying**: files can change between planning, exposure
  preview, and `import-apply`. A source file whose size or SHA-256 no longer
  matches the plan is flagged as `stale_plan` (missing data); re-run
  `examples/import/plan` before copying.
- **No symlink traversal**: collection, vault, and root paths must be plain
  directories without symlink components, and symlinks inside either tree are
  never followed.

## Verify

Run the colocated test suite (synthetic fixtures in isolated temporary
directories; no network, credentials, or paid model calls):

```sh
python3 -m unittest discover -s examples/import/exposure -v
```

To also run the end-to-end integration tests against `examples/import/plan`,
build the planner first:

```sh
cargo build --locked --example import
python3 -m unittest discover -s examples/import/exposure -v
```
