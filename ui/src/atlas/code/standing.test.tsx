// Which linked lines still stand after a symbol changes (issue 1374): a line a newer one
// replaced is marked and its replacement linked, a reference is kept apart from what the
// code does, and what could not be read is said to be unknown. The notes are invented.

import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { Link, NoteLoc, ReadResult } from '../../api/generated';
import { publishMemoryChange } from '../../live/changes';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import type { Graph } from '../types';
import { codeText, lineIn, lineRead, readInPart, standingOf } from './standing';
import {
  anchor,
  codeServer,
  HEAD,
  lineLoc,
  lineOf,
  noteLine,
  REPO,
  type CodeServer,
} from './test-server';

const NO_NOTES: Graph = {
  vaults: [{ id: 'eng', notes: 0 }],
  reefs: [],
  edges: [],
  ticks: [],
  more: false,
};

const DISCOUNT = 'src/pricing/rules/discount.rs';
const SYMBOL = `/atlas?${new URLSearchParams({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }).toString()}`;

/** Words that would say the code does what a line asks: nothing shown may use them. */
const COMPLIANCE =
  /compl(y|ies|iant|iance)|conform|implement|enforce|satisf|violat|in force|still appl|obey/i;

beforeAll(() => import('../AtlasPage'), 30_000);
beforeEach(quietCanvas);

function open(server: CodeServer, path = SYMBOL) {
  const client = graphClient({ answer: () => NO_NOTES });
  const calls: Array<{ tool: string; args: Record<string, unknown> }> = [];
  client.call = (tool, args) => {
    calls.push({ tool, args });
    return Promise.resolve().then(() => server.answer(tool, args));
  };
  const noteReads = () => calls.filter((c) => c.tool === 'read' && c.args['note'] !== undefined);
  return { router: renderApp(client, path), calls, noteReads, user: userEvent.setup() };
}

const details = () =>
  waitFor(() => {
    const panel = screen
      .queryAllByRole('complementary')
      .find((aside) => aside.getAttribute('aria-labelledby') === 'atlas-code-details');
    if (!panel) throw new Error('no details panel');
    return panel;
  });
const linkedNotes = async () =>
  within(await details()).findByRole('region', { name: 'Linked notes' });
/** The row of the linked line of `note`. */
async function row(note: string) {
  const link = await within(await linkedNotes()).findByRole('link', { name: note });
  const item = link.closest('li');
  if (!item) throw new Error(`no row for ${note}`);
  return item;
}

function drifted(link: Link, drift: 'changed' | 'gone' | 'unresolved'): Link {
  if (link.drift) link.drift.drift = drift;
  return link;
}

/** `link`'s line, replaced on 2026-03-10 by `by`. */
function replaced(link: Link, ...by: NoteLoc[]) {
  return lineOf(link, { valid: { from: '2026-03-01', to: '2026-03-10' }, superseded_by: by });
}

describe('a symbol with linked instructions', () => {
  it('marks a corrected rule, keeps a changed implementation apart, and names no replacement that cannot be read', async () => {
    const server = codeServer();
    // The code is as the rule saw it, and the rule was corrected since.
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const corrected = lineLoc('pricing.md', 9);
    // The rule stands, and the code under it changed: an implementation that was reverted.
    const limits = drifted(anchor('limits.md', DISCOUNT, 'bulk_discount'), 'changed');
    // The rule was replaced by a line the reader cannot open.
    const terms = anchor('terms.md', DISCOUNT, 'bulk_discount');
    const withheld = lineLoc('board/terms-2027.md', 4);
    server.links = [pricing, limits, terms];
    server.notes = [
      replaced(pricing, corrected),
      noteLine(corrected, 'Bulk discount starts at five items', {
        category: 'supersedes',
        valid: { from: '2026-03-10' },
      }),
      replaced(terms, withheld),
    ];
    const { noteReads } = open(server);

    const linked = await linkedNotes();
    expect(linked).toHaveTextContent(
      'These lines refer to this code. A link does not show that the code does what a line says, now or when it was written.',
    );

    const rule = await row('pricing');
    expect(
      await within(rule).findByText('Replaced on 2026-03-10.', { exact: false }),
    ).toBeVisible();
    expect(rule.querySelector('[data-drift]')).toHaveAttribute('data-drift', 'none');
    expect(rule.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'replaced');
    expect(rule.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);
    const replacement = within(rule).getByRole('list', { name: 'Replacement' });
    const now = await within(replacement).findByRole('link', {
      name: 'pricing: the line that replaces it',
    });
    expect(now).toHaveAttribute(
      'href',
      `/inspect?vault=eng&note=pricing.md&line=${corrected.line_id ?? ''}`,
    );
    expect(replacement).toHaveTextContent('Bulk discount starts at five items');
    expect(replacement).toHaveTextContent('Current since 2026-03-10.');
    expect(rule).toHaveTextContent(
      'The code is as it was when the replaced line cited it. Nothing here shows that it follows the replacement.',
    );

    const limit = await row('limits');
    expect(await within(limit).findByText('Current since 2026-03-01.')).toBeVisible();
    expect(limit.querySelector('[data-drift]')).toHaveAttribute('data-drift', 'changed');
    expect(limit.querySelector('[data-mark="superseded"]')).toBeNull();
    expect(within(limit).queryByRole('list', { name: 'Replacement' })).toBeNull();
    expect(limit).toHaveTextContent('No newer line replaces it, among the notes you can read.');
    expect(limit).toHaveTextContent(
      'The code has changed since this line cited it. Whether it still does what the line says is not shown here.',
    );

    const term = await row('terms');
    const hidden = await within(term).findByRole('list', { name: 'Replacement' });
    expect(await within(hidden).findByText(/it cannot be read here now/)).toBeVisible();
    expect(term.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);
    // Nothing of the line that cannot be read: no link, no name, no id.
    expect(within(hidden).queryByRole('link')).toBeNull();
    const panel = await details();
    expect(panel).not.toHaveTextContent(/terms-2027|board/);
    expect(panel.innerHTML).not.toContain(withheld.line_id ?? 'none');

    // Every read of a note names its vault, and every link the vault, note and line.
    expect(noteReads().length).toBeGreaterThan(0);
    for (const { args } of noteReads()) {
      expect(args).toMatchObject({ vault: 'eng', verbosity: 'detailed' });
    }
    for (const link of within(linked).getAllByRole('link')) {
      expect(link.getAttribute('href')).toMatch(/^\/inspect\?vault=eng&note=[^&]+&line=[0-9a-f]+$/);
    }
    expect(linked.textContent).not.toMatch(COMPLIANCE);
  });

  it('keeps the anchors of a symbol of the same name in another repository out', async () => {
    const server = codeServer();
    const elsewhere = (link: Link): Link => ({
      ...drifted(link, 'changed'),
      to: { ...link.to, repo: 'larkspur/tidepool-fork' },
    });
    server.links = [
      anchor('mine.md', DISCOUNT, 'bulk_discount'),
      anchor('shared.md', DISCOUNT, 'bulk_discount'),
      // The same line of `shared.md` also cites the other repository, where the code changed.
      elsewhere(anchor('shared.md', DISCOUNT, 'bulk_discount')),
      elsewhere(anchor('theirs.md', DISCOUNT, 'bulk_discount')),
    ];
    open(server);
    const linked = await linkedNotes();
    expect((await row('shared')).querySelector('[data-drift]')).toHaveAttribute(
      'data-drift',
      'none',
    );
    expect(await row('mine')).toBeVisible();
    expect(within(linked).queryByRole('link', { name: 'theirs' })).toBeNull();
    expect(linked).not.toHaveTextContent('The code has changed');
    const list = await screen.findByRole('list', { name: `Symbols in ${DISCOUNT}` });
    expect(within(list).getByRole('button', { name: /^bulk_discount/ })).toHaveTextContent(
      '2 linked notes',
    );
  });

  it('is not left unsure by an anchor to the file of that name in another repository', async () => {
    const server = codeServer();
    const whole = anchor('theirs.md', DISCOUNT);
    server.links = [
      anchor('mine.md', DISCOUNT, 'bulk_discount'),
      { ...whole, to: { ...whole.to, repo: 'larkspur/tidepool-fork' } },
    ];
    // Not all of the symbol was read: an anchor to this file could be to the rest of it.
    server.instead = (tool, args) =>
      tool === 'read' && args['repo']
        ? {
            loc: { repo: REPO, path: DISCOUNT, commit: HEAD, lines: [7, 8] },
            text: 'pub fn bulk_discount(items: usize) -> Discount {\n',
            truncated: true,
            cited_by: [],
          }
        : undefined;
    open(server);
    const linked = await linkedNotes();
    expect(await row('mine')).toBeVisible();
    await within(await details()).findByText(/Only the first lines are shown/);
    expect(linked).not.toHaveTextContent(/Other notes link to/);
  });

  it('tells two notes of one path in two vaults apart', async () => {
    const server = codeServer();
    const eng = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const ops = anchor('pricing.md', DISCOUNT, 'bulk_discount', 'ops');
    const by = lineLoc('pricing.md', 9, 'ops');
    server.links = [eng, ops];
    server.notes = [replaced(ops, by), noteLine(by, 'The ops rule, corrected')];
    open(server);
    const linked = await linkedNotes();
    await within(linked).findByText('The ops rule, corrected');
    const rows = within(linked)
      .getAllByRole('link', { name: 'pricing' })
      .map((a) => a.closest('li[class*="py-2"]'));
    const [first, second] = [...new Set(rows)];
    expect(first?.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'current');
    expect(first).toHaveTextContent('No newer line replaces it');
    expect(second?.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'replaced');
    expect(
      within(linked)
        .getAllByRole('link')
        .map((a) => a.getAttribute('href')),
    ).toEqual([
      expect.stringContaining('/inspect?vault=eng&note=pricing.md&line='),
      expect.stringContaining('/inspect?vault=ops&note=pricing.md&line='),
      `/inspect?vault=ops&note=pricing.md&line=${by.line_id ?? ''}`,
    ]);
  });

  it('follows a replacement that came after the panel was opened', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    server.links = [pricing];
    open(server);
    const rule = await row('pricing');
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();
    const by = lineLoc('pricing.md', 9);
    server.notes = [replaced(pricing, by), noteLine(by, 'Corrected since')];
    act(() => {
      publishMemoryChange('write');
    });
    expect(await within(rule).findByText('Corrected since')).toBeVisible();
    expect(rule).not.toHaveTextContent('No newer line replaces it');
  });
});

describe('a linked line that is not replaced yet, or more than once', () => {
  it('does not mark a line whose replacement is dated later, and lists that replacement', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const later = lineLoc('pricing.md', 9);
    server.links = [pricing];
    server.notes = [
      lineOf(pricing, { valid: { from: '2026-03-01', to: '2099-01-01' }, superseded_by: [later] }),
      noteLine(later, 'From 2099 on', { valid: { from: '2099-01-01' } }),
    ];
    open(server);
    const rule = await row('pricing');
    expect(
      await within(rule).findByText(
        'Current since 2026-03-01. A newer line replaces it from 2099-01-01.',
      ),
    ).toBeVisible();
    expect(rule.querySelector('[data-mark="superseded"]')).toBeNull();
    const replacement = within(rule).getByRole('list', { name: 'Replacement' });
    expect(await within(replacement).findByText('From 2099 on')).toBeVisible();
    expect(replacement).toHaveTextContent('Not current yet. It starts on 2099-01-01.');
    // Still the line that holds: the code is compared with it, not with what comes.
    expect(rule).not.toHaveTextContent('the replaced line');
  });

  it('says when the replacement was replaced too, and how many more replace the line', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const by = [9, 10, 11, 12].map((n) => lineLoc('pricing.md', n));
    const [second, third, fourth, fifth] = by as [NoteLoc, NoteLoc, NoteLoc, NoteLoc];
    server.links = [pricing];
    server.notes = [
      replaced(pricing, second, third, fourth, fifth),
      noteLine(second, 'Second wording', {
        valid: { from: '2026-03-10', to: '2026-04-01' },
        superseded_by: [third],
      }),
      noteLine(third, 'Third wording', { valid: { from: '2026-04-01' } }),
      noteLine(fourth, 'Fourth wording', { valid: { from: '2026-04-01' } }),
      noteLine(fifth, 'Fifth wording', { valid: { from: '2026-04-01' } }),
    ];
    const { noteReads } = open(server);
    const replacement = await within(await row('pricing')).findByRole('list', {
      name: 'Replacement',
    });
    const items = within(replacement).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    await within(replacement).findByText('Second wording');
    expect(items[0]).toHaveTextContent(
      'Replaced on 2026-04-01. It was current from 2026-03-10 until then. A newer line replaces this one too: open it to follow the chain.',
    );
    await within(replacement).findByText('Third wording');
    expect(items[1]).not.toHaveTextContent('A newer line replaces this one too');
    expect(await row('pricing')).toHaveTextContent(
      'And 1 more: the Inspector lists every line that replaces it.',
    );
    expect(await row('pricing')).not.toHaveTextContent('Fifth wording');
    expect(noteReads().some(({ args }) => String(args['lines']) === '12,12')).toBe(false);
  });
});

describe('when a note cannot be read', () => {
  it('says that it is not known, never that nothing replaces the line, and reads on Try again', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    server.links = [pricing];
    let gone = true;
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] && gone
        ? new ApiError(404, 'not_found', 'no note pricing.md')
        : undefined;
    const { user } = open(server);
    const rule = await row('pricing');
    expect(await within(rule).findByText(/Its note cannot be read here now/)).toHaveTextContent(
      'Whether a newer line replaces this one is not known.',
    );
    expect(rule).not.toHaveTextContent('No newer line replaces it');
    expect(rule.querySelector('[data-mark="superseded"]')).toBeNull();
    // The line as `links` gave it stays.
    expect(rule).toHaveTextContent('What pricing.md says');

    gone = false;
    const status = rule.querySelector('[data-standing], [tabindex="-1"]');
    expect(status).not.toHaveAttribute('aria-live');
    await user.click(within(rule).getByRole('button', { name: 'Try again' }));
    // The button is gone: the focus stays in the row, and the answer is read out.
    expect(status).toHaveFocus();
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();
    expect(status).toHaveFocus();
  });

  it('leaves the definition, its text and its references in use when every note fails', async () => {
    const server = codeServer();
    server.links = [
      anchor('pricing.md', DISCOUNT, 'bulk_discount'),
      drifted(anchor('limits.md', DISCOUNT, 'bulk_discount'), 'changed'),
    ];
    server.instead = (tool, args) =>
      tool === 'read' && args['note']
        ? new ApiError(500, 'internal', 'The vault is away')
        : undefined;
    const { user, router } = open(server);
    const panel = await details();
    const alerts = await within(await linkedNotes()).findAllByRole('alert');
    expect(alerts).toHaveLength(2);
    expect(alerts[0]).toHaveTextContent('The vault is away');
    expect(await row('pricing')).toHaveTextContent(
      'Its note could not be read. Whether a newer line replaces this one is not known.',
    );
    // What `links` said of the code is still said.
    expect(await row('limits')).toHaveTextContent('The code has changed since this line cited it.');
    expect(await within(panel).findByRole('rowheader', { name: '7' })).toBeVisible();
    expect(within(panel).getByRole('link', { name: 'Open in the code reader' })).toHaveAttribute(
      'href',
      expect.stringContaining('/inspect?anchor=code'),
    );
    await user.click(await within(panel).findByRole('button', { name: 'place_order' }));
    expect(await screen.findByRole('heading', { level: 2, name: 'place_order' })).toHaveFocus();
    expect(new URLSearchParams(router.state.location.search).get('symbol')).toBe('place_order');
  });

  it('says that a replacement could not be read when reading it failed, and names nothing of it', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const by = lineLoc('later/pricing-2027.md', 5);
    server.links = [pricing];
    server.notes = [replaced(pricing, by), noteLine(by, 'The wording for 2027')];
    let away = true;
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] === by.note && away
        ? new ApiError(500, 'internal', 'Try later')
        : undefined;
    const { user } = open(server);
    const rule = await row('pricing');
    const replacement = await within(rule).findByRole('list', { name: 'Replacement' });
    expect(await within(replacement).findByRole('alert')).toHaveTextContent('Try later');
    expect(replacement).toHaveTextContent(
      'A line that replaces it is recorded, but reading it failed.',
    );
    expect(replacement).not.toHaveTextContent(/pricing-2027|2027/);
    expect(within(replacement).queryByRole('link')).toBeNull();
    // The line itself is still marked: that it was replaced is known.
    expect(rule.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);

    away = false;
    await user.click(within(replacement).getByRole('button', { name: 'Try again' }));
    expect(within(replacement).getByRole('listitem')).toHaveFocus();
    expect(
      await within(replacement).findByRole('link', {
        name: 'pricing-2027: the line that replaces it',
      }),
    ).toHaveAttribute(
      'href',
      `/inspect?vault=eng&note=later%2Fpricing-2027.md&line=${by.line_id ?? ''}`,
    );
  });
});

describe('when only a part is covered', () => {
  it('asks about the first lines at once, and about the others when told to', async () => {
    const server = codeServer();
    const names = Array.from({ length: 10 }, (_, i) => `rule-${'x'.repeat(i)}.md`);
    server.links = names.map((name) => anchor(name, DISCOUNT, 'bulk_discount'));
    const { noteReads, user } = open(server);
    const linked = await linkedNotes();
    await waitFor(() =>
      expect(within(linked).getAllByText(/No newer line replaces it/)).toHaveLength(8),
    );
    expect(noteReads().map((c) => c.args['note'])).not.toContain(names[8]);

    await user.click(within(linked).getByRole('button', { name: 'Show all 10' }));
    const ninth = await row('rule-xxxxxxxx');
    expect(ninth).toHaveTextContent('Not checked for a replacement yet.');
    expect(ninth).not.toHaveTextContent('No newer line replaces it');
    expect(noteReads().map((c) => c.args['note'])).not.toContain(names[8]);
    expect(noteReads().map((c) => c.args['note'])).not.toContain(names[9]);

    await user.click(within(ninth).getByRole('button', { name: 'Check this line' }));
    expect(await within(ninth).findByText(/No newer line replaces it/)).toBeVisible();
    // The button went away under the focus, which stays in the row it was in.
    expect(ninth.querySelector('[data-standing]')).toHaveFocus();
    expect(ninth.querySelector('[data-standing]')).toHaveAttribute('aria-live', 'polite');
    // The rows that were read without being asked do not speak.
    expect((await row('rule-')).querySelector('[data-standing]')).not.toHaveAttribute('aria-live');
    expect(noteReads().map((c) => c.args['note'])).toContain(names[8]);
    expect(noteReads().map((c) => c.args['note'])).not.toContain(names[9]);
  });

  it('does not say that nothing replaces a line the note no longer has there', async () => {
    const server = codeServer();
    server.links = [
      anchor('moved.md', DISCOUNT, 'bulk_discount'),
      anchor('long-note.md', DISCOUNT, 'bulk_discount'),
    ];
    const without = (note: string, truncated: boolean): ReadResult => ({
      loc: { vault: 'eng', note, checksum: 'sha256:1', lines: [3, 3] },
      text: '- [rule] Another line now\n',
      truncated,
      lines: [],
    });
    server.instead = (tool, args) => {
      const note = args['note'];
      if (tool !== 'read' || typeof note !== 'string') return undefined;
      return without(note, note === 'long-note.md');
    };
    open(server);
    expect(
      await within(await row('moved')).findByText(
        'The line is not where the index placed it in its note. Whether a newer line replaces this one is not known.',
      ),
    ).toBeVisible();
    expect(
      await within(await row('long-note')).findByText(
        'The line is not in the part of its note that was read. Whether a newer line replaces this one is not known.',
      ),
    ).toBeVisible();
    expect(await linkedNotes()).not.toHaveTextContent('No newer line replaces it');
  });

  it('does not say that nothing replaces a line whose record the server shortened', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    server.links = [pricing];
    server.notes = [lineOf(pricing, { cut: true })];
    open(server);
    const rule = await row('pricing');
    expect(
      await within(rule).findByText(
        'The server shortened this line’s record, so a line that replaces it may be missing here.',
      ),
    ).toBeVisible();
    expect(rule).not.toHaveTextContent('No newer line replaces it');
  });

  it('checks a line the server says cites the symbol, and says its code was not compared', async () => {
    const server = codeServer();
    const cited = lineLoc('review.md', 6);
    const by = lineLoc('review.md', 8);
    server.notes = [
      noteLine(cited, 'Reviewed with the pricing team', {
        valid: { from: '2026-03-01', to: '2026-03-10' },
        superseded_by: [by],
      }),
      noteLine(by, 'Reviewed again'),
    ];
    server.instead = (tool, args) =>
      tool === 'read' && args['repo']
        ? {
            loc: { repo: REPO, path: DISCOUNT, commit: HEAD, lines: [7, 9] },
            text: 'pub fn bulk_discount(items: usize) -> Discount {\n    Discount\n}\n',
            truncated: false,
            cited_by: [cited],
          }
        : undefined;
    open(server);
    const line = await row('review');
    expect(await within(line).findByText('Reviewed again')).toBeVisible();
    expect(line.querySelector('[data-drift]')).toBeNull();
    expect(line).toHaveTextContent(
      'How this code compares with what the line cited was not listed.',
    );
    expect(line.textContent).not.toMatch(COMPLIANCE);
  });

  it('asks nothing about the lines linked to a file or a directory', async () => {
    const server = codeServer();
    server.links = [anchor('pricing.md', DISCOUNT, 'bulk_discount')];
    const { noteReads } = open(
      server,
      `/atlas?${new URLSearchParams({ repo: REPO, path: DISCOUNT }).toString()}`,
    );
    const linked = await linkedNotes();
    expect(await within(linked).findByRole('link', { name: 'pricing' })).toBeVisible();
    await within(await details()).findByRole('rowheader', { name: '7' });
    expect(linked).not.toHaveTextContent('These lines refer to this code');
    expect(noteReads()).toEqual([]);
  });
});

describe('what a record says of a line', () => {
  const loc = lineLoc('pricing.md', 3);
  const by = lineLoc('pricing.md', 9);
  const read = (...lines: ReturnType<typeof noteLine>[]): ReadResult => ({
    loc: { vault: 'eng', note: 'pricing.md', checksum: 'sha256:0' },
    text: '',
    truncated: false,
    lines: lines.map((l) => l.line),
  });
  const NOW = new Date(2026, 5, 1);

  it('asks for a line by its vault, note and span, and not for one it cannot name', () => {
    expect(lineRead(loc)).toEqual({
      note: 'pricing.md',
      vault: 'eng',
      lines: [3, 3],
      verbosity: 'detailed',
    });
    expect(
      lineRead({ vault: 'eng', note: 'pricing.md', checksum: 'sha256:0', line_id: 'a' }),
    ).toEqual({ note: 'pricing.md', vault: 'eng', verbosity: 'detailed' });
    expect(
      lineRead({ vault: 'eng', note: 'pricing.md', checksum: 'sha256:0', lines: [3, 3] }),
    ).toBeNull();
    expect(lineRead({ ...loc, cut: true })).toBeNull();
  });

  it('takes no line of another vault, note or id for it', () => {
    const mine = noteLine(loc, 'Mine');
    expect(lineIn(read(mine), loc)?.line).toBe(mine.line);
    expect(lineIn(read(noteLine({ ...loc, vault: 'ops' }, 'Theirs')), loc)).toBeUndefined();
    expect(lineIn(read(noteLine({ ...loc, note: 'other.md' }, 'Theirs')), loc)).toBeUndefined();
    expect(lineIn(read(noteLine({ ...loc, line_id: 'ffff' }, 'Theirs')), loc)).toBeUndefined();
    expect(lineIn(read(), loc)).toBeUndefined();
    expect(lineIn({ loc: read().loc, text: '', truncated: false }, loc)).toBeUndefined();
    // Two identical lines share an id: the one at the place asked for.
    const twin = noteLine({ ...loc, lines: [7, 7] }, 'Mine');
    expect(lineIn(read(twin, mine), loc)?.line).toBe(mine.line);
    expect(lineIn(read(twin), loc)?.line).toBe(twin.line);
  });

  it('says a read was partial when it was truncated or cut', () => {
    expect(readInPart(read())).toBe(false);
    expect(readInPart({ ...read(), truncated: true })).toBe(true);
    expect(readInPart({ ...read(), cut: true })).toBe(true);
  });

  it('is replaced from the day its first replacement starts, and not before', () => {
    const line = noteLine(loc, 'Old', {
      valid: { from: '2026-03-01', to: '2026-03-10' },
      superseded_by: [by],
    });
    const on = (now: Date) => standingOf(line.line, line.raw, read(line), now);
    expect(on(NOW)).toEqual({
      state: 'replaced',
      text: 'Replaced on 2026-03-10. It was current from 2026-03-01 until then.',
      replaced: true,
      by: [by],
      shortened: false,
    });
    expect(on(new Date(2026, 2, 9))).toMatchObject({ state: 'current', replaced: false, by: [by] });
    expect(on(new Date(2026, 2, 10))).toMatchObject({ state: 'replaced', replaced: true });
  });

  it('takes the start of a replacement in the same span from that line', () => {
    // The line has an end of its own, so only the replacement says when it starts.
    const line = noteLine(loc, 'Old @effective[2026-03-01,2026-09-01)', {
      valid: { from: '2026-03-01', to: '2026-09-01' },
      superseded_by: [by],
    });
    const later = noteLine(by, 'New', { valid: { from: '2026-08-01' } });
    expect(standingOf(line.line, line.raw, read(line, later), NOW)).toMatchObject({
      state: 'current',
      replaced: false,
      text: 'Current since 2026-03-01. A newer line replaces it from 2026-08-01.',
    });
    // Without it, a replacement of unknown start counts as started.
    expect(standingOf(line.line, line.raw, read(line), NOW)).toMatchObject({
      state: 'replaced',
      replaced: true,
    });
  });

  it('is not replaced by an end of its own, and says when its record was shortened', () => {
    const ended = noteLine(loc, 'Old', { valid: { from: '2026-03-01', to: '2026-04-01' } });
    expect(standingOf(ended.line, ended.raw, read(ended), NOW)).toMatchObject({
      state: 'ended',
      replaced: false,
      by: [],
      shortened: false,
    });
    const cut = noteLine(loc, 'Old', { cut: true });
    expect(standingOf(cut.line, cut.raw, read(cut), NOW)).toMatchObject({
      state: 'current',
      by: [],
      shortened: true,
    });
  });

  it('claims of the code only what the comparison of its bytes shows', () => {
    const states = [undefined, 'none', 'changed', 'gone', 'unresolved'] as const;
    const said = states.flatMap((drift) => [codeText(drift, false), codeText(drift, true)]);
    expect(said.filter((text) => text === null)).toHaveLength(1);
    expect(codeText('none', false)).toBeNull();
    for (const text of said) expect(text ?? '').not.toMatch(COMPLIANCE);
    expect(codeText('none', true)).toMatch(/Nothing here shows that it follows the replacement/);
    expect(codeText('changed', true)).toMatch(/Whether it follows the replacement is not shown/);
    expect(codeText('changed', false)).toMatch(/Whether it still does what the line says is not/);
    expect(codeText(undefined, true)).toBe(codeText(undefined, false));
    expect(codeText('gone', false)).toMatch(/no longer in the newest version/);
    expect(codeText('unresolved', false)).toMatch(/could not be compared/);
  });
});
