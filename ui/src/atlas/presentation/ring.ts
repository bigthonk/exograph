import type { Session } from '../../api/generated';
import { buildGraphExport, type GraphExport } from '../../sharing/privacy';
import type { AtlasSnapshot } from '../data';
import type { DisplayFrame } from '../display';
import { passes, type Filters, type Scene } from '../model';

export interface MapView {
  scene: Scene;
  filters: Filters;
  focusedVault: string | null;
  snapshot: AtlasSnapshot;
}

/** Only called by the button confirming all filtered notes of this one vault. */
export function confirmedRing(
  { scene, filters, focusedVault, snapshot }: MapView,
  session: Session,
) {
  if (
    !focusedVault ||
    snapshot.status !== 'ready' ||
    snapshot.error ||
    snapshot.overview?.cut !== false ||
    snapshot.asOf !== null ||
    snapshot.pendingAsOf !== undefined ||
    snapshot.asOfError
  )
    return null;
  const vault = snapshot.vaults.get(focusedVault);
  if (
    vault?.status !== 'ready' ||
    snapshot.overview.vaults.find(({ id }) => id === focusedVault)?.notes !== vault.total ||
    vault.refreshing ||
    vault.asOf !== null ||
    vault.partial ||
    vault.cut ||
    vault.folder !== null
  )
    return null;
  const selection = [];
  for (const placed of scene.notes.values()) {
    if (placed.note.vault !== focusedVault) continue;
    selection.push({
      note: placed.note,
      selected: true,
      visible: passes(filters, placed, focusedVault),
    });
  }
  if (selection.length !== vault.total) return null;
  return buildGraphExport({ viewer: { status: 'ready', session }, confirmed: true, selection });
}

/** No coordinates or links from Atlas cross the public renderer boundary. */
export function ringFrame({ marks }: GraphExport): DisplayFrame {
  const nodes = Array.from({ length: marks }, (_, i) => {
    const angle = (2 * Math.PI * i) / marks;
    return { id: String(i), x: 200 * Math.sin(angle), y: -200 * Math.cos(angle), r: 7 };
  });
  return { nodes, links: nodes.map(({ id }, i) => ({ from: id, to: String((i + 1) % marks) })) };
}
