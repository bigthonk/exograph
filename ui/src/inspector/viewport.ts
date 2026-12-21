// For tests: a window of a given width, as matchMedia answers min-width queries. Other
// queries (the theme's) answer false, as the shared test setup does. Only tests import
// this, so it never reaches the bundle.

export function setViewportWidth(width: number) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (query: string) => {
      const min = /\(min-width:\s*(\d+)px\)/.exec(query)?.[1];
      return {
        matches: min !== undefined && width >= Number(min),
        media: query,
        onchange: null,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
        dispatchEvent: () => false,
      };
    },
  });
}
