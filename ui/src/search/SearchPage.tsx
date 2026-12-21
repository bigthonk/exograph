import { useSearchParams } from 'react-router';

import { SearchIcon } from '../components/icons';
import { Page } from '../components/Page';
import { Placeholder } from '../components/Placeholder';

/** `/search?q=<query>&scope=notes,code&prov=stated&...`: faceted search. */
export default function SearchPage() {
  const [params] = useSearchParams();
  const query = params.get('q') ?? '';
  return (
    <Page
      title="Search"
      description="Notes, code and history, faceted by provenance, author, vault, date and drift."
    >
      <Placeholder
        icon={<SearchIcon size={22} />}
        title={query ? `Hits for “${query}” appear here` : 'Search notes, code and history.'}
      >
        Every hit shows who wrote it, for whom, and on what evidence.
      </Placeholder>
    </Page>
  );
}
