// Some journeys need a piece of issue 34 that another stream is still building (a route
// or a view). Each such journey first asks the running server or page whether that
// piece is there. When it is not, the journey is marked `fixme` with the owner and the
// reason, and the run lists it: it starts running by itself on the day the piece
// lands. `E2E_STRICT=1` turns every such gap into a failure instead.
//
// docs/ui/ACCEPTANCE.md lists the same gaps, by owner.

import { test } from '@playwright/test';

const strict = process.env['E2E_STRICT'] === '1';

/** Marks the running test `fixme` (or fails it under E2E_STRICT) when `present` is false. */
export function needs(present: boolean, owner: string, what: string): void {
  if (present) return;
  const reason = `missing on this build (${owner}): ${what}`;
  if (strict) throw new Error(reason);
  test.info().annotations.push({ type: 'missing', description: reason });
  test.fixme(true, reason);
}
