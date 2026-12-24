// Marks for what a tile or a row is, drawn like the atlas's icons; decorative, as the
// word for the kind is always beside them.

const PATHS: Record<string, string> = {
  repo: 'M10 2.5 16.5 6.25v7.5L10 17.5l-6.5-3.75v-7.5Z',
  dir: 'M3 6a1 1 0 0 1 1-1h4l1.5 2H16a1 1 0 0 1 1 1v6.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z',
  file: 'M5.5 2.5h6l3.5 3.5v11.5h-9.5ZM11.5 2.5V6H15',
  symbol: 'M8 4.5H6.5v4L5 10l1.5 1.5v4H8M12 4.5h1.5v4L15 10l-1.5 1.5v4H12',
};

export function KindIcon({ kind }: { kind: 'repo' | 'dir' | 'file' | 'symbol' }) {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      className="shrink-0 text-edge-anchor"
    >
      <path d={PATHS[kind]} />
    </svg>
  );
}
