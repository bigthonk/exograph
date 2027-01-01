import '../test/classic-atlas';
// The tree "Vaults you can read" under axe-core (WCAG 2.2 A and AA, and Label in Name,
// 2.5.3): every row's accessible name contains what the row shows, in order ("org 3"
// is named "org, 3 notes"), closed or open, with folders partly loaded or not loaded,
// and while a vault loads. jsdom draws nothing, so axe gets a canvas that measures
// text plainly (its icon-ligature check needs one), and colour contrast is left to the
// browser suite.

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SESSION } from '../test/fixtures';
import { AtlasTree } from './AtlasTree';
import { MEMORY_CAP, type VaultState } from './data';
import { makeFixtureWorld } from './fixture';
import { graphClient, renderApp } from './test-helpers';
import { treeRows, vaultRowId } from './tree';

/** A 2D context enough for axe's text checks; the atlas's own canvas gets none. */
function textCanvas() {
  const canvas = { width: 0, height: 0 };
  const context = {
    canvas,
    font: '',
    textAlign: 'left',
    textBaseline: 'top',
    measureText: (text: string) => ({ width: 10 * text.length }),
    fillText: () => undefined,
    clearRect: () => undefined,
    getImageData: (_x: number, _y: number, w: number, h: number) => ({
      data: new Uint8ClampedArray(Math.ceil(w) * Math.ceil(h) * 4).fill(255),
    }),
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(((
    _kind: string,
    options?: { willReadFrequently?: boolean },
  ) => (options?.willReadFrequently ? context : null)) as never);
}

function tree() {
  return screen.getByRole('tree', { name: 'Vaults you can read' });
}

/** axe on the tree: no violation, and Label in Name checked on every row. */
async function expectAccessible(element: Element) {
  const results = await axe.run(element, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] },
    rules: {
      'label-content-name-mismatch': { enabled: true },
      'color-contrast': { enabled: false },
    },
  });
  const found = results.violations.map(
    (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
  );
  expect(found).toEqual([]);
  expect(results.incomplete.map((r) => r.id)).not.toContain('label-content-name-mismatch');
  const checked = results.passes.find((r) => r.id === 'label-content-name-mismatch');
  expect(checked?.nodes).toHaveLength(
    within(element as HTMLElement).getAllByRole('treeitem').length,
  );
}

const world = makeFixtureWorld(SESSION.vaults.read, 60);
const eng = world.vaults.find((v) => v.id === 'eng') ?? { id: 'eng', notes: [] };
const firstNote = eng.notes.find((n) => n.path.includes('/')) ?? eng.notes[0];

beforeEach(() => {
  textCanvas();
  // jsdom loads no Tailwind: the one class that hides text on screen, as the app has it.
  const style = document.createElement('style');
  style.textContent =
    '.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border-width:0}';
  document.head.append(style);
  return () => {
    style.remove();
  };
});

/** A vault listed whole: one folder with its first note. */
function sampleState(): VaultState {
  const note = firstNote;
  return {
    status: 'ready',
    folders: note ? [{ path: 'decisions', notes: [note] }] : [],
    folderIndex: null,
    sources: [],
    edges: [],
    loaded: note ? 1 : 0,
    total: note ? 1 : 0,
    folder: null,
    asOf: null,
    partial: false,
    cut: false,
    error: null,
    notice: null,
  };
}

/** What a row shows: its line, without the description read out after its name. */
function shown(row: HTMLElement | undefined) {
  return row?.firstElementChild?.textContent ?? '';
}

describe('the tree under axe', () => {
  it('names the vault rows with what they show', async () => {
    renderApp(graphClient({ world }), '/atlas');
    await within(await screen.findByRole('tree', { name: 'Vaults you can read' })).findByRole(
      'treeitem',
      { name: /^eng, / },
    );
    const vault = within(tree()).getByRole('treeitem', { name: /^eng, / });
    expect(vault).toHaveAccessibleName(`eng, ${eng.notes.length} notes`);
    expect(shown(vault)).toBe(`eng ${String(eng.notes.length)}`);
    await expectAccessible(tree());
  });

  it('names open vaults and folders with their own rows only, not the rows under them', async () => {
    const user = userEvent.setup();
    renderApp(
      graphClient({ world }),
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote?.path ?? '')}`,
    );
    const note = await within(
      await screen.findByRole('tree', { name: 'Vaults you can read' }),
    ).findByRole('treeitem', { selected: true });
    expect(note).toHaveAttribute('aria-level', '3');
    // Open the other vault too, so two branches are open at once.
    within(tree())
      .getByRole('treeitem', { name: /^shared, / })
      .focus();
    await user.keyboard('{ArrowRight}');
    await waitFor(() => {
      expect(within(tree()).getByRole('treeitem', { name: /^shared, / })).toHaveAttribute(
        'aria-expanded',
        'true',
      );
    });
    await expectAccessible(tree());
  });

  it('names folders partly loaded or not loaded in the order they show it', async () => {
    const big = makeFixtureWorld(SESSION.vaults.read, 5200);
    const huge = big.vaults.find((v) => v.notes.length > MEMORY_CAP);
    if (!huge) throw new Error('the fixture has no vault past the cap');
    renderApp(
      graphClient({ world: big, pageSize: 500 }),
      `/atlas?vault=${encodeURIComponent(huge.id)}`,
    );
    expect(await screen.findByText(/Pick a folder in Filters to draw the rest/)).toBeVisible();
    const unloaded = within(tree()).getAllByRole('treeitem', { name: /, not loaded, / });
    expect(shown(unloaded[0])).toMatch(/^\S+ not loaded [\d,]+$/);
    const cut = within(tree()).getAllByRole('treeitem', { name: /, partial, / });
    expect(shown(cut[0])).toMatch(/^\S+ partial [\d,]+$/);
    await expectAccessible(tree());
  });

  it('lists rows under a vault only when its row says it is open', () => {
    const rows = treeRows({
      vaults: [{ id: 'eng', notes: 0 }],
      states: new Map([['eng', sampleState()]]),
      expanded: new Set([vaultRowId('eng')]),
      asOf: null,
      visible: () => true,
    });
    expect(rows.map((r) => r.id)).toEqual([vaultRowId('eng')]);
    expect(rows[0]?.expanded).toBe(false);
  });

  it('names a vault that is loading with what it shows', async () => {
    const rows = treeRows({
      vaults: [
        { id: 'eng', notes: 3 },
        { id: 'shared', notes: 1 },
      ],
      states: new Map(),
      expanded: new Set([vaultRowId('eng')]),
      asOf: null,
      visible: () => true,
    });
    const noop = () => undefined;
    const { container } = render(
      <AtlasTree
        rows={rows}
        focusId={null}
        selectedKey={null}
        describe={() => null}
        onFocusRow={noop}
        onToggle={noop}
        onOpen={noop}
        onPan={noop}
        focusRequest={0}
      />,
    );
    const busy = within(container).getByRole('treeitem', { name: /^eng, / });
    expect(busy).toHaveAttribute('aria-busy', 'true');
    expect(busy).toHaveAccessibleName('eng, loading…, 3 notes');
    await expectAccessible(within(container).getByRole('tree'));
  });
});
