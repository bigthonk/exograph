import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { readStored, writeStored } from './storage';
import {
  ThemeContext,
  type MotionPreference,
  type ResolvedTheme,
  type ThemePreference,
  type ThemeValue,
} from './theme-context';

const THEME_KEY = 'exograph.theme';
const MOTION_KEY = 'exograph.motion';
const DARK = '(prefers-color-scheme: dark)';
const REDUCE = '(prefers-reduced-motion: reduce)';

/** Whether a media query matches, kept up to date. */
function useMedia(query: string): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const list = window.matchMedia(query);
    const changed = () => {
      setMatches(list.matches);
    };
    changed();
    list.addEventListener('change', changed);
    return () => {
      list.removeEventListener('change', changed);
    };
  }, [query]);
  return matches;
}

/** Theme and motion: what the person chose, and what <html> shows (tokens.css reads it). */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreferenceState] = useState<ThemePreference>(() =>
    readStored(THEME_KEY, ['light', 'dark', 'system'], 'system'),
  );
  const [motion, setMotionState] = useState<MotionPreference>(() =>
    readStored(MOTION_KEY, ['reduce', 'full', 'system'], 'system'),
  );
  const systemDark = useMedia(DARK);
  const systemReduce = useMedia(REDUCE);

  const resolved: ResolvedTheme =
    preference === 'system' ? (systemDark ? 'dark' : 'light') : preference;
  const reducedMotion = motion === 'system' ? systemReduce : motion === 'reduce';

  useEffect(() => {
    const root = document.documentElement;
    root.dataset['theme'] = resolved;
    root.style.colorScheme = resolved;
  }, [resolved]);
  useEffect(() => {
    document.documentElement.dataset['motion'] = reducedMotion ? 'reduce' : 'full';
  }, [reducedMotion]);

  const setPreference = useCallback((next: ThemePreference) => {
    setPreferenceState(next);
    writeStored(THEME_KEY, next, 'system');
  }, []);
  const setMotion = useCallback((next: MotionPreference) => {
    setMotionState(next);
    writeStored(MOTION_KEY, next, 'system');
  }, []);

  const value = useMemo<ThemeValue>(
    () => ({ preference, resolved, setPreference, motion, reducedMotion, setMotion }),
    [preference, resolved, setPreference, motion, reducedMotion, setMotion],
  );
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}
