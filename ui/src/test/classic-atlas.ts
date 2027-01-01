// These suites exercise Classic's tree, filters, timeline and live controls.
import { beforeEach } from 'vitest';

beforeEach(() => {
  localStorage.setItem('exograph.atlas.skin', 'classic');
});
