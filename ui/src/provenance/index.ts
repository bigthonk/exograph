// How every view shows who wrote a line, for whom, on what evidence, and what replaced
// it (design spec 8.3, 11, 13.4, 13.15). The atlas, search, activity, review and the
// composers import from here, read-only; this folder belongs to the inspector stream.
//
// | Export | What it is |
// |---|---|
// | `ProvenanceChip`, `AuthorChip`, `DriftChip`, `CategoryTag`, `SupersededMark`, `PendingMark` | Chips: a word, a glyph, a colour token |
// | `ProvenanceGlyph`, `AuthorGlyph`, `DriftGlyph`, `CodeGlyph`, `CitationGlyph`, `SupersededGlyph` | The marks alone, for the atlas and dense lists |
// | `LineRow`, `LineText` | One observation line as lists show it; no links inside, so it fits a listbox option |
// | `LineagePanel` and its six sections | Author, Evidence, Time, Replacement, Cited by, Served to the session |
// | `OriginsView` | On demand: the recorded origins a line's citations lead back to, and the paths there |
// | `headline`, `meaning`, `standing`, ... | What a line's record says, in plain language (plain.ts) |
// | `CodeReader` | A code span at a commit, and the lines that cite it |
// | `inspectHref`, `inspectLineHref`, `codeReaderHref` | Where the inspector shows a line, a note or a code anchor |
// | `replacementAction`, `isDefect`, `defectReason`, `hasDrift`, `worstDrift`, ... | The shared rules, as pure functions |
// | `parseLine`, `lineBody`, `pointerText` | A raw line split into its tokens; its words including pointers; `[[Title#^id]]` |
// | `buildNote`, `rawLine`, `textByLine`, `noteTitle` | A note's rows and title from `read` answers |
// | `ComposeRequest` | What the inspector hands a composer (compose.ts) |

export {
  AuthorChip,
  CategoryTag,
  DriftChip,
  PendingMark,
  ProvenanceChip,
  SupersededMark,
} from './chips';
export {
  AuthorGlyph,
  CitationGlyph,
  CodeGlyph,
  DriftGlyph,
  ProvenanceGlyph,
  SupersededGlyph,
} from './glyphs';
export { LineRow, LineText } from './LineRow';
export { OriginsView } from './Origins';
export {
  AuthorSection,
  CitedBySection,
  EvidenceSection,
  LineagePanel,
  ReplacementSection,
  Fact,
  Facts,
  Mono,
  ServedSection,
  TimeSection,
} from './Lineage';
export { LINK, Technical } from './parts';
export {
  currentDay,
  headline,
  meaning,
  replacedLater,
  standing,
  today,
  type Standing,
} from './plain';
export { CodeReader } from './CodeReader';
export {
  CHAIN_PAGE,
  usePagedLinks,
  useReadCache,
  useReplacementChain,
  type ChainStep,
  type PagedLinks,
  type ReadCache,
  type ReplacementChain,
} from './data';
export * from './model';
export * from './note';
export * from './compose';
