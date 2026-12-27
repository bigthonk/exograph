import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { ANCHOR, CURSOR, obsLine } from '../../provenance/testing';
import { SESSION, TODAY, VAULT, World } from '../../recap/review/testing';
import { ThemeProvider } from '../../theme/theme';
import { handoff } from './handoff-text';
import { shareReader } from './read';
import { SharePanel } from './SharePanel';

const path = 'plans/private-log.md';
const period = { before: '2026-12-20', after: TODAY, label: 'This week' };
const source = 'sources/private-会議.md';
const words = 'Rehearse on the tablet 🦆';
const text = `- [next] ${words}\u202E [[Nested#^abc123456def]] ${ANCHOR} #stated (by:scout@abcdef12 2026-12-22) src:[[${source}]] p.42`;

async function chooseNote() {
  const user = userEvent.setup();
  const world = new World();
  world.notes = [{ vault: VAULT, path, since: TODAY, text }];
  world.changeText = (read) => ({
    ...read,
    lines: [
      obsLine({
        loc: {
          vault: VAULT,
          note: path,
          lines: [1, 1],
          line_id: 'abc123456abc',
          checksum: 'canary',
        },
        category: 'next',
        valid: { from: TODAY },
        author: CURSOR,
        sources: [{ target: source, resolved: true, at: 'p.42' }],
        anchors: [{ anchor: ANCHOR, drift: 'none', basis: 'symbol', line: 1 }],
      }),
    ],
  });
  const panel = (folder: string | null) => (
    <ThemeProvider>
      <SharePanel
        session={SESSION}
        period={period}
        read={shareReader(world.api, [{ vault: VAULT, folder }])}
        onClose={() => undefined}
      />
    </ThemeProvider>
  );
  const view = render(panel('plans'));
  await user.click(await screen.findByRole('button', { name: 'Prepare a text copy' }));
  expect(screen.getByRole('heading', { name: 'Prepare a text handoff' })).toHaveFocus();
  await user.selectOptions(screen.getByRole('combobox'), `${VAULT}/${path}`);
  return { user, world, move: () => view.rerender(panel('other')) };
}

async function open() {
  const panel = await chooseNote();
  await panel.user.click(screen.getByRole('button', { name: 'Preview handoff' }));
  await screen.findByText(/Final handoff/);
  return panel;
}

const copy = () => screen.getByRole('button', { name: 'Copy handoff' });
const preview = () => screen.getByLabelText('Exact text to copy').textContent;

it('drops every link to shared evidence and keeps only data about what remains', () => {
  const shared = 'Source · ' + source;
  const code = 'Code · ' + ANCHOR;
  const claim = { words, by: 'agent:scout', citations: [shared], unavailable: false };
  const draft = {
    day: TODAY,
    checksum: 'private-checksum',
    claims: [claim, { ...claim, citations: [shared, code] }, claim],
  };
  const full = handoff(draft, new Set(), true);
  expect(full.text.match(/\[1\]/g)).toHaveLength(4);
  expect(full.count).toBe(2);
  const kept = handoff(draft, new Set([shared]), false);
  expect(kept.unsupported).toEqual([1, 3]);
  expect(kept.text).toContain(`2. ${words} · Some evidence omitted · [1]`);
  expect(kept.text).toContain(`[1] ${code}`);
  expect(kept.sources).toBe(0);
  expect(JSON.stringify(kept)).not.toMatch(/private|scout|Source ·|\[2\]/);
});

it('copies exactly the visible UTF-8 text and rebuilds citations and counts after each exclusion', async () => {
  const { user } = await open();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  expect(preview()).toContain(words);
  expect(preview()).toContain('\\u202e');
  expect(preview()).not.toContain('\u202e');
  expect(preview()).toContain(`${source} · page 42`);
  expect(preview()).toContain(ANCHOR);
  expect(preview()).toContain('agent:cursor-ada');
  expect(preview()).not.toMatch(/private-log|canary|abc123456|Nested|scout/);
  await user.click(copy());
  expect(write).toHaveBeenLastCalledWith(preview());
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  expect(preview()).not.toMatch(/private|page 42|cursor|ada|\[2\]/);
  expect(preview()).toContain('Some evidence omitted · [1]');
  expect(preview()).toContain(`[1] Code · ${ANCHOR}`);
  expect(screen.queryByRole('alert')).toBeNull();
  await user.click(screen.getByRole('checkbox', { name: /code:\/\// }));
  expect(screen.getByRole('alert')).toHaveTextContent('Observation 1 is unsupported');
  const last = preview();
  expect(last).toContain('No citation included');
  expect(last).toContain('Evidence omitted');
  expect(last).not.toMatch(/\[1\]|code:|private|cursor|ada|canary|page 42/);
  const bytes = new TextEncoder().encode(last);
  expect(screen.getByText(new RegExp(`${bytes.length} bytes`))).toBeVisible();
  await user.click(copy());
  expect(write).toHaveBeenCalledTimes(2);
  expect(new TextEncoder().encode(await navigator.clipboard.readText())).toEqual(bytes);
});

it('explains an incomplete initial read without offering a copy', async () => {
  const { user, world } = await chooseNote();
  world.changeText = (answer) => ({ ...answer, cut: true });
  await user.click(screen.getByRole('button', { name: 'Preview handoff' }));
  expect(screen.getByRole('status')).toHaveTextContent('could not be checked for a preview');
  expect(screen.queryByRole('button', { name: 'Copy handoff' })).toBeNull();
  expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
});

async function openPair(second: 'shared' | 'unresolved' | 'uncited' = 'shared') {
  const { user, world } = await chooseNote();
  world.change = (graph) => {
    for (const folder of graph.vaults[0]?.folders ?? []) {
      for (const note of folder.notes) {
        note.lines = 2;
        note.valid_lines *= 2;
      }
    }
    return graph;
  };
  const first = world.changeText;
  world.changeText = (read) => {
    const result = first(read);
    const target = second === 'shared' ? source : 'sources/missing.md';
    result.text += '\n- [next] Check the volume #stated';
    if (second !== 'uncited') result.text += ` src:[[${target}]] p.42`;
    result.lines?.push(
      obsLine({
        loc: { vault: VAULT, note: path, lines: [2, 2], checksum: 'canary' },
        category: 'next',
        valid: { from: TODAY },
        sources:
          second === 'uncited' ? [] : [{ target, resolved: second === 'shared', at: 'p.42' }],
      }),
    );
    return result;
  };
  await user.click(screen.getByRole('button', { name: 'Preview handoff' }));
  await screen.findByText(/Final handoff/);
  return { user, world };
}

const omit = () => screen.getByRole('button', { name: 'Omit unsupported observations' });
const review = () => screen.getByRole('button', { name: 'Review omissions' });
const apply = () => screen.getByRole('button', { name: 'Apply changes' });
const editor = () => within(screen.getByRole('group', { name: 'Keep in the handoff' }));

it('reviews a shared omission by keyboard and copies only the remaining qualified observation', async () => {
  const { user } = await openPair();
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  expect(preview()).toMatch(/Rehearse .*Some evidence omitted .*\[1\]/);
  review().focus();
  await user.keyboard('{Enter}');
  const first = editor().getByRole('checkbox', { name: /Rehearse/ });
  expect(screen.getByRole('checkbox', { name: /Rehearse/ })).toBe(first);
  expect(first).toHaveFocus();
  expect(first).toHaveAccessibleName(/Some evidence omitted/);
  expect(copy()).toBeDisabled();
  await user.keyboard(' ');
  expect(first).not.toBeChecked();
  const expected = [
    `Project handoff · selected observations as of ${TODAY}`,
    'A copy grants no access. References may be unavailable.',
    '',
    '1. next · stated · Check the volume · Evidence omitted · No citation included',
  ].join('\n');
  const bytes = new TextEncoder().encode(expected);
  expect(preview()).toBe(expected);
  expect(screen.getByText(/Observations 1 · Sources 0 · Code references 0/)).toHaveTextContent(
    `${bytes.length} bytes`,
  );
  await user.tab();
  expect(
    editor().getByRole('checkbox', { name: /Check the volume.*Evidence omitted/ }),
  ).toHaveFocus();
  await user.tab();
  expect(apply()).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(screen.getByRole('heading', { name: 'Final handoff' })).toHaveFocus();
  expect(screen.getByRole('checkbox', { name: /private-会議/ })).not.toBeChecked();
  expect(screen.queryByRole('checkbox', { name: /code:\/\// })).toBeNull();
  expect(preview()).toBe(expected);
  await user.click(copy());
  expect(new TextEncoder().encode(await navigator.clipboard.readText())).toEqual(bytes);
});

it('cancels an unchanged review and copies the partial label with its remaining reference', async () => {
  const { user } = await openPair();
  await user.click(screen.getByRole('checkbox', { name: /Check the volume/ }));
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  const before = preview();
  await user.click(review());
  await user.click(screen.getByRole('button', { name: 'Cancel changes' }));
  expect(preview()).toBe(before);
  expect(before).toContain(`Some evidence omitted · [1]\n\n[1] Code · ${ANCHOR}`);
  expect(before).not.toMatch(/private|会議|page 42|volume|cursor|By /);
  await user.click(copy());
  const utf8 = new TextEncoder();
  expect(utf8.encode(await navigator.clipboard.readText())).toEqual(utf8.encode(before));
});

it('cancels removal of the last observation without changing selections, exclusions or the clipboard', async () => {
  const { user } = await openPair();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  await user.click(screen.getByRole('checkbox', { name: /Check the volume/ }));
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  const before = preview();
  expect(before).toContain('Some evidence omitted');
  await user.click(review());
  expect(editor().getAllByRole('checkbox')).toHaveLength(1);
  await user.click(editor().getByRole('checkbox'));
  expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
  expect(screen.getByText(/Observations 0 · Sources 0 · Code references 0/)).toHaveTextContent(
    '0 bytes',
  );
  await user.click(screen.getByRole('button', { name: 'Cancel changes' }));
  expect(preview()).toBe(before);
  expect(write).not.toHaveBeenCalled();
  expect(screen.getByRole('checkbox', { name: /Attribution/ })).not.toBeChecked();
  expect(screen.getByRole('checkbox', { name: /Check the volume/ })).not.toBeChecked();
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  expect(preview()).not.toMatch(/evidence omitted/i);
  expect(screen.queryByRole('button', { name: 'Review omissions' })).toBeNull();
});

it('keeps a hidden source excluded after removing and reselecting its last observation', async () => {
  const { user } = await open();
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  await user.click(review());
  await user.click(editor().getByRole('checkbox'));
  await user.click(apply());
  expect(copy()).toBeDisabled();
  await user.click(screen.getByRole('checkbox', { name: /Rehearse/ }));
  expect(preview()).not.toMatch(/private|page 42/);
  expect(preview()).toContain('Some evidence omitted · [1]');
  await user.click(screen.getByRole('checkbox', { name: /code:\/\// }));
  expect(preview()).toContain('Evidence omitted · No citation included');
  expect(preview()).not.toContain('Some evidence omitted');
});

it.each(['words', 'citation'] as const)(
  'discards applied edits on stale %s without restoring sources',
  async (kind) => {
    const { user, world } = await openPair();
    const write = vi.spyOn(navigator.clipboard, 'writeText');
    await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
    await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
    await user.click(review());
    await user.click(editor().getByRole('checkbox', { name: /Check the volume/ }));
    await user.click(apply());
    expect(preview()).toContain('Some evidence omitted · [1]');
    expect(preview()).not.toMatch(/private|volume|cursor/);
    const before = world.changeText;
    world.changeText = (read) => {
      const result = before(read);
      if (kind === 'words') result.text = result.text.replace(words, 'New rehearsal');
      else
        result.lines?.[0]?.sources.forEach((ref) => {
          ref.at = 'p.43';
        });
      return result;
    };
    await user.click(copy());
    expect(write).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Preview handoff' }));
    expect(screen.getByRole('status')).toHaveTextContent('All references start unchecked');
    expect(preview()).toContain('Check the volume');
    expect(preview()).not.toMatch(/private|code:|page 4|cursor|By /);
    expect(preview().match(/Evidence omitted/g)).toHaveLength(2);
  },
);

it('lists both affected observations when they lose their shared citation', async () => {
  const { user } = await openPair();
  await user.click(await screen.findByRole('checkbox', { name: /code:\/\// }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  expect(screen.getByRole('alert')).toHaveTextContent('Observations 1, 2 are unsupported');
  expect(preview().match(/Evidence omitted/g)).toHaveLength(2);
  omit().focus();
  await user.keyboard('{Enter}');
  expect(screen.getByRole('heading', { name: 'Final handoff' })).toHaveFocus();
  expect(screen.getByRole('status')).toHaveTextContent('Unsupported observations omitted');
  expect(copy()).toBeDisabled();
  expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('keeps a backup citation, restores shared support and omits only affected observations', async () => {
  const { user } = await openPair();
  const shared = screen.getByRole('checkbox', { name: /private-会議/ });
  const second = screen.getByRole('checkbox', { name: /Check the volume/ });
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  expect(screen.getByText('Citations kept 2 · removed 0')).toBeVisible();
  await user.click(shared);
  expect(screen.getByText('Citations kept 1 · removed 1')).toBeVisible();
  expect(screen.getByText('Citations kept 0 · removed 1')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('Observation 2 is unsupported');
  expect(preview()).toMatch(/Check the volume .*Evidence omitted/);
  expect(preview()).not.toMatch(/private|会議|page 42|cursor|ada|By |\[2\]/);
  await user.click(shared);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(preview()).not.toContain('Evidence omitted');
  await user.click(shared);
  await user.click(omit());
  expect(second).not.toBeChecked();
  expect(preview()).toContain(words);
  expect(preview()).toContain('Some evidence omitted · [1]');
  expect(preview()).toContain(`[1] Code · ${ANCHOR}`);
  expect(preview()).not.toMatch(/volume|Evidence omitted|private|By /);
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe(preview());

  await user.click(second);
  await user.click(screen.getByRole('checkbox', { name: /Rehearse/ }));
  expect(screen.getByRole('alert')).toHaveTextContent('Observation 1 is unsupported');
  await user.click(omit());
  expect(copy()).toBeDisabled();
});

it.each([
  ['unresolved', 'Evidence unavailable'],
  ['uncited', 'No citation recorded'],
] as const)('keeps an %s observation when omitting unsupported ones', async (kind, summary) => {
  const { user } = await openPair(kind);
  await user.click(screen.getByRole('checkbox', { name: /code:\/\// }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  expect(screen.getByRole('alert')).toHaveTextContent('Observation 1 is unsupported');
  await user.click(omit());
  expect(screen.getByRole('checkbox', { name: /Check the volume/ })).toBeChecked();
  expect(screen.getByText(summary)).toBeVisible();
  expect(preview()).toContain(summary);
  expect(preview()).not.toMatch(/Evidence omitted|private|scout|missing.md|Rehearse/);
});

it('does not report a change when the server could not be reached to check the copy', async () => {
  const { user, world } = await open();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  world.broken = new Error('offline');
  await user.click(copy());
  expect(write).not.toHaveBeenCalled();
  expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
  expect(screen.getByText(/Your notes and your access could not be checked/)).toBeVisible();
  expect(screen.queryAllByText(/Your notes or your access changed/)).toHaveLength(0);
});

it('keeps the filtered preview available for manual copying if the clipboard refuses', async () => {
  const { user } = await open();
  await user.click(screen.getByRole('checkbox', { name: /Attribution/ }));
  await user.click(screen.getByRole('checkbox', { name: /private-会議/ }));
  await user.click(screen.getByRole('checkbox', { name: /code:\/\// }));
  const before = preview();
  expect(before).toContain('Evidence omitted');
  expect(before).not.toMatch(/private|会議|page 42|cursor|ada|code:|By /);
  const write = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error());
  await user.click(copy());
  expect(write).toHaveBeenCalledWith(before);
  expect(screen.getByRole('status')).toHaveTextContent('copy it by hand');
  expect(preview()).toBe(before);
});

it('refuses a copy after revocation', async () => {
  const { user, world } = await open();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  world.revoke(VAULT);
  await user.click(copy());
  expect(write).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain(words);
  expect(screen.queryByRole('button', { name: 'Copy handoff' })).toBeNull();
});

it('drops a pending copy and every private field when the project changes', async () => {
  const { user, world, move } = await open();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.spyOn(world.api, 'session').mockImplementationOnce(async () => {
    await held;
    return SESSION;
  });
  await user.click(copy());
  expect(copy()).toBeDisabled();
  move();
  await act(async () => {
    release();
    await held;
  });
  expect(document.body.textContent).not.toContain(words);
  expect(screen.queryByRole('button', { name: 'Copy handoff' })).toBeNull();
  expect(write).not.toHaveBeenCalled();
});

it('does not leave orphaned evidence or copy an empty handoff', async () => {
  const { user } = await open();
  await user.click(screen.getByRole('checkbox', { name: /Rehearse/ }));
  expect(copy()).toBeDisabled();
  expect(document.body.textContent).not.toContain(source);
  expect(document.body.textContent).not.toContain(ANCHOR);
  expect(screen.getByText(/Sources 0 · Code references 0/)).toBeVisible();
});

it.each(['source removed', 'partial read', 'nested token', 'changed words'] as const)(
  'discards a stale preview on a fresh read with %s',
  async (reason) => {
    const { user, world } = await open();
    const write = vi.spyOn(navigator.clipboard, 'writeText');
    const before = world.changeText;
    world.changeText = (answer) => {
      const result = before(answer);
      switch (reason) {
        case 'source removed':
          result.lines?.forEach((line) =>
            line.sources.forEach((ref) => {
              ref.resolved = false;
            }),
          );
          break;
        case 'partial read':
          result.cut = true;
          break;
        case 'nested token':
          result.text += ' [[outer [[inner]] secret]]';
          break;
        case 'changed words':
          result.text += ' amended';
          break;
      }
      return result;
    };
    await user.click(copy());
    expect(write).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Exact text to copy')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('Nothing was copied');
    if (reason === 'source removed') {
      await user.click(screen.getByRole('button', { name: 'Preview handoff' }));
      expect(preview()).toContain('Some evidence unavailable');
      expect(preview()).not.toContain(source);
      await user.click(screen.getByRole('checkbox', { name: /code:\/\// }));
      expect(
        screen.getByText('Citations kept 0 · removed 1 · Some evidence unavailable'),
      ).toBeVisible();
      expect(preview()).toContain(
        'Evidence omitted · No citation included · Some evidence unavailable',
      );
      expect(preview()).not.toMatch(/private|code:|page 42/);
      await user.click(omit());
      expect(copy()).toBeDisabled();
    }
  },
);
