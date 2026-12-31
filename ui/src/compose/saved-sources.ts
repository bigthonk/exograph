import type { SavedDraftSource } from './capture-request';
import { blankSource, sourceKey, type DraftSource } from './draft';

/** True when the person confirmed an original source or entered a source citation. */
export function hasSourceEdits(sources: readonly DraftSource[]): boolean {
  return sources.some((s) => (s.original ? s.checked : s.title !== '' || s.at !== ''));
}

/** Keeps only the person's source inputs (checked originals and non-empty added rows). */
export function serializeSources(sources: readonly DraftSource[]): SavedDraftSource[] {
  return sources
    .filter((s) => (s.original ? s.checked : s.title !== '' || s.at !== ''))
    .map(({ title, at, checked, original }) => ({ title, at, checked, original }));
}

/**
 * Restores saved added source inputs onto a freshly read line's sources as unconfirmed
 * inputs. Original line sources stay unchecked so the person confirms each one again.
 */
export function restoreSources(
  base: readonly DraftSource[],
  saved?: readonly SavedDraftSource[],
): DraftSource[] {
  if (!saved || saved.length === 0) return [...base];
  const originals = base.filter((s) => s.original);
  const added = saved
    .filter((s) => !s.original && (s.title !== '' || s.at !== ''))
    .map<DraftSource>((s) => ({
      key: sourceKey(),
      title: s.title,
      at: s.at,
      checked: true,
      original: false,
    }));
  const combined = [...originals, ...added];
  return combined.length > 0 ? combined : [blankSource()];
}

/** Plain summary of saved sources for recovery fallback panels. */
export function formatSavedSources(sources?: readonly SavedDraftSource[]): string {
  return (sources ?? [])
    .filter((s) => s.title !== '' || s.at !== '')
    .map((s) => (s.at ? `${s.title || '(untitled)'} (${s.at})` : s.title))
    .join(', ');
}

/** Previously checked original sources that must be confirmed again after recovery. */
export function unconfirmedOriginalSources(sources?: readonly SavedDraftSource[]): string {
  return formatSavedSources((sources ?? []).filter((s) => s.original && s.checked));
}
