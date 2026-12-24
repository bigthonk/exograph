// The text of a note in the Inspector (design spec 8.3): what a source holds, a note with
// no observation lines, and the line a search hit leads to.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { ReadResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { CHECKSUM, LINES, NOTE, NOTE_READ, VAULT, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import { setViewportWidth } from './viewport';
import { wholeLines } from './useNote';

const SOURCE = 'sources/mynotes/garden.md';
const GARDEN = [
  '# Garden',
  '',
  'We agreed to plant the tomatoes in the south bed because the north bed floods.',
  '',
  '- [ ] Order seeds',
  '- depends_on [[Weather]]',
  '| bed | crop |',
  '',
].join('\n');
const MATCH = 'We agreed to plant the tomatoes in the south bed because the north bed floods.';

function textRead(text: string, note = SOURCE, checksum = CHECKSUM): ReadResult {
  return { loc: { vault: VAULT, note, checksum }, text, truncated: false };
}

function open(
  answer: (args: Record<string, unknown>) => unknown,
  { note = SOURCE, at, asOf }: { note?: string; at?: string; asOf?: string } = {},
) {
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') return answer(args);
    if (tool === 'links') return { more: false, edges: [] };
    throw new Error(`unexpected ${tool}`);
  });
  const session = { ...SESSION, vaults: { read: [VAULT], write: [VAULT] } };
  const params = new URLSearchParams({ vault: VAULT, note });
  if (at) params.set('at', at);
  if (asOf) params.set('as_of', asOf);
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [`/inspect?${params.toString()}`],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={Object.assign(client, { session: () => Promise.resolve(session) })}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return { client, router };
}

const text = () => screen.findByRole('region', { name: 'Text of the note' });
const marks = () => [...document.querySelectorAll('mark')].map((m) => m.textContent);

describe('the text of a note', () => {
  const scrolled = vi.fn();
  beforeEach(() => {
    setViewportWidth(1280);
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element, how) {
      // The frame brings its own link into view too.
      if (this.tagName === 'MARK') scrolled(this.textContent, how);
    });
  });
  afterEach(() => {
    scrolled.mockReset();
    vi.restoreAllMocks();
  });

  it('shows a source whole, with the line a search hit is on marked and in view', async () => {
    open(() => textRead(GARDEN), { at: '3.ab12cd34' });
    const region = await text();
    for (const line of GARDEN.split('\n').filter(Boolean)) expect(region).toHaveTextContent(line);
    expect(within(region).getByText('7')).toBeVisible();
    expect(within(region).queryByText('8')).toBeNull();
    expect(region).toHaveTextContent('The match is on line 3.');
    expect(marks()).toEqual([`3 ${MATCH}`]);
    expect(scrolled.mock.calls).toEqual([[`3 ${MATCH}`, { block: 'center' }]]);
    expect(screen.queryByText('No lines here')).toBeNull();
    expect(screen.getByText('7 lines of text')).toBeVisible();
    // Nothing in a source is a relation or an observation, whatever it looks like.
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(screen.queryByText(/relation/)).toBeNull();
    const resume = screen.getByRole('button', { name: 'Resume' });
    expect(resume).toHaveAttribute('aria-disabled', 'true');
    expect(resume).toHaveAccessibleDescription(
      'This note has no observations to make a handoff from.',
    );
  });

  it('shows a source opened by its name alone, with nothing marked', async () => {
    open(() => textRead(GARDEN));
    expect(await text()).toHaveTextContent(MATCH);
    expect(marks()).toEqual([]);
    expect(scrolled).not.toHaveBeenCalled();
  });

  it('shows a note outside sources/ that holds only paragraphs', async () => {
    open(() => ({ ...textRead('Just a thought.\n', 'inbox.md'), lines: [] }), {
      note: 'inbox.md',
    });
    expect(await text()).toHaveTextContent('Just a thought.');
    expect(screen.getByText('1 line of text')).toBeVisible();
    expect(screen.getByText(/^This note has no observation lines/)).toBeVisible();
  });

  it('keeps the text, below the lines, when the first observation is written', async () => {
    let changed = false;
    const line = LINES[0];
    if (!line) throw new Error('the fixture has lines');
    open(
      () => ({
        ...textRead(
          `Just a thought.\n${changed ? '- [decision] The refund window is 30 days\n' : ''}`,
          'inbox.md',
          `sha256:${(changed ? 'e' : 'a').repeat(64)}`,
        ),
        lines: changed ? [{ ...line, loc: { ...line.loc, note: 'inbox.md', lines: [2, 2] } }] : [],
      }),
      { note: 'inbox.md' },
    );
    await text();
    changed = true;
    act(() => {
      publishMemoryChange('write');
    });
    expect(await screen.findByRole('listbox')).toHaveTextContent('30 days');
    expect(await text()).toHaveTextContent('Just a thought.');
  });

  it('leaves the text of a note with observations out otherwise', async () => {
    open(() => NOTE_READ, { note: NOTE });
    expect(await screen.findByRole('listbox')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Text of the note' })).toBeNull();
  });

  it('marks no line of another version of the note, and says so', async () => {
    open(() => textRead(`A new first line\n${GARDEN}`, SOURCE, `sha256:${'e'.repeat(64)}`), {
      at: '3.ab12cd34',
    });
    expect(await text()).toHaveTextContent(/has changed since the search/);
    expect(marks()).toEqual([]);
    expect(scrolled).not.toHaveBeenCalled();
  });

  it('takes the mark away when the note changes under the page, and keeps the text', async () => {
    let changed = false;
    open(
      () =>
        changed
          ? textRead(`A new first line\n${GARDEN}`, SOURCE, `sha256:${'e'.repeat(64)}`)
          : textRead(GARDEN),
      { at: '3.ab12cd34' },
    );
    await text();
    expect(marks()).toHaveLength(1);
    changed = true;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(async () => expect(await text()).toHaveTextContent('A new first line'));
    expect(marks()).toEqual([]);
    expect(scrolled).toHaveBeenCalledTimes(1);
  });

  it('brings the match into view once it is read, in a note of several spans', async () => {
    let more: () => void = () => undefined;
    const second = new Promise<void>((resolve) => {
      more = resolve;
    });
    const span = (lines: [number, number], words: string, next?: [number, number]) => ({
      loc: { vault: VAULT, note: SOURCE, checksum: CHECKSUM, lines },
      text: words,
      truncated: next !== undefined,
      ...(next ? { next } : {}),
    });
    open(
      ({ lines }) =>
        lines ? second.then(() => span([3, 4], 'c\nd\n')) : span([1, 2], 'a\nb\n', [3, 4]),
      { at: '4.ab12cd34' },
    );
    expect(await text()).toHaveTextContent('The match is on line 4, which is still being read.');
    expect(screen.queryByText(/lines of text/)).toBeNull();
    more();
    await waitFor(() => expect(marks()).toEqual(['4 d']));
    expect(scrolled.mock.calls).toEqual([['4 d', { block: 'center' }]]);
    expect(screen.getByText('4 lines of text')).toBeVisible();
  });

  it('goes to another match in the same note', async () => {
    const { router } = open(() => textRead(GARDEN), { at: '3.ab12cd34' });
    await text();
    await act(() =>
      router.navigate(`/inspect?vault=${encodeURIComponent(VAULT)}&note=${SOURCE}&at=5.ab12cd34`),
    );
    await waitFor(() => expect(marks()).toEqual(['5 - [ ] Order seeds']));
    expect(scrolled).toHaveBeenCalledTimes(2);
  });

  it('says that the text does not follow a past day', async () => {
    open(() => textRead(GARDEN), { asOf: '2026-01-01' });
    expect(await text()).toHaveTextContent('This is the text as it is now');
    expect(screen.queryByText(/No line of this note is valid/)).toBeNull();
  });

  it('says that an empty file is empty', async () => {
    open(() => textRead(''));
    expect(await screen.findByText('This note is empty.')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Text of the note' })).toBeNull();
  });

  it('keeps the way out of a note that cannot be read', async () => {
    const user = userEvent.setup();
    let fails = true;
    open(() => (fails ? new ApiError(500, 'internal', 'Broken') : textRead(GARDEN)));
    expect(await screen.findByRole('alert')).toHaveTextContent('Broken');
    fails = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await text()).toHaveTextContent(MATCH);
  });

  it('reads on from where the size limit cut a source short', async () => {
    const asked: unknown[] = [];
    open(
      ({ lines }) => {
        asked.push(lines);
        return lines
          ? {
              loc: { vault: VAULT, note: SOURCE, checksum: CHECKSUM, lines: [3, 4] },
              text: 'third\nfourth\n',
              truncated: false,
            }
          : { ...textRead('first\nsecond\nthi'), cut: true };
      },
      { at: '4.ab12cd34' },
    );
    await waitFor(() => expect(marks()).toEqual(['4 fourth']));
    expect(asked[1]).toEqual([3, 2 ** 31 - 1]);
    const region = await text();
    expect(region).toHaveTextContent('third');
    expect(region).not.toHaveTextContent('size limit');
    expect(screen.getByText('4 lines of text')).toBeVisible();
  });

  it('reads the rest of a shortened source when asked, after Stop', async () => {
    const user = userEvent.setup();
    let reads = 0;
    open(
      ({ lines }) => {
        reads += 1;
        if (!lines) return { ...textRead('first\nsecond\nthi'), cut: true };
        if (reads === 2) return new Promise(() => undefined);
        return {
          loc: { vault: VAULT, note: SOURCE, checksum: CHECKSUM, lines: [3, 3] },
          text: 'third\n',
          truncated: false,
        };
      },
      { at: '3.ab12cd34' },
    );
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(await text()).toHaveTextContent('line 3, which is not shown here');
    await user.click(screen.getByRole('button', { name: 'Load the rest' }));
    await waitFor(() => expect(marks()).toEqual(['3 third']));
  });

  it('does not say that a note has no observations before it is read to its end', async () => {
    const user = userEvent.setup();
    open(
      ({ lines }) =>
        lines
          ? new Promise(() => undefined)
          : {
              loc: { vault: VAULT, note: 'inbox.md', checksum: CHECKSUM, lines: [1, 1] },
              text: 'Just a thought.\n',
              truncated: true,
              next: [2, 9],
              lines: [],
            },
      { note: 'inbox.md' },
    );
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(await text()).toBeVisible();
    expect(screen.queryByText(/has no observation lines/)).toBeNull();
  });

  it('does not call a note empty before it is read to its end', async () => {
    open(({ lines }) =>
      lines
        ? new Promise(() => undefined)
        : {
            loc: { vault: VAULT, note: SOURCE, checksum: CHECKSUM, lines: [1, 2] },
            text: '\n\n',
            truncated: true,
            next: [3, 9],
          },
    );
    expect(await screen.findByText('Loading more of the note')).toBeInTheDocument();
    expect(screen.queryByText('This note is empty.')).toBeNull();
  });

  it('opens a paragraph taller than the window at its start', async () => {
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(5000);
    open(() => textRead(GARDEN), { at: '3.ab12cd34' });
    await text();
    expect(scrolled.mock.calls).toEqual([[`3 ${MATCH}`, { block: 'start' }]]);
  });

  it('says when one line alone is over the size limit', async () => {
    open(() => ({ ...textRead('one endless li'), cut: true }));
    expect(await text()).toHaveTextContent('Part of the text is over the server’s size limit');
    expect(await text()).toHaveTextContent('one endless li');
  });
});

describe('what a shortened read holds whole', () => {
  const loc = { vault: VAULT, note: SOURCE, checksum: CHECKSUM };

  it('goes on inside the span asked for, then after it', () => {
    const read: ReadResult = {
      loc: { ...loc, lines: [1, 400] },
      text: 'a\nb\nc',
      truncated: true,
      next: [401, 900],
      cut: true,
    };
    expect(wholeLines(read)).toEqual({
      loc: { ...loc, lines: [1, 2] },
      text: 'a\nb\n',
      truncated: true,
      next: [3, 900],
    });
  });

  it('goes past one line over the limit, and keeps the mark of what is missing', () => {
    const read: ReadResult = {
      loc: { ...loc, lines: [5, 9] },
      text: 'endless',
      truncated: false,
      cut: true,
    };
    expect(wholeLines(read)).toEqual({
      loc: { ...loc, lines: [5, 5] },
      text: 'endless',
      truncated: true,
      next: [6, 9],
      cut: true,
    });
  });

  it('leaves whole answers, and those with observations, as they are', () => {
    const whole = textRead(GARDEN);
    expect(wholeLines(whole)).toBe(whole);
    const lines: ReadResult = { ...NOTE_READ, cut: true };
    expect(wholeLines(lines)).toBe(lines);
    const last: ReadResult = {
      loc: { ...loc, lines: [9, 9] },
      text: 'x',
      truncated: false,
      cut: true,
    };
    expect(wholeLines(last)).toBe(last);
  });
});
