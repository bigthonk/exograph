// The panel of the selected note. What it shows is tested on the page (*.e2e.test.tsx).

import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';

import type { PlacedNote } from './layout';
import { NotePanel } from './NotePanel';

const none = () => undefined;

function placed(path: string, title: string): PlacedNote {
  return {
    key: `org/${path}`,
    note: {
      vault: 'org',
      path,
      title,
      lines: 0,
      prov: { stated: 0, inferred: 0, hunch: 0, none: 0 },
      kinds: { human: 0, ai: 0 },
      categories: [],
    },
  } as unknown as PlacedNote;
}

it('starts another note at its top, and leaves the same note where it was scrolled', () => {
  const panel = (note: PlacedNote, neighbourhood = false) => (
    <NotePanel
      note={note}
      lineFocused={false}
      asOf={null}
      canWrite
      relations={[]}
      lineMarks={null}
      drift={[]}
      neighbourhood={neighbourhood}
      onOpen={none}
      onNeighbourhood={none}
      onNewObservation={none}
      onSelect={none}
      onClose={none}
    />
  );
  const { rerender } = render(panel(placed('a.md', 'First')));
  const box = screen.getByRole('complementary', { name: 'First' });
  // On a phone the panel scrolls, in a wider window its contents do.
  const contents = box.querySelector('dl')?.parentElement;
  if (!contents) throw new Error('no contents');
  const at = () => [box.scrollTop, contents.scrollTop];
  box.scrollTop = 120;
  contents.scrollTop = 90;
  // Read again: the same note in a new object.
  rerender(panel(placed('a.md', 'First'), true));
  expect(at()).toEqual([120, 90]);
  rerender(panel(placed('b.md', 'Second')));
  expect(screen.getByRole('complementary', { name: 'Second' })).toBe(box);
  expect(at()).toEqual([0, 0]);
});
