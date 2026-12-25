import { type AddressInfo } from 'node:net';
import { type Server, createServer } from 'node:http';

import { afterEach, expect, it } from 'vitest';

import { Wire } from './wire.ts';

const open: Array<{ close: () => unknown }> = [];
afterEach(async () => {
  for (const each of open.splice(0).reverse()) await each.close();
});

/** A server that says `name`, and at /stream sends one piece and stays open. */
async function serving(name: string): Promise<string> {
  const server: Server = createServer((request, response) => {
    if (request.url === '/stream') response.write(name);
    else response.end(name);
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  open.push({
    close: () => {
      server.closeAllConnections();
      server.close();
    },
  });
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}

const text = async (origin: string) => (await fetch(origin)).text();

it('passes answers on, and cuts a stream that is already open', async () => {
  const wire = await Wire.to(await serving('first'));
  open.push(wire);
  expect(await text(wire.origin)).toBe('first');
  const reader = (await fetch(`${wire.origin}/stream`)).body?.getReader();
  expect(new TextDecoder().decode((await reader?.read())?.value)).toBe('first');
  const next = reader?.read();
  wire.cut();
  await expect(next).rejects.toThrow();
  await expect(fetch(wire.origin)).rejects.toThrow();
});

it('leads to the same server again when mended, or to another at the same address', async () => {
  const wire = await Wire.to(await serving('first'));
  open.push(wire);
  const { origin } = wire;
  wire.cut();
  wire.mend();
  expect(await text(origin)).toBe('first');
  wire.cut();
  wire.mend(await serving('second'));
  expect(wire.origin).toBe(origin);
  expect(await text(origin)).toBe('second');
});
