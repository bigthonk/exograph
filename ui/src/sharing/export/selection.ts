// What a person approves before anything public is made, and the one way from there to the
// boundary. Everything in this file stays private: only what `publicModels` returns, the
// boundary's own templates, goes on to a renderer.

import type { GraphNote, Session } from '../../api/generated';
import { buildGraphExport, type ExportRequest, type GraphExport } from '../privacy';

/** The notes of the recap's projects on one day, as the viewer may list them now. */
export interface Listing {
  /** `YYYY-MM-DD`: a note counts when one of its lines was in effect that day. */
  day: string;
  /** Each note once. */
  notes: readonly GraphNote[];
  /** False when a page, a vault or a part of an answer is missing. Nothing is made then. */
  complete: boolean;
  /** By `noteKey`: what the viewer's exclusions leave out, at either end. */
  excluded: ReadonlySet<string>;
  /** Notes that could not be looked through for what is excluded. They do not count. */
  unchecked: ReadonlySet<string>;
}

/** One fresh look at the server: who is asking, and both ends of the period. */
export interface ShareReading {
  session: Session;
  before: Listing;
  after: Listing;
}

/** The vaults ticked. None is until the person does it. */
export type Ticked = ReadonlySet<string>;

export interface Models {
  before: GraphExport | null;
  after: GraphExport | null;
}

export const noteKey = (vault: string, path: string) => JSON.stringify([vault, path]);
export const isSource = (note: GraphNote) => note.path.startsWith('sources/');
/** Shown on that day: the rule of the Atlas for a past day (docs/ui/DESIGN.md, 8.1). */
export const isVisible = (note: GraphNote) => note.valid_lines > 0;

/** Whose session this is, whatever it reaches. */
export function callerKey({ mode, caller }: Session): string {
  return JSON.stringify([mode, caller.actor, caller.chain]);
}

/** Whose view this is and what it reaches, as one string. Any change ends a preview. */
export function accessKey(session: Session): string {
  const { mode, caller, vaults, cut } = session;
  return JSON.stringify([
    mode,
    caller.actor,
    caller.chain,
    [...vaults.read].sort(),
    cut === true || caller.cut === true || vaults.cut === true,
  ]);
}

/** Both ends were listed whole. One that was not says nothing sure about the other. */
export function isWhole({ before, after }: ShareReading): boolean {
  return before.complete && after.complete;
}

function rowsOf(
  { notes, excluded, unchecked }: Listing,
  ticked: Ticked,
): ExportRequest['selection'] {
  return notes.map((note) => {
    const key = noteKey(note.vault, note.path);
    return {
      note,
      visible: isVisible(note),
      selected:
        ticked.has(note.vault) && !isSource(note) && !excluded.has(key) && !unchecked.has(key),
    };
  });
}

const countedOf = (listing: Listing, ticked: Ticked) =>
  rowsOf(listing, ticked).filter((row) => row.visible && row.selected);

/**
 * The public templates of an approved choice. Call it only for a choice the person has just
 * approved on a reading that is current. Null for an end that yields nothing.
 */
export function publicModels(reading: ShareReading, ticked: Ticked): Models {
  const model = (listing: Listing) =>
    buildGraphExport({
      confirmed: isWhole(reading),
      viewer: { status: 'ready', session: reading.session },
      selection: rowsOf(listing, ticked),
    });
  return { before: model(reading.before), after: model(reading.after) };
}

/**
 * Everything an approval rests on, as one string: the access, both days, and every note that
 * counts with all that the list says of it. When it is another one later, what was made from
 * it is thrown away.
 */
export function approvalKey(reading: ShareReading, ticked: Ticked): string {
  const counted = (listing: Listing) => [
    listing.day,
    listing.complete,
    countedOf(listing, ticked)
      .map(({ note }) => JSON.stringify(note))
      .sort(),
  ];
  return JSON.stringify([
    accessKey(reading.session),
    counted(reading.before),
    counted(reading.after),
  ]);
}

/** One vault as the private form lists it: what would count of it, and what would not. */
export interface VaultRow {
  vault: string;
  /** The notes that would count at each end, before small vaults are dropped. */
  before: number;
  after: number;
  /** The boundary drops the vault at that end: too few notes, or one it cannot judge. */
  droppedBefore: boolean;
  droppedAfter: boolean;
  /** Notes in effect at either end that the exclusions leave out. */
  excluded: number;
  /** Notes in effect at either end that could not be looked through for what is excluded. */
  unchecked: number;
}

/** The vaults of a reading, in the order the session names them. */
export function vaultRows(reading: ShareReading): VaultRow[] {
  const { before, after } = reading;
  const listed = new Set([...before.notes, ...after.notes].map((note) => note.vault));
  return reading.session.vaults.read
    .filter((vault) => listed.has(vault))
    .map((vault) => {
      const only = new Set([vault]);
      const models = publicModels(reading, only);
      const shown = [...before.notes, ...after.notes]
        .filter((note) => note.vault === vault && isVisible(note) && !isSource(note))
        .map((note) => noteKey(vault, note.path));
      const left = (why: ReadonlySet<string>) => new Set(shown.filter((key) => why.has(key))).size;
      return {
        vault,
        before: countedOf(before, only).length,
        after: countedOf(after, only).length,
        droppedBefore: models.before === null,
        droppedAfter: models.after === null,
        excluded: left(after.excluded),
        unchecked: left(after.unchecked),
      };
    });
}
