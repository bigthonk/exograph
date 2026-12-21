// The UI's icons: 20-unit line drawings in the current text colour. Decorative by
// default (aria-hidden); pass `title` to give one a name for assistive technology.

import type { SVGProps } from 'react';

export type IconProps = SVGProps<SVGSVGElement> & { title?: string; size?: number };

function Icon({ title, size = 18, children, ...rest }: IconProps & { children: React.ReactNode }) {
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
      {children}
    </svg>
  );
}

export const LogoMark = (p: IconProps) => (
  <Icon {...p}>
    <path d="M10 2.75 16.25 6.4v7.2L10 17.25 3.75 13.6V6.4z" />
    <path d="M10 2.75V10m0 0 6.25 3.6M10 10l-6.25 3.6" />
    <circle cx="10" cy="10" r="1.6" fill="currentColor" stroke="none" />
  </Icon>
);

export const AtlasIcon = (p: IconProps) => (
  <Icon {...p}>
    <circle cx="5" cy="6" r="2" />
    <circle cx="15" cy="5" r="2" />
    <circle cx="10" cy="14.5" r="2.25" />
    <path d="M6.8 7 8.9 12.6M13.6 6.6 11.1 12.6M7 5.8l6-.6" />
  </Icon>
);

export const SearchIcon = (p: IconProps) => (
  <Icon {...p}>
    <circle cx="8.75" cy="8.75" r="5.25" />
    <path d="m12.75 12.75 4 4" />
  </Icon>
);

export const InspectorIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M4 3.75h8.5L16 7.25v9H4z" />
    <path d="M7 9h6M7 11.75h6M7 14.5h3.5" />
  </Icon>
);

export const ActivityIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M2.75 10h3l2-5 4 10 2-5h3.5" />
  </Icon>
);

export const InboxIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M3 11.5 5 4.75h10l2 6.75v3.75H3z" />
    <path d="M3 11.5h4l1 2h4l1-2h4" />
  </Icon>
);

export const StatusIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M3.5 13.5a6.5 6.5 0 1 1 13 0" />
    <path d="m10 13.5 3-4.25" />
    <circle cx="10" cy="13.5" r=".9" fill="currentColor" stroke="none" />
  </Icon>
);

export const SunIcon = (p: IconProps) => (
  <Icon {...p}>
    <circle cx="10" cy="10" r="3.25" />
    <path d="M10 2.5v1.75M10 15.75v1.75M2.5 10h1.75M15.75 10h1.75M4.7 4.7l1.25 1.25M14.05 14.05l1.25 1.25M4.7 15.3l1.25-1.25M14.05 5.95 15.3 4.7" />
  </Icon>
);

export const MoonIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M16 12.1A6.5 6.5 0 0 1 7.9 4a6.5 6.5 0 1 0 8.1 8.1z" />
  </Icon>
);

export const MonitorIcon = (p: IconProps) => (
  <Icon {...p}>
    <rect x="2.75" y="3.75" width="14.5" height="9.5" rx="1.5" />
    <path d="M7 16.25h6M10 13.25v3" />
  </Icon>
);

export const ArrowRightIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M4 10h12m-4.5-4.5L16 10l-4.5 4.5" />
  </Icon>
);

export const AlertIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M10 3 17.5 16H2.5z" />
    <path d="M10 8.25v3.5" />
    <circle cx="10" cy="13.9" r=".8" fill="currentColor" stroke="none" />
  </Icon>
);

export const LockIcon = (p: IconProps) => (
  <Icon {...p}>
    <rect x="4.25" y="8.75" width="11.5" height="8" rx="1.75" />
    <path d="M7 8.75V6.5a3 3 0 0 1 6 0v2.25" />
  </Icon>
);

export const LogOutIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M8 16.25H4.75a1 1 0 0 1-1-1V4.75a1 1 0 0 1 1-1H8" />
    <path d="M12.5 13.75 16.25 10 12.5 6.25M16.25 10H8" />
  </Icon>
);

export const CompassIcon = (p: IconProps) => (
  <Icon {...p}>
    <circle cx="10" cy="10" r="7" />
    <path d="m12.75 7.25-1.6 3.9-3.9 1.6 1.6-3.9z" />
  </Icon>
);

/** A window with a panel docked along its bottom: the trace drawer. */
export const TraceIcon = (p: IconProps) => (
  <Icon {...p}>
    <rect x="2.75" y="3.75" width="14.5" height="12.5" rx="1.75" />
    <path d="M2.75 11.5h14.5M5.5 13.9h5" />
  </Icon>
);

/** A line added: New observation (spec 5). */
export const PlusIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M10 4.25v11.5M4.25 10h11.5" />
  </Icon>
);

/** A page with a line added: New note (spec 5). */
export const NewNoteIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M11.25 2.75H5.5a1.75 1.75 0 0 0-1.75 1.75v11a1.75 1.75 0 0 0 1.75 1.75h9a1.75 1.75 0 0 0 1.75-1.75V7.75z" />
    <path d="M11.25 2.75v5h5M10 10.25v4.5M7.75 12.5h4.5" />
  </Icon>
);

export const KeyboardIcon = (p: IconProps) => (
  <Icon {...p}>
    <rect x="2.75" y="5.25" width="14.5" height="9.5" rx="1.75" />
    <path d="M6 8.5h.01M9 8.5h.01M12 8.5h.01M15 8.5h-.01M7 11.75h6" />
  </Icon>
);
