// The small marks that carry provenance, author kind and drift next to their words
// (design spec 8.1 and 11). The same shapes as the atlas's line marks: a circle is a
// human, a diamond an AI, a hexagon an AI acting for a person; a solid fill is #stated,
// a ring with a core #inferred, a dashed ring #hunch. Colour is never the only cue: each
// glyph sits beside its word, so the glyphs themselves are decorative.

import type { Provenance } from '../api/generated';
import type { AuthorShape, DriftState } from './model';

interface GlyphProps {
  size?: number;
  className?: string;
}

function Svg({ size = 12, className = '', children }: GlyphProps & { children: React.ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 12 12"
      aria-hidden="true"
      focusable="false"
      className={`shrink-0 ${className}`}
    >
      {children}
    </svg>
  );
}

/** Solid = stated, ring with a core = inferred, dashed ring = hunch, struck ring = none. */
export function ProvenanceGlyph({ provenance, ...rest }: GlyphProps & { provenance: Provenance }) {
  return (
    <Svg {...rest}>
      {provenance === 'stated' ? <circle cx="6" cy="6" r="4.5" fill="currentColor" /> : null}
      {provenance === 'inferred' ? (
        <>
          <circle cx="6" cy="6" r="4.25" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <circle cx="6" cy="6" r="1.75" fill="currentColor" />
        </>
      ) : null}
      {provenance === 'hunch' ? (
        <circle
          cx="6"
          cy="6"
          r="4.25"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeDasharray="2.2 1.6"
        />
      ) : null}
      {provenance === null ? (
        <>
          <circle cx="6" cy="6" r="4.25" fill="none" stroke="currentColor" strokeWidth="1.25" />
          <path d="M3 9 9 3" stroke="currentColor" strokeWidth="1.25" strokeLinecap="round" />
        </>
      ) : null}
    </Svg>
  );
}

/** Circle = human, diamond = AI, hexagon = AI acting for a person. */
export function AuthorGlyph({ shape, ...rest }: GlyphProps & { shape: AuthorShape }) {
  return (
    <Svg {...rest}>
      {shape === 'human' ? <circle cx="6" cy="6" r="4.5" fill="currentColor" /> : null}
      {shape === 'ai' ? <path d="M6 .9 11.1 6 6 11.1.9 6z" fill="currentColor" /> : null}
      {shape === 'ai-for-person' ? (
        <path d="M6 .8 10.5 3.4v5.2L6 11.2 1.5 8.6V3.4z" fill="currentColor" />
      ) : null}
    </Svg>
  );
}

/** A tick when the anchored code is unchanged, a delta when it changed, a cross when gone. */
export function DriftGlyph({ drift, ...rest }: GlyphProps & { drift: DriftState }) {
  const stroke = {
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.5,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
  };
  return (
    <Svg {...rest}>
      {drift === 'none' ? <path d="m2.5 6.25 2.25 2.25 4.75-5" {...stroke} /> : null}
      {drift === 'changed' ? <path d="M6 1.75 10.5 10H1.5z" {...stroke} /> : null}
      {drift === 'gone' ? <path d="m3 3 6 6M9 3 3 9" {...stroke} /> : null}
      {drift === 'unresolved' ? (
        <>
          <path d="M4.25 4.5a1.85 1.85 0 1 1 2.6 1.7c-.55.25-.85.6-.85 1.2v.35" {...stroke} />
          <circle cx="6" cy="10" r=".8" fill="currentColor" />
        </>
      ) : null}
    </Svg>
  );
}

/** Angle brackets: the line is anchored to code. */
export function CodeGlyph(props: GlyphProps) {
  return (
    <Svg {...props}>
      <path
        d="M4.25 3 1.5 6l2.75 3M7.75 3l2.75 3-2.75 3"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

/** A quotation mark: the line cites a source. */
export function CitationGlyph(props: GlyphProps) {
  return (
    <Svg {...props}>
      <path
        d="M2 7.5c0-2 1-3.5 2.75-4M6.75 7.5c0-2 1-3.5 2.75-4"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <circle cx="3.25" cy="8" r="1.4" fill="currentColor" />
      <circle cx="8" cy="8" r="1.4" fill="currentColor" />
    </Svg>
  );
}

/** An arrow toward the replacement: the line was superseded. */
export function SupersededGlyph(props: GlyphProps) {
  return (
    <Svg {...props}>
      <path
        d="M1.75 6h8M7 3.25 9.75 6 7 8.75"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}
