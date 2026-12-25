// The overlay and the engine under it, together in AtlasCanvas: a link that a write's
// evidence has drawn is counted by growth and not drawn a second time.

import type { ReactNode } from 'react';
import { act, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { SessionProvider } from '../../app/session';
import { useSession } from '../../app/session-context';
import { publishLiveEvent } from '../../live/bus';
import { fakeClient, SESSION } from '../../test/fixtures';
import { ThemeProvider } from '../../theme/theme';
import { AtlasCanvas } from '../AtlasCanvas';
import * as growth from '../growth';
import { forgetEvidence } from '../live/evidence';
import type { Scene } from '../model';
import { recordingContext, withPath2D } from '../test-helpers';
import { edge, mapOf, memoryApi, NO_FILTERS, REINFORCED, VAULT, write, WRITER } from './testing';

const NOTES = ['pump.md', 'digest.md', 'scout.md', 'beds.md'];
const noop = () => undefined;

beforeEach(() => {
  forgetEvidence();
  withPath2D();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(recordingContext().ctx);
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 800, 600));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** The page draws no map before the session is known. */
function SignedIn({ children }: { children: ReactNode }) {
  return useSession().state.status === 'ready' ? children : null;
}

function open(live: boolean) {
  const { api, state } = memoryApi(REINFORCED);
  // The digest's line was written after its writer had read the notes on beds.
  state.links = [
    {
      kind: 'evidence',
      from: { vault: VAULT, note: 'digest.md', checksum: '', line_id: 'd19e57000001' },
      to: { vault: VAULT, note: 'beds.md', checksum: '' },
      depth: 1,
    },
  ];
  const client = { ...fakeClient({}, SESSION), call: api.call };
  const page = (scene: Scene) => (
    <ThemeProvider>
      <SessionProvider client={client}>
        <MemoryRouter>
          <SignedIn>
            <AtlasCanvas
              live={live}
              scene={scene}
              selected={null}
              focusedVault={null}
              completeVaults={new Set([VAULT])}
              neighbourhood={null}
              filters={NO_FILTERS}
              asOf={null}
              treeFocus={null}
              lineMarks={null}
              extraEdges={[]}
              counts={new Map()}
              onSelectNote={noop}
              onFocusVault={noop}
              onFocusNote={noop}
              onOpenNote={noop}
              onView={noop}
            />
          </SignedIn>
        </MemoryRouter>
      </SessionProvider>
    </ThemeProvider>
  );
  const view = render(page(mapOf(NOTES, [])));
  return { ...view, index: (scene: Scene) => view.rerender(page(scene)) };
}

const frames = () => act(() => new Promise((go) => setTimeout(go, 60)));

it.each([
  ['on', true, 1],
  ['off', false, 0],
])('while Live is %s', async (_name, live, told) => {
  const drawn = vi.spyOn(growth, 'drawGrowth');
  const { index } = open(live);
  await frames();
  act(() => {
    publishLiveEvent(write(WRITER, 'digest.md', 'd19e57000001'));
  });
  if (live) {
    await waitFor(() => {
      expect(document.querySelector('[data-kind=evidence][data-shape=stroke]')).not.toBeNull();
    });
  }
  act(() => {
    index(mapOf(NOTES, [edge('digest.md', 'beds.md'), edge('scout.md', 'beds.md')]));
  });
  await frames();
  const grown = drawn.mock.lastCall?.[1];
  expect(grown?.edges).toHaveLength(2);
  expect([...(grown?.told ?? [])].map(({ from }) => from.note.path)).toEqual(
    told ? ['digest.md'] : [],
  );
});

it('growth draws all new links but those it was told of, and counts them all', () => {
  const before = mapOf(NOTES, []);
  const after = mapOf(NOTES, [edge('digest.md', 'beds.md'), edge('scout.md', 'beds.md')]);
  const base = {
    asOf: null,
    completeVaults: new Set([VAULT]),
    filters: NO_FILTERS,
    focusedVault: null,
  };
  const changes = growth.additions({ ...base, scene: before }, { ...base, scene: after });
  const draw = (told?: ReadonlySet<(typeof changes.edges)[number]>) => {
    const { ctx, calls, texts } = recordingContext();
    growth.drawGrowth(
      ctx,
      { ...changes, start: 0, told },
      { x: 0, y: 0, zoom: 1 },
      { width: 800, height: 600 },
      1,
      { fg: '#111', sea: '#fff' },
      400,
      false,
    );
    return { lines: calls.filter(({ name }) => name === 'moveTo').length, texts: texts() };
  };
  const whole = draw();
  const part = draw(new Set(changes.edges.slice(0, 1)));
  expect(whole.lines).toBeGreaterThan(0);
  expect(part.lines).toBe(whole.lines / 2);
  expect(part.texts).toEqual(whole.texts);
  expect(whole.texts.join()).toContain('+2 links');
});
