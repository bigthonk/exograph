// #417. What did we believe then, and when did we learn otherwise? The late correction
// of eval/time_axes, in the whole app: a limit of 50 euros from 2 February 2026, raised
// to 80 from the 16th on a call on the 13th, and written down only on 10 March. The
// atlas at 20 February shows 80, by the line's dates. The comparison has to show the
// pair, who wrote each side and on what evidence, and that 80 had not been written then.

import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';

import type { ReadResult } from '../api/generated';
import { quietCanvas, renderApp } from '../atlas/test-helpers';
import { HARBOR_LINES, HARBOR_NOTE, HARBOR_READ } from './harbor';
import { SHIPPING_NOTE, harborClient, without } from './test-helpers';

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
  expect(before.getByText('2026-02-02, the day it took effect')).toBeVisible();
  expect(after.getByText(/^from 2026-02-16, with no end/)).toBeVisible();
  expect(after.getByText('2026-03-10, 22 days after it took effect')).toBeVisible();
  expect(after.getByText('Backdated')).toBeVisible();
  expect(after.getByText('2026-02-13')).toBeVisible();

  // On the day shown: 80 applies by its dates, and had not been written.
  expect(after.getByText('Applies on 2026-02-20')).toBeVisible();
  expect(after.getByText('Not yet written on 2026-02-20')).toBeVisible();
  expect(before.getByText('No longer in effect on 2026-02-20')).toBeVisible();
  expect(before.getByText('Written by 2026-02-20')).toBeVisible();
  const panel = await comparison();
  expect(
    panel.getByText(
      'The replacement took effect on 2026-02-16 and was written down on 2026-03-10, 22 days later.',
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
  await user.click(
    days.getByRole('button', { name: '2026-03-10 when the replacement was written down' }),
  );
  await waitFor(() => {
    expect(address(router)).toMatchObject({ compare: PAIR, as_of: '2026-03-10' });
  });
  const after = await side(/^After/);
  expect(await after.findByText('Written by 2026-03-10')).toBeVisible();
  expect(screen.queryByText(/not what had been written by then/)).toBeNull();
  expect(await screen.findByTestId('atlas-as-of')).toHaveTextContent('2026-03-10');
  // The day before the change took effect: the earlier line applies, and was written.
  await user.click(
    days.getByRole('button', { name: '2026-02-02 when the earlier line took effect' }),
  );
  const before = await side(/^Before/);
  expect(await before.findByText('Applies on 2026-02-02')).toBeVisible();
  expect((await side(/^After/)).getByText('Not yet in effect on 2026-02-02')).toBeVisible();
  // At Now the pair says which side applies, and still when each was written down.
  await user.click(screen.getByRole('button', { name: 'Now' }));
  expect(await (await side(/^After/)).findByText('Applies now')).toBeVisible();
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
  expect(courier.getByText('Unknown: the line has no stamp')).toBeVisible();
  expect(courier.getByText('No stamp: unknown whether written by 2026-02-20')).toBeVisible();
  expect(courier.getByText('Applies on 2026-02-20')).toBeVisible();
  expect(
    panel.getByText(
      'Nothing has replaced the selected line, and it replaces no line of this note.',
    ),
  ).toBeVisible();

  // The supplier's line has a stamp and nothing else: its stamp is not made its date.
  await router.navigate(
    `/atlas?${NOTE}&line=${HARBOR_LINES.undated}&compare=open&as_of=2026-02-20`,
  );
  const supplier = within(await panel.findByRole('article', { name: 'The selected line' }));
  expect(
    await supplier.findByText('Unknown: the line has no effective date and no date it was said'),
  ).toBeVisible();
  expect(supplier.getByText('Unknown: no date on the line')).toBeVisible();
  expect(supplier.getByText('No effective date: cannot be placed on 2026-02-20')).toBeVisible();
  expect(supplier.getByText('2026-02-05')).toBeVisible();

  // From a line with no change, the note's one change is a step away.
  await user.click(panel.getByRole('button', { name: 'Show the change this note records' }));
  expect((await side(/^After/)).getByText('80', { selector: 'mark' })).toBeVisible();
  expect(address(router)).toMatchObject({ compare: PAIR, line: HARBOR_LINES.undated });
});

it('says what is unknown about a replacement with no stamp or no dates', async () => {
  // With no effective date and no date it was said, the server gives the line no range.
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
      'The replacement took effect on 2026-02-16. It has no stamp, so when it was written down is unknown.',
    ),
  ).toBeVisible();
  let after = await side(/^After/);
  expect(after.getByText('Unknown: the line has no stamp')).toBeVisible();
  expect(after.getByText('No stamp: unknown whether written by 2026-02-20')).toBeVisible();
  expect(screen.queryByText('Backdated')).toBeNull();
  expect(screen.queryByText(/not what had been written by then/)).toBeNull();
  // No button offers a day nobody recorded.
  expect(screen.queryByRole('button', { name: /was written down/ })).toBeNull();
  first.dispose();
  document.body.replaceChildren();

  renderApp(
    harborClient(replacement('valid', 'date')),
    `/atlas?${NOTE}&compare=${PAIR}&as_of=2026-02-20`,
  );
  panel = await comparison();
  expect(
    await panel.findByText(
      'The replacement was written down on 2026-03-10. It has no effective date, so nothing says from when it applies.',
    ),
  ).toBeVisible();
  after = await side(/^After/);
  expect(
    after.getByText('Unknown: the line has no effective date and no date it was said'),
  ).toBeVisible();
  expect(after.getByText('No effective date: cannot be placed on 2026-02-20')).toBeVisible();
  expect(screen.queryByText('Backdated')).toBeNull();
  expect(screen.queryByRole('button', { name: /the replacement took effect/ })).toBeNull();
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
    `/atlas?${NOTE}&compare=${PAIR}&source=${encodeURIComponent(CALL)}`,
  );
  await side(/^After/);
  // The next note of the folder, from the atlas's toolbar.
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

it('reads a replacement that is in another note of the vault', async () => {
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
    loc: { vault: 'team/harbor', note: LIMITS, checksum: moved.loc.checksum, lines: [3, 3] },
    text: '- [supersedes] @effective:2026-02-16 The Harbor refund limit is 80 euros #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n',
    truncated: false,
    lines: [moved],
  };
  const client = harborClient(here, { [LIMITS]: there });
  renderApp(client, `/atlas?${NOTE}&compare=open&as_of=2026-02-20`);
  const after = await side(/^After/);
  expect(await after.findByText('80', { selector: 'mark' })).toBeVisible();
  expect(after.getByText('Backdated')).toBeVisible();
  expect(after.getByText('Not yet written on 2026-02-20')).toBeVisible();
  expect(client.reads).toContain(LIMITS);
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
  expect(screen.queryByText(/The replacement took effect/)).toBeNull();
  expect(screen.queryByText('Backdated')).toBeNull();
});
