// Synthetic subset of the launch handoff in demo/memory/replay-v1.json.
// Classic scripts work from file: without a fetch or module server.
const kestrel = {
  nodes: [
    { id: 'project', label: 'Kestrel', kind: 'Project' },
    { id: 'alice', label: 'Alice', kind: 'Person' },
    { id: 'thu', label: 'Thursday', kind: 'Decision' },
    { id: 'meeting', label: 'Meeting', kind: 'Context' },
    { id: 'scout', label: 'Scout', kind: 'AI agent' },
    { id: 'review', label: 'Review?', kind: 'Inference' },
    { id: 'check', label: 'Checklist', kind: 'Source' },
    { id: 'fri', label: 'Friday', kind: 'Decision' },
    { id: 'update', label: 'Update', kind: 'Context' },
  ],
  edges: [
    { source: 'alice', target: 'thu', kind: 'stated' },
    { source: 'thu', target: 'meeting', kind: 'came from' },
    { source: 'thu', target: 'project', kind: 'is the date for' },
    { source: 'scout', target: 'review', kind: 'inferred' },
    { source: 'review', target: 'check', kind: 'cites' },
    { source: 'review', target: 'project', kind: 'concerns' },
    { source: 'alice', target: 'fri', kind: 'stated' },
    { source: 'fri', target: 'update', kind: 'came from' },
    { source: 'fri', target: 'project', kind: 'is the date for' },
    { source: 'fri', target: 'thu', kind: 'replaces' },
  ],
  events: [
    { id: 'launch-1', kind: 'plan', nodeIds: ['project', 'alice', 'thu', 'meeting'] },
    { id: 'launch-2', kind: 'growth', nodeIds: ['scout', 'review', 'check'] },
    { id: 'launch-3', kind: 'correction', nodeIds: ['fri', 'update'] },
  ],
};

const sources = {
  'launch-1': {
    title: 'Thursday', summary: 'Alice sets the launch date at the planning meeting.',
    excerpt: 'The launch is Thursday.', source: 'Alice · Planning meeting · No source note',
  },
  'launch-2': {
    title: 'A new link', summary: 'Scout links the checklist to Kestrel. The connection is unconfirmed.',
    excerpt: 'The launch may depend on the accessibility review.', source: 'Scout · AI inference',
  },
  'launch-3': {
    title: 'Friday', summary: 'Alice moves the launch from Thursday to Friday. Scout’s guess about the review remains unconfirmed.',
    excerpt: 'The launch is Friday.', source: 'Alice · Planning update · No source note',
  },
  check: {
    title: 'Checklist', summary: 'The checklist gives the review status. It says nothing about the launch date.',
    excerpt: 'The accessibility review is still pending.', source: 'Review checklist · sources/checklist.md',
  },
};
