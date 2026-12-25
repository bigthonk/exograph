// What a movie is made from, and what an export gives back. The renderer reads the fields
// named here and nothing else: what a caller's objects hold besides them is never looked at.

/** A point of the graph. Its id matches it between frames and is never drawn or written out. */
export interface MovieNode {
  id: string;
  /** Its place, in any unit: every frame shares one plane, x to the right and y down. */
  x: number;
  y: number;
  /** Its radius, in the unit of x and y. Without one, every point is drawn alike. */
  r?: number | undefined;
}

/** A line between two points of the same frame. */
export interface MovieEdge {
  from: string;
  to: string;
}

/** The whole graph as it stood at one time. */
export interface MovieFrame {
  /** When, on any scale that rises: milliseconds, or the number of a week. Never drawn. */
  at: number;
  nodes: readonly MovieNode[];
  edges: readonly MovieEdge[];
}

/** One line of text under the graph, from its time until the next caption's. */
export interface MovieCaption {
  /** On the scale of the frames' `at`. */
  at: number;
  text: string;
}

export interface MovieInput {
  /** In order of `at`. */
  frames: readonly MovieFrame[];
  captions?: readonly MovieCaption[] | undefined;
  /** The time the movie covers; without it, from the first frame to the last. */
  period?: { from: number; to: number } | undefined;
}

export interface MovieLook {
  /** 5,000 to 60,000; 30,000 without it. */
  durationMs?: number | undefined;
  /** 10 to 60; 30 without it. */
  fps?: number | undefined;
  /**
   * Even numbers from 160 to 1920, with at most the pixels of 1920 by 1080; 1280 by 720
   * without them.
   */
  width?: number | undefined;
  height?: number | undefined;
  theme?: 'light' | 'dark' | undefined;
  /** `reduced`: points and lines fade in, and nothing on the picture moves. */
  motion?: 'full' | 'reduced' | undefined;
}

export interface MovieOptions extends MovieLook {
  /** `video` where the browser can encode one (the default), or the closing picture alone. */
  format?: 'video' | 'still' | undefined;
  signal?: AbortSignal | undefined;
  /** Called after each picture of the video is handed over: `done` of `total`. */
  onProgress?: ((progress: { done: number; total: number }) => void) | undefined;
  /** The most bytes the video file may have; 48 MiB without it. */
  maxBytes?: number | undefined;
}

/** Why an export is a still: it was asked for, or the video could not be made here. */
export type StillReason =
  'asked-for' | 'no-encoder' | 'low-memory' | 'encoder-failed' | 'too-large';

interface MovieFile {
  blob: Blob;
  /** The same for every export: a file name says nothing about the graph. */
  fileName: string;
  width: number;
  height: number;
  /** What the picture shows, in words, for the page that offers it. */
  description: string;
}

export type MovieResult =
  | (MovieFile & { kind: 'video'; durationMs: number; pictures: number })
  | (MovieFile & { kind: 'still'; reason: StillReason });

export type MovieErrorCode =
  'bad-frames' | 'bad-period' | 'bad-caption' | 'bad-options' | 'too-many' | 'no-canvas';

/**
 * An input the renderer refuses, or a browser it cannot draw in. The message names a place
 * in the input by number and never repeats an id, a caption or a time.
 */
export class MovieError extends Error {
  override readonly name = 'MovieError';
  readonly code: MovieErrorCode;

  constructor(code: MovieErrorCode, message: string) {
    super(message);
    this.code = code;
  }
}
