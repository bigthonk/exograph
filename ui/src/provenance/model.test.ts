import { describe, expect, it } from 'vitest';

import { composeCategory, composeDraft, composeTitle, isComposeKind } from './compose';
import {
  actingFor,
  anchorFor,
  authorDescription,
  authorKindLabel,
  authorShape,
  codeReaderHref,
  defectReason,
  describeAnchor,
  driftLabel,
  hasDrift,
  anchorSpans,
  holdsOn,
  isNoteDate,
  replacedCount,
  replacementsOn,
  identityName,
  inspectHref,
  inspectLineHref,
  isDefect,
  lineBody,
  parseLine,
  parseRelation,
  parseTextPlace,
  pointerText,
  provenanceLabel,
  replacementAction,
  shortChecksum,
  textParts,
  textPlace,
  versionOf,
  worstDrift,
} from './model';
import { buildNote, noteTitle, rawLine, textByLine } from './note';
import {
  ADA,
  ANCHOR,
  CHECKSUM,
  COMMIT,
  CURSOR,
  LINES,
  NOTE,
  NOTE_READ,
  VAULT,
  noteLoc,
} from './testing';

// The contract's own example lines (contract 4.2, 4.4).
const DECISION =
  '- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)';
const STATUS =
  '- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)';
const ENDORSED =
  '- [endorsed] Checked against the handler [[Pricing#^7eb7bae91f7a]] #stated (by:alex@2911fed2 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)';

describe('parseLine', () => {
  it('splits the contract example into its tokens', () => {
    expect(parseLine(DECISION)).toEqual({
      category: 'decision',
      effective: undefined,
      body: 'Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c',
      provenance: 'inferred',
      stamp: { name: 'claude-code', id: '015ee0e9', date: '2026-11-30' },
      sources: [{ target: 'Pricing review 2026-11-28', at: 'm4' }],
      unsourced: undefined,
      date: '2026-11-28',
    });
  });

  it('reads an @effective range and keeps it out of the words', () => {
    const parsed = parseLine(STATUS);
    expect(parsed.effective).toEqual({ from: '2026-06-10', to: '2026-07-27' });
    expect(parsed.body).toBe('Quotes were served from the legacy cache');
    expect(parsed.sources).toEqual([{ target: 'Pricing review 2026-11-28', at: 'm9' }]);
  });

  it('reads an open @effective and a single date', () => {
    expect(parseLine('- [rule] @effective[2026-06-10,) Ship it #stated').effective).toEqual({
      from: '2026-06-10',
    });
    expect(parseLine('- [rule] @effective:2026-06 Ship it #stated').effective).toEqual({
      from: '2026-06',
    });
  });

  it('keeps pointers and wiki links, drops the unsourced marker', () => {
    const parsed = parseLine(ENDORSED);
    expect(parsed.body).toBe('Checked against the handler [[Pricing#^7eb7bae91f7a]]');
    expect(parsed.unsourced).toBe('review 2026-12-02');
    expect(parsed.date).toBe('2026-12-02');
  });

  it('lets the last of a once-per-line token count, in any order', () => {
    const parsed = parseLine('- [fact] #hunch maybe so #stated (2026-01-02)');
    expect(parsed.provenance).toBe('stated');
    expect(parsed.body).toBe('maybe so');
  });

  it('reads a line with no tokens as all words', () => {
    expect(parseLine('- [note] Customers asked about it')).toMatchObject({
      category: 'note',
      body: 'Customers asked about it',
      provenance: undefined,
      stamp: undefined,
      date: undefined,
    });
  });

  it('reads @effective anywhere on the line, the last one counting, as the server does', () => {
    const parsed = parseLine(
      '- [status] Live @effective:2026-01-01 no, @effective[2026-02-01, 2026-03-01) #stated (by:alex 2024-03-01)',
    );
    expect(parsed.effective).toEqual({ from: '2026-02-01', to: '2026-03-01' });
    expect(parsed.body).toBe('Live no,');
    expect(lineBody('- [status] Moved (by:alex 2024-03-01) @effective:2024-03')).toBe('Moved');
  });

  it('reads stamp names whose later letters are upper case, and the last stamp', () => {
    const parsed = parseLine('- [fact] A (by:old 2020-01-01) B (by:gptX-4@0a1b2c3d 2026-01-02)');
    expect(parsed.stamp).toEqual({ name: 'gptX-4', id: '0a1b2c3d', date: '2026-01-02' });
    expect(parsed.body).toBe('A B');
  });

  it('reads every locator form of a citation', () => {
    expect(
      parseLine('- [fact] X src:[[A]] @m12 src:[[B]] @2026-01-02 src:[[C]] p.41 src:[[D]]').sources,
    ).toEqual([
      { target: 'A', at: 'm12' },
      { target: 'B', at: '2026-01-02' },
      { target: 'C', at: 'p.41' },
      { target: 'D' },
    ]);
  });

  it('reads no token inside a code anchor or a wiki link', () => {
    const parsed = parseLine('- [fact] See [[Notes #stated (by:x 2020)]] here #hunch');
    expect(parsed.provenance).toBe('hunch');
    expect(parsed.stamp).toBeUndefined();
    expect(parsed.body).toBe('See [[Notes #stated (by:x 2020)]] here');

    const anchor = `code://example.test/r/a.rs#stated(by:x%202020)@${'c'.repeat(40)}`;
    const inAnchor = parseLine(`- [fact] Uses ${anchor} today`);
    expect(inAnchor.provenance).toBeUndefined();
    expect(inAnchor.stamp).toBeUndefined();
    expect(inAnchor.body).toBe(`Uses ${anchor} today`);
    const srcInAnchor = parseLine(
      `- [fact] Uses code://example.test/r/src:[[A]]@${'c'.repeat(40)}`,
    );
    expect(srcInAnchor.sources).toEqual([]);
  });

  it('reads a token only when its date is a real date, as the server does', () => {
    expect(isNoteDate('2026')).toBe(true);
    expect(isNoteDate('2026-02')).toBe(true);
    expect(isNoteDate('2024-02-29')).toBe(true);
    expect(isNoteDate('2026-02-29')).toBe(false);
    expect(isNoteDate('1900-02-29')).toBe(false);
    expect(isNoteDate('2026-13')).toBe(false);
    expect(isNoteDate('2026-11-31')).toBe(false);
    expect(isNoteDate('2026-00-10')).toBe(false);

    const bad = parseLine(
      '- [fact] X @effective:2026-13 (by:claude 2026-02-30) src:[[S]] @2026-13-40 (2026-11-31)',
    );
    expect(bad.effective).toBeUndefined();
    expect(bad.stamp).toBeUndefined();
    expect(bad.sources).toEqual([{ target: 'S' }]);
    expect(bad.date).toBeUndefined();
    expect(bad.body).toBe('X @effective:2026-13 (by:claude 2026-02-30) @2026-13-40 (2026-11-31)');

    // A later malformed token does not hide an earlier good one.
    const later = parseLine(
      '- [a] t (by:claude 2026-10-01) @effective:2026-06 (by:alex 2026-99-99) @effective[2026-07,2026-13)',
    );
    expect(later.stamp).toEqual({ name: 'claude', date: '2026-10-01' });
    expect(later.effective).toEqual({ from: '2026-06' });
    expect(
      parseLine('- [a] t (unsourced - owner fiat,  ) (unsourced - owner fiat, desk )').unsourced,
    ).toBe('desk');
  });

  it('reads tokens beside a link as the server does, the link blanked to spaces', () => {
    expect(parseLine('- [a] t [[A]]#stated').provenance).toBe('stated');
    expect(parseLine('- [a] t (2026-01-02) [[A]]').date).toBe('2026-01-02');
  });

  it('cites only with src: not glued to a word, and names the target before |, trimmed', () => {
    const glued = parseLine('- [fact] See mysrc:[[A]] and x_src:[[B]] #stated');
    expect(glued.sources).toEqual([]);
    expect(glued.body).toBe('See mysrc:[[A]] and x_src:[[B]]');
    expect(parseLine('- [fact] X (src:[[ A | shown ]] p.4) #stated').sources).toEqual([
      { target: 'A', at: 'p.4' },
    ]);
    expect(parseLine('- [fact] X src:[[Note#^aaaaaaaaaaaa]] #stated').sources).toEqual([
      { target: 'Note' },
    ]);
    expect(parseLine('- [fact] X src:[[ | x]] #stated').sources).toEqual([]);
  });

  it('takes checkboxes and empty categories for no observation', () => {
    expect(parseLine('- [x] done').category).toBeUndefined();
    expect(parseLine('- [ ] todo').category).toBeUndefined();
    expect(parseLine('- [-] dropped').category).toBeUndefined();
    expect(parseLine('- [fact]').category).toBeUndefined();
    expect(parseLine('  - [fact] indented').category).toBe('fact');
  });

  it('ends a provenance tag where the server does', () => {
    expect(parseLine('- [fact] Done #stated.').provenance).toBe('stated');
    expect(parseLine('- [fact] Done #stated-ish').provenance).toBeUndefined();
  });

  it('does not take a hashtag inside a word as provenance', () => {
    expect(parseLine('- [fact] see issue#stated here').provenance).toBeUndefined();
  });
});

describe('the Correct and Supersede draft (spec 8.4)', () => {
  it('is the line without category, @effective, tag, stamp, citations, marker and date', () => {
    expect(lineBody(STATUS)).toBe('Quotes were served from the legacy cache');
    expect(lineBody(DECISION)).toContain('code://github.com/acme/payments/src/price.rs');
    expect(lineBody(DECISION)).not.toMatch(/#inferred|by:|src:|@m4|\(2026/);
  });

  it('carries the pointer to the line it replaces', () => {
    const line = LINES[0];
    if (!line) throw new Error('no line');
    const request = {
      kind: 'replace' as const,
      vault: VAULT,
      note: NOTE,
      title: 'Refund window',
      checksum: CHECKSUM,
      line,
      raw: '- [decision] The refund window is 30 days #stated (by:ada@1a2b3c4d 2026-11-02) (2026-11-01)',
    };
    expect(composeDraft(request)).toBe(
      'The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]]',
    );
    expect(composeTitle(request)).toBe('Correct line d7e2abc9b87a');
    expect(composeCategory('replace')).toBe('supersedes');
    expect(composeDraft({ ...request, kind: 'endorse' })).toBe('[[Refund window#^d7e2abc9b87a]]');
    expect(composeTitle({ ...request, kind: 'endorse' })).toBe('Endorse line d7e2abc9b87a');
    expect(composeCategory('endorse')).toBe('endorsed');
    expect(composeDraft({ ...request, kind: 'new' })).toBe('');
    expect(composeCategory('new')).toBeUndefined();
    expect(isComposeKind('replace')).toBe(true);
    expect(isComposeKind('edit')).toBe(false);
    expect(isComposeKind(null)).toBe(false);
  });

  it('builds a pointer as the contract writes it', () => {
    expect(pointerText('Pricing', '7eb7bae91f7a')).toBe('[[Pricing#^7eb7bae91f7a]]');
  });
});

describe('the shared rules', () => {
  it('labels the replacement action Supersede only for inferred and hunch lines', () => {
    expect(replacementAction('inferred')).toBe('Supersede');
    expect(replacementAction('hunch')).toBe('Supersede');
    expect(replacementAction('stated')).toBe('Correct');
    expect(replacementAction(null)).toBe('Correct');
  });

  it('names provenance in words, including no tag', () => {
    expect(provenanceLabel('stated')).toBe('stated');
    expect(provenanceLabel(null)).toBe('no provenance tag');
  });

  it('finds defects: no tag, or no evidence at all', () => {
    const base = { provenance: 'stated' as const, sources: [], anchors: [], unsourced: undefined };
    expect(isDefect(base)).toBe(true);
    expect(defectReason(base)).toBe('no evidence');
    expect(isDefect({ ...base, unsourced: 'standup' })).toBe(false);
    expect(isDefect({ ...base, provenance: null, unsourced: 'standup' })).toBe(true);
    expect(defectReason({ ...base, provenance: null })).toBe('no provenance tag');
    expect(defectReason({ ...base, sources: [{ target: 'x', resolved: true }] })).toBeUndefined();
  });

  it('orders drift worst first and names it', () => {
    expect(worstDrift([])).toBeUndefined();
    expect(worstDrift([{ drift: 'none' }, { drift: 'unresolved' }])).toBe('unresolved');
    expect(worstDrift([{ drift: 'changed' }, { drift: 'gone' }, { drift: 'none' }])).toBe('gone');
    expect(hasDrift([{ drift: 'none' }])).toBe(false);
    expect(hasDrift([{ drift: 'none' }, { drift: 'changed' }])).toBe(true);
    expect(driftLabel('gone')).toBe('Code anchor gone');
    expect(driftLabel('none')).toBe('Code anchor unchanged');
  });

  it('says whom an agent acted for, and draws it as a hexagon', () => {
    expect(actingFor(CURSOR)).toBe('person:ada');
    expect(actingFor(ADA)).toBeUndefined();
    expect(authorShape(ADA)).toBe('human');
    expect(authorShape(CURSOR)).toBe('ai-for-person');
    expect(authorShape({ ...CURSOR, chain: ['agent:cursor-ada'] })).toBe('ai');
    expect(authorShape({ actor: 'agent:x', kind: 'ai' })).toBe('ai');
    expect(authorKindLabel('ai')).toBe('AI');
    expect(identityName('agent:cursor-ada')).toBe('cursor-ada');
    expect(authorDescription(CURSOR)).toBe(
      'AI, cursor-ada, for ada, chain person:ada → agent:cursor-ada',
    );
  });

  it('knows whether a line holds on a date, to exclusive', () => {
    const line = { valid: { from: '2026-11-01', to: '2026-11-28' } };
    expect(holdsOn(line, '2026-11-01')).toBe(true);
    expect(holdsOn(line, '2026-11-27T23:00:00Z')).toBe(true);
    expect(holdsOn(line, '2026-11-28')).toBe(false);
    expect(holdsOn(line, '2026-10-31')).toBe(false);
    expect(holdsOn({ valid: { from: '2026-01-01' } }, '2030-01-01')).toBe(true);
    expect(holdsOn({}, '2030-01-01')).toBe(true);
  });

  it('counts a replacement only from the day the replacing line starts', () => {
    const by = [noteLoc(10, 'a1b2c3d4e5f6')];
    const line = { superseded_by: by, valid: { from: '2026-11-01', to: '2026-11-28' } };
    const raw = '- [fact] X #stated (2026-11-01)';
    expect(replacedCount(line)).toBe(1);
    // No @effective end: valid.to is where the first replacement starts.
    expect(replacedCount(line, '2026-11-27', { raw })).toBe(0);
    expect(replacedCount(line, '2026-11-28T00:00:00Z', { raw })).toBe(1);
    // The replacing line's own start, when known, decides.
    const startOf = () => '2026-11-20';
    expect(replacedCount(line, '2026-11-21', { raw, startOf })).toBe(1);
    expect(replacedCount(line, '2026-11-19', { raw, startOf })).toBe(0);
    // An @effective end is not a replacement day: replaced before it, or after it.
    const ended = { superseded_by: by, valid: { from: '2026-06-10', to: '2026-07-27' } };
    const effective = '- [status] X @effective[2026-06-10,2026-07-27) #stated';
    expect(
      replacedCount(ended, '2026-07-10', { raw: effective, startOf: () => '2026-07-01' }),
    ).toBe(1);
    expect(
      replacedCount(ended, '2026-08-01', { raw: effective, startOf: () => '2026-11-28' }),
    ).toBe(0);
    // Not known: it is replaced now, so it is counted.
    expect(replacedCount(ended, '2026-08-01', { raw: effective })).toBe(1);
    expect(replacedCount(line, '2026-11-27')).toBe(1);
    expect(replacedCount({ valid: { from: '2026-01-01' } }, '2030-01-01')).toBe(0);
  });

  it('tells which replacements have started, and gives a day only to the one it is known of', () => {
    const [a, b] = [noteLoc(10, 'a1b2c3d4e5f6'), noteLoc(11, 'b1b2c3d4e5f6')];
    const line = { superseded_by: [a], valid: { from: '2026-12-01', to: '2027-01-14' } };
    const raw = '- [decision] X #stated (2026-12-01)';
    expect(replacementsOn(line, '2027-01-13', { raw })).toEqual([
      { loc: a, started: false, from: '2027-01-14' },
    ]);
    expect(replacementsOn(line, '2027-01-14', { raw })[0]?.started).toBe(true);
    // The end of the line is the start of the first of two: which one that is, is not known.
    const two = { ...line, superseded_by: [a, b] };
    expect(replacementsOn(two, '2026-12-25', { raw })).toEqual([
      { loc: a, started: false, from: undefined },
      { loc: b, started: false, from: undefined },
    ]);
    const startOf = (loc: { line_id?: string }) =>
      loc.line_id === a.line_id ? '2026-12-20' : '2027-01-14';
    expect(replacementsOn(two, '2026-12-25', { raw, startOf })).toEqual([
      { loc: a, started: true, from: '2026-12-20' },
      { loc: b, started: false, from: '2027-01-14' },
    ]);
    // The byte cap took the one that has started: the end of the line still tells of it.
    const short = { superseded_by: [b], valid: { from: '2026-12-01', to: '2026-12-20' } };
    expect(replacementsOn(short, '2026-12-25', { raw, startOf })[0]?.started).toBe(false);
    expect(replacedCount(short, '2026-12-25', { raw, startOf })).toBe(1);
    expect(replacedCount(short, '2026-12-19', { raw, startOf })).toBe(0);
    // Neither a day nor a start: the replacement counts.
    expect(replacementsOn(line, undefined, { raw })[0]?.started).toBe(true);
    expect(replacementsOn(line, '2026-12-25')[0]?.started).toBe(true);
    expect(replacementsOn({}, '2026-12-25')).toEqual([]);
  });

  it('finds anchors as the server does: the last commit marker, never glued to a word', () => {
    const oid = 'c'.repeat(40);
    const tricky = `code://example.test/r/file@abcdef1#stated@${oid}`;
    expect(anchorSpans(`- [fact] Uses ${tricky} now`)).toEqual([[14, 14 + tricky.length]]);
    const parsed = parseLine(`- [fact] Uses ${tricky} now`);
    expect(parsed.provenance).toBeUndefined();
    expect(parsed.body).toBe(`Uses ${tricky} now`);
    expect(anchorSpans(`see barcode://example.test/r/a@${oid}`)).toEqual([]);
    expect(textParts(`see barcode://example.test/r/a@${oid}`)).toEqual([
      { kind: 'text', text: `see barcode://example.test/r/a@${oid}` },
    ]);
    expect(textParts(`(${tricky}).`)).toEqual([
      { kind: 'text', text: '(' },
      { kind: 'anchor', text: tricky },
      { kind: 'text', text: ').' },
    ]);
    // No commit, an over-long commit or an empty segment: no anchor.
    expect(anchorSpans('code://example.test/r/a@abc')).toEqual([]);
    expect(anchorSpans(`code://example.test/r/a@${'a'.repeat(65)}`)).toEqual([]);
    expect(anchorSpans(`code://example.test//a@${oid}`)).toEqual([]);
  });

  it('shortens a checksum', () => {
    expect(shortChecksum(CHECKSUM)).toBe('sha256:ab12cd34…');
  });
});

describe('addresses', () => {
  it('always carries the vault of a line', () => {
    expect(inspectHref({ vault: VAULT, note: NOTE, line: 'd7e2abc9b87a' })).toBe(
      '/inspect?vault=team%2Fplatform&note=decisions%2Frefund-window.md&line=d7e2abc9b87a',
    );
    expect(inspectHref({ note: 'Pricing', as_of: '2026-06-01' })).toBe(
      '/inspect?note=Pricing&as_of=2026-06-01',
    );
    expect(inspectLineHref({ vault: VAULT, note: NOTE, line_id: 'abc' }, '2026-01-01')).toContain(
      'as_of=2026-01-01',
    );
    expect(codeReaderHref(ANCHOR)).toBe(`/inspect?anchor=${encodeURIComponent(ANCHOR)}`);
    expect(codeReaderHref(ANCHOR, '2026-11-15')).toBe(
      `/inspect?anchor=${encodeURIComponent(ANCHOR)}&as_of=2026-11-15`,
    );
  });

  it('writes and reads code anchors as contract 4.3 spells them', () => {
    expect(
      anchorFor({
        repo: 'example.test/acme/payments',
        path: 'src/a b#c.rs',
        commit: COMMIT,
        lines: [4, 9],
      }),
    ).toBe(`code://example.test/acme/payments/src/a%20b%23c.rs#L4-L9@${COMMIT}`);
    expect(anchorFor({ repo: 'r/o/p', path: 'x.rs', commit: COMMIT, lines: [4, 4] })).toBe(
      `code://r/o/p/x.rs#L4@${COMMIT}`,
    );
    expect(describeAnchor(ANCHOR)).toEqual({
      place: 'example.test/acme/payments/src/refund.rs',
      fragment: 'RefundService.check_window',
      commit: COMMIT,
    });
    expect(describeAnchor('not an anchor')).toBeUndefined();
    expect(describeAnchor(`code://r/o/p/100%.rs@${COMMIT}`)?.place).toBe('r/o/p/100%.rs');
  });

  it('sets anchors and links apart in a line', () => {
    expect(textParts(`See ${ANCHOR}. And [[Pricing#^7eb7bae91f7a]] too`)).toEqual([
      { kind: 'text', text: 'See ' },
      { kind: 'anchor', text: ANCHOR },
      { kind: 'text', text: '. And ' },
      { kind: 'link', text: '[[Pricing#^7eb7bae91f7a]]', target: 'Pricing#^7eb7bae91f7a' },
      { kind: 'text', text: ' too' },
    ]);
  });
});

describe('a note from read answers', () => {
  it('lists observations and relations in file order, with the title from frontmatter', () => {
    const note = buildNote([NOTE_READ]);
    expect(note?.title).toBe('Refund window');
    expect(note?.vault).toBe(VAULT);
    expect(note?.rows.map((r) => [r.kind, r.number])).toEqual([
      ['observation', 8],
      ['observation', 9],
      ['observation', 10],
      ['observation', 11],
      ['relation', 14],
    ]);
    const relation = note?.rows[4];
    expect(relation).toMatchObject({ type: 'depends_on', target: 'Payments Platform' });
  });

  it('joins spans and skips relation-looking lines inside fences', () => {
    const first = { ...NOTE_READ, text: '# Pricing\n```\n- depends_on [[Nope]]\n```\n', lines: [] };
    const second = {
      ...NOTE_READ,
      loc: { ...NOTE_READ.loc, lines: [5, 5] as [number, number] },
      text: '- owned_by [[Team]]\n',
      lines: [],
    };
    const note = buildNote([first, second]);
    expect(note?.title).toBe('Pricing');
    expect(note?.rows).toEqual([
      { kind: 'relation', number: 5, raw: '- owned_by [[Team]]', type: 'owned_by', target: 'Team' },
    ]);
  });

  it('names the note by its first heading at any level, as the server does', () => {
    const title = (text: string, path = 'a/b.md') =>
      noteTitle(textByLine({ ...NOTE_READ, text }), path);
    expect(title('intro\n## Pricing\n# Later\n')).toBe('Pricing');
    expect(title('   ### Indented ###\n')).toBe('Indented');
    expect(title('    # Code block\n#NoSpace\n')).toBe('b');
    expect(title('```\n# In a fence\n```\n###### Six\n')).toBe('Six');
    expect(title('####### Seven\n')).toBe('b');
    expect(title('# C# #\n')).toBe('C#');
    expect(title('#\n## Real\n')).toBe('Real');
    expect(title('---\ntitle:   Two   words \n---\n# Heading\n')).toBe('Two words');
    expect(title('---\ntitle: "Quoted"\n...\n# Heading\n')).toBe('Quoted');
    expect(title("---\ntitle: 'It''s: wrapped\n  over'\n---\n# Heading\n")).toBe(
      "It's: wrapped over",
    );
    expect(title('---\ntitle: ~\n---\n# Heading\n')).toBe('Heading');
    expect(title('---\nowner: x\n---\n# Heading\n')).toBe('Heading');
    expect(title('---\n# not frontmatter, never closed\n')).toBe('not frontmatter, never closed');
  });

  it('keeps a fence open the way the server does', () => {
    const rows = (text: string) =>
      buildNote([{ ...NOTE_READ, text, lines: [] }])?.rows.map((r) => r.number);
    // An info string does not close a fence; a shorter run or the other character neither.
    expect(rows('````\n``` foo\n- a [[X]]\n```\n- b [[Y]]\n````\n- c [[Z]]\n')).toEqual([7]);
    expect(rows('~~~\n```\n- a [[X]]\n~~~\n- b [[Y]]\n')).toEqual([5]);
    // A backtick run with a backtick after it opens nothing.
    expect(rows('``` a`b\n- a [[X]]\n')).toEqual([2]);
    // Frontmatter is not text.
    expect(rows('---\n- a [[X]]\n---\n- b [[Y]]\n')).toEqual([4]);
  });

  it('lists a parsed line whose text did not arrive, without words', () => {
    const line = LINES[0];
    if (!line) throw new Error('no line');
    const note = buildNote([{ ...NOTE_READ, text: '# Refund window\n', lines: [line] }]);
    expect(note?.rows).toEqual([{ kind: 'observation', number: 8, raw: undefined, line }]);
  });

  it('takes the raw text of a line by its number', () => {
    const line = LINES[1];
    if (!line) throw new Error('no line');
    expect(rawLine(NOTE_READ, line)).toContain('Refunds go through code://');
    expect(textByLine(NOTE_READ).get(1)).toBe('---');
    expect(noteTitle(new Map([[3, 'x']]), 'a/b/My note.md')).toBe('My note');
    expect(parseRelation('- depends_on [[Claims Intake]]')).toEqual({
      type: 'depends_on',
      target: 'Claims Intake',
    });
    expect(parseRelation('- [fact] not a relation')).toBeUndefined();
    expect(parseRelation('- ownedBy_2 [[Team]]')).toEqual({ type: 'ownedBy_2', target: 'Team' });
    expect(parseRelation('- depends_on [[ Team | the team ]]')).toEqual({
      type: 'depends_on',
      target: 'Team',
    });
    expect(parseRelation('- depends_on [[Team#^aaaaaaaaaaaa]]')?.target).toBe('Team');
    expect(parseRelation('- depends_on [[ | x]]')).toBeUndefined();
  });
});

describe('a place in the text of a note', () => {
  const checksum = `sha256:ab12cd34${'0'.repeat(56)}`;

  it('names a line without an id, and the version it was found in', () => {
    expect(textPlace({ checksum, lines: [12, 12] })).toBe('12.ab12cd34');
    expect(parseTextPlace('12.ab12cd34')).toEqual({ number: 12, version: 'ab12cd34' });
    expect(versionOf(checksum)).toBe('ab12cd34');
  });

  it('is of no observation, which its id names, and of no title, which is on no line', () => {
    expect(textPlace({ checksum, lines: [12, 12], line_id: 'd7e2abc9b87a' })).toBeUndefined();
    expect(textPlace({ checksum })).toBeUndefined();
  });

  it.each(['', '12', '0.ab12cd34', '-1.ab12cd34', '1.ab12', '1.ab12cd34x', 'x.ab12cd34'])(
    'takes nothing from %j',
    (value) => {
      expect(parseTextPlace(value)).toBeUndefined();
    },
  );

  it('goes into the Inspector’s address', () => {
    expect(inspectHref({ vault: 'org', note: 'sources/a.md', at: '3.ab12cd34' })).toBe(
      '/inspect?vault=org&note=sources%2Fa.md&at=3.ab12cd34',
    );
  });
});
