// The recap player on invented nights, with the page's theme and motion choices.

import { useMemo, useState } from 'react';

import {
  useTheme,
  type MotionPreference,
  type ThemePreference,
} from '../../../theme/theme-context';
import { atOnce, missingEnds, syntheticNight, type Night } from '../fixture';
import { RecapPlayer } from '../index';

const NIGHTS: Record<string, () => Night> = {
  'A night of 300 changes': () => syntheticNight(300),
  '1,000 changes': () => syntheticNight(1000),
  '1,000 changes in one instant': () => atOnce(1000),
  'One change': () => syntheticNight(1),
  'No changes': () => syntheticNight(0),
  'Missing ends': missingEnds,
};

export function Demo() {
  const [name, setName] = useState(Object.keys(NIGHTS)[0] ?? '');
  const night = useMemo(() => NIGHTS[name]?.(), [name]);
  const { preference, setPreference, motion, setMotion } = useTheme();
  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-4 p-4">
      <h1 className="text-xl">Recap player demo</h1>
      <div className="flex flex-wrap gap-4 text-sm">
        <Choice label="Night" value={name} options={Object.keys(NIGHTS)} onChange={setName} />
        <Choice<ThemePreference>
          label="Theme"
          value={preference}
          options={['system', 'light', 'dark']}
          onChange={setPreference}
        />
        <Choice<MotionPreference>
          label="Motion"
          value={motion}
          options={['system', 'reduce', 'full']}
          onChange={setMotion}
        />
      </div>
      {night && <RecapPlayer changes={night.changes} graph={night.graph} timeZone="UTC" />}
    </main>
  );
}

function Choice<T extends string>(props: {
  label: string;
  value: T;
  options: readonly T[];
  onChange: (value: T) => void;
}) {
  return (
    <label className="flex items-center gap-2">
      {props.label}
      <select
        value={props.value}
        onChange={(event) => {
          props.onChange(event.target.value as T);
        }}
        className="min-h-9 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg"
      >
        {props.options.map((option) => (
          <option key={option}>{option}</option>
        ))}
      </select>
    </label>
  );
}
