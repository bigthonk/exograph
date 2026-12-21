import { useSearchParams } from 'react-router';

import { SearchIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState } from '../components/states';

export default function SearchPage() {
  const [params] = useSearchParams();
  const query = params.get('q') ?? '';
  return (
    <Page
      title="Search"
      description="Notes, code and history, with filters for provenance, author, agent, model, vault, date and drift."
    >
      <div className="rounded-2xl border border-dashed border-line-strong bg-surface/60">
        <EmptyState
          icon={<SearchIcon size={22} />}
          title={query ? `Results for “${query}” appear here` : 'Faceted search lives here'}
        >
          Every hit shows who wrote it, for whom, and on what evidence.
        </EmptyState>
      </div>
    </Page>
  );
}
