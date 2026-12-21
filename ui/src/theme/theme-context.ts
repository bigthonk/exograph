import { createContext, useContext } from 'react';

export type ThemePreference = 'system' | 'light' | 'dark';
export type ResolvedTheme = 'light' | 'dark';
/** Section 10 of the design spec: follow the system, or always reduce, or always move. */
export type MotionPreference = 'system' | 'reduce' | 'full';

export interface ThemeValue {
  /** What the person chose. */
  preference: ThemePreference;
  /** What is shown: the choice, or the system's when the choice is `system`. */
  resolved: ResolvedTheme;
  setPreference: (preference: ThemePreference) => void;
  motion: MotionPreference;
  /** True when nothing should animate: the choice, or the system's under `system`. */
  reducedMotion: boolean;
  setMotion: (motion: MotionPreference) => void;
}

export const ThemeContext = createContext<ThemeValue | null>(null);

export function useTheme(): ThemeValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error('useTheme outside <ThemeProvider>');
  return value;
}
