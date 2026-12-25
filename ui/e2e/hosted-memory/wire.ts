// The network between a browser and the hosted server: a relay on loopback that passes
// bytes both ways and can be cut. Playwright's own offline switch leaves a stream that is
// already open alone, which is just the connection a reconnect journey has to lose. The
// server stays up through a cut, and the writer, who does not come this way, goes on.

import { type AddressInfo, type Server, type Socket, connect, createServer } from 'node:net';

export class Wire {
  private readonly relay: Server;
  private readonly sockets = new Set<Socket>();
  private to: number;
  private whole = true;

  private constructor(relay: Server, to: number) {
    this.relay = relay;
    this.to = to;
  }

  /** A relay to the server at `origin`. */
  static async to(origin: string): Promise<Wire> {
    const relay = createServer();
    const wire = new Wire(relay, Number(new URL(origin).port));
    relay.on('connection', (socket) => {
      wire.accept(socket);
    });
    await new Promise<void>((resolve, reject) => {
      relay.once('error', reject);
      relay.listen(0, '127.0.0.1', resolve);
    });
    return wire;
  }

  /** Where the browser finds the server. It stays the same whatever the wire leads to. */
  get origin(): string {
    return `http://127.0.0.1:${(this.relay.address() as AddressInfo).port}`;
  }

  private accept(near: Socket) {
    if (!this.whole) {
      near.destroy();
      return;
    }
    const far = connect(this.to, '127.0.0.1');
    for (const [socket, other] of [
      [near, far],
      [far, near],
    ] as const) {
      this.sockets.add(socket);
      socket.on('error', () => other.destroy());
      socket.on('close', () => {
        this.sockets.delete(socket);
        other.destroy();
      });
      socket.pipe(other);
    }
  }

  /** Drops every connection, and every new one until `mend`. */
  cut(): void {
    this.whole = false;
    for (const socket of this.sockets) socket.destroy();
  }

  /** Lets connections through again: to the same server, or to the one at `origin`. */
  mend(origin?: string): void {
    if (origin !== undefined) this.to = Number(new URL(origin).port);
    this.whole = true;
  }

  async close(): Promise<void> {
    this.cut();
    await new Promise<void>((resolve) => {
      this.relay.close(() => {
        resolve();
      });
    });
  }
}
