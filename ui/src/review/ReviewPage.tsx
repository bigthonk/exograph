import { InboxIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState } from '../components/states';

export default function ReviewPage() {
  return (
    <Page
      title="Review"
      description="Defects and drifted code:// anchors, to endorse, correct or supersede with your own provenance."
    >
      <div className="rounded-2xl border border-dashed border-line-strong bg-surface/60">
        <EmptyState icon={<InboxIcon size={22} />} title="Your review inbox">
          Corrections you make here are appended as <code>#stated</code> lines under your name; the
          line you replace stays in history.
        </EmptyState>
      </div>
    </Page>
  );
}
