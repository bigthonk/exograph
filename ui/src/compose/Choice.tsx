import type { ReactNode } from 'react';

/** One choice of a few, shown whole: native radios, so arrow keys and names just work. */
export function Choice<T extends string>({
  label,
  name,
  options,
  value,
  onChange,
  describedBy,
}: {
  label: string;
  name: string;
  options: ReadonlyArray<readonly [T, ReactNode]>;
  value: T;
  onChange: (value: T) => void;
  describedBy?: string | undefined;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      aria-describedby={describedBy}
      className="flex flex-wrap gap-2"
    >
      {options.map(([option, text]) => (
        <label
          key={option}
          className={`inline-flex min-h-8 cursor-pointer items-center gap-2 rounded-md border px-3 text-sm has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus ${
            value === option
              ? 'border-accent bg-accent-soft font-medium text-accent-soft-fg'
              : 'border-line-control bg-surface text-fg'
          }`}
        >
          <input
            type="radio"
            name={name}
            value={option}
            checked={value === option}
            className="sr-only"
            onChange={() => {
              onChange(option);
            }}
          />
          {text}
        </label>
      ))}
    </div>
  );
}
