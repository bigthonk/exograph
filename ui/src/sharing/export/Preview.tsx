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

export function Preview({ file, onBroken }: { file: PublicFile; onBroken: () => void }) {
  const { preview, words } = file;
  if (preview.from === 'svg') return <Vector svg={preview.svg} words={words} onBroken={onBroken} />;
  if (preview.from === 'movie') return <Movie {...preview} words={words} />;
  return <Picture blob={preview.blob} words={words} onBroken={onBroken} />;
}

/** A canvas with no size holds no pixels, also before it is collected. */
function empty(canvas: HTMLCanvasElement) {
  canvas.width = 0;
  canvas.height = 0;
}

function Picture({ blob, words, onBroken }: { blob: Blob; words: string; onBroken: () => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const broken = useRef(onBroken);
  useEffect(() => {
    broken.current = onBroken;
  });
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let gone = false;
    createImageBitmap(blob, { resizeWidth: SHOWN, resizeQuality: 'high' }).then(
      (image) => {
        if (!gone) {
          canvas.width = image.width;
          canvas.height = image.height;
          canvas.getContext('2d')?.drawImage(image, 0, 0);
          canvas.dataset['shown'] = 'true';
        }
        image.close();
      },
      () => {
        // A file the browser cannot open again is not offered.
        if (!gone) broken.current();
      },
    );
    return () => {
      gone = true;
      empty(canvas);
    };
  }, [blob]);
  return <canvas ref={ref} role="img" aria-label={words} className={FRAME} />;
}

function Vector({ svg, words, onBroken }: { svg: string; words: string; onBroken: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const broken = useRef(onBroken);
  useEffect(() => {
    broken.current = onBroken;
  });
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const { documentElement: drawing } = new DOMParser().parseFromString(svg, 'image/svg+xml');
    if (!(drawing instanceof SVGSVGElement)) {
      broken.current();
      return;
    }
    // Its size in pixels is that of the print. The page shows it as wide as there is room.
    drawing.removeAttribute('width');
    drawing.removeAttribute('height');
    drawing.setAttribute('class', FRAME);
    drawing.setAttribute('aria-hidden', 'true');
    box.replaceChildren(document.importNode(drawing, true));
    return () => {
      box.replaceChildren();
    };
  }, [svg]);
  return <div ref={ref} role="img" aria-label={words} />;
}

function Movie({ input, look, words }: Extract<Source, { from: 'movie' }> & { words: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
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
    if (ctx) drawMovie(ctx, plan, (plan.durationMs * percent) / 100);
  }, [plan, percent]);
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
