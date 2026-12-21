import { ActivityIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState } from '../components/states';

export default function ActivityPage() {
  return (
    <Page
      title="Agent activity"
      description="Recent writes across connected clients, and a live trace of every tool call an agent makes."
    >
      <div className="rounded-2xl border border-dashed border-line-strong bg-surface/60">
        <EmptyState icon={<ActivityIcon size={22} />} title="Agent activity streams here">
          Claude Code, Cursor, Codex and every other client, over stdio and HTTP, as they search,
          read and write.
        </EmptyState>
      </div>
    </Page>
  );
}
