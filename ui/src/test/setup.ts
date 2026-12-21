import '@testing-library/jest-dom/vitest';

import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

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
