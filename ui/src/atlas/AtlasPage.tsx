import { AtlasIcon } from '../components/icons';
import { Page } from '../components/Page';
import { Placeholder } from '../components/Placeholder';

export default function AtlasPage() {
  return (
    <Page
      title="Atlas"
      description="Vaults as islands, folders as regions, notes as discs, with every typed relation, src: citation and code:// anchor between them."
      wide
    >
      <Placeholder icon={<AtlasIcon size={22} />} title="The atlas is drawn here">
        A zoomable map of every vault you can read, with neighbourhood focus, filters and a
        time-travel scrubber.
      </Placeholder>
    </Page>
  );
}
