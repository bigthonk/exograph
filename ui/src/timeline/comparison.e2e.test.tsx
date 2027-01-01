import '../test/classic-atlas';
// #417. What did we believe then, and when did we learn otherwise? The late correction
// of eval/time_axes, in the whole app: a limit of 50 euros from 2 February 2026, raised
// to 80 from the 16th on a call on the 13th, and written down only on 10 March. The
// atlas at 20 February shows 80, by the line's dates. The comparison has to show the
// pair, who wrote each side and on what evidence, and that 80 had not been written then.

import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';

import type { LinksArgs, LinksResult, ReadResult } from '../api/generated';
import { quietCanvas, renderApp } from '../atlas/test-helpers';
import { HARBOR_LINES, HARBOR_NOTE, HARBOR_READ } from './harbor';
import { ApiError } from '../api/client';
import { QUAY_VAULT, SHIPPING_NOTE, harborClient, without } from './test-helpers';

beforeEach(quietCanvas);

const NOTE = `vault=team%2Fharbor&folder=decisions&note=${encodeURIComponent(HARBOR_NOTE)}`;
const PAIR = `${HARBOR_LINES.first}..${HARBOR_LINES.late}`;
const CALL = 'sources/meetings/harbor-call-2026-02-13.md';

function address(router: ReturnType<typeof renderApp>) {
  return Object.fromEntries(new URLSearchParams(router.state.location.search));
}

async function comparison() {
  return within(await screen.findByRole('region', { name: /^Before and after/ }));
}

/** One side of the pair, by its heading. */
async function side(name: RegExp) {
  return within(await (await comparison()).findByRole('article', { name }));
}

/** Another note of the vault, as the server answers for its title. */
const LIMITS_READ: ReadResult = {
  loc: {
    vault: 'team/harbor',
    note: 'decisions/harbor-limits.md',
    checksum: `sha256:${'d'.repeat(64)}`,
  },
  text: '# Harbor limits\n',
  truncated: false,
};

it('shows a backdated correction as a pair, with its effect and its write date apart', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&as_of=2026-02-20`);
  await user.click(await screen.findByRole('button', { name: 'Compare' }));
  expect(screen.getByRole('button', { name: 'Compare' })).toHaveAttribute('aria-expanded', 'true');
  expect(address(router)).toMatchObject({ compare: 'open', as_of: '2026-02-20' });

  const before = await side(/^Before/);
  const after = await side(/^After/);
  // The pair, with the words that changed marked on each side.
  expect(before.getByText('50', { selector: 'mark' })).toBeVisible();
  expect(after.getByText('80', { selector: 'mark' })).toBeVisible();
  expect(before.getByText(/The Harbor refund limit is/)).toBeVisible();
  // Who wrote each side.
  expect(before.getByText('alice', { selector: 'span' })).toBeVisible();
  expect(after.getByText('alice', { selector: 'span' })).toBeVisible();

  // When it applies and when it was written down are two facts, never one date.
  expect(before.getByText(/^2026-02-02 until 2026-02-16/)).toBeVisible();
  expect(before.getByText('2026-02-02, the day its range starts')).toBeVisible();
  expect(after.getByText(/^from 2026-02-16, with no end/)).toBeVisible();
  expect(after.getByText('2026-03-10, 22 days after its range starts')).toBeVisible();
  expect(after.getByText('Backdated')).toBeVisible();
  expect(after.getByText('2026-02-13')).toBeVisible();

  // On the day shown: 80 applies by its dates, and had not been written.
  expect(after.getByText('Applies on 2026-02-20')).toBeVisible();
  expect(after.getByText('Stamped after 2026-02-20')).toBeVisible();
  expect(before.getByText('No longer in effect on 2026-02-20')).toBeVisible();
  expect(before.getByText('Stamped on or before 2026-02-20')).toBeVisible();
  const panel = await comparison();
  expect(
    panel.getByText(
      'The replacement applies from 2026-02-16 and is stamped 2026-03-10, 22 days later.',
    ),
  ).toBeVisible();
  expect(
    panel.getByText(
      'The view of 2026-02-20 shows what is now recorded as applying on that day, not what had been written by then. It shows the replacement, whose stamp is 2026-03-10, 18 days later. The earlier line carries a stamp of that day or before, 2026-02-02.',
    ),
  ).toBeVisible();
  // It reads today's lines, and says so.
  expect(panel.getByText(/This is not the note as it stood on an earlier day/)).toBeVisible();
});

it('keeps both sides and the selected vault and folder when a quote is opened', async () => {
  const user = userEvent.setup();
  const client = harborClient();
  const router = renderApp(client, `/atlas?${NOTE}&as_of=2026-02-20&compare=open`);
  const after = await side(/^After/);
  await user.click(after.getByRole('button', { name: 'Harbor call 2026-02-13' }));
  expect(
    await after.findByText(/from Monday the 16th the Harbor refund limit is 80 euros/),
  ).toBeVisible();
  expect(after.getByText('Harbor call 2026-02-13 · message 1')).toBeVisible();
  // The source is read in the selected vault, and so is everything else: another vault
  // holds a source at the same path, with other words.
  expect(client.asked).toContainEqual({
    vault: 'team/harbor',
    note: 'Harbor call 2026-02-13',
    max_lines: 40,
  });
  expect(client.asked.map((read) => read.vault)).not.toContain(QUAY_VAULT);
  expect(new Set(client.asked.map((read) => read.vault))).toEqual(new Set(['team/harbor']));
  expect(screen.queryByText(/Quay refund limit/)).toBeNull();
  // Both sides stay, and the address names them, the vault, the folder and the day.
  expect((await side(/^Before/)).getByText('50', { selector: 'mark' })).toBeVisible();
  await waitFor(() => {
    expect(address(router)).toEqual({
      vault: 'team/harbor',
      folder: 'decisions',
      note: HARBOR_NOTE,
      compare: PAIR,
      source: CALL,
      as_of: '2026-02-20',
    });
  });
  // The other side's quote opens in its place, and Back returns to the first.
  await user.click((await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  expect(
    await (await side(/^Before/)).findByText(/anything above needs a second person/),
  ).toBeVisible();
  expect(screen.queryByText(/from Monday the 16th/)).toBeNull();
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  await router.navigate(-1);
  expect(await screen.findByText(/from Monday the 16th/)).toBeVisible();
  expect(address(router)).toMatchObject({ compare: PAIR, source: CALL, folder: 'decisions' });
});

it('restores the pair and the open quote from the address alone', async () => {
  renderApp(
    harborClient(),
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}&as_of=2026-02-20`,
  );
  const after = await side(/^After/);
  expect(await after.findByText(/from Monday the 16th/)).toBeVisible();
  expect(after.getByRole('button', { name: 'Harbor call 2026-02-13' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect((await side(/^Before/)).getByText('50', { selector: 'mark' })).toBeVisible();
});

it('moves the scrubber to the days the pair names, and keeps the comparison', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const panel = await comparison();
  const days = within(await panel.findByRole('group', { name: 'View the map as of' }));
  await user.click(days.getByRole('button', { name: '2026-03-10 stamp of the replacement' }));
  await waitFor(() => {
    expect(address(router)).toMatchObject({ compare: PAIR, as_of: '2026-03-10' });
  });
  const after = await side(/^After/);
  expect(await after.findByText('Stamped on or before 2026-03-10')).toBeVisible();
  expect(screen.queryByText(/not what had been written by then/)).toBeNull();
  expect(await screen.findByTestId('atlas-as-of')).toHaveTextContent('2026-03-10');
  // The day before the change took effect: the earlier line applies, and was written.
  await user.click(days.getByRole('button', { name: '2026-02-02 start of the earlier line' }));
  const before = await side(/^Before/);
  expect(await before.findByText('Applies on 2026-02-02')).toBeVisible();
  expect((await side(/^After/)).getByText('Not yet in effect on 2026-02-02')).toBeVisible();
  // At Now the pair says which side applies, and still when each was written down.
  await user.click(screen.getByRole('button', { name: 'Now' }));
  expect(await (await side(/^After/)).findByText('Applies now')).toBeVisible();
  expect(panel.getByText(/Choose a day on the scrubber to check endorsements/)).toBeVisible();
  expect(address(router)).toMatchObject({ compare: PAIR });
  expect(address(router)['as_of']).toBeUndefined();
});

it('leaves an unknown date unknown', async () => {
  const user = userEvent.setup();
  // The courier's line has no stamp: nothing says when it was written.
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&line=${HARBOR_LINES.unstamped}&compare=open&as_of=2026-02-20`,
  );
  const panel = await comparison();
  const courier = within(await panel.findByRole('article', { name: 'The selected line' }));
  expect(courier.getByText('None: when the line was written down is unknown')).toBeVisible();
  expect(courier.getByText('No stamp: unknown whether written by 2026-02-20')).toBeVisible();
  expect(courier.getByText('Applies on 2026-02-20')).toBeVisible();
  expect(
    panel.getByText(
      'Nothing has replaced the selected line, and it names no line that it replaces.',
    ),
  ).toBeVisible();

  // The supplier's line has a stamp and nothing else: its stamp is not made its date.
  await router.navigate(
    `/atlas?${NOTE}&line=${HARBOR_LINES.undated}&compare=open&as_of=2026-02-20`,
  );
  const supplier = within(await panel.findByRole('article', { name: 'The selected line' }));
  expect(
    await supplier.findByText('Unknown: the line has no effective date and no observation date'),
  ).toBeVisible();
  expect(supplier.getByText('Unknown: no observation date on the line')).toBeVisible();
  expect(supplier.getByText('No effective date: cannot be placed on 2026-02-20')).toBeVisible();
  expect(supplier.getByText('2026-02-05')).toBeVisible();

  // From a line with no change, the note's one change is a step away.
  await user.click(panel.getByRole('button', { name: 'Show the change this note records' }));
  expect((await side(/^After/)).getByText('80', { selector: 'mark' })).toBeVisible();
  expect(address(router)).toMatchObject({ compare: PAIR, line: HARBOR_LINES.undated });
});

it('says what is unknown about a replacement with no stamp or no dates', async () => {
  // With no effective date and no observation date, the server gives the line no range.
  const replacement = (...drop: Array<'written' | 'valid' | 'date'>): ReadResult => ({
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.late ? without(line, ...drop) : line,
    ),
  });
  const first = renderApp(
    harborClient(replacement('written')),
    `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`,
  );
  let panel = await comparison();
  expect(
    await panel.findByText(
      'The replacement applies from 2026-02-16. It has no stamp, so when it was written down is unknown.',
    ),
  ).toBeVisible();
  let after = await side(/^After/);
  expect(after.getByText('None: when the line was written down is unknown')).toBeVisible();
  expect(after.getByText('No stamp: unknown whether written by 2026-02-20')).toBeVisible();
  expect(screen.queryByText('Backdated')).toBeNull();
  expect(screen.queryByText(/not what had been written by then/)).toBeNull();
  // No button offers a day nobody recorded.
  expect(screen.queryByRole('button', { name: /stamp/ })).toBeNull();
  first.dispose();
  document.body.replaceChildren();

  renderApp(
    harborClient(replacement('valid', 'date')),
    `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`,
  );
  panel = await comparison();
  expect(
    await panel.findByText(
      'The replacement is stamped 2026-03-10. It has no effective date, so nothing says from when it applies.',
    ),
  ).toBeVisible();
  after = await side(/^After/);
  expect(
    after.getByText('Unknown: the line has no effective date and no observation date'),
  ).toBeVisible();
  expect(after.getByText('No effective date: cannot be placed on 2026-02-20')).toBeVisible();
  expect(screen.queryByText('Backdated')).toBeNull();
  expect(screen.queryByRole('button', { name: /start of the replacement/ })).toBeNull();
});

it('closes the quote, then the comparison, with Escape, and leaves the selection', async () => {
  const user = userEvent.setup();
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const quote = await (
    await side(/^After/)
  ).findByRole('button', {
    name: 'Harbor call 2026-02-13',
  });
  quote.focus();
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(address(router)).toMatchObject({ compare: PAIR, note: HARBOR_NOTE });
  expect(quote).toHaveFocus();
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(address(router)).toEqual({
    vault: 'team/harbor',
    folder: 'decisions',
    note: HARBOR_NOTE,
  });
  expect(screen.getByRole('button', { name: 'Compare' })).toHaveFocus();
});

it('closes the comparison before the selection, wherever the focus is', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&line=${HARBOR_LINES.first}`);
  const toggle = await screen.findByRole('button', { name: 'Compare' });
  await user.click(toggle);
  await side(/^After/);
  // From the scrubber's own controls, Escape closes the comparison and nothing else.
  screen.getByRole('slider', { name: 'View the brain as of' }).focus();
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(address(router)).toMatchObject({ note: HARBOR_NOTE, line: HARBOR_LINES.first });
  expect(address(router)['compare']).toBeUndefined();
  // The next one is the atlas's: it lets go of the line.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['line']).toBeUndefined();
  });
  expect(address(router)['note']).toBe(HARBOR_NOTE);
});

it('keeps the comparison and drops the pair when another note is selected, and closes with no note', async () => {
  const user = userEvent.setup();
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&decision=${HARBOR_LINES.first}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  await side(/^After/);
  // The next note of the folder, from the atlas's toolbar: the decision in view, the
  // pair and the open source were this note's, and go with it.
  screen.getByRole('button', { name: 'Zoom in' }).focus();
  await user.keyboard(']');
  await waitFor(() => {
    expect(address(router)).toEqual({
      vault: 'team/harbor',
      folder: 'decisions',
      note: SHIPPING_NOTE,
      compare: 'open',
    });
  });
  expect(
    await (
      await comparison()
    ).findByText(
      'No line of this note has been replaced, so there is no before and after to compare.',
    ),
  ).toBeVisible();
  // Clearing the selection (here from the address) leaves nothing to compare.
  await router.navigate('/atlas?vault=team%2Fharbor&folder=decisions&compare=open');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(screen.getByRole('button', { name: 'Compare' })).toHaveAttribute('aria-disabled', 'true');
});

it('lets go of a source in the address with the note it was opened on, compared or not', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&source=${encodeURIComponent(CALL)}`);
  await screen.findByRole('button', { name: 'Compare' });
  await screen.findByRole('tree', { name: 'Vaults you can read' });
  screen.getByRole('button', { name: 'Zoom in' }).focus();
  await user.keyboard(']');
  await waitFor(() => {
    expect(address(router)).toEqual({
      vault: 'team/harbor',
      folder: 'decisions',
      note: SHIPPING_NOTE,
    });
  });
});

it('compares only a selected note', async () => {
  const user = userEvent.setup();
  // An address that asks to compare with no note selected opens nothing.
  const router = renderApp(harborClient(), '/atlas?vault=team%2Fharbor&compare=open');
  const toggle = await screen.findByRole('button', { name: 'Compare' });
  expect(toggle).toHaveAttribute('aria-disabled', 'true');
  expect(toggle).toHaveAccessibleDescription('Select a note to compare how its lines changed.');
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await user.click(toggle);
  expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  expect(address(router)).toEqual({ vault: 'team/harbor', compare: 'open' });
});

it('takes the place of the map while open: nothing under the sheet takes focus', async () => {
  const user = userEvent.setup();
  renderApp(harborClient(), `/atlas?${NOTE}`);
  const tree = await screen.findByRole('tree', { name: 'Vaults you can read' });
  const covered = () => tree.closest('[inert]');
  expect(covered()).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Compare' }));
  await side(/^After/);
  expect(covered()).not.toBeNull();
  // The scrubber stays in reach.
  expect(
    screen.getByRole('slider', { name: 'View the brain as of' }).closest('[inert]'),
  ).toBeNull();
  await user.click(
    within(await screen.findByRole('region', { name: /^Before and after/ })).getByRole('button', {
      name: 'Close',
    }),
  );
  await waitFor(() => {
    expect(covered()).toBeNull();
  });
  expect(screen.getByRole('button', { name: 'Compare' })).toHaveFocus();
});

/** The correction's line, to build further lines from. */
function lateLine() {
  const line = (HARBOR_READ.lines ?? []).find((l) => l.loc.line_id === HARBOR_LINES.late);
  if (!line) throw new Error('the fixture has no late line');
  return line;
}

// A review of the original decision, effective in February and added in March.
const REVIEW = 'reviews/harbor.md';
const reviewLoc = {
  ...lateLine().loc,
  note: REVIEW,
  checksum: `sha256:${'8'.repeat(64)}`,
  lines: [7, 7] as [number, number],
  line_id: 'abcdefabcdef',
};
const endorsement = {
  ...lateLine(),
  loc: reviewLoc,
  category: 'endorsed',
  pointers: [
    {
      type: 'endorses' as const,
      target: 'Harbor refunds',
      line_id: HARBOR_LINES.first,
      resolved: true,
    },
  ],
};
const review: ReadResult = {
  loc: reviewLoc,
  text: '- [endorsed] @effective:2026-02-16 Checked the original limit [[Harbor refunds#^0ca6a6b41913]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n',
  lines: [endorsement],
  truncated: false,
};
const support = {
  from: reviewLoc,
  to: { ...lateLine().loc, line_id: HARBOR_LINES.first, lines: [12, 12] as [number, number] },
  name: 'endorses',
  kind: 'relation' as const,
  depth: 1,
};

function withReview(
  answer: ReadResult | Error,
  page: LinksResult = { more: false, edges: [support] },
  note: ReadResult = HARBOR_READ,
) {
  const client = harborClient(note, { [REVIEW]: answer });
  const call = client.call.bind(client);
  client.call = ((tool: string, args: LinksArgs, ...rest: unknown[]) =>
    tool === 'links' &&
    args.direction === 'in' &&
    args.kind?.length === 1 &&
    args.kind[0] === 'relation' &&
    args.limit === 20 &&
    args.line_id === HARBOR_LINES.first &&
    args.note === HARBOR_NOTE &&
    args.vault === 'team/harbor'
      ? Promise.resolve(page)
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  return client;
}

it('separates a later endorsement from the original citation until its stamp day', async () => {
  const user = userEvent.setup();
  // A repeated edge still describes just one supporting line.
  const client = withReview(review, { more: false, edges: [support, support] });
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  const by = within(await before.findByRole('group', { name: 'Stamped by 2026-02-20' }));
  expect(by.getByRole('button', { name: 'Harbor sync 2026-02-02' })).toBeVisible();
  const later = within(await before.findByRole('group', { name: 'Stamped later' }));
  expect(
    later.getByRole('list', { name: 'Sources of the endorsement in reviews/harbor.md on line 7' }),
  ).toBeVisible();
  expect(later.getByText(/Checked the original limit/)).toBeVisible();
  expect(later.getByText(/Stamp 2026-03-10/)).toHaveTextContent('Applies from 2026-02-16');
  const location = later.getByRole('link', { name: /reviews\/harbor.md.*7/ });
  expect(location).toHaveAttribute(
    'href',
    '/inspect?vault=team%2Fharbor&note=reviews%2Fharbor.md&line=abcdefabcdef&as_of=2026-02-20',
  );
  location.focus();
  await user.tab();
  expect(later.getByRole('link', { name: /Harbor call 2026-02-13.*message 1/ })).toHaveFocus();
  expect(client.asked).toContainEqual({
    vault: 'team/harbor',
    note: REVIEW,
    lines: [7, 7],
    verbosity: 'detailed',
  });
  const after = await side(/^After/);
  expect(after.queryByText(/Checked the original limit/)).toBeNull();
  expect(after.getByRole('group', { name: 'Stamped later' })).toHaveTextContent('Harbor call');
  await user.click(screen.getByRole('button', { name: '2026-03-10 stamp of the replacement' }));
  const march = within(await before.findByRole('group', { name: 'Stamped by 2026-03-10' }));
  expect(march.getByText(/Checked the original limit/)).toBeVisible();
  expect(before.queryByRole('group', { name: 'Stamped later' })).toBeNull();
  expect(after.getByRole('group', { name: 'Stamped by 2026-03-10' })).toHaveTextContent(
    'Harbor call',
  );
  await user.click(screen.getByRole('button', { name: 'Now' }));
  expect(await after.findByText('Applies now')).toBeVisible();
  expect(before.queryByText(/Checked the original limit/)).toBeNull();
  expect(before.getByRole('button', { name: 'Harbor sync 2026-02-02' })).toBeVisible();
});

it('keeps a same-day vote on the earlier line separate from the correction', async () => {
  const user = userEvent.setup();
  renderApp(withReview(review), `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const panel = await comparison();
  const order = await panel.findByRole('group', { name: 'Same-day order · 2026-03-10' });
  expect(order).toHaveTextContent('Stamped later');
  expect(order).toHaveTextContent('endorses the earlier line');
  expect(order).toHaveTextContent('Order relative to the replacement is unknown');
  expect(order).toHaveTextContent('does not establish approval of the replacement');
  expect(order).not.toHaveTextContent('endorses the replacement');
  const links = within(order);
  links.getByRole('link', { name: /Endorsement in reviews\/harbor.md/ }).focus();
  await user.tab();
  const target = links.getByRole('link', { name: 'the earlier line' });
  expect(target).toHaveFocus();
  expect(target).toHaveAttribute(
    'href',
    `/inspect?vault=team%2Fharbor&note=${encodeURIComponent(HARBOR_NOTE)}&line=${HARBOR_LINES.first}&as_of=2026-02-20`,
  );
  await user.click(panel.getByRole('button', { name: /stamp of the replacement/ }));
  expect(order).toHaveTextContent('Stamped by 2026-03-10');
  await user.click(screen.getByRole('button', { name: 'Now' }));
  expect(panel.queryByRole('group', { name: /Same-day order/ })).toBeNull();
});

it.each([false, true])(
  'follows exact same-day references with responses reversed=%s',
  async (reverse) => {
    const directLoc = { ...reviewLoc, note: 'reviews/direct.md', line_id: '111122223333' };
    const direct = {
      ...review,
      loc: directLoc,
      text: review.text.replace('original', 'new').replace(HARBOR_LINES.first, HARBOR_LINES.late),
      lines: [
        {
          ...endorsement,
          loc: directLoc,
          pointers: endorsement.pointers.map((p) => ({ ...p, line_id: HARBOR_LINES.late })),
        },
      ],
    };
    const both = withFirst(() => ({ written: '2026-03-10' }));
    if (reverse) both.lines?.reverse();
    const otherLoc = { ...reviewLoc, note: 'reviews/other.md', line_id: '555566667777' };
    // A single vote citing both versions must not become two events.
    const other = {
      ...review,
      loc: otherLoc,
      text: review.text.replace(' #stated', ` [[Harbor refunds#^${HARBOR_LINES.late}]] #stated`),
      lines: [
        {
          ...endorsement,
          loc: otherLoc,
          pointers: [...endorsement.pointers, ...direct.lines.flatMap((l) => l.pointers)],
        },
      ],
    };
    const client = harborClient(both, {
      [REVIEW]: review,
      [otherLoc.note]: other,
      [directLoc.note]: direct,
    });
    const call = client.call.bind(client);
    client.call = ((tool: string, args: LinksArgs, ...rest: unknown[]) => {
      if (tool === 'links' && args.direction === 'in') {
        const edges =
          args.line_id === HARBOR_LINES.first
            ? [support, { ...support, from: otherLoc }]
            : [directLoc, otherLoc].map((from) => ({ ...support, from, to: lateLine().loc }));
        return Promise.resolve({ more: false, edges: reverse ? edges.reverse() : edges });
      }
      return (call as (...all: unknown[]) => unknown)(tool, args, ...rest);
    }) as typeof client.call;
    renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-03-10`);
    const order = await screen.findByRole('group', { name: 'Same-day order · 2026-03-10' });
    await waitFor(() =>
      expect(order).toHaveTextContent(
        'Endorsement in reviews/other.md · line 7 endorses the earlier line and the replacement',
      ),
    );
    expect(order).toHaveTextContent('Order among these endorsements is unknown');
    expect(order).toHaveTextContent('The replacement supersedes the earlier line');
    expect(order).toHaveTextContent(
      'Endorsement in reviews/direct.md · line 7 endorses the replacement',
    );
    expect(order).toHaveTextContent(
      'Endorsement in reviews/harbor.md · line 7 endorses the earlier line',
    );
    expect(order).toHaveTextContent('Order relative to the replacement is unknown');
    expect(order).toHaveTextContent('does not establish approval of the replacement');
    expect(
      within(order)
        .getAllByRole('link', { name: /^Endorsement/ })
        .map((link) => link.textContent),
    ).toEqual([
      'Endorsement in reviews/direct.md · line 7',
      'Endorsement in reviews/harbor.md · line 7',
      'Endorsement in reviews/other.md · line 7',
    ]);
    const directVote = within(order).getByRole('link', {
      name: /Endorsement in reviews\/direct.md/,
    });
    const sentence = directVote.closest('p');
    if (!sentence) throw new Error('missing endorsement sentence');
    expect(sentence).not.toHaveTextContent('unknown');
    expect(within(sentence).getByRole('link', { name: 'the replacement' })).toHaveAttribute(
      'href',
      `/inspect?vault=team%2Fharbor&note=${encodeURIComponent(HARBOR_NOTE)}&line=${HARBOR_LINES.late}&as_of=2026-03-10`,
    );
  },
);

it.each(['before', 'after', 'complete', 'reversed'])(
  'checks the same-day pair at Now with locator case %s',
  async (mode) => {
    const both = withFirst((line) => ({
      written: '2026-03-10',
      loc: mode === 'before' ? { ...line.loc, cut: true } : line.loc,
    }));
    if (mode === 'reversed') both.lines?.reverse();
    if (mode === 'after') {
      both.lines = (both.lines ?? []).map((line) =>
        line.loc.line_id === HARBOR_LINES.late
          ? { ...line, loc: { ...line.loc, cut: true } }
          : line,
      );
    }
    renderApp(harborClient(both), `/atlas?${NOTE}&compare=${PAIR}`);
    const panel = await comparison();
    if (mode === 'before' || mode === 'after') {
      expect(await panel.findByText(/Same-day order cannot be checked/)).toBeVisible();
      expect(panel.queryByRole('group', { name: /Same-day order/ })).toBeNull();
    } else {
      const order = await panel.findByRole('group', { name: 'Same-day order · 2026-03-10' });
      expect(order).toHaveTextContent('The replacement supersedes the earlier line');
      expect(order).not.toHaveTextContent('Stamped by');
      expect(panel.getByText(/Choose a day on the scrubber/)).toBeVisible();
    }
  },
);

it.each(['cut', 'cut on the same day', 'imprecise', 'absent', 'another day'])(
  'keeps the verified earlier-line vote when the replacement stamp or reference is %s',
  async (mode) => {
    const note = withFirst(() => ({ written: '2026-03-10' }));
    note.lines = (note.lines ?? []).map((line) => {
      if (line.loc.line_id !== HARBOR_LINES.late) return line;
      if (mode === 'absent') return without(line, 'written');
      if (mode === 'cut on the same day') return { ...line, loc: { ...line.loc, cut: true } };
      return {
        ...line,
        written: mode === 'imprecise' ? '2026-03' : '2026-03-11',
        loc: mode === 'cut' ? { ...line.loc, cut: true } : line.loc,
      };
    });
    renderApp(
      withReview(review, undefined, note),
      `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-03-10`,
    );
    const order = await screen.findByRole('group', { name: 'Same-day order · 2026-03-10' });
    expect(order).toHaveTextContent('endorses the earlier line');
    expect(order).toHaveTextContent('does not establish approval of the replacement');
    expect(order).not.toHaveTextContent('supersedes');
    if (mode === 'cut on the same day') {
      expect(order).toHaveTextContent('Same-day order cannot be checked');
      expect(within(order).queryByRole('link', { name: 'the replacement' })).toBeNull();
    }
  },
);

it.each(
  ['failed', 'partial', 'pending'].flatMap((state) =>
    [true, false].map((dual) => ({ state, dual })),
  ),
)(
  'distinguishes a missing list from a missing pointer ($state, dual=$dual)',
  async ({ state, dual }) => {
    const client = withReview(
      dual
        ? {
            ...review,
            text: review.text.replace(
              ' #stated',
              ` [[Harbor refunds#^${HARBOR_LINES.late}]] #stated`,
            ),
            lines: [
              {
                ...endorsement,
                pointers: [
                  ...endorsement.pointers,
                  ...endorsement.pointers.map((p) => ({ ...p, line_id: HARBOR_LINES.late })),
                ],
              },
            ],
          }
        : review,
    );
    const call = client.call.bind(client);
    client.call = ((tool: string, args: LinksArgs, ...rest: unknown[]) => {
      if (tool === 'links' && args.direction === 'in' && args.line_id === HARBOR_LINES.late) {
        if (state === 'failed') return Promise.reject(new Error('offline'));
        if (state === 'pending') return new Promise(() => {});
        return Promise.resolve({ more: true, edges: [] });
      }
      return (call as (...all: unknown[]) => unknown)(tool, args, ...rest);
    }) as typeof client.call;
    renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-03-10`);
    const order = await screen.findByRole('group', { name: 'Same-day order · 2026-03-10' });
    expect(order).toHaveTextContent(
      state === 'pending' ? 'Still checking' : 'Some references may be missing',
    );
    expect(order).toHaveTextContent('endorses the earlier line');
    if (dual) {
      expect(order).toHaveTextContent('Whether it also endorses the replacement is unverified');
      expect(order).toHaveTextContent('Their order is unknown');
      expect(order).not.toHaveTextContent('does not establish approval');
    } else {
      expect(order).not.toHaveTextContent('unverified');
      expect(order).toHaveTextContent('Order relative to the replacement is unknown');
      expect(order).toHaveTextContent('does not establish approval of the replacement');
    }
  },
);

it('distinguishes a shortened citation from an unavailable source without opening a partial name', async () => {
  const client = harborClient(
    withFirst(() => ({
      sources: [{ target: 'Harbor sync', at: 'm1', resolved: true, cut: true }],
    })),
  );
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  expect(before.getByText(/Citation shortened by the server/)).toHaveTextContent('message 1');
  expect(before.queryByText('Source unavailable')).toBeNull();
  expect(before.queryByRole('button', { name: 'Harbor sync' })).toBeNull();
  expect(client.reads).not.toContain('Harbor sync');
});

it('rechecks endorsements after a list or span failure while keeping the chosen date', async () => {
  const user = userEvent.setup();
  const client = withReview(review);
  const call = client.call.bind(client);
  let failList = true;
  let failSpan = true;
  client.call = ((tool: string, args: LinksArgs, ...rest: unknown[]) => {
    if (
      failList &&
      tool === 'links' &&
      args.direction === 'in' &&
      args.line_id === HARBOR_LINES.first
    ) {
      return Promise.reject(new ApiError(503, 'internal', 'busy', undefined, undefined, 1));
    }
    if (failSpan && tool === 'read' && args.note === REVIEW) {
      return Promise.reject(new Error('offline'));
    }
    return (call as (...all: unknown[]) => unknown)(tool, args, ...rest);
  }) as typeof client.call;
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  const retry = () =>
    before.findByRole('button', { name: /^Retry endorsements$/ }, { timeout: 3000 });
  expect(await before.findByRole('button', { name: 'Retry endorsements in 1s' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  expect(before.getByText('The request for supporting lines failed.')).toBeVisible();
  expect(before.queryByText(/Supporting lines may be unavailable/)).toBeNull();
  await user.click(screen.getByRole('button', { name: '2026-03-10 stamp of the replacement' }));
  failList = false;
  await user.click(await retry());
  expect(await retry()).toBeVisible();
  expect(before.getByRole('heading', { name: 'Evidence' })).toHaveFocus();
  failSpan = false;
  (await retry()).focus();
  await user.keyboard('{Enter}');
  const march = before.getByRole('group', { name: 'Stamped by 2026-03-10' });
  expect(await within(march).findByText(/Checked the original limit/)).toBeVisible();
  expect(before.queryByRole('button', { name: 'Retry endorsements' })).toBeNull();
  expect(before.getByRole('heading', { name: 'Evidence' })).toHaveFocus();
});

it('separates imprecise and absent stamps from incomplete pages and unavailable sources', async () => {
  const client = withReview(
    {
      ...review,
      lines: [
        { ...endorsement, written: '2026-02', sources: [{ target: 'Missing', resolved: false }] },
      ],
    },
    { more: true, edges: [support] },
  );
  const router = renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  const unknown = within(await before.findByRole('group', { name: 'Timing unknown' }));
  expect(unknown.getByText(/Stamp 2026-02/)).toBeVisible();
  expect(screen.queryByRole('group', { name: /Same-day order/ })).toBeNull();
  expect(unknown.getByText('Source unavailable')).toBeVisible();
  expect(before.getByText(/Only part of the list/)).toBeVisible();
  expect(before.queryByRole('group', { name: 'Stamped later' })).toBeNull();
  await router.navigate(`/atlas?${NOTE}&compare=${HARBOR_LINES.unstamped}&as_of=2026-02-20`);
  const single = await side(/^The selected line/);
  expect(single.getByRole('group', { name: 'Timing unknown' })).toHaveTextContent('Harbor sync');
  expect(single.queryByText(/Checked the original limit/)).toBeNull();
});

it('withholds inaccessible endorsements without naming them or treating them as later', async () => {
  const client = withReview(new ApiError(404, 'not_found', 'private review'), {
    more: false,
    edges: [support, { ...support, from: { ...reviewLoc, vault: QUAY_VAULT, note: 'hidden.md' } }],
  });
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  expect(await before.findByText(/Supporting lines may be unavailable/)).toBeVisible();
  expect(before.queryByRole('group', { name: 'Stamped later' })).toBeNull();
  expect(before.queryByText(/private review|hidden.md|reviews\/harbor.md/)).toBeNull();
  expect(screen.queryByRole('group', { name: /Same-day order/ })).toBeNull();
  expect(client.reads).not.toContain('hidden.md');
  expect(client.asked.map((a) => a.vault)).not.toContain(QUAY_VAULT);
});

it('does not attach a different note’s support or a changed review to this decision', async () => {
  const changed = { ...reviewLoc, checksum: `sha256:${'9'.repeat(64)}` };
  const client = withReview(
    { ...review, loc: changed, lines: [{ ...endorsement, loc: changed }] },
    {
      more: false,
      cut: true,
      edges: [
        support,
        { ...support, name: 'contradicts', from: { ...reviewLoc, note: 'dispute.md' } },
        {
          ...support,
          from: { ...reviewLoc, note: 'other.md' },
          to: { ...support.to, note: SHIPPING_NOTE },
        },
      ],
    },
  );
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`);
  const before = await side(/^Before/);
  expect(await before.findByText(/Supporting lines may be unavailable/)).toBeVisible();
  expect(before.getByText(/Only part of the list/)).toBeVisible();
  expect(before.queryByText(/Checked the original limit/)).toBeNull();
  expect(client.reads).not.toContain('dispute.md');
  expect(client.reads).not.toContain('other.md');
});

it('steps through the changes of a note that records several', async () => {
  const user = userEvent.setup();
  // A third line, in force from 1 April, replaces the correction.
  const third = {
    ...without(lateLine(), 'superseded_by'),
    loc: { ...lateLine().loc, line_id: 'aaaaaaaaaaaa', lines: [16, 16] as [number, number] },
    date: '2026-04-01',
    written: '2026-04-01',
    valid: { from: '2026-04-01' },
    pointers: [],
  };
  const chain: ReadResult = {
    ...HARBOR_READ,
    text: `${HARBOR_READ.text}- [supersedes] The Harbor refund limit is 100 euros #stated (by:alice 2026-04-01) src:[[Harbor call 2026-02-13]] (2026-04-01)\n`,
    lines: [
      ...(HARBOR_READ.lines ?? []).map((line) =>
        line.loc.line_id === HARBOR_LINES.late
          ? { ...line, valid: { from: '2026-02-16', to: '2026-04-01' }, superseded_by: [third.loc] }
          : line,
      ),
      third,
    ],
  };
  const router = renderApp(harborClient(chain), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  expect(await panel.findByText('Change 1 of 2')).toBeVisible();
  expect(panel.getByRole('button', { name: 'Previous change' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  await user.click(panel.getByRole('button', { name: 'Next change' }));
  await waitFor(() => {
    expect(address(router)['compare']).toBe(`${HARBOR_LINES.late}..aaaaaaaaaaaa`);
  });
  expect(panel.getByText('Change 2 of 2')).toBeVisible();
  // The correction is now the earlier line, still marked as written late.
  const before = await side(/^Before/);
  expect(before.getByText('80', { selector: 'mark' })).toBeVisible();
  expect(before.getByText('Backdated')).toBeVisible();
  expect((await side(/^After/)).getByText('100', { selector: 'mark' })).toBeVisible();
  expect(panel.getByRole('button', { name: 'Next change' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  // The selected line's own change is the one shown when no pair is named.
  await router.navigate(`/atlas?${NOTE}&line=aaaaaaaaaaaa&compare=open`);
  expect(await panel.findByText('Change 2 of 2')).toBeVisible();
});

it.each([false, true])('reads a replacement in another note of the vault (cut %s)', async (cut) => {
  const LIMITS = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
  };
  const here: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? [])
      .filter((line) => line.loc.line_id !== HARBOR_LINES.late)
      .map((line) =>
        line.loc.line_id === HARBOR_LINES.first ? { ...line, superseded_by: [moved.loc] } : line,
      ),
  };
  const there: ReadResult = {
    ...(cut ? { cut: true as const } : {}),
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] @effective:2026-02-16 The Harbor refund limit is 80 euros #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n',
    truncated: false,
    lines: [moved],
  };
  const client = harborClient(here, { [LIMITS]: there });
  const router = renderApp(client, `/atlas?${NOTE}&compare=open&as_of=2026-02-20`);
  const after = await side(/^After/);
  expect(await after.findByText('80', { selector: 'mark' })).toBeVisible();
  expect(after.getByText('Backdated')).toBeVisible();
  expect(after.getByText('Stamped after 2026-02-20')).toBeVisible();
  expect(!!after.queryByText(/The replacement was only partly read/)).toBe(cut);
  // Its own span of its own note, in the same vault.
  expect(client.asked).toContainEqual({
    vault: 'team/harbor',
    note: LIMITS,
    verbosity: 'detailed',
    lines: [3, 3],
  });
  // The address names the other note with the pair, so it reads back to this change.
  const user = userEvent.setup();
  await user.click(after.getByRole('button', { name: 'Harbor call 2026-02-13' }));
  await waitFor(() => {
    expect(address(router)['compare']).toBe(
      `${HARBOR_LINES.first}..${HARBOR_LINES.late}@${LIMITS}`,
    );
  });
  expect((await side(/^After/)).getByText('Backdated')).toBeVisible();
});

it('says so when the replacement cannot be read, and keeps the earlier line', async () => {
  const gone = { ...lateLine().loc, note: 'decisions/harbor-gone.md' };
  const here: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? [])
      .filter((line) => line.loc.line_id !== HARBOR_LINES.late)
      .map((line) =>
        line.loc.line_id === HARBOR_LINES.first ? { ...line, superseded_by: [gone] } : line,
      ),
  };
  renderApp(harborClient(here), `/atlas?${NOTE}&compare=open&as_of=2026-02-20`);
  const panel = await comparison();
  expect(await panel.findByRole('alert')).toHaveTextContent(/harbor-gone/);
  expect((await side(/^Before/)).getByText(/The Harbor refund limit is 50 euros/)).toBeVisible();
  // Nothing is said about a line that was not read.
  expect(screen.queryByText(/The replacement applies from/)).toBeNull();
  expect(screen.queryByText('Backdated')).toBeNull();
});

/** The decision note with its first line changed. */
function withFirst(change: (line: NonNullable<ReadResult['lines']>[number]) => object): ReadResult {
  return {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.first ? { ...line, ...change(line) } : line,
    ),
  };
}

it('keeps a quote open whose title its beginning does not give', async () => {
  const user = userEvent.setup();
  // The source the citation's title resolves to has no title in what one read shows.
  const NOTES = 'sources/notes-17.md';
  const untitled: ReadResult = {
    loc: { vault: 'team/harbor', note: NOTES, checksum: `sha256:${'7'.repeat(64)}` },
    text: 'm1 Alice: eighty from the 16th, as agreed.\n',
    truncated: true,
  };
  const client = () =>
    harborClient(HARBOR_READ, { 'Harbor call 2026-02-13': untitled, [NOTES]: untitled });
  const router = renderApp(client(), `/atlas?${NOTE}&compare=open&as_of=2026-02-20`);
  const after = await side(/^After/);
  const citation = after.getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(citation);
  await waitFor(() => {
    expect(address(router)['source']).toBe(NOTES);
  });
  // The address now holds the path, and the citation it was opened from still holds the quote.
  expect(await after.findByText(/eighty from the 16th, as agreed/)).toBeVisible();
  expect(citation).toHaveAttribute('aria-expanded', 'true');
  expect(after.getByText(/The cited passage may come later/)).toBeVisible();
  // It stays so on another day of the same visit.
  await user.click(screen.getByRole('button', { name: '2026-02-02 start of the earlier line' }));
  await waitFor(() => {
    expect(address(router)).toMatchObject({ as_of: '2026-02-02', source: NOTES });
  });
  expect(await after.findByText(/eighty from the 16th, as agreed/)).toBeVisible();
  expect(citation).toHaveAttribute('aria-expanded', 'true');
});

it('finds the citation of an open source from the address alone, by asking what each names', async () => {
  const NOTES = 'sources/notes-17.md';
  const untitled: ReadResult = {
    loc: { vault: 'team/harbor', note: NOTES, checksum: `sha256:${'7'.repeat(64)}` },
    text: 'm1 Alice: eighty from the 16th, as agreed.\n',
    truncated: true,
  };
  const client = harborClient(HARBOR_READ, {
    'Harbor call 2026-02-13': untitled,
    [NOTES]: untitled,
  });
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(NOTES)}`);
  const after = await side(/^After/);
  // Nothing in the source's first lines gives its title: the server says what the citation names.
  expect(await after.findByText(/eighty from the 16th, as agreed/)).toBeVisible();
  expect(after.getByRole('button', { name: 'Harbor call 2026-02-13' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(client.asked).toContainEqual({
    vault: 'team/harbor',
    note: 'Harbor call 2026-02-13',
    max_lines: 1,
  });
  // The other side's citation names another note, and stays closed.
  expect(
    (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }),
  ).toHaveAttribute('aria-expanded', 'false');
});

it('puts a source under the citation that names it, and under no other', async () => {
  const user = userEvent.setup();
  // The earlier line cites a path whose note gives no title in its first lines, so its
  // file name stands in for one; the replacement cites that very word, which is the
  // title of another note.
  const DISPATCH = 'sources/dispatch.md';
  const OTHER = 'sources/other.md';
  const loc = (note: string) => ({
    vault: 'team/harbor',
    note,
    checksum: `sha256:${'8'.repeat(64)}`,
  });
  const dispatch: ReadResult = {
    loc: loc(DISPATCH),
    text: 'm1 Bo: fifty for now.\n',
    truncated: true,
  };
  const other: ReadResult = {
    loc: loc(OTHER),
    text: '# dispatch\n\nm1 Cy: eighty.\n',
    truncated: false,
  };
  const note: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.first
        ? { ...line, sources: [{ target: DISPATCH, resolved: true }] }
        : line.loc.line_id === HARBOR_LINES.late
          ? { ...line, sources: [{ target: 'dispatch', resolved: true }] }
          : line,
    ),
  };
  const client = harborClient(note, { [DISPATCH]: dispatch, dispatch: other, [OTHER]: other });
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  const after = await side(/^After/);
  await user.click(before.getByRole('button', { name: DISPATCH }));
  expect(await before.findByText(/fifty for now/)).toBeVisible();
  await waitFor(() => {
    expect(client.reads).toContain('dispatch');
  });
  await waitFor(() => {
    expect(address(router)['source']).toBe(DISPATCH);
  });
  // The replacement's citation names the other note: it holds no text of this one.
  expect(after.getByRole('button', { name: 'dispatch' })).toHaveAttribute('aria-expanded', 'false');
  expect(after.queryByText(/fifty for now/)).toBeNull();
  expect(screen.getAllByText(/fifty for now/)).toHaveLength(1);
});

it('shows nothing for a source in the address that neither side cites', async () => {
  const user = userEvent.setup();
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(SHIPPING_NOTE)}`,
  );
  const panel = await comparison();
  await side(/^After/);
  await waitFor(() => {
    expect(panel.queryByText(/Finding which citation/)).toBeNull();
  });
  expect(screen.queryByText(/Parcels leave on weekdays/)).toBeNull();
  for (const button of panel.getAllByRole('button', { name: /^Harbor (call|sync)/ })) {
    expect(button).toHaveAttribute('aria-expanded', 'false');
  }
  // No source is open, so Escape closes the comparison.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(address(router)['source']).toBeUndefined();
});

it('shows why an open source could not be read, under its citation, and reads it again', async () => {
  const user = userEvent.setup();
  // The citation names the source by its title; the address holds its path.
  const failing: Record<string, ReadResult | Error> = {
    [CALL]: new ApiError(503, 'not_indexed', 'the index is being rebuilt'),
  };
  const client = harborClient(HARBOR_READ, failing);
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const after = await side(/^After/);
  expect(await after.findByRole('alert')).toBeVisible();
  expect(after.getByRole('button', { name: 'Harbor call 2026-02-13' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect((await side(/^Before/)).getByText('50', { selector: 'mark' })).toBeVisible();
  // The server is back: the control under the citation reads the source again.
  Reflect.deleteProperty(failing, CALL);
  await user.click(after.getByRole('button', { name: 'Try again' }));
  expect(await after.findByText(/from Monday the 16th/)).toBeVisible();
  expect(after.queryByRole('alert')).toBeNull();
  // Escape closes the source that is seen to be open.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(address(router)['compare']).toBe(PAIR);
});

it('asks again what a name stands for once a source was closed: an answer is not kept', async () => {
  const user = userEvent.setup();
  const client = harborClient();
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const asked = () => client.asked.filter((read) => read.max_lines === 1).map((read) => read.note);
  await waitFor(() => {
    expect(asked()).toEqual(
      expect.arrayContaining(['Harbor sync 2026-02-02', 'Harbor call 2026-02-13']),
    );
  });
  const first = asked().length;
  const call = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(call).toHaveAttribute('aria-expanded', 'true');
  });
  await user.click(call);
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  await user.click((await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  await waitFor(() => {
    expect(asked().length).toBeGreaterThan(first);
  });
  expect(asked().slice(first)).toContain('Harbor call 2026-02-13');
});

it('asks again what a name stands for on another note, where it names another source', async () => {
  // Both notes cite "Harbor call 2026-02-13". The server changes what the name stands for
  // between the two: what it answered for the first note is not used for the second.
  const NEW = 'sources/meetings/harbor-call-new.md';
  const renamed: ReadResult = {
    loc: { vault: 'team/harbor', note: NEW, checksum: `sha256:${'9'.repeat(64)}` },
    text: '# Harbor call 2026-02-13\n\nm1 Alice: the corrected minutes say 90 euros.\n',
    truncated: false,
  };
  const shipping: ReadResult = {
    loc: { vault: 'team/harbor', note: SHIPPING_NOTE, checksum: `sha256:${'5'.repeat(64)}` },
    text: '# Harbor shipping\n\n- [decision] Parcels leave on weekdays #stated (by:alice) src:[[Harbor call 2026-02-13]] (2026-02-13)\n',
    truncated: false,
    lines: [
      {
        ...without(lateLine(), 'superseded_by'),
        loc: { ...lateLine().loc, note: SHIPPING_NOTE, line_id: 'dddddddddddd', lines: [3, 3] },
        pointers: [],
      },
    ],
  };
  const answers: Record<string, ReadResult | Error> = { [SHIPPING_NOTE]: shipping };
  const client = harborClient(HARBOR_READ, answers);
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const call = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(call).toHaveAttribute('aria-expanded', 'true');
  });
  const lookups = () =>
    client.asked.filter((r) => r.max_lines === 1 && r.note === 'Harbor call 2026-02-13').length;
  const before = lookups();
  expect(before).toBeGreaterThan(0);
  // The name now stands for the new minutes; the old file is still there.
  answers['Harbor call 2026-02-13'] = renamed;
  answers[NEW] = renamed;
  const shippingAt = `vault=team%2Fharbor&folder=decisions&note=${encodeURIComponent(SHIPPING_NOTE)}`;
  await router.navigate(
    `/atlas?${shippingAt}&line=dddddddddddd&compare=open&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  const line = within(await panel.findByRole('article', { name: /selected line/i }));
  await waitFor(() => {
    expect(lookups()).toBeGreaterThan(before);
  });
  await waitFor(() => {
    expect(panel.queryByText(/Finding which citation/)).toBeNull();
  });
  // The old path is not what the name stands for here: its text is under no citation.
  expect(line.getByRole('button', { name: 'Harbor call 2026-02-13' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  expect(screen.queryByText(/from Monday the 16th/)).toBeNull();
  // Opened here, the citation shows what it names now.
  const user = userEvent.setup();
  await user.click(line.getByRole('button', { name: 'Harbor call 2026-02-13' }));
  expect(await line.findByText(/the corrected minutes say 90 euros/)).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(NEW);
  });
});

it('reads a source anew each time it is opened: an earlier answer is not shown for it', async () => {
  const user = userEvent.setup();
  const NEW = 'sources/meetings/harbor-call-new.md';
  const renamed: ReadResult = {
    loc: { vault: 'team/harbor', note: NEW, checksum: `sha256:${'9'.repeat(64)}` },
    text: '# Harbor call 2026-02-13\n\nm1 Alice: the corrected minutes say 90 euros.\n',
    truncated: false,
  };
  const answers: Record<string, ReadResult | Error> = {};
  const client = harborClient(HARBOR_READ, answers);
  // The read of the source by its path does not come back while the source is first open,
  // so the last answer held is the one for the title.
  let held = true;
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    held && tool === 'read' && args.note === CALL && args.max_lines === 40
      ? new Promise(() => undefined)
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(citation);
  expect(await (await side(/^After/)).findByText(/from Monday the 16th/)).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await user.click(citation);
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  // Later the name stands for another note; the old file is still there.
  held = false;
  answers['Harbor call 2026-02-13'] = renamed;
  answers[NEW] = renamed;
  await user.click(citation);
  expect(
    await (await side(/^After/)).findByText(/the corrected minutes say 90 euros/),
  ).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(NEW);
  });
  expect(screen.queryByText(/from Monday the 16th/)).toBeNull();
});

it('reads a source anew when it is opened straight after another, with no closing between', async () => {
  const user = userEvent.setup();
  const NEW = 'sources/meetings/harbor-call-new.md';
  const renamed: ReadResult = {
    loc: { vault: 'team/harbor', note: NEW, checksum: `sha256:${'9'.repeat(64)}` },
    text: '# Harbor call 2026-02-13\n\nm1 Alice: the corrected minutes say 90 euros.\n',
    truncated: false,
  };
  const answers: Record<string, ReadResult | Error> = {};
  const client = harborClient(HARBOR_READ, answers);
  // The read of the call by its path stays out, so the answer held is the one for its title.
  let held = true;
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    held && tool === 'read' && args.note === CALL && args.max_lines === 40
      ? new Promise(() => undefined)
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(citation);
  expect(await (await side(/^After/)).findByText(/from Monday the 16th/)).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  // Straight to the other citation, and the name is given to another note meanwhile.
  await user.click((await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  held = false;
  answers['Harbor call 2026-02-13'] = renamed;
  answers[NEW] = renamed;
  await user.click(citation);
  expect(
    await (await side(/^After/)).findByText(/the corrected minutes say 90 euros/),
  ).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(NEW);
  });
  expect(screen.queryByText(/from Monday the 16th/)).toBeNull();
});

it('keeps a path the server gave when an earlier lookup of the same name fails late', async () => {
  const user = userEvent.setup();
  // The one-line lookup of the sync fails, slowly; its own read, asked later, succeeds.
  let fail: (error: Error) => void = () => undefined;
  const slow = new Promise<ReadResult>((_, reject) => {
    fail = reject;
  });
  const client = harborClient();
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    tool === 'read' && args.note === 'Harbor sync 2026-02-02' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  await user.click((await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' }));
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  const sync = (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' });
  await user.click(sync);
  expect(
    await (await side(/^Before/)).findByText(/anything above needs a second person/),
  ).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  fail(new ApiError(503, 'not_indexed', 'the index is being rebuilt'));
  await new Promise((done) => setTimeout(done, 20));
  expect(sync).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText(/anything above needs a second person/)).toBeVisible();
  expect(screen.queryByText(/A cited source could not be read/)).toBeNull();
});

it('leaves a source in the address as written when no citation on show has that name', async () => {
  // The courier's line cites the sync only; the address names the call, by its title.
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.unstamped}&source=${encodeURIComponent('Harbor call 2026-02-13')}`,
  );
  const panel = await comparison();
  await panel.findByRole('article', { name: /selected line/i });
  await waitFor(() => {
    expect(panel.queryByText(/Finding which citation/)).toBeNull();
  });
  await new Promise((done) => setTimeout(done, 20));
  expect(address(router)['source']).toBe('Harbor call 2026-02-13');
  expect(screen.queryByText(/from Monday the 16th/)).toBeNull();
});

it('gives the focus back when Back closes a source or the comparison under it', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}`);
  const toggle = await screen.findByRole('button', { name: 'Compare' });
  await user.click(toggle);
  const call = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(call);
  const inside = await (
    await side(/^After/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  inside.focus();
  expect(inside).toHaveFocus();
  // Back closes the quote, and the link in it goes: the focus is on its citation.
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  await waitFor(() => {
    expect(call).toHaveFocus();
  });
  // Back again closes the comparison: the focus is on the button that opens it.
  await router.navigate(-1);
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  await waitFor(() => {
    expect(toggle).toHaveFocus();
  });
});

it('lets a day chosen in the comparison stand over a step of the slider still settling', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=open`);
  await side(/^After/);
  const slider = screen.getByRole('slider', { name: 'View the brain as of' });
  slider.focus();
  // One step back from Now: shown at once, and committed only after it settles.
  await user.keyboard('{ArrowLeft}');
  await user.click(screen.getByRole('button', { name: '2026-03-10 stamp of the replacement' }));
  await waitFor(() => {
    expect(address(router)['as_of']).toBe('2026-03-10');
  });
  await new Promise((done) => setTimeout(done, 400));
  expect(address(router)['as_of']).toBe('2026-03-10');
});

it('counts today from a replacement read from another note, as from the note’s own lines', async () => {
  // The server has stamped the replacement tomorrow, as the reader counts: its day is ahead.
  const now = new Date();
  const day = (offset: number) => {
    const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
    const two = (n: number) => String(n).padStart(2, '0');
    return `${String(at.getFullYear())}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
  };
  const LIMITS = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
    valid: { from: day(1) },
    written: day(1),
  };
  const here = withFirst(() => ({
    valid: { from: '2026-02-02', to: day(1) },
    superseded_by: [moved.loc],
  }));
  here.lines = (here.lines ?? []).filter((line) => line.loc.line_id !== HARBOR_LINES.late);
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] The Harbor refund limit is 80 euros #stated (by:alice) src:[[Harbor call 2026-02-13]]\n',
    truncated: false,
    lines: [moved],
  };
  renderApp(harborClient(here, { [LIMITS]: there }), `/atlas?${NOTE}&compare=open`);
  expect(await (await side(/^After/)).findByText('Applies now')).toBeVisible();
  expect((await side(/^Before/)).getByText('No longer in effect now')).toBeVisible();
});

it('says so when it cannot ask which citation names the open source', async () => {
  const user = userEvent.setup();
  const down = new ApiError(503, 'not_indexed', 'the index is being rebuilt');
  const client = harborClient(HARBOR_READ, { 'Harbor call 2026-02-13': down, [CALL]: down });
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  expect(
    await panel.findByText(/A cited source could not be read, so it is not known which citation/),
  ).toBeVisible();
  const before = client.reads.filter((name) => name === 'Harbor call 2026-02-13').length;
  await user.click(panel.getByRole('button', { name: 'Try again' }));
  await waitFor(() => {
    expect(client.reads.filter((name) => name === 'Harbor call 2026-02-13').length).toBe(
      before + 1,
    );
  });
  // It counts as open: Escape closes it first.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(address(router)['compare']).toBe(PAIR);
});

it('keeps the focus in the sheet when asking again finds the citation of the open source', async () => {
  const user = userEvent.setup();
  const down = new ApiError(503, 'not_indexed', 'the index is being rebuilt');
  const answers: Record<string, ReadResult | Error> = { 'Harbor call 2026-02-13': down };
  renderApp(
    harborClient(HARBOR_READ, answers),
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  const again = await panel.findByRole('button', { name: 'Try again' });
  Reflect.deleteProperty(answers, 'Harbor call 2026-02-13');
  again.focus();
  await user.keyboard('{Enter}');
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(citation).toHaveAttribute('aria-expanded', 'true');
  });
  // The button went with the answer: the focus is on the heading, not lost.
  expect(panel.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('heading', { name: /^Before and after/ })).toHaveFocus();
});

it('gives the focus back to the citation when Back closes a source from a control that stays', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=open`);
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(citation);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  // A day is chosen in the sheet: its button stays, and keeps the focus.
  const day = screen.getByRole('button', { name: /^2026-03-10 / });
  await user.click(day);
  await waitFor(() => {
    expect(address(router)).toMatchObject({ as_of: '2026-03-10', source: CALL });
  });
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['as_of']).toBeUndefined();
  });
  expect(citation).toHaveAttribute('aria-expanded', 'true');
  // The source is still open: the focus has not moved yet.
  expect(day).toHaveFocus();
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  await waitFor(() => {
    expect(citation).toHaveFocus();
  });
});

it('leaves the focus where the reader put it when a late answer opens a citation further up', async () => {
  // Both sides cite the call: the replacement by its path, the earlier line by its
  // title, which the server is slow to resolve. The page is opened at this address.
  const both = withFirst((line) => ({
    sources: [...line.sources, { target: 'Harbor call 2026-02-13', at: 'm3', resolved: true }],
  }));
  both.lines = (both.lines ?? []).map((line) =>
    line.loc.line_id === HARBOR_LINES.late
      ? { ...line, sources: line.sources.map((source) => ({ ...source, target: CALL })) }
      : line,
  );
  let release: (answer: ReadResult) => void = () => undefined;
  const slow = new Promise<ReadResult>((resolve) => {
    release = resolve;
  });
  const client = harborClient(both);
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    tool === 'read' && args.note === 'Harbor call 2026-02-13' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`);
  const after = (await side(/^After/)).getByRole('button', { name: CALL });
  await waitFor(() => {
    expect(after).toHaveAttribute('aria-expanded', 'true');
  });
  const slider = screen.getByRole('slider', { name: 'View the brain as of' });
  slider.focus();
  const answer = await call('read', { vault: 'team/harbor', note: CALL });
  release(answer);
  const before = (await side(/^Before/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(before).toHaveAttribute('aria-expanded', 'true');
  });
  await new Promise((done) => setTimeout(done, 20));
  expect(slider).toHaveFocus();
});

it('gives the focus to the citation Back reopened once the server says which one it is', async () => {
  // The page is opened with the call's source in the address, and the lookup of the
  // call's name is slow: the sync is opened meanwhile, then Back returns to the call.
  let release: (answer: ReadResult) => void = () => undefined;
  const slow = new Promise<ReadResult>((resolve) => {
    release = resolve;
  });
  const client = harborClient();
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    tool === 'read' && args.note === 'Harbor call 2026-02-13' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const SYNC = 'sources/meetings/harbor-sync-2026-02-02.md';
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  await router.navigate(`/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(SYNC)}`);
  const inside = await (
    await side(/^Before/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  inside.focus();
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  const answer = await call('read', { vault: 'team/harbor', note: CALL });
  release(answer);
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(citation).toHaveAttribute('aria-expanded', 'true');
  });
  await waitFor(() => {
    expect(citation).toHaveFocus();
  });
});

it('does not take the focus the reader moved while Back was waiting for the citation', async () => {
  let release: (answer: ReadResult) => void = () => undefined;
  const slow = new Promise<ReadResult>((resolve) => {
    release = resolve;
  });
  const client = harborClient();
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    tool === 'read' && args.note === 'Harbor call 2026-02-13' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const SYNC = 'sources/meetings/harbor-sync-2026-02-02.md';
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  await router.navigate(`/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(SYNC)}`);
  const inside = await (
    await side(/^Before/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  inside.focus();
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  // The reader goes on to a button of the sheet before the server answers.
  const close = panel.getByRole('button', { name: 'Close' });
  close.focus();
  release(await call('read', { vault: 'team/harbor', note: CALL }));
  const citation = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await waitFor(() => {
    expect(citation).toHaveAttribute('aria-expanded', 'true');
  });
  await new Promise((done) => setTimeout(done, 20));
  expect(close).toHaveFocus();
});

it('moves the focus on to the citation Back opened from, when the server names it after another', async () => {
  const user = userEvent.setup();
  // The earlier line cites the call by its path, and the sync; the replacement cites
  // the call by its title, and that is where it is opened from.
  const both = withFirst((line) => ({
    sources: [...line.sources, { target: CALL, at: 'm3', resolved: true }],
  }));
  let held = false;
  let release: (answer: ReadResult) => void = () => undefined;
  const slow = new Promise<ReadResult>((resolve) => {
    release = resolve;
  });
  const client = harborClient(both);
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    held && tool === 'read' && args.note === 'Harbor call 2026-02-13' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  const mine = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const other = (await side(/^Before/)).getByRole('button', { name: CALL });
  await user.click(mine);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await user.click((await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  // From here on the server is slow to say which note the call's title names.
  held = true;
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  // The citation by path is known at once, and has the focus meanwhile.
  await waitFor(() => {
    expect(other).toHaveFocus();
  });
  expect(mine).toHaveAttribute('aria-expanded', 'false');
  release(await call('read', { vault: 'team/harbor', note: CALL }));
  await waitFor(() => {
    expect(mine).toHaveAttribute('aria-expanded', 'true');
  });
  await waitFor(() => {
    expect(mine).toHaveFocus();
  });
});

it('reads replacements in other notes four at a time, also when one is asked again', async () => {
  const user = userEvent.setup();
  const late = lateLine();
  const names = [1, 2, 3, 4, 5, 6].map((n) => `decisions/n${String(n)}.md`);
  const moved = (note: string, n: number) => ({
    ...late,
    loc: { ...late.loc, note, line_id: String(n).repeat(12), lines: [3, 3] as [number, number] },
  });
  const here = withFirst(() => ({
    superseded_by: names.map((note, i) => moved(note, i + 1).loc),
  }));
  here.lines = (here.lines ?? []).filter((line) => line.loc.line_id !== HARBOR_LINES.late);
  const pending: { note: string; ok: () => void; fail: () => void }[] = [];
  let out = 0;
  let most = 0;
  const client = harborClient(here);
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string }, ...rest: unknown[]) => {
    const note = args.note ?? '';
    const n = names.indexOf(note) + 1;
    if (tool !== 'read' || n === 0) {
      return (call as (...all: unknown[]) => unknown)(tool, args, ...rest);
    }
    out += 1;
    most = Math.max(most, out);
    return new Promise<ReadResult>((resolve, reject) => {
      pending.push({
        note,
        ok: () => {
          out -= 1;
          resolve({
            loc: { vault: 'team/harbor', note, checksum: late.loc.checksum, lines: [3, 3] },
            text: '- [supersedes] The Harbor refund limit is 80 euros #stated (by:alice)\n',
            truncated: false,
            lines: [moved(note, n)],
          });
        },
        fail: () => {
          out -= 1;
          reject(new ApiError(500, 'internal', 'the read failed'));
        },
      });
    });
  }) as typeof client.call;
  renderApp(client, `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  await waitFor(() => {
    expect(pending).toHaveLength(4);
  });
  // The first fails: the fifth takes its place.
  pending[0]?.fail();
  await waitFor(() => {
    expect(pending).toHaveLength(5);
  });
  // Asked again while four are out: it waits its turn.
  await user.click(await panel.findByRole('button', { name: /try again|retry/i }));
  await new Promise((done) => setTimeout(done, 20));
  expect(pending).toHaveLength(5);
  expect(out).toBe(4);
  for (let i = 1; i < 7; i += 1) {
    await waitFor(() => {
      expect(pending.length).toBeGreaterThan(i);
    });
    pending[i]?.ok();
  }
  expect(await (await side(/^After/)).findByText(/In another note/)).toBeVisible();
  expect(pending).toHaveLength(7);
  expect(most).toBe(4);
});

it('does not take the focus out of the date field when Back reopens a source', async () => {
  const user = userEvent.setup();
  // The replacement cites the call by its path: Back shows its quote at once.
  const byPath: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.late
        ? { ...line, sources: line.sources.map((source) => ({ ...source, target: CALL })) }
        : line,
    ),
  };
  const router = renderApp(harborClient(byPath), `/atlas?${NOTE}&compare=open`);
  const citation = (await side(/^After/)).getByRole('button', { name: CALL });
  await user.click(citation);
  await waitFor(() => {
    expect(citation).toHaveAttribute('aria-expanded', 'true');
  });
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  // A day is typed in the scrubber's field and not yet asked for: leaving the field
  // would ask for it.
  const field = screen.getByLabelText('Date to view');
  field.focus();
  fireEvent.change(field, { target: { value: '2026-02-10' } });
  await router.navigate(-1);
  await waitFor(() => {
    expect(citation).toHaveAttribute('aria-expanded', 'true');
  });
  await new Promise((done) => setTimeout(done, 20));
  expect(field).toHaveFocus();
  expect(field).toHaveValue('2026-02-10');
  expect(address(router)['source']).toBe(CALL);
  expect(address(router)['as_of']).toBeUndefined();
  // Escape closes the quote from there, and the field keeps the focus and its day.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(field).toHaveFocus();
  expect(field).toHaveValue('2026-02-10');
  expect(address(router)['as_of']).toBeUndefined();
  // And the comparison, the same way.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(field).toHaveFocus();
  expect(field).toHaveValue('2026-02-10');
  expect(address(router)['as_of']).toBeUndefined();
  expect(address(router)['compare']).toBeUndefined();
});

it('gives the focus back when a step forward returns to a source whose quote took it away', async () => {
  // As above: the lookup of the call's name is slow. Back from the sync to the call
  // takes the sync's quote away, with the focus in it; Forward returns to the sync.
  const client = harborClient();
  const call = client.call.bind(client);
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    tool === 'read' && args.note === 'Harbor call 2026-02-13' && args.max_lines === 1
      ? new Promise(() => undefined)
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const SYNC = 'sources/meetings/harbor-sync-2026-02-02.md';
  const router = renderApp(
    client,
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  const panel = await comparison();
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  await router.navigate(`/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(SYNC)}`);
  const inside = await (
    await side(/^Before/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  inside.focus();
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  expect(await panel.findByText(/Finding which citation names the open source/)).toBeVisible();
  await router.navigate(1);
  await waitFor(() => {
    expect(address(router)['source']).toBe(SYNC);
  });
  const sync = (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' });
  await waitFor(() => {
    expect(sync).toHaveAttribute('aria-expanded', 'true');
  });
  await waitFor(() => {
    expect(sync).toHaveFocus();
  });
});

it('opens with an empty decision in the address as with none', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&decision=`);
  await user.click(await screen.findByRole('button', { name: 'Compare' }));
  await side(/^After/);
  expect(address(router)['compare']).toBe('open');
});

it('says that a pair the address names is not there, and shows no other in its place', async () => {
  const user = userEvent.setup();
  // The replacement the address names was in another note, and is gone; the note's own
  // change, with the same two ids, is not that pair.
  const gone = `${PAIR}@decisions/west.md`;
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=${encodeURIComponent(gone)}`);
  const panel = await comparison();
  expect(
    await panel.findByText(
      /The pair this address names is not among the changes read from this note/,
    ),
  ).toBeVisible();
  expect(screen.queryByRole('article', { name: /^Before/ })).toBeNull();
  expect(address(router)['compare']).toBe(gone);
  await user.click(panel.getByRole('button', { name: 'Show the change this note records' }));
  await waitFor(() => {
    expect(address(router)['compare']).toBe(PAIR);
  });
  expect((await side(/^After/)).getByText('80', { selector: 'mark' })).toBeVisible();
});

it('takes the focus at its heading when opened from the scrubber, and not from the address', async () => {
  const user = userEvent.setup();
  renderApp(harborClient(), `/atlas?${NOTE}`);
  const toggle = await screen.findByRole('button', { name: 'Compare' });
  toggle.focus();
  await user.keyboard('{Enter}');
  const panel = await comparison();
  await waitFor(() => {
    expect(panel.getByRole('heading', { name: /^Before and after/ })).toHaveFocus();
  });
  // Closed, the focus is back on the button.
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(toggle).toHaveFocus();
  });
});

it('leaves the focus alone when the address opens the comparison', async () => {
  renderApp(harborClient(), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  await side(/^After/);
  expect(panel.getByRole('heading', { name: /^Before and after/ })).not.toHaveFocus();
});

it('gives the focus to the citation of the source that Back reopened', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=open`);
  const call = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const sync = (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' });
  await user.click(call);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await user.click(sync);
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  await router.navigate(-1);
  await waitFor(() => {
    expect(call).toHaveAttribute('aria-expanded', 'true');
  });
  expect(sync).toHaveAttribute('aria-expanded', 'false');
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  // The last one clicked was the other citation, which is closed: not that one.
  expect(call).toHaveFocus();
});

it('marks no words when the text of a line was not read', async () => {
  const LIMITS = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
  };
  const here = withFirst(() => ({ superseded_by: [moved.loc] }));
  here.lines = (here.lines ?? []).filter((line) => line.loc.line_id !== HARBOR_LINES.late);
  // The answer holds the line's record, and not the text of its line.
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum },
    text: '',
    truncated: false,
    lines: [moved],
  };
  renderApp(harborClient(here, { [LIMITS]: there }), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  expect(
    await panel.findByText(
      'The words that differ are not marked: the text of a line was not read.',
    ),
  ).toBeVisible();
  expect((await side(/^After/)).getByText('Backdated')).toBeVisible();
  expect(document.querySelector('mark')).toBeNull();
});

it('says what a selected line names as the line it replaces, when no pair can be shown', async () => {
  const late = lateLine();
  const only = (pointers: typeof late.pointers): ReadResult => ({
    ...HARBOR_READ,
    lines: [{ ...late, pointers }],
  });
  const at = `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`;
  // In another note: that is where the pair is shown.
  const router = renderApp(
    harborClient(only(late.pointers.map((p) => ({ ...p, target: 'Harbor limits' }))), {
      'Harbor limits': LIMITS_READ,
    }),
    at,
  );
  const panel = await comparison();
  expect(await panel.findByText('Nothing has replaced the selected line.')).toBeVisible();
  expect(
    panel.getByText(/It replaces a line of “Harbor limits”, which is not this note/),
  ).toBeVisible();
  expect(address(router)['line']).toBe(HARBOR_LINES.late);
});

it('does not send the reader to another note for a line of this note that was not read', async () => {
  // The pointer names this note; the line it names is past what one read holds.
  const late = lateLine();
  const partial: ReadResult = { ...HARBOR_READ, truncated: true, lines: [late] };
  renderApp(harborClient(partial), `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`);
  const panel = await comparison();
  expect(
    await panel.findByText(
      /It names a line of this note as the one it replaces, and that line is not among the lines read/,
    ),
  ).toBeVisible();
  expect(panel.queryByText(/which is not this note/)).toBeNull();
  expect(panel.queryByText(/it names no line that it replaces/)).toBeNull();
});

it('does not say a line replaces nothing when the line it names lost its details', async () => {
  // The earlier line is there, cut, and no longer says what replaced it.
  const cut: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.first
        ? { ...without(line, 'superseded_by'), cut: true as const }
        : line,
    ),
  };
  renderApp(harborClient(cut), `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`);
  const panel = await comparison();
  expect(await panel.findByText('Nothing has replaced the selected line.')).toBeVisible();
  expect(
    panel.getByText(
      /It names a line of this note as the one it replaces, but that line is not marked as replaced by it/,
    ),
  ).toBeVisible();
  expect(panel.queryByText(/it names no line that it replaces/)).toBeNull();
});

it('writes only its own two parameters: the rest of the address stays', async () => {
  const user = userEvent.setup();
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&decision=${HARBOR_LINES.first}&live=1&extra=keep`,
  );
  const kept = { decision: HARBOR_LINES.first, live: '1', extra: 'keep', folder: 'decisions' };
  await user.click(await screen.findByRole('button', { name: 'Compare' }));
  // The decision in view is the refund limit's: it is named at once, by its line.
  await waitFor(() => {
    expect(address(router)).toMatchObject({ ...kept, compare: HARBOR_LINES.first });
  });
  expect(await (await side(/^Before/)).findByText('50')).toBeVisible();
  await user.click((await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' }));
  await waitFor(() => {
    expect(address(router)).toMatchObject({ ...kept, compare: PAIR, source: CALL });
  });
  await user.click((await comparison()).getByRole('button', { name: 'Close' }));
  await waitFor(() => {
    expect(address(router)).toEqual({
      vault: 'team/harbor',
      note: HARBOR_NOTE,
      ...kept,
    });
  });
});

it('gives the focus back to the citation a source was opened from', async () => {
  const user = userEvent.setup();
  // Both sides cite the call, so both citations are open together.
  const both = withFirst((line) => ({
    sources: [...line.sources, { target: 'Harbor call 2026-02-13', at: 'm3', resolved: true }],
  }));
  const router = renderApp(harborClient(both), `/atlas?${NOTE}&compare=open`);
  const mine = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const other = (await side(/^Before/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  mine.focus();
  await user.keyboard('{Enter}');
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await waitFor(() => {
    expect(other).toHaveAttribute('aria-expanded', 'true');
  });
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(mine).toHaveFocus();
  expect(other).not.toHaveFocus();
});

it('gives the focus back on Back to the citation of the side a source was opened from', async () => {
  const user = userEvent.setup();
  // Both sides cite the call; it is opened from After, then the sync from Before.
  const both = withFirst((line) => ({
    sources: [...line.sources, { target: 'Harbor call 2026-02-13', at: 'm3', resolved: true }],
  }));
  const router = renderApp(harborClient(both), `/atlas?${NOTE}&compare=open`);
  const mine = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const other = (await side(/^Before/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(mine);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await user.click((await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  const inside = await (
    await side(/^Before/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  inside.focus();
  await router.navigate(-1);
  await waitFor(() => {
    expect(mine).toHaveAttribute('aria-expanded', 'true');
  });
  await waitFor(() => {
    expect(mine).toHaveFocus();
  });
  expect(other).not.toHaveFocus();
});

it('gives the focus back to the side a source was opened from after a change of day', async () => {
  const user = userEvent.setup();
  const both = withFirst((line) => ({
    sources: [...line.sources, { target: 'Harbor call 2026-02-13', at: 'm3', resolved: true }],
  }));
  const router = renderApp(harborClient(both), `/atlas?${NOTE}&compare=open`);
  const mine = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const other = (await side(/^Before/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  await user.click(mine);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  // The atlas writes the day, in an entry of its own.
  await user.click(screen.getByRole('button', { name: /^2026-03-10 / }));
  await waitFor(() => {
    expect(address(router)).toMatchObject({ as_of: '2026-03-10', source: CALL });
  });
  await waitFor(() => {
    expect(other).toHaveAttribute('aria-expanded', 'true');
  });
  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(address(router)['source']).toBeUndefined();
  });
  expect(mine).toHaveFocus();
  expect(other).not.toHaveFocus();
});

it('shows a line corrected on its first day as current only that day and since replaced', async () => {
  const user = userEvent.setup();
  const same = withFirst(() => ({
    date: '2026-02-16',
    written: '2026-02-16',
    valid: { from: '2026-02-16', to: '2026-02-16' },
  }));
  same.text = same.text
    .replace('(by:alice 2026-02-02)', '(by:alice 2026-02-16)')
    .replace('@m1 (2026-02-02)', '@m1 (2026-02-16)');
  renderApp(harborClient(same), `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  expect(before.getByText(/on 2026-02-16 only: a newer line replaces it that day/)).toBeVisible();
  expect(before.getByText('Replaced on 2026-02-16, the day it started.')).toBeVisible();
  expect(before.getByText('2026-02-16, the day its range starts')).toBeVisible();

  await user.click(screen.getByRole('button', { name: /2026-02-16 start of the earlier line/ }));
  expect(await before.findByText('On 2026-02-16')).toBeVisible();
  expect(before.getByText('Replaced on 2026-02-16, the day it started.')).toBeVisible();
  expect((await side(/^After/)).getByText('Applies on 2026-02-16')).toBeVisible();
});

it('shows a backdated replacement that was itself corrected on its first day', async () => {
  const late = HARBOR_READ.lines?.find((line) => line.loc.line_id === HARBOR_LINES.late);
  if (!late) throw new Error('missing backdated fixture');
  const next = {
    ...late,
    loc: { ...late.loc, line_id: '111111111111', lines: [16, 16] as [number, number] },
    pointers: late.pointers.map((p) => ({ ...p, line_id: HARBOR_LINES.late })),
  };
  const chain = {
    ...HARBOR_READ,
    text:
      HARBOR_READ.text +
      `- [supersedes] @effective:2026-02-16 Limit is 90 euros, replacing [[Harbor refunds#^${HARBOR_LINES.late}]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n`,
    lines: (HARBOR_READ.lines ?? [])
      .map((line) =>
        line === late
          ? { ...line, valid: { from: '2026-02-16', to: '2026-02-16' }, superseded_by: [next.loc] }
          : line,
      )
      .concat(next),
  };
  renderApp(harborClient(chain), `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-16`);
  const after = await side(/^After/);
  expect(after.getByText(/on 2026-02-16 only: a newer line replaces it that day/)).toBeVisible();
  expect(after.getByText('Replaced on 2026-02-16, the day it started.')).toBeVisible();
  expect(after.getByText('Backdated')).toBeVisible();
  expect(after.getByText('2026-03-10, 22 days after its range starts')).toBeVisible();
  expect(
    screen.getByText(
      'The replacement applies on 2026-02-16 only and is stamped 2026-03-10, 22 days later.',
    ),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: '2026-02-16 start of the replacement' })).toBeVisible();
});

it('keeps an explicitly empty range even with a replacement on the same day', async () => {
  const empty = withFirst(() => ({ valid: { from: '2026-02-16', to: '2026-02-16' } }));
  empty.text = empty.text.replace('[decision]', '[decision] @effective[2026-02-16,2026-02-16)');
  renderApp(harborClient(empty), `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  expect(before.getByText('Never applied: its range holds no day')).toBeVisible();
  expect(screen.queryByRole('button', { name: /start of the earlier line/ })).toBeNull();
});

it.each(['missing', 'empty', 'partial'])(
  'respects an earlier replacement when the original text is %s and dates are equal',
  async (text) => {
    const unread = withFirst((line) => ({
      loc: text === 'missing' ? without(line.loc, 'lines') : line.loc,
      valid: { from: '2026-03-01', to: '2026-03-01' },
    }));
    if (text !== 'missing') {
      unread.loc = { ...unread.loc, lines: [12, 15] };
      unread.text = text === 'empty' ? '' : '- [decision] @effective[2026-03';
      unread.cut = true;
    }
    renderApp(harborClient(unread), `/atlas?${NOTE}&compare=open`);
    const before = await side(/^Before/);
    expect(before.getByText('Never applied: its range holds no day')).toBeVisible();
    expect(screen.queryByRole('button', { name: /start of the earlier line/ })).toBeNull();
  },
);

it('uses the complete replacement list when the cut hides an explicitly empty range', async () => {
  const note = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note, lines: [3, 3] as [number, number] },
    valid: { from: '2026-02-20' },
  };
  // The cut hides @effective[2026-02-16,2026-02-16) and shortens the list of sources.
  const here = withFirst(() => ({
    cut: true,
    valid: { from: '2026-02-16', to: '2026-02-16' },
    superseded_by: [moved.loc],
  }));
  here.cut = true;
  here.text = here.text.slice(0, here.text.indexOf(' The Harbor refund limit'));
  here.lines = (here.lines ?? []).slice(0, 1);
  here.superseded = [{ line: 12, by: [moved.loc] }];
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note, checksum: moved.loc.checksum, lines: [3, 3] },
    text: `- [supersedes] @effective:2026-02-20 The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^${HARBOR_LINES.first}]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n`,
    truncated: false,
    lines: [moved],
  };
  renderApp(harborClient(here, { [note]: there }), `/atlas?${NOTE}&compare=open`);
  expect(await (await side(/^After/)).findByText(/^from 2026-02-20, with no end/)).toBeVisible();
  const before = await side(/^Before/);
  expect(before.getByText('Applies').nextElementSibling).toHaveTextContent(/^never:/);
  expect(before.getByText('Now').nextElementSibling).toHaveTextContent(/^Never applied/);
  expect(before.getByText(/The server cut some details of this line/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /2026-02-16/ })).toBeNull();
});

it('uses the stamp of a replacement without a validity range', async () => {
  const stamped = HARBOR_READ.lines?.find((line) => line.loc.line_id === HARBOR_LINES.undated);
  if (!stamped) throw new Error('missing stamped fixture');
  const unread = withFirst((line) => ({
    loc: without(line.loc, 'lines'),
    valid: { from: '2026-02-05', to: '2026-02-05' },
    superseded_by: [stamped.loc],
  }));
  renderApp(harborClient(unread), `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  expect(before.getByText('Replaced on 2026-02-05, the day it started.')).toBeVisible();
  expect(
    screen.getByRole('button', { name: /2026-02-05 start of the earlier line/ }),
  ).toBeVisible();
});

it('uses an earlier stamp even when the replacement’s evidence was cut', async () => {
  const stamped = HARBOR_READ.lines?.find((line) => line.loc.line_id === HARBOR_LINES.undated);
  if (!stamped) throw new Error('missing stamped fixture');
  const unread = withFirst((line) => ({
    loc: without(line.loc, 'lines'),
    valid: { from: '2026-03-01', to: '2026-03-01' },
    superseded_by: [stamped.loc],
  }));
  unread.cut = true;
  unread.lines = (unread.lines ?? []).map((line) =>
    line === stamped ? { ...line, cut: true } : line,
  );
  renderApp(harborClient(unread), `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  expect(before.getByText('Never applied: its range holds no day')).toBeVisible();
  expect(screen.queryByRole('button', { name: /start of the earlier line/ })).toBeNull();
});

it('distinguishes an undated replacement from one whose record was not read', async () => {
  const undated = HARBOR_READ.lines?.find((line) => line.loc.line_id === HARBOR_LINES.undated);
  if (!undated) throw new Error('missing undated fixture');
  // One replacement starts on February 16. The other has no date or stamp.
  const unread = withFirst((line) => ({
    loc: without(line.loc, 'lines'),
    valid: { from: '2026-02-02', to: '2026-02-02' },
    superseded_by: [...(line.superseded_by ?? []), undated.loc],
  }));
  unread.lines = (unread.lines ?? []).map((line) =>
    line === undated ? without(line, 'written') : line,
  );
  unread.text = unread.text.replace(' (by:alice 2026-02-05)', '');
  renderApp(harborClient(unread), `/atlas?${NOTE}&compare=open`);
  const before = await side(/^Before/);
  expect(before.getByText('Never applied: its range holds no day')).toBeVisible();
  expect(screen.queryByRole('button', { name: /start of the earlier line/ })).toBeNull();
});

it('claims no start for a line that never applied', async () => {
  // The earlier line would have started in March; its replacement applies from 16 February.
  const never = withFirst(() => ({
    valid: { from: '2026-03-01', to: '2026-02-16' },
    written: '2026-03-10',
  }));
  renderApp(harborClient(never), `/atlas?${NOTE}&compare=open&as_of=2026-03-05`);
  const before = await side(/^Before/);
  expect(
    before.getByText(/never: it would start on 2026-03-01, and its range ends on 2026-02-16/),
  ).toBeVisible();
  expect(before.getByText('Never applied: its range holds no day')).toBeVisible();
  expect(before.queryByText('Backdated')).toBeNull();
  expect(before.queryByText(/after its range starts/)).toBeNull();
  expect(screen.queryByRole('button', { name: /2026-03-01/ })).toBeNull();
});

it('shows the range the server gave, and holds the day against the same range', async () => {
  // An explicit end after the replacement's start: both lines apply on 20 February.
  const overlap = withFirst(() => ({ valid: { from: '2026-02-02', to: '2026-04-01' } }));
  renderApp(harborClient(overlap), `/atlas?${NOTE}&compare=open&as_of=2026-02-20`);
  const before = await side(/^Before/);
  expect(before.getByText(/2026-02-02 until 2026-04-01/)).toBeVisible();
  expect(before.getByText('Applies on 2026-02-20')).toBeVisible();
  expect(before.queryByText(/until 2026-02-16/)).toBeNull();
});

it('says what was not read: a note cut short, and a line whose details were cut', async () => {
  const lines = (HARBOR_READ.lines ?? [])
    .filter((line) => line.loc.line_id !== HARBOR_LINES.late)
    .map((line) => without(line, 'superseded_by'));
  const short: ReadResult = { ...HARBOR_READ, truncated: true, lines };
  const router = renderApp(harborClient(short), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  // Nothing is claimed about the lines that were not read.
  expect(
    await panel.findByText(
      'No line of the part of this note that was read has been replaced, so there is no before and after to compare.',
    ),
  ).toBeVisible();
  expect(panel.getByText(/a change whose earlier line is further down/)).toBeVisible();
  expect(address(router)['compare']).toBe('open');
  // A selected line that the read did not reach is not said to be unreplaced.
  await router.navigate(`/atlas?${NOTE}&compare=open&line=ffffffffffff`);
  expect(
    await panel.findByText(
      'The selected line is not among the lines read from the part of this note that was read, so nothing is said here about what replaced it.',
    ),
  ).toBeVisible();
});

it('claims no absence from a line whose details the server cut', async () => {
  const cut: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? [])
      .filter((line) => line.loc.line_id !== HARBOR_LINES.late)
      .map((line) => ({ ...without(line, 'superseded_by'), cut: true as const, sources: [] })),
  };
  const router = renderApp(
    harborClient(cut),
    `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.first}`,
  );
  const panel = await comparison();
  expect(
    await panel.findByText(
      'The server cut some details of the selected line, so whether a line replaced it, and what it replaces, are not known here.',
    ),
  ).toBeVisible();
  expect(panel.getByText(/The server cut some details of this line/)).toBeVisible();
  expect(panel.queryByText('This line cites no source and no code.')).toBeNull();
  // With no line selected, the note is not said to hold no change either.
  await router.navigate(`/atlas?${NOTE}&compare=open`);
  expect(
    await panel.findByText(
      'No replaced line was found in this note, but the server cut some details of its lines, so one may be missing.',
    ),
  ).toBeVisible();
});

it('says that a line is replaced when its replacement cannot be named', async () => {
  const unnamed = withFirst((line) => ({
    superseded_by: (line.superseded_by ?? []).map((loc) => without(loc, 'line_id')),
  }));
  renderApp(harborClient(unnamed), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  expect(
    await panel.findByText(
      'A line of this note is marked as replaced, but the replacement cannot be named here, so there is no pair to show.',
    ),
  ).toBeVisible();
});

it('says in which note a replacement is, when it is not the selected one', async () => {
  const LIMITS = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
  };
  const here = withFirst(() => ({ superseded_by: [moved.loc] }));
  here.lines = (here.lines ?? []).filter((line) => line.loc.line_id !== HARBOR_LINES.late);
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] The Harbor refund limit is 80 euros #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] (2026-02-13)\n',
    truncated: false,
    lines: [moved],
  };
  renderApp(harborClient(here, { [LIMITS]: there }), `/atlas?${NOTE}&compare=open`);
  const after = await side(/^After/);
  expect(await after.findByText(LIMITS)).toBeVisible();
  expect(after.getByText(/In another note:/)).toBeVisible();
  expect((await side(/^Before/)).queryByText(/In another note:/)).toBeNull();
});

it('starts from the decision the address has in view', async () => {
  // A second decision of the note, corrected once, after the refund limit.
  const base = lateLine();
  const loc = (id: string, at: number) => ({
    ...base.loc,
    line_id: id,
    lines: [at, at] as [number, number],
  });
  const courierOld = {
    ...without(base, 'superseded_by'),
    loc: loc('bbbbbbbbbbbb', 20),
    pointers: [],
    valid: { from: '2026-02-02', to: '2026-03-01' },
    written: '2026-02-02',
    superseded_by: [loc('cccccccccccc', 21)],
  };
  const courierNew = {
    ...without(base, 'superseded_by'),
    loc: loc('cccccccccccc', 21),
    pointers: [],
    valid: { from: '2026-03-01' },
    written: '2026-03-01',
  };
  const two: ReadResult = {
    ...HARBOR_READ,
    text: `${HARBOR_READ.text}\n\n\n\n- [decision] The Harbor courier is Swift\n- [supersedes] The Harbor courier is Tern\n`,
    lines: [...(HARBOR_READ.lines ?? []), courierOld, courierNew],
  };
  const user = userEvent.setup();
  const router = renderApp(harborClient(two), `/atlas?${NOTE}&decision=bbbbbbbbbbbb`);
  await user.click(await screen.findByRole('button', { name: 'Compare' }));
  const panel = await comparison();
  expect(await panel.findByText('Change 2 of 2')).toBeVisible();
  // It is named in the address by its line, in the same history entry.
  await waitFor(() => {
    expect(address(router)).toMatchObject({ decision: 'bbbbbbbbbbbb', compare: 'bbbbbbbbbbbb' });
  });
  // A change of day goes through the atlas, which keeps both.
  await user.click(screen.getByRole('button', { name: /^2026-03-01 / }));
  await waitFor(() => {
    expect(address(router)).toMatchObject({
      as_of: '2026-03-01',
      decision: 'bbbbbbbbbbbb',
      compare: 'bbbbbbbbbbbb',
    });
  });
  expect(panel.getByText('Change 2 of 2')).toBeVisible();
  // Closed and opened again on that day, the sheet starts from the same decision.
  await user.click(panel.getByRole('button', { name: 'Close' }));
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
  expect(address(router)).toMatchObject({ as_of: '2026-03-01', decision: 'bbbbbbbbbbbb' });
  await user.click(screen.getByRole('button', { name: 'Compare' }));
  expect(await (await comparison()).findByText('Change 2 of 2')).toBeVisible();
  await router.navigate(-1);
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)).toMatchObject({ as_of: '2026-03-01', compare: 'bbbbbbbbbbbb' });
  });
  // Back leaves the comparison in one step: naming the pair added no entry.
  await router.navigate(-1);
  await waitFor(() => {
    expect(address(router)['as_of']).toBeUndefined();
  });
  await router.navigate(-1);
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: /^Before and after/ })).toBeNull();
  });
});

it('shows a decision in view that has no change alone, and no other decision in its place', async () => {
  // The courier's decision was never replaced; the note's other decision was.
  renderApp(harborClient(), `/atlas?${NOTE}&decision=${HARBOR_LINES.unstamped}&compare=open`);
  const panel = await comparison();
  const line = within(await panel.findByRole('article', { name: /selected line/i }));
  expect(line.getByText('The Harbor courier is Swift')).toBeVisible();
  expect(
    panel.getByText(
      'Nothing has replaced the selected line, and it names no line that it replaces.',
    ),
  ).toBeVisible();
  expect(screen.queryByRole('article', { name: /^Before/ })).toBeNull();
  // The note's other change is offered, not shown.
  expect(panel.getByRole('button', { name: 'Show the change this note records' })).toBeVisible();
});

it('keeps the decision in view when the day changes before the note could be read', async () => {
  const user = userEvent.setup();
  const answers: Record<string, ReadResult | Error> = { [HARBOR_NOTE]: new Error('offline') };
  const router = renderApp(
    harborClient(HARBOR_READ, answers),
    `/atlas?${NOTE}&decision=${HARBOR_LINES.unstamped}&compare=open`,
  );
  const panel = await comparison();
  const again = await panel.findByRole('button', { name: /try again|retry/i });
  screen.getByRole('slider', { name: 'View the brain as of' }).focus();
  await user.keyboard('{ArrowLeft}');
  await waitFor(() => {
    expect(address(router)['as_of']).toBeDefined();
  });
  expect(address(router)).toMatchObject({
    decision: HARBOR_LINES.unstamped,
    compare: HARBOR_LINES.unstamped,
  });
  Reflect.deleteProperty(answers, HARBOR_NOTE);
  await user.click(
    again.isConnected ? again : panel.getByRole('button', { name: /try again|retry/i }),
  );
  const line = within(await panel.findByRole('article', { name: /selected line/i }));
  expect(line.getByText('The Harbor courier is Swift')).toBeVisible();
  expect(screen.queryByRole('article', { name: /^Before/ })).toBeNull();
});

it('names both cards as lines of the note when the address names the note by its title', async () => {
  renderApp(
    harborClient(),
    '/atlas?vault=team%2Fharbor&folder=decisions&note=Harbor%20refunds&compare=open',
  );
  await side(/^After/);
  await side(/^Before/);
  expect(screen.queryByText(/In another note/)).toBeNull();
});

it('keeps a decision that has no change, and its open source, when the day changes', async () => {
  const user = userEvent.setup();
  const router = renderApp(
    harborClient(),
    `/atlas?${NOTE}&decision=${HARBOR_LINES.unstamped}&compare=open`,
  );
  const panel = await comparison();
  const line = async () => within(await panel.findByRole('article', { name: /selected line/i }));
  // The line is named in the address at once, in the same history entry.
  await waitFor(() => {
    expect(address(router)['compare']).toBe(HARBOR_LINES.unstamped);
  });
  await user.click((await line()).getByRole('button', { name: 'Harbor sync 2026-02-02' }));
  expect(await (await line()).findByText(/Harbor sync 2026-02-02 · message 2/)).toBeVisible();
  // A change of day goes through the atlas, which keeps the decision and what is compared.
  screen.getByRole('slider', { name: 'View the brain as of' }).focus();
  await user.keyboard('{ArrowLeft}');
  await waitFor(() => {
    expect(address(router)['as_of']).toBeDefined();
  });
  expect(address(router)).toMatchObject({
    decision: HARBOR_LINES.unstamped,
    compare: HARBOR_LINES.unstamped,
  });
  expect((await line()).getByText('The Harbor courier is Swift')).toBeVisible();
  expect((await line()).getByText(/Harbor sync 2026-02-02 · message 2/)).toBeVisible();
  expect(screen.queryByRole('article', { name: /^Before/ })).toBeNull();
});

it('gives the heading the focus when the button that showed a change goes with it', async () => {
  const user = userEvent.setup();
  renderApp(harborClient(), `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.unstamped}`);
  const panel = await comparison();
  const show = await panel.findByRole('button', { name: 'Show the change this note records' });
  show.focus();
  await user.keyboard('{Enter}');
  await side(/^After/);
  expect(panel.getByRole('heading', { name: /^Before and after/ })).toHaveFocus();
});

it('keeps what one change showed of the server’s day for the next change', async () => {
  const user = userEvent.setup();
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, '0');
  const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  const tomorrow = `${String(at.getFullYear())}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
  const LIMITS = 'decisions/harbor-limits.md';
  // The earlier line ends tomorrow, as the reader counts. Its first replacement, in another
  // note, is stamped tomorrow: the server's day is ahead. Its second has no stamp.
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
    valid: { from: tomorrow },
    written: tomorrow,
  };
  const local = { ...without(lateLine(), 'written'), valid: { from: tomorrow } };
  const here: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.first
        ? {
            ...line,
            valid: { from: '2026-02-02', to: tomorrow },
            superseded_by: [moved.loc, local.loc],
          }
        : line.loc.line_id === HARBOR_LINES.late
          ? local
          : line,
    ),
  };
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] The Harbor refund limit is 80 euros #stated (by:alice) src:[[Harbor call 2026-02-13]]\n',
    truncated: false,
    lines: [moved],
  };
  renderApp(harborClient(here, { [LIMITS]: there }), `/atlas?${NOTE}&compare=open`);
  const panel = await comparison();
  expect(await panel.findByText('Change 1 of 2')).toBeVisible();
  expect(await (await side(/^Before/)).findByText('No longer in effect now')).toBeVisible();
  await user.click(panel.getByRole('button', { name: 'Next change' }));
  expect(await panel.findByText('Change 2 of 2')).toBeVisible();
  // The same earlier line, on the same day: it has not come back into effect.
  expect((await side(/^Before/)).getByText('No longer in effect now')).toBeVisible();
  expect((await side(/^After/)).getByText('Applies now')).toBeVisible();
});

it('counts the same today for a change whichever change was opened first', async () => {
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, '0');
  const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  const tomorrow = `${String(at.getFullYear())}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
  const LIMITS = 'decisions/harbor-limits.md';
  const moved = {
    ...lateLine(),
    loc: { ...lateLine().loc, note: LIMITS, lines: [3, 3] as [number, number] },
    valid: { from: tomorrow },
    written: tomorrow,
  };
  const local = { ...without(lateLine(), 'written'), valid: { from: tomorrow } };
  const here: ReadResult = {
    ...HARBOR_READ,
    lines: (HARBOR_READ.lines ?? []).map((line) =>
      line.loc.line_id === HARBOR_LINES.first
        ? {
            ...line,
            valid: { from: '2026-02-02', to: tomorrow },
            superseded_by: [moved.loc, local.loc],
          }
        : line.loc.line_id === HARBOR_LINES.late
          ? local
          : line,
    ),
  };
  const there: ReadResult = {
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] The Harbor refund limit is 80 euros #stated (by:alice) src:[[Harbor call 2026-02-13]]\n',
    truncated: false,
    lines: [moved],
  };
  // The local pair, opened by its name and from nothing else: the other change's
  // replacement, in another note, is read too, and gives the same server day.
  const client = harborClient(here, { [LIMITS]: there });
  renderApp(client, `/atlas?${NOTE}&compare=${PAIR}`);
  const panel = await comparison();
  expect(await panel.findByText('Change 2 of 2')).toBeVisible();
  expect(await (await side(/^After/)).findByText('Applies now')).toBeVisible();
  expect((await side(/^Before/)).getByText('No longer in effect now')).toBeVisible();
  expect(client.reads).toContain(LIMITS);
});

it('asks the server which note a pointer names, and takes no title for it', async () => {
  // The note is read in part, and its title is further down than the read goes: the
  // pointer's name is the server's to resolve, and it is this note.
  const late = lateLine();
  const partial: ReadResult = {
    ...HARBOR_READ,
    text: 'An opening line, with no heading yet.\n',
    truncated: true,
    lines: [late],
  };
  renderApp(harborClient(partial), `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`);
  const panel = await comparison();
  expect(
    await panel.findByText(
      /It names a line of this note as the one it replaces, and that line is not among the lines read/,
    ),
  ).toBeVisible();
  expect(panel.queryByText(/which is not this note/)).toBeNull();
});

it('does not take another note for this one because its name is this note’s title', async () => {
  // A root-level note whose file is named as this note is titled: the server says the
  // pointer names that file, so the line it replaces is not a line of this note.
  const late = lateLine();
  const only: ReadResult = { ...HARBOR_READ, lines: [late] };
  const other: ReadResult = {
    loc: { vault: 'team/harbor', note: 'Harbor refunds.md', checksum: `sha256:${'c'.repeat(64)}` },
    text: '# Harbor refunds\n',
    truncated: false,
  };
  renderApp(
    harborClient(only, { 'Harbor refunds': other }),
    `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`,
  );
  const panel = await comparison();
  expect(
    await panel.findByText(/It replaces a line of “Harbor refunds”, which is not this note/),
  ).toBeVisible();
  expect(panel.queryByText(/It names a line of this note/)).toBeNull();
});

it('says so when the server cannot be asked which note a pointer names, and asks again', async () => {
  const user = userEvent.setup();
  const late = lateLine();
  const only: ReadResult = { ...HARBOR_READ, lines: [late] };
  const answers: Record<string, ReadResult | Error> = { 'Harbor refunds': new Error('offline') };
  renderApp(harborClient(only, answers), `/atlas?${NOTE}&compare=open&line=${HARBOR_LINES.late}`);
  const panel = await comparison();
  expect(await panel.findByText(/whether it is this note is not known here/)).toBeVisible();
  expect(panel.queryByText(/which is not this note/)).toBeNull();
  expect(panel.queryByText(/It names a line of this note/)).toBeNull();
  Reflect.deleteProperty(answers, 'Harbor refunds');
  await user.click(panel.getByRole('button', { name: 'Try again' }));
  expect(await panel.findByText(/It names a line of this note/)).toBeVisible();
  // The button went with the answer: the focus is on the heading, not lost.
  expect(panel.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('heading', { name: /^Before and after/ })).toHaveFocus();
});

it('keeps the newer answer for a name when an older lookup of it comes back late', async () => {
  const user = userEvent.setup();
  // The one-line lookup of the sync is slow, and answers with the path it stood for when
  // it was asked. Meanwhile the name is given to another note, and opened.
  const OLD = 'sources/meetings/harbor-sync-2026-02-02.md';
  const NEW = 'sources/meetings/harbor-sync-new.md';
  const renamed: ReadResult = {
    loc: { vault: 'team/harbor', note: NEW, checksum: `sha256:${'a'.repeat(64)}` },
    text: '# Harbor sync 2026-02-02\n\nm1 Bo: the corrected sync says 55 euros.\n',
    truncated: false,
  };
  let release: (answer: ReadResult) => void = () => undefined;
  const slow = new Promise<ReadResult>((resolve) => {
    release = resolve;
  });
  const answers: Record<string, ReadResult | Error> = {};
  const client = harborClient(HARBOR_READ, answers);
  const call = client.call.bind(client);
  let held = true;
  client.call = ((tool: string, args: { note?: string; max_lines?: number }, ...rest: unknown[]) =>
    held && tool === 'read' && args.note === 'Harbor sync 2026-02-02' && args.max_lines === 1
      ? slow
      : (call as (...all: unknown[]) => unknown)(tool, args, ...rest)) as typeof client.call;
  const router = renderApp(client, `/atlas?${NOTE}&compare=open`);
  await user.click((await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' }));
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  held = false;
  answers['Harbor sync 2026-02-02'] = renamed;
  answers[NEW] = renamed;
  const sync = (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' });
  await user.click(sync);
  expect(
    await (await side(/^Before/)).findByText(/the corrected sync says 55 euros/),
  ).toBeVisible();
  await waitFor(() => {
    expect(address(router)['source']).toBe(NEW);
  });
  // The old lookup answers now, with the old path.
  release({
    loc: { vault: 'team/harbor', note: OLD, checksum: `sha256:${'b'.repeat(64)}`, lines: [1, 1] },
    text: '---\n',
    truncated: true,
  });
  await new Promise((done) => setTimeout(done, 20));
  expect(sync).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText(/the corrected sync says 55 euros/)).toBeVisible();
});

it('gives the focus to the citation that Back reopened, when the other quote went with it', async () => {
  const user = userEvent.setup();
  const router = renderApp(harborClient(), `/atlas?${NOTE}&compare=open`);
  const call = (await side(/^After/)).getByRole('button', { name: 'Harbor call 2026-02-13' });
  const sync = (await side(/^Before/)).getByRole('button', { name: 'Harbor sync 2026-02-02' });
  await user.click(call);
  await waitFor(() => {
    expect(address(router)['source']).toBe(CALL);
  });
  await user.click(sync);
  const inside = await (
    await side(/^Before/)
  ).findByRole('link', {
    name: 'Open the full source in the Inspector',
  });
  await waitFor(() => {
    expect(address(router)['source']).toBe('sources/meetings/harbor-sync-2026-02-02.md');
  });
  inside.focus();
  // Back: the sync's quote goes, with the focused link, and the call's is open again.
  await router.navigate(-1);
  await waitFor(() => {
    expect(call).toHaveAttribute('aria-expanded', 'true');
  });
  await waitFor(() => {
    expect(call).toHaveFocus();
  });
});
