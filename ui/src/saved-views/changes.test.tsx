import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { NO_FILTERS } from '../atlas/model';
import { HOME } from '../atlas/url';
import { withSession } from '../provenance/testing';
import { bookmarks, forget, save } from './bookmarks';
import type { Bookmark } from './bookmarks';
import { SavedViews } from './SavedViews';
import { locOf, Memory, saveView } from './testing';

const A = { vault: 'eng', path: 'decisions/refunds.md' };
const B = { vault: 'shared', path: 'policy.md' };
const D30 = { id: '00000000aa30', text: 'Refunds take 30 days', write_id: 's1.1' };
const D45 = { id: '00000000aa45', text: 'Refunds take 45 days', write_id: 's2.1' };
const POLICY = { id: '00000000bb01', text: 'Two people approve a refund', write_id: 's1.2' };

let memory: Memory;
let user: ReturnType<typeof userEvent.setup>;
const selected = vi.fn();

beforeEach(() => {
  user = userEvent.setup();
  selected.mockClear();
  memory = new Memory();
  memory.vaults = {
    eng: { [A.path]: { title: 'Refund window', lines: [{ ...D30 }] } },
    shared: { [B.path]: { title: 'Approval policy', lines: [{ ...POLICY }] } },
  };
});

/** As the server gives a line that D45 replaced. */
const REPLACED = {
  valid: { from: '2026-11-01', to: '2026-11-10' },
  superseded_by: [locOf(A.vault, A.path, D45.id)],
};

const panel = () => screen.getByRole('region', { name: 'Changes in Launch' });
const ready = () => within(panel()).findByText(/checkpoint of|No checkpoint|cannot be read/);
const names = (list: string) =>
  within(within(panel()).getByRole('list', { name: list }))
    .getAllByRole('button')
    .map((button) => button.textContent);
const press = (name: string) => user.click(within(panel()).getByRole('button', { name }));
const checkpoints = () =>
  Object.keys(localStorage).filter((key) => key.startsWith('exograph.checkpoints.'));

/** Shows the panel in a page of its own, as after a reload, and checks the view. */
async function check(retry = () => undefined) {
  cleanup();
  const view = { loc: HOME, filters: NO_FILTERS, pins: [], centre: null };
  render(
    withSession(
      <SavedViews view={view} categoryVaults={() => []} onSelect={selected} restored ready />,
      memory.client,
      { session: structuredClone(memory.session), retry },
    ),
  );
  await user.click(screen.getByRole('button', { name: 'Changes in Launch' }));
  // The panel is a chunk of its own.
  await screen.findByRole('region', { name: 'Changes in Launch' });
}
async function checked() {
  await check();
  await ready();
}
async function checkpoint() {
  await checked();
  await press('Set checkpoint');
  await within(panel()).findByText('Checkpoint set.');
}

it('shows what is new on every opening until the person moves the checkpoint', async () => {
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checked();
  expect(panel()).toHaveTextContent('No checkpoint yet. This view holds 2 entries in 2 notes.');
  expect(checkpoints()).toEqual([]);
  await press('Set checkpoint');
  expect(panel()).toHaveTextContent(
    /Nothing changed since your checkpoint of .+ Checked 2 entries/,
  );

  memory.note(A.vault, A.path).lines.push(D45);
  const kept = localStorage.getItem(checkpoints()[0] ?? '');
  const write = vi.spyOn(Storage.prototype, 'setItem');
  for (let i = 0; i < 3; i += 1) {
    await checked();
    expect(panel()).toHaveTextContent(/: 1 new\./);
    expect(names('New in this view')).toEqual([D45.text]);
    await press('Check again');
    await ready();
    expect(names('New in this view')).toEqual([D45.text]);
  }
  await user.click(within(panel()).getByRole('button', { name: D45.text }));
  expect(selected).toHaveBeenCalledWith({ ...A, line: D45.id, asOf: null });
  expect(write).not.toHaveBeenCalled();
  expect(localStorage.getItem(checkpoints()[0] ?? '')).toBe(kept);

  await press('Move checkpoint here');
  expect(panel()).toHaveTextContent('Nothing changed since');
  await checked();
  expect(panel()).toHaveTextContent('Nothing changed since');
});

it('reads only when asked', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  const calls = memory.calls.length;
  memory.note(A.vault, A.path).lines.push(D45);
  window.dispatchEvent(new Event('focus'));
  document.dispatchEvent(new Event('visibilitychange'));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(memory.calls).toHaveLength(calls);
  expect(panel()).toHaveTextContent('Nothing changed since');
});

it('shows a late correction with an old date, and the entry it replaces', async () => {
  // The view is of 20 November; the correction is written later, for the 10th.
  await saveView(memory.session, 'Launch', { pins: [A], loc: { asOf: '2026-11-20' } });
  const [first] = memory.note(A.vault, A.path).lines;
  if (!first) throw new Error('no line');
  first.valid = { from: '2026-11-01' };
  await checkpoint();
  first.valid = { from: '2026-11-01', to: '2026-11-10' };
  first.superseded_by = [locOf(A.vault, A.path, D45.id)];
  memory.note(A.vault, A.path).lines.push({
    ...D45,
    text: `${D45.text} [[Refund window#^${D30.id}]]`,
    category: 'supersedes',
    date: '2026-11-10',
    valid: { from: '2026-11-10' },
  });
  await checked();
  expect(panel()).toHaveTextContent(/: 1 new, 1 no longer visible\./);
  expect(names('New in this view')).toEqual([D45.text]);
  expect(names('No longer in this view')).toEqual([D30.text]);
  expect(panel()).toHaveTextContent(
    'Still in its note, but it does not hold on 2026-11-20. A newer line replaces it.',
  );
  expect(within(panel()).getByRole('link', { name: `Newer line for ${D30.text}` })).toHaveAttribute(
    'href',
    `/inspect?vault=eng&note=decisions%2Frefunds.md&line=${D45.id}&as_of=2026-11-20`,
  );
});

it('keeps the title of a line that an entry names within its words', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  // Without the title this would read as a decision to block every deployment.
  const block = { id: '00000000cc01', write_id: 's3.1' };
  const words = 'Block Legacy API deployments';
  memory
    .note(A.vault, A.path)
    .lines.push({ ...block, text: `Block [[Legacy API#^${D30.id}]] deployments` });
  await checked();
  expect(panel()).toHaveTextContent(/: 1 new\./);
  expect(names('New in this view')).toEqual([words]);
  expect(within(panel()).getByRole('link', { name: `Evidence for ${words}` })).toHaveAttribute(
    'href',
    `/inspect?vault=eng&note=decisions%2Frefunds.md&line=${block.id}`,
  );
  expect(panel()).not.toHaveTextContent(D30.id);
  await user.click(within(panel()).getByRole('button', { name: words }));
  expect(selected).toHaveBeenCalledWith({ ...A, line: block.id, asOf: null });
});

it('leaves out only the pointers a correction ends with, which name what it replaces', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  const old = `[[Refund window#^${D30.id}]]`;
  const api = `[[Legacy API#^${POLICY.id}]]`;
  const shown: Array<[category: string, text: string, words: string]> = [
    // A pointer with words after it is part of the sentence, also in a correction.
    ['supersedes', `Block ${api} deployments ${old}`, 'Block Legacy API deployments'],
    ['supersedes', `Block ${api} deployments`, 'Block Legacy API deployments'],
    ['superseded', `Hold ${api} releases ${old}`, 'Hold Legacy API releases'],
    // Every line a correction replaces, as a list at its end.
    ['supersedes', `Refunds take 60 days ${old}, ${api} and ${old}.`, 'Refunds take 60 days'],
    // The word that introduces them is the writer's, and stays (README, Limits).
    ['supersedes', `Refunds take 90 days, replacing ${old}`, 'Refunds take 90 days, replacing'],
    // A correction that is its pointer alone goes by the title of its note.
    ['supersedes', old, 'Refund window'],
    // Any other line replaces nothing, so its last pointer is among its words too.
    ['endorsed', `Checked against ${api}`, 'Checked against Legacy API'],
    ['decision', `Retire ${old}, then ${api}`, 'Retire Refund window, then Legacy API'],
    // The label of a pointer is not the note it names, and no id is shown for it.
    [
      'decision',
      `Keep [[Legacy API#^${POLICY.id}|the old one]] running`,
      'Keep Legacy API running',
    ],
    // A link to a note, and one that names no note, stay as written.
    [
      'decision',
      `See [[Legacy API]] and [[#^${D45.id}]]`,
      `See [[Legacy API]] and [[#^${D45.id}]]`,
    ],
  ];
  const id = (i: number) => `00000000dd${String(i).padStart(2, '0')}`;
  memory
    .note(A.vault, A.path)
    .lines.push(
      ...shown.map(([category, text], i) => ({ id: id(i), write_id: `s4.${i}`, category, text })),
    );
  await checked();
  expect(names('New in this view')).toEqual(shown.map(([, , words]) => words));
  // Each entry's link to its evidence is named by the same words, and opens that line.
  expect(
    within(panel())
      .getAllByRole('link', { name: /^Evidence for / })
      .map((link) => [link.getAttribute('aria-label'), link.getAttribute('href')]),
  ).toEqual(
    shown.map(([, , words], i) => [
      `Evidence for ${words}`,
      `/inspect?vault=eng&note=decisions%2Frefunds.md&line=${id(i)}`,
    ]),
  );
});

it('says how an entry changed: replaced, and its code', async () => {
  const anchor = { anchor: 'code://x', line: 1, basis: 'lines' as const };
  memory.note(A.vault, A.path).lines = [
    D30,
    { ...POLICY, anchors: [{ ...anchor, drift: 'none' as const }] },
  ];
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [
    { ...D30, ...REPLACED },
    { ...POLICY, anchors: [{ ...anchor, drift: 'changed' as const }] },
  ];
  await checked();
  expect(names('Changed')).toEqual([D30.text, POLICY.text]);
  expect(panel()).toHaveTextContent('Refund window. A newer line replaces it.');
  expect(panel()).toHaveTextContent('This code has changed since the version cited.');
});

it('does not call an entry changed when its code can no longer be compared', async () => {
  const code = (drift: 'none' | 'changed' | 'unresolved') => {
    memory.note(A.vault, A.path).lines = [
      { ...D30, anchors: [{ anchor: 'code://x', line: 1, basis: 'lines', drift }] },
    ];
  };
  code('none');
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  code('unresolved');
  await checked();
  expect(panel()).toHaveTextContent(/: 1 with code that could not be compared\./);
  expect(names('Code not compared')).toEqual([D30.text]);
  expect(panel()).toHaveTextContent('Whether it changed is not known.');
  expect(panel()).not.toHaveTextContent(/Nothing changed|\d changed/);

  // Out of sight both times: nothing differs, and nothing is claimed of the code.
  await press('Move checkpoint here');
  expect(panel()).toHaveTextContent('Nothing changed since');
  expect(panel()).toHaveTextContent('1 entry cites code that is not available here');

  code('changed');
  await checked();
  expect(names('Code not compared')).toEqual([D30.text]);
  expect(panel()).not.toHaveTextContent(/\d changed/);
});

it('judges each code anchor of an entry by itself', async () => {
  const code = (...drifts: Array<'none' | 'changed' | 'gone' | 'unresolved'>) => {
    memory.note(A.vault, A.path).lines = [
      {
        ...D30,
        anchors: drifts.map((drift, i) => ({
          anchor: `code://${i}`,
          line: 1,
          basis: 'lines',
          drift,
        })),
      },
    ];
  };
  code('gone', 'none');
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  code('gone', 'unresolved');
  await checked();
  expect(names('Code not compared')).toEqual([D30.text]);
  expect(panel()).not.toHaveTextContent(/\d changed/);

  // The sentence is of the anchor that moved, not of the one that was gone before.
  code('gone', 'changed');
  await checked();
  expect(names('Changed')).toEqual([D30.text]);
  expect(panel()).toHaveTextContent('This code has changed since the version cited.');
  expect(panel()).not.toHaveTextContent('no longer exists');

  code('changed', 'none');
  await checked();
  expect(names('Changed')).toEqual([D30.text]);
  code('none', 'none');
  await checked();
  expect(panel()).toHaveTextContent('Its code now matches the version cited.');

  // One matches again, and nothing is known of the other or it differs still.
  code('changed', 'none');
  await checked();
  await press('Move checkpoint here');
  code('none', 'unresolved');
  await checked();
  expect(names('Changed')).toEqual([D30.text]);
  expect(panel()).toHaveTextContent(
    'Part of its code now matches the version cited. Other code it cites could not be compared.',
  );

  // One matches again, the other is known to differ still.
  code('changed', 'gone');
  await checked();
  await press('Move checkpoint here');
  code('none', 'gone');
  await checked();
  expect(panel()).toHaveTextContent('Part of its code now matches the version cited.');
  expect(panel()).not.toHaveTextContent('could not be compared');

  // Replaced, and its code out of sight: both are said.
  code('gone', 'unresolved');
  const [line] = memory.note(A.vault, A.path).lines;
  if (line) Object.assign(line, REPLACED);
  await checked();
  expect(names('Changed')).toEqual([D30.text]);
  expect(panel()).toHaveTextContent(
    'A newer line replaces it. This code no longer exists in the newest version. Other code it cites could not be compared.',
  );
});

it('does not call a replacement that starts later one of the day of the view', async () => {
  const later = { vault: 'eng', path: 'later.md' };
  const by = { superseded_by: [locOf(later.vault, later.path, D45.id)] };
  const plain = { ...D30, valid: { from: '2026-11-01' } };
  const ending = {
    ...POLICY,
    text: `${POLICY.text} @effective[2026-11-01,2026-12-31)`,
    valid: { from: '2026-11-01', to: '2026-12-31' },
  };
  memory.note(A.vault, A.path).lines = [plain, ending];
  await saveView(memory.session, 'Launch', { pins: [A], loc: { asOf: '2026-11-20' } });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [
    { ...plain, ...by, valid: { from: '2026-11-01', to: '2026-12-01' } },
    { ...ending, ...by },
  ];
  await checked();
  expect(names('Changed')).toEqual([D30.text, POLICY.text]);
  expect(panel()).toHaveTextContent(
    'Current since 2026-11-01. A newer line replaces it from 2026-12-01.',
  );
  // This one has an end of its own, so its record does not say when it is replaced.
  expect(panel()).toHaveTextContent(
    'A newer line is recorded as its replacement. From which day is not known here. Its own dates: 2026-11-01 until 2026-12-31.',
  );
  expect(panel()).not.toHaveTextContent('A newer line replaces it.');
  expect(within(panel()).getAllByRole('link', { name: /^Newer line for/ })).toHaveLength(2);

  // Nothing outside the view is read for it, so nothing there can change the answer.
  expect(memory.calls.some((call) => call.note === later.path)).toBe(false);
  await press('Move checkpoint here');
  await checked();
  expect(panel()).toHaveTextContent('Nothing changed since');
});

it('shows a replacement that took effect since, though nothing was written', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  try {
    vi.setSystemTime(new Date(2026, 11, 26, 12));
    memory.note(A.vault, A.path).lines = [
      { ...D30, ...REPLACED, valid: { from: '2026-11-01', to: '2026-12-28' } },
    ];
    await saveView(memory.session, 'Launch', { pins: [A] });
    await checkpoint();
    vi.setSystemTime(new Date(2026, 11, 28, 12));
    await checked();
    expect(names('Changed')).toEqual([D30.text]);
    expect(panel()).toHaveTextContent('A newer line replaces it.');
  } finally {
    vi.useRealTimers();
  }
});

it('does not change one entry because another is out of reach', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  try {
    // The server's day is one ahead of the browser's.
    vi.setSystemTime(new Date(2026, 11, 26, 12));
    memory.note(A.vault, A.path).lines = [{ ...D30, valid: { from: '2026-12-27' } }];
    memory.note(B.vault, B.path).lines = [{ ...POLICY, written: '2026-12-27' }];
    await saveView(memory.session, 'Launch', { pins: [A, B] });
    await checkpoint();
    memory.session.vaults.read = ['eng'];
    await checked();
    expect(panel()).toHaveTextContent(/: 1 no longer visible\./);
  } finally {
    vi.useRealTimers();
  }
});

it('judges all lines on one day, and none by an end that its replacement may have come before', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  try {
    vi.setSystemTime(new Date(2026, 11, 26, 12));
    const plain = { ...D30, written: '2026-12-26', valid: { from: '2026-11-01' } };
    const ahead = { ...D45, written: '2026-12-27', valid: { from: '2026-11-01' } };
    const ending = {
      ...POLICY,
      ...REPLACED,
      text: `${POLICY.text} @effective[2026-11-01,2026-12-31)`,
      valid: { from: '2026-11-01', to: '2026-12-31' },
    };
    memory.note(A.vault, A.path).lines = [plain, ahead, ending];
    await saveView(memory.session, 'Launch', { pins: [A] });
    await checkpoint();

    // The server's day is one ahead, and both corrections start on it.
    const later = { ...REPLACED, valid: { from: '2026-11-01', to: '2026-12-27' } };
    memory.note(A.vault, A.path).lines = [{ ...plain, ...later }, { ...ahead, ...later }, ending];
    await checked();
    const changed = within(panel()).getByRole('list', { name: 'Changed' });
    expect(within(changed).getAllByText(/A newer line replaces it from 2026-12-27/)).toHaveLength(
      2,
    );
    await press('Move checkpoint here');

    vi.setSystemTime(new Date(2026, 11, 31, 12));
    await checked();
    expect(names('Changed')).toEqual([D30.text, D45.text]);
  } finally {
    vi.useRealTimers();
  }
});

it('names each edited note, also two with one title, and opens it', async () => {
  const other = { vault: 'eng', path: 'old/refunds.md' };
  const notes = memory.vaults['eng'] ?? {};
  notes[other.path] = { title: 'Refund window', lines: [{ ...D45 }] };
  const errors = vi.spyOn(console, 'error');
  await saveView(memory.session, 'Launch', { pins: [A, B, other] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [];
  memory.note(other.vault, other.path).lines = [];
  await checked();
  const links = within(
    within(panel()).getByRole('list', { name: 'Limits of this check' }),
  ).getAllByRole('button', { name: 'Refund window' });
  expect(links).toHaveLength(2);
  for (const link of links) await user.click(link);
  expect(selected.mock.calls).toEqual([
    [{ ...A, line: null, asOf: null }],
    [{ ...other, line: null, asOf: null }],
  ]);
  expect(errors).not.toHaveBeenCalled();
});

it('tells an edited entry and a removed note apart from the rest', async () => {
  memory.note(A.vault, A.path).lines = [D30, POLICY];
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [D45, POLICY];
  delete memory.vaults['shared']?.[B.path];
  await checked();
  expect(panel()).toHaveTextContent(/: 1 new, 2 no longer visible\./);
  expect(panel()).toHaveTextContent('Refund window: 1 entry was edited or removed.');
  expect(panel()).toHaveTextContent(
    '1 entry of 1 note no longer listed. It may have been removed, renamed or moved, or the server may leave it out',
  );
});

it('calls an entry whose vault is closed inaccessible, not removed', async () => {
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checkpoint();
  memory.session.vaults.read = ['eng'];
  await checked();
  expect(panel()).toHaveTextContent('1 entry is in a vault you cannot open now.');
  expect(panel()).toHaveTextContent('That does not mean it was removed.');
  expect(panel()).not.toHaveTextContent(/no longer listed|edited or removed/);
  expect(panel()).not.toHaveTextContent('Nothing changed');
  expect(memory.calls.filter((call) => call.vault === 'shared')).toHaveLength(2);

  // A checkpoint without the vault does not make its entries new when it opens again.
  await press('Move checkpoint here');
  memory.session.vaults.read = ['eng', 'shared'];
  await checked();
  expect(panel()).toHaveTextContent(/: 1 visible since then\./);
  expect(names('Visible since then')).toEqual([POLICY.text]);
  expect(within(panel()).queryByRole('list', { name: 'New in this view' })).toBeNull();
});

it('starts the shell again when access ends while the notes are read', async () => {
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checkpoint();
  const retry = vi.fn();
  memory.before = ({ tool }) => {
    if (tool === 'read')
      memory.session = { ...memory.session, vaults: { read: ['eng'], write: [] } };
  };
  await check(retry);
  await waitFor(() => {
    expect(retry).toHaveBeenCalled();
  });
  expect(panel()).toHaveTextContent('Checking this view…');
});

it('does not take what was not read for removed or unchanged, and sets no checkpoint from it', async () => {
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checkpoint();
  const kept = localStorage.getItem(checkpoints()[0] ?? '');
  memory.before = ({ tool, vault }) => {
    if (tool === 'read' && vault === 'shared') throw new ApiError(500, 'internal', 'Unreadable');
  };
  await checked();
  expect(panel()).toHaveTextContent(/: 1 not checked\./);
  expect(panel()).toHaveTextContent('1 note was not read, or not to the end.');
  expect(panel()).not.toHaveTextContent(/Nothing changed|removed/);
  expect(within(panel()).queryByRole('button', { name: /Move|Set checkpoint/ })).toBeNull();
  expect(localStorage.getItem(checkpoints()[0] ?? '')).toBe(kept);
});

it.each<[string, RegExp, () => void]>([
  [
    'a shortened note',
    /1 note was not read/,
    () => {
      memory.cut.add('read');
    },
  ],
  [
    'a note edited between two spans',
    /1 note was not read/,
    () => {
      memory.span = 1;
      memory.before = ({ tool }) => {
        if (tool === 'read') memory.checksum += '1';
      };
    },
  ],
  [
    'a shortened listing',
    /list of notes could not be read to its end/,
    () => {
      memory.cut.add('graph');
      // The note it leaves out.
      delete memory.vaults['eng']?.[A.path];
    },
  ],
  [
    'a listing refused although the session names the vault',
    /list of notes could not be read to its end/,
    () => {
      memory.before = ({ tool }) => {
        if (tool === 'graph') throw new ApiError(404, 'not_found', 'No vault');
      };
    },
  ],
  [
    'a shortened list of vaults',
    /shortened the list of vaults/,
    () => {
      memory.session.vaults = { read: ['shared'], write: [], cut: true };
    },
  ],
])('does not conclude from %s', async (_, says, happens) => {
  memory.note(A.vault, A.path).lines = [{ ...D30 }, { ...POLICY }];
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  happens();
  await checked();
  expect(panel()).toHaveTextContent(says);
  expect(panel()).toHaveTextContent('2 entries were not checked');
  expect(panel()).not.toHaveTextContent(
    /no longer listed|in a vault you cannot open|Nothing changed/,
  );
  expect(within(panel()).queryByRole('button', { name: /Move|Set checkpoint/ })).toBeNull();
});

it('reads the notes of the checkpoint first when a view has grown past the limit', async () => {
  const notes = memory.vaults['eng'] ?? {};
  await saveView(memory.session, 'Launch', { loc: { vault: 'eng' } });
  await checkpoint();
  // All of them come before it by path.
  for (let i = 0; i < 100; i += 1)
    notes[`a/${i}.md`] = {
      title: `N${i}`,
      lines: [{ id: `${i}`.padStart(12, '0'), text: `L${i}` }],
    };
  await checked();
  expect(panel()).toHaveTextContent(/: 99 new\./);
  expect(panel()).toHaveTextContent('1 note was not read');
  await press('Show all 99');
  expect(names('New in this view')).toHaveLength(99);
});

it('follows pages and spans, and leaves open what lies past the page limit', async () => {
  const notes = memory.vaults['eng'] ?? {};
  for (let i = 0; i < 70; i += 1) notes[`a/${String(i)}.md`] = { title: `Note ${i}`, lines: [] };
  memory.note(A.vault, A.path).lines = [D30, D45, POLICY];
  memory.pageSize = 30;
  memory.span = 2;
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checked();
  expect(panel()).toHaveTextContent('This view holds 3 entries in 1 note.');
  expect(memory.calls.filter((call) => call.tool === 'graph')).toHaveLength(3);
  await press('Set checkpoint');

  memory.pageSize = 1;
  await checked();
  expect(panel()).toHaveTextContent('could be compared, so nothing here is called new.');
  expect(panel()).toHaveTextContent('3 entries were not checked');
  expect(panel()).toHaveTextContent('The list of notes could not be read to its end.');
  expect(panel()).not.toHaveTextContent(/no longer listed|Nothing changed/);
  expect(memory.calls.filter((call) => call.tool === 'graph')).toHaveLength(3 + 64);
});

it('reads a listing again when its cursor expired', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  let once = true;
  memory.before = ({ tool }) => {
    if (tool === 'graph' && once) {
      once = false;
      throw new ApiError(410, 'cursor_expired', 'Expired');
    }
  };
  await checked();
  expect(panel()).toHaveTextContent('This view holds 1 entry in 1 note.');
});

it('offers another try when the server cannot answer, and claims nothing', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.before = ({ tool }) => {
    if (tool === 'read') throw new ApiError(409, 'not_indexed', 'Index is rebuilding');
  };
  await check();
  expect(await within(panel()).findByRole('alert')).toHaveTextContent('not_indexed');
  expect(panel()).not.toHaveTextContent(/Nothing changed|entries/);
  memory.before = () => undefined;
  await press('Try again');
  await ready();
  expect(panel()).toHaveTextContent('Nothing changed since');
});

it('claims nothing when another root answers on the same address', async () => {
  memory.note(A.vault, A.path).lines = [D30, POLICY];
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  // The same path in another root, even with one line of the same words.
  memory.note(A.vault, A.path).lines = [{ ...D30, write_id: 'other.1' }, D45];
  await checked();
  expect(panel()).toHaveTextContent('this address may now serve another root');
  expect(panel()).not.toHaveTextContent(/\d (new|changed|no longer visible)/);
  expect(panel()).not.toHaveTextContent('1 entry was edited or removed');
  expect(names('In this view now')).toEqual([D30.text, D45.text]);
});

it('names another root as a reason when only the write of a line differs', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [{ ...D30, write_id: 'other.1' }];
  await checked();
  expect(panel()).toHaveTextContent('this address may now serve another root');
  expect(names('In this view now')).toEqual([D30.text]);
});

it('starts the shell again when the server begins to shorten the session', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  const retry = vi.fn();
  const { client, session } = memory;
  const short = vi.spyOn(client, 'session').mockResolvedValue({ ...session, cut: true });
  await check(retry);
  await waitFor(() => {
    expect(retry).toHaveBeenCalled();
  });
  expect(panel()).toHaveTextContent('Checking this view…');
  short.mockRestore();
});

it('does not know a root by a line that both hold without a write', async () => {
  const template = { id: '00000000dd01', text: 'Fill in below' };
  memory.note(A.vault, A.path).lines = [template, D30];
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [template, D45];
  await checked();
  expect(panel()).toHaveTextContent('this address may now serve another root');
  expect(panel()).not.toHaveTextContent(/\d (new|changed|no longer visible)/);
});

it('compares hand-written lines by their words, and says so', async () => {
  const [one, two] = [
    { id: '00000000dd01', text: 'Written by hand' },
    { id: '00000000dd02', text: 'Also by hand' },
  ];
  memory.note(A.vault, A.path).lines = [one];
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.note(A.vault, A.path).lines = [one, two];
  await checked();
  expect(names('New in this view')).toEqual([two.text]);
  expect(panel()).toHaveTextContent('recognised by their note and words alone');
});

it('sets no checkpoint of a view without entries', async () => {
  memory.note(A.vault, A.path).lines = [];
  const saved = await saveView(memory.session, 'Launch', { pins: [A] });
  await checked();
  expect(panel()).toHaveTextContent('This view holds no entry now, so no checkpoint can be set.');
  expect(within(panel()).queryByRole('button', { name: 'Set checkpoint' })).toBeNull();

  memory.note(A.vault, A.path).lines = [D30];
  await checkpoint();
  const key = 'exograph.checkpoints.1.' + saved.id;
  const kept = localStorage.getItem(key) ?? '';
  // Stored without a line, or with a time no date can show, it is not used.
  for (const broken of [
    kept.replace(/"notes":.*/, '"notes":{}}'),
    kept.replace(/"at":\d+/, '"at":9007199254740991'),
  ]) {
    localStorage.setItem(key, broken);
    await checked();
    expect(panel()).toHaveTextContent('cannot be read, so nothing was compared.');
  }
});

it('keeps one reader away from the checkpoint of another', async () => {
  const alice = memory.session;
  const { fragment } = await saveView(alice, 'Launch', { pins: [A] });
  await checkpoint();
  const hers = localStorage.getItem(checkpoints()[0] ?? '') ?? '';
  for (const caller of [
    { ...alice.caller, actor: 'person:bob' },
    { ...alice.caller, chain: [...alice.caller.chain, 'agent:helper'] },
  ]) {
    memory.session = { ...alice, caller };
    // The same reference, so that nothing but the reader differs.
    save(memory.session, 'Launch', fragment);
    await checked();
    expect(panel()).toHaveTextContent('No checkpoint yet.');

    // Alice's checkpoint put under this reader's bookmark is not theirs.
    const [own] = bookmarks(memory.session);
    localStorage.setItem('exograph.checkpoints.1.' + (own?.id ?? ''), hers);
    await checked();
    expect(panel()).toHaveTextContent('cannot be read, so nothing was compared.');
  }
  memory.session = alice;
  await checked();
  expect(panel()).toHaveTextContent('Nothing changed since');
});

it('resets on request, and with the bookmark', async () => {
  const saved = await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  await press('Remove checkpoint');
  expect(checkpoints()).toEqual([]);
  expect(panel()).toHaveTextContent('No checkpoint yet.');
  expect(within(panel()).getByRole('button', { name: 'Check again' })).toHaveFocus();
  await press('Set checkpoint');
  expect(checkpoints()).toEqual(['exograph.checkpoints.1.' + saved.id]);
  await user.click(screen.getByRole('button', { name: 'Remove Launch' }));
  expect(checkpoints()).toEqual([]);
  expect(screen.queryByRole('region', { name: 'Changes in Launch' })).toBeNull();
});

it('resets while the server cannot answer', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  memory.before = ({ tool }) => {
    if (tool === 'read') throw new ApiError(409, 'not_indexed', 'Index is rebuilding');
  };
  await check();
  await within(panel()).findByRole('alert');
  await press('Remove checkpoint');
  expect(checkpoints()).toEqual([]);
  expect(panel()).toHaveTextContent('Checkpoint removed.');
  expect(within(panel()).queryByRole('button', { name: 'Remove checkpoint' })).toBeNull();
  expect(panel()).toHaveFocus();
  expect(within(panel()).getByRole('alert')).toHaveTextContent('not_indexed');
});

it('leaves the checkpoint of another tab in place', async () => {
  const saved = await saveView(memory.session, 'Launch', { pins: [A] });
  await checkpoint();
  const key = checkpoints()[0] ?? '';
  const later = (localStorage.getItem(key) ?? '').replace(/"at":\d+/, '"at":1');
  localStorage.setItem(key, later);
  await press('Move checkpoint here');
  expect(within(panel()).getByRole('alert')).toHaveTextContent('changed in another tab');
  expect(localStorage.getItem(key)).toBe(later);
  await press('Remove checkpoint');
  expect(within(panel()).getByRole('alert')).toHaveTextContent('Check again before you remove it');
  expect(localStorage.getItem(key)).toBe(later);
  forget(memory.session, saved.id);
  await press('Move checkpoint here');
  expect(within(panel()).getByRole('alert')).toHaveTextContent('removed in another tab');
  expect(checkpoints()).toEqual([]);
});

it('stores a time and digests, and no word, title, path, vault, line id or name', async () => {
  await saveView(memory.session, 'Launch', { pins: [A, B] });
  await checkpoint();
  const [key = ''] = checkpoints();
  const text = localStorage.getItem(key) ?? '';
  expect(key).toMatch(/^exograph\.checkpoints\.1\.[a-f0-9-]{36}$/);
  const secrets = [
    ...Object.entries(memory.vaults).flatMap(([vault, notes]) => [vault, ...Object.keys(notes)]),
    'Refund',
    'Approval',
    D30.id,
    POLICY.id,
    's1.',
    'alice',
    'person',
    'Launch',
  ];
  for (const secret of secrets) expect(text).not.toContain(secret);
  // Nothing but the four field names, the time and hex digests.
  expect(text.replace(/"(reader|at|open|notes)"/g, '').replace(/"[a-f0-9.]*"/g, '')).toMatch(
    /^[{}[\]:,\d]+$/,
  );
});

it('does not take a damaged checkpoint for none', async () => {
  const saved = await saveView(memory.session, 'Launch', { pins: [A] });
  localStorage.setItem('exograph.checkpoints.1.' + saved.id, '{"reader":');
  await checked();
  expect(panel()).toHaveTextContent('cannot be read, so nothing was compared.');
  await press('Remove checkpoint');
  expect(checkpoints()).toEqual([]);
});

it('says so when the browser stores nothing', async () => {
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checked();
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('Full', 'QuotaExceededError');
  });
  await press('Set checkpoint');
  expect(within(panel()).getByRole('alert')).toHaveTextContent('did not store the checkpoint');
  expect(panel()).toHaveTextContent('No checkpoint yet.');
});

it('without pins, covers the notes the filters show, and keeps a filter nothing matches', async () => {
  const notes = memory.vaults['eng'] ?? {};
  notes['decisions/fees.md'] = {
    title: 'Fees',
    lines: [
      { id: '00000000cc01', text: 'Fees stay' },
      { id: '00000000cc02', text: 'Fees were seen', category: 'fact' },
    ],
  };
  notes['log/day.md'] = { title: 'Day', lines: [{ id: '00000000cc03', text: 'Elsewhere' }] };
  await saveView(memory.session, 'Launch', {
    loc: { vault: 'eng' },
    filters: { categories: new Set(['decision']), folder: 'decisions' },
  });
  await checked();
  expect(panel()).toHaveTextContent('This view holds 2 entries in 2 notes.');
  expect(memory.calls.some((call) => call.note === 'log/day.md')).toBe(false);
  await press('Set checkpoint');

  for (const { lines } of Object.values(notes)) for (const line of lines) line.category = 'fact';
  await checked();
  expect(panel()).toHaveTextContent(/: 2 no longer visible\./);
  expect(names('No longer in this view')).toHaveLength(2);
  expect(panel()).toHaveTextContent('the filters of this view leave it out');
});

it('sets no checkpoint of a view with more notes than it reads', async () => {
  const notes = memory.vaults['eng'] ?? {};
  for (let i = 0; i < 100; i += 1)
    notes[`n/${i}.md`] = {
      title: `N${i}`,
      lines: [{ id: `${i}`.padStart(12, '0'), text: `L${i}` }],
    };
  await saveView(memory.session, 'Launch', { loc: { vault: 'eng' } });
  await checked();
  expect(panel()).toHaveTextContent('1 note was not read');
  expect(panel()).toHaveTextContent('A checkpoint needs the whole view, up to 100 notes');
  expect(within(panel()).queryByRole('button', { name: 'Set checkpoint' })).toBeNull();
});

it('says when a view holds more entries than a checkpoint', async () => {
  memory.note(A.vault, A.path).lines = Array.from({ length: 2001 }, (_, i) => ({
    id: `${i}`.padStart(12, '0'),
    text: `L${i}`,
  }));
  memory.span = 1000;
  await saveView(memory.session, 'Launch', { pins: [A] });
  await checked();
  expect(panel()).toHaveTextContent('This view holds more than 2,000 entries.');
  expect(within(panel()).queryByRole('button', { name: 'Set checkpoint' })).toBeNull();
});

it('has nothing to set when the vault of the view is closed', async () => {
  await saveView(memory.session, 'Launch', { loc: { vault: 'shared' } });
  memory.session.vaults.read = ['eng'];
  await checked();
  expect(panel()).toHaveTextContent('This view is of a vault you cannot open now.');
  expect(within(panel()).queryByRole('button', { name: 'Set checkpoint' })).toBeNull();
  expect(memory.calls.some((call) => call.vault === 'shared')).toBe(false);
  const kept: Bookmark[] = bookmarks(memory.session);
  expect(kept).toHaveLength(1);
});
