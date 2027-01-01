import { useMemo, useState } from 'react';
import { network, type Star } from './network';
import { Sky } from './Sky';
import type { Filters, Scene, SceneEdge } from '../model';
import './sky.css';

export default function Constellation({
  scene,
  day,
  filters,
  vault,
  extra,
  selected,
  select,
  open,
  total,
  clear,
  filtered,
}: {
  scene: Scene;
  day: string | null;
  filters: Filters;
  vault: string | null;
  extra: readonly SceneEdge[];
  selected: string | null;
  select: (key: string | null) => void;
  open: (key: string) => void;
  total: number;
  clear: () => void;
  filtered: boolean;
}) {
  const graph = useMemo(
    () => network(scene, filters, vault, day, extra),
    [scene, filters, vault, day, extra],
  );
  const [term, search] = useState('');
  const [target, setTarget] = useState<string | null>(null);
  const focus = graph.stars.get(selected ?? target ?? '');
  const query = term.trim().toLowerCase();
  const results = query
    ? graph.points.filter((s) =>
        (s.title + ' ' + s.path + ' ' + s.vault).toLowerCase().includes(query),
      )
    : [];
  function pick(s: Star | null) {
    search('');
    setTarget(s && !s.note ? s.key : null);
    if (selected || s?.note) select(s?.note ? s.key : null);
  }
  function row(s: Star, label: string) {
    return (
      <button key={s.key} type="button" className="sky-row" onClick={() => pick(s)}>
        <span>{s.title}</span>
        <small>{label}</small>
      </button>
    );
  }
  return (
    <div className="sky-shell">
      <div className="sky-content">
        <aside aria-label="Explore memory">
          <div className="sky-find">
            <input
              type="search"
              aria-label="Search loaded memory"
              placeholder="Find a note, source or repository"
              autoComplete="off"
              value={term}
              onChange={(e) => search(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && results[0]) {
                  e.preventDefault();
                  pick(results[0]);
                }
                if (e.key === 'Escape' && term) {
                  e.stopPropagation();
                  search('');
                }
              }}
            />
            {query && (
              <div className="sky-results">
                {results.length ? (
                  results.slice(0, 60).map((s) => row(s, s.vault || s.kind))
                ) : (
                  <p>No matches in this view.</p>
                )}
                {results.length > 60 && (
                  <p>Showing 60 of {results.length}. Type more to narrow your search.</p>
                )}
              </div>
            )}
          </div>
          {focus ? (
            <div key={focus.key} className="sky-detail">
              <button className="sky-link" type="button" onClick={() => pick(null)}>
                ← All memory
              </button>
              <small>
                {focus.kind} · {focus.vault || 'Code'}
              </small>
              <h2>{focus.title}</h2>
              <p>{focus.path}</p>
              {focus.note && (
                <>
                  <p>
                    {focus.note.valid_lines} current lines · {focus.note.prov.stated} stated ·{' '}
                    {focus.note.prov.inferred} inferred · {focus.note.prov.hunch} hunches
                  </p>
                  <button type="button" className="sky-link" onClick={() => open(focus.key)}>
                    Open in Inspector ↗
                  </button>
                </>
              )}
              <h3>Connections · {focus.links.size}</h3>
              {[...focus.links].map(([s, kinds]) => row(s, [...kinds].join(' · ')))}
              {!focus.links.size && <p>No links in this view.</p>}
            </div>
          ) : (
            <div className="sky-detail">
              <h2>
                Your shared
                <br />
                <em>memory.</em>
              </h2>
              <p>
                Follow a thought from a note to its sources, the code it touches and the decisions
                it connects.
              </p>
              <h3>{graph.notes.some((n) => n.links.size) ? 'Most connected' : 'Explore notes'}</h3>
              {graph.notes.slice(0, 4).map((s) => row(s, String(s.links.size) + ' ↗'))}
              {!graph.notes.length && (
                <p>
                  No notes visible. Try a different date or switch to Classic to choose a vault.
                </p>
              )}
            </div>
          )}
        </aside>
        <Sky graph={graph} focus={focus} pick={pick} />
      </div>
      <div className="sky-stats">
        <span>
          {graph.notes.length.toLocaleString()} of {total.toLocaleString()} notes
        </span>
        <span>{graph.edges.length.toLocaleString()} connections</span>
        <span>{graph.points.length - graph.notes.length} sources &amp; repos</span>
        {filtered && (
          <button type="button" onClick={clear}>
            Clear filters
          </button>
        )}
        <span>{day ?? 'Now'}</span>
      </div>
    </div>
  );
}
