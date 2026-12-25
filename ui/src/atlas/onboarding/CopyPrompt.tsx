import { useId, useRef, useState } from 'react';

import { Button } from '../../components/Button';

/** A prompt to paste into an assistant. It can be selected by hand where copying fails. */
export function CopyPrompt({ label, prompt }: { label: string; prompt: string }) {
  const id = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [said, setSaid] = useState('');

  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt);
      setSaid('Prompt copied. Paste it into your assistant.');
    } catch {
      field.current?.focus();
      field.current?.select();
      setSaid('Your browser did not allow copying. The prompt is selected, so copy it by hand.');
    }
  }

  return (
    <div className="space-y-2">
      <label htmlFor={id} className="block text-sm font-medium text-fg">
        {label}
      </label>
      <textarea
        ref={field}
        id={id}
        readOnly
        rows={4}
        value={prompt}
        className="block field-sizing-content w-full resize-none rounded-md border border-line-control bg-surface-2 p-3 text-md text-fg"
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="primary"
          onClick={() => {
            void copy();
          }}
        >
          Copy prompt
        </Button>
        <span role="status" className="text-sm text-fg-muted">
          {said}
        </span>
      </div>
    </div>
  );
}
