// The public file on the page before it is saved. A picture is decoded from the very bytes
// that Save hands over. The app's content security policy refuses `blob:` images and videos,
// so both are drawn: pictures on a canvas, the vector file as its own elements, and the
// movie by the code that drew the file.

import { useEffect, useId, useMemo, useRef, useState } from 'react';

import { drawMovie, planMovie } from '../movie';
import type { Preview as Source, PublicFile } from './file';

/** Wide enough for the page. The file has more pixels than anybody sees here. */
const SHOWN = 1200;

const FRAME = 'h-auto max-h-[70vh] w-full rounded-md border border-line object-contain';

interface Shown {
  words: string;
  /** The drawing is on the page. */
  onShown: () => void;
  /** It cannot be drawn here. */
  onBroken: () => void;
}

export function Preview({ file, ...on }: { file: PublicFile } & Omit<Shown, 'words'>) {
  const { preview, words } = file;
  if (preview.from === 'svg') return <Vector svg={preview.svg} words={words} {...on} />;
  if (preview.from === 'movie') return <Movie {...preview} words={words} {...on} />;
  return <Picture blob={preview.blob} words={words} {...on} />;
}

/** The latest of the two answers, for an effect that must not run again for a new one. */
function useAnswer({ onShown, onBroken }: Omit<Shown, 'words'>) {
  const latest = useRef({ onShown, onBroken });
  useEffect(() => {
    latest.current = { onShown, onBroken };
  });
  return latest;
}

/** A canvas with no size holds no pixels, also before it is collected. */
function empty(canvas: HTMLCanvasElement) {
  canvas.width = 0;
  canvas.height = 0;
}

function Picture({ blob, words, ...on }: { blob: Blob } & Shown) {
  const ref = useRef<HTMLCanvasElement>(null);
  const answer = useAnswer(on);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let gone = false;
    const show = async () => {
      const image = await createImageBitmap(blob, { resizeWidth: SHOWN, resizeQuality: 'high' });
      try {
        // Asked through a function: the page can move on while the picture is opened.
        if ((() => gone)()) return;
        canvas.width = image.width;
        canvas.height = image.height;
        const ctx = canvas.getContext('2d');
        if (!ctx) throw new Error('No canvas to draw on.');
        ctx.drawImage(image, 0, 0);
        answer.current.onShown();
      } finally {
        image.close();
      }
    };
    show().catch(() => {
      // A file the browser cannot open again is not offered.
      if (!gone) answer.current.onBroken();
    });
    return () => {
      gone = true;
      empty(canvas);
    };
  }, [blob, answer]);
  return <canvas ref={ref} role="img" aria-label={words} className={FRAME} />;
}

function Vector({ svg, words, ...on }: { svg: string } & Shown) {
  const ref = useRef<HTMLDivElement>(null);
  const answer = useAnswer(on);
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const { documentElement: drawing } = new DOMParser().parseFromString(svg, 'image/svg+xml');
    if (!(drawing instanceof SVGSVGElement)) {
      answer.current.onBroken();
      return;
    }
    // Its size in pixels is that of the print. The page shows it as wide as there is room.
    drawing.removeAttribute('width');
    drawing.removeAttribute('height');
    drawing.setAttribute('class', FRAME);
    drawing.setAttribute('aria-hidden', 'true');
    box.replaceChildren(document.importNode(drawing, true));
    answer.current.onShown();
    return () => {
      box.replaceChildren();
    };
  }, [svg, answer]);
  return <div ref={ref} role="img" aria-label={words} />;
}

function Movie({ input, look, words, ...on }: Extract<Source, { from: 'movie' }> & Shown) {
  const ref = useRef<HTMLCanvasElement>(null);
  const answer = useAnswer(on);
  const id = useId();
  // The closing picture first. Nothing plays by itself, whatever the motion setting.
  const [percent, setPercent] = useState(100);
  const plan = useMemo(() => planMovie(input, look), [input, look]);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    canvas.width = plan.width;
    canvas.height = plan.height;
    return () => {
      empty(canvas);
    };
  }, [plan]);
  useEffect(() => {
    const ctx = ref.current?.getContext('2d');
    if (!ctx) {
      answer.current.onBroken();
      return;
    }
    drawMovie(ctx, plan, (plan.durationMs * percent) / 100);
    answer.current.onShown();
  }, [plan, percent, answer]);
  const seconds = Math.round((plan.durationMs * percent) / 10_000) / 10;
  return (
    <div className="flex flex-col gap-2">
      <canvas ref={ref} role="img" aria-label={words} className={FRAME} />
      <label htmlFor={id} className="text-sm text-fg-muted">
        Look through the movie: drawn here by the code that made the file, which this page cannot
        play.
      </label>
      <input
        id={id}
        type="range"
        min={0}
        max={100}
        value={percent}
        onChange={(event) => {
          setPercent(Number(event.target.value));
        }}
        aria-valuetext={`${seconds} of ${plan.durationMs / 1000} seconds`}
      />
    </div>
  );
}
