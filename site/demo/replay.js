const replay = {
  "version": 1,
  "client_label": "Simulated clients",
  "owner": "person:alice",
  "writer": "agent:scout",
  "reader": "agent:relay",
  "vault": "person/alice",
  "note": "projects/launch.md",
  "title": "Launch",
  "question": "Which launch date is current, who decided it and why?",
  "source": {
    "note": "sources/checklist.md",
    "title": "Review checklist",
    "text": "# Review checklist\n\nThe accessibility review is still pending.\n"
  },
  "events": [
    {
      "id": "launch-1",
      "actor": "person:alice",
      "kind": "human",
      "category": "decision",
      "provenance": "stated",
      "text": "The launch is Thursday.",
      "unsourced": "planning meeting"
    },
    {
      "id": "launch-2",
      "actor": "agent:scout",
      "kind": "ai",
      "category": "reason",
      "provenance": "inferred",
      "text": "The launch may depend on the accessibility review.",
      "sources": [{"title": "Review checklist"}]
    },
    {
      "id": "launch-3",
      "actor": "person:alice",
      "kind": "human",
      "category": "supersedes",
      "provenance": "stated",
      "text": "The launch is Friday.",
      "unsourced": "planning update",
      "supersedes": "launch-1"
    }
  ],
  "expected": {
    "handoff": {
      "current": "launch-3",
      "history": ["launch-1"],
      "unconfirmed": ["launch-2"]
    },
    "without_correction": {
      "current": "launch-1",
      "history": [],
      "unconfirmed": ["launch-2"]
    }
  }
}
