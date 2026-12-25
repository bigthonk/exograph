import type { SessionState } from '../../app/session-context';
import type { GraphNote } from '../../atlas/types';

/** Private, local inputs. Confirm only for a current view with a checked selection. */
export interface ExportRequest {
  readonly confirmed: boolean;
  readonly viewer: SessionState;
  readonly selection: ReadonlyArray<{
    readonly note: GraphNote;
    readonly visible: boolean;
    readonly selected: boolean;
  }>;
}

// The whole release vocabulary. A ring joins each synthetic mark to the next,
// wrapping at the end. There is no mapping from a mark to a particular note.
function template(band: '10–49' | '50–199' | '200+', marks: 6 | 8 | 12) {
  return Object.freeze({
    filename: 'graph-summary.json',
    band,
    illustration: 'ring',
    marks,
    summary: `${band} selected notes after suppression. Illustrative ring with synthetic links.`,
    warning: 'Size and changes between exports can still identify a project.',
  } as const);
}

const small = template('10–49', 6);
const medium = template('50–199', 8);
const large = template('200+', 12);

export type GraphExport = ReturnType<typeof template>;

function validVault(vault: unknown): boolean {
  return (
    typeof vault === 'string' &&
    /^(?:org|(?:person|agent|team)\/[a-z0-9][a-zA-Z0-9-]*)$/.test(vault)
  );
}

function validPath(path: unknown): boolean {
  return (
    typeof path === 'string' &&
    !path.includes('\0') &&
    !path.includes('\\') &&
    !path.startsWith('sources/') &&
    path.split('/').every((part) => part !== '' && part !== '.' && part !== '..')
  );
}

// Treat missing, inherited or non-boolean flags as unknown, even at a JS call site.
function flag(row: object, key: 'confirmed' | 'visible' | 'selected'): unknown {
  return Object.getOwnPropertyDescriptor(row, key)?.value;
}

function eligibleSize(selection: ExportRequest['selection'], readable: Set<string>): number {
  const groups = new Map<string, Set<string>>();
  for (const row of selection) {
    const { note } = row;
    const { vault } = note;
    // Never inspect the contents or selection state of an inaccessible note.
    if (!readable.has(vault)) continue;
    const visible = flag(row, 'visible');
    const selected = flag(row, 'selected');
    if (visible === false || selected === false) continue;
    if (visible !== true || selected !== true || note.cut !== undefined) return 0;
    const { path } = note;
    if (!Object.hasOwn(note, 'vault') || !Object.hasOwn(note, 'path') || !validPath(path)) return 0;
    const paths = groups.get(vault) ?? new Set<string>();
    paths.add(path);
    groups.set(vault, paths);
  }

  let total = 0;
  for (const paths of groups.values()) {
    if (paths.size >= 10) total += paths.size;
  }
  return total;
}

/** Only the returned template may reach a renderer. Null always means no export. */
export function buildGraphExport(input: ExportRequest): GraphExport | null {
  try {
    if (flag(input, 'confirmed') !== true) return null;
    const { viewer, selection } = input;
    if (viewer.status !== 'ready' || !Array.isArray(selection)) return null;
    const { session } = viewer;
    if (
      !Object.is(session.api, 1) ||
      session.cut !== undefined ||
      session.caller.cut !== undefined
    ) {
      return null;
    }
    const { vaults } = session;
    if (!Object.hasOwn(vaults, 'read') || vaults.cut !== undefined || !Array.isArray(vaults.read))
      return null;
    const readable = new Set<string>();
    for (const vault of vaults.read) {
      if (!validVault(vault)) return null;
      readable.add(vault);
    }

    const total = eligibleSize(selection, readable);
    if (total < 10) return null;
    if (total < 50) return small;
    if (total < 200) return medium;
    return large;
  } catch {
    // Even the message of a malformed input can contain private data.
    return null;
  }
}
