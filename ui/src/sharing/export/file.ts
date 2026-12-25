// One public file from the boundary's templates, by the real renderers. It takes no notes
// and no words of a person, so it has none to lose. The file lives in memory until it is
// saved or let go: nothing here stores, sends or downloads it.

import { exportMovie, type MovieInput, type MovieLook, type StillReason } from '../movie';
import { plainPng } from '../movie/png';
import { renderPortrait } from '../portrait';
import type { GraphExport } from '../privacy';
import { movieInput, portraitInput } from './art';
import type { Models } from './selection';

export type Kind = 'single' | 'pair' | 'movie';

export interface Look {
  kind: Kind;
  /** For the pictures; a movie has its own format. */
  format: 'png' | 'svg';
  theme: 'light' | 'dark';
  /** For the movie: marks fade in and out, and nothing on it moves. */
  gentle: boolean;
}

/** Twelve seconds are enough for at most twelve steps. */
const MOVIE_MS = 12_000;

/** How the page draws the file again, from the file's own bytes wherever it can. */
export type Preview =
  | { from: 'png'; blob: Blob }
  | { from: 'svg'; svg: string }
  /** The policy of the app's pages plays no video, so its pictures are drawn once more. */
  | { from: 'movie'; input: MovieInput; look: MovieLook };

export interface PublicFile {
  blob: Blob;
  /** One of six fixed names. */
  fileName: string;
  width: number;
  height: number;
  /** What the file shows, in words that are as public as the file. */
  words: string;
  preview: Preview;
  /** Set when a movie was asked for and a picture came out. */
  still: StillReason | null;
}

/** The templates a kind needs, or null when one is missing: another kind never steps in. */
export function modelsFor(
  kind: Kind,
  { before, after }: Models,
): { before: GraphExport | null; after: GraphExport } | null {
  if (!after) return null;
  if (kind === 'single') return { before: null, after };
  return before ? { before, after } : null;
}

export async function makeFile(
  models: Models,
  look: Look,
  signal: AbortSignal,
  onProgress: (part: number) => void,
): Promise<PublicFile> {
  signal.throwIfAborted();
  const chosen = modelsFor(look.kind, models);
  if (!chosen) throw new Error('Nothing public to draw.');
  const { before, after } = chosen;
  const words = before ? `Before: ${before.summary} After: ${after.summary}` : after.summary;

  if (look.kind === 'movie' && before) {
    const input = movieInput(before, after);
    const movieLook: MovieLook = {
      durationMs: MOVIE_MS,
      theme: look.theme,
      motion: look.gentle ? 'reduced' : 'full',
    };
    const made = await exportMovie(input, {
      ...movieLook,
      signal,
      onProgress: ({ done, total }) => onProgress(done / total),
    });
    const { blob, fileName, width, height, description } = made;
    return {
      ...{ blob, fileName, width, height },
      // A closing picture shows one end, and its words speak of that one alone.
      words: `${made.kind === 'video' ? words : after.summary} ${description}`,
      preview:
        made.kind === 'video' ? { from: 'movie', input, look: movieLook } : { from: 'png', blob },
      still: made.kind === 'still' ? made.reason : null,
    };
  }

  const portrait = renderPortrait(portraitInput(after, before), look.theme);
  const { width, height, svg, summary } = portrait;
  const name = before ? 'graph-before-after' : 'graph-portrait';
  const common = { width, height, words: `${words} ${summary}`, still: null };
  if (look.format === 'svg') {
    const blob = new Blob([svg], { type: 'image/svg+xml' });
    return { ...common, blob, fileName: `${name}.svg`, preview: { from: 'svg', svg } };
  }
  const drawn = await portrait.png();
  // A browser may add notes of its own to a picture. Only the parts that draw it stay.
  const blob = plainPng(new Uint8Array(await drawn.arrayBuffer()));
  signal.throwIfAborted();
  if (!blob) throw new Error('This browser could not write the picture.');
  return { ...common, blob, fileName: `${name}.png`, preview: { from: 'png', blob } };
}

/** How long the browser is given to take the file over from the page. */
const HAND_OVER_MS = 10_000;

/** Hands the file to the browser's own download. Only a press of Save leads here. */
export function saveFile({ blob, fileName }: PublicFile): void {
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    document.body.append(link);
    link.click();
    link.remove();
  } finally {
    setTimeout(() => {
      URL.revokeObjectURL(url);
    }, HAND_OVER_MS);
  }
}
