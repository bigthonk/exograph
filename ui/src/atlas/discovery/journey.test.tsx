// The journey as a person meets it: from the button that opens it, over the map, and back.

import { StrictMode, useRef, useState } from 'react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { KeyboardContext } from '../../keyboard/context';
import { ThemeProvider } from '../../theme/theme';
import type { Camera } from '../camera';
import { cameraStore, type CameraStore } from './example/camera-store';
import {
  access,
  accessAfter,
  afterEdit,
  linked,
  long,
  map,
  mixed,
  noPath,
  throughHidden,
} from './example/testing';
import { Journey, JourneyText } from './index';
import { REST_MS } from './player';
import type { Access, Suggestion } from './types';

const BEFORE: Camera = { x: 12, y: 34, zoom: 1.5 };
const ARRIVE = 1000;

const actions = { onInspect: vi.fn(), onDismiss: vi.fn(), onReview: vi.fn() };
const onExit = vi.fn();

let store: CameraStore;

function Host({
  suggestion,
  as,
  keep,
}: {
  suggestion: Suggestion;
  as: Access;
  /** Whether the button that opens the journey stays while it is open. */
  keep: boolean;
}) {
  const [open, setOpen] = useState(false);
  const fallback = useRef<HTMLButtonElement>(null);
  return (
    <>
      {keep || !open ? (
        <button
          onClick={() => {
            setOpen(true);
          }}
        >
          Show journey
        </button>
      ) : null}
      <button ref={fallback}>Elsewhere</button>
      {open ? (
        <Journey
          suggestion={suggestion}
          access={as}
          map={map}
          camera={store}
          returnFocus={fallback}
          onExit={() => {
            onExit();
            setOpen(false);
          }}
          {...actions}
        />
      ) : null}
    </>
  );
}

const page = (suggestion: Suggestion, as: Access, keep = true) => (
  <StrictMode>
    <ThemeProvider>
      <Host suggestion={suggestion} as={as} keep={keep} />
    </ThemeProvider>
  </StrictMode>
);

function show(suggestion: Suggestion, as: Access = access) {
  const { rerender } = render(page(suggestion, as));
  const opener = screen.getByRole('button', { name: 'Show journey' });
  opener.focus();
  fireEvent.click(opener);
  return {
    opener,
    change: (next: Access, other = suggestion) => {
      rerender(page(other, next));
    },
  };
}

const run = (ms: number) => {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
};
const press = (name: string | RegExp) => {
  fireEvent.click(screen.getByRole('button', { name }));
};
const status = () => screen.getByRole('status').textContent;
/** The lines on the map, by what they claim. */
const drawn = () =>
  [...document.querySelectorAll('[data-testid="journey-map"] [data-leg]')].map((g) =>
    g.getAttribute('data-leg'),
  );
const path = (kind: string) =>
  document.querySelector(`[data-testid="journey-map"] [data-leg="${kind}"] > path`);

beforeEach(() => {
  vi.useFakeTimers();
  store = cameraStore(BEFORE);
  for (const spy of [...Object.values(actions), onExit]) spy.mockReset();
  // The style sheet is not loaded here, so the motion tokens are set as it sets them.
  document.documentElement.style.setProperty('--duration-slow', '320ms');
  document.documentElement.style.setProperty('--duration-live', '480ms');
});
afterEach(() => {
  vi.useRealTimers();
  document.documentElement.removeAttribute('style');
});

const reduceMotion = () => {
  window.localStorage.setItem('exograph.motion', 'reduce');
};

describe('from the overview to the evidence', () => {
  it('plays by itself: the overview, the two ideas, each link, the whole route', () => {
    show(mixed);
    expect(screen.getByRole('heading', { name: 'A possible connection' })).toHaveFocus();
    expect(status()).toMatch(/^Overview/);
    expect(screen.queryByTestId('journey-map')).toBeNull();
    run(ARRIVE + REST_MS);
    expect(status()).toBe(
      'The two ideas: “Retry budget”, written 2025-12-09, and “Checkout timeouts”, written 2026-12-02.',
    );
    expect(drawn()).toEqual([]);
    run(ARRIVE + REST_MS);
    expect(status()).toBe('Step 1 of 3. Established: “Queue limits” depends on “Retry budget”.');
    expect(drawn()).toEqual(['established']);
    run(3 * (ARRIVE + REST_MS));
    expect(drawn()).toEqual(['established', 'unconfirmed', 'gap']);
    expect(status()).toBe(
      'The whole route: 1 established link, 1 unconfirmed link and 1 inferred gap.',
    );
    run(ARRIVE + REST_MS);
    expect(screen.getByRole('button', { name: 'Play again' })).toBeVisible();
  });

  it('shows nothing of a line before the camera is there', () => {
    show(mixed);
    press('Next');
    for (const kind of ['established', 'unconfirmed', 'gap']) {
      press('Next');
      const line = document.querySelector(`[data-testid="journey-map"] [data-leg="${kind}"]`);
      expect(line).toHaveAttribute('opacity', '0');
      run(ARRIVE);
      expect(line).toHaveAttribute('opacity', '1');
    }
  });

  it('asks nothing of the host while it plays', () => {
    show(mixed);
    run(20 * REST_MS);
    for (const spy of [...Object.values(actions), onExit]) expect(spy).not.toHaveBeenCalled();
  });

  it('draws a gap and a doubtful link unlike an established one, in line, mark and word', () => {
    reduceMotion();
    show(mixed);
    for (let i = 0; i < 5; i++) press('Next');
    const dashes = ['established', 'unconfirmed', 'gap'].map((kind) =>
      path(kind)?.getAttribute('stroke-dasharray'),
    );
    expect(dashes).toEqual(['1', '9 6', '0.5 9']);
    // A single dash as long as the line is a whole line.
    expect(path('established')).toHaveAttribute('pathLength', '1');
    expect(path('established')).toHaveAttribute('stroke-dashoffset', '0');
    const marks = [...document.querySelectorAll('[data-testid="journey-map"] text')];
    expect(marks.map((t) => t.textContent)).toEqual(['!', '?']);
    const steps = within(screen.getByRole('list', { name: 'Step by step' })).getAllByRole(
      'listitem',
    );
    const words = steps.map((item) => item.textContent).join('\n');
    expect(words).toContain('1. Established');
    expect(words).toContain('2. Unconfirmed');
    expect(words).toContain('an inference nobody confirmed');
    expect(words).toContain('3. Inferred gap');
    expect(words).toContain('This step is a guess.');
    expect(screen.getByText(/^Uncertainty is high\./)).toBeVisible();
  });
});

describe('the way back', () => {
  it('returns the camera and the focus on Close', () => {
    const { opener } = show(mixed);
    run(3 * (ARRIVE + REST_MS));
    expect(store.read()).not.toEqual(BEFORE);
    const close = screen.getByRole('button', { name: 'Close' });
    close.focus();
    fireEvent.click(close);
    expect(onExit).not.toHaveBeenCalled();
    run(ARRIVE);
    expect(onExit).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
    expect(opener).toHaveFocus();
    expect(screen.queryByRole('region')).toBeNull();
  });

  it('returns them on Escape too, which goes no further', () => {
    reduceMotion();
    const { opener } = show(mixed);
    const behind = vi.fn();
    window.addEventListener('keydown', behind);
    const sent = fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    window.removeEventListener('keydown', behind);
    // The atlas ignores a key that was dealt with (AtlasPage.tsx).
    expect(sent).toBe(false);
    expect(behind.mock.calls[0]?.[0]).toHaveProperty('defaultPrevented', true);
    expect(store.read()).toEqual(BEFORE);
    expect(opener).toHaveFocus();
  });

  it('puts the focus where the host says when the opener is gone', () => {
    render(page(mixed, access, false));
    const opener = screen.getByRole('button', { name: 'Show journey' });
    opener.focus();
    fireEvent.click(opener);
    expect(opener).not.toBeInTheDocument();
    press('Close');
    run(ARRIVE);
    expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus();
  });

  it('leaves the focus with a person who has gone elsewhere', () => {
    show(mixed);
    press('Close');
    const elsewhere = screen.getByRole('button', { name: 'Elsewhere' });
    act(() => {
      elsewhere.focus();
    });
    run(ARRIVE);
    expect(elsewhere).toHaveFocus();
  });

  it('gives the camera back when the page takes the journey away', () => {
    const { unmount } = render(page(mixed, access));
    fireEvent.click(screen.getByRole('button', { name: 'Show journey' }));
    run(ARRIVE);
    expect(store.read()).not.toEqual(BEFORE);
    unmount();
    expect(store.read()).toEqual(BEFORE);
    run(10 * REST_MS);
    expect(store.read()).toEqual(BEFORE);
  });

  it('starts another suggestion from the same place', () => {
    const { change, opener } = show(mixed);
    run(3 * (ARRIVE + REST_MS));
    change(access, linked);
    expect(screen.getByRole('heading', { name: 'How these ideas connect' })).toHaveFocus();
    expect(status()).toMatch(/^Overview/);
    press('Close');
    run(ARRIVE);
    expect(store.read()).toEqual(BEFORE);
    expect(opener).toHaveFocus();
  });
});

describe('interrupted', () => {
  it('stops where the person moves the map, says so, and goes on when asked', () => {
    show(mixed);
    run(ARRIVE + REST_MS);
    const mine = { x: 1, y: 2, zoom: 3 };
    act(() => {
      store.drag(mine);
    });
    run(5 * REST_MS);
    expect(store.read()).toBe(mine);
    expect(status()).toMatch(/You moved the map, so the journey stopped here\.$/);
    press('Play');
    run(ARRIVE);
    expect(store.read()).not.toBe(mine);
    expect(status()).not.toMatch(/You moved the map/);
  });

  it('waits while the person reads in the list', () => {
    show(mixed);
    run(ARRIVE);
    act(() => {
      screen.getAllByRole('button', { name: /^Inspect/ })[0]?.focus();
    });
    run(5 * REST_MS);
    expect(status()).toMatch(/^Overview/);
    expect(screen.getByRole('button', { name: 'Play' })).toBeVisible();
  });
});

it('leaves on Escape after the map took the focus, unless a dialog is open', () => {
  const keyboard = {
    characterKeys: true,
    setCharacterKeys: vi.fn(),
    overlayOpen: true,
    openKeyboardMap: vi.fn(),
  };
  const app = (overlayOpen: boolean) => (
    <KeyboardContext value={{ ...keyboard, overlayOpen }}>{page(mixed, access)}</KeyboardContext>
  );
  const { rerender } = render(app(true));
  press('Show journey');
  run(ARRIVE);
  act(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    store.drag({ x: 1, y: 2, zoom: 3 });
  });
  const behind = vi.fn();
  window.addEventListener('keydown', behind);
  fireEvent.keyDown(document.body, { key: 'Escape' });
  run(ARRIVE);
  expect(onExit).not.toHaveBeenCalled();
  rerender(app(false));
  fireEvent.keyDown(document.body, { key: 'Escape' });
  window.removeEventListener('keydown', behind);
  expect(behind.mock.calls.map(([e]) => (e as KeyboardEvent).defaultPrevented)).toEqual([
    false,
    true,
  ]);
  run(ARRIVE);
  expect(onExit).toHaveBeenCalledTimes(1);
  expect(store.read()).toEqual(BEFORE);
});

it('names what the map does not draw', () => {
  render(
    <ThemeProvider>
      <Journey
        suggestion={linked}
        access={access}
        map={{ ...map, locate: (p) => (p.title === 'Incident review' ? null : map.locate(p)) }}
        camera={store}
        onExit={onExit}
        {...actions}
      />
    </ThemeProvider>,
  );
  expect(screen.getByText('Not on the map: “Incident review”.')).toBeVisible();
  press('Show step 3 on the map');
  run(ARRIVE);
  expect(drawn()).toEqual(['established']);
});

describe('by keyboard alone', () => {
  it('reaches every step and stays on the button at both ends', () => {
    show(noPath);
    const next = screen.getByRole('button', { name: 'Next' });
    const back = screen.getByRole('button', { name: 'Back' });
    expect(back).toHaveAttribute('aria-disabled', 'true');
    next.focus();
    for (let i = 0; i < 5; i++) fireEvent.click(next);
    expect(status()).toBe(
      'Step 1 of 1. Inferred gap: No link is shown between “Retry budget” and “Checkout timeouts”.',
    );
    expect(next).toHaveFocus();
    expect(next).toHaveAttribute('aria-disabled', 'true');
    expect(next).not.toBeDisabled();
    fireEvent.click(back);
    expect(status()).toMatch(/^The two ideas/);
  });

  it('goes from a step in the list to that step on the map', () => {
    reduceMotion();
    show(mixed);
    press('Show step 3 on the map');
    expect(status()).toMatch(/^Step 3 of 3\. Inferred gap/);
    expect(document.querySelector('[aria-current="step"]')).toHaveAttribute('data-leg', 'gap');
  });
});

describe('with reduced motion', () => {
  it('does not play, jumps from step to step and shows each one whole', () => {
    reduceMotion();
    show(mixed);
    expect(screen.queryByRole('button', { name: /Play|Pause/ })).toBeNull();
    run(10 * REST_MS);
    expect(status()).toMatch(/^Overview/);
    const cameras: Camera[] = [];
    store.watch(() => cameras.push(store.read()));
    press('Next');
    press('Next');
    expect(cameras).toHaveLength(2);
    expect(path('established')).toHaveAttribute('stroke-dashoffset', '0');
    press('Close');
    expect(store.read()).toEqual(BEFORE);
    expect(onExit).toHaveBeenCalledTimes(1);
  });
});

describe('when the system asks for less motion', () => {
  function systemMotion() {
    let reduce = false;
    const listeners = new Set<() => void>();
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (media) =>
        ({
          get matches() {
            return media.includes('reduced-motion') && reduce;
          },
          media,
          addEventListener: (_: string, listener: () => void) => listeners.add(listener),
          removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
        }) as unknown as MediaQueryList,
    );
    return (next: boolean) => {
      reduce = next;
      for (const listener of listeners) listener();
    };
  }

  it('jumps as with the switch of the page', () => {
    systemMotion()(true);
    show(mixed);
    press('Next');
    const camera = store.read();
    run(ARRIVE);
    expect(store.read()).toBe(camera);
    press('Close');
    expect(onExit).toHaveBeenCalledTimes(1);
  });

  it('stops on the way, and keeps the focus when Pause goes', () => {
    const set = systemMotion();
    show(mixed);
    run(100);
    screen.getByRole('button', { name: 'Pause' }).focus();
    act(() => {
      set(true);
    });
    expect(screen.queryByRole('button', { name: /Play|Pause/ })).toBeNull();
    expect(screen.getByRole('heading', { name: 'A possible connection' })).toHaveFocus();
    const camera = store.read();
    run(5 * REST_MS);
    expect(store.read()).toBe(camera);
    expect(status()).toMatch(/^Overview/);
  });
});

describe('long paths', () => {
  it('names only the ideas and the step in view, and lists every link', () => {
    reduceMotion();
    show(long);
    press('Show step 8 on the map');
    const names = [...document.querySelectorAll('[data-testid="journey-map"] > span')];
    expect(names.length).toBeLessThanOrEqual(4);
    expect(drawn()).toHaveLength(8);
    for (let i = 0; i < 20; i++) press('Next');
    expect(drawn()).toHaveLength(15);
    expect(status()).toBe('The whole route: 15 established links.');
    expect(
      within(screen.getByRole('list', { name: 'Step by step' })).getAllByText(/ relates to /),
    ).toHaveLength(15);
  });
});

describe('what the viewer may not see', () => {
  /** The page without the ids React makes up. */
  const html = () => document.body.innerHTML.replace(/_r_\w+_/g, '');

  it('is the same page for a hidden note between as for no link at all', () => {
    reduceMotion();
    const pages = [throughHidden, noPath].map((suggestion) => {
      show(suggestion);
      const steps = [html()];
      for (let i = 0; i < 2; i++) {
        press('Next');
        steps.push(html());
      }
      cleanup();
      return steps;
    });
    expect(pages[0]).toEqual(pages[1]);
    expect(pages[0]?.join()).not.toContain('Private plan');
  });

  it('names neither idea when one is out of reach, and leaves the map alone', () => {
    show(mixed, { ...access, vaults: new Set(['org']) });
    run(5 * REST_MS);
    expect(screen.getByRole('heading', { name: 'Suggestion unavailable' })).toHaveFocus();
    const region = screen.getByRole('region');
    expect(region).not.toHaveTextContent(/Retry|Checkout|service/);
    expect(store.read()).toBe(BEFORE);
    // The map was never borrowed, so it is not taken from a person who moves it.
    const mine = { x: 1, y: 2, zoom: 3 };
    act(() => {
      store.drag(mine);
    });
    press('Close');
    expect(onExit).toHaveBeenCalledTimes(1);
    expect(store.read()).toBe(mine);
  });

  it('starts at the overview once both ideas come within reach', () => {
    const { change } = show(mixed, { ...access, vaults: new Set() });
    change(access);
    run(ARRIVE);
    expect(status()).toMatch(/^Overview/);
    expect(store.read()).not.toEqual(BEFORE);
    run(REST_MS);
    expect(status()).toMatch(/^The two ideas/);
  });

  it('takes the journey off the page when an idea closes on the way', () => {
    const { change } = show(mixed);
    run(2 * (ARRIVE + REST_MS));
    const inspect = screen.getAllByRole('button', { name: /^Inspect/ })[0];
    act(() => {
      inspect?.focus();
    });
    change(accessAfter('org', 'decisions/retry-budget.md', null));
    expect(screen.getByRole('region')).not.toHaveTextContent(/Retry|Checkout/);
    expect(screen.queryByTestId('journey-map')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Suggestion unavailable' })).toHaveFocus();
    // The map does not stay where the idea was.
    expect(store.read()).toEqual(BEFORE);
    run(5 * REST_MS);
    expect(store.read()).toEqual(BEFORE);
    press('Close');
    expect(onExit).toHaveBeenCalledTimes(1);
  });

  it('still leaves when an idea closes on the way back', () => {
    const { change } = show(mixed);
    run(2 * (ARRIVE + REST_MS));
    press('Close');
    run(100);
    change(accessAfter('org', 'decisions/retry-budget.md', null));
    expect(onExit).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
    expect(screen.queryByRole('region')).toBeNull();
  });
});

describe('a source that changes on the way', () => {
  it('redraws its link as unconfirmed on the step in view', () => {
    reduceMotion();
    const { change } = show(mixed);
    press('Next');
    press('Next');
    expect(drawn()).toEqual(['established']);
    const camera = store.read();
    change(afterEdit);
    expect(drawn()).toEqual(['unconfirmed']);
    expect(status()).toMatch(/^Step 1 of 3\. Unconfirmed/);
    expect(screen.getByText(/has changed since\. Look for “Changed since”/)).toBeVisible();
    expect(screen.getByText(/Check that it still holds/)).toBeVisible();
    expect(store.read()).toEqual(camera);
  });

  it('stays on a step that is left when links go', () => {
    reduceMotion();
    const { change } = show(mixed);
    for (let i = 0; i < 5; i++) press('Next');
    change(accessAfter('org', 'decisions/queue-limits.md', null));
    expect(status()).toMatch(/^Step 1 of 1\. Inferred gap/);
    expect(drawn()).toEqual(['gap']);
  });

  it('frames the step it lands on when the one in view goes', () => {
    reduceMotion();
    const { change } = show(linked);
    press('Show step 2 on the map');
    const before = store.read();
    change(accessAfter('org', 'decisions/queue-limits.md', null));
    expect(status()).toMatch(/^Step 2 of 2\. Established: “Checkout timeouts” cites/);
    const camera = store.read();
    expect(camera).not.toEqual(before);
    // As if the person had gone there.
    press('Back');
    press('Next');
    expect(store.read()).toEqual(camera);
  });
});

describe('what the person can do', () => {
  it('hands each choice to the host, and only when asked', () => {
    show(mixed);
    press('Inspect note: Retry budget');
    expect(actions.onInspect).toHaveBeenLastCalledWith(mixed.from.loc);
    press('Inspect evidence: Queue limits');
    expect(actions.onInspect).toHaveBeenLastCalledWith(mixed.edges?.[0]?.evidence[0]?.loc);
    press('Review suggestion');
    expect(actions.onReview).toHaveBeenCalledExactlyOnceWith(mixed);
    expect(onExit).not.toHaveBeenCalled();
    press('Dismiss');
    press('Dismiss');
    run(ARRIVE);
    expect(actions.onDismiss).toHaveBeenCalledExactlyOnceWith('mixed');
    expect(onExit).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
  });
});

describe('as text', () => {
  it('says all of it without a map or the theme', () => {
    render(<JourneyText suggestion={mixed} access={afterEdit} {...actions} />);
    const region = screen.getByRole('region', { name: 'A possible connection' });
    for (const words of [
      'Written 2025-12-09 · Unchanged',
      'Written 2026-12-02',
      mixed.explanation,
      'Uncertainty is high.',
      '2 unconfirmed links and 1 inferred gap.',
      'Changed since',
      'org · decisions/queue-limits.md #0a1b2c3d4e5f',
      'Queue limits names Retry budget.',
    ]) {
      expect(region).toHaveTextContent(words);
    }
    expect(screen.queryByRole('button', { name: /Next|Play|on the map/ })).toBeNull();
    press('Review suggestion');
    expect(actions.onReview).toHaveBeenCalledExactlyOnceWith(mixed);
    press('Dismiss');
    expect(actions.onDismiss).toHaveBeenCalledExactlyOnceWith('mixed');
  });

  it('marks changed code with the words the notice points to', () => {
    const loc = { repo: 'example.test/shop', path: 'pay.ts', commit: 'a'.repeat(40) };
    const evidence = [{ loc, title: 'pay.ts', drift: 'gone' as const }];
    render(<JourneyText suggestion={{ ...noPath, evidence }} access={access} {...actions} />);
    expect(screen.getByText(/Look for “Changed since”/)).toBeVisible();
    expect(screen.getByText('Changed since')).toBeVisible();
  });

  it('is the same for a hidden note between as for none', () => {
    const [a, b] = [throughHidden, noPath].map((suggestion) => {
      const { container, unmount } = render(
        <JourneyText suggestion={suggestion} access={access} {...actions} />,
      );
      const html = container.innerHTML.replace(/_r_\w+_/g, '');
      unmount();
      return html;
    });
    expect(a).toBe(b);
  });
});
