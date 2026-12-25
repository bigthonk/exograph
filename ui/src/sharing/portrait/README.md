# Graph portraits

Can I print one illustrative graph or compare two at the same scale without
including any input text in the files? The test in `portrait.test.ts` checks
what the viewer can read and what the SVG contains. The browser example also
checks the PNG pixels, dimensions and chunk types.

## Render the examples

From `ui/` with the repository lockfile, run the following commands. The example
was tested on Node 24.15.0, the minimum Node 24 release accepted by the locked
jsdom package.

```sh
npm ci
npx playwright install chromium-headless-shell
npm test -- src/sharing/portrait
node src/sharing/portrait/print.mjs
```

Open the files in `target/portraits/` at the repository root. The script bundles
only the fictional example and renderer in memory and runs Chromium offline.
Each print has an opaque PNG, an SVG with the same geometry and a plain text
summary. Select the physical size in the print dialog. At 300 pixels per inch,

| Example    | Paper | Pixels      | Inches  |
| ---------- | ----- | ----------- | ------- |
| `snapshot` | light | 2400 × 3000 | 8 × 10  |
| `pair`     | dark  | 4800 × 3000 | 16 × 10 |

## Use the renderer

```ts
import { renderPortrait, type PortraitSnapshot } from './index';

const before: PortraitSnapshot = {
  source: 'fictional',
  nodes: [{ key: 'bud' }],
  edges: [],
};
const after: PortraitSnapshot = {
  source: 'fictional',
  nodes: [...before.nodes, { key: 'leaf' }],
  edges: [{ from: 'bud', to: 'leaf' }],
};

const single = renderPortrait({ snapshot: after });
const pair = renderPortrait({ before, after }, 'dark');
pair.paint(canvas); // dedicated HTML canvas, role=img with the summary as its name
const png = await pair.png(); // Blob
const svg = new Blob([single.svg], { type: 'image/svg+xml' });
```

Keep `summary` with either file as its text alternative. The preview is static.
The caller supplies keyboard-accessible controls, checks permissions before
preview and save, and disposes of the preview and files on revocation. Nothing
here fetches, stores or downloads a graph.

Use only invented inputs or a **previously sanitized public selection**.
The source tag declares what the caller supplied. The renderer cannot establish
permission or make topology safe. Even counts, connections and overlap can
identify a project. Never pass a live listing. Give each node a distinct,
nonempty synthetic key and reuse it only for the same public node in both
frames. Keys break ties but never appear as text. Labels and metadata are
ignored. The only lettering is fixed captions and counts. Generic local fonts
can differ across machines.

Each frame accepts up to 2,048 nodes and 16,384 input edges. Larger frames
throw before drawing. Links are undirected and counted once per distinct
pair. Self-links and edges with either endpoint missing from that frame are
omitted. The layout ranks nodes by distinct neighbours in the union, then
places them on one spiral, with a centred arrangement for up to four nodes.
Dot size follows each node's link count up to a cap. The cap falls as the union
grows to keep dots apart. At 1,702 nodes and above, all linked nodes have the
same size. Dense curves can overlap. Both panels use the same ink opacity based on
the denser frame, so even a single link can look faint beside a dense print.
Positions match within a pair. A separately rendered snapshot can have a
different ordering and spacing.
