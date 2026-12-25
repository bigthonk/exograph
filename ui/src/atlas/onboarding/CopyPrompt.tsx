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
      setSaid('Copied. Paste it into your assistant.');
    } catch {
      field.current?.focus();
      field.current?.select();
      setSaid('Your browser did not allow copying. The prompt is selected, so copy it by hand.');
    }
  }

  return (
    <div className="space-y-2">
      {/* The button and what it says come before the prompt, so that a low window has them. */}
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <label htmlFor={id} className="text-sm font-medium text-fg max-sm:sr-only">
          {label}
        </label>
        <Button
          variant="primary"
          onClick={() => {
            void copy();
          }}
        >
          Copy prompt
        </Button>
      </div>
      <p role="status" className="text-sm text-fg-muted">
        {said}
      </p>
      <textarea
        ref={field}
        id={id}
        readOnly
        rows={4}
        value={prompt}
        className="block field-sizing-content w-full resize-none rounded-md border border-line-control bg-surface-2 p-3 text-md text-fg"
      />
    </div>
  );
}
