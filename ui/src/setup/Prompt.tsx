import { useState } from 'react';

import { Button } from '../components/Button';

type Props = { label: string; button: string; prompt: string; fresh?: boolean };

export function Prompt({ label, button, prompt, fresh = false }: Props) {
  const [copy, setCopy] = useState('');

  async function copyPrompt() {
    try {
      await navigator.clipboard.writeText(prompt);
      setCopy('Prompt copied.');
    } catch {
      setCopy('Select the prompt and copy it by hand.');
    }
  }

  return (
    <>
      <textarea
        aria-label={label}
        autoFocus={fresh}
        readOnly
        rows={6}
        value={prompt}
        onFocus={(event) => {
          event.currentTarget.select();
        }}
        className="w-full rounded-md border border-line-control bg-surface-2 p-3 font-mono text-mono"
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          onClick={() => {
            void copyPrompt();
          }}
        >
          {button}
        </Button>
        <span role="status">{copy}</span>
      </div>
    </>
  );
}
