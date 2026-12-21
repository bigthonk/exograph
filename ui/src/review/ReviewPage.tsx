import { InboxIcon } from '../components/icons';
import { Page } from '../components/Page';
import { Placeholder } from '../components/Placeholder';

export default function ReviewPage() {
  return (
    <Page
      title="Review"
      description="Defects, drifted code:// anchors and unreviewed inferences, to endorse, correct or supersede."
    >
      <Placeholder icon={<InboxIcon size={22} />} title="Your review inbox">
        A correction is appended as a #stated line under your name; the line it replaces stays in
        history.
      </Placeholder>
    </Page>
  );
}
