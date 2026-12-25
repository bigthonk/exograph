// A made-up claim that gathers support: each button is one thing agents may write next.

import { useMemo, useState } from 'react';
import { useLocation } from 'react-router';

import { Button } from '../../../components/Button';
import { useTheme } from '../../../theme/theme-context';
import { answers, burst, CLAIM, COPIED, DISPUTED, REINFORCED, type Memory } from '../testing';
import { classify, Resonance } from '../index';

const STEPS: ReadonlyArray<{ name: string; memory: Memory; hidden?: readonly string[] }> = [
  { name: 'Two agents copy one source', memory: COPIED },
  { name: 'A visit adds a separate origin', memory: REINFORCED },
  {
    name: '100 agents copy the first source',
    memory: burst(REINFORCED, 'sources/pump-log.md', 100),
  },
  { name: 'Lines disagree, agree or lead nowhere', memory: DISPUTED },
  {
    name: 'The visit is not shared with you',
    memory: REINFORCED,
    hidden: ['sources/night-visit.md'],
  },
];

export function Example() {
  const [at, setAt] = useState(0);
  const { reducedMotion, setMotion, resolved, setPreference } = useTheme();
  const { pathname, search } = useLocation();
  const step = STEPS[at];
  const resonance = useMemo(
    () => classify({ claim: CLAIM, ...answers(step?.memory ?? COPIED, step?.hidden) }),
    [step],
  );
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 bg-bg p-8 text-fg">
      <h1 className="text-xl font-medium">The greenhouse pump stops below 5 °C.</h1>
      <div className="flex flex-wrap gap-2">
        {STEPS.map(({ name }, i) => (
          <Button
            key={name}
            aria-pressed={i === at}
            variant={i === at ? 'primary' : 'secondary'}
            onClick={() => {
              setAt(i);
            }}
          >
            {name}
          </Button>
        ))}
      </div>
      <div className="flex gap-2">
        <Button
          aria-pressed={reducedMotion}
          onClick={() => {
            setMotion(reducedMotion ? 'full' : 'reduce');
          }}
        >
          Reduced motion
        </Button>
        <Button
          aria-pressed={resolved === 'dark'}
          onClick={() => {
            setPreference(resolved === 'dark' ? 'light' : 'dark');
          }}
        >
          Dark
        </Button>
      </div>
      <h2 className="text-lg font-medium">What backs it</h2>
      <Resonance resonance={resonance} defaultOpen />
      <p className="text-sm break-words text-fg-muted">
        A link would open {pathname}
        {search}
      </p>
    </main>
  );
}
