// Quick capture (issue 375): a person who knows no note syntax records a decision and
// corrects it, sees who and where before saving, and gets a link back. The story is
// synthetic: a launch date that moves from Thursday to Friday.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Session } from '../api/generated';
import { CAPTURE_COMMANDS, CaptureHost, requestCapture } from './capture';
import { ALICE, fakeMemory, signedIn } from './testing';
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
    expect(save()).toHaveAccessibleDescription(
      'Choose a source, or say you are stating it yourself.',
    );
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
    const memory = fakeMemory(SEED);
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
    expect(await screen.findByRole('alert')).toHaveTextContent('not known whether');
    await user.click(save());
    const comparison = await screen.findByRole('region', { name: 'What changed' });
    expect(comparison).toHaveTextContent('already holds what you wrote');
    expect(memory.lines(VAULT, NOTE)).toHaveLength(2);
  });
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

  it('says when no host is mounted to take the request', () => {
    expect(requestCapture()).toBe(false);
  });
});
