import { Link, useSearchParams } from 'react-router';

import { InspectorIcon } from '../components/icons';
import { Page } from '../components/Page';
import { Placeholder } from '../components/Placeholder';

/** `/inspect?vault=<id>&note=<path>&line=<line_id>&as_of=<when>`: one note, line by line. */
export default function InspectorPage() {
  const [params] = useSearchParams();
  const note = params.get('note');
  return (
    <Page
      title="Inspector"
      description="The lineage of every observation line: its author chain, sources, evidence, replacements and anchor drift."
      wide
    >
      <Placeholder
        icon={<InspectorIcon size={22} />}
        title={note ? note : 'Pick a note to inspect.'}
        action={
          note ? undefined : (
            <Link
              to="/search"
              className="inline-flex h-9 items-center rounded-md border border-line-control bg-surface px-3 text-md font-medium text-fg hover:bg-surface-2"
            >
              Open Search
            </Link>
          )
        }
      >
        {note
          ? 'Its lines, and who wrote each one, for whom and on what evidence, are shown here.'
          : 'Open a note from the Atlas or Search, or find one in the command palette.'}
      </Placeholder>
    </Page>
  );
}
