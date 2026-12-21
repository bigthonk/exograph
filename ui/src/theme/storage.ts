// The page stores three preferences and nothing else (design spec, section 15):
// exograph.theme, exograph.motion and exograph.shortcuts. Storage may be off; then a
// choice lasts as long as the page.

export function readStored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const value = window.localStorage.getItem(key);
    return allowed.find((a) => a === value) ?? fallback;
  } catch {
    return fallback;
  }
}

/** Stores `value`, or forgets the key when `value` is the default. */
export function writeStored(key: string, value: string, fallback: string) {
  try {
    if (value === fallback) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // Storage is off: the choice lasts as long as the page.
  }
}
