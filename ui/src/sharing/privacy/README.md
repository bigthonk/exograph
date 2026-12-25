# Graph export boundary

Can a reader tell whether another team's inaccessible notes exist from the
export, or recognize the hub of a project with its labels removed? This applies
the [vault outside the caller's reach](../../../../eval/session.py) check in
`access` to a public preview. Run `npm test -- src/sharing/privacy` from `ui/`.
The fixtures are invented. On `57d5d5685` the test alone fails to import the boundary.

## Local use

```ts
import { buildGraphExport, type ExportRequest } from './privacy';

function preview(
  viewer: ExportRequest['viewer'],
  selection: ExportRequest['selection'],
  confirmed: boolean,
) {
  const model = buildGraphExport({ viewer, selection, confirmed });
  if (model === null) return null;
  return { filename: model.filename, json: JSON.stringify(model) };
}
```

Keep the request local. Use the current session state and the same viewer's
server-filtered Atlas notes. Supply one row per (vault, path). If two rows
disagree, leave confirmation off and rebuild the selection from the current
view. Set each row's `selected` from the person's explicit choice and `visible`
from the current view after filtering. Confirm only once the data and
permissions are current and the person approves this selection.
Leave confirmation off for stale, partial, loading or ambiguous views. Never
take permissions, flags or notes from a share link. This pure function cannot
authenticate a session or detect revocation on its own. Recheck before saving
and discard the preview on changes. A null result means no artifact, with no
fallback to a screenshot or raw data.

Only selected, visible notes in `session.vaults.read` count. A single such
note marked `cut`, under `sources/` or with an invalid path cancels the entire
export. An explicit `false` for either flag excludes the row. Otherwise,
missing or ambiguous flags on a readable note stop the export.

Count each path once per vault, drop vaults below ten notes, then pool the rest.
The threshold of ten limits disclosure from small groups. It cannot guarantee
anonymity.
No other groups, links (even common ones), dates, identifiers or layout data
enter the model. All selections in the same band produce the same bytes.
Even a band can identify a project in context. Comparing overlapping selections
or successive exports may reveal threshold crossings. Avoid repeated probes
and sensitive comparisons. Copies outlive access changes.

## Renderer contract

Pass only the returned `GraphExport` to a local renderer. Show `summary` and
`warning` in the accessible preview. Draw `marks` evenly spaced points on a
ring, connecting neighbours and closing the loop. These marks stand for a size
band. Use a static illustration, keyboard-operable
controls and an explicit download action. Use `filename` for JSON and a fixed
name per other format. Omit extra metadata. Never join back to the scene, seed
from private data, use source text in captions or errors, log, or upload.
The boundary performs no rendering, file access, storage or network calls.
