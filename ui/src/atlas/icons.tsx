// The atlas toolbar's icons, drawn like src/components/icons.tsx: 20-unit lines in the
// current text colour, decorative (the buttons carry the names).

import type { ReactNode } from 'react';

import type { IconProps } from '../components/icons';

function Icon({ size = 18, children, ...rest }: IconProps & { children: ReactNode }) {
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
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {children}
    </svg>
  );
}

export const ArrowIcon = ({
  direction,
  ...p
}: IconProps & { direction: 'left' | 'right' | 'up' | 'down' }) => {
  const rotate = { up: 0, right: 90, down: 180, left: 270 }[direction];
  return (
    <Icon {...p}>
      <g transform={`rotate(${rotate} 10 10)`}>
        <path d="M10 15.5v-11M5.5 9 10 4.5 14.5 9" />
      </g>
    </Icon>
  );
};

export const PlusIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M10 4.5v11M4.5 10h11" />
  </Icon>
);

export const MinusIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M4.5 10h11" />
  </Icon>
);

export const FitIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M3.5 7.5v-4h4M16.5 7.5v-4h-4M3.5 12.5v4h4M16.5 12.5v4h-4" />
  </Icon>
);

export const FilterIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M3.5 5h13M6 10h8M8.5 15h3" />
  </Icon>
);

export const FocusIcon = (p: IconProps) => (
  <Icon {...p}>
    <circle cx="10" cy="10" r="2.25" />
    <circle cx="10" cy="10" r="6.25" strokeDasharray="2.5 2.5" />
  </Icon>
);

/** Live firing: a pulse line. */
export const LiveIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M2.5 10h3.25l2-4.5 4.5 9 2-4.5h3.25" />
  </Icon>
);

export const CloseIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="m5.5 5.5 9 9M14.5 5.5l-9 9" />
  </Icon>
);

export const OpenIcon = (p: IconProps) => (
  <Icon {...p}>
    <path d="M8 4.5H4.5v11h11V12M11 4.5h4.5V9M15.5 4.5 9 11" />
  </Icon>
);
