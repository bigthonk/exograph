import type { ButtonHTMLAttributes, Ref } from 'react';

type Variant = 'primary' | 'secondary' | 'ghost';

const VARIANTS: Record<Variant, string> = {
  primary:
    'border border-accent bg-accent text-accent-fg hover:border-accent-hover hover:bg-accent-hover',
  secondary: 'border border-line-control bg-surface text-fg hover:bg-surface-2',
  ghost: 'text-fg-muted hover:bg-surface-2 hover:text-fg',
};

export function Button({
  variant = 'secondary',
  className = '',
  type = 'button',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  /** The button itself, to move the focus to it. */
  ref?: Ref<HTMLButtonElement> | undefined;
}) {
  const height = /(?:^|\s)(?:min-)?h-\S+/.test(className) ? '' : 'min-h-9';
  const padY = /(?:^|\s)py-\S+/.test(className) ? '' : 'py-1';
  return (
    <button
      type={type}
      className={`inline-flex ${height} ${padY} items-center justify-center gap-2 rounded-md px-3 text-md font-medium transition-colors duration-(--duration-fast) disabled:pointer-events-none disabled:border-line-control disabled:bg-surface-2 disabled:text-fg-subtle ${VARIANTS[variant]} ${className}`}
      {...rest}
    />
  );
}
