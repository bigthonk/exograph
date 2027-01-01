// Local reconstruction of the Exograph release for the Welcome correction walkthrough (#973).
// Nothing here comes from a real vault, server call, write session, storage or recent list.

export interface SampleLine {
  id: string;
  date: string;
  text: string;
  author: string;
  authorKind: 'human' | 'ai';
  tag: 'stated' | 'inferred';
  sourceTitle: string;
  sourcePath: string;
  sourceExcerpt: string;
  meta: string;
}

export interface SampleProject {
  projectName: string;
  vaultLabel: string;
  decisionPath: string;
  question: string;
  oldLine: SampleLine;
  correctionLine: SampleLine;
  dependentNote: {
    title: string;
    path: string;
    relation: string;
    beforeGuidance: string;
    afterGuidance: string;
  };
  missingRecordNote: {
    heading: string;
    summary: string;
    detail: string;
  };
}

export const SAMPLE_PROJECT: SampleProject = {
  projectName: 'Exograph',
  vaultLabel: 'sample/exograph-builds (local sample only)',
  decisionPath: 'builds/package.md',
  question: 'Which build shipped in Exograph 0.2.0?',
  oldLine: {
    id: 'l1',
    date: '2026-12-25',
    text: 'The download uses the SQLite build.',
    author: 'Assistant',
    authorKind: 'ai',
    tag: 'inferred',
    sourceTitle: 'Root manifest',
    sourcePath: 'sources/root-manifest.md',
    sourceExcerpt:
      'The root Cargo.toml at tag v0.2.0 still names version 0.1.0 and lists rusqlite.',
    meta: 'Assistant · Inferred · Root manifest',
  },
  correctionLine: {
    id: 'l2',
    date: '2026-12-31',
    text: 'Exograph 0.2.0 shipped the portable Rust build.',
    author: 'Maintainer',
    authorKind: 'human',
    tag: 'stated',
    sourceTitle: 'Release notes',
    sourcePath: 'sources/release-notes.md',
    sourceExcerpt:
      'The v0.2.0 release notes identify the portable Rust rewrite. Pull request 1555 moved that build to the repository root on December 31.',
    meta: 'Maintainer · Stated · Release notes',
  },
  dependentNote: {
    title: 'Release test plan',
    path: 'checks/release.md',
    relation: 'depends_on',
    beforeGuidance: 'Test the root package at the v0.2.0 tag.',
    afterGuidance: 'Test the portable binary from the release archive.',
  },
  missingRecordNote: {
    heading: 'What remains unknown',
    summary: 'The release notes give no speed comparison.',
    detail: 'To know which build is faster, run both on the same workload.',
  },
};

export interface WalkthroughSnapshot {
  corrected: boolean;
  keptGuess: boolean;
  followed: boolean;
  inspected: boolean;
}

export interface TextAlternativeBlock {
  heading: string;
  items: readonly string[];
}

/**
 * Plain-text representation of the current walkthrough state. Reflects only what the reader
 * has revealed so far, so no later step leaks before it is taken or after a reset.
 */
export function buildTextAlternative(state: WalkthroughSnapshot): readonly TextAlternativeBlock[] {
  const { oldLine, correctionLine, dependentNote, missingRecordNote } = SAMPLE_PROJECT;
  const blocks: TextAlternativeBlock[] = [
    {
      heading: 'Sample scope',
      items: [
        `Project: ${SAMPLE_PROJECT.projectName} (${SAMPLE_PROJECT.vaultLabel}).`,
        `Decision note: ${SAMPLE_PROJECT.decisionPath} — ${SAMPLE_PROJECT.question}`,
        'Isolation: Disposable local data only. No reads, writes, storage or recent items are touched.',
      ],
    },
    {
      heading: 'Current state of the decision',
      items: state.corrected
        ? [
            `Active answer (${correctionLine.id}, ${correctionLine.date}): ${correctionLine.text}`,
            `Provenance: ${correctionLine.author} (${correctionLine.authorKind}), ${correctionLine.tag}, cites ${correctionLine.sourceTitle} (${correctionLine.sourcePath}).`,
            `Relationship: ${correctionLine.id} supersedes ${oldLine.id}.`,
            `Earlier answer (${oldLine.id}, ${oldLine.date}, marked superseded): ${oldLine.text}`,
            `Earlier provenance: ${oldLine.author} (${oldLine.authorKind}), ${oldLine.tag}, cites ${oldLine.sourceTitle} (${oldLine.sourcePath}).`,
          ]
        : [
            `Unverified answer (${oldLine.id}, ${oldLine.date}): ${oldLine.text}`,
            `Provenance: ${oldLine.author} (${oldLine.authorKind}), ${oldLine.tag}, cites ${oldLine.sourceTitle} (${oldLine.sourcePath}).`,
            state.keptGuess
              ? `Chosen action: Kept the original inference. No correction link exists yet, so ${dependentNote.title} (${dependentNote.path}) still targets the SQLite build.`
              : 'Next action: Choose Use release notes to record a linked correction, or Keep original guess to see what happens without one.',
          ],
    },
  ];

  if (state.corrected) {
    blocks.push({
      heading: 'Linked relationships',
      items: [
        `${correctionLine.id} supersedes ${oldLine.id} (keeps history visible while marking the old line replaced).`,
        `${correctionLine.id} cites ${correctionLine.sourceTitle} (${correctionLine.sourcePath}).`,
        `${dependentNote.title} (${dependentNote.path}) ${dependentNote.relation} ${SAMPLE_PROJECT.decisionPath}.`,
        state.followed
          ? `Followed to ${dependentNote.title}: ${dependentNote.afterGuidance} (previously: ${dependentNote.beforeGuidance}).`
          : `Not followed yet: choose Follow the correction to see how ${dependentNote.title} changes.`,
      ],
    });
  }

  if (state.corrected && state.inspected) {
    blocks.push({
      heading: 'Why the old answer no longer holds',
      items: [
        `Link: ${correctionLine.id} explicitly supersedes ${oldLine.id} instead of erasing it.`,
        `Authority and provenance: ${correctionLine.author} (${correctionLine.authorKind}, ${correctionLine.tag}) replaces ${oldLine.author} (${oldLine.authorKind}, ${oldLine.tag}).`,
        `New source (${correctionLine.sourceTitle}): ${correctionLine.sourceExcerpt}`,
        `Old source (${oldLine.sourceTitle}): ${oldLine.sourceExcerpt}`,
        `${missingRecordNote.heading}: ${missingRecordNote.summary} ${missingRecordNote.detail}`,
      ],
    });
  }

  return blocks;
}
