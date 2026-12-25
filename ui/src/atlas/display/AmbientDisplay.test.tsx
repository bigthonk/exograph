import { act, fireEvent, render, screen } from '@testing-library/react';
import { StrictMode, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { KeyboardContext } from '../../keyboard/context';
import { AmbientDisplay, CONTROLS_MS } from './AmbientDisplay';
import { drivenSource, fakePage, fakeSize, FRAME, paperCanvases } from './testing';
import type { DisplaySound, PrivateSource } from './types';

let page: ReturnType<typeof fakePage>;

beforeEach(() => {
  vi.useFakeTimers();
  fakeSize();
  paperCanvases();
  page = fakePage();
});
afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(document, 'fullscreenElement');
  Reflect.deleteProperty(document, 'exitFullscreen');
  Reflect.deleteProperty(Element.prototype, 'requestFullscreen');
});

const button = (name: string) => screen.getByRole('button', { name });
const press = (name: string) => fireEvent.click(button(name));
const key = (name: string, more: KeyboardEventInit = {}) =>
  fireEvent.keyDown(document.activeElement ?? document.body, { key: name, ...more });

/** A page with a button that opens the display, as an app would mount it. */
function App({ source, sound }: { source?: PrivateSource | null; sound?: DisplaySound }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        onClick={() => {
          setOpen(true);
        }}
      >
        Open
      </button>
      {open ? (
        <AmbientDisplay
          privateSource={source ?? null}
          sound={sound ?? null}
          onExit={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function open(source?: PrivateSource | null, sound?: DisplaySound) {
  const view = render(
    <StrictMode>
      <App source={source ?? null} {...(sound ? { sound } : {})} />
    </StrictMode>,
  );
  button('Open').focus();
  press('Open');
  return view;
}

function openGraph() {
  const driven = drivenSource();
  const view = open(driven.source);
  press('Show my graph');
  act(() => {
    driven.last.sink.frame(FRAME);
    driven.last.sink.status('live');
    vi.advanceTimersByTime(50);
  });
  return { ...view, driven };
}

describe('what is shown', () => {
  it('says it is an illustration, and reads nothing until asked', () => {
    const driven = drivenSource();
    open(driven.source);
    expect(screen.getByText('Illustration, not your graph')).toBeVisible();
    expect(driven.source.open).not.toHaveBeenCalled();
    press('Show my graph');
    expect(driven.source.open).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Your graph · connecting')).toBeVisible();
  });

  it('offers no private view when nobody is signed in', () => {
    open(null);
    expect(screen.queryByRole('button', { name: 'Show my graph' })).toBeNull();
  });

  it('counts the notes, and names none', () => {
    openGraph();
    expect(screen.getByText('Your graph · 5 notes')).toBeVisible();
    expect(document.body.innerHTML).not.toContain('secret');
    // The wallpaper is the illustration, so it is not offered over a real graph.
    expect(screen.queryByRole('button', { name: /wallpaper/ })).toBeNull();
  });

  it('says when the stream was lost, and when it is back', () => {
    const { driven } = openGraph();
    act(() => {
      driven.last.sink.status('lost');
    });
    expect(screen.getByText(/^Your graph · 5 notes · disconnected, as of /)).toBeVisible();
    act(() => {
      driven.last.sink.status('live');
    });
    expect(screen.getByText('Your graph · 5 notes')).toBeVisible();
  });

  it('hides the graph on blur, says why, and waits to be asked', () => {
    const { driven } = openGraph();
    act(() => {
      page.blur();
    });
    expect(screen.getByText('Illustration, not your graph')).toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent('hidden when you left this window');
    act(() => {
      page.focus();
    });
    expect(screen.getByText('Illustration, not your graph')).toBeVisible();
    press('Show my graph');
    expect(driven.opened).toHaveLength(2);
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });

  it('drops the graph when the session goes, without a word of it', () => {
    const { driven, rerender } = openGraph();
    rerender(
      <StrictMode>
        <App source={null} />
      </StrictMode>,
    );
    expect(driven.last.signal.aborted).toBe(true);
    expect(screen.getByRole('status')).toHaveTextContent('session ended');
    expect(screen.queryByText(/5 notes/)).toBeNull();
  });
});

describe('the cover', () => {
  it('takes everything away with one key, and only Uncover brings the display back', () => {
    const { driven } = openGraph();
    key('c');
    expect(driven.last.signal.aborted).toBe(true);
    expect(screen.getByText('Display covered')).toBeVisible();
    expect(screen.queryByText(/graph ·|Illustration/)).toBeNull();
    expect(button('Uncover')).toHaveFocus();
    // Closing would show the page behind the display.
    key('Escape');
    key('p');
    expect(screen.getByText('Display covered')).toBeVisible();
    press('Uncover');
    expect(screen.getByText('Illustration, not your graph')).toBeVisible();
    expect(screen.getByRole('dialog')).toHaveFocus();
  });
});

describe('a held key', () => {
  it('does not press Uncover after Cover, nor Show after Hide', () => {
    const { driven } = openGraph();
    const held = fireEvent.keyDown(button('Cover'), { key: 'Enter', repeat: true });
    expect(held).toBe(false);
    const hide = button('Hide my graph');
    hide.focus();
    act(() => {
      driven.last.sink.status('denied');
    });
    // The button the key went down on is gone, and the focus is on no other button.
    expect(hide.isConnected).toBe(false);
    expect(button('Show my graph')).not.toBe(hide);
    expect(screen.getByRole('dialog')).toHaveFocus();
  });
});

describe('another viewer', () => {
  it('gets a Show button of their own', () => {
    const { rerender } = open(drivenSource('person:alex').source);
    const show = button('Show my graph');
    show.focus();
    const blair = drivenSource('person:blair');
    rerender(
      <StrictMode>
        <App source={blair.source} />
      </StrictMode>,
    );
    expect(show.isConnected).toBe(false);
    expect(screen.getByRole('dialog')).toHaveFocus();
    expect(blair.source.open).not.toHaveBeenCalled();
  });
});

describe('the keyboard', () => {
  it('closes on Escape and gives the focus back', () => {
    open();
    expect(screen.getByRole('dialog', { name: 'Graph display' })).toHaveFocus();
    key('Escape');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button('Open')).toHaveFocus();
  });

  it('keeps Tab, stray focus and every key inside', () => {
    const behind = vi.fn();
    document.body.addEventListener('keydown', behind);
    open();
    key('Tab', { shiftKey: true });
    expect(button('Close')).toHaveFocus();
    key('Tab');
    expect(button('Cover')).toHaveFocus();
    act(() => {
      button('Open').focus();
    });
    expect(screen.getByRole('dialog')).toHaveFocus();
    key('g');
    expect(behind).not.toHaveBeenCalled();
    document.body.removeEventListener('keydown', behind);
  });

  it('pauses with p, but leaves chords and held keys alone', () => {
    open();
    key('p', { ctrlKey: true });
    key('p', { repeat: true });
    expect(button('Pause')).toBeVisible();
    key('p');
    expect(button('Resume')).toBeVisible();
    expect(screen.getByText('Illustration, not your graph · paused')).toBeVisible();
  });

  it('follows the frame: its character keys setting, and its overlay', () => {
    const closed = vi.fn();
    const registerOverlay = vi.fn(() => closed);
    const { unmount } = render(
      <KeyboardContext
        value={{
          characterKeys: false,
          setCharacterKeys: vi.fn(),
          overlayOpen: false,
          openKeyboardMap: vi.fn(),
          registerOverlay,
        }}
      >
        <AmbientDisplay onExit={vi.fn()} />
      </KeyboardContext>,
    );
    expect(registerOverlay).toHaveBeenCalledTimes(1);
    key('c');
    expect(screen.queryByText('Display covered')).toBeNull();
    unmount();
    expect(closed).toHaveBeenCalledTimes(1);
  });
});

describe('the controls', () => {
  const bar = () => screen.getByRole('toolbar', { hidden: true });

  it('step aside when nobody is there, and come back for a hand or a key', () => {
    open();
    const wait = () =>
      act(() => {
        vi.advanceTimersByTime(CONTROLS_MS + 10);
      });
    wait();
    expect(bar()).toHaveClass('opacity-0');
    fireEvent.pointerMove(window);
    expect(bar()).not.toHaveClass('opacity-0');
    wait();
    expect(bar()).toHaveClass('opacity-0');
    // Keyboard focus is never on something that cannot be seen.
    key('Tab', { shiftKey: true });
    wait();
    expect(button('Close')).toHaveFocus();
    expect(bar()).not.toHaveClass('opacity-0');
    fireEvent.pointerMove(window);
    wait();
    expect(bar()).not.toHaveClass('opacity-0');
    // Pressed by hand, it lets go of the focus before it goes.
    fireEvent.pointerDown(button('Pause'));
    button('Pause').focus();
    wait();
    expect(bar()).toHaveClass('opacity-0');
    expect(screen.getByRole('dialog')).toHaveFocus();
  });

  it('leave no timer behind in a hidden tab', () => {
    open();
    act(() => {
      page.hide();
      // What React and the testing library queued for "now" is not the display's.
      vi.advanceTimersByTime(1);
    });
    expect(vi.getTimerCount()).toBe(0);
    act(() => {
      page.show();
      vi.advanceTimersByTime(CONTROLS_MS + 10);
    });
    expect(bar()).toHaveClass('opacity-0');
  });
});

describe('full screen', () => {
  function fakeFullscreen(answer: () => Promise<void>) {
    let element: Element | null = null;
    const put = (next: Element | null) => {
      element = next;
      document.dispatchEvent(new Event('fullscreenchange'));
    };
    Object.defineProperty(document, 'fullscreenElement', {
      configurable: true,
      get: () => element,
    });
    Object.defineProperty(document, 'exitFullscreen', {
      configurable: true,
      value: () => {
        put(null);
        return Promise.resolve();
      },
    });
    Object.defineProperty(Element.prototype, 'requestFullscreen', {
      configurable: true,
      value: async function (this: Element) {
        await answer();
        put(this);
      },
    });
    return put;
  }

  it('is left by the first Escape and closed by the second', async () => {
    const put = fakeFullscreen(() => Promise.resolve());
    open();
    await act(async () => {
      press('Full screen');
      await Promise.resolve();
    });
    expect(button('Leave full screen')).toBeVisible();
    // The browser takes this Escape itself, and only tells the page that it is over.
    act(() => {
      put(null);
    });
    expect(button('Full screen')).toBeVisible();
    // One that hands the key to the page too must not close the display with it.
    await act(async () => {
      press('Full screen');
      await Promise.resolve();
    });
    key('Escape');
    expect(button('Full screen')).toBeVisible();
    key('Escape');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('is left by an Escape under the cover, which stays', async () => {
    fakeFullscreen(() => Promise.resolve());
    open();
    await act(async () => {
      press('Full screen');
      await Promise.resolve();
    });
    key('c');
    key('Escape');
    expect(document.fullscreenElement).toBeNull();
    key('Escape');
    expect(screen.getByText('Display covered')).toBeVisible();
  });

  it.each<[string, () => void]>([
    ['refuses', () => void fakeFullscreen(() => Promise.reject(new TypeError('denied')))],
    ['has no full screen', () => undefined],
  ])('goes on in the window when the browser %s', async (_, prepare) => {
    prepare();
    open();
    await act(async () => {
      press('Full screen');
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole('status')).toHaveTextContent('The browser refused full screen');
    expect(button('Full screen')).toBeVisible();
    press('Pause');
    expect(button('Resume')).toBeVisible();
  });
});

describe('two things to say', () => {
  it('still says that the session ended after full screen was refused', async () => {
    const { driven } = openGraph();
    await act(async () => {
      press('Full screen');
      await vi.advanceTimersByTimeAsync(0);
    });
    act(() => {
      driven.last.sink.status('denied');
    });
    expect(screen.getByRole('status')).toHaveTextContent(/session ended.*refused full screen/);
  });
});

describe('sound', () => {
  it('has a control over a real graph only, and starts off', () => {
    const sound: DisplaySound = { start: vi.fn(), play: vi.fn(), stop: vi.fn() };
    open(drivenSource().source, sound);
    expect(screen.queryByRole('button', { name: 'Sound' })).toBeNull();
    press('Show my graph');
    expect(button('Sound')).toHaveAttribute('aria-pressed', 'false');
    expect(sound.start).not.toHaveBeenCalled();
    press('Sound');
    expect(button('Sound')).toHaveAttribute('aria-pressed', 'true');
    expect(sound.start).toHaveBeenCalledTimes(1);
  });
});

describe('the wallpaper', () => {
  it('says so when it cannot be made', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => {
      done(null);
    });
    open();
    await act(async () => {
      press('Save illustration as wallpaper');
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole('status')).toHaveTextContent('could not be saved');
  });
});
