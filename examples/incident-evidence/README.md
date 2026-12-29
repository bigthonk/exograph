# How many failures are holding up the queue?

A runner reports a quota hold on twenty polls for a build. Three workers cite the
same meter while waiting for different actions. A policy check refuses
publication at the same time. Which failures need investigating, and
what is still blocked?

## Replay offline

From the repository root on Linux with Python 3.10+ and Cargo, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B examples/incident-evidence/demo.py --binary "$EXOGRAPH"
python3 -B -m unittest discover -v -s examples/incident-evidence
```

The [demo](demo.py) writes invented records in a temporary home, syncs
without fetching and starts a separate reader. Both incidents are open.

| Cause on runner | Observations | Independent origins | Impacted decisions |
| --- | ---: | ---: | --- |
| quota | 23 | 1 | build, scan, test |
| policy | 1 | 1 | publish |

The tests also replay the [continuity lift question](../../eval/continuity/README.md).
Counting each report as independent gives 3 and then 5. Using the fixture's
recorded origins gives 1 and then 2. The test supplies the incident labels.
It checks counting without a model.

## Use with the memory workflow

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to confirm
   the caller chain and scope. Read the current reports and check their
   [source lineage](../source-lineage/README.md). Choose a complete set of
   incident logs for that audience, including recoveries. Use only sources
   whose origin labels and recovery checks you trust.
2. Use dedicated Markdown notes under `sources/` like this one. The heading
   is required. Each following nonblank line is one JSON object.

```md
# Incident evidence

{"kind":"blocked","component":"runner","cause":"quota","start":10,"at":12,"origin":"meter-7","decision":"build"}
{"kind":"verified_recovery","component":"runner","cause":"quota","start":10,"at":40}
{"kind":"blocked","component":"runner","cause":"quota","start":44,"at":45,"origin":"meter-8","decision":"scan"}
```

3. Set `ROOT` to your stable, synced local root. Select each log by its exact vault
   and path. Repeat `--source VAULT NOTE` as needed. Pass `--for` in chain
   order for an agent, for example `--for person:alex --as agent:scout`.
   Local stdio trusts the asserted identity. Use a trusted binary and root.

```sh
python3 -B examples/incident-evidence/incidents.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex --source org sources/ops.md
```

4. Inspect each incident's `evidence` with `read` using the vault, note and
   one-based line range. Compare the file checksum. In the short log above
   only `scan` remains blocked. Before [proposing investigations](../exploration/README.md#use-it-between-tasks),
   consider each unambiguous incident once. Use `decisions` for impact
   and `independent_origins` for corroboration within it. Never add origin
   counts across incidents or pool different readers' results. This reader
   calls only `status` and `read`. It does not write notes, dispatch work,
   rank proposals or authorize retries.

## Reading the answer

- Use nonnegative integer times on one shared clock. `start` is the recorded
  onset, `at` the time of the block or verified recovery. Group only exact
  matches of component, cause and onset across the selected logs. Each
  blocked line contributes one observation. Give every poll and retelling
  of one original observation the same `origin`. Use stable decision IDs
  for the affected actions. Labels are case sensitive, printable strings
  of 1–128 characters without surrounding whitespace. Optional `text` is
  ignored. The reader cannot establish cause, verify labels or detect
  undisclosed copying.
- A verified recovery closes that interval at `at` (exclusive). Record a
  new start for a subsequent outage. An open interval continues until a
  verified recovery appears. Silence and estimates cannot clear a hold.
  Overlapping intervals for one component and cause, conflicting recovery
  times, orphan recoveries and blocks at or after their own recovery give
  `ambiguous`. A late block cannot extend an interval beyond its last
  verified recovery. Keep ambiguous decisions under review. With complete input,
  `blocked` lists decisions from unambiguous open incidents only.
- Exit 0 means all selected notes were available and unambiguous. A log
  with just the heading records no incidents. Exit 1 means ambiguity or
  incomplete input. When `complete` is false, `blocked` is null and all
  incident states and counts describe only visible evidence. A denied,
  missing, malformed, truncated or checksum-mismatched note contributes
  nothing, even if its first rows were valid. Duplicate selections count
  once. A failed session or changed reach can withhold the whole answer.
- Keep the report within the reader's audience. The server enforces reach.
  Each note gets one read of up to 2,000 lines in a 120-second session.
  Reads have no shared snapshot. Repeat after changes. Omitted logs,
  stale records and unrelated blockers outside the selection are invisible.
  No result establishes that an action is safe to start.
