import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { expect, it } from 'vitest';

import paint from '../../../eval/resolution_cases/recorded/competing-replacements.json';
import { ApiError } from '../api/client';
import type { ReadResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { noteLoc, obsLine, scriptedClient, withSession } from '../provenance/testing';
import { buildNote } from '../provenance';
import { SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import { CorrectionComparison } from './LineageDrawer';
import { setViewportWidth } from './viewport';

const supplies = paint.responses.find((r) => 'max_lines' in r.args && r.args.max_lines === 400)
  ?.body as ReadResult;
const href = '/inspect?vault=org&note=policies%2Fsupplies.md&line=';
const day = '&as_of=2026-04-20';

it('keeps the selected comparison when a correction is cancelled in the drawer', async () => {
  setViewportWidth(390);
  const user = userEvent.setup();
  const client = scriptedClient((tool) =>
    tool === 'read' ? supplies : { edges: [], more: false },
  );
  client.session = () => Promise.resolve({ ...SESSION, vaults: { read: ['org'], write: ['org'] } });
  client.openSession = () => Promise.resolve('correction');
  client.closeSession = () => Promise.resolve();
  const router = createMemoryRouter(ROUTES, { initialEntries: [href + '49a6b7a52d64'] });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  await user.click(await screen.findByRole('button', { name: 'Why this line' }));
  await user.click(await screen.findByRole('button', { name: 'Compare corrections' }));
  const second = await screen.findByRole('combobox', { name: 'Second correction' });
  await user.selectOptions(second, within(second).getByRole('option', { name: /Cedar —/ }));
  await screen.findByText('Last shared observation');
  await user.click(screen.getByRole('button', { name: /^Correct/ }));
  await screen.findByRole('dialog', { name: /^Correct line / });
  await user.keyboard('{Escape}');
  await screen.findByRole('dialog', { name: 'Why this line' });
  expect(screen.getByRole('combobox', { name: 'First correction' })).toHaveDisplayValue(/Birch/);
  expect(screen.getByRole('combobox', { name: 'Second correction' })).toHaveDisplayValue(/Cedar/);
});

it.each([
  new ApiError(0, 'network', 'Offline'),
  new ApiError(429, 'internal', 'Rate limited'),
  new ApiError(503, 'internal', 'Unavailable'),
])(
  'competing-replacements: traces Birch and Cedar back to Alder through a $status refresh failure',
  async (transient) => {
    setViewportWidth(900);
    const user = userEvent.setup();
    let failure: ApiError | undefined;
    const client = scriptedClient((tool, args) => {
      if (tool !== 'read') return { edges: [], more: false };
      if (failure) return failure;
      if (!args['lines']) return supplies;
      return paint.responses.find(
        (r) => 'lines' in r.args && JSON.stringify(r.args.lines) === JSON.stringify(args['lines']),
      )?.body;
    });
    client.session = () => Promise.resolve({ ...SESSION, vaults: { read: ['org'], write: [] } });
    const router = createMemoryRouter(ROUTES, { initialEntries: [href + '49a6b7a52d64' + day] });
    render(
      <ThemeProvider>
        <SessionProvider client={client}>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>,
    );
    const opener = await screen.findByRole('button', { name: 'Why this line' });
    await user.click(opener);
    const drawer = within(await screen.findByRole('dialog', { name: 'Why this line' }));
    await drawer.findByRole('list', { name: /Replacement chain/ });
    const compare = drawer.getByRole('button', { name: 'Compare corrections' });
    compare.focus();
    await user.keyboard('{Enter}');
    await drawer.findByRole('combobox', { name: 'First correction' });
    expect(drawer.queryByText(/choices may be missing/)).not.toBeInTheDocument();
    await user.tab();
    expect(drawer.getByRole('combobox', { name: 'First correction' })).toHaveFocus();
    await user.tab();
    const second = drawer.getByRole('combobox', { name: 'Second correction' });
    expect(second).toHaveFocus();
    expect(drawer.queryAllByRole('option', { name: /Birch is the spare/ })).toHaveLength(0);
    await user.selectOptions(second, within(second).getByRole('option', { name: /Cedar/ }));
    const result = within(await drawer.findByRole('region', { name: 'Correction comparison' }));
    await result.findByText('Last shared observation');
    expect(result.getByRole('link', { name: /Alder.*open at Now/ })).toHaveAttribute(
      'href',
      href + 'ea26b164dfdb',
    );
    expect(result.getByRole('link', { name: /Birch/ })).toHaveAttribute(
      'href',
      href + '49a6b7a52d64' + day,
    );
    const cedar = result.getByRole('link', { name: /Cedar/ });
    expect(cedar).toHaveAttribute('href', href + '9d3e148a117a' + day);
    expect(second).toHaveFocus();
    failure = transient;
    publishMemoryChange('look');
    await drawer.findByText(/last complete reading/i, {}, { timeout: 3000 });
    expect(second).toHaveFocus();
    expect(result.getByText('Last shared observation')).toBeInTheDocument();
    failure = undefined;
    cedar.focus();
    await user.keyboard('{Enter}');
    expect(router.state.location.search).toContain('line=9d3e148a117a');
    expect(compare).toHaveFocus();
    await user.keyboard('{Enter}');
    const other = await drawer.findByRole('combobox', { name: 'Second correction' });
    await user.selectOptions(other, within(other).getByRole('option', { name: /Birch/ }));
    await drawer.findByText('Last shared observation');
    failure = new ApiError(404, 'not_found', 'Restricted note');
    publishMemoryChange('look');
    await drawer.findByText(/Comparison unavailable/, {}, { timeout: 3000 });
    expect(drawer.queryByRole('region', { name: 'Correction comparison' })).not.toBeInTheDocument();
    expect(drawer.queryByRole('combobox')).not.toBeInTheDocument();
    expect(drawer.queryByText(/Restricted note/)).not.toBeInTheDocument();
    expect(compare).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(opener).toHaveFocus();
  },
);

it('keeps both tips available without echoing a restricted parent or calling it unrelated', async () => {
  const user = userEvent.setup();
  const client = scriptedClient(() => new ApiError(404, 'not_found', 'Private project'));
  function correction(id: string, n: number) {
    return {
      line: obsLine({
        loc: noteLoc(n, id),
        category: 'supersedes',
        pointers: [
          {
            type: 'supersedes',
            target: 'Private project',
            line_id: 'cccccccccccc',
            resolved: true,
          },
        ],
      }),
      raw: `- [supersedes] Choice ${n} [[Private project#^cccccccccccc]]`,
    };
  }
  const first = correction('aaaaaaaaaaaa', 1);
  const second = correction('bbbbbbbbbbbb', 2);
  const { container } = render(
    withSession(
      <CorrectionComparison ready selected={first} visible={[first, second]} asOf={undefined} />,
      client,
    ),
  );
  expect(client.calls).toHaveLength(0);
  await user.click(screen.getByRole('button', { name: 'Compare corrections' }));
  const picker = await screen.findByRole('combobox', { name: 'Second correction' });
  await user.selectOptions(picker, within(picker).getByRole('option', { name: /Choice 2/ }));
  await screen.findByText(/Comparison incomplete/);
  expect(container.innerHTML).not.toMatch(/Private project|cccccccccccc|No shared observation/);
  expect(screen.getAllByRole('link')).toHaveLength(2);
});

it('keeps the pair across fresh reads of the selected line and retraces the current records', async () => {
  const user = userEvent.setup();
  const client = scriptedClient(() => supplies);
  function panel() {
    const rows =
      buildNote([structuredClone(supplies)])?.rows.filter((r) => r.kind === 'observation') ?? [];
    const selected = rows.find((r) => r.number === 13);
    if (!selected) throw new Error('missing Birch');
    return withSession(
      <CorrectionComparison ready selected={selected} visible={rows} asOf={undefined} />,
      client,
    );
  }
  const { rerender } = render(panel());
  const toggle = screen.getByRole('button', { name: 'Compare corrections' });
  await user.click(toggle);
  const second = await screen.findByRole('combobox', { name: 'Second correction' });
  await user.selectOptions(second, within(second).getByRole('option', { name: /Cedar —/ }));
  await screen.findByText('Last shared observation');
  const count = client.calls.length;
  rerender(panel());
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(second).toHaveDisplayValue(/Cedar/);
  expect(screen.queryByText('Last shared observation')).not.toBeInTheDocument();
  await screen.findByText('Last shared observation');
  expect(client.calls.length).toBeGreaterThan(count);
  expect(second).toHaveFocus();
});

it.each([
  ['cycle', 'The replacement chain loops.'],
  ['limit', 'The trace reached its limit.'],
  ['multiple', 'Several shared observations. No single last one.'],
  ['separate', 'No shared observation in these chains.'],
])('shows a distinct comparison for %s', async (scenario, message) => {
  const user = userEvent.setup();
  const front = noteLoc(1, '111111111111');
  const back = noteLoc(2, '222222222222');
  const left = noteLoc(3, '333333333333');
  const right = noteLoc(4, '444444444444');
  function tip(loc: typeof left, raw: string, parents: (typeof left)[]) {
    return {
      raw,
      line: obsLine({
        loc,
        category: 'supersedes',
        pointers: parents.map((parent) => ({
          type: 'supersedes',
          target: 'Supplies',
          line_id: parent.line_id ?? '',
          resolved: true,
        })),
      }),
    };
  }
  const first = tip(
    left,
    'Birch',
    scenario === 'cycle'
      ? [left]
      : scenario === 'limit'
        ? Array<typeof front>(33).fill(front)
        : scenario === 'multiple'
          ? [front, back]
          : [front],
  );
  const second = tip(right, 'Cedar', scenario === 'separate' ? [back] : [front, back]);
  const client = scriptedClient(() => ({
    loc: front,
    text: 'Original A\nOriginal B\nBirch\nCedar',
    lines: [obsLine({ loc: front }), obsLine({ loc: back }), first.line, second.line],
    truncated: false,
  }));
  render(
    withSession(
      <CorrectionComparison ready selected={first} visible={[first, second]} asOf={undefined} />,
      client,
    ),
  );
  await user.click(screen.getByRole('button', { name: 'Compare corrections' }));
  const other = await screen.findByRole('combobox', { name: 'Second correction' });
  await user.selectOptions(other, within(other).getByRole('option', { name: /Cedar/ }));
  const result = await screen.findByRole('region', { name: 'Correction comparison' });
  await within(result).findByText(message, { exact: false });
  if (scenario !== 'separate')
    expect(result).not.toHaveTextContent('No shared observation in these chains.');
  if (scenario === 'multiple') {
    expect(result).toHaveTextContent('multiple roots');
    expect(within(result).getAllByRole('link', { name: /Original/ })).toHaveLength(2);
  }
});
