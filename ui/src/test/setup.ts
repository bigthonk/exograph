import '@testing-library/jest-dom/vitest';

import { cleanup, configure, getConfig } from '@testing-library/react';
import { afterEach } from 'vitest';

// React runs the effects of a render it did on its own (an answer that arrived, a lazy
// view) in a task of its scheduler, a setImmediate, after the DOM has changed. `findBy`
// and `waitFor` see the DOM, then wait out a setTimeout(0), which on a busy machine is
// due before that task: the test goes on, and a moment later the view's heading or the
// dialog takes the focus from under it. In a browser nobody acts in that gap. So the
// wait ends once React's task has run: immediates run in the order they were asked for.
// Taken here, before a test fakes the timers.
const { setImmediate: immediate } = globalThis as unknown as {
  setImmediate: (run: () => void) => void;
};
const { asyncWrapper } = getConfig() as {
  asyncWrapper: (wait: () => Promise<unknown>) => Promise<unknown>;
};
configure({
  asyncWrapper: (wait: () => Promise<unknown>) =>
    asyncWrapper(async () => {
      const result = await wait();
      await new Promise<void>((resolve) => {
        immediate(resolve);
      });
      return result;
    }),
});

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

// jsdom has no matchMedia; the theme reads it.
if (!('matchMedia' in window)) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
}

// jsdom does not lay out, so it has no scrollIntoView.
Element.prototype.scrollIntoView = function scrollIntoView() {
  return undefined;
};

// Browsers blur a focused element when it, or an ancestor, becomes inert; jsdom does
// not. Do it here, so focus restoring is tested against what a browser does.
const setAttribute = Object.getOwnPropertyDescriptor(Element.prototype, 'setAttribute')?.value as (
  this: Element,
  name: string,
  value: string,
) => void;
Element.prototype.setAttribute = function inertBlurs(this: Element, name: string, value: string) {
  setAttribute.call(this, name, value);
  const active = document.activeElement;
  if (name === 'inert' && active instanceof HTMLElement && this.contains(active)) active.blur();
};
