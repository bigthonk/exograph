import { expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { TODAY, VAULT, refused, ternClient, type Override } from './testing';
import { watched } from './watched';

/** The watched client over a gate that the test opens. */
function gated(override?: Override) {
  let open: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    open = resolve;
  });
  const onRefused = vi.fn();
  const api = watched(ternClient(override), { onRefused, settled: () => gate });
  const said: string[] = [];
  api.get('graph', { vault: VAULT, as_of: TODAY }).then(
    () => said.push('answered'),
    () => said.push('failed'),
  );
  const wait = () => new Promise((resolve) => setTimeout(resolve, 5));
  return { open, onRefused, said, wait };
}

it.each<[string, Override | undefined, string, number]>([
  ['an answer', undefined, 'answered', 0],
  ['a refusal', () => refused(), 'failed', 1],
  ['another failure', () => new ApiError(500, 'internal', 'broken'), 'failed', 0],
])('holds %s back while a refusal is looked into', async (_, override, then, told) => {
  const { open, onRefused, said, wait } = gated(override);
  await wait();
  expect(said).toEqual([]);
  expect(onRefused).toHaveBeenCalledTimes(told);
  open();
  await wait();
  expect(said).toEqual([then]);
});
