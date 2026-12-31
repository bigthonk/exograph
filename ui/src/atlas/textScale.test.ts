import { afterEach, describe, expect, it, vi } from 'vitest';

import { readTextScale, subscribeTextScale } from './textScale';

describe('textScale', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.documentElement.style.removeProperty('font-size');
  });

  it('notifies subscribers via ResizeObserver when computed root font size changes without inline style edits', () => {
    const observers: FakeResizeObserver[] = [];
    class FakeResizeObserver implements ResizeObserver {
      observed: Element | null = null;
      private readonly cb: ResizeObserverCallback;
      constructor(cb: ResizeObserverCallback) {
        this.cb = cb;
        observers.push(this);
      }
      observe(target: Element) {
        this.observed = target;
      }
      disconnect() {
        this.observed = null;
      }
      unobserve() {}
      fire() {
        this.cb([], this);
      }
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);

    let rootFontPx = '16px';
    const original = window.getComputedStyle.bind(window);
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el, pseudo) => {
      if (el === document.documentElement) {
        return { fontSize: rootFontPx } as CSSStyleDeclaration;
      }
      return original(el, pseudo);
    });

    const seen: number[] = [];
    const unsubscribe = subscribeTextScale(() => {
      seen.push(readTextScale());
    });
    const observer = observers[0];
    expect(observer?.observed).toBeInstanceOf(HTMLElement);
    // The probe must be sized in rem so browser default font changes trigger ResizeObserver.
    expect((observer?.observed as HTMLElement | null)?.style.width).toBe('10rem');
    expect(document.documentElement.getAttribute('style')).toBeNull();

    // Browser default font size changes from 16px to 24px without touching html[style].
    rootFontPx = '24px';
    observer?.fire();
    expect(seen).toEqual([1.5]);

    // A duplicate resize notification at the same scale does not re-notify.
    observer?.fire();
    expect(seen).toEqual([1.5]);

    unsubscribe();
    expect(observer?.observed).toBeNull();
  });
});
