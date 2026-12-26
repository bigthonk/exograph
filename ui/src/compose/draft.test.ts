import { describe, expect, it } from 'vitest';

import type { ComposeRequest } from '../provenance';
import { CHECKSUM, LINES, NOTE, NOTE_TEXT, VAULT } from '../provenance/testing';
import {
  MAX_TEXT,
  anchorsIn,
  appendArgs,
  checkDraft,
  initialDraft,
  missingEvidence,
  previewLine,
  serverToken,
  targetOf,
  withNoteChange,
  type Draft,
} from './draft';

const RAW = NOTE_TEXT.split('\n');
const STATED = LINES[0];
const INFERRED = LINES[1];
if (!STATED || !INFERRED) throw new Error('fixtures');

function request(kind: ComposeRequest['kind'], index = 0): ComposeRequest {
  const line = LINES[index];
  const number = line?.loc.lines?.[0] ?? 1;
  return kind === 'new'
    ? { kind, vault: VAULT, note: NOTE, title: 'Refund window', checksum: CHECKSUM }
    : {
        kind,
        vault: VAULT,
        note: NOTE,
        title: 'Refund window',
        checksum: CHECKSUM,
        ...(line ? { line } : {}),
        raw: RAW[number - 1] ?? '',
      };
}

const ANCHOR = `code://example.test/acme/payments/src/refund.rs#check@${'a'.repeat(40)}`;

describe('the initial draft', () => {
  it('drafts a correction from the line’s words, with the pointer, and offers its sources unchecked', () => {
    const draft = initialDraft(request('replace', 0));
    expect(draft.category).toBe('supersedes');
    expect(draft.text).toBe(
      'The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]]',
    );
    expect(draft.sources).toEqual([
      expect.objectContaining({
        title: 'Pricing review 2026-11-28',
        at: 'm4',
        checked: false,
        original: true,
      }),
    ]);
    expect(missingEvidence(draft)).toMatch(/Confirm a source of the original line/);
  });

  it('keeps code:// anchors in a supersede draft, which then has evidence', () => {
    const draft = initialDraft(request('replace', 1));
    expect(draft.text).toContain('code://example.test/acme/payments/src/refund.rs');
    expect(draft.evidence).toBe('anchors');
    expect(missingEvidence(draft)).toBeUndefined();
  });

  it('corrects a correction without replacing the original line again', () => {
    const draft = initialDraft(request('replace', 2));
    expect(draft.text).toBe(
      'The window becomes 45 days, replacing [[Refund window#^a1b2c3d4e5f6]]',
    );
    const args = appendArgs({
      ...draft,
      text: draft.text.replace('45', '60'),
      evidence: 'unsourced',
      unsourced: 'phone call',
    });
    expect(args.observations?.[0]).toMatchObject({
      category: 'supersedes',
      text: 'The window becomes 60 days, replacing [[Refund window#^a1b2c3d4e5f6]]',
    });
  });

  it('starts a new sentence for the pointer after a complete decision', () => {
    const raw = '- [decision] The refund window is 30 days. #stated';
    expect(initialDraft({ ...request('replace', 0), raw }).text).toBe(
      'The refund window is 30 days. Replaces [[Refund window#^d7e2abc9b87a]]',
    );
  });

  it.each([
    '- [supersedes] Friday. Replaces [[Launch#^aaaaaaaaaaaa]]',
    '- [supersedes] Friday. Replaces [[Launch#^aaaaaaaaaaaa]].',
    '- [supersedes] Friday. Replaces [[Launch#^aaaaaaaaaaaa]], replacing [[Launch#^bbbbbbbbbbbb]]',
    '- [superseded] Friday. [[Launch#^aaaaaaaaaaaa|Thursday]]',
    '- [supersedes] Friday. Replaces [[Launch#^aaaaaaaaaaaa]] and [[Launch#^bbbbbbbbbbbb]]',
    '- [supersedes] Friday. Replaces [[Launch#^aaaaaaaaaaaa]], [[Launch#^bbbbbbbbbbbb]]',
    '- [supersedes] Replaces [[Launch#^aaaaaaaaaaaa]]. Friday.',
  ])('drops earlier pointers and keeps sentence punctuation in %s', (raw) => {
    const draft = initialDraft({ ...request('replace', 2), raw: `${raw} #stated (2026-12-01)` });
    expect(draft.text).toBe('Friday. Replaces [[Refund window#^a1b2c3d4e5f6]]');
  });

  it.each([
    [
      'Friday. Replaces [[Launch#^aaaaaaaaaaaa]]. Confirmed by Sam.',
      'Friday. Confirmed by Sam. Replaces',
    ],
    ['Friday, [[Launch#^aaaaaaaaaaaa]]', 'Friday, replacing'],
    ['Friday (replaces [[Launch#^aaaaaaaaaaaa]])', 'Friday, replacing'],
  ])('removes only the punctuation belonging to the pointer in %s', (body, expected) => {
    const raw = `- [supersedes] ${body} #stated`;
    expect(initialDraft({ ...request('replace', 2), raw }).text).toBe(
      `${expected} [[Refund window#^a1b2c3d4e5f6]]`,
    );
  });

  it('starts with just the selected pointer when the correction has no words', () => {
    const raw = '- [supersedes] [[Launch#^aaaaaaaaaaaa]] #stated';
    expect(initialDraft({ ...request('replace', 2), raw }).text).toBe(
      '[[Refund window#^a1b2c3d4e5f6]]',
    );
  });

  it('keeps note links and code anchors when removing an old pointer', () => {
    const words = `See [[Pricing]] and ${ANCHOR}`;
    const raw = `- [supersedes] ${words}, replaces [[Pricing#^aaaaaaaaaaaa]] #stated`;
    expect(initialDraft({ ...request('replace', 2), raw }).text).toBe(
      `${words}, replacing [[Refund window#^a1b2c3d4e5f6]]`,
    );
  });

  it('drafts an endorsement as the pointer alone, category endorsed', () => {
    const draft = initialDraft(request('endorse', 0));
    expect(draft.category).toBe('endorsed');
    expect(draft.text).toBe('[[Refund window#^d7e2abc9b87a]]');
  });

  it('starts a new observation empty, its note not yet looked up', () => {
    const draft = initialDraft(request('new'));
    expect(draft).toMatchObject({ category: '', text: '', noteMode: 'unknown' });
  });
});

function ready(draft: Draft, change: Partial<Draft> = {}): Draft {
  return { ...draft, noteMode: 'existing', ...change };
}

describe('checking a draft', () => {
  const base = ready(initialDraft(request('new')), {
    category: 'decision',
    text: 'The refund window is 30 days',
    evidence: 'unsourced',
    unsourced: 'review 2026-12-02',
  });

  it('passes a complete draft', () => {
    expect(checkDraft(base)).toEqual([]);
  });

  it('refuses what the server writes itself in the text', () => {
    for (const [text, word] of [
      ['Thirty days #inferred', 'provenance tag'],
      ['Thirty days (by:ada 2026-12-01)', 'stamp'],
      ['Thirty days src:[[Pricing]]', 'src: citation'],
      ['Thirty days (unsourced - owner fiat, here)', 'unsourced marker'],
      ['@effective:2026-01 Thirty days', '@effective'],
      ['Thirty days (2026-11-28)', 'closing (date)'],
    ] as const) {
      expect(serverToken(text)).toContain(word);
      expect(checkDraft({ ...base, text }).map((p) => p.field)).toContain('text');
    }
  });

  it('refuses text over 2,000 characters before submit, and multi-line text', () => {
    const long = checkDraft({ ...base, text: 'x'.repeat(MAX_TEXT + 1) });
    expect(long).toEqual([expect.objectContaining({ field: 'text' })]);
    expect(long[0]?.message).toContain('2001 characters');
    expect(checkDraft({ ...base, text: 'x'.repeat(MAX_TEXT) })).toEqual([]);
    expect(checkDraft({ ...base, text: 'one\ntwo' })[0]?.message).toBe(
      'An observation is one line.',
    );
  });

  it('needs the pointer in a replacement and an endorsement', () => {
    const target = targetOf(request('replace', 0));
    const draft = { ...initialDraft(request('replace', 0)), text: 'Forty five days' };
    expect(checkDraft(draft, target).map((p) => p.message)).toContain(
      'Keep the pointer [[Refund window#^d7e2abc9b87a]] in the text.',
    );
  });

  it('holds back for want of evidence until a source, an anchor or an unsourced marker', () => {
    const none = { ...base, evidence: 'sources' as const, sources: [] };
    expect(missingEvidence(none)).toMatch(/Add a source/);
    expect(missingEvidence({ ...none, text: `Checked in ${ANCHOR}` })).toBeUndefined();
    expect(
      missingEvidence({
        ...none,
        sources: [{ key: 'k', title: 'Pricing', at: '', checked: true, original: false }],
      }),
    ).toBeUndefined();
    expect(missingEvidence({ ...base, unsourced: ' ' })).toMatch(/Say where/);
    expect(missingEvidence({ ...base, evidence: 'anchors' })).toMatch(/code:\/\/ anchor/);
  });

  it('wants anchors pinned to a full commit', () => {
    const loose = `code://example.test/acme/payments/src/refund.rs@abc1234`;
    expect(
      checkDraft({ ...base, evidence: 'anchors', text: `See ${loose}` }).map((p) => p.message),
    ).toContain(`The anchor ${loose} must pin a full commit id (40 or 64 hex digits).`);
    expect(anchorsIn(`See ${ANCHOR}, then`)).toEqual([ANCHOR]);
  });

  it('checks the note path, category, dates and sources as the server does', () => {
    const fields = (d: Draft) => checkDraft(d).map((p) => p.field);
    expect(fields({ ...base, note: 'sources/pricing.md' })).toEqual(['note']);
    expect(fields({ ...base, note: '.hidden/x.md' })).toEqual(['note']);
    expect(fields({ ...base, note: 'notes/-x.md' })).toEqual(['note']);
    for (const note of [
      'notes/refunds',
      'notes//refunds.md',
      'notes/./refunds.md',
      '/notes/a.md',
      'Sources/a.md',
      'notes\\a.md',
      'notes/a\u00a0b.md',
    ]) {
      expect([note, fields({ ...base, note })]).toEqual([note, ['note']]);
    }
    expect(fields({ ...base, note: 'notes/.draft.md' })).toEqual([]);
    // Joiners are text; separators and invisible spaces are not.
    expect(fields({ ...base, text: 'نامه\u200cها' })).toEqual([]);
    expect(fields({ ...base, text: 'a\u2028b' })).toEqual(['text']);
    expect(fields({ ...base, text: 'a\u2060b' })).toEqual(['text']);
    expect(fields({ ...base, category: 'Decision' })).toEqual(['category']);
    expect(fields({ ...base, category: 'x' })).toEqual(['category']);
    expect(fields({ ...base, date: '2026-13-01' })).toEqual(['date']);
    // Days the calendar does not have, as NoteDate::parse refuses them.
    expect(fields({ ...base, date: '2026-02-29' })).toEqual(['date']);
    expect(fields({ ...base, date: '2026-04-31' })).toEqual(['date']);
    expect(fields({ ...base, date: '2028-02-29' })).toEqual([]);
    expect(fields({ ...base, date: '2100-02-29' })).toEqual(['date']);
    expect(fields({ ...base, date: '2000-02-29' })).toEqual([]);
    // A path is at most 1024 bytes, counted in UTF-8.
    expect(fields({ ...base, note: `${'é'.repeat(510)}.md` })).toEqual([]);
    expect(fields({ ...base, note: `${'é'.repeat(511)}.md` })).toEqual(['note']);
    expect(fields({ ...base, effectiveTo: '2026-07-01' })).toEqual(['effectiveFrom']);
    expect(fields({ ...base, effectiveFrom: '2026-07', effectiveTo: '2026-07-01' })).toEqual([
      'effectiveTo',
    ]);
    expect(fields({ ...base, effectiveFrom: '2026-06', effectiveTo: '2026-07' })).toEqual([]);
    const twice = {
      ...base,
      evidence: 'sources' as const,
      sources: [
        { key: 'a', title: 'Pricing', at: 'm4', checked: true, original: false },
        { key: 'b', title: 'Pricing', at: 'm4', checked: true, original: false },
        { key: 'c', title: 'Bad [x]', at: 'here', checked: true, original: false },
        { key: 'd', title: 'Minutes', at: '2026-02-30', checked: true, original: false },
        { key: 'e', title: 'Book', at: 'p.12345678', checked: true, original: false },
      ],
    };
    expect(checkDraft(twice).map((p) => p.source)).toEqual(['b', 'c', 'c', 'd']);
  });

  it('asks for a title when the note is created, and waits for the lookup', () => {
    expect(checkDraft({ ...base, noteMode: 'create' }).map((p) => p.field)).toEqual(['title']);
    expect(checkDraft({ ...base, noteMode: 'unknown' }).map((p) => p.message)).toEqual([
      'Checking whether this note exists…',
    ]);
    expect(checkDraft({ ...base, noteMode: 'failed' }).map((p) => p.field)).toEqual(['note']);
    // A type is any one line, as a title is.
    const created = { ...base, noteMode: 'create' as const, title: 'Refunds' };
    expect(checkDraft({ ...created, type: 'Policy doc' })).toEqual([]);
    expect(checkDraft({ ...created, type: 'a\u0007b' }).map((p) => p.field)).toEqual(['type']);
    expect(checkDraft({ ...created, type: 'x'.repeat(501) }).map((p) => p.field)).toEqual(['type']);
  });

  it('looks the note up again when its vault or path moves, dropping the old checksum', () => {
    const found = { ...base, noteMode: 'existing' as const, checksum: CHECKSUM };
    expect(withNoteChange(found, { ...found, text: 'other words' })).toMatchObject({
      noteMode: 'existing',
      checksum: CHECKSUM,
    });
    expect(withNoteChange(found, { ...found, note: 'notes/other.md' })).toMatchObject({
      noteMode: 'unknown',
      checksum: '',
    });
    expect(withNoteChange(found, { ...found, vault: 'org' })).toMatchObject({
      noteMode: 'unknown',
    });
    expect(withNoteChange(found, { ...found, note: `${NOTE} ` }).noteMode).toBe('existing');
  });
});

describe('the call and the preview', () => {
  it('sends one #stated observation with the checksum, and never a model', () => {
    const draft = ready(initialDraft(request('replace', 0)));
    const source = draft.sources[0];
    if (!source) throw new Error('no source');
    const args = appendArgs({ ...draft, sources: [{ ...source, checked: true }] });
    expect(args).toEqual({
      vault: VAULT,
      note: NOTE,
      expected_checksum: CHECKSUM,
      verbosity: 'detailed',
      observations: [
        {
          category: 'supersedes',
          text: 'The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]]',
          provenance: 'stated',
          sources: [{ title: 'Pricing review 2026-11-28', at: 'm4' }],
        },
      ],
    });
    expect(args).not.toHaveProperty('model');
  });

  it('creates a note with its title and type, and no checksum', () => {
    const draft = ready(initialDraft(request('new')), {
      noteMode: 'create',
      note: 'notes/refunds.md',
      title: 'Refunds',
      type: 'decision',
      category: 'decision',
      text: 'Thirty days',
      evidence: 'unsourced',
      unsourced: 'standup',
      date: '2026-12-01',
      effectiveFrom: '2026-12-01',
    });
    const args = appendArgs(draft);
    expect(args).toMatchObject({ title: 'Refunds', type: 'decision', note: 'notes/refunds.md' });
    expect(args).not.toHaveProperty('expected_checksum');
    expect(args.observations?.[0]).toEqual({
      category: 'decision',
      text: 'Thirty days',
      provenance: 'stated',
      unsourced: 'standup',
      date: '2026-12-01',
      effective_from: '2026-12-01',
    });
  });

  it('previews the canonical line, the stamp as you today', () => {
    const draft = ready(initialDraft(request('replace', 0)));
    const source = draft.sources[0];
    if (!source) throw new Error('no source');
    expect(
      previewLine({
        ...draft,
        sources: [{ ...source, checked: true }],
        date: '2026-11-28',
        effectiveFrom: '2026-11-28',
        effectiveTo: '2027-01',
      }),
    ).toBe(
      '- [supersedes] @effective[2026-11-28,2027-01) The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:you today) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)',
    );
    expect(
      previewLine({ ...draft, evidence: 'unsourced', unsourced: 'review', effectiveFrom: '2026' }),
    ).toBe(
      '- [supersedes] @effective:2026 The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:you today) (unsourced - owner fiat, review) (today)',
    );
  });
});
