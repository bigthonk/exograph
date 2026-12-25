import type { ResolvedTheme } from '../../theme/theme-context';
import { layout, type Panel, type PortraitInput } from './layout';

export type { PortraitInput, PortraitSnapshot } from './layout';

export interface Portrait {
  /** Pixels at print resolution. */
  readonly width: number;
  readonly height: number;
  readonly svg: string;
  readonly summary: string;
  /** Paint an accessible preview on a dedicated canvas, sized with CSS. */
  paint(canvas: HTMLCanvasElement): void;
  png(): Promise<Blob>;
}

const WIDTH = 800;
const HEIGHT = 1000;
const SCALE = 3;

function count(n: number, noun: string) {
  return `${n} ${noun}${n === 1 ? '' : 's'}`;
}

function describe(panels: Panel[], common: number) {
  const descriptions = panels.map(
    ({ name, dots, curves }) =>
      `${name}: ${count(dots.length, 'node')}, ${count(curves.length, 'link')}.`,
  );
  if (panels.length === 2) {
    descriptions.push(`Same scale, ${count(common, 'node')} in common at matching positions.`);
  }
  return [
    'Illustrative graph layout. Dots represent nodes. Larger dots have more links. Curves represent undirected links.',
    ...descriptions,
  ].join(' ');
}

// Both formats consume exactly the same geometry. Only fixed lettering and
// bounded counts are typeset. The separate summary never goes into the file.
function plate(
  panel: Panel,
  paper: string,
  ink: string,
  opacity: number,
  ctx?: CanvasRenderingContext2D,
) {
  const parts: string[] = [];
  function stroke(d: string, width: number, alpha: number) {
    if (ctx) {
      ctx.strokeStyle = ink;
      ctx.lineWidth = width;
      ctx.globalAlpha = alpha;
      ctx.stroke(new Path2D(d));
      ctx.globalAlpha = 1;
    } else {
      parts.push(
        `<path d="${d}" fill="none" stroke="${ink}" stroke-width="${width}" opacity="${alpha}"/>`,
      );
    }
  }
  function text(
    value: string,
    x: number,
    y: number,
    size: number,
    face: 'serif' | 'sans-serif',
    align: 'start' | 'end',
  ) {
    if (ctx) {
      ctx.fillStyle = ink;
      ctx.font = `${size}px ${face}`;
      ctx.textAlign = align;
      ctx.fillText(value, x, y);
    } else {
      parts.push(
        `<text x="${x}" y="${y}" font-size="${size}" font-family="${face}" text-anchor="${align}" fill="${ink}">${value}</text>`,
      );
    }
  }

  text('E X O G R A P H', 64, 77, 14, 'sans-serif', 'start');
  text('Illustrative layout', 736, 77, 16, 'sans-serif', 'end');
  stroke('M64 99H736 M64 837H736', 0.8, 0.55);
  // Four registration marks frame the same field even on an empty plate.
  stroke('M400 136v12 M400 784v12 M70 466h12 M718 466h12', 1, 0.65);
  for (const d of panel.curves) stroke(d, 0.95, opacity);
  for (const { x, y, radius } of panel.dots) {
    if (ctx) {
      ctx.fillStyle = ink;
      ctx.strokeStyle = paper;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, 2 * Math.PI);
      ctx.fill();
      ctx.stroke();
    } else {
      parts.push(
        `<circle cx="${x}" cy="${y}" r="${radius}" fill="${ink}" stroke="${paper}" stroke-width="1.6"/>`,
      );
    }
  }
  text(panel.name, 64, 920, 54, 'serif', 'start');
  text(
    `${count(panel.dots.length, 'node')} / ${count(panel.curves.length, 'link')}`,
    736,
    917,
    19,
    'sans-serif',
    'end',
  );
  return parts.join('');
}

export function renderPortrait(input: PortraitInput, theme: ResolvedTheme = 'light'): Portrait {
  const { panels, common } = layout(input);
  const summary = describe(panels, common);
  const paper = theme === 'dark' ? '#181818' : '#fafafa';
  const ink = theme === 'dark' ? '#fafafa' : '#181818';
  const width = WIDTH * panels.length * SCALE;
  const height = HEIGHT * SCALE;
  // Thin out dense ink while keeping shared links at the same weight.
  const mostLinks = Math.max(1, ...panels.map((panel) => panel.curves.length));
  const opacity = Math.max(0.055, Math.min(0.7, 8 / Math.sqrt(mostLinks)));
  const groups = panels.map(
    (panel, i) =>
      `<g transform="translate(${i * WIDTH} 0)">${plate(panel, paper, ink, opacity)}</g>`,
  );
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${WIDTH * panels.length} ${HEIGHT}"><rect width="100%" height="100%" fill="${paper}"/>${groups.join('')}</svg>`;

  function paint(canvas: HTMLCanvasElement) {
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Portrait canvas unavailable.');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', summary);
    ctx.save();
    ctx.scale(SCALE, SCALE);
    ctx.fillStyle = paper;
    ctx.fillRect(0, 0, WIDTH * panels.length, HEIGHT);
    ctx.direction = 'ltr';
    for (const panel of panels) {
      plate(panel, paper, ink, opacity, ctx);
      ctx.translate(WIDTH, 0);
    }
    ctx.restore();
  }

  return {
    width,
    height,
    svg,
    summary,
    paint,
    async png() {
      const canvas = document.createElement('canvas');
      try {
        paint(canvas);
        return await new Promise<Blob>((resolve, reject) => {
          canvas.toBlob((blob) => {
            if (blob) resolve(blob);
            else reject(new Error('Could not encode the portrait.'));
          }, 'image/png');
        });
      } finally {
        canvas.width = canvas.height = 0;
      }
    },
  };
}
