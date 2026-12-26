// The panel over the real store and mount (example/Mount.tsx), with the answers the
// portable server gave before and after a first write (testing.ts).

import { StrictMode, type ComponentProps } from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import type { Session } from '../../api/generated';
import { publishLiveEvent } from '../../live/bus';
import { publishMemoryChange, subscribeMemoryReadings } from '../../live/changes';
import { NO_FILTERS } from '../model';
import { quietCanvas } from '../test-helpers';
import { Mount } from './example/Mount';
import { EMPTY, FAILURES, LocalMemory, NOTE, POPULATED, SESSION, WRITTEN } from './testing';
import { LATE_MS } from './useFirstWrite';

beforeEach(quietCanvas);
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function open(props: Partial<ComponentProps<typeof Mount>> = {}, memory = new LocalMemory()) {
  const page = (more: Partial<ComponentProps<typeof Mount>> = {}) => (
    <StrictMode>
      <MemoryRouter>
        <Routes>
          <Route
            path="/"
            element={<Mount source={memory} session={SESSION} {...props} {...more} />}
          />
          <Route path="*" element={<p>Another page</p>} />
        </Routes>
      </MemoryRouter>
    </StrictMode>
  );
  const { rerender } = render(page());
  return {
    memory,
    again: (more: Partial<ComponentProps<typeof Mount>>) => {
      rerender(page(more));
    },
  };
}

const panel = () => document.querySelector<HTMLElement>('[data-onboarding]');
const kind = () => panel()?.dataset['onboarding'];
const title = (name: string) => screen.findByRole('heading', { name }, { timeout: 3000 });
const button = (name: string) => screen.getByRole('button', { name });
/** The one live region that outlives the panel. */
const said = () => document.querySelector('p[role="status"].sr-only')?.textContent;
const EMPTY_TITLE = 'No notes on the map yet';
const write = (vault: string, note = NOTE) => ({
  ...WRITTEN,
  write: { vault, note, line_ids: ['58944434dae2'] },
});

// Readings are at least a second apart. That gap can use up waitFor's entire
// timeout, so wait for the scheduled reading before checking the map.
function readAfter(change: () => void) {
  return new Promise<void>((resolve) => {
    const stop = subscribeMemoryReadings(() => {
      stop();
      resolve();
    });
    onTestFinished(stop); // Even if no reading comes.
    act(change);
  });
}

describe('an empty map', () => {
  it('gives a prompt that names Exograph, and copies exactly what it shows', async () => {
    const user = userEvent.setup();
    open();
    await title(EMPTY_TITLE);
    const prompt = screen.getByRole<HTMLTextAreaElement>('textbox', {
      name: 'Prompt for your assistant',
    });
    expect(prompt.value).toMatch(/in Exograph\./);
    await user.click(button('Copy prompt'));
    expect(await screen.findByText('Copied. Paste it into your assistant.')).toBeVisible();
    expect(await navigator.clipboard.readText()).toBe(prompt.value);
  });

  it('has the button and what it says before the prompt, and numbers the steps', async () => {
    const user = userEvent.setup();
    open();
    await title(EMPTY_TITLE);
    const prompt = screen.getByRole('textbox');
    await user.click(button('Copy prompt'));
    const copied = await screen.findByText('Copied. Paste it into your assistant.');
    for (const before of [button('Copy prompt'), copied]) {
      expect(before.compareDocumentPosition(prompt)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    }
    const steps = screen.getAllByRole('heading', { level: 3 }).map((step) => step.textContent);
    expect(steps).toEqual([
      '1 of 3. Ask your assistant to save one',
      '2 of 3. See it land here',
      '3 of 3. Find it again',
    ]);
  });

  it.each(['refused', 'missing'])(
    'selects the prompt when the clipboard is %s',
    async (clipboard) => {
      const user = userEvent.setup();
      open();
      await title(EMPTY_TITLE);
      vi.stubGlobal('navigator', {
        ...(clipboard === 'refused'
          ? { clipboard: { writeText: () => Promise.reject(new Error('no')) } }
          : {}),
      });
      await user.click(button('Copy prompt'));
      expect(await screen.findByText(/did not allow copying/)).toBeVisible();
      const prompt = screen.getByRole<HTMLTextAreaElement>('textbox');
      expect(prompt).toHaveFocus();
      expect(prompt.selectionEnd - prompt.selectionStart).toBe(prompt.value.length);
    },
  );

  it('says where the note will be, on the map and on disk, and draws no note there', async () => {
    open();
    await title(EMPTY_TITLE);
    const at = panel();
    expect(at).toHaveTextContent('Nothing is there yet. Your note will be a disc in person/alice');
    expect(at).toHaveTextContent('on the computer that runs Exograph');
    expect(at).toHaveTextContent('vaults/person/alice/');
    const place = screen.getByTestId('first-place');
    expect(place.querySelectorAll('polygon')).toHaveLength(6);
    expect(place.querySelectorAll('polygon.stroke-map-ink')).toHaveLength(1);
    const rings = place.querySelectorAll('circle');
    expect(rings).toHaveLength(1);
    expect(rings[0]).toHaveClass('fill-none');
    expect(rings[0]).not.toHaveClass('motion-safe:animate-pulse');
    expect(screen.getByRole('list', { name: 'Notes on the map' })).toBeEmptyDOMElement();
  });

  it('does not call a server’s disk this computer', async () => {
    open({ session: { ...SESSION, mode: 'hosted' } });
    await title(EMPTY_TITLE);
    expect(panel()).toHaveTextContent('on the server you’re signed in to, not on this computer');
    expect(panel()).not.toHaveTextContent('~/exograph');
    expect(screen.queryByRole('link', { name: 'Open Setup' })).toBeNull();
  });

  it('offers a sample on a page of its own, which asks for and saves nothing', async () => {
    const { memory } = open();
    await title(EMPTY_TITLE);
    const asked = memory.asked;
    const link = screen.getByRole('link', { name: 'See a sample decision' });
    expect(link).toHaveAttribute('href', '/atlas/fixture/map');
    await userEvent.click(link);
    expect(screen.getByText('Another page')).toBeVisible();
    expect(memory.asked).toBe(asked);
  });

  it('gives a reader no steps to a write that would be refused', async () => {
    const readOnly = { ...SESSION, vaults: { ...SESSION.vaults, write: [] } };
    open({ session: readOnly, onAdd: vi.fn() });
    await title(EMPTY_TITLE);
    expect(panel()).toHaveTextContent('You can read here but not write.');
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Write one yourself' })).toBeNull();
  });

  it('offers quick capture to a person only', async () => {
    const onAdd = vi.fn();
    const { again } = open({ onAdd });
    await title(EMPTY_TITLE);
    await userEvent.click(button('Write one yourself'));
    expect(onAdd).toHaveBeenCalledOnce();
    const agent: Session = {
      ...SESSION,
      caller: { ...SESSION.caller, actor: 'agent:codex', chain: ['person:alice', 'agent:codex'] },
    };
    again({ session: agent });
    expect(screen.queryByRole('button', { name: 'Write one yourself' })).toBeNull();
  });

  it('puts the steps away and back, with the focus on the same button', async () => {
    const user = userEvent.setup();
    open();
    await title(EMPTY_TITLE);
    button('Hide the steps').focus();
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('textbox')).toBeNull();
    const show = button('Show how to save the first one');
    expect(show).toHaveFocus();
    expect(show).toHaveAttribute('aria-expanded', 'false');
    await user.keyboard('{Enter}');
    expect(screen.getByRole('textbox')).toBeVisible();
  });

  it('says so when a check finds nothing new, and when live updates stopped', async () => {
    const { again } = open();
    await title(EMPTY_TITLE);
    expect(panel()).toHaveTextContent('looks again when a note is saved');
    await userEvent.click(button('Check again'));
    expect(await screen.findByText('Checked. Nothing new yet.')).toBeVisible();
    expect(button('Check again')).toHaveFocus();
    again({ stream: 'lost' });
    expect(panel()).toHaveTextContent('Live updates have stopped');
  });

  it('takes the focus from nobody', async () => {
    open();
    await title(EMPTY_TITLE);
    expect(document.body).toHaveFocus();
  });
});

describe('what is not an empty map', () => {
  it.each([
    ['offline', 'disconnected', 'Not connected to Exograph'],
    ['denied', 'denied', 'You can’t see this map'],
    ['busy', 'failed', 'The map could not be read'],
    ['starting', 'loading', 'The index is not ready yet'],
  ] as const)('%s offers neither steps nor a sample', async (failure, expected, name) => {
    const memory = new LocalMemory();
    memory.failure = FAILURES[failure];
    open({}, memory);
    await title(name);
    expect(kind()).toBe(expected);
    expect(panel()).not.toHaveTextContent(EMPTY_TITLE);
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('keeps the focus on Try again, then goes on to the map it found', async () => {
    const user = userEvent.setup();
    const { memory } = open();
    await title(EMPTY_TITLE);
    memory.failure = FAILURES.offline;
    button('Check again').focus();
    await user.keyboard('{Enter}');
    await title('Not connected to Exograph');
    // The button that had the focus went with its panel.
    expect(screen.getByRole('region', { name: 'Not connected to Exograph' })).toHaveFocus();
    await user.tab();
    expect(button('Try again')).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(kind()).toBe('disconnected');
    expect(button('Try again')).toHaveFocus();
    memory.failure = null;
    await user.keyboard('{Enter}');
    await title(EMPTY_TITLE);
    expect(screen.getByRole('region', { name: EMPTY_TITLE })).toHaveFocus();
  });

  it('says that the index is still not ready, not that there is nothing new', async () => {
    const memory = new LocalMemory();
    memory.failure = FAILURES.starting;
    open({}, memory);
    await title('The index is not ready yet');
    await userEvent.click(button('Check again'));
    expect(await screen.findByText('Checked. Not ready yet.')).toBeVisible();
  });

  it('gives no number and no vault name to someone who can read none', async () => {
    open({ session: { ...SESSION, vaults: { read: [], write: [] } } });
    await title('You can’t see this map');
    expect(panel()).toHaveTextContent('This does not say whether there are notes.');
    expect(panel()?.textContent).not.toMatch(/\d|person\/|agent\//);
  });

  it('leads out of filters that hide every note, without counting them', async () => {
    const memory = new LocalMemory();
    memory.save();
    open({ startFilters: { ...NO_FILTERS, drifted: true } }, memory);
    await title('No notes match these filters');
    expect(kind()).toBe('filtered');
    expect(panel()?.textContent).not.toMatch(/\d/);
    button('Clear filters').focus();
    await userEvent.keyboard('{Enter}');
    expect(panel()).toBeNull();
    expect(screen.getByRole('heading', { name: 'Map' })).toHaveFocus();
  });

  it('leads out of a past date, and takes the notes found there for no first memory', async () => {
    const memory = new LocalMemory();
    memory.save();
    const onFirstMemory = vi.fn();
    open({ startAt: '2026-01-01', onFirstMemory }, memory);
    await title('No notes on the map at this date');
    await userEvent.click(button('Back to now'));
    await waitFor(() => {
      expect(panel()).toBeNull();
    });
    expect(onFirstMemory).not.toHaveBeenCalled();
    expect(said()).toBe('');
  });
});

describe('the first write', () => {
  it('goes from empty to saved to the map, and leaves nothing over it', async () => {
    const onFirstMemory = vi.fn();
    const { memory } = open({ onFirstMemory });
    await title(EMPTY_TITLE);
    button('Copy prompt').focus();
    act(() => {
      memory.save(600);
    });
    // Saved, and not on the map: the ring waits, and still no note is drawn.
    await title('Saved in person/alice');
    expect(panel()).toHaveTextContent(NOTE);
    expect(said()).toBe('Saved in person/alice. Waiting for the map.');
    expect(screen.getByRole('region', { name: 'Saved in person/alice' })).toHaveFocus();
    expect(screen.getByTestId('first-place').querySelector('circle')).toHaveClass(
      'fill-none',
      'motion-safe:animate-pulse',
    );
    expect(screen.getByRole('list', { name: 'Notes on the map' })).toBeEmptyDOMElement();
    expect(onFirstMemory).not.toHaveBeenCalled();

    const note = await screen.findByText('Fernhill picnic, in person/alice', {}, { timeout: 5000 });
    expect(note).toHaveAttribute('aria-current', 'true');
    expect(panel()).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Map' })).toHaveFocus();
    expect(said()).toBe(`The first note is on the map: ${NOTE}, in person/alice.`);
    expect(onFirstMemory).toHaveBeenCalledExactlyOnceWith({
      vault: 'person/alice',
      note: NOTE,
      line: '58944434dae2',
    });
  });

  it('finds the note without a live event, by its vault', async () => {
    const onFirstMemory = vi.fn();
    const { memory } = open({ onFirstMemory });
    await title(EMPTY_TITLE);
    const before = document.activeElement;
    vi.spyOn(memory, 'graph').mockImplementation(
      Object.assign(new LocalMemory(), { indexed: 0 }).graph,
    );
    await readAfter(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(panel()).toBeNull();
    });
    expect(onFirstMemory).toHaveBeenCalledExactlyOnceWith({ vault: 'person/alice' });
    // The person was elsewhere on the page, and stays there.
    expect(document.activeElement).toBe(before);
  });

  // The page can read the map between the write and its event: on Check again, or when the
  // person comes back to the window.
  describe('on the map before its live event came', () => {
    const FOUND = 'The first note is on the map, in person/alice.';
    const NAMED = `The first note is on the map: ${NOTE}, in person/alice.`;
    const note = () => screen.findByText('Fernhill picnic, in person/alice');

    /** The map has the note, and the stream has said nothing. */
    async function ahead(listing?: 'cut' | 'not there') {
      const onFirstMemory = vi.fn();
      const { memory } = open({ onFirstMemory });
      await title(EMPTY_TITLE);
      const answers = memory.graph;
      if (listing)
        vi.spyOn(memory, 'graph').mockImplementation(async (query, ...rest) => {
          const answer = await answers(query, ...rest);
          if (query.vault === undefined) return answer;
          return listing === 'cut' ? { ...answer, cut: true } : EMPTY;
        });
      memory.indexed = 0;
      await userEvent.click(button('Check again'));
      await waitFor(() => {
        expect(panel()).toBeNull();
      });
      expect(said()).toBe(FOUND);
      expect(onFirstMemory).toHaveBeenCalledExactlyOnceWith({ vault: 'person/alice' });
      return { memory, answers, onFirstMemory };
    }

    it('is named and pointed out once the event is there, and only then', async () => {
      const { onFirstMemory } = await ahead();
      expect(await note()).not.toHaveAttribute('aria-current');
      act(() => {
        publishLiveEvent(WRITTEN);
      });
      expect(said()).toBe(NAMED);
      expect(await note()).toHaveAttribute('aria-current', 'true');
      const whole = { vault: 'person/alice', note: NOTE, line: '58944434dae2' };
      expect(onFirstMemory.mock.calls).toEqual([[{ vault: 'person/alice' }], [whole]]);
      act(() => {
        publishLiveEvent(write('person/alice', 'projects/other.md'));
      });
      expect(onFirstMemory).toHaveBeenCalledTimes(2);
    });

    it('is not taken for the note of another write', async () => {
      const { onFirstMemory } = await ahead();
      await note();
      act(() => {
        publishLiveEvent(write('person/alice', 'projects/other.md'));
      });
      expect(said()).toBe(FOUND);
      expect(onFirstMemory).toHaveBeenCalledOnce();
    });

    it.each([
      ['in another vault', 'org', NOTE, undefined],
      ['in the same vault', 'person/alice', 'projects/other.md', undefined],
      ['once its listing was cut', 'person/alice', 'projects/other.md', 'cut'],
      ['in another vault before it was listed', 'org', NOTE, 'not there'],
    ] as const)(
      'is not taken for another that came in its place: %s',
      async (_, vault, path, listing) => {
        const { memory, answers, onFirstMemory } = await ahead(listing);
        if (listing !== 'not there') await note();
        vi.spyOn(memory, 'graph').mockImplementation(async (...asked) => {
          const swap: Record<string, string> = { [vault]: 'person/alice', [NOTE]: path };
          if (vault === 'org') swap['person/alice'] = 'org';
          const answer = JSON.stringify(await answers(...asked));
          return JSON.parse(
            answer.replace(/"([^"]+)"/g, (all, word: string) =>
              swap[word] ? `"${swap[word]}"` : all,
            ),
          ) as Awaited<ReturnType<typeof answers>>;
        });
        const asked = memory.asked;
        await readAfter(() => {
          publishMemoryChange('look');
        });
        await waitFor(() => {
          expect(memory.asked).toBeGreaterThan(asked + 1);
        });
        await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
        act(() => {
          publishLiveEvent(write(vault, path));
        });
        expect(said()).not.toMatch(/on the map: /);
        expect(onFirstMemory).toHaveBeenCalledOnce();
      },
    );

    it('is not taken for one that came after the count had gone to another vault', async () => {
      const { memory, answers, onFirstMemory } = await ahead('not there');
      const reads = async (graph: typeof memory.graph) => {
        vi.spyOn(memory, 'graph').mockImplementation(graph);
        await readAfter(() => {
          publishMemoryChange('look');
        });
        await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
      };
      // Neither vault is listed with a note while the count goes from the one to the other.
      const vaults = POPULATED.vaults.map((v) => ({ ...v, notes: v.id === 'org' ? 1 : 0 }));
      await reads(({ vault }) =>
        Promise.resolve(vault === undefined ? { ...POPULATED, vaults } : EMPTY),
      );
      const other = 'projects/other.md';
      await reads(
        async (...asked) =>
          JSON.parse(
            JSON.stringify(await answers(...asked)).replaceAll(NOTE, other),
          ) as typeof EMPTY,
      );
      await note();
      act(() => {
        publishLiveEvent(write('person/alice', other));
      });
      expect(said()).toBe(FOUND);
      expect(await note()).not.toHaveAttribute('aria-current');
      expect(onFirstMemory).toHaveBeenCalledOnce();
    });

    it('is named once it is listed, however long after an event that came in time', async () => {
      // Not the date: the next reading is a second after the last one, in the tests after this too.
      vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] });
      const { memory, answers, onFirstMemory } = await ahead('not there');
      act(() => {
        publishLiveEvent(WRITTEN);
      });
      act(() => {
        vi.advanceTimersByTime(LATE_MS + 1000);
      });
      expect(said()).toBe(FOUND);
      vi.spyOn(memory, 'graph').mockImplementation(answers);
      await readAfter(() => {
        publishMemoryChange('look');
      });
      await waitFor(() => {
        expect(said()).toBe(NAMED);
      });
      expect(onFirstMemory).toHaveBeenCalledTimes(2);
    });

    it('is not told of again by a write long after it', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const { onFirstMemory } = await ahead();
      await note();
      act(() => {
        vi.advanceTimersByTime(LATE_MS);
      });
      act(() => {
        publishLiveEvent(WRITTEN);
      });
      expect(said()).toBe(FOUND);
      expect(await note()).not.toHaveAttribute('aria-current');
      expect(onFirstMemory).toHaveBeenCalledOnce();
    });
  });

  it('takes no replay, refusal, read or vault out of reach for a write', async () => {
    const { memory } = open();
    await title(EMPTY_TITLE);
    const read = { ...WRITTEN };
    delete read.write;
    act(() => {
      publishLiveEvent(WRITTEN, { replayed: true });
      publishLiveEvent({ ...WRITTEN, ok: false });
      publishLiveEvent({ ...read, tool: 'read' });
      publishLiveEvent(write('person/bob', 'secret.md'));
    });
    expect(kind()).toBe('empty');
    expect(document.body).not.toHaveTextContent('bob');
    // One out of reach does not stand in the way of the next.
    act(() => {
      memory.save(60_000);
    });
    expect(kind()).toBe('first-write');
  });

  it('does not answer a check with “nothing new” while a saved note is on its way', async () => {
    const { memory } = open();
    await title(EMPTY_TITLE);
    act(() => {
      memory.save(60_000);
    });
    await userEvent.click(button('Check again'));
    expect(await screen.findByText('Checked. Not on the map yet.')).toBeVisible();
  });

  it('stops naming a vault once it is out of reach', async () => {
    const { again } = open();
    await title(EMPTY_TITLE);
    act(() => {
      publishLiveEvent(write('org'));
    });
    await title('Saved in org');
    const read = SESSION.vaults.read.filter((vault) => vault !== 'org');
    again({ session: { ...SESSION, vaults: { read, write: ['person/alice'] } } });
    await title(EMPTY_TITLE);
    expect(said()).toBe('');
  });

  it('says that a note is late, and that it is saved all the same', async () => {
    open();
    await title(EMPTY_TITLE);
    vi.useFakeTimers();
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    act(() => {
      vi.advanceTimersByTime(LATE_MS - 1);
    });
    expect(panel()).toHaveTextContent('usually within 15 seconds');
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(panel()).toHaveTextContent('taking longer than usual');
    expect(panel()).toHaveTextContent('The note is saved either way');
  });

  it('teaches nothing again when the map is emptied after the first success', async () => {
    const onFirstMemory = vi.fn();
    const { memory } = open({ onFirstMemory });
    await title(EMPTY_TITLE);
    await readAfter(() => {
      memory.save();
    });
    await waitFor(() => {
      expect(panel()).toBeNull();
    });
    vi.spyOn(memory, 'graph').mockImplementation(new LocalMemory().graph);
    act(() => {
      publishMemoryChange('look');
    });
    await title(EMPTY_TITLE);
    expect(kind()).toBe('empty');
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(within(panel() as HTMLElement).queryByRole('link')).toBeNull();
    expect(onFirstMemory).toHaveBeenCalledOnce();
  });

  it('says the first note once, not again when an emptied map has another', async () => {
    const { memory } = open();
    await title(EMPTY_TITLE);
    await readAfter(() => {
      memory.save();
    });
    await waitFor(() => {
      expect(said()).toMatch(/^The first note is on the map/);
    });
    const empty = vi.spyOn(memory, 'graph').mockImplementation(new LocalMemory().graph);
    act(() => {
      publishMemoryChange('look');
    });
    await title(EMPTY_TITLE);
    empty.mockRestore();
    await readAfter(() => {
      publishLiveEvent(write('person/alice', 'projects/other.md'));
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(panel()).toBeNull();
    });
    expect(said()).toBe('');
  });

  it('does not say it again once filters that hid the note are cleared', async () => {
    const { memory } = open({ startFilters: { ...NO_FILTERS, drifted: true } });
    await title(EMPTY_TITLE);
    act(() => {
      memory.save();
    });
    await title('No notes match these filters');
    await userEvent.click(button('Clear filters'));
    expect(panel()).toBeNull();
    expect(said()).toBe('');
  });
});
