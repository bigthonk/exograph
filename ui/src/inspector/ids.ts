// Element ids of the inspector's line list, shared by the list and the page that moves
// focus into it.

export const optionId = (number: number) => `inspector-line-${String(number)}`;
export const textLineId = (number: number) => `inspector-text-${String(number)}`;
export const provisionalId = (lineId: string) => `inspector-pending-${lineId}`;

/** A line appended through the inspector that the index has not listed yet (spec 8.4). */
export interface ProvisionalRow {
  line_id: string;
  /** The line exactly as the server wrote it. */
  text: string | undefined;
}
