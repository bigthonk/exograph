// The text view (issue 423): only the rows in view are in the document, each says where
// it is in the whole list, and the row being read stays put while rows arrive above it.

import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { TextRow } from './text-rows';
import { ROW_HEIGHT, TextView } from './TextView';

const VAULT = 'team/platform';

function rowsOf(notes: number, vaults: string[] = [VAULT]): TextRow[] {
  const rows: TextRow[] = [];
  for (const vault of vaults) {
    rows.push({ id: `v:${vault}`, kind: 'vault', level: 1, text: vault, detail: 'notes', vault });
  }
  rows.push({
    id: `f:${VAULT}`,
    kind: 'folder',
    level: 2,
    text: 'decisions',
    detail: `${String(notes)} notes`,
    vault: VAULT,
  });
  for (let i = 0; i < notes; i++) {
    rows.push({
      id: `n:${String(i)}`,
      kind: 'note',
      level: 3,
      text: `Note ${String(i)}`,
      detail: '4 lines',
      vault: VAULT,
      key: `key-${String(i)}`,
    });
  }
  return rows;
}

function show(rows: TextRow[], selectedKey: string | null = null) {
  const onPickVault = vi.fn();
  const onPickNote = vi.fn();
  const view = (list: TextRow[], selected: string | null) => (
    <TextView
      rows={list}
      selectedKey={selected}
      focusedVault={VAULT}
      onPickVault={onPickVault}
      onPickNote={onPickNote}
    />
  );
  const rendered = render(view(rows, selectedKey));
  const box = screen.getByRole('region', { name: 'Vaults, folders and notes as text' });
  return {
    box,
    onPickVault,
    onPickNote,
    update: (list: TextRow[], selected: string | null = selectedKey) => {
      rendered.rerender(view(list, selected));
    },
    shown: () => within(box).getAllByRole('listitem'),
  };
}

beforeEach(() => {
  // jsdom lays nothing out: the view is ten rows tall here.
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(ROW_HEIGHT * 10);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('the text view', () => {
  it('keeps only the rows in view in the document, and says where each is in the list', () => {
    const rows = rowsOf(2000);
    const { box, shown } = show(rows);
    const first = shown();
    expect(first).toHaveLength(22);
    expect(first[0]).toHaveAttribute('aria-posinset', '1');
    expect(first[0]).toHaveAttribute('aria-setsize', String(rows.length));
    expect(first[0]).toHaveTextContent(VAULT);
    // The list is as tall as every row, so the scroll bar tells the truth.
    expect(box.querySelector('ul')).toHaveStyle({
      height: `${String(rows.length * ROW_HEIGHT)}px`,
    });

    box.scrollTop = ROW_HEIGHT * 1000;
    fireEvent.scroll(box);
    const later = shown();
    expect(later).toHaveLength(34);
    expect(later[0]).toHaveAttribute('aria-posinset', '989');
    expect(later.at(-1)).toHaveAttribute('aria-posinset', '1022');
    expect(later[12]).toHaveTextContent('Note 998');
    expect(later[12]).toHaveStyle({ top: `${String(ROW_HEIGHT * 1000)}px` });
  });

  it('holds the row being read where it is while rows arrive above it', () => {
    const { box, update, shown } = show(rowsOf(500));
    box.scrollTop = ROW_HEIGHT * 100 + 9;
    fireEvent.scroll(box);
    const reading = rowsOf(500)[100];
    // Two vaults are listed above: three rows more.
    update(rowsOf(500, ['org', 'person/ada', VAULT]));
    expect(box.scrollTop).toBe(ROW_HEIGHT * 102 + 9);
    const top = shown().find((li) => li.style.top === `${String(ROW_HEIGHT * 102)}px`);
    expect(top).toHaveTextContent(reading?.text ?? 'none');
    // Rows arriving below change nothing.
    update(rowsOf(900, ['org', 'person/ada', VAULT]));
    expect(box.scrollTop).toBe(ROW_HEIGHT * 102 + 9);
  });

  it('stays where it is when the row being read is gone', () => {
    const { box, update } = show(rowsOf(500));
    box.scrollTop = ROW_HEIGHT * 400;
    fireEvent.scroll(box);
    update(rowsOf(300));
    expect(box.scrollTop).toBe(ROW_HEIGHT * 400);
  });

  it('picks a vault or a note, marks the current ones, and leaves folders as text', () => {
    const { box, onPickVault, onPickNote, update } = show(rowsOf(5), 'key-2');
    const list = within(box);
    fireEvent.click(list.getByRole('button', { name: /team\/platform/ }));
    expect(onPickVault).toHaveBeenCalledWith(VAULT);
    fireEvent.click(list.getByRole('button', { name: /Note 4/ }));
    expect(onPickNote).toHaveBeenCalledWith('key-4');
    expect(list.getByRole('button', { name: /team\/platform/ })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(list.getByRole('button', { name: /Note 2/ })).toHaveAttribute('aria-current', 'true');
    expect(list.getByRole('button', { name: /Note 3/ })).not.toHaveAttribute('aria-current');
    expect(list.queryByRole('button', { name: /decisions/ })).toBeNull();
    expect(list.getByText('decisions')).toBeInTheDocument();
    update(rowsOf(5), 'key-3');
    expect(list.getByRole('button', { name: /Note 3/ })).toHaveAttribute('aria-current', 'true');
    expect(box).toHaveAttribute('tabindex', '0');
  });

  it('shows an empty list as an empty region', () => {
    const { box } = show([]);
    expect(within(box).queryAllByRole('listitem')).toHaveLength(0);
  });
});
