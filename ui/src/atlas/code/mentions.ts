import { createContext, useMemo } from 'react';
import { useToolQuery } from '../../api/hooks';
import type { NoteLoc } from '../../api/generated';
import { baseName } from './place';
import { noteKey } from '../layout';

export interface ProjectMatches {
  repo: string;
  notes: NoteLoc[];
  keys: Set<string>;
  partial: boolean;
}
export const Mentions = createContext<ProjectMatches | null>(null);
export function useMentions(repo: string | undefined) {
  const query = repo ? baseName(repo) : '';
  const args =
    query.length >= 3
      ? { query, mode: 'literal' as const, scope: ['notes' as const], limit: 200 }
      : null;
  const notes = useToolQuery('search', args);
  const sources = useToolQuery('search', args ? { ...args, path: 'sources/**' } : null);
  return useMemo(() => {
    if (!repo || query.length < 3) return null;
    const unique = new Map<string, NoteLoc>();
    for (const result of [notes.data, sources.data]) {
      for (const { loc } of result?.hits ?? []) {
        if ('note' in loc && !loc.cut) {
          const id = noteKey(loc.vault, loc.note);
          if (!unique.has(id)) unique.set(id, loc);
        }
      }
    }
    return {
      repo,
      notes: [...unique.values()],
      keys: new Set(unique.keys()),
      partial: [notes.data, sources.data].some(
        (d) => !d || d.more || !!d.partial?.length || !!d.cut,
      ),
    };
  }, [repo, query, notes.data, sources.data]);
}
