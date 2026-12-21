import { EmptyState } from '../components/states';
import { AtlasIcon } from '../components/icons';
import { Page } from '../components/Page';

export default function AtlasPage() {
  return (
    <Page
      title="Atlas"
      description="Vaults as islands, folders as regions, notes as nodes, with every typed relation, src: citation and code:// anchor between them."
      wide
    >
      <div className="rounded-2xl border border-dashed border-line-strong bg-surface/60">
        <EmptyState icon={<AtlasIcon size={22} />} title="The Brain Atlas is drawn here">
          A zoomable map of everything you may read, with neighbourhood focus, filters and a
          time-travel scrubber over <code>as_of</code>.
        </EmptyState>
      </div>
    </Page>
  );
}
