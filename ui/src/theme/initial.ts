import { readStored } from './storage';

export const THEME_KEY = 'exograph.theme';
export const MOTION_KEY = 'exograph.motion';
export const DARK = '(prefers-color-scheme: dark)';
export const REDUCE = '(prefers-reduced-motion: reduce)';

/**
 * Writes the stored theme and motion choices to <html> before the first render, so the
 * first paint already has the right colours. ThemeProvider keeps them up to date after.
 */
export function applyStoredPreferences(root: HTMLElement = document.documentElement) {
  const theme = readStored(THEME_KEY, ['light', 'dark', 'system'], 'system');
  const motion = readStored(MOTION_KEY, ['reduce', 'full', 'system'], 'system');
  const dark = theme === 'system' ? window.matchMedia(DARK).matches : theme === 'dark';
  const reduce = motion === 'system' ? window.matchMedia(REDUCE).matches : motion === 'reduce';
  root.dataset['theme'] = dark ? 'dark' : 'light';
  root.style.colorScheme = dark ? 'dark' : 'light';
  root.dataset['motion'] = reduce ? 'reduce' : 'full';
}
