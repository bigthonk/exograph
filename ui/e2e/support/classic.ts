// Journeys for the Classic tree, toolbar, filters, live canvas and their shortcuts.
// Constellation and onboarding use the unmodified first-visit context in test.ts.
import type { BrowserContext } from '@playwright/test';
import { test as base, newContext as freshContext } from './test.ts';

export * from './test.ts';

async function preferClassic(context: BrowserContext) {
  await context.addInitScript(() => {
    if (location.protocol === 'http:' && !localStorage.getItem('exograph.atlas.skin')) {
      localStorage.setItem('exograph.atlas.skin', 'classic');
    }
  });
}

export const test = base.extend({
  context: async ({ context }, use) => {
    await preferClassic(context);
    await use(context);
  },
});

export async function newContext(...args: Parameters<typeof freshContext>) {
  const context = await freshContext(...args);
  await preferClassic(context);
  return context;
}
