// Some journeys need a piece of issue 34 that another stream is still building (a route
// or a view). Each such journey first asks the running server or page whether that
// piece is there. When it is not, the journey is marked `fixme` with the owner and the
// reason, and the run lists it: it starts running by itself on the day the piece
// lands. `E2E_STRICT=1` turns every such gap into a failure instead.
//
// docs/ui/ACCEPTANCE.md lists the same gaps, by owner.

import { type Page, test } from '@playwright/test';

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

/** Whether the server serves `GET /api/<route>`. */
export async function servesRoute(server: UiServer, route: string): Promise<boolean> {
  const response = await fetch(`${server.origin}/api/${route}`, {
    headers: { authorization: `Bearer ${server.token}` },
  });
  return response.status !== 404 && response.status !== 405;
}

/** Whether the Inspector view loads a note: its line list, a listbox, appears. */
export async function inspectorLoadsNotes(
  page: Page,
  server: UiServer,
  vault: string,
  note: string,
) {
  await page.goto(
    server.link(`/inspect?vault=${encodeURIComponent(vault)}&note=${encodeURIComponent(note)}`),
  );
  return page
    .getByRole('listbox')
    .first()
    .waitFor({ timeout: 8_000 })
    .then(
      () => true,
      () => false,
    );
}

/** Whether the Search view answers a query with a list of hits. */
export async function searchListsHits(page: Page, server: UiServer, query: string) {
  await page.goto(server.link(`/search?q=${encodeURIComponent(query)}`));
  return page
    .getByRole('main')
    .getByRole('list')
    .getByRole('link')
    .first()
    .waitFor({ timeout: 8_000 })
    .then(
      () => true,
      () => false,
    );
}
