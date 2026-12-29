// How a page mounts the onboarding over the Atlas map: the real store, the real canvas and
// the refresh every view has. The tests and the example use it, and AtlasPage does the same
// with its own store, filters and selection.

import { useEffect, useMemo, useRef, useState } from 'react';

import type { Session } from '../../../api/generated';
import { liveAccess } from '../../../live/bus';
import { useLiveAccess } from '../../../live/useLiveAccess';
import { useMemoryRefresh } from '../../../live/useMemoryRefresh';
import type { StreamStatus } from '../../../live/types';
import { AtlasCanvas } from '../../AtlasCanvas';
import { useAtlasStore, type GraphSource } from '../../data';
import { noteKey } from '../../layout';
import { buildScene, buildWorld, loadedOn, NO_FILTERS, type Filters } from '../../model';
import { hidesEveryNote, Onboarding, type FirstMemory } from '../index';

const nothing = () => undefined;

export function Mount({
  source,
  session,
  startAt = null,
  startFilters = NO_FILTERS,
  stream,
  onAdd,
  onFirstMemory,
}: {
  source: GraphSource;
  session: Session;
  startAt?: string | null;
  startFilters?: Filters;
  stream?: StreamStatus;
  onAdd?: () => void;
  onFirstMemory?: (memory: FirstMemory) => void;
}) {
  const { store, snapshot } = useAtlasStore(source, session.vaults.read, startAt);
  const [filters, setFilters] = useState(startFilters);
  // A note the person chose, or the first one as a live call named it: that one under the
  // access it was heard under (live/bus.ts), and no longer.
  const [chosen, setSelected] = useState<{ key: string; access?: number } | null>(null);
  const access = useLiveAccess();
  const selected =
    chosen && (chosen.access === undefined || chosen.access === access) ? chosen.key : null;
  const heading = useRef<HTMLHeadingElement>(null);
  const { overview, asOf, drawn } = snapshot;
  // What reads the first note without a reload: a write, or coming back to the window.
  useMemoryRefresh(() => void store.refresh());
  useEffect(() => {
    for (const { id, notes } of overview?.vaults ?? []) if (notes > 0) store.ensureVault(id);
  }, [overview, store]);
  const scene = useMemo(
    () => buildScene(buildWorld(overview?.vaults ?? [], []), loadedOn(asOf, drawn)),
    [overview, asOf, drawn],
  );
  const counts = useMemo(
    () => new Map(overview?.vaults.map(({ id, notes }) => [id, notes])),
    [overview],
  );
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <h2 ref={heading} tabIndex={-1} className="text-lg">
        Map
      </h2>
      <div className="relative min-h-0 flex-1 overflow-hidden rounded-lg border border-line">
        <AtlasCanvas
          scene={scene}
          selected={selected}
          focusedVault={null}
          completeVaults={new Set()}
          neighbourhood={null}
          filters={filters}
          asOf={asOf}
          treeFocus={null}
          lineMarks={null}
          extraEdges={[]}
          counts={counts}
          onSelectNote={(key) => {
            setSelected(key === null ? null : { key });
          }}
          onFocusVault={nothing}
          onFocusNote={nothing}
          onOpenNote={nothing}
          onView={nothing}
        />
        <Onboarding
          session={session}
          snapshot={snapshot}
          filteredOut={hidesEveryNote(scene, filters, null)}
          {...(stream ? { stream } : {})}
          onCheck={() => void store.load()}
          onClearFilters={() => {
            setFilters(NO_FILTERS);
          }}
          onNow={() => void store.setAsOf(null)}
          {...(onAdd ? { onAdd } : {})}
          onFirstMemory={(memory) => {
            if (memory.note !== undefined) {
              setSelected({ key: noteKey(memory.vault, memory.note), access: liveAccess() });
            }
            onFirstMemory?.(memory);
          }}
          returnFocus={heading}
        />
      </div>
      <ul aria-label="Notes on the map" className="text-sm">
        {[...scene.notes.values()].map(({ key, note }) => (
          <li key={key} aria-current={key === selected || undefined}>
            {note.title}, in {note.vault}
          </li>
        ))}
      </ul>
    </div>
  );
}
