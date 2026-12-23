# Resume a project

You are taking over Pear with no chat history. Which queue did the team
choose? Can you increase the cache now? What should you try first?

Use a build with the [web UI](../../ui/README.md) embedded. From the
repository root, start on a disposable copy of the invented project.

```sh
(cd ui && npm ci && npm run build)
cargo build --locked --features ui
root=$(mktemp -d)
cp -R examples/resume/fixture/. "$root"
target/debug/exograph sync --root "$root" --no-fetch
target/debug/exograph ui --root "$root" --as person:alice
```

Open the printed link. In Atlas, select **Pear** in **org**, then open
Inspector. Choose **Resume**. Review the Markdown, edit it if needed and
choose **Copy Markdown**. If the browser blocks clipboard access, select
and copy the text by hand. Paste only what the recipient may see.

The team chose a local queue for each shop. Doubling the cache is Scout's
inference. The stated next action is to rehearse an offline import. The
offline duration is still open. The importer's file is pinned to an invented
revision, so its drift is unresolved. Select a cited line in Inspector to
check its author and evidence in **Why this line**.

## What gets copied

- One project means the exact vault and note open in Inspector. The date
  follows Inspector. Resume uses its complete detailed read, makes no extra
  calls and never writes to the vault. It does not follow links, include
  source bodies or consult the writer's session. An unavailable source is
  marked. The heading identifies the note revision. Each item cites a line
  number and ID, writer, provenance and available evidence.
- For a mixed note, **Limit to text** keeps only observations whose body
  contains that text, ignoring case and line pointers. Ordinary wiki links
  still match. The draft includes your filter text. A correction using other
  words may be filtered out. The replaced line stays out too.
- Inspect the default 4096-byte draft or set a budget of 256 to 65536 UTF-8
  bytes. Complete items fit in priority order, starting with actions and
  decisions. A smaller item can fit after a larger one is skipped. The report
  names the kinds left out for space and counts excluded observations and
  unresolved items before packing. The size counts the
  entire draft, including that report. It measures clipboard text, not the
  server's response or model tokens.
- Edits are local to this view. The byte count updates as you type. Reset
  the draft to apply the generation rules again. Review citations and counts
  after editing. Changing the note, revision or date discards edits.

## Reading the record

Only dated, stated `next`, `todo` and `follow-up` lines can supply actions.
The draft also takes decisions, questions, rejected alternatives and code
anchors. Other stated categories such as facts and rules are omitted unless
anchored or flagged for review. Guesses in any category are unconfirmed.
Resume keeps the original provenance even after an endorsement. It does
not use endorsements to confirm a replacement. Questions, objections,
guesses, unverified replacements and lines needing review count as
unresolved. A stated decision can cite the question that prompted it with
`[[Note Title#^line_id]]`. Resume marks that question as cited even after
the decision changes. A citation alone does not close the question.
An objection in this note marks its target disputed even when
the filter hides the objection. It follows corrections in this note until
the objection itself ends or is replaced by a stated line.

A dated, stated `supersedes` with resolved pointers is a correction.
If only guesses or replacements outside this note could have replaced a
line, Resume marks the replacement unverified. It keeps objections open.
A historical view still excludes text outside the displayed validity range.
Dates and replacement links come from the server. The client does not infer
agreement, resolve conflicting prose or search other notes for objections.
Use [current-answer](../current-answer/) for a question across records.

Run the [cold clipboard evaluation](../../eval/resume.md) with Python 3,
the UI dependencies and Playwright Chromium installed. The journey requires
the independent handoff check to pass for both Juniper and seed 414. It
opens the rebuilt Juniper note in a fresh browser session.
The cost check can also run separately.

```sh
(cd ui && npm test -- resume && npm run e2e -- resume.e2e.ts)
python3 eval/context_cost/run.py --binary target/debug/exograph --revision "$(git rev-parse --short HEAD)"
```
