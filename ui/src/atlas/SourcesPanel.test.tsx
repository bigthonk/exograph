import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';

import type { SourceEntry } from './model';
import { SourcesPanel } from './SourcesPanel';

const source = (n: number): SourceEntry => ({
  key: `org/sources/${n}.md`,
  vault: 'org',
  path: `sources/${n}.md`,
  title: `Log ${n}`,
  citations: [],
});

const panel = (sources: SourceEntry[]) => (
  <MemoryRouter>
    <SourcesPanel
      id="sources"
      sources={sources}
      chosen="org/sources/2.md"
      asOf={null}
      notice={null}
      onChoose={() => undefined}
      onSelectNote={() => undefined}
    />
  </MemoryRouter>
);

const own = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
afterEach(() => {
  if (own) Object.defineProperty(Element.prototype, 'scrollIntoView', own);
  else Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
});

it('brings the chosen source into view once its row is listed', () => {
  const seen: string[] = [];
  Element.prototype.scrollIntoView = vi.fn(function (this: Element) {
    seen.push(this.textContent);
  });
  // The address names the source before the listing that has it.
  const { rerender } = render(panel([]));
  expect(seen).toEqual([]);
  rerender(panel([source(1), source(2)]));
  expect(seen).toHaveLength(1);
  expect(seen[0]).toContain('Log 2');
  // A listing read again leaves the list where the person scrolled it.
  rerender(panel([source(1), source(2), source(3)]));
  expect(seen).toHaveLength(1);
});
