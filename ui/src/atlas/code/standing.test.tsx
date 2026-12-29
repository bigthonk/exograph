// Which linked lines still stand after a symbol changes (issue 1374): a line a newer one
// replaced is marked and its replacement linked, a reference is kept apart from what the
// code does, and what could not be read is said to be unknown. The notes are invented.

import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { Drift, Link, NoteLoc, ReadArgs, ReadResult, Session } from '../../api/generated';
import { publishMemoryChange } from '../../live/changes';
import { currentDay, today } from '../../provenance';
import { SESSION } from '../../test/fixtures';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import type { Graph } from '../types';
import type { Compared } from './anchors';
import { codeText } from './row';
import {
  lineIn,
  lineRead,
  readInPart,
  readRow,
  rowView,
  standingOf,
  writtenIn,
  type RowReading,
} from './standing';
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
  /compl(y|ies|iant|iance)|conform|implement|enforce|satisf|violat|in force|still (appl|do)|obey/i;

beforeAll(() => import('../AtlasPage'), 30_000);
beforeEach(quietCanvas);

function open(server: CodeServer, path = SYMBOL, session?: () => Session) {
  const client = graphClient({ answer: () => NO_NOTES });
  // Who the tab's token names, asked again at each sign-in.
  if (session) client.session = () => Promise.resolve(session());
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
  // The part of the row that asks is fetched apart: the row is whole once it is in place.
  await waitFor(() => {
    if (!item.querySelector('[tabindex="-1"]')) throw new Error(`the row of ${note} is loading`);
  });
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
      'The symbol is as it was when the replaced line cited it. Nothing here shows that the code follows the replacement.',
    );

    const limit = await row('limits');
    expect(await within(limit).findByText('Current since 2026-03-01.')).toBeVisible();
    expect(limit.querySelector('[data-drift]')).toHaveAttribute('data-drift', 'changed');
    expect(limit.querySelector('[data-mark="superseded"]')).toBeNull();
    expect(within(limit).queryByRole('list', { name: 'Replacement' })).toBeNull();
    expect(limit).toHaveTextContent('No newer line replaces it, among the notes you can read.');
    expect(limit).toHaveTextContent(
      'The symbol has changed since this line cited it. Whether the code does what the line says is not shown here.',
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
    expect(linked).not.toHaveTextContent('has changed');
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
    expect(await row('limits')).toHaveTextContent(
      'The symbol has changed since this line cited it.',
    );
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
      'A line that replaces it is recorded, but it could not be read now.',
    );
    expect(replacement).not.toHaveTextContent(/pricing-2027|2027/);
    expect(within(replacement).queryByRole('link')).toBeNull();
    // The line itself is still marked: that it was replaced is known.
    expect(rule.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);

    away = false;
    await user.click(within(replacement).getByRole('button', { name: 'Try again' }));
    // The whole row is read again, so the focus goes to what stays of it.
    expect(rule.querySelector('[tabindex="-1"]')).toHaveFocus();
    expect(
      await within(rule).findByRole('link', {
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
        'The server shortened this line’s record, so a line that replaces it may be missing here. Whether a newer line replaces this one is not known.',
      ),
    ).toBeVisible();
    expect(rule).not.toHaveTextContent('No newer line replaces it');
    // Nor that it is current: what would say otherwise may have been cut off.
    expect(rule).not.toHaveTextContent('Current since');
    expect(rule.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'unknown');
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
      'How this code compares with what the line cited is not known here.',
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

describe('what was read before does not outlast a later reading', () => {
  it('takes a replacement off the page when it can no longer be read', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    const by = lineLoc('later/pricing-2027.md', 5);
    server.links = [pricing];
    server.notes = [replaced(pricing, by), noteLine(by, 'The wording for 2027')];
    const { noteReads } = open(server);
    const rule = await row('pricing');
    const replacement = await within(rule).findByRole('list', { name: 'Replacement' });
    expect(await within(replacement).findByText('The wording for 2027')).toBeVisible();

    // The line still says what replaces it, and that line is no longer served.
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] === by.note
        ? new ApiError(404, 'not_found', `no note ${by.note}`)
        : undefined;
    act(() => {
      publishMemoryChange('write');
    });
    expect(await within(rule).findByText(/it cannot be read here now/)).toBeVisible();
    const panel = await details();
    expect(panel).not.toHaveTextContent(/The wording for 2027|pricing-2027/);
    expect(within(rule).getByRole('list', { name: 'Replacement' }).querySelector('a')).toBeNull();
    expect(panel.innerHTML).not.toContain(by.line_id ?? 'none');
    // That it was replaced is still known.
    expect(rule.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);
    expect(noteReads().length).toBeGreaterThan(2);
  });

  it('stops saying that nothing replaces a line once its note fails, and asks no more by itself', async () => {
    const server = codeServer();
    server.links = [anchor('pricing.md', DISCOUNT, 'bulk_discount')];
    const { noteReads, user } = open(server);
    const rule = await row('pricing');
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();

    let away = true;
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] && away ? new ApiError(500, 'internal', 'Away') : undefined;
    act(() => {
      publishMemoryChange('write');
    });
    expect(await within(rule).findByRole('alert')).toHaveTextContent('Away');
    expect(rule).not.toHaveTextContent('No newer line replaces it');
    expect(rule).not.toHaveTextContent('Current since');
    expect(rule).toHaveTextContent('Whether a newer line replaces this one is not known.');
    // A failure that is shown waits for the person: a later change of the memory does not ask.
    const asked = noteReads().length;
    act(() => {
      publishMemoryChange('write');
    });
    await new Promise((resolve) => setTimeout(resolve, 1500));
    expect(noteReads()).toHaveLength(asked);

    away = false;
    await user.click(within(rule).getByRole('button', { name: 'Try again' }));
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();
  });

  it('keeps what it shows while it reads again, and shows nothing of it while the person waits', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    server.links = [pricing];
    const stands = lineOf(pricing);
    const lateAnswer: ReadResult = {
      loc: { vault: 'eng', note: 'pricing.md', checksum: 'sha256:0', lines: [3, 3] },
      text: `${stands.raw}\n`,
      truncated: false,
      lines: [stands.line],
    };
    const { user } = open(server);
    const rule = await row('pricing');
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();
    let release = () => {};
    const held = new Promise<undefined>((resolve) => {
      release = () => {
        resolve(undefined);
      };
    });
    let hold = true;
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] && hold
        ? held.then(() => {
            throw new ApiError(404, 'not_found', 'no note');
          })
        : undefined;
    act(() => {
      publishMemoryChange('write');
    });
    await new Promise((resolve) => setTimeout(resolve, 1200));
    // The quiet reading is on its way: the last answer stays, without a loading line.
    expect(rule).toHaveTextContent('No newer line replaces it');
    expect(rule).not.toHaveTextContent('Checking for a replacement');
    hold = false;
    release();
    await waitFor(() => expect(rule).not.toHaveTextContent('No newer line replaces it'));

    // Asked for by the person: the failure is not left standing while the answer is on its way.
    let answer = () => {};
    const waiting = new Promise<undefined>((resolve) => {
      answer = () => {
        resolve(undefined);
      };
    });
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] ? waiting.then(() => lateAnswer) : undefined;
    await user.click(within(rule).getByRole('button', { name: 'Try again' }));
    expect(await within(rule).findByText('Checking for a replacement…')).toBeVisible();
    expect(rule).not.toHaveTextContent('Its note cannot be read here now');
    answer();
    expect(await within(rule).findByText(/No newer line replaces it/)).toBeVisible();
  });
});

describe('while a wait the server asked for runs', () => {
  const NOON = new Date(2026, 5, 1, 12);
  const notesRead = (reads: Array<{ args: Record<string, unknown> }>) => [
    ...new Set(reads.map(({ args }) => `${String(args['vault'])}/${String(args['note'])}`)),
  ];

  it('shows the next sign-in, in another vault, only the time that is left, and asks for nothing', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: NOON });
    try {
      // The first person reads `eng`. The line that replaces her rule is refused for a
      // minute, and the server's message names a note of hers.
      const server = codeServer();
      const mine = anchor('pricing.md', DISCOUNT, 'bulk_discount');
      const plan = lineLoc('board/merger-plan.md', 4);
      server.links = [mine];
      server.notes = [replaced(mine, plan), noteLine(plan, 'Prices after the merger')];
      const refusal = new ApiError(
        503,
        'internal',
        'eng/board/merger-plan.md is being rewritten',
        { error: { code: 'internal', message: 'eng/board/merger-plan.md is being rewritten' } },
        undefined,
        60,
      );
      server.instead = (tool, args) =>
        tool === 'read' && args['note'] === plan.note ? refusal : undefined;
      let session: Session = { ...SESSION, mode: 'hosted' };
      const { noteReads, user } = open(server, SYMBOL, () => session);
      // Her own row shows what the server answered her.
      expect(await within(await row('pricing')).findByRole('alert')).toHaveTextContent(
        'eng/board/merger-plan.md is being rewritten',
      );

      // She signs out, and another person signs in, in the same tab: the client is the
      // tab's. He reads `ops`, and nothing of `eng`.
      await user.click(screen.getByRole('button', { name: 'Sign out' }));
      session = {
        ...session,
        caller: { ...session.caller, actor: 'person:bo' },
        vaults: { read: ['ops'], write: [] },
      };
      const theirs = anchor('refunds.md', DISCOUNT, 'bulk_discount', 'ops');
      const next = lineLoc('refunds-2027.md', 5, 'ops');
      server.links = [theirs];
      server.notes = [replaced(theirs, next), noteLine(next, 'Refunds within thirty days')];
      server.instead = () => undefined;
      const before = noteReads().length;
      await user.type(await screen.findByLabelText('Token'), 'exg_second');
      await user.click(screen.getByRole('button', { name: 'Sign in' }));

      const rule = await row('refunds');
      const replacement = await within(rule).findByRole('list', { name: 'Replacement' });
      // Nothing of the answer the first person was given: not its message, its code, or
      // the words a failure of this row's own would be shown with.
      expect(document.body).not.toHaveTextContent(/merger|rewritten|board\//i);
      expect(document.body.innerHTML).not.toMatch(/merger|rewritten|board\//i);
      expect(await details()).not.toHaveTextContent(/internal|503/);
      expect(within(rule).queryByRole('alert')).toBeNull();
      expect(rule).not.toHaveTextContent(/The server is busy|could not be read/);
      // What the page says by itself, and how long the wait still is.
      expect(replacement).toHaveTextContent(
        'A line that replaces it is recorded, but it was not asked for: the server asked for time before more is read.',
      );
      expect(replacement).toHaveTextContent('You can try again in 1 minute.');
      // And nothing of the line that was not read.
      expect(replacement).not.toHaveTextContent(/refunds-2027|thirty/);
      expect(within(replacement).queryByRole('link')).toBeNull();
      expect(rule.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);
      // His line was read, in his vault. The line that replaces it was not asked for.
      expect(notesRead(noteReads().slice(before))).toEqual(['ops/refunds.md']);

      // Try again asks nothing before the wait is over.
      const again = within(replacement).getByRole('button', { name: 'Try again' });
      expect(again).toHaveAttribute('aria-disabled', 'true');
      const asked = noteReads().length;
      await user.click(again);
      expect(noteReads()).toHaveLength(asked);
      // The count goes down with the clock, and is not read out each second.
      vi.setSystemTime(new Date(NOON.getTime() + 20_000));
      const count = await within(replacement).findByText(
        'You can try again in 40 seconds.',
        {},
        { timeout: 4000 },
      );
      expect(count).toHaveAttribute('aria-hidden', 'true');
      expect(notesRead(noteReads().slice(before))).toEqual(['ops/refunds.md']);

      // The minute is over: now the line is asked for, and shown.
      vi.setSystemTime(new Date(NOON.getTime() + 60_000));
      await within(replacement).findByText(
        'You can try again now.',
        { selector: '[aria-hidden]' },
        { timeout: 4000 },
      );
      expect(within(replacement).getByRole('status')).toHaveTextContent('You can try again now.');
      expect(again).not.toHaveAttribute('aria-disabled');
      await user.click(again);
      expect(
        await within(rule).findByRole('link', { name: 'refunds-2027: the line that replaces it' }),
      ).toHaveAttribute(
        'href',
        `/inspect?vault=ops&note=refunds-2027.md&line=${next.line_id ?? ''}`,
      );
      expect(rule).toHaveTextContent('Refunds within thirty days');
      expect(notesRead(noteReads().slice(before))).toEqual([
        'ops/refunds.md',
        'ops/refunds-2027.md',
      ]);
    } finally {
      vi.useRealTimers();
    }
    // The count is of real seconds: two of them pass here.
  }, 20_000);

  it('shows a replacement the read of the whole note gave already, and asks for nothing more', async () => {
    const server = codeServer();
    // One symbol's rule is replaced by a line the server refuses for a minute.
    const limits = anchor('limits.md', DISCOUNT, 'bulk_discount');
    const busy = lineLoc('later/limits-2027.md', 5);
    // The rule of another symbol is linked without a span, so its whole note is read. The
    // line that replaces it is in that note.
    const pricing = anchor('pricing.md', 'src/api/orders.rs', 'place_order');
    if ('note' in pricing.from) delete pricing.from.lines;
    const corrected = lineLoc('pricing.md', 9);
    server.links = [limits, pricing];
    server.notes = [
      replaced(limits, busy),
      replaced(pricing, corrected),
      noteLine(corrected, 'Orders of five items get the discount', {
        category: 'supersedes',
        valid: { from: '2026-03-10' },
      }),
    ];
    server.instead = (tool, args) =>
      tool === 'read' && args['note'] === busy.note
        ? new ApiError(503, 'internal', 'Busy with limits-2027', undefined, undefined, 60)
        : undefined;
    const { noteReads, router } = open(server);
    expect(await within(await row('limits')).findByRole('alert')).toHaveTextContent(
      'Busy with limits-2027',
    );

    // The other symbol is opened within that minute.
    const before = noteReads().length;
    await act(() =>
      router.navigate(
        `/atlas?${new URLSearchParams({ repo: REPO, path: 'src/api/orders.rs', symbol: 'place_order' }).toString()}`,
      ),
    );
    const rule = await row('pricing');
    const replacement = await within(rule).findByRole('list', { name: 'Replacement' });
    // Its words, its dates and a link that names its vault, note and line.
    expect(
      await within(replacement).findByRole('link', { name: 'pricing: the line that replaces it' }),
    ).toHaveAttribute('href', `/inspect?vault=eng&note=pricing.md&line=${corrected.line_id ?? ''}`);
    expect(replacement).toHaveTextContent('Orders of five items get the discount');
    expect(replacement).toHaveTextContent('Current since 2026-03-10.');
    expect(rule.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'replaced');
    // Not that it was not read, and nothing of the other row's refusal.
    expect(rule).not.toHaveTextContent(/not asked for|could not be read|try again|Busy/i);
    expect(rule.querySelector('[data-held]')).toBeNull();
    expect(within(rule).queryByRole('button')).toBeNull();
    // Only the whole note was asked for: no read of the line that replaces it.
    const reads = noteReads().slice(before);
    expect(notesRead(reads)).toEqual(['eng/pricing.md']);
    for (const { args } of reads) expect(args).not.toHaveProperty('lines');
  });
});

describe('a line whose replacement says itself when it starts', () => {
  it('is not marked before then, though its own dates end later', async () => {
    const server = codeServer();
    const pricing = anchor('pricing.md', DISCOUNT, 'bulk_discount');
    // In another note, so only its own record says when it starts.
    const later = lineLoc('pricing-2099.md', 4);
    server.links = [pricing];
    server.notes = [
      {
        ...lineOf(pricing, {
          valid: { from: '2026-03-01', to: '2100-01-01' },
          superseded_by: [later],
        }),
        raw: '- [rule] What pricing.md says @effective[2026-03-01,2100-01-01) #stated (2026-03-01)',
      },
      noteLine(later, 'From 2099 on', { valid: { from: '2099-01-01' } }),
    ];
    open(server);
    const rule = await row('pricing');
    expect(await within(rule).findByText('From 2099 on')).toBeVisible();
    expect(rule.querySelector('[data-mark="superseded"]')).toBeNull();
    expect(rule.querySelector('[data-standing]')).toHaveAttribute('data-standing', 'current');
    expect(rule).toHaveTextContent(
      'Current since 2026-03-01. A newer line replaces it from 2099-01-01.',
    );
    expect(rule).toHaveTextContent('Not current yet. It starts on 2099-01-01.');
  });
});

describe('the day the rows count from', () => {
  it('is one for all of them: the server\u2019s, where a line it dated shows it is ahead', async () => {
    // Noon on June 1 for the reader. The server has dated a line June 2 already.
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
    try {
      const server = codeServer();
      const starting = anchor('starting.md', DISCOUNT, 'bulk_discount');
      const dated = anchor('dated.md', DISCOUNT, 'bulk_discount');
      server.links = [starting, dated];
      server.notes = [
        // Nothing in its own note tells that the server's day is June 2.
        lineOf(starting, { valid: { from: '2026-06-02' }, written: '2026-06-01' }),
        lineOf(dated, { written: '2026-06-02' }),
      ];
      open(server);
      expect(await within(await row('dated')).findByText(/Current since 2026-03-01/)).toBeVisible();
      const first = await row('starting');
      await waitFor(() => expect(first).toHaveTextContent('Current since 2026-06-02.'));
      expect(first).not.toHaveTextContent('Not current yet');
    } finally {
      vi.useRealTimers();
    }
  });

  it('is taken from the clock again for every row when one of them reads after midnight', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
    try {
      const server = codeServer();
      const names = Array.from({ length: 9 }, (_, i) => `rule-${'x'.repeat(i)}.md`);
      server.links = names.map((name) => anchor(name, DISCOUNT, 'bulk_discount'));
      // The first and the ninth start on June 2. Nothing the server wrote is dated then.
      server.notes = [0, 8].flatMap((i) => {
        const link = server.links[i];
        return link ? [lineOf(link, { valid: { from: '2026-06-02' } })] : [];
      });
      const { user } = open(server);
      await user.click(
        await within(await linkedNotes()).findByRole('button', { name: 'Show all 9' }),
      );
      const first = await row('rule-');
      const ninth = await row('rule-xxxxxxxx');
      expect(
        await within(first).findByText('Not current yet. It starts on 2026-06-02.'),
      ).toBeVisible();

      // The page stays open over midnight, and then the ninth row is asked for.
      vi.setSystemTime(new Date(2026, 5, 2, 9));
      await user.click(within(ninth).getByRole('button', { name: 'Check this line' }));
      expect(await within(ninth).findByText('Current since 2026-06-02.')).toBeVisible();
      // The first row counts from the same day, though it read nothing new.
      await waitFor(() => expect(first).toHaveTextContent('Current since 2026-06-02.'));
      expect(first).not.toHaveTextContent('Not current yet');
    } finally {
      vi.useRealTimers();
    }
  });

  it('is the reader\u2019s own where no line says otherwise', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
    try {
      const server = codeServer();
      const starting = anchor('starting.md', DISCOUNT, 'bulk_discount');
      server.links = [starting, anchor('dated.md', DISCOUNT, 'bulk_discount')];
      server.notes = [lineOf(starting, { valid: { from: '2026-06-02' }, written: '2026-06-01' })];
      open(server);
      expect(await within(await row('dated')).findByText(/Current since 2026-03-01/)).toBeVisible();
      expect(
        await within(await row('starting')).findByText('Not current yet. It starts on 2026-06-02.'),
      ).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('what the comparison of the code is of', () => {
  const based = (link: Link, drift: Drift['drift'], basis: Drift['basis']): Link => {
    if (link.drift) Object.assign(link.drift, { drift, basis });
    return link;
  };

  it('says that only the file was compared, when that is so', async () => {
    const server = codeServer();
    server.links = [based(anchor('parsed.md', DISCOUNT, 'bulk_discount'), 'changed', 'blob')];
    open(server);
    const line = await row('parsed');
    expect(line).toHaveTextContent(
      'The file has changed since this line cited it. Only the whole file was compared, so this symbol may be as it was. Whether the code does what the line says is not shown here.',
    );
    expect(line).not.toHaveTextContent('The symbol has changed');
  });

  it('says so too when that file is unchanged', async () => {
    const server = codeServer();
    server.links = [based(anchor('parsed.md', DISCOUNT, 'bulk_discount'), 'none', 'blob')];
    open(server);
    expect(await row('parsed')).toHaveTextContent(
      'The file is as it was when this line cited it: the whole file was compared, not this symbol alone.',
    );
  });

  it('shows no single comparison for a line that cites the symbol twice with two results', async () => {
    const server = codeServer();
    const twice = [
      anchor('twice.md', DISCOUNT, 'bulk_discount'),
      based(anchor('twice.md', DISCOUNT, 'bulk_discount'), 'changed', 'symbol'),
    ];
    for (const edges of [twice, [...twice].reverse()]) {
      server.links = edges;
      const { router } = open(server);
      const line = await row('twice');
      expect(line.querySelector('[data-drift]')).toBeNull();
      expect(line).toHaveTextContent(
        'This line cites this file more than once, and the comparisons differ. Open the line to see each.',
      );
      expect(within(await linkedNotes()).getAllByRole('link', { name: 'twice' })).toHaveLength(1);
      router.dispose();
      cleanup();
    }
  });
});

describe('a row that moves up', () => {
  it('is read once it is among the first, without being asked', async () => {
    const server = codeServer();
    const names = Array.from({ length: 9 }, (_, i) => `rule-${'x'.repeat(i)}.md`);
    server.links = names.map((name) => anchor(name, DISCOUNT, 'bulk_discount'));
    const { noteReads, user } = open(server);
    const linked = await linkedNotes();
    await user.click(await within(linked).findByRole('button', { name: 'Show all 9' }));
    const ninth = await row('rule-xxxxxxxx');
    expect(ninth).toHaveTextContent('Not checked for a replacement yet.');
    expect(noteReads().map((c) => c.args['note'])).not.toContain(names[8]);

    // The first line goes: the ninth is now the eighth.
    server.links = server.links.slice(1);
    act(() => {
      publishMemoryChange('write');
    });
    expect(await within(ninth).findByText(/No newer line replaces it/)).toBeVisible();
    expect(within(ninth).queryByRole('button', { name: 'Check this line' })).toBeNull();
  });
});

describe('what a record says of a line', () => {
  const loc = lineLoc('pricing.md', 3);
  const by = lineLoc('pricing.md', 9);
  /** A whole note of these lines, each at its number. */
  const read = (...lines: ReturnType<typeof noteLine>[]): ReadResult => {
    const number = (l: (typeof lines)[number]) => l.line.loc.lines?.[0] ?? 0;
    const text = Array.from(
      { length: Math.max(0, ...lines.map(number)) },
      (_, i) => lines.find((l) => number(l) === i + 1)?.raw ?? '',
    );
    return {
      loc: { vault: 'eng', note: 'pricing.md', checksum: 'sha256:0' },
      text: text.map((line) => `${line}\n`).join(''),
      truncated: false,
      lines: lines.map((l) => l.line),
    };
  };
  const NOW = new Date(2026, 5, 1);
  const DAY = today(NOW);
  const none = () => undefined;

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
    const on = (now: Date) => standingOf(line.line, line.raw, read(line), none, today(now));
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

  // The line has an end of its own, so only the replacement says when it starts.
  const ownEnd = noteLine(loc, 'Old @effective[2026-03-01,2026-09-01)', {
    valid: { from: '2026-03-01', to: '2026-09-01' },
    superseded_by: [by],
  });
  const later = noteLine(by, 'New', { valid: { from: '2026-08-01' } });
  const notYet = {
    state: 'current',
    replaced: false,
    text: 'Current since 2026-03-01. A newer line replaces it from 2026-08-01.',
  };

  it('takes the start of a replacement from that line, in the same span or read apart', () => {
    expect(standingOf(ownEnd.line, ownEnd.raw, read(ownEnd, later), none, DAY)).toMatchObject(
      notYet,
    );
    expect(
      standingOf(ownEnd.line, ownEnd.raw, read(ownEnd), () => '2026-08-01', DAY),
    ).toMatchObject(notYet);
    // With nothing read of it, a replacement of unknown start counts as started.
    expect(standingOf(ownEnd.line, ownEnd.raw, read(ownEnd), none, DAY)).toMatchObject({
      state: 'replaced',
      replaced: true,
    });
  });

  it('is not replaced by an end of its own', () => {
    const ended = noteLine(loc, 'Old', { valid: { from: '2026-03-01', to: '2026-04-01' } });
    expect(standingOf(ended.line, ended.raw, read(ended), none, DAY)).toMatchObject({
      state: 'ended',
      replaced: false,
      by: [],
      shortened: false,
    });
  });

  it('says of a shortened record only that it was replaced, when it shows that', () => {
    const cut = noteLine(loc, 'Old', { cut: true });
    expect(standingOf(cut.line, cut.raw, read(cut), none, DAY)).toEqual({
      state: 'unknown',
      text: null,
      replaced: false,
      by: [],
      shortened: true,
    });
    // A replacement dated later is listed: an earlier one may have been cut off.
    const cutLater = noteLine(loc, ownEnd.raw, { ...ownEnd.line, cut: true });
    expect(standingOf(cutLater.line, ownEnd.raw, read(cutLater, later), none, DAY)).toMatchObject({
      state: 'unknown',
      text: null,
      replaced: false,
      by: [by],
    });
    // The end is the server's: the day its first replacement starts, whatever was cut.
    const cutReplaced = noteLine(loc, 'Old', {
      valid: { from: '2026-03-01', to: '2026-03-10' },
      superseded_by: [by],
      cut: true,
    });
    expect(standingOf(cutReplaced.line, cutReplaced.raw, read(cutReplaced), none, DAY)).toEqual({
      state: 'replaced',
      text: 'Replaced on 2026-03-10. It was current from 2026-03-01 until then.',
      replaced: true,
      by: [by],
      shortened: true,
    });
  });

  it('names no day for a shortened record whose first replacement may be missing', () => {
    // The end is the line's own, so the day would come from the replacements listed, and
    // one that started sooner than this one may have been cut off.
    const started = noteLine(by, 'New', { valid: { from: '2026-04-01' } });
    const cutOwn = noteLine(loc, ownEnd.raw, { ...ownEnd.line, cut: true });
    const whole = standingOf(ownEnd.line, ownEnd.raw, read(ownEnd, started), none, DAY);
    expect(whole).toMatchObject({ state: 'replaced', text: 'Replaced on 2026-04-01.' });
    const cut = standingOf(cutOwn.line, ownEnd.raw, read(cutOwn, started), none, DAY);
    expect(cut).toEqual({
      state: 'replaced',
      text: 'A newer line replaces this one. The day it was first replaced is not known here.',
      replaced: true,
      by: [by],
      shortened: true,
    });
    expect(cut.text).not.toMatch(/\d{4}-\d{2}-\d{2}/);
    // The same when the replacement was read apart.
    expect(standingOf(cutOwn.line, ownEnd.raw, read(cutOwn), () => '2026-04-01', DAY).text).toBe(
      cut.text,
    );
  });

  describe('read as one row', () => {
    const failure = new ApiError(500, 'internal', 'Away');
    const gone = new ApiError(404, 'not_found', 'no note');
    /** A client that answers each `read` by the note it names, and by the span asked for. */
    const client = (notes: Record<string, ReadResult | ApiError>) => {
      const asked: ReadArgs[] = [];
      const call = (_tool: string, args: ReadArgs) => {
        asked.push(args);
        const answer = notes[args.note ?? ''] ?? gone;
        if (answer instanceof ApiError) return Promise.reject(answer);
        const [from, to] = args.lines ?? [1, Infinity];
        const inSpan = (answer.lines ?? []).filter((l) => {
          const n = l.loc.lines?.[0];
          return n !== undefined && n >= from && n <= to;
        });
        return Promise.resolve({ ...answer, lines: inSpan });
      };
      return { api: { call } as Parameters<typeof readRow>[0], asked };
    };
    const elsewhere = (n: number) => lineLoc(`other-${String(n)}.md`, 4);

    it('reads the line, then the first three lines that replace it, and no more', async () => {
      const others = [1, 2, 3, 4].map(elsewhere);
      const line = noteLine(loc, 'Old', { superseded_by: others });
      const { api, asked } = client({
        'pricing.md': read(line),
        'other-1.md': read(noteLine(others[0] ?? loc, 'First')),
        'other-2.md': failure,
      });
      const heard: Array<[string, string]> = [];
      const reading = await readRow(api, loc, undefined, (error, of) => {
        heard.push([error.code, of]);
      });
      expect(heard).toEqual([
        ['internal', 'replacement'],
        ['not_found', 'replacement'],
      ]);
      expect(asked.map((a) => a.note)).toEqual([
        'pricing.md',
        'other-1.md',
        'other-2.md',
        'other-3.md',
      ]);
      for (const args of asked) expect(args).toMatchObject({ vault: 'eng', verbosity: 'detailed' });
      expect(reading.by.map((b) => b.answer?.error?.code)).toEqual([
        undefined,
        'internal',
        'not_found',
      ]);
      const view = rowView(reading, loc, DAY);
      expect(view).toMatchObject({
        kind: 'line',
        more: 1,
        by: [{ kind: 'line' }, { kind: 'failed' }, { kind: 'failed' }],
      });
    });

    it('does not reject when the line cannot be read, and asks for nothing more', async () => {
      const { api, asked } = client({ 'pricing.md': failure });
      const heard: unknown[] = [];
      const reading = await readRow(api, loc, undefined, (error, of) => heard.push(error, of));
      expect(heard).toEqual([failure, 'line']);
      expect(reading).toEqual({ line: { error: failure }, by: [] });
      expect(asked).toHaveLength(1);
      expect(rowView(reading, loc, DAY)).toEqual({ kind: 'failed', error: failure });
    });

    it('says a line is absent, or was not asked for, without taking another for it', async () => {
      const cutPlace: NoteLoc = { ...elsewhere(1), cut: true };
      const moved = elsewhere(2);
      const line = noteLine(loc, 'Old', { superseded_by: [cutPlace, moved] });
      const { api, asked } = client({
        'pricing.md': read(line),
        'other-2.md': {
          ...read(noteLine({ ...moved, line_id: 'ffff' }, 'Another')),
          truncated: true,
        },
      });
      const reading = await readRow(api, loc);
      expect(asked.map((a) => a.note)).toEqual(['pricing.md', 'other-2.md']);
      expect(rowView(reading, loc, DAY)).toMatchObject({
        by: [{ kind: 'unasked' }, { kind: 'absent', inPart: true }],
        more: 0,
      });
      const absent: RowReading = { line: { data: read() }, by: [] };
      expect(rowView(absent, loc, DAY)).toEqual({ kind: 'absent', inPart: false });
    });

    it('reads nothing for a place it cannot ask for', async () => {
      const { api, asked } = client({ 'pricing.md': read(noteLine(loc, 'Old')) });
      await expect(readRow(api, { ...loc, cut: true })).rejects.toThrow('cannot be asked for');
      expect(asked).toHaveLength(0);
    });

    it('does not call a replacement replaced before the line read beside it has started', async () => {
      // B and C replace A. B has an end of its own in 2100, and C replaces B too, from 2099.
      const [b, c] = [elsewhere(1), elsewhere(2)];
      const a = noteLine(loc, 'A', {
        valid: { from: '2026-03-01', to: '2026-04-01' },
        superseded_by: [b, c],
      });
      const lineB = noteLine(b, 'B @effective[2026-04-01,2100-01-01)', {
        valid: { from: '2026-04-01', to: '2100-01-01' },
        superseded_by: [c],
      });
      const lineC = noteLine(c, 'C', { valid: { from: '2099-01-01' } });
      const { api } = client({
        'pricing.md': read(a),
        'other-1.md': read(lineB),
        'other-2.md': read(lineC),
      });
      const view = rowView(await readRow(api, loc), loc, DAY);
      if (view.kind !== 'line') throw new Error('a line');
      expect(view.standing.text).toMatch(/^Replaced on 2026-04-01\./);
      expect(view).toMatchObject({
        kind: 'line',
        standing: { state: 'replaced', replaced: true },
        by: [
          {
            kind: 'line',
            standing: {
              state: 'current',
              replaced: false,
              text: 'Current since 2026-04-01. A newer line replaces it from 2099-01-01.',
            },
          },
          { kind: 'line', standing: { state: 'later', replaced: false } },
        ],
      });
    });

    it('finds the start of a line that replaces a replacement in whatever the reading holds', async () => {
      // A is asked for without a span, so the whole of its note comes, C with it. B, in
      // another note, replaces A and has an end of its own in 2100. C replaces B from 2099.
      // A lists only B: nobody asked for C.
      const [b, c] = [elsewhere(1), lineLoc('pricing.md', 9)];
      const a = noteLine(loc, 'A', {
        valid: { from: '2026-03-01', to: '2026-04-01' },
        superseded_by: [b],
      });
      const lineB = noteLine(b, 'B @effective[2026-04-01,2100-01-01)', {
        valid: { from: '2026-04-01', to: '2100-01-01' },
        superseded_by: [c],
      });
      const lineC = noteLine(c, 'C', { valid: { from: '2099-01-01' } });
      const { api, asked } = client({ 'pricing.md': read(a, lineC), 'other-1.md': read(lineB) });
      const whole: NoteLoc = { ...loc };
      delete whole.lines;
      const reading = await readRow(api, whole);
      expect(asked.map((q) => q.note)).toEqual(['pricing.md', 'other-1.md']);
      expect(asked[0]).not.toHaveProperty('lines');
      expect(reading.line.data?.lines).toHaveLength(2);
      expect(rowView(reading, whole, DAY)).toMatchObject({
        by: [
          {
            kind: 'line',
            standing: {
              state: 'current',
              replaced: false,
              text: 'Current since 2026-04-01. A newer line replaces it from 2099-01-01.',
            },
          },
        ],
      });
      // Not a line of the same id in another note or vault.
      const astray = noteLine({ ...c, note: 'astray.md' }, 'C', { valid: { from: '2099-01-01' } });
      const other = client({ 'pricing.md': read(a, astray), 'other-1.md': read(lineB) });
      expect(rowView(await readRow(other.api, whole), whole, DAY)).toMatchObject({
        by: [{ kind: 'line', standing: { state: 'replaced', replaced: true } }],
      });
      // Asked for by its span, the note gives the one line, and C is not known.
      const spanned = client({ 'pricing.md': read(a, lineC), 'other-1.md': read(lineB) });
      const narrow = await readRow(spanned.api, loc);
      expect(spanned.asked[0]).toMatchObject({ lines: [3, 3] });
      expect(narrow.line.data?.lines).toHaveLength(1);
      expect(rowView(narrow, loc, DAY)).toMatchObject({
        by: [{ kind: 'line', standing: { state: 'replaced', replaced: true } }],
      });
    });

    it('asks for no line that replaces another while a wait the server asked for runs', async () => {
      vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
      try {
        const refusal = new ApiError(429, 'refused', 'Later.', undefined, undefined, 60);
        const [b, c] = [elsewhere(1), elsewhere(2)];
        const notes = {
          'pricing.md': read(noteLine(loc, 'Old', { superseded_by: [b, c] })),
          'other-1.md': refusal,
          'other-2.md': read(noteLine(c, 'C')),
        };
        const { api, asked } = client(notes);
        const heard: ApiError[] = [];
        const hear = (error: ApiError) => heard.push(error);
        // Both are asked for together: the one was on its way when the other was refused.
        const first = await readRow(api, loc, undefined, hear);
        expect(asked.map((q) => q.note)).toEqual(['pricing.md', 'other-1.md', 'other-2.md']);
        expect(first.by.map((r) => r.answer?.error)).toEqual([refusal, undefined]);
        expect(heard).toEqual([refusal]);

        // Twenty seconds on the row is read again, or another row replaced by the same line.
        vi.setSystemTime(new Date(2026, 5, 1, 12, 0, 20));
        const second = await readRow(api, loc, undefined, hear);
        // The line itself is asked for. Neither line that replaces it is.
        expect(asked.map((q) => q.note).slice(3)).toEqual(['pricing.md']);
        // Each answer is when the wait is over, and nothing else: no word of the refusal.
        const until = new Date(2026, 5, 1, 12, 1, 0).getTime();
        expect(second.by.map((r) => r.answer)).toStrictEqual([{ until }, { until }]);
        expect(JSON.stringify(second)).not.toMatch(/Later|refused|429/);
        expect(rowView(second, loc, DAY)).toMatchObject({
          by: [
            { kind: 'held', until },
            { kind: 'held', until },
          ],
        });
        // Nobody is told twice of one refusal.
        expect(heard).toEqual([refusal]);
        // The wait is that server's: another client is not held to it.
        const apart = client(notes);
        await readRow(apart.api, loc);
        expect(apart.asked).toHaveLength(3);

        // The minute is over.
        vi.setSystemTime(new Date(2026, 5, 1, 12, 1, 0));
        await readRow(api, loc, undefined, hear);
        expect(asked.map((q) => q.note).slice(4)).toEqual([
          'pricing.md',
          'other-1.md',
          'other-2.md',
        ]);
        expect(heard).toEqual([refusal, refusal]);
      } finally {
        vi.useRealTimers();
      }
    });

    it('keeps the longer of two waits, and asks for the line itself in any case', async () => {
      vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
      try {
        const long = new ApiError(503, 'internal', 'Busy.', undefined, undefined, 90);
        const short = new ApiError(429, 'refused', 'Later.', undefined, undefined, 10);
        const [b, c] = [elsewhere(1), elsewhere(2)];
        const notes: Record<string, ReadResult | ApiError> = {
          'pricing.md': read(noteLine(loc, 'Old', { superseded_by: [b, c] })),
          'other-1.md': long,
          'other-2.md': short,
        };
        const { api, asked } = client(notes);
        await readRow(api, loc);
        vi.setSystemTime(new Date(2026, 5, 1, 12, 0, 30));
        // The line itself was refused this time: it is asked for all the same.
        notes['pricing.md'] = short;
        expect(await readRow(api, loc)).toEqual({ line: { error: short }, by: [] });
        expect(asked).toHaveLength(4);
        notes['pricing.md'] = read(noteLine(loc, 'Old', { superseded_by: [b] }));
        const again = await readRow(api, loc);
        expect(asked).toHaveLength(5);
        expect(again.by[0]?.answer).toStrictEqual({
          until: new Date(2026, 5, 1, 12, 1, 30).getTime(),
        });
      } finally {
        vi.useRealTimers();
      }
    });

    it('takes a line that replaces another from the read of the line itself, while a wait keeps it from being asked for', async () => {
      vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 1, 12) });
      try {
        const until = new Date(2026, 5, 1, 12, 1, 0).getTime();
        const busy = new ApiError(503, 'internal', 'Busy.', undefined, undefined, 60);
        // The line at 9 of the same note replaces the row's line, and so does one elsewhere.
        const [near, far] = [lineLoc('pricing.md', 9), elsewhere(1)];
        const old = noteLine(loc, 'Old', {
          valid: { from: '2026-03-01', to: '2026-03-10' },
          superseded_by: [near, far],
        });
        const fresh = noteLine(near, 'Corrected', { valid: { from: '2026-03-10' } });
        const notes: Record<string, ReadResult | ApiError> = {
          'pricing.md': read(old, fresh),
          'other-1.md': read(noteLine(far, 'Far')),
          'busy.md': busy,
        };
        const { api, asked } = client(notes);
        const heard: ApiError[] = [];
        // The read of another row is refused for a minute.
        await readRow(api, lineLoc('busy.md', 2), undefined, (error) => heard.push(error));
        expect(heard).toEqual([busy]);

        // Read without a span, the note comes whole, and the line at 9 with it.
        const whole: NoteLoc = { ...loc };
        delete whole.lines;
        const reading = await readRow(api, whole, undefined, (error) => heard.push(error));
        expect(asked.map((q) => q.note)).toEqual(['busy.md', 'pricing.md']);
        expect(asked[1]).not.toHaveProperty('lines');
        expect(reading.by[0]?.answer).toBe(reading.line);
        // The line in another note is not in hand, and is not asked for.
        expect(reading.by[1]?.answer).toStrictEqual({ until });
        expect(heard).toEqual([busy]);
        expect(rowView(reading, whole, DAY)).toMatchObject({
          kind: 'line',
          standing: {
            state: 'replaced',
            replaced: true,
            text: 'Replaced on 2026-03-10. It was current from 2026-03-01 until then.',
          },
          by: [
            {
              kind: 'line',
              loc: near,
              raw: fresh.raw,
              standing: { state: 'current', replaced: false, text: 'Current since 2026-03-10.' },
            },
            { kind: 'held', until },
          ],
        });

        // Asked for by its span, the note gives the one line: neither is in hand.
        const narrow = await readRow(api, loc);
        expect(asked.slice(2)).toMatchObject([{ note: 'pricing.md', lines: [3, 3] }]);
        expect(narrow.by.map((b) => b.answer)).toStrictEqual([{ until }, { until }]);

        // A line of the same id in another note or vault is not the one that replaces it.
        const astray = [
          noteLine({ ...far, note: 'pricing.md' }, 'Astray'),
          noteLine({ ...far, vault: 'ops' }, 'Astray'),
        ];
        notes['pricing.md'] = read(noteLine(loc, 'Old', { superseded_by: [far] }), ...astray);
        const other = await readRow(api, whole);
        expect(other.line.data?.lines).toHaveLength(3);
        expect(other.by.map((b) => b.answer)).toStrictEqual([{ until }]);
        // Nor is another line at that place of the note.
        notes['pricing.md'] = read(
          noteLine(loc, 'Old', { superseded_by: [near] }),
          noteLine({ ...near, line_id: 'ffff' }, 'Another'),
        );
        const moved = await readRow(api, whole);
        expect(moved.line.data?.lines).toHaveLength(2);
        expect(moved.by.map((b) => b.answer)).toStrictEqual([{ until }]);

        // Nor is a line of that id elsewhere in the note. Identical lines share an id: read
        // by its span, the replaced line would stand in for the one that replaces it.
        const twin: NoteLoc = { ...loc, lines: [9, 9] };
        const first = noteLine(loc, 'The same words', {
          valid: { from: '2026-03-01', to: '2026-03-10' },
          superseded_by: [twin],
        });
        const second = noteLine(twin, 'The same words', { valid: { from: '2026-03-10' } });
        notes['pricing.md'] = read(first, second);
        const spanned = await readRow(api, loc);
        expect(spanned.line.data?.lines).toEqual([first.line]);
        expect(spanned.by.map((b) => b.answer)).toStrictEqual([{ until }]);
        // Where the whole note was read, it is the line at the place the record names.
        const both = await readRow(api, whole);
        expect(both.by[0]?.answer).toBe(both.line);
        expect(rowView(both, whole, DAY)).toMatchObject({
          standing: { state: 'replaced' },
          by: [{ kind: 'line', loc: twin, standing: { state: 'current', replaced: false } }],
        });
        // A place without a number is known from the whole note, as a read of it would be.
        const unplaced: NoteLoc = { ...near };
        delete unplaced.lines;
        notes['pricing.md'] = read(noteLine(loc, 'Old', { superseded_by: [unplaced] }), fresh);
        const known = await readRow(api, whole);
        expect(known.by[0]?.answer).toBe(known.line);
        // And not from a span: the line of that id in it may be another, here the row's own.
        notes['pricing.md'] = read(noteLine(loc, 'The same words', { superseded_by: [whole] }));
        const own = await readRow(api, loc);
        expect(own.line.data?.lines).toHaveLength(1);
        expect(own.by.map((b) => b.answer)).toStrictEqual([{ until }]);
        // Nothing but the lines themselves was asked for since the refusal.
        expect(asked.slice(1).map((q) => q.note)).toEqual(Array(8).fill('pricing.md'));

        // When the minute is over, each is asked for again.
        vi.setSystemTime(until);
        notes['pricing.md'] = read(old, fresh);
        await readRow(api, whole);
        expect(asked.slice(9)).toMatchObject([
          { note: 'pricing.md' },
          { note: 'pricing.md', lines: [9, 9] },
          { note: 'other-1.md', lines: [4, 4] },
        ]);
      } finally {
        vi.useRealTimers();
      }
    });

    it('counts the line and what replaces it from one day, the server\u2019s where that is ahead', async () => {
      // The reader's day is June 1. The server has dated the replacement June 2 already,
      // and it starts that day. Nothing the read of the line itself holds tells so.
      const next = elsewhere(1);
      const old = noteLine(loc, 'Old', {
        valid: { from: '2026-03-01', to: '2026-06-02' },
        superseded_by: [next],
        written: '2026-03-01',
      });
      const fresh = noteLine(next, 'New', { valid: { from: '2026-06-02' }, written: '2026-06-02' });
      const { api } = client({ 'pricing.md': read(old), 'other-1.md': read(fresh) });
      const reading = await readRow(api, loc);
      expect(writtenIn(reading)).toEqual(['2026-03-01', '2026-06-02']);
      const day = currentDay(writtenIn(reading), NOW);
      expect(day).toBe('2026-06-02');
      expect(rowView(reading, loc, day)).toMatchObject({
        standing: { state: 'replaced', replaced: true },
        by: [{ kind: 'line', standing: { state: 'current', text: 'Current since 2026-06-02.' } }],
      });
      // On the reader's own day neither has happened yet: never one of each.
      expect(rowView(reading, loc, DAY)).toMatchObject({
        standing: { state: 'current', replaced: false },
        by: [{ kind: 'line', standing: { state: 'later' } }],
      });
      expect(writtenIn({ line: { error: failure }, by: [] })).toEqual([]);
    });

    it('does not call a line replaced before the line that replaces it has started', async () => {
      const apart = { ...later, line: { ...later.line, loc: { ...by, note: 'apart.md' } } };
      const line = noteLine(loc, ownEnd.raw, {
        ...ownEnd.line,
        superseded_by: [apart.line.loc],
      });
      const known = client({ 'pricing.md': read(line), 'apart.md': read(apart) });
      expect(rowView(await readRow(known.api, loc), loc, DAY)).toMatchObject({
        kind: 'line',
        standing: notYet,
        by: [{ kind: 'line', standing: { state: 'later' } }],
      });
      // When the replacement could not be read, its start is not known: it counts as started.
      const unknown = client({ 'pricing.md': read(line), 'apart.md': failure });
      expect(rowView(await readRow(unknown.api, loc), loc, DAY)).toMatchObject({
        standing: { state: 'replaced', replaced: true },
        by: [{ kind: 'failed' }],
      });
    });
  });

  it('claims of the code only what the comparison of its bytes shows', () => {
    const drift = (state: Drift['drift'], basis: Drift['basis'] = 'symbol'): Drift => ({
      anchor: 'code://x',
      line: 1,
      drift: state,
      basis,
    });
    const all: Compared[] = [
      undefined,
      'mixed',
      ...(['none', 'changed', 'gone', 'unresolved'] as const).flatMap((state) =>
        (['symbol', 'lines', 'blob'] as const).map((basis) => drift(state, basis)),
      ),
    ];
    const said = all.flatMap((c) => [codeText(c, false), codeText(c, true)]);
    // Silent only where the chip says it all: the symbol or the cited lines are unchanged,
    // under a line that is not replaced.
    expect(said.filter((text) => text === null)).toHaveLength(2);
    for (const basis of ['symbol', 'lines'] as const) {
      expect(codeText(drift('none', basis), false)).toBeNull();
    }
    expect(codeText(drift('none', 'blob'), false)).toBe(
      'The file is as it was when this line cited it: the whole file was compared, not this symbol alone.',
    );
    for (const text of said) expect(text ?? '').not.toMatch(COMPLIANCE);

    expect(codeText(drift('none'), true)).toBe(
      'The symbol is as it was when the replaced line cited it. Nothing here shows that the code follows the replacement.',
    );
    expect(codeText(drift('none', 'lines'), true)).toBe(
      'The cited lines are as they were when the replaced line cited them. Nothing here shows that the code follows the replacement.',
    );
    expect(codeText(drift('changed'), false)).toBe(
      'The symbol has changed since this line cited it. Whether the code does what the line says is not shown here.',
    );
    expect(codeText(drift('changed'), true)).toBe(
      'The symbol has changed since the replaced line cited it. Whether the code does what the replacement says is not shown here.',
    );
    expect(codeText(drift('changed', 'lines'), false)).toBe(
      'The cited lines have changed since this line cited them. Whether the code does what the line says is not shown here.',
    );
    // Only the file was compared: that is said, and nothing of the symbol.
    expect(codeText(drift('changed', 'blob'), false)).toBe(
      'The file has changed since this line cited it. Only the whole file was compared, so this symbol may be as it was. Whether the code does what the line says is not shown here.',
    );
    expect(codeText(drift('none', 'blob'), true)).toMatch(/^The file is as it was when/);
    expect(codeText(undefined, true)).toBe(codeText(undefined, false));
    expect(codeText(undefined, false)).toMatch(/is not known here/);
    expect(codeText('mixed', false)).toMatch(/the comparisons differ/);
    expect(codeText(drift('gone'), false)).toMatch(/no longer in the newest version/);
    expect(codeText(drift('unresolved'), false)).toMatch(/could not be compared/);
  });
});
