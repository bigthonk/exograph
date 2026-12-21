// Some journeys need a piece of issue 34 that another stream is still building (a route
// or a view). Each such journey first asks the running server or page whether that
// piece is there. When it is not, the journey is marked `fixme` with the owner and the
// reason, and the run lists it: it starts running by itself on the day the piece
// lands. `E2E_STRICT=1` turns every such gap into a failure instead.
//
// docs/ui/ACCEPTANCE.md lists the same gaps, by owner.

import { test } from '@playwright/test';

import type { UiServer } from './exograph.ts';

const strict = process.env['E2E_STRICT'] === '1';

/** Marks the running test `fixme` (or fails it under E2E_STRICT) when `present` is false. */
export function needs(present: boolean, owner: string, what: string): void {
  if (present) return;
  const reason = `missing on this build (${owner}): ${what}`;
  if (strict) throw new Error(reason);
  test.info().annotations.push({ type: 'missing', description: reason });
  test.fixme(true, reason);
}

/** Whether the server serves `POST /api/session/new`, the write session every composer opens. */
export async function servesWriteSessions(server: UiServer): Promise<boolean> {
  const response = await fetch(`${server.origin}/api/session/new`, {
    method: 'POST',
    headers: { authorization: `Bearer ${server.token}`, 'content-type': 'application/json' },
    body: '{}',
  });
  const body = (await response.json().catch(() => null)) as { session?: string } | null;
  if (response.ok && body?.session) {
    await fetch(`${server.origin}/api/session/${body.session}`, {
      method: 'DELETE',
      headers: { authorization: `Bearer ${server.token}` },
    });
    return true;
  }
  return false;
}
