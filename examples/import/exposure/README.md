# Preview import audience and metadata exposure

`examples/import/plan` (#377) tells you which Markdown files would become
searchable. Before moving a private collection into a vault with
`examples/import/apply`, this read-only report shows **who is configured to read
the destination vault** and **which private filenames and source titles** would
become newly discoverable there.

It consumes the existing version-1 plan JSON without modifying `examples/import/plan`
or `examples/import/apply`. It creates no destination or collection files,
acquires no locks, never copies notes, never runs `sync`, and never broadens
access. Pass `-B` (`python3 -B`) when running from a writable checkout if you
also want Python to skip writing `__pycache__/` bytecode next to the scripts.

Requires Python 3.11 or later on a POSIX system (Linux or macOS; standard
library only, using descriptor-relative filesystem operations).

## Workflow

Run the exposure check between planning and copying:

```sh
# 1. Build the existing planner and copy examples
cargo build --locked --manifest-path examples/import/Cargo.toml --examples

# 2. Local preview directly from the planner (no plan file written to disk; keep output private)
examples/import/plan ~/private-notes ~/exograph/vaults/team/maps research \
  | python3 -B examples/import/exposure/exposure.py - ~/private-notes ~/exograph/vaults/team/maps

# Or save a fresh private plan file with owner-only permissions (0600) to reuse for preview and apply:
rm -f plan.json && (umask 077 && set -C && examples/import/plan ~/private-notes ~/exograph/vaults/team/maps research > plan.json)
python3 -B examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps

# 3. Count-only shareable report (no names, paths, titles, vault IDs, or hashes)
python3 -B examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps --shareable
python3 -B examples/import/exposure/exposure.py plan.json ~/private-notes ~/exograph/vaults/team/maps --shareable --json

# 4. Only after reviewing the exposure, preview and apply the copy:
examples/import/target/debug/examples/import-apply plan.json ~/private-notes ~/exograph/vaults/team/maps
```

Optional flags:

- `--root PATH`: specify the Exograph root holding `exograph.toml`. Without it,
  the report checks only a standard schema-2 vault layout (`<root>/vaults/org`
  or `<root>/vaults/{person,team,agent}/<name>`) and marks any vault without an
  enclosing `exograph.toml` as having an **unresolved audience**.
- `--as IDENTITY` (and repeatable `--for IDENTITY`): enforce Exograph's read
  reach rules (Contract 7.3) for a caller identity chain before inspecting the
  destination directory. If the caller cannot read the destination vault, the
  report does not inspect the destination directory, suppresses destination-derived
  plan metadata (conflicts, existing matches, ambiguous titles), and returns the
  same unresolved result whether the vault is configured for other readers or
  does not exist on disk. The collection is held to the same reach, one folder
  at a time from the top: inside this root it must lie in a vault that the
  caller reads, no folder between the root and the collection may be a root of
  its own (one that holds an `exograph.toml`), and below the vault each folder
  must be one the server reads (no leading dot, no backslash). A vault that the
  caller reads does not answer for a second root or a hidden folder inside it,
  however deep. A collection in the `vaults/` of another root is not the
  caller's either, and one outside every root is. Every refusal is the same
  answer, byte for byte (`source_not_in_caller_reach`), and so is the one for a
  collection that cannot be opened: the walk stops before the first folder that
  is not the caller's, opens and lists nothing inside it, and does not say
  whether a folder exists. A planned file that goes into the `vaults/` of a
  root inside the collection keeps its row and loses its title, and where the
  collection lies in a vault of this root, so does a file below any folder that
  the collection itself could not have been. Without `--as` the report reads
  what the person running it can read, as `examples/import/plan` does.
- `--json`: emit structured JSON instead of text (in either local or
  `--shareable` mode).

Write every flag out in full. A shortened flag such as `--share` is refused, and
no error after any spelling of `--shareable` repeats an argument.

## Reading the report

### Local preview (private)

Keep local output as private as `plan.json`: it names source files, destination
paths, parsed source titles, existing destination titles, and configured readers.
Terminal text output escapes control characters and doubles backslashes across
all user- and plan-derived strings.

The report separates:

- **Destination & Audience**: destination vault ID, vault kind (`person`,
  `team`, `org`, `agent`, or `unknown`), `audience_status` (`resolved` or
  `unresolved`), `audience_kind` (`personal`, `shared`, or `unresolved`), and
  known readers (`people`, direct `agents`, and `delegated_agents` whose owner
  and `ceiling` permit reading that vault kind when acting for a reader).
- **Existing Shared / Personal / Unresolved Entries**: Markdown notes already in
  the destination vault, parsed with Exograph's title precedence (frontmatter
  `title`, else first ATX heading outside fenced code blocks, else filename
  stem) and tagged with their relation to the plan (`vault_only`,
  `identical_in_plan`, `changed_in_plan`). When a vault scan is incomplete,
  complete totals are reported as `null` and the readable subset is separated
  under `observed_existing_entries`.
- **Proposed Additions**, **Already Present**, and **Refused**: files are
  bucketed using their recomputed live classification against the authorized
  destination vault (`copy` -> Proposed Additions, `identical` -> Already
  Present, `changed`/`case_collision`/`blocked` -> Refused), never by untrusted
  statuses or reason strings from a stale or foreign-vault plan. Any
  disagreement with the plan's recorded status, existing comparison, refusal
  reason, or title ambiguity groups marks `stale_destination_plan`. Proposed
  Additions show whether each filename and exact title is newly discoverable
  compared to existing vault entries, plus exact title matches and separate
  case-insensitive title matches (since Exograph resolves exact spellings
  uniquely before falling back to case-insensitive title lookup).
- **Excluded**: `ignored` files and directories that will not become searchable.
- **Unresolved Audience**: populated whenever `audience_status == "unresolved"`.
  An unknown, missing, invalid, or unrecognized reader policy is **never**
  treated as private. Neither is a vault whose root lies in the `vaults/` of
  another Exograph root (`enclosing_root`): the readers of that outer vault
  read the files too, and its `exograph.toml` is not the one this report was
  given. With `--as`, such a root authorizes nobody and the vault is not read.

### Shareable report (`--shareable`)

The shareable report contains only counts, booleans, `null` for missing data,
and fixed vocabulary status/reason codes. It omits all filenames, file paths,
subtree names, note titles, note bodies, SHA-256 checksums, vault IDs,
organisation names, team names, person names, and agent names — including on
`stderr` when inputs are invalid.

### Missing data vs. negative results

`completeness` covers the full exposure assessment (audience resolution, vault
inventory, source verification, and plan freshness):

| Signal | Confirmed negative result | Missing data |
| --- | --- | --- |
| Audience | `completeness.complete: true`, `audience_status: "resolved"`, `audience_kind: "personal"`, `known_readers.people: ["person:alex"]` (or count `1`) | `completeness.complete: false` (`unresolved_audience`), `audience_status: "unresolved"`, `audience_kind: "unresolved"`, `known_readers: null`, `existing_shared_entries: null`, `existing_personal_entries: null`, `proposed_additions_shared: null`, `proposed_additions_personal: null` |
| Existing vault entries | `completeness.complete: true`, `existing_shared_entries: []` (count `0`) | `completeness.complete: false`, `existing_vault_entries: null` and `existing_shared_entries: null` when access-denied or scan-incomplete (`observed_existing_entries` holds the partial readable subset on incomplete scans) |
| Newly discoverable filenames / titles | Exact count `0` (or `false` per file) when vault scan is complete, destination matches plan, and all planned source files match their plan checksums | `null` when vault scan is incomplete/denied, destination drifted (`stale_destination_plan`), or a planned source file changed (`stale_plan`), disappeared, or could not be read |
| Refusals the planner would make | `refused` rows carry the status and reason recomputed on the live vault | A name with a character that this Python's Unicode tables do not know, next to a name it might fold onto, is listed under `refused` as `blocked` with `unicode_fold_uncertain`, and the counts of additions are `null`: the planner's newer tables may refuse the pair or copy it. A note in the vault whose absolute path reaches the system's path limit is `unreadable`, as it is for the planner, and makes the scan incomplete |
| Ambiguous title groups | `0` when `ambiguous_titles` is present and matches the live vault with no collisions | `null` when `ambiguous_titles` is absent from the plan (`missing_ambiguous_titles`), destination drifted (`stale_destination_plan`), or access is denied |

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
- **Full bytes are read locally; bodies are omitted from output**: the script
  reads complete note files (up to 8 MiB each) locally to verify plan SHA-256
  checksums and parse frontmatter/heading titles. Note bodies are never printed
  and are not scanned for secrets.
- **Re-check before copying**: files can change between planning, exposure
  preview, and `import-apply`. A source file whose size or SHA-256 no longer
  matches the plan is flagged as `stale_plan`, and observable destination drift
  relative to the version-1 plan (changed file statuses, new obstructions or
  spelling collisions, and live title-ambiguity mismatches) is flagged as
  `stale_destination_plan`. Because version-1 plans do not record destination
  checksums for `changed` entries or unrelated notes, re-editing an already-
  `changed` file while preserving its title is not observable from the plan
  alone; always re-run `examples/import/plan` before copying.
- **A vault that cannot be listed is an error, not an empty vault**: if the
  vault directory cannot be listed, or its listing gives nothing but an error,
  the report stops with exit status 2 as the planner does, instead of comparing
  the plan with nothing.
- **`--as` refuses more than the server does**: a second root in a visible
  folder of a vault is refused with everything below it, although the outer
  root serves those notes to the vault's readers. A refusal means "not shown
  to be the caller's", never "nobody else can read it".
- **No symlink traversal or parent traversal**: `..` segments are rejected for
  plan, collection, vault, and root paths; plan files, collection, and root
  directories are opened step-by-step with `O_DIRECTORY | O_NOFOLLOW` /
  `O_NOFOLLOW`, authorized vaults are opened relative to the same `root_fd`
  used to read `exograph.toml` with descriptor-based exact spelling checks, and
  symlinks inside either tree are never followed.

## Verify

Run the colocated test suite (synthetic fixtures in isolated temporary
directories; no network, credentials, or paid model calls). Every child
process gets an empty home of its own, a fixed Git identity and configuration,
and none of your environment:

```sh
python3 -B -m unittest discover -s examples/import/exposure -v
```

To also run the real planner integration and Rust differential parity tests
(checking exact title parsing and access reach against the Rust `exograph`
binary and `examples/import/plan`):

```sh
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
cargo build --locked --manifest-path Cargo.toml -p exograph
python3 -B -m unittest discover -s examples/import/exposure -v
```

With the same two builds, `eval/import_exposure.py` asks the question this
report answers: who could read the names and titles of a folder once it is in a
vault? It asks the report before anything is copied, for a personal vault, a
team vault, a folder with no reader policy and a root inside another root's
team vault. Then it copies the folder by hand and asks the real server as each
identity. The last line is PASS or FAIL.

```sh
python3 -B eval/import_exposure.py
```
