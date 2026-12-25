// A WebM file from encoded pictures: one silent video track and an index to seek by. The
// file holds the size, the length, the codec and the pictures. It has no title, no date, no
// tag and no name but "Exograph" where the format demands the writer's.
// Format: RFC 9559 (Matroska) over RFC 8794 (EBML), as WebM restricts it.

export type WebmCodec = 'V_VP9' | 'V_VP8';

export interface WebmTrack {
  codec: WebmCodec;
  width: number;
  height: number;
  fps: number;
}

interface Cluster {
  /** Milliseconds from the start of the movie. */
  time: number;
  parts: Uint8Array<ArrayBuffer>[];
  size: number;
}

const APP = 'Exograph';
/** A picture's time within its cluster is a signed 16-bit number of milliseconds. */
const CLUSTER_MS = 30_000;

export class WebmWriter {
  readonly #track: WebmTrack;
  #clusters: Cluster[] = [];
  #last = -1;
  /** Pictures taken. */
  pictures = 0;
  /** Bytes of pictures held. */
  bytes = 0;

  constructor(track: WebmTrack) {
    this.#track = track;
  }

  /** Takes the next picture. Times rise, and the first picture stands on its own (`key`). */
  add(picture: { ms: number; key: boolean; data: Uint8Array<ArrayBuffer> }): void {
    const { ms, key, data } = picture;
    if (!Number.isInteger(ms) || ms <= this.#last) throw new Error('A picture is out of order.');
    let cluster = this.#clusters.at(-1);
    if (key || !cluster || ms - cluster.time > CLUSTER_MS) {
      if (!cluster && !key) throw new Error('The first picture needs another one.');
      cluster = { time: ms, parts: [], size: 0 };
      this.#clusters.push(cluster);
    }
    const relative = ms - cluster.time;
    // Track 1, the time in the cluster, and whether the picture stands on its own.
    const head = Uint8Array.of(0x81, relative >> 8, relative & 0xff, key ? 0x80 : 0);
    const block = join([id(0xa3), length(head.length + data.length), head]);
    cluster.parts.push(block, data);
    cluster.size += block.length + data.length;
    this.#last = ms;
    this.pictures += 1;
    this.bytes += block.length + data.length;
  }

  /** The file, of a movie `durationMs` long. */
  finish(durationMs: number): Blob {
    const { codec, width, height, fps } = this.#track;
    const header = element(0x1a45dfa3, [
      element(0x4286, uint(1)), // EBMLVersion
      element(0x42f7, uint(1)), // EBMLReadVersion
      element(0x42f2, uint(4)), // EBMLMaxIDLength
      element(0x42f3, uint(8)), // EBMLMaxSizeLength
      element(0x4282, ascii('webm')), // DocType
      element(0x4287, uint(4)), // DocTypeVersion
      element(0x4285, uint(2)), // DocTypeReadVersion
    ]);
    const info = element(0x1549a966, [
      element(0x2ad7b1, uint(1_000_000)), // TimestampScale: milliseconds
      element(0x4489, float64(durationMs)), // Duration
      element(0x4d80, ascii(APP)), // MuxingApp
      element(0x5741, ascii(APP)), // WritingApp
    ]);
    const tracks = element(0x1654ae6b, [
      element(0xae, [
        element(0xd7, uint(1)), // TrackNumber
        element(0x73c5, uint(1)), // TrackUID
        element(0x83, uint(1)), // TrackType: video
        element(0x9c, uint(0)), // FlagLacing
        element(0x22b59c, ascii('und')), // Language
        element(0x86, ascii(codec)), // CodecID
        element(0x23e383, uint(Math.round(1_000_000_000 / fps))), // DefaultDuration
        element(0xe0, [element(0xb0, uint(width)), element(0xba, uint(height))]), // Video
      ]),
    ]);

    const clusters = this.#clusters.map((c) => {
      const time = element(0xe7, uint(c.time));
      const head = join([id(0x1f43b675), length(time.length + c.size), time]);
      return { head, parts: c.parts, time: c.time, size: head.length + c.size };
    });
    // The index stands before what it points at. Its positions have a fixed width, so its
    // own size does not depend on them.
    const cues = (at: number) => {
      let position = at;
      return element(
        0x1c53bb6b,
        clusters.map((c) => {
          const place = element(0xb7, [element(0xf7, uint(1)), element(0xf1, uint64(position))]);
          position += c.size;
          return element(0xbb, [element(0xb3, uint(c.time)), place]);
        }),
      );
    };
    const index = cues(info.length + tracks.length + cues(0).length);
    const content = clusters.reduce(
      (sum, c) => sum + c.size,
      info.length + tracks.length + index.length,
    );
    return new Blob(
      [
        header,
        join([id(0x18538067), length(content)]), // Segment
        info,
        tracks,
        index,
        ...clusters.flatMap((c) => [c.head, ...c.parts]),
      ],
      { type: 'video/webm' },
    );
  }
}

/** An element's id, which already carries its own length. */
function id(value: number): Uint8Array<ArrayBuffer> {
  return uint(value);
}

/** An element's length in eight bytes, the longest form: one bit, then 56 bits of number. */
function length(value: number): Uint8Array<ArrayBuffer> {
  const bytes = uint64(value);
  bytes[0] = 0x01;
  return bytes;
}

function element(
  tag: number,
  content: Uint8Array<ArrayBuffer> | Uint8Array<ArrayBuffer>[],
): Uint8Array<ArrayBuffer> {
  const body = Array.isArray(content) ? join(content) : content;
  return join([id(tag), length(body.length), body]);
}

/** A whole number in as few bytes as hold it. */
function uint(value: number): Uint8Array<ArrayBuffer> {
  const bytes = uint64(value);
  const first = bytes.findIndex((b) => b !== 0);
  return bytes.slice(first < 0 ? 7 : first);
}

function uint64(value: number): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(8);
  new DataView(bytes.buffer).setBigUint64(0, BigInt(value));
  return bytes;
}

function float64(value: number): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(8);
  new DataView(bytes.buffer).setFloat64(0, value);
  return bytes;
}

function ascii(text: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(text, (c) => c.charCodeAt(0));
}

function join(parts: readonly Uint8Array[]): Uint8Array<ArrayBuffer> {
  const all = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const part of parts) {
    all.set(part, at);
    at += part.length;
  }
  return all;
}
