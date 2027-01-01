// The keyboard-map dialog (design spec 6 and 13.16): every key the frame and the views
// bind, and the two switches that change how keys and motion behave.

import { useId, type RefObject } from 'react';

import type { Feature } from '../app/feature';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Kbd } from '../components/Kbd';
import { modKeyLabel } from '../components/keys';
import { useTheme } from '../theme/theme-context';
import type { MotionPreference } from '../theme/theme-context';
import { useKeyboard } from './context';

const MOTION: ReadonlyArray<{ value: MotionPreference; label: string }> = [
  { value: 'system', label: 'System' },
  { value: 'reduce', label: 'Reduce' },
  { value: 'full', label: 'Full' },
];

function Keys({ keys }: { keys: readonly string[] }) {
  return (
    <span className="flex flex-wrap items-center gap-1">
      {keys.map((key, i) => (
        <Kbd key={`${String(i)}-${key}`}>{key}</Kbd>
      ))}
    </span>
  );
}

function Section({
  title,
  rows,
}: {
  title: string;
  rows: ReadonlyArray<{ keys: readonly string[]; action: string }>;
}) {
  return (
    <table className="w-full text-md">
      <caption className="pb-2 text-left text-xs text-fg-subtle">{title}</caption>
      <tbody>
        {rows.map((row) => (
          <tr key={`${row.keys.join(' ')}-${row.action}`}>
            <th scope="row" className="w-32 py-1 pr-4 text-left align-top font-normal">
              <Keys keys={row.keys} />
            </th>
            <td className="py-1 text-fg">{row.action}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function KeyboardMap({
  features,
  onClose,
  returnFocus,
}: {
  features: readonly Feature[];
  onClose: () => void;
  /** The control to give focus back to on close (see Dialog). */
  returnFocus?: RefObject<Element | null>;
}) {
  const { characterKeys, setCharacterKeys } = useKeyboard();
  const { motion, setMotion } = useTheme();
  const switchLabel = useId();
  const motionId = useId();

  const everywhere = [
    { keys: [modKeyLabel(), 'K'], action: 'Command palette' },
    { keys: ['/'], action: 'Search' },
    { keys: ['?'], action: 'This map' },
    ...features.map((f) => ({ keys: ['g', f.chord], action: f.title })),
    { keys: ['Esc'], action: 'Close the topmost dialog' },
  ];

  return (
    <Dialog title="Keyboard map" onClose={onClose} {...(returnFocus ? { returnFocus } : {})}>
      <div className="flex flex-col gap-4 overflow-y-auto px-6 pt-4 pb-6">
        <div className="flex items-center justify-between gap-4">
          <span id={switchLabel} className="text-md text-fg">
            Character key shortcuts
          </span>
          <button
            type="button"
            role="switch"
            aria-checked={characterKeys}
            aria-labelledby={switchLabel}
            onClick={() => {
              setCharacterKeys(!characterKeys);
            }}
            className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors duration-(--duration-fast) ${
              characterKeys ? 'border-accent bg-accent' : 'border-line-control bg-surface-2'
            }`}
          >
            <span
              aria-hidden="true"
              className={`size-4 rounded-full shadow-sm transition-transform duration-(--duration-fast) ${
                characterKeys ? 'translate-x-6 bg-accent-fg' : 'translate-x-1 bg-fg-subtle'
              }`}
            />
          </button>
        </div>
        <div className="flex items-center justify-between gap-4">
          <label htmlFor={motionId} className="text-md text-fg">
            Motion
          </label>
          <select
            id={motionId}
            value={motion}
            onChange={(event) => {
              const next = MOTION.find((m) => m.value === event.target.value);
              if (next) setMotion(next.value);
            }}
            className="min-h-8 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
          >
            {MOTION.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
        </div>
        {characterKeys ? null : (
          <p className="text-sm text-fg-muted">
            Single keys are off. {modKeyLabel()} K and Esc still work.
          </p>
        )}
        <Section title="Everywhere" rows={everywhere} />
        {features
          .filter((f) => f.keys && f.keys.length > 0)
          .map((f) => (
            <Section key={f.id} title={f.title} rows={f.keys ?? []} />
          ))}
        <div className="flex justify-end">
          <Button onClick={onClose}>Close</Button>
        </div>
      </div>
    </Dialog>
  );
}
