// Quick capture (issue 375): a person who knows no note syntax records a decision and
// corrects it, sees who and where before saving, and gets a link back. The story is
// synthetic: a launch date that moves from Thursday to Friday.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect } from 'react';
import { useLocation, useNavigate, type NavigateFunction } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Session } from '../api/generated';
import { CAPTURE_COMMANDS, CaptureHost, requestCapture } from './capture';
import '../test/views';
import { MAX_REPLACED, loadCurrentRequest } from './request';
import { ALICE, fakeApi, fakeMemory, signedIn } from './testing';
import { forgetVaultSources } from './useVaultSources';

const VAULT = 'person/alice';
const NOTE = 'notes/launch-date.md';
const THURSDAY =
  '- [decision] The launch is on Thursday #stated (by:alice@1a2b3c4d 2026-12-17) (unsourced - owner fiat, planning call) (2026-12-17)';
const SEED = { [`${VAULT}\n${NOTE}`]: { title: 'Launch date', lines: [THURSDAY] } };

type Memory = ReturnType<typeof fakeMemory>;

afterEach(() => {
  forgetVaultSources();
});

function setup(memory: Memory, { session = ALICE, path = '/atlas' } = {}) {
  const user = userEvent.setup();
  const view = render(
    signedIn(<CaptureHost />, {
      api: memory.api,
      transport: memory.transport,
      session: session satisfies Session,
      path,
    }),
  );
  return { user, view };
}

function run(id: string) {
  const command = CAPTURE_COMMANDS.find((c) => c.id === id);
  if (!command) throw new Error(`no command ${id}`);
  act(() => {
    command.run({
      navigate: () => undefined,
      location: { pathname: '/atlas', search: '' },
      setTheme: () => undefined,
      openKeyboardMap: () => undefined,
    });
  });
}

const save = () => screen.getByRole('button', { name: 'Save' });
const ready = () =>
  waitFor(() => {
    expect(save()).not.toHaveAttribute('aria-disabled');
  });

/** Opens Correct on the Thursday line and types Friday, up to a Save that is offered. */
async function draftFriday(user: ReturnType<typeof userEvent.setup>) {
  run('capture.correct');
  await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch thursday');
  await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
  const text = await screen.findByLabelText('What should it say instead?');
  await user.clear(text);
  await user.type(text, 'The launch is on Friday');
  await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
  await ready();
  return text;
}

describe('a first-time user', () => {
  it('records a decision and corrects it in ordinary words, and the first line survives', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    run('capture.add');
    const dialog = await screen.findByRole('dialog', { name: 'Add a memory' });
    const text = within(dialog).getByLabelText('What should be remembered?');
    expect(text).toHaveFocus();
    // Pasted over two lines: a memory is one, and the preview shows what will be kept.
    await user.type(text, 'The launch is{Enter}on Thursday');
    await user.type(within(dialog).getByLabelText('Topic'), 'Launch date');
    await user.type(
      within(dialog).getByLabelText('Where or when was this said?'),
      'planning call, 17 December',
    );
    const preview = within(dialog).getByRole('region', { name: 'Preview' });
    await waitFor(() => {
      expect(preview).toHaveTextContent('New topic: Launch date');
    });
    expect(preview).toHaveTextContent('The launch is on Thursday');
    expect(preview).toHaveTextContent('alice');
    expect(preview).toHaveTextContent('Private to alice');
    expect(preview).toHaveTextContent('Stated by you, with no source');
    await ready();
    expect(memory.transport.appends()).toEqual([]);

    await user.click(save());
    const saved = await screen.findByRole('dialog', { name: 'Memory saved' });
    const first = memory.idOf('Thursday');
    expect(within(saved).getByRole('link', { name: 'Open this memory' })).toHaveAttribute(
      'href',
      `/inspect?vault=person%2Falice&note=notes%2Flaunch-date.md&line=${first}`,
    );
    const thursday = memory.lines(VAULT, NOTE)[0] ?? '';
    expect(thursday).toContain('[decision] The launch is on Thursday #stated');

    await user.click(within(saved).getByRole('button', { name: 'Correct it' }));
    const again = await screen.findByLabelText('What should it say instead?');
    // The words alone: no category, tag, stamp or pointer to keep intact.
    expect(again).toHaveValue('The launch is on Thursday');
    await waitFor(() => {
      expect(again).toHaveFocus();
    });
    await user.clear(again);
    await user.type(again, 'The launch is on Friday');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await ready();
    await user.click(save());

    const corrected = await screen.findByRole('dialog', { name: 'Memory saved' });
    const lines = memory.lines(VAULT, NOTE);
    expect(lines).toHaveLength(2);
    expect(lines[0]).toBe(thursday);
    expect(lines[1]).toContain(
      `[supersedes] The launch is on Friday, replacing [[Launch date#^${first}]] #stated`,
    );
    expect(corrected).toHaveTextContent('The launch is on Friday');
    expect(
      within(corrected).getByRole('link', { name: 'Open the earlier version' }),
    ).toHaveAttribute('href', expect.stringContaining(`line=${first}`));
    // Each write was one confirmed note_append, #stated, in a session of its own.
    expect(memory.transport.appends().map((a) => a.args.observations?.length)).toEqual([1, 1]);
    for (const { args } of memory.transport.appends()) {
      expect(args.observations?.[0]?.provenance).toBe('stated');
      expect(args).not.toHaveProperty('model');
    }
  });

  it('adds to a topic that exists, in a shared vault, from a source', async () => {
    const memory = fakeMemory({
      'team/launch\nplans/launch.md': { title: 'Launch date', lines: [THURSDAY] },
    });
    const { user } = setup(memory);
    run('capture.add');
    await user.selectOptions(await screen.findByLabelText('Who can see it'), 'team/launch');
    await user.type(screen.getByLabelText('What should be remembered?'), 'Press goes out at nine');
    await user.click(screen.getByRole('radio', { name: 'Fact' }));
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await user.click(screen.getByRole('radio', { name: 'It is written in a source' }));
    await user.selectOptions(await screen.findByLabelText('Source'), 'Launch call 2026-12-17');
    const preview = screen.getByRole('region', { name: 'Preview' });
    await waitFor(() => {
      expect(preview).toHaveTextContent('Added to: Launch date');
    });
    expect(preview).toHaveTextContent('Shared with team launch');
    expect(preview).toHaveTextContent('Launch call 2026-12-17');
    await ready();
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines('team/launch', 'plans/launch.md')).toHaveLength(2);
    expect(memory.transport.appends()[0]?.args.observations?.[0]).toMatchObject({
      category: 'fact',
      sources: [{ title: 'Launch call 2026-12-17' }],
    });
  });

  it('is told what is missing before anything is sent', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    run('capture.add');
    await screen.findByRole('dialog', { name: 'Add a memory' });
    await user.type(screen.getByLabelText('Where or when was this said?'), 'planning call');
    await ready();
    await user.click(save());
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveFocus();
    expect(alert).toHaveTextContent('Write what should be remembered.');
    expect(alert).toHaveTextContent('Give it a topic');
    expect(memory.transport.appends()).toEqual([]);
  });

  it('carries the words typed under Add into the search and the correction', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'launch');
    await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
    expect(await screen.findByLabelText('Which memory is wrong?')).toHaveValue('launch');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    expect(await screen.findByLabelText('What should it say instead?')).toHaveValue('launch');
  });
});

describe('correcting', () => {
  it('does not carry accumulated replacement pointers into the next correction', async () => {
    const memory = fakeMemory(SEED);
    const old = memory.idOf('Thursday');
    memory.rival(
      VAULT,
      NOTE,
      `- [supersedes] Friday. Replaces [[Launch date#^${old}]], replacing [[Launch date#^aaaaaaaaaaaa]] #stated (2026-12-18)`,
    );
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Friday');
    await user.click(await screen.findByRole('button', { name: /Friday/ }));
    expect(await screen.findByLabelText('What should it say instead?')).toHaveValue('Friday.');
  });

  it('lists only current memories, and offers the current one for a replaced one', async () => {
    const memory = fakeMemory(SEED);
    const old = memory.idOf('Thursday');
    memory.rival(
      VAULT,
      NOTE,
      `- [supersedes] The launch is on Friday, replacing [[Launch date#^${old}]] #stated (by:alice@1a2b3c4d 2026-12-18) (2026-12-18)`,
    );
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch');
    const friday = await screen.findByRole('button', { name: /The launch is on Friday/ });
    expect(friday).not.toHaveTextContent('[[');
    expect(screen.queryByRole('button', { name: /Thursday/ })).not.toBeInTheDocument();

    // Asked for the replaced line by its place, as another view may.
    await user.keyboard('{Escape}');
    act(() => {
      expect(
        requestCapture({ mode: 'correct', line: { vault: VAULT, note: NOTE, line_id: old } }),
      ).toBe(true);
    });
    await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));
    await waitFor(() => {
      expect(screen.getByLabelText('What should it say instead?')).toHaveValue(
        'The launch is on Friday',
      );
    });
  });
});

describe('what a correction rests on', () => {
  it('offers the earlier sources unchecked, in plain words, and says which dates go', async () => {
    const memory = fakeMemory({
      [`${VAULT}\n${NOTE}`]: {
        title: 'Launch date',
        lines: [
          '- [decision] @effective[2026-12-01,2026-12-31) The launch is on Thursday #stated (by:alice@1a2b3c4d 2026-12-17) src:[[Launch call 2026-12-17]] @m4 (2026-12-17)',
        ],
      },
    });
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const source = await screen.findByRole('checkbox', {
      name: 'Launch call 2026-12-17, message 4 says this too',
    });
    expect(source).not.toBeChecked();
    expect(screen.getByRole('region', { name: 'Saved now' })).toHaveTextContent(
      'It applied from 2026-12-01 until 2026-12-31. The new version carries no such dates.',
    );
    await waitFor(() => {
      expect(save()).toHaveAccessibleDescription(
        'Choose a source, or say you are stating it yourself.',
      );
    });
    await user.click(source);
    await ready();
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
      'Stated by you, citing Launch call 2026-12-17',
    );
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.transport.appends()[0]?.args.observations?.[0]?.sources).toEqual([
      { title: 'Launch call 2026-12-17', at: 'm4' },
    ]);
  });
});

describe('a topic', () => {
  it('that names several notes is picked by the person', async () => {
    const memory = fakeMemory({
      [`${VAULT}\nnotes/a.md`]: { title: 'Launch', lines: [THURSDAY] },
      [`${VAULT}\nplans/b.md`]: { title: 'Launch b', lines: [THURSDAY] },
    });
    const call = memory.api.call.bind(memory.api);
    memory.api.call = (tool, args, options) => {
      if (tool === 'read' && 'note' in args && args.note === 'Twice') {
        const message = 'two notes have this title';
        const candidates = ['notes/a.md', 'plans/b.md'].map((note) => ({
          vault: VAULT,
          note,
          checksum: '',
        }));
        return Promise.reject(
          new ApiError(409, 'ambiguous', message, {
            error: { code: 'ambiguous', message, candidates },
          }),
        );
      }
      return call(tool, args, options);
    };
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Twice');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'planning call');
    await user.selectOptions(await screen.findByLabelText('Which note'), 'plans/b.md');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
        'Added to: Launch b',
      );
    });
    await ready();
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, 'plans/b.md')).toHaveLength(2);
  });

  it('that is a source document is refused, and nothing is sent', async () => {
    const memory = fakeMemory({
      [`${VAULT}\nsources/launch-call.md`]: { title: 'Launch call', lines: [THURSDAY] },
    });
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Launch call');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'planning call');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('Added to');
    });
    await ready();
    await user.click(save());
    expect(await screen.findByRole('alert')).toHaveTextContent('This is a source document');
    expect(memory.transport.appends()).toEqual([]);
  });
});

describe('a stale edit', () => {
  it('keeps the draft, shows what changed beside it, and writes only when saved again', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    const text = await draftFriday(user);
    const old = memory.idOf('Thursday');
    memory.rival(
      VAULT,
      NOTE,
      `- [supersedes] The launch is on Monday, replacing [[Launch date#^${old}]] #stated (by:bob@5e6f7a8b 2026-12-18) (2026-12-18)`,
    );
    await user.click(save());

    const comparison = await screen.findByRole('region', { name: 'What changed' });
    expect(within(comparison).getByRole('list', { name: 'Added to the note' })).toHaveTextContent(
      'The launch is on Monday',
    );
    expect(comparison).toHaveTextContent('bob');
    expect(comparison).toHaveTextContent('already replaced');
    expect(within(comparison).getByText('The launch is on Friday')).toBeInTheDocument();
    // In plain words: no pointer syntax to make sense of.
    expect(comparison).not.toHaveTextContent('[[');
    expect(text).toHaveValue('The launch is on Friday');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);

    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(3);
    expect(memory.lines(VAULT, NOTE)[0]).toBe(THURSDAY);
  });

  it('is caught when somebody makes the same topic first', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    run('capture.add');
    await user.type(
      await screen.findByLabelText('What should be remembered?'),
      'The launch is on Friday',
    );
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('New topic');
    });
    await ready();
    memory.rival(VAULT, NOTE, THURSDAY);
    await user.click(save());
    const comparison = await screen.findByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('The launch is on Thursday');
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(
      'The launch is on Friday',
    );
    expect(memory.lines(VAULT, NOTE)).toEqual([THURSDAY]);
  });

  it('says so when an answer was lost and the line is already there', async () => {
    // The full detailed answer is too large, both before and after the write.
    const memory = fakeMemory(SEED, 6);
    const write = memory.transport.append.bind(memory.transport);
    let lost = false;
    memory.transport.append = async (args, session) => {
      const result = await write(args, session);
      if (lost) return result;
      lost = true;
      throw new ApiError(0, 'network', 'The Exograph server could not be reached.');
    };
    const { user } = setup(memory);
    await draftFriday(user);
    await user.click(save());
    // The note is read again by itself, and says it.
    const comparison = await screen.findByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('your earlier try may have gone through');
    expect(screen.getByRole('alert')).toHaveTextContent('Your earlier try got no answer');
    await user.click(screen.getByRole('button', { name: 'Check last save' }));
    expect(await screen.findByRole('link', { name: 'Open this observation' })).toHaveAttribute(
      'href',
      expect.stringContaining(memory.idOf('Friday')),
    );
    expect(memory.transport.appends()).toHaveLength(1);
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  it('can be sent again when an answer was lost and the line is not there', async () => {
    // Only complete text fits, even at one line per detailed page.
    const memory = fakeMemory(SEED, 0);
    const write = memory.transport.append.bind(memory.transport);
    let down = true;
    memory.transport.append = (args, session) =>
      down
        ? Promise.reject(new ApiError(0, 'network', 'The Exograph server could not be reached.'))
        : write(args, session);
    const { user } = setup(memory);
    await draftFriday(user);
    const read = hold(memory, 'read');
    await user.click(save());
    expect(await screen.findByRole('alert')).toHaveTextContent('not known whether');
    await expectHeld(user, memory, /Reading the whole note first/);
    read.release();
    await ready();
    expect(screen.getByRole('alert')).toHaveTextContent('as it was before it');
    expect(screen.queryByRole('region', { name: 'What changed' })).not.toBeInTheDocument();
    const recovery = screen.getByRole('region', { name: 'Last save' });
    expect(recovery).toHaveTextContent(/only check whether the revision is unchanged/);
    await user.click(screen.getByRole('button', { name: 'Check last save' }));
    expect(recovery).toHaveTextContent(/original revision is unchanged/);
    expect(memory.lines(VAULT, NOTE)).toEqual([THURSDAY]);
    down = false;
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });
});

/** Save is off and says why, and neither a click nor its keys send anything. */
async function expectHeld(user: ReturnType<typeof userEvent.setup>, memory: Memory, why: RegExp) {
  await waitFor(() => {
    expect(save()).toHaveAccessibleDescription(why);
  });
  expect(save()).toHaveAttribute('aria-disabled', 'true');
  const sent = memory.transport.appends().length;
  await user.click(save());
  await user.keyboard('{Control>}{Enter}{/Control}');
  expect(memory.transport.appends()).toHaveLength(sent);
}

/** Lets the page's clock run past what the server keeps an idle session for. */
function idle() {
  const now = Date.now();
  vi.spyOn(Date, 'now').mockReturnValue(now + 5 * 60 * 1000);
}

/** Holds back every call of `op` made from now on, until the returned function is called. */
function hold(memory: Memory, op: 'read' | 'append') {
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const real = memory.transport[op].bind(memory.transport) as (...args: unknown[]) => unknown;
  let held = 0;
  (memory.transport as unknown as Record<string, unknown>)[op] = async (...args: unknown[]) => {
    held += 1;
    await gate;
    return real(...args);
  };
  return { release, held: () => held };
}

async function fillAdd(user: ReturnType<typeof userEvent.setup>, topic = 'Launch date') {
  run('capture.add');
  const text = await screen.findByLabelText('What should be remembered?');
  await user.type(text, 'The launch is on Friday');
  await user.type(screen.getByLabelText('Topic'), topic);
  await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
  await waitFor(() => {
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
      /New topic: |Added to: /,
    );
  });
  await ready();
  return text;
}

describe('what was confirmed is what is sent', () => {
  it('nothing on the form changes while a save prepares or waits', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    const text = await fillAdd(user);
    idle();
    const read = hold(memory, 'read');
    const append = hold(memory, 'append');
    await user.click(save());
    await waitFor(() => {
      expect(read.held()).toBe(1);
    });
    // The note is being read again: another vault now would publish a private memory.
    await user.selectOptions(screen.getByLabelText('Who can see it'), 'team/launch');
    await user.type(screen.getByLabelText('Topic'), ' two');
    await user.click(screen.getByRole('radio', { name: 'Fact' }));
    await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
    read.release();
    await waitFor(() => {
      expect(append.held()).toBe(1);
    });
    await user.type(text, ' at noon');
    expect(text).toHaveValue('The launch is on Friday');
    append.release();
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.transport.appends()).toHaveLength(1);
    expect(memory.transport.appends()[0]?.args).toMatchObject({
      vault: VAULT,
      note: NOTE,
      title: 'Launch date',
      observations: [{ category: 'decision', text: 'The launch is on Friday' }],
    });
  });

  it('Enter alone in a field saves nothing', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    await fillAdd(user);
    await user.type(screen.getByLabelText('Where or when was this said?'), '{Enter}');
    expect(screen.getByRole('dialog', { name: 'Add a memory' })).toBeInTheDocument();
    expect(memory.transport.appends()).toEqual([]);
    await user.keyboard('{Control>}{Enter}{/Control}');
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });

  it('a key held down does not answer the comparison', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    const text = await draftFriday(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    fireEvent.keyDown(text, { key: 'Enter', ctrlKey: true });
    await screen.findByRole('region', { name: 'What changed' });
    fireEvent.keyDown(text, { key: 'Enter', ctrlKey: true, repeat: true });
    expect(save()).toHaveTextContent('Save');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
    fireEvent.keyDown(text, { key: 'Enter', ctrlKey: true });
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });
});

describe('a memory replaced before the form could save', () => {
  it('shows a replacement written between opening the line and reading its note', async () => {
    const memory = fakeMemory(SEED);
    const old = memory.idOf('Thursday');
    const open = memory.transport.open.bind(memory.transport);
    let raced = false;
    memory.transport.open = () => {
      if (!raced) {
        raced = true;
        memory.rival(
          VAULT,
          NOTE,
          `- [supersedes] The launch is on Monday, replacing [[Launch date#^${old}]] #stated (by:bob@5e6f7a8b 2026-12-18) (2026-12-18)`,
        );
      }
      return open();
    };
    const { user } = setup(memory);
    const text = await draftFriday(user);
    // Before any Save: the replacement, and what saving would do now.
    const comparison = screen.getByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('The launch is on Monday');
    expect(comparison).toHaveTextContent('Saving adds another replacement');
    expect(screen.getByRole('alert')).toHaveTextContent('replaced already');
    expect(text).toHaveValue('The launch is on Friday');
    expect(memory.transport.appends()).toEqual([]);
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });
});

describe('a save that got no answer', () => {
  it('is still doubted after another topic was looked at', async () => {
    const memory = fakeMemory();
    const write = memory.transport.append.bind(memory.transport);
    let lost = false;
    memory.transport.append = async (args, session) => {
      const result = await write(args, session);
      if (lost) return result;
      lost = true;
      throw new ApiError(0, 'network', 'The Exograph server could not be reached.');
    };
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(save());
    await screen.findByRole('region', { name: 'What changed' });
    const topic = screen.getByLabelText('Topic');
    const preview = screen.getByRole('region', { name: 'Preview' });
    await user.clear(topic);
    await user.type(topic, 'Other');
    await waitFor(() => {
      expect(preview).toHaveTextContent('New topic: Other');
    });
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await waitFor(() => {
      expect(preview).toHaveTextContent('Added to: Launch date');
    });
    await ready();
    const comparison = screen.getByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('your earlier try may have gone through');
    // Not known, so not said to be unsaved.
    expect(comparison).not.toHaveTextContent('not saved');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(1);
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });
});

describe('a topic another one shares its path with', () => {
  it('gets a note of its own, while its own fresh note is found by title', async () => {
    const memory = fakeMemory({
      [`${VAULT}\nnotes/c.md`]: { title: 'C', lines: [THURSDAY] },
    });
    const { user } = setup(memory);
    await fillAdd(user, 'C++');
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('New topic: C++');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, 'notes/c.md')).toEqual([THURSDAY]);
    expect(memory.lines(VAULT, 'notes/c-2.md')).toHaveLength(1);

    // The index has not listed the new note yet: its title finds nothing.
    const call = memory.api.call.bind(memory.api);
    memory.api.call = (tool, args, options) =>
      tool === 'read' && 'note' in args && args.note === 'C++'
        ? Promise.reject(new ApiError(404, 'not_found', 'no note'))
        : call(tool, args, options);
    await user.click(screen.getByRole('button', { name: 'Add another' }));
    await user.type(await screen.findByLabelText('What should be remembered?'), 'More');
    await user.type(screen.getByLabelText('Topic'), 'C++');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('Added to: C++');
    });
  });
});

describe('a draft', () => {
  // Round 9, S6.
  it('is still there when the memory to correct cannot be opened', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(screen.getByRole('radio', { name: 'Fact' }));
    await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
    const search = await screen.findByLabelText('Which memory is wrong?');
    await user.clear(search);
    await user.type(search, 'thursday');
    const hit = await screen.findByRole('button', { name: /The launch is on Thursday/ });
    memory.edit(VAULT, NOTE, (raw) => raw.replace('on Thursday', 'on a Thursday'));
    await user.click(hit);
    await user.click(await screen.findByRole('button', { name: 'Find it again' }));
    expect(await screen.findByLabelText('Which memory is wrong?')).toHaveFocus();
    await user.click(screen.getByRole('radio', { name: 'Add a memory' }));
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(
      'The launch is on Friday',
    );
    expect(screen.getByLabelText('Topic')).toHaveValue('Launch date');
    expect(screen.getByRole('radio', { name: 'Fact' })).toBeChecked();
    expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('release review');
  });

  it('waits whole behind the search, and comes back', async () => {
    const memory = fakeMemory();
    const { user } = setup(memory);
    await fillAdd(user);
    await user.selectOptions(screen.getByLabelText('Who can see it'), 'team/launch');
    await user.click(screen.getByRole('radio', { name: 'Fact' }));
    await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
    await screen.findByLabelText('Which memory is wrong?');
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Add a memory' }));
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(
      'The launch is on Friday',
    );
    expect(screen.getByLabelText('Topic')).toHaveValue('Launch date');
    expect(screen.getByLabelText('Who can see it')).toHaveValue('team/launch');
    expect(screen.getByRole('radio', { name: 'Fact' })).toBeChecked();
    expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('release review');
  });

  it('is kept, and held back, when the page moves to a past date', async () => {
    const memory = fakeMemory(SEED);
    let go: NavigateFunction = () => undefined;
    const Move = () => {
      const navigate = useNavigate();
      useEffect(() => {
        go = navigate;
      });
      return null;
    };
    const user = userEvent.setup();
    render(
      signedIn(
        <>
          <Move />
          <CaptureHost />
        </>,
        { api: memory.api, transport: memory.transport, session: ALICE, path: '/atlas' },
      ),
    );
    const text = await draftFriday(user);
    act(() => {
      void go('/atlas?as_of=2026-12-01');
    });
    expect(save()).toHaveAccessibleDescription(/Return to Now to write/);
    await user.click(save());
    expect(memory.transport.appends()).toEqual([]);
    expect(text).toHaveValue('The launch is on Friday');
  });
});

/** Loses the answer of the next append, which writes all the same. */
function loseAnswer(memory: Memory, answer: () => Error) {
  const write = memory.transport.append.bind(memory.transport);
  let lost = false;
  memory.transport.append = async (args, session) => {
    const result = await write(args, session);
    if (lost) return result;
    lost = true;
    throw answer();
  };
}

/** Where the page is, once `moving` watches it. */
let page = '';
const been: string[] = [];
const at = () => page;

/** A place to move the page from, as the frame around the dialog would. */
function moving(memory: Memory, path: string) {
  const nav: { go: NavigateFunction } = { go: () => undefined };
  const Move = () => {
    const navigate = useNavigate();
    const { pathname, search } = useLocation();
    useEffect(() => {
      nav.go = navigate;
      page = pathname + search;
    });
    useEffect(() => {
      been.push(pathname + search);
    }, [pathname, search]);
    return null;
  };
  const user = userEvent.setup();
  render(
    signedIn(
      <>
        <Move />
        <CaptureHost />
      </>,
      { api: memory.api, transport: memory.transport, session: ALICE, path },
    ),
  );
  const go = (to: string) => {
    act(() => {
      void nav.go(to);
    });
  };
  return { user, go };
}

/** Types another topic over the one there, and waits for where the memory would go. */
async function retopic(user: ReturnType<typeof userEvent.setup>, topic: string, goes: string) {
  const field = screen.getByLabelText('Topic');
  await user.clear(field);
  await user.type(field, topic);
  await waitFor(() => {
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(goes);
  });
}

describe('what a person has not seen', () => {
  it('is not confirmed by the second click of a double click', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await draftFriday(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    fireEvent.click(save(), { detail: 1 });
    await screen.findByRole('region', { name: 'What changed' });
    fireEvent.click(save(), { detail: 2 });
    expect(memory.transport.appends()).toHaveLength(1);
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
    fireEvent.click(save(), { detail: 1 });
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });

  it('is still shown after a reload failed and the topic was looked up again', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = () => Promise.reject(new ApiError(503, 'refused', 'busy'));
    await user.click(save());
    const again = await screen.findByRole('button', { name: 'Try again' });
    expect(screen.getByRole('alert')).toHaveTextContent('so nothing was written');
    expect(screen.getByRole('alert')).toHaveTextContent('until the whole note was read');
    memory.transport.read = read;
    await user.click(again);
    await ready();
    expect(screen.getByRole('region', { name: 'What changed' })).toHaveTextContent('Monday');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  it('is said of the note it is about, and of no other', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    await user.click(save());
    await screen.findByRole('region', { name: 'What changed' });
    await retopic(user, 'Other', 'New topic: Other');
    expect(screen.queryByRole('region', { name: 'What changed' })).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    ['failed', () => new ApiError(503, 'refused', 'busy')],
    ['was cut off', () => new DOMException('aborted', 'AbortError')],
  ])('includes a duplicate written before a re-read that %s', async (_, failure) => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    const now = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(now + 5 * 60 * 1000);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Friday'));
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = () => Promise.reject(failure());
    await user.click(save());
    await expectHeld(user, memory, /until the whole note was read/);
    memory.transport.read = read;
    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    await ready();
    const comparison = screen.getByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('holds a line with these words already');
    expect(memory.transport.appends()).toEqual([]);
  });

  it('is compared anew when the note changed again while the person was elsewhere', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    await user.click(save());
    await screen.findByRole('region', { name: 'What changed' });
    await retopic(user, 'Other', 'New topic: Other');
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Friday'));
    await retopic(user, 'Launch date', 'Added to: Launch date');
    await ready();
    // All that changed since the save, also what the first comparison did not hold yet.
    const comparison = screen.getByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('holds a line with these words already');
    expect(comparison).toHaveTextContent('Monday');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(3);
  });

  it('puts what the draft competes with first, however much else was added', async () => {
    const memory = fakeMemory(SEED);
    const old = memory.idOf('Thursday');
    const { user } = setup(memory);
    await draftFriday(user);
    for (let i = 0; i < 25; i += 1) {
      memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', `day ${String(i)}`));
    }
    memory.rival(
      VAULT,
      NOTE,
      `- [supersedes] The launch is on Monday, replacing [[Launch date#^${old}]] #stated (by:bob@5e6f7a8b 2026-12-18) (2026-12-18)`,
    );
    await user.click(save());
    const list = await screen.findByRole('list', { name: 'Added to the note' });
    expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent('Monday');
    expect(screen.getByText('and 6 more')).toBeInTheDocument();
    expect(screen.getByText(/day 24/)).toBeInTheDocument();
  });

  it.each([
    ['cannot be read', () => new ApiError(200, 'internal', 'The server answered without JSON.')],
    ['was cut off', () => new DOMException('aborted', 'AbortError')],
    ['is a failure inside the server', () => new ApiError(500, 'internal', 'boom')],
  ])('includes a line written by a save whose answer %s', async (_, answer) => {
    const memory = fakeMemory();
    loseAnswer(memory, answer);
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(save());
    await screen.findByRole('region', { name: 'What changed' });
    await retopic(user, 'Other', 'New topic: Other');
    await retopic(user, 'Launch date', 'Added to: Launch date');
    await ready();
    expect(screen.getByRole('region', { name: 'What changed' })).toHaveTextContent(
      'your earlier try may have gone through',
    );
    expect(memory.lines(VAULT, NOTE)).toHaveLength(1);
  });
});

/** A topic too long for one read: its title is in the first part, its memories are not. */
const LONG = {
  [`${VAULT}\n${NOTE}`]: {
    title: 'Launch date',
    head: ['# Launch date', ...Array.from({ length: 450 }, () => 'words')],
    lines: [THURSDAY],
  },
};
const FRIDAY = THURSDAY.replace('Thursday', 'Friday');

/** How many parts of a note the write session gets to read: the next one is refused. */
function limitReads(memory: Memory, parts = Infinity) {
  const limit = { parts };
  const read = memory.transport.read.bind(memory.transport);
  memory.transport.read = (args, session, signal) =>
    (args.lines?.[0] ?? 1) > limit.parts * 400
      ? Promise.reject(new ApiError(503, 'refused', 'busy'))
      : read(args, session, signal);
  return limit;
}

/** Makes the note long enough for a third part. */
function lengthen(memory: Memory) {
  for (let i = 0; i < 400; i += 1) {
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', `day ${String(i)}`));
  }
}

const comparison = () => screen.queryByRole('region', { name: 'What changed' });
const UNREAD = /until the whole note was read/;

describe('a note too long to read at once', () => {
  it('is read to its end before Save is on, and that is said', async () => {
    const memory = fakeMemory(LONG);
    const read = memory.transport.read.bind(memory.transport);
    let go: () => void = () => undefined;
    memory.transport.read = async (args, session, signal) => {
      if (args.lines) {
        await new Promise<void>((resolve) => {
          go = resolve;
        });
      }
      return read(args, session, signal);
    };
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const text = await screen.findByLabelText('What should it say instead?');
    await user.clear(text);
    await user.type(text, 'The launch is on Friday');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await expectHeld(user, memory, /Reading the whole note first: 400 of 452 lines/);
    act(() => {
      go();
    });
    await ready();
    expect(text).toHaveValue('The launch is on Friday');
    await user.keyboard('{Control>}{Enter}{/Control}');
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  it('is not saved to while a part cannot be read, and the draft waits for another try', async () => {
    const memory = fakeMemory(LONG);
    const limit = limitReads(memory, 1);
    const { user } = setup(memory);
    run('capture.add');
    const text = await screen.findByLabelText('What should be remembered?');
    await user.type(text, 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await expectHeld(user, memory, UNREAD);
    expect(screen.getByText(/The note could not be read whole: busy/)).toBeInTheDocument();
    // Again, and still not: nothing wears the hold down.
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await ready();
    expect(text).toHaveValue('It ships');
    expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('release review');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  it('is not saved to when the server does not say where it goes on', async () => {
    const memory = fakeMemory(SEED);
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = async (args, session, signal) => ({
      ...(await read(args, session, signal)),
      truncated: true,
    });
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await expectHeld(user, memory, UNREAD);
  });

  it('is read from its start again when it changes on the way', async () => {
    const memory = fakeMemory(LONG);
    const old = memory.idOf('Thursday');
    const read = memory.transport.read.bind(memory.transport);
    let raced = false;
    memory.transport.read = (args, session, signal) => {
      if (args.lines && !raced) {
        raced = true;
        memory.rival(
          VAULT,
          NOTE,
          `- [supersedes] The launch is on Monday, replacing [[Launch date#^${old}]] #stated (2026-12-18)`,
        );
      }
      return read(args, session, signal);
    };
    const { user } = setup(memory);
    await draftFriday(user);
    expect(comparison()).toHaveTextContent('The launch is on Monday');
    const reads = memory.transport.calls.flatMap((c) =>
      c.op === 'read' ? [c.args.lines?.[0] ?? 1] : [],
    );
    expect(reads).toEqual([1, 401, 1, 401]);
  });

  it('shows the line of a lost save as soon as it is read whole, and not before', async () => {
    const memory = fakeMemory(LONG);
    loseAnswer(memory, () => new ApiError(0, 'network', 'no answer'));
    const limit = limitReads(memory);
    const { user } = setup(memory);
    const text = await fillAdd(user);
    lengthen(memory);
    await retopic(user, 'Other', 'New topic: Other');
    await retopic(user, 'Launch date', 'Added to: Launch date');
    await ready();
    limit.parts = 1;
    await user.click(save());
    // The end of the note, where the line is, is out of reach; so is its middle.
    for (const parts of [1, 2]) {
      limit.parts = parts;
      const again = await screen.findByRole('button', { name: 'Try again' });
      expect(screen.getByRole('alert')).toHaveTextContent('not known whether');
      await expectHeld(user, memory, UNREAD);
      await user.click(again);
    }
    await screen.findByRole('button', { name: 'Try again' });
    // Going elsewhere and back does not open it either.
    await retopic(user, 'Other', 'New topic: Other');
    const topic = screen.getByLabelText('Topic');
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await ready();
    expect(comparison()).toHaveTextContent('your earlier try may have gone through');
    expect(text).toHaveValue('The launch is on Friday');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(402);
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(403);
  });

  // Round 7: the look that was given up had read the line, and the save itself could not.
  it('stays shut after a look given up half-way, whatever that one had read', async () => {
    const memory = fakeMemory(LONG);
    loseAnswer(memory, () => new ApiError(0, 'network', 'no answer'));
    const limit = limitReads(memory);
    const { user } = setup(memory);
    await fillAdd(user);
    limit.parts = 1;
    await user.click(save());
    await screen.findByRole('button', { name: 'Try again' });
    lengthen(memory);
    await retopic(user, 'Other', 'New topic: Other');
    // The second part comes, with the line in it; the third is still awaited on leaving.
    const limited = memory.transport.read.bind(memory.transport);
    let held = 0;
    limit.parts = Infinity;
    memory.transport.read = (args, session, signal) => {
      if ((args.lines?.[0] ?? 1) <= 800) return limited(args, session, signal);
      held += 1;
      return new Promise((_, reject) => {
        signal?.addEventListener('abort', () => {
          reject(new DOMException('aborted', 'AbortError'));
        });
      });
    };
    const topic = screen.getByLabelText('Topic');
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await waitFor(() => {
      expect(held).toBe(1);
    });
    await expectHeld(user, memory, /800 of 853 lines/);
    await retopic(user, 'Other', 'New topic: Other');
    memory.transport.read = limited;
    limit.parts = 1;
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await ready();
    expect(comparison()).toHaveTextContent('your earlier try may have gone through');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(402);
  });

  // Round 8, B1a: the note is put back, byte for byte, to a version read before.
  it('shows the line of a lost save again when a change over it is undone', async () => {
    const memory = fakeMemory(LONG);
    loseAnswer(memory, () => new ApiError(0, 'network', 'no answer'));
    const limit = limitReads(memory);
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(save());
    await screen.findByRole('region', { name: 'What changed' });
    await retopic(user, 'Other', 'New topic: Other');
    memory.edit(VAULT, NOTE, (raw) => raw.replace('on Friday', 'on Monday'));
    await retopic(user, 'Launch date', 'Added to: Launch date');
    await ready();
    expect(comparison()).toHaveTextContent('Monday');
    expect(comparison()).not.toHaveTextContent('may have gone through');
    // The save is their answer to Monday. By then Friday is back, and out of reach.
    memory.edit(VAULT, NOTE, (raw) => raw.replace('on Monday', 'on Friday'));
    limit.parts = 1;
    await user.click(save());
    const again = await screen.findByRole('button', { name: 'Try again' });
    const sent = memory.transport.appends().length;
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(again);
    await ready();
    expect(comparison()).toHaveTextContent('holds a line with these words already');
    expect(memory.transport.appends()).toHaveLength(sent);
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  // Round 8, B1b: the index lags, and the look by path had found the line on the way.
  it('stays shut also when only the look for the topic had read the line', async () => {
    const memory = fakeMemory(LONG);
    loseAnswer(memory, () => new ApiError(0, 'network', 'no answer'));
    const limit = limitReads(memory);
    const { user } = setup(memory);
    await fillAdd(user);
    limit.parts = 1;
    await user.click(save());
    await screen.findByRole('button', { name: 'Try again' });
    lengthen(memory);
    const call = memory.api.call.bind(memory.api);
    let held = 0;
    memory.api.call = ((tool: 'read', args: { note?: string; lines?: number[] }, options) => {
      if (args.note === 'Launch date') {
        return Promise.reject(new ApiError(404, 'not_found', 'no note'));
      }
      if (args.note === NOTE && (args.lines?.[0] ?? 1) > 800 && held === 0) {
        held += 1;
        return new Promise(() => undefined);
      }
      return call(tool, args as never, options);
    }) as typeof memory.api.call;
    await retopic(user, 'Other', 'New topic: Other');
    const topic = screen.getByLabelText('Topic');
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await waitFor(() => {
      expect(held).toBe(1);
    });
    await expectHeld(user, memory, /Looking the topic up/);
    await retopic(user, 'Other', 'New topic: Other');
    await user.clear(topic);
    await user.type(topic, 'Launch date');
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await ready();
    expect(comparison()).toHaveTextContent('your earlier try may have gone through');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(402);
  });

  // Rounds 7 and 8, S1: what became of the line is in the part not read at first.
  it.each([
    ['gone', false],
    ['replaced', false],
    ['replaced once more', true],
  ])('does not take a correction before it shows that the line is %s', async (how, already) => {
    const memory = fakeMemory(LONG);
    const old = memory.idOf('Thursday');
    const replaced = (day: string) =>
      `- [supersedes] The launch is on ${day}, replacing [[Launch date#^${old}]] #stated (2026-12-18)`;
    if (already) memory.rival(VAULT, NOTE, replaced('Sunday'));
    const limit = limitReads(memory, 1);
    const open = memory.transport.open.bind(memory.transport);
    memory.transport.open = () => {
      memory.transport.open = open;
      if (how === 'gone') {
        memory.edit(VAULT, NOTE, (raw) => raw.replace('on Thursday', 'on a Thursday'));
      } else memory.rival(VAULT, NOTE, replaced('Monday'));
      return open();
    };
    const { user } = setup(memory);
    act(() => {
      requestCapture({ mode: 'correct', line: { vault: VAULT, note: NOTE, line_id: old } });
    });
    const text = await screen.findByLabelText('What should it say instead?');
    await user.clear(text);
    await user.type(text, 'The launch is on Friday');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await expectHeld(user, memory, UNREAD);
    limit.parts = Infinity;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    if (how === 'gone') {
      await waitFor(() => {
        expect(screen.getByRole('alert')).toHaveTextContent('no longer holds this memory');
      });
      await expectHeld(user, memory, /Find it again/);
      return;
    }
    await ready();
    expect(comparison()).toHaveTextContent('Monday');
    if (already) expect(comparison()).toHaveTextContent('Sunday');
    expect(screen.getByRole('alert')).toHaveTextContent('replaced already');
    expect(memory.transport.appends()).toEqual([]);
    expect(text).toHaveValue('The launch is on Friday');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });

  // Round 8, N1.
  it('is not read on for a form that was closed while it opened', async () => {
    const memory = fakeMemory(LONG);
    const read = hold(memory, 'read');
    const { user } = setup(memory);
    act(() => {
      requestCapture({
        mode: 'correct',
        line: { vault: VAULT, note: NOTE, line_id: memory.idOf('Thursday') },
      });
    });
    await waitFor(() => {
      expect(read.held()).toBe(1);
    });
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await act(async () => {
      read.release();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(read.held()).toBe(1);
  });
});

describe('words the note holds already', () => {
  // Round 9, B1: every line is still there, but one of them says something now.
  it('are seen when a code fence moves and an example becomes a memory', async () => {
    const memory = fakeMemory({
      [`${VAULT}\n${NOTE}`]: {
        title: 'Launch date',
        head: ['# Launch date', '```', FRIDAY, '```'],
        lines: [THURSDAY],
      },
    });
    const { user } = setup(memory);
    await fillAdd(user);
    memory.rehead(VAULT, NOTE, ['# Launch date', '```', '```', FRIDAY]);
    await user.click(save());
    await waitFor(() => {
      expect(comparison()).toHaveTextContent('holds a line with these words already');
    });
    expect(memory.lines(VAULT, NOTE)).toEqual([THURSDAY]);
  });

  // Round 9, B2: an earlier save was of other words.
  it.each(['words', 'kind'])(
    'are said also when the draft gets them later: its %s',
    async (what) => {
      const memory = fakeMemory(SEED);
      const friday = what === 'kind' ? FRIDAY.replace('[decision]', '[fact]') : FRIDAY;
      memory.rival(VAULT, NOTE, friday);
      const write = memory.transport.append.bind(memory.transport);
      let refuse = true;
      memory.transport.append = (args, session) =>
        refuse ? Promise.reject(new ApiError(422, 'invalid_line', 'no')) : write(args, session);
      const { user } = setup(memory);
      const text = await fillAdd(user);
      if (what === 'words') {
        await user.clear(text);
        await user.type(text, 'The launch is on Monday');
      }
      await user.click(save());
      await screen.findByRole('alert');
      refuse = false;
      if (what === 'words') {
        await user.clear(text);
        await user.type(text, 'The launch is on Friday');
      } else await user.click(screen.getByRole('radio', { name: 'Fact' }));
      await user.click(save());
      await waitFor(() => {
        expect(comparison()).toHaveTextContent('holds a line with these words already');
      });
      expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
      await user.click(save());
      await screen.findByRole('dialog', { name: 'Memory saved' });
      expect(memory.lines(VAULT, NOTE)).toHaveLength(3);
    },
  );

  it('are said before the first save sends them, whoever wrote them', async () => {
    const memory = fakeMemory(SEED);
    memory.rival(VAULT, NOTE, FRIDAY);
    const { user } = setup(memory);
    const text = await fillAdd(user);
    await user.click(save());
    await waitFor(() => {
      expect(comparison()).toHaveTextContent('holds a line with these words already');
    });
    expect(screen.getByRole('alert')).toHaveTextContent('nothing was sent yet');
    expect(memory.transport.appends()).toEqual([]);
    expect(text).toHaveValue('The launch is on Friday');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)).toHaveLength(3);
  });
});

describe('an answer that does not say what was written', () => {
  it.each([
    ['nothing', () => ({})],
    [
      'no author',
      () => ({ vault: VAULT, note: NOTE, written: [{ line: 1, line_id: 'feedfacecafe' }] }),
    ],
    [
      'no line',
      () => ({ vault: VAULT, note: NOTE, author: { actor: 'person:alice' }, written: [] }),
    ],
    [
      'a path that is not quite this one',
      () => ({
        vault: VAULT,
        note: ` ${NOTE}`,
        author: { actor: 'person:alice' },
        written: [{ line: 13, line_id: 'feedfacecafe' }],
      }),
    ],
    [
      'another note',
      () => ({
        vault: 'team/launch',
        note: 'notes/other.md',
        author: { actor: 'person:alice' },
        written: [{ line: 13, line_id: 'feedfacecafe' }],
      }),
    ],
    [
      'a line of no name',
      () => ({
        vault: VAULT,
        note: NOTE,
        author: { actor: 'person:alice' },
        written: [{ line: 13, line_id: '   ' }],
      }),
    ],
  ])(
    'is no success with %s: the draft stays, and the note is looked at first',
    async (_, answer) => {
      const memory = fakeMemory(SEED);
      const write = memory.transport.append.bind(memory.transport);
      memory.transport.append = async (args, session) => {
        await write(args, session);
        return answer() as never;
      };
      const { user } = setup(memory);
      const text = await draftFriday(user);
      await user.click(save());
      expect(await screen.findByRole('region', { name: 'What changed' })).toHaveTextContent(
        'your earlier try may have gone through',
      );
      expect(text).toHaveValue('The launch is on Friday');
      expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
    },
  );
});

describe('what a comparison shows', () => {
  // Round 10: one line with these words on the screen does not stand for another.
  it('is every line with the draft’s words, also one that was there before', async () => {
    const memory = fakeMemory(SEED);
    memory.rival(VAULT, NOTE, FRIDAY);
    const { user } = setup(memory);
    const text = await fillAdd(user);
    await user.clear(text);
    await user.type(text, 'The launch is on Monday');
    memory.rival(
      VAULT,
      NOTE,
      '- [decision] The launch is on Friday #stated (by:bob@5e6f7a8b 2026-12-18) (unsourced - owner fiat, standup) (2026-12-18)',
    );
    await user.click(save());
    await waitFor(() => {
      expect(comparison()).toHaveTextContent('Written by bob');
    });
    expect(comparison()).not.toHaveTextContent('Written by alice');
    await ready();
    await user.clear(text);
    await user.type(text, 'The launch is on Friday');
    await user.click(save());
    await waitFor(() => {
      expect(comparison()).toHaveTextContent('Written by alice');
    });
    expect(comparison()).toHaveTextContent('Written by bob');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(3);
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });

  // Round 11: the new example is not the memory that was there.
  it('is a line that was there also when an example of it is new', async () => {
    const memory = fakeMemory(SEED);
    memory.rival(VAULT, NOTE, FRIDAY);
    const { user } = setup(memory);
    const text = await fillAdd(user);
    await user.clear(text);
    await user.type(text, 'The launch is on Monday');
    memory.rehead(VAULT, NOTE, ['# Launch date', '```', FRIDAY, '```']);
    await user.click(save());
    await screen.findByRole('list', { name: 'Added to the note' });
    await ready();
    await user.clear(text);
    await user.type(text, 'The launch is on Friday');
    await user.click(save());
    const there = await screen.findByRole('list', { name: 'In the note now' });
    expect(within(there).getAllByRole('listitem')).toHaveLength(1);
    expect(there).toHaveTextContent('Written by alice');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });

  it('tells an example that became a replacement of the line', async () => {
    const memory = fakeMemory(SEED);
    const rival = `- [supersedes] The launch is on Monday, replacing [[Launch date#^${memory.idOf('Thursday')}]] #stated (2026-12-18)`;
    memory.rehead(VAULT, NOTE, ['# Launch date', '```', rival, '```']);
    const { user } = setup(memory);
    await draftFriday(user);
    expect(comparison()).not.toBeInTheDocument();
    memory.rehead(VAULT, NOTE, ['# Launch date', '```', '```', rival]);
    await user.click(save());
    await waitFor(() => {
      expect(comparison()).toHaveTextContent('was already replaced');
    });
    expect(memory.lines(VAULT, NOTE)).toEqual([THURSDAY]);
  });

  it('tells versions apart by their dates and evidence, and counts equal lines', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    memory.edit(VAULT, NOTE, (raw) =>
      raw
        .replace('[decision] ', '[decision] @effective[2026-12-20,2026-12-31) ')
        .replace(/\(2026-12-17\)$/, '(2026-12-16)'),
    );
    memory.rival(VAULT, NOTE, FRIDAY);
    memory.rival(VAULT, NOTE, FRIDAY);
    await user.click(save());
    const added = await screen.findByRole('list', { name: 'Added to the note' });
    const items = within(added).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent('Friday');
    expect(items[1]).toHaveTextContent('Friday');
    expect(items[2]).toHaveTextContent('applies from 2026-12-20 until 2026-12-31');
    expect(items[2]).toHaveTextContent('said in: planning call');
    expect(items[2]).toHaveTextContent('Written by alice, 2026-12-17');
    expect(items[2]).toHaveTextContent('observed 2026-12-16');
    expect(screen.getByRole('list', { name: 'No longer in the note' })).not.toHaveTextContent(
      'applies from',
    );
  });
});

describe('a correction', () => {
  it('points at its line by the title the note has now', async () => {
    const memory = fakeMemory(SEED);
    const open = memory.transport.open.bind(memory.transport);
    memory.transport.open = () => {
      memory.rename(VAULT, NOTE, 'Release calendar');
      return open();
    };
    const { user } = setup(memory);
    await draftFriday(user);
    const old = memory.idOf('Thursday');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)[1]).toContain(
      `The launch is on Friday, replacing [[Release calendar#^${old}]]`,
    );
  });

  it('of a line no longer in its note is not sent: it is found again', async () => {
    const memory = fakeMemory(SEED);
    const open = memory.transport.open.bind(memory.transport);
    memory.transport.open = () => {
      memory.edit(VAULT, NOTE, (raw) => raw.replace('on Thursday', 'on a Thursday'));
      return open();
    };
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const text = await screen.findByLabelText('What should it say instead?');
    await user.clear(text);
    await user.type(text, 'The launch is on Friday');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    expect(await screen.findByRole('alert')).toHaveTextContent('no longer holds this memory');
    await user.click(save());
    expect(memory.transport.appends()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Find it again' }));
    await user.click(await screen.findByRole('button', { name: /The launch is on a Thursday/ }));
    // The words written for it are kept.
    expect(await screen.findByLabelText('What should it say instead?')).toHaveValue(
      'The launch is on Friday',
    );
  });

  it('is not sent either when its line goes after the form opened', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    const text = await draftFriday(user);
    memory.edit(VAULT, NOTE, (raw) => raw.replace('on Thursday', 'on a Thursday'));
    await user.click(save());
    // First that the note changed; that the line is gone, once the note was read again.
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('no longer holds this memory');
    });
    await user.click(save());
    expect(memory.lines(VAULT, NOTE)).toHaveLength(1);
    expect(text).toHaveValue('The launch is on Friday');
    expect(screen.getByRole('button', { name: 'Find it again' })).toBeInTheDocument();
  });

  it('can be read again once more when that was cut off', async () => {
    const memory = fakeMemory(SEED);
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = () => Promise.reject(new DOMException('aborted', 'AbortError'));
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const again = await screen.findByRole('button', { name: 'Try again' });
    memory.transport.read = read;
    await user.click(again);
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    await ready();
  });

  it('waits for the title its pointer needs', async () => {
    const memory = fakeMemory({
      [`${VAULT}\n${NOTE}`]: {
        title: 'Release calendar',
        head: [...Array.from({ length: 450 }, () => 'words'), '# Release calendar'],
        lines: [THURSDAY],
      },
    });
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = (args, session, signal) =>
      args.lines
        ? Promise.reject(new ApiError(503, 'refused', 'busy'))
        : read(args, session, signal);
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'launch thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    await user.type(await screen.findByLabelText('Where or when was this said?'), 'release review');
    await waitFor(() => {
      expect(save()).toHaveAccessibleDescription(/until the whole note was read/);
    });
    memory.transport.read = read;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    // The title comes with the whole note, and Save after it.
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('Release calendar');
    });
    await ready();
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('Release calendar');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, NOTE)[1]).toContain('[[Release calendar#^');
  });

  it.each([MAX_REPLACED, MAX_REPLACED + 1])(
    'follows a chain of %i replacements or says no',
    async (n) => {
      const memory = fakeMemory(SEED);
      const old = memory.idOf('Thursday');
      let last = old;
      for (let i = 1; i <= n; i += 1) {
        last = memory.rival(
          VAULT,
          NOTE,
          `- [supersedes] version ${String(i)}, replacing [[Launch date#^${last}]] #stated (2026-12-18)`,
        );
      }
      // One answer for every read: the note does not change while it is followed.
      const place = { vault: VAULT, note: NOTE };
      const whole = await memory.api.call('read', { ...place, verbosity: 'detailed' });
      const answering = fakeApi(() => whole);
      const found = loadCurrentRequest(answering, 'replace', { ...place, line_id: old });
      if (n <= MAX_REPLACED) expect((await found).line?.loc.line_id).toBe(last);
      else await expect(found).rejects.toThrow('replaced too many times');
    },
  );

  it.each([
    ['its only replacement', false, {}],
    ['the latest of two replacements', true, { lines: [30, 30] }],
    ['a replacement at no known place', true, {}],
  ])('is of no line that holds now when %s cannot be followed', async (_, branches, where) => {
    const memory = fakeMemory(SEED);
    const place = { vault: VAULT, note: NOTE, line_id: memory.idOf('Thursday') };
    const whole = await memory.api.call('read', { ...place, verbosity: 'detailed' });
    const nameless = { vault: VAULT, note: NOTE, checksum: '', ...where };
    const other = { ...nameless, lines: [20, 20], line_id: 'aaaaaaaaaaaa' };
    const lines = whole.lines?.map((l) => ({
      ...l,
      superseded_by: branches ? [nameless, other] : [nameless],
    }));
    const found = loadCurrentRequest(
      fakeApi(() => ({ ...whole, lines })),
      'replace',
      place,
    );
    await expect(found).rejects.toThrow('has no id');
  });

  it('of an old line leads to the one that holds now, past those in between', async () => {
    const memory = fakeMemory(SEED);
    const old = memory.idOf('Thursday');
    const next = (day: string, id: string) =>
      memory.rival(
        VAULT,
        NOTE,
        `- [supersedes] The launch is on ${day}, replacing [[Launch date#^${id}]] #stated (by:alice@1a2b3c4d 2026-12-18) (2026-12-18)`,
      );
    next('Monday', next('Friday', old));
    const { user } = setup(memory);
    act(() => {
      requestCapture({ mode: 'correct', line: { vault: VAULT, note: NOTE, line_id: old } });
    });
    await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));
    await waitFor(() => {
      expect(screen.getByLabelText('What should it say instead?')).toHaveValue(
        'The launch is on Monday',
      );
    });
  });
});

describe('the date of the page', () => {
  it('is asked once more right before the line goes out', async () => {
    const memory = fakeMemory(SEED);
    const { user, go } = moving(memory, '/atlas');
    const text = await draftFriday(user);
    idle();
    const read = hold(memory, 'read');
    await user.click(save());
    await waitFor(() => {
      expect(read.held()).toBe(1);
    });
    go('/atlas?as_of=2026-12-01');
    read.release();
    await waitFor(() => {
      expect(save()).toHaveAccessibleDescription(/Return to Now to write/);
    });
    expect(memory.transport.appends()).toEqual([]);
    expect(text).toHaveValue('The launch is on Friday');
  });

  it('shuts capture at first, and once open no longer takes the draft away', async () => {
    const memory = fakeMemory();
    const { user, go } = moving(memory, '/atlas?as_of=2026-12-01');
    run('capture.add');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Return to Now to write');
    go('/atlas');
    const text = await screen.findByLabelText('What should be remembered?');
    await user.type(text, 'The launch is on Friday');
    go('/atlas?as_of=2026-12-01');
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(
      'The launch is on Friday',
    );
  });
});

describe('looking a topic up', () => {
  // Round 9, S4: an ended session answers as if there were no such note.
  it('does so in a new session when the one in hand may have ended', async () => {
    const memory = fakeMemory(SEED);
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = (args, session, signal) =>
      session === 's1'
        ? Promise.reject(new ApiError(404, 'not_found', 'no write session with that id is open'))
        : read(args, session, signal);
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await waitFor(() => {
      expect(memory.transport.calls).toContainEqual({ op: 'open', session: 's1' });
    });
    idle();
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
        'Added to: Launch date',
      );
    });
    expect(memory.transport.calls).toContainEqual({ op: 'close', session: 's1' });
  });

  it('knows whose a note is by a heading far down in it', async () => {
    const memory = fakeMemory({
      [`${VAULT}\nnotes/launch.md`]: {
        title: 'Release calendar',
        head: [...Array.from({ length: 450 }, () => 'words'), '# Release calendar'],
        lines: [THURSDAY],
      },
    });
    const { user } = setup(memory);
    await fillAdd(user, 'Launch');
    expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('New topic: Launch');
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, 'notes/launch.md')).toEqual([THURSDAY]);
    expect(memory.lines(VAULT, 'notes/launch-2.md')).toHaveLength(1);
  });

  // Round 10: the page slept between the answer to the first part and its arrival.
  it('does not take a session that ended on the way for a note that is not there', async () => {
    const memory = fakeMemory(LONG);
    const read = memory.transport.read.bind(memory.transport);
    let slept = false;
    memory.transport.read = async (args, session, signal) => {
      if (slept && session === 's1') {
        throw new ApiError(404, 'not_found', 'no write session with that id is open');
      }
      const part = await read(args, session, signal);
      if (!slept) {
        slept = true;
        idle();
      }
      return part;
    };
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
        'Added to: Launch date',
      );
    });
    expect(memory.transport.calls.map((c) => c.op)).toEqual([
      ...['open', 'read', 'close', 'open'],
      ...['read', 'read'],
    ]);
  });

  // Round 11: a page that sleeps while its session opens, or in both reads.
  it.each([
    ['opened', 1, 's2'],
    ['read', 2, 's3'],
  ])('knows a note though the page slept while its session was %s', async (during, naps, last) => {
    const memory = fakeMemory(LONG);
    const read = memory.transport.read.bind(memory.transport);
    const open = memory.transport.open.bind(memory.transport);
    const over = new Set<string>();
    const nap = (id: string) => {
      if (over.size >= naps) return;
      over.add(id);
      idle();
    };
    memory.transport.open = async (...args) => {
      const id = await open(...args);
      if (during === 'opened') nap(id);
      return id;
    };
    memory.transport.read = async (args, session, signal) => {
      if (over.has(session)) {
        throw new ApiError(404, 'not_found', 'no write session with that id is open');
      }
      const part = await read(args, session, signal);
      nap(session);
      return part;
    };
    const { user } = setup(memory);
    run('capture.add');
    await user.type(await screen.findByLabelText('What should be remembered?'), 'It ships');
    await user.type(screen.getByLabelText('Topic'), 'Launch date');
    await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
    if (during === 'read') {
      const again = await screen.findByRole('button', { name: 'Look it up again' });
      expect(save()).toHaveAttribute('aria-disabled', 'true');
      await user.click(again);
    }
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
        'Added to: Launch date',
      );
    });
    await ready();
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.transport.calls.filter((c) => c.op === 'append')).toMatchObject([
      { session: last },
    ]);
  });

  it('sees that its note was renamed since', async () => {
    const memory = fakeMemory(SEED);
    const read = memory.transport.read.bind(memory.transport);
    memory.transport.read = (args, session, signal) => {
      memory.rename(VAULT, NOTE, 'Release calendar');
      return read(args, session, signal);
    };
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(save());
    expect(await screen.findByRole('alert')).toHaveTextContent('Another topic, “Release calendar”');
    expect(memory.transport.appends()).toEqual([]);
    // Its path, typed, is a choice of that note whatever its title.
    await retopic(user, NOTE, 'Added to: Release calendar');
    await ready();
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
  });

  it('sees another topic that took its place since', async () => {
    const memory = fakeMemory();
    const open = memory.transport.read.bind(memory.transport);
    let raced = false;
    memory.transport.read = (args, session, signal) => {
      if (!raced && args.note === 'notes/c.md') {
        raced = true;
        memory.rival(VAULT, 'notes/c.md', THURSDAY, 'C');
      }
      return open(args, session, signal);
    };
    const { user } = setup(memory);
    await fillAdd(user, 'C++');
    await user.click(save());
    expect(await screen.findByRole('alert')).toHaveTextContent('Another topic, “C”');
    expect(memory.transport.appends()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('New topic: C++');
    });
    await ready();
    await user.click(save());
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(memory.lines(VAULT, 'notes/c.md')).toEqual([THURSDAY]);
    expect(memory.lines(VAULT, 'notes/c-2.md')).toHaveLength(1);
  });

  it('starts over when the person comes back to it', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await fillAdd(user);
    const topic = screen.getByLabelText('Topic');
    await user.type(topic, 'x');
    await user.type(topic, '{Backspace}');
    // Nothing is known of it until it is read again.
    expect(screen.getByRole('region', { name: 'Preview' })).not.toHaveTextContent('Added to');
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent('Added to');
    });
  });

  it('says so when no write session opens for it, and tries again', async () => {
    const memory = fakeMemory();
    memory.transport.append = () => Promise.reject(new ApiError(403, 'refused', 'no'));
    const { user } = setup(memory);
    await fillAdd(user);
    await user.click(save());
    await screen.findByRole('alert');
    const open = memory.transport.open.bind(memory.transport);
    memory.transport.open = () =>
      Promise.reject(new ApiError(503, 'refused', 'Too many sessions.'));
    const topic = screen.getByLabelText('Topic');
    await user.type(topic, ' two');
    expect(await screen.findByText(/Too many sessions/)).toBeInTheDocument();
    memory.transport.open = open;
    await user.click(screen.getByRole('button', { name: 'Look it up again' }));
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Preview' })).toHaveTextContent(
        'New topic: Launch date two',
      );
    });
  });
});

describe('finding a memory', () => {
  it('reaches the current one behind a page of replaced ones', async () => {
    const memory = fakeMemory();
    let last = memory.rival(VAULT, NOTE, THURSDAY);
    for (let i = 1; i <= 24; i += 1) {
      last = memory.rival(
        VAULT,
        NOTE,
        `- [supersedes] The launch is on Thursday, draft ${String(i)}, replacing [[Launch date#^${last}]] #stated (by:alice@1a2b3c4d 2026-12-18) (2026-12-18)`,
      );
    }
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'thursday');
    expect(await screen.findByText(/None of the first 20/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByRole('button', { name: /draft 24/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  });
});

describe('more of a search', () => {
  it('still on its way does not hold up other words', async () => {
    const memory = fakeMemory();
    for (const word of ['launch', 'refund']) {
      let last = memory.rival(VAULT, NOTE, `- [fact] ${word} #stated (2026-12-18)`);
      for (let i = 1; i <= 24; i += 1) {
        last = memory.rival(
          VAULT,
          NOTE,
          `- [supersedes] ${word} draft ${String(i)}, replacing [[Launch date#^${last}]] #stated (2026-12-18)`,
        );
      }
    }
    const call = memory.api.call.bind(memory.api);
    memory.api.call = (tool, args, options) =>
      tool === 'search' && 'query' in args && args.query === 'launch draft' && 'cursor' in args
        ? new Promise(() => undefined)
        : call(tool, args, options);
    const { user } = setup(memory);
    run('capture.correct');
    const query = await screen.findByLabelText('Which memory is wrong?');
    await user.type(query, 'launch draft');
    await user.click(await screen.findByRole('button', { name: 'Show more' }));
    await user.clear(query);
    await user.type(query, 'refund draft');
    await user.click(await screen.findByRole('button', { name: 'Show more' }));
    expect(await screen.findByRole('button', { name: /refund draft 24/ })).toBeInTheDocument();
  });
});

describe('an error of the server', () => {
  it('about a source of the earlier version leads to that source', async () => {
    const memory = fakeMemory({
      [`${VAULT}\n${NOTE}`]: {
        title: 'Launch date',
        lines: [
          '- [decision] The launch is on Thursday #stated (by:alice@1a2b3c4d 2026-12-17) src:[[Gone call]] (2026-12-17)',
        ],
      },
    });
    memory.transport.append = () => {
      const message = 'the line is not valid';
      return Promise.reject(
        new ApiError(422, 'invalid_line', message, {
          error: { code: 'invalid_line', message, reason: 'source not found' },
        }),
      );
    };
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const source = await screen.findByRole('checkbox', { name: /Gone call/ });
    await user.click(source);
    await ready();
    await user.click(save());
    const alert = await screen.findByRole('alert');
    await user.click(within(alert).getByRole('link', { name: 'source not found' }));
    expect(source).toHaveFocus();
    expect(source).toBeInvalid();
    expect(source).toHaveAccessibleDescription('source not found');
  });

  it('that names one of several sources marks that one', async () => {
    const memory = fakeMemory({
      [`${VAULT}\n${NOTE}`]: {
        title: 'Launch date',
        lines: [
          '- [decision] The launch is on Thursday #stated (by:alice@1a2b3c4d 2026-12-17) src:[[Call]] src:[[Call B]] (2026-12-17)',
        ],
      },
    });
    memory.transport.append = () => {
      const message = 'the line is not valid';
      return Promise.reject(
        new ApiError(422, 'invalid_line', message, {
          error: {
            code: 'invalid_line',
            message,
            reason: 'source "Call B" does not name a note under sources/',
          },
        }),
      );
    };
    const { user } = setup(memory);
    run('capture.correct');
    await user.type(await screen.findByLabelText('Which memory is wrong?'), 'thursday');
    await user.click(await screen.findByRole('button', { name: /The launch is on Thursday/ }));
    const [a, b] = await screen.findAllByRole('checkbox');
    if (!a || !b) throw new Error('two sources');
    await user.click(a);
    await user.click(b);
    await ready();
    await user.click(save());
    const alert = await screen.findByRole('alert');
    await user.click(within(alert).getByRole('link', { name: /Call B/ }));
    expect(b).toHaveFocus();
    expect(b).toBeInvalid();
    expect(a).toBeValid();
  });

  it('about a field a correction does not show is said without a link to nowhere', async () => {
    const memory = fakeMemory(SEED);
    memory.transport.append = () =>
      Promise.reject(
        new ApiError(400, 'invalid_argument', 'note is not a path', undefined, 'note'),
      );
    const { user } = setup(memory);
    await draftFriday(user);
    await user.click(save());
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('note is not a path');
    expect(within(alert).queryByRole('link')).not.toBeInTheDocument();
  });

  it('that names a field is linked to the control it is fixed at', async () => {
    const memory = fakeMemory(SEED);
    memory.transport.append = () => {
      const message = 'the line is not valid';
      return Promise.reject(
        new ApiError(400, 'invalid_line', message, {
          error: { code: 'invalid_line', message, reason: 'unsourced: too vague' },
        }),
      );
    };
    const { user } = setup(memory);
    await draftFriday(user);
    await user.click(save());
    const alert = await screen.findByRole('alert');
    await user.click(within(alert).getByRole('link', { name: 'unsourced: too vague' }));
    expect(screen.getByLabelText('Where or when was this said?')).toHaveFocus();
  });

  it('about the source list is not an empty list, and can be tried again', async () => {
    const memory = fakeMemory();
    const get = memory.api.get.bind(memory.api);
    let failing = true;
    memory.api.get = (route, query, options) =>
      failing ? Promise.reject(new ApiError(503, 'refused', 'busy')) : get(route, query, options);
    const { user } = setup(memory);
    run('capture.add');
    await user.click(await screen.findByRole('radio', { name: 'It is written in a source' }));
    expect(screen.queryByText(/No source documents/)).not.toBeInTheDocument();
    failing = false;
    await user.click(await screen.findByRole('button', { name: 'List them again' }));
    expect(await screen.findByLabelText('Source')).toBeInTheDocument();
  });
});

describe('the link of a saved memory', () => {
  it('opens the note afresh, with the write handed over, where it is already shown', async () => {
    const memory = fakeMemory(SEED);
    const seen: Array<{ search: string; state: unknown }> = [];
    const Watch = () => {
      const location = useLocation();
      useEffect(() => {
        seen.push({ search: location.search, state: location.state as unknown });
      }, [location]);
      return null;
    };
    const user = userEvent.setup();
    const path = '/inspect?vault=person%2Falice&note=notes%2Flaunch-date.md';
    render(
      signedIn(
        <>
          <Watch />
          <CaptureHost />
        </>,
        { api: memory.api, transport: memory.transport, session: ALICE, path },
      ),
    );
    await draftFriday(user);
    await user.click(save());
    await user.click(await screen.findByRole('link', { name: 'Open this memory' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    // Left first: the inspector keeps what it read for as long as it shows one note.
    expect(seen.map((l) => l.search)).toEqual([
      expect.stringContaining('note='),
      '',
      expect.stringContaining(`line=${memory.idOf('Friday')}`),
    ]);
    expect(seen.at(-1)?.state).toMatchObject({
      appended: { note: NOTE, written: [{ line_id: memory.idOf('Friday') }] },
    });
  });
});

describe('the page behind a capture', () => {
  it('is read afresh for the link, also from a past date of the same note', async () => {
    const memory = fakeMemory(SEED);
    const note = '/inspect?vault=person%2Falice&note=notes%2Flaunch-date.md';
    const { user, go } = moving(memory, note);
    await draftFriday(user);
    await user.click(save());
    const link = await screen.findByRole('link', { name: 'Open this memory' });
    go(`${note}&as_of=2026-12-01`);
    been.length = 0;
    await user.click(link);
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    // Left first: the inspector keeps what it read over a change of date.
    expect(been).toEqual(['/inspect', `${note}&line=${memory.idOf('Friday')}`]);
  });

  it('stays where the person took it after the write', async () => {
    const memory = fakeMemory(SEED);
    const { user, go } = moving(
      memory,
      '/inspect?vault=person%2Falice&note=notes%2Flaunch-date.md',
    );
    await draftFriday(user);
    await user.click(save());
    await user.click(await screen.findByRole('button', { name: 'Add another' }));
    go('/atlas?as_of=2026-12-01');
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(at()).toBe('/atlas?as_of=2026-12-01');
  });

  it.each(['Done', 'Escape', 'Add another'])(
    'shows the write when it is on the same note and %s ends the capture',
    async (how) => {
      const memory = fakeMemory(SEED);
      const seen: Array<{ search: string; state: unknown }> = [];
      const Watch = () => {
        const location = useLocation();
        useEffect(() => {
          seen.push({ search: location.search, state: location.state as unknown });
        }, [location]);
        return null;
      };
      const user = userEvent.setup();
      render(
        signedIn(
          <>
            <Watch />
            <CaptureHost />
          </>,
          {
            api: memory.api,
            transport: memory.transport,
            session: ALICE,
            path: '/inspect?vault=person%2Falice&note=notes%2Flaunch-date.md',
          },
        ),
      );
      await draftFriday(user);
      await user.click(save());
      await screen.findByRole('dialog', { name: 'Memory saved' });
      if (how === 'Escape') await user.keyboard('{Escape}');
      else await user.click(screen.getByRole('button', { name: how }));
      if (how === 'Add another') {
        await user.click(await screen.findByRole('button', { name: 'Cancel' }));
      }
      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      });
      expect(seen.map((l) => l.search)).toContain('');
      expect(seen.at(-1)?.search).toContain(`line=${memory.idOf('Friday')}`);
      expect(seen.at(-1)?.state).toMatchObject({ appended: { note: NOTE } });
    },
  );
});

describe('cancellation', () => {
  it.each(['Cancel', 'Escape'])('%s writes nothing and ends the write session', async (how) => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await draftFriday(user);
    if (how === 'Escape') await user.keyboard('{Escape}');
    else await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(memory.transport.appends()).toEqual([]);
    expect(memory.lines(VAULT, NOTE)).toEqual([THURSDAY]);
    const of = (op: string) =>
      memory.transport.calls.filter((c) => c.op === op).map((c) => c.session);
    expect(of('close')).toEqual(of('open'));
  });

  it('is offered again once the server refused the write', async () => {
    const memory = fakeMemory(SEED);
    const { user } = setup(memory);
    await draftFriday(user);
    memory.rival(VAULT, NOTE, THURSDAY.replace('Thursday', 'Monday'));
    // The note is read again after the refusal, and its first part takes a while.
    const read = memory.transport.read.bind(memory.transport);
    const signals: Array<AbortSignal | undefined> = [];
    let answer: () => void = () => undefined;
    memory.transport.read = async (args, session, signal) => {
      signals.push(signal);
      await new Promise<void>((resolve) => {
        answer = resolve;
      });
      return { ...(await read(args, session)), truncated: true, next: [401, 800] };
    };
    await user.click(save());
    await waitFor(() => {
      expect(memory.transport.appends()).toHaveLength(1);
      expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();
    });
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
    // Nothing is read on for a capture that is over.
    await act(async () => {
      answer();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(signals.map((signal) => signal?.aborted)).toEqual([true]);
  });

  it('is not offered once the write is on its way', async () => {
    const memory = fakeMemory(SEED);
    const write = memory.transport.append.bind(memory.transport);
    let go: () => void = () => undefined;
    memory.transport.append = async (args, session) => {
      await new Promise<void>((resolve) => {
        go = resolve;
      });
      return write(args, session);
    };
    const { user } = setup(memory);
    await draftFriday(user);
    await user.click(save());
    expect(await screen.findByRole('button', { name: 'Saving' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog', { name: 'Correct a memory' })).toBeInTheDocument();
    go();
    expect(await screen.findByRole('dialog', { name: 'Memory saved' })).toBeInTheDocument();
  });
});

describe('a line already on its way', () => {
  it('is not left behind by an Escape in the same moment', async () => {
    const memory = fakeMemory(SEED);
    const write = memory.transport.append.bind(memory.transport);
    memory.transport.append = (args, session) => {
      // Before React has drawn anything about the send.
      fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
      return write(args, session);
    };
    const { user } = setup(memory);
    await draftFriday(user);
    await user.click(save());
    expect(await screen.findByRole('dialog', { name: 'Memory saved' })).toBeInTheDocument();
  });
});

describe('the frame’s keys', () => {
  it('go quiet as soon as capture is asked for, and come back when it closes', async () => {
    let open = 0;
    const memory = fakeMemory();
    const user = userEvent.setup();
    render(
      signedIn(<CaptureHost />, {
        api: memory.api,
        transport: memory.transport,
        session: ALICE,
        keyboard: {
          characterKeys: true,
          setCharacterKeys: () => undefined,
          overlayOpen: false,
          openKeyboardMap: () => undefined,
          registerOverlay: () => {
            open += 1;
            return () => {
              open -= 1;
            };
          },
        },
      }),
    );
    expect(open).toBe(0);
    run('capture.add');
    // Before the dialog itself, whose code may still be on its way.
    expect(open).toBe(1);
    await screen.findByRole('dialog', { name: 'Add a memory' });
    await user.keyboard('{Escape}');
    expect(open).toBe(0);
  });
});

describe('who may capture', () => {
  it('explains itself at a past date and to a caller that is not a person', async () => {
    const past = setup(fakeMemory(), { path: '/atlas?as_of=2026-12-01' });
    run('capture.add');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Return to Now to write');
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    past.view.unmount();

    const agent = {
      ...ALICE,
      caller: {
        ...ALICE.caller,
        actor: 'agent:helper',
        chain: ['person:alice', 'agent:helper'],
      },
    };
    setup(fakeMemory(), { session: agent });
    run('capture.add');
    expect(await screen.findByRole('dialog')).toHaveTextContent('Only a person signed in');
  });

  it('is asked of the vault a line is in, not of the first one', async () => {
    const memory = fakeMemory({ 'org\nnotes/a.md': { title: 'A', lines: [THURSDAY] } });
    setup(memory);
    const line = { vault: 'org', note: 'notes/a.md', line_id: memory.idOf('Thursday') };
    act(() => {
      requestCapture({ mode: 'correct', line });
    });
    expect(await screen.findByRole('dialog')).toHaveTextContent('You can read this vault');
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
  });

  it('says when no host is mounted to take the request', () => {
    expect(requestCapture()).toBe(false);
  });
});
