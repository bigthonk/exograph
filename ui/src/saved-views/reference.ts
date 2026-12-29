// A reference describes choices, never answers. Resolve private identifiers by
// matching salted selectors against this reader's graph. A selector is neither
// authorization nor encryption (a guessed label can still be checked).
import { ApiError, type ApiClient } from '../api/client';
import type { Session } from '../api/generated';
import { NO_CODE } from '../atlas/code/place';
import { asOfDay } from '../atlas/day';
import { topFolder, type Filters, type KindKey, type ProvKey } from '../atlas/model';
import type { AtlasLocation } from '../atlas/url';

export interface Pin {
  vault: string;
  path: string;
}

export interface View {
  loc: AtlasLocation;
  filters: Filters;
  pins: Pin[];
  centre: Pin | null;
}

export interface Restored extends View {
  missing: boolean;
}

export const MAX_PINS = 12;
/** Pages of the graph that one opening or one check of a view may list. */
export const MAX_PAGES = 64;
const MAX_LENGTH = 8192;
const hex = (bytes: Uint8Array) =>
  Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');

function selectors(salt: string, mode: Session['mode']) {
  return async (...parts: string[]) => {
    const input = JSON.stringify(['atlas-v1', window.location.origin, mode, salt, ...parts]);
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(input));
    return hex(new Uint8Array(digest, 0, 16));
  };
}

/** Only use Atlas fields, never copy the query string or fragment. */
export async function reference(view: View, mode: Session['mode'], categoryVaults: string[]) {
  const { loc, filters, pins, centre } = view;
  const salt = hex(crypto.getRandomValues(new Uint8Array(16)));
  const id = selectors(salt, mode);
  const params = new URLSearchParams({ view: '1', salt, server: await id() });
  if (loc.asOf !== null && asOfDay(loc.asOf)) params.set('as_of', loc.asOf.trim());
  if (loc.live) params.set('live', '1');
  const vaultId = (vault: string) => id('vault', vault);
  const noteId = (vault: string, path: string) => id('note', vault, path);
  if (loc.vault) {
    params.set('vault', await vaultId(loc.vault));
    if (loc.folder) params.set('folder', await id('folder', loc.vault, loc.folder));
    if (filters.folder !== null)
      params.set('within', await id('folder', loc.vault, filters.folder));
    if (loc.note) {
      params.set('note', await noteId(loc.vault, loc.note));
      if (loc.line && /^[a-f0-9]{12}$/.test(loc.line))
        params.set('line', await id('line', loc.vault, loc.note, loc.line));
    }
  }
  for (const { vault, path } of pins)
    params.append('pin', (await vaultId(vault)) + '.' + (await noteId(vault, path)));
  if (centre)
    params.set(
      'centre',
      (await vaultId(centre.vault)) + '.' + (await noteId(centre.vault, centre.path)),
    );
  for (const vault of filters.hiddenVaults) params.append('hide', await vaultId(vault));
  for (const category of filters.categories)
    params.append('category', await id('category', category));
  for (const vault of categoryVaults) params.append('in', await vaultId(vault));
  for (const prov of filters.prov) params.append('prov', prov);
  for (const kind of filters.kinds) params.append('kind', kind);
  if (filters.drifted) params.set('drifted', '1');
  if (filters.superseded) params.set('superseded', '1');
  const fragment = params.toString();
  if (fragment.length > MAX_LENGTH)
    throw new RangeError('This view is too large. Remove some filters or pins.');
  return fragment;
}

const provenance: ProvKey[] = ['stated', 'inferred', 'hunch', 'none'];
const kinds: KindKey[] = ['ai', 'human'];

export async function resolveView(
  fragment: string,
  api: ApiClient,
  session: Session,
  signal: AbortSignal,
): Promise<Restored> {
  try {
    return await resolveOnce(fragment, api, session, signal);
  } catch (error) {
    // A changing vault invalidates its cursor. Discard every partial match
    // and try a consistent listing once, as the Atlas store does.
    if (!(error instanceof ApiError && error.code === 'cursor_expired')) throw error;
    signal.throwIfAborted();
    return resolveOnce(fragment, api, session, signal);
  }
}

/** What a reference holds, once it is known to be one of this server. */
export interface Opened {
  p: URLSearchParams;
  /** Makes the selector of an identifier, to compare with those the reference holds. */
  id: (...parts: string[]) => Promise<string>;
  asOf: string | null;
  line: string | null;
}

export async function openReference(fragment: string, mode: Session['mode']): Promise<Opened> {
  if (fragment.length > MAX_LENGTH) throw new Error('Invalid view');
  const p = new URLSearchParams(fragment);
  const salt = p.get('salt');
  const asOf = p.get('as_of');
  const line = p.get('line');
  if (
    p.get('view') !== '1' ||
    !salt ||
    !/^[a-f0-9]{32}$/.test(salt) ||
    (asOf !== null && (asOf.length > 64 || !asOfDay(asOf))) ||
    (line !== null && !/^[a-f0-9]{32}$/.test(line)) ||
    p.getAll('pin').length > MAX_PINS
  )
    throw new Error('Invalid view');
  const id = selectors(salt, mode);
  if ((await id()) !== p.get('server')) throw new Error('Different server');
  return { p, id, asOf, line };
}

/** Whether two answers of the server name the same reader with the same vaults, as fully. */
export function sameReach(a: Session, b: Session): boolean {
  return (
    a.mode === b.mode &&
    !!a.cut === !!b.cut &&
    JSON.stringify(a.caller) === JSON.stringify(b.caller) &&
    JSON.stringify(a.vaults) === JSON.stringify(b.vaults)
  );
}

async function resolveOnce(
  fragment: string,
  api: ApiClient,
  session: Session,
  signal: AbortSignal,
): Promise<Restored> {
  const { p, id, asOf, line } = await openReference(fragment, session.mode);

  const date = asOf ? { as_of: asOf } : {};
  const graph = await api.get('graph', date, { signal });
  const readable = new Set(session.vaults.read);
  const vaults = new Map<string, string>();
  await Promise.all(
    graph.vaults
      .filter((v) => readable.has(v.id))
      .map(async (v) => {
        vaults.set(await id('vault', v.id), v.id);
      }),
  );
  const vaultKey = p.get('vault') ?? '';
  const selected = vaultKey + '.' + (p.get('note') ?? '');
  const wanted = new Set<string>();
  if (p.has('note')) wanted.add(selected);
  for (const hash of p.getAll('pin')) wanted.add(hash);
  const centreKey = p.get('centre') ?? '';
  if (centreKey) wanted.add(centreKey);

  const notes = new Map<string, Pin>();
  const folders = new Map<string, string>();
  const categories = new Map<string, string>();
  const categoryIds = new Set(p.getAll('category'));
  const needed = new Set([...wanted].map((key) => key.split('.')[0] ?? ''));
  const categoryVaults = new Set(p.getAll('in'));
  if (p.has('folder') || p.has('within')) needed.add(vaultKey);
  if (categoryIds.size) for (const key of categoryVaults) needed.add(key);

  // Only page through vaults involved in the view. Keep matching addresses
  // alone, never a second copy of the graph. All requests use this tab's token.
  // Bound the work a fragment can trigger, even with many missing items.
  let pagesLeft = MAX_PAGES;
  // Give every pin and focus vault a first page, even when the first
  // selection is gone from a very large vault. Category-only vaults are last.
  let reserved = Math.min(needed.size, MAX_PINS + 2);
  for (const key of needed) {
    reserved = Math.max(0, reserved - 1);
    const name = vaults.get(key);
    if (!name) continue;
    const pending = new Set([...wanted].filter((hash) => hash.startsWith(key + '.')));
    const pendingFolders = new Set(
      key === vaultKey ? [...p.getAll('folder'), ...p.getAll('within')] : [],
    );
    const pendingCategories = new Set(
      categoryVaults.has(key) ? [...categoryIds].filter((hash) => !categories.has(hash)) : [],
    );
    const found = new Map<string, string>();
    let cursor: string | undefined;
    try {
      while (
        pagesLeft > reserved &&
        (pending.size || pendingFolders.size || pendingCategories.size)
      ) {
        signal.throwIfAborted();
        pagesLeft--;
        // Paths are current at every date. Look up category names across
        // all lines, including when the saved day has zero matching lines.
        const page = await api.get(
          'graph',
          { vault: name, ...(cursor ? { cursor } : {}) },
          { signal },
        );
        const listing = page.vaults.find((v) => v.id === name);
        if (!listing) break;
        if (pendingFolders.size) {
          await Promise.all(
            (listing.folder_index ?? listing.folders ?? []).map(async (f) => {
              const hash = await id('folder', name, f.path);
              if (pendingFolders.delete(hash)) folders.set(hash, f.path);
            }),
          );
          if (listing.folder_index) pendingFolders.clear();
        }
        const labels = new Set<string>();
        await Promise.all(
          (listing.folders ?? [])
            .flatMap((f) => f.notes)
            .map(async (n) => {
              if (n.vault !== name) return;
              if (pendingCategories.size) for (const label of n.categories) labels.add(label);
              if (!pending.size) return;
              const hash = key + '.' + (await id('note', name, n.path));
              if (pending.delete(hash)) notes.set(hash, { vault: name, path: n.path });
            }),
        );
        await Promise.all(
          [...labels].map(async (label) => {
            const hash = await id('category', label);
            if (pendingCategories.delete(hash)) found.set(hash, label);
          }),
        );
        if (!page.more || !page.cursor || page.cursor === cursor) break;
        cursor = page.cursor;
      }
      for (const [hash, label] of found) categories.set(hash, label);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) throw error;
      vaults.delete(key);
    }
  }

  const findNote = (key: string) =>
    vaults.has(key.split('.')[0] ?? '') ? notes.get(key) : undefined;
  let note = findNote(selected);
  // The contract's line ID is a stable hash of text. Like paths, only
  // resolve it from what the reader is allowed to see in this note.
  let lineId: string | null = null;
  if (note && line) {
    const { vault, path } = note;
    try {
      const data = await api.call(
        'read',
        { vault, note: path, verbosity: 'detailed', max_lines: 2000 },
        { signal },
      );
      const matches = await Promise.all(
        (data.lines ?? []).map(async ({ loc }) => {
          return loc.line_id && (await id('line', vault, path, loc.line_id)) === line
            ? loc.line_id
            : null;
        }),
      );
      lineId = matches.find((match) => match !== null) ?? null;
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) throw error;
      notes.delete(selected);
      note = undefined;
    }
  }
  const within = vaults.has(vaultKey) ? folders.get(p.get('within') ?? '') : undefined;
  const folder = note ? topFolder(note.path) : folders.get(p.get('folder') ?? '');
  const hiddenVaults = new Set(p.getAll('hide').flatMap((key) => vaults.get(key) ?? []));
  return {
    loc: {
      vault: vaults.get(vaultKey) ?? null,
      folder: vaults.has(vaultKey) && folder ? folder : null,
      note: note?.path ?? null,
      line: lineId,
      decision: null,
      compare: null,
      source: null,
      asOf,
      live: p.get('live') === '1',
      // A saved view is of the map.
      ...NO_CODE,
    },
    pins: [...new Set(p.getAll('pin'))].flatMap((key) => findNote(key) ?? []),
    centre: findNote(centreKey) ?? null,
    filters: {
      folder: within ?? null,
      hiddenVaults,
      categories: new Set(categories.values()),
      prov: new Set(provenance.filter((v) => p.getAll('prov').includes(v))),
      kinds: new Set(kinds.filter((v) => p.getAll('kind').includes(v))),
      drifted: p.get('drifted') === '1',
      superseded: p.get('superseded') === '1',
    },
    missing:
      (line !== null && lineId === null) ||
      (p.has('vault') && !vaults.has(vaultKey)) ||
      [...wanted].some((key) => !findNote(key)) ||
      (p.has('within') && within === undefined) ||
      (p.has('folder') && !folder) ||
      categories.size < categoryIds.size ||
      hiddenVaults.size < p.getAll('hide').length,
  };
}
