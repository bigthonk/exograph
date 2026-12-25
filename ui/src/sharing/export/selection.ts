// What a person approves before anything public is made, and the one way from there to the
// boundary. Everything in this file stays private: only what `publicModels` returns, the
// boundary's own templates, goes on to a renderer.

import type { GraphNote, Session } from '../../api/generated';
import {
  excludesCategory,
  excludesPath,
  excludesText,
  type Rules,
} from '../../briefing/rediscovery/exclusions';
import { buildGraphExport, type ExportRequest, type GraphExport } from '../privacy';

/** The notes of the recap's projects on one day, as the viewer may list them now. */
export interface Listing {
  /** `YYYY-MM-DD`: a note counts when one of its lines was in effect that day. */
  day: string;
  /** Each note once. */
  notes: readonly GraphNote[];
  /** False when a page, a vault or a part of an answer is missing. Nothing is made then. */
  complete: boolean;
}

/** One fresh look at the server: who is asking, and both ends of the period. */
export interface ShareReading {
  session: Session;
  before: Listing;
  after: Listing;
}

/** The person's part of a selection. */
export interface Choice {
  /** The vaults ticked. None is until the person does it. */
  vaults: ReadonlySet<string>;
  rules: Rules;
}

export interface Models {
  before: GraphExport | null;
  after: GraphExport | null;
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

const isSource = (note: GraphNote) => note.path.startsWith('sources/');
/** Shown on that day: the rule of the Atlas for a past day (docs/ui/DESIGN.md, 8.1). */
const isVisible = (note: GraphNote) => note.valid_lines > 0;

function isExcluded(note: GraphNote, rules: Rules): boolean {
  return (
    excludesPath(rules, note.path) ||
    excludesText(rules, note.title) ||
    note.categories.some((category) => excludesCategory(rules, category))
  );
}

function rowsOf({ notes }: Listing, { vaults, rules }: Choice): ExportRequest['selection'] {
  return notes.map((note) => ({
    note,
    visible: isVisible(note),
    selected: vaults.has(note.vault) && !isSource(note) && !isExcluded(note, rules),
  }));
}

/**
 * The public templates of an approved choice. Call it only for a choice the person has just
 * approved on a reading that is current. Null for an end that yields nothing.
 */
export function publicModels({ session, before, after }: ShareReading, choice: Choice): Models {
  const model = (listing: Listing) =>
    buildGraphExport({
      confirmed: listing.complete,
      viewer: { status: 'ready', session },
      selection: rowsOf(listing, choice),
    });
  return { before: model(before), after: model(after) };
}

/**
 * Everything an approval rests on, as one string: the access, both days, and every note that
 * counts. When it is another one later, what was made from it is thrown away.
 */
export function approvalKey(reading: ShareReading, choice: Choice): string {
  const counted = (listing: Listing) => [
    listing.day,
    listing.complete,
    rowsOf(listing, choice)
      .filter((row) => row.visible && row.selected)
      .map(({ note }) => JSON.stringify([note.vault, note.path, note.cut === true]))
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
  /** Notes at the end of the period that the exclusions leave out. */
  excluded: number;
}

/** The vaults of a reading, in the order the session names them. */
export function vaultRows(reading: ShareReading, rules: Rules): VaultRow[] {
  const listed = new Set(
    [...reading.before.notes, ...reading.after.notes].map((note) => note.vault),
  );
  return reading.session.vaults.read
    .filter((vault) => listed.has(vault))
    .map((vault) => {
      const only: Choice = { vaults: new Set([vault]), rules };
      const count = (listing: Listing) =>
        rowsOf(listing, only).filter((row) => row.visible && row.selected).length;
      const models = publicModels(reading, only);
      const excluded = reading.after.notes.filter(
        (n) => n.vault === vault && isVisible(n) && !isSource(n) && isExcluded(n, rules),
      ).length;
      return {
        vault,
        before: count(reading.before),
        after: count(reading.after),
        droppedBefore: models.before === null,
        droppedAfter: models.after === null,
        excluded,
      };
    });
}
