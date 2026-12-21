import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import {
  ThemeContext,
  type ResolvedTheme,
  type ThemePreference,
  type ThemeValue,
} from './theme-context';

const KEY = 'exograph.theme';
const DARK = '(prefers-color-scheme: dark)';

function storedPreference(): ThemePreference {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === 'light' || value === 'dark' ? value : 'system';
  } catch {
    return 'system';
  }
}

function systemTheme(): ResolvedTheme {
  return window.matchMedia(DARK).matches ? 'dark' : 'light';
}

/** Applies the theme to <html>, where tokens.css and the `dark:` variant read it. */
function applyTheme(resolved: ResolvedTheme, root: HTMLElement = document.documentElement) {
  root.dataset['theme'] = resolved;
  root.style.colorScheme = resolved;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreferenceState] = useState<ThemePreference>(storedPreference);
  const [system, setSystem] = useState<ResolvedTheme>(systemTheme);

  useEffect(() => {
    const query = window.matchMedia(DARK);
    const changed = () => {
      setSystem(query.matches ? 'dark' : 'light');
    };
    query.addEventListener('change', changed);
    return () => {
      query.removeEventListener('change', changed);
    };
  }, []);

  const resolved: ResolvedTheme = preference === 'system' ? system : preference;
  useEffect(() => {
    applyTheme(resolved);
  }, [resolved]);

  const setPreference = useCallback((next: ThemePreference) => {
    setPreferenceState(next);
    try {
      if (next === 'system') window.localStorage.removeItem(KEY);
      else window.localStorage.setItem(KEY, next);
    } catch {
      // Storage may be off; the choice then lasts as long as the page.
    }
  }, []);

  const value = useMemo<ThemeValue>(
    () => ({ preference, resolved, setPreference }),
    [preference, resolved, setPreference],
  );
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}
