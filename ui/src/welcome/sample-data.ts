// Invented, local-only sample project for the Welcome correction walkthrough (#973).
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
  projectName: 'Larkspur',
  vaultLabel: 'sample/larkspur (local sample only)',
  decisionPath: 'releases/schedule.md',
  question: 'When does Larkspur ship?',
  oldLine: {
    id: 'l1',
    date: '2026-12-08',
    text: 'We ship on Thursdays.',
    author: 'Assistant',
    authorKind: 'ai',
    tag: 'inferred',
    sourceTitle: 'Last three releases',
    sourcePath: 'sources/last-three-releases.md',
    sourceExcerpt:
      'Nov 19 (Thu), Nov 26 (Thu), Dec 3 (Thu). Release dates only; no one recorded a rule that shipping must stay on Thursday.',
    meta: 'Assistant · Inferred · Last three releases',
  },
  correctionLine: {
    id: 'l2',
    date: '2026-12-10',
    text: 'We ship on Wednesdays so support has two days to follow up.',
    author: 'Mira',
    authorKind: 'human',
    tag: 'stated',
    sourceTitle: 'Release meeting',
    sourcePath: 'sources/release-meeting.md',
    sourceExcerpt:
      'Mira: Move Larkspur releases to Wednesday so support has Thursday and Friday for follow-up. Holiday weeks were not discussed.',
    meta: 'Mira · Stated · Release meeting',
  },
  dependentNote: {
    title: 'Support handoff',
    path: 'support/handoff.md',
    relation: 'depends_on',
    beforeGuidance: 'Staff two support engineers on Thursday and follow up Friday and Saturday.',
    afterGuidance: 'Staff two support engineers on Wednesday and follow up Thursday and Friday.',
  },
  missingRecordNote: {
    heading: 'Missing record is not a negative result',
    summary: 'Holiday weeks were not recorded in the Release meeting source.',
    detail:
      'That missing record means no holiday exception was written down here — not a decision that holiday weeks never change.',
  },
};

export interface WalkthroughSnapshot {
  corrected: boolean;
  keptThursday: boolean;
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
            state.keptThursday
              ? 'Chosen action: Kept the Thursday inference. No correction link exists yet, so dependent notes still plan for Thursday.'
              : 'Next action: Choose Change to Wednesday to record a linked correction, or Keep Thursday guess to see what happens without one.',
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
