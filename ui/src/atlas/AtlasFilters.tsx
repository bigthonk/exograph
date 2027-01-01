// The atlas filters (design spec 8.1): vault, folder, provenance, author kind, category,
// drifted anchors and superseded lines. Filters hide notes; they never move them.

import type { ReactNode } from 'react';

import { Button } from '../components/Button';
import type { Filters, KindKey, ProvKey } from './model';

export interface AtlasFiltersProps {
  filters: Filters;
  vaults: readonly string[];
  focusedVault: string | null;
  /** The focused vault's top folders, with their counts when the server sent them. */
  folders: ReadonlyArray<{ path: string; notes: number | null }>;
  categories: readonly string[];
  onChange: (filters: Filters) => void;
}

const PROV: ReadonlyArray<{ key: ProvKey; label: string; dot: string }> = [
  { key: 'stated', label: 'stated', dot: 'bg-prov-stated' },
  { key: 'inferred', label: 'inferred', dot: 'bg-prov-inferred' },
  { key: 'hunch', label: 'hunch', dot: 'bg-prov-hunch' },
  { key: 'none', label: 'no provenance tag', dot: 'border border-line-control' },
];

const KINDS: ReadonlyArray<{ key: KindKey; label: string; dot: string }> = [
  { key: 'human', label: 'human', dot: 'bg-author-human' },
  { key: 'ai', label: 'AI', dot: 'bg-author-ai' },
];

function toggled<T>(set: ReadonlySet<T>, value: T): Set<T> {
  const next = new Set(set);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

function Check({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: () => void;
  children: ReactNode;
}) {
  return (
    <label className="flex min-h-7 cursor-pointer items-center gap-2 rounded-md px-2 text-md text-fg hover:bg-surface-2">
      <input
        type="checkbox"
        checked={checked}
        onChange={onChange}
        className="size-4 shrink-0 cursor-pointer accent-accent"
      />
      {children}
    </label>
  );
}

function Group({ legend, children }: { legend: string; children: ReactNode }) {
  return (
    <fieldset className="flex min-w-0 flex-col gap-1 wrap-anywhere">
      <legend className="mb-1 px-2 text-xs text-fg-subtle uppercase">{legend}</legend>
      {children}
    </fieldset>
  );
}

/** "All folders" in the folder list: no folder path starts with a slash ("" is the top). */
const ALL_FOLDERS = '/';

export function AtlasFilters(props: AtlasFiltersProps) {
  const { filters, onChange } = props;
  const set = (patch: Partial<Filters>) => {
    onChange({ ...filters, ...patch });
  };
  return (
    <section aria-label="Atlas filters" className="flex flex-col gap-4 p-3">
      {props.vaults.length > 0 ? (
        <Group legend="Vault">
          {props.vaults.map((id) => (
            <Check
              key={id}
              checked={!filters.hiddenVaults.has(id)}
              onChange={() => {
                set({ hiddenVaults: toggled(filters.hiddenVaults, id) });
              }}
            >
              <span className="min-w-0">{id}</span>
            </Check>
          ))}
        </Group>
      ) : null}
      {props.focusedVault && props.folders.length > 0 ? (
        <div className="flex flex-col gap-1 px-2">
          <label htmlFor="atlas-folder" className="text-xs text-fg-subtle uppercase">
            Folder in {props.focusedVault}
          </label>
          <select
            id="atlas-folder"
            value={filters.folder ?? ALL_FOLDERS}
            onChange={(event) => {
              set({ folder: event.target.value === ALL_FOLDERS ? null : event.target.value });
            }}
            className="min-h-8 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg"
          >
            <option value={ALL_FOLDERS}>All folders</option>
            {props.folders.map((f) => (
              <option key={f.path} value={f.path}>
                {f.path || 'Top level'}
                {f.notes !== null ? ` (${f.notes.toLocaleString()})` : ''}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <Group legend="Provenance">
        {PROV.map(({ key, label, dot }) => (
          <Check
            key={key}
            checked={filters.prov.has(key)}
            onChange={() => {
              set({ prov: toggled(filters.prov, key) });
            }}
          >
            <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${dot}`} />
            {label}
          </Check>
        ))}
      </Group>
      <Group legend="Author kind">
        {KINDS.map(({ key, label, dot }) => (
          <Check
            key={key}
            checked={filters.kinds.has(key)}
            onChange={() => {
              set({ kinds: toggled(filters.kinds, key) });
            }}
          >
            <span aria-hidden="true" className={`size-2 shrink-0 rounded-sm ${dot}`} />
            {label}
          </Check>
        ))}
      </Group>
      {props.categories.length > 0 ? (
        <Group legend="Category">
          {props.categories.map((c) => (
            <Check
              key={c}
              checked={filters.categories.has(c)}
              onChange={() => {
                set({ categories: toggled(filters.categories, c) });
              }}
            >
              <span className="font-mono text-sm">[{c}]</span>
            </Check>
          ))}
        </Group>
      ) : null}
      <Group legend="Lines">
        <Check
          checked={filters.drifted}
          onChange={() => {
            set({ drifted: !filters.drifted });
          }}
        >
          Drifted code anchors
        </Check>
        <Check
          checked={filters.superseded}
          onChange={() => {
            set({ superseded: !filters.superseded });
          }}
        >
          Superseded lines
        </Check>
      </Group>
    </section>
  );
}

export function FilterSummary({
  shown,
  held,
  total,
  active,
  onClear,
}: {
  shown: number;
  held: number;
  total: number;
  active: number;
  onClear: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2 border-t border-line px-4 py-2 text-sm text-fg-muted">
      <span className="tabular-nums">
        {active > 0
          ? `${shown.toLocaleString()} of ${held.toLocaleString()} notes shown`
          : `${held.toLocaleString()} of ${total.toLocaleString()} notes loaded`}
      </span>
      {active > 0 ? (
        <Button variant="ghost" className="min-h-7" onClick={onClear}>
          Clear filters
        </Button>
      ) : null}
    </div>
  );
}
