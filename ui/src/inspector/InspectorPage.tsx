import { useSearchParams } from 'react-router';

import { InspectorIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState } from '../components/states';

/** `/inspect?vault=<vault>&note=<path>&line=<line id>`: one note, line by line. */
export default function InspectorPage() {
  const [params] = useSearchParams();
  const note = params.get('note');
  return (
    <Page
      title="Inspector"
      description="The lineage of every observation line: its author chain, sources, evidence, supersedes chain and anchor drift."
    >
      <div className="rounded-2xl border border-dashed border-line-strong bg-surface/60">
        <EmptyState
          icon={<InspectorIcon size={22} />}
          title={note ? `Inspecting ${note}` : 'Pick a note to inspect'}
        >
          Open a note from the Atlas or Search, or press <kbd>⌘K</kbd>.
        </EmptyState>
      </div>
    </Page>
  );
}
