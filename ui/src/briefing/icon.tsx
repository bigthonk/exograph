import type { IconProps } from '../components/icons';

/** The briefing's mark: a page with a dated head and three lines, in the icons' own stroke. */
export function BriefingIcon({ title, size = 18, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
      focusable="false"
      {...rest}
    >
      {title ? <title>{title}</title> : null}
      <rect x="3.75" y="3" width="12.5" height="14" rx="1.75" />
      <path d="M3.75 7h12.5M7 10.25h6M7 13.25h4" />
    </svg>
  );
}
