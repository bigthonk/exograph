import { ActivityIcon } from '../components/icons';
import { Page } from '../components/Page';
import { Placeholder } from '../components/Placeholder';

export default function ActivityPage() {
  return (
    <Page
      title="Activity"
      description="What agents wrote, newest first, and a live trace of every tool call they make."
    >
      <Placeholder icon={<ActivityIcon size={22} />} title="Agent writes are listed here">
        Every client, over stdio and HTTP, as it searches, reads and writes this memory.
      </Placeholder>
    </Page>
  );
}
