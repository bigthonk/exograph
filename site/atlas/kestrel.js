const kestrel = {
  "version": 1,
  "fictional": true,
  "title": "Kestrel",
  "summary": "A fictional team builds Kestrel, an app that shows walkers which paths are flooded or closed. Alice moves the launch from Thursday to Friday, and a second assistant finds the new day.",
  "clusters": [
    {
      "id": "team",
      "label": "Team",
      "summary": "Three people and the two assistants that work for Alice."
    },
    {
      "id": "launch",
      "label": "Launch",
      "summary": "The launch day, how it moved, and what has to be ready."
    },
    {
      "id": "offline",
      "label": "Offline maps",
      "summary": "Maps that open on a path without signal."
    },
    {
      "id": "reports",
      "label": "Trail reports",
      "summary": "What walkers say about a path, and which report counts."
    },
    {
      "id": "access",
      "label": "Access",
      "summary": "A list that says what the map shows, and a short first screen."
    }
  ],
  "nodes": [
    {
      "id": "person-alice",
      "label": "Alice",
      "kind": "person",
      "cluster": "team",
      "summary": "Alice leads Kestrel and decides when it launches."
    },
    {
      "id": "note-launch-plan",
      "label": "Launch plan",
      "kind": "note",
      "cluster": "launch",
      "summary": "The launch day, who decided it and why.",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/launch-plan.md"
      }
    },
    {
      "id": "line-launch-thursday",
      "label": "Launch on Thursday",
      "kind": "line",
      "cluster": "launch",
      "summary": "Alice stated on 3 November 2026: Kestrel launches on Thursday 3 June 2027. Alice replaced it on 1 December 2026 with “Launch on Friday”.",
      "date": "2026-11-03",
      "text": "Kestrel launches on Thursday 3 June 2027.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/launch-plan.md",
        "line": 12
      }
    },
    {
      "id": "source-planning-meeting",
      "label": "Planning meeting",
      "kind": "source",
      "cluster": "launch",
      "summary": "The team’s record “Planning meeting”, 3 November 2026.",
      "date": "2026-11-03",
      "text": "Alice: The pilot walks end in May. We launch on Thursday 3 June 2027.\nTheo: The store build is due on Monday 31 May 2027.",
      "ref": {
        "vault": "team/kestrel",
        "note": "sources/planning-meeting.md"
      }
    },
    {
      "id": "person-theo",
      "label": "Theo",
      "kind": "person",
      "cluster": "team",
      "summary": "Theo writes the code for map packs and reports."
    },
    {
      "id": "note-offline-maps",
      "label": "Offline maps",
      "kind": "note",
      "cluster": "offline",
      "summary": "How the map opens without signal.",
      "ref": {
        "vault": "team/kestrel",
        "note": "offline/offline-maps.md"
      }
    },
    {
      "id": "line-pack-before-walk",
      "label": "Save the map before a walk",
      "kind": "line",
      "cluster": "offline",
      "summary": "Theo stated on 5 November 2026: The phone saves a map pack before the walk, so a path opens without signal.",
      "date": "2026-11-05",
      "text": "The phone saves a map pack before the walk, so a path opens without signal.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "offline/offline-maps.md",
        "line": 12
      }
    },
    {
      "id": "source-field-test",
      "label": "Field test",
      "kind": "source",
      "cluster": "offline",
      "summary": "The team’s record “Field test”, 5 November 2026.",
      "date": "2026-11-05",
      "text": "No signal on two of the three pilot walks.\nA map saved at home opened every time. A pack of 40 MB took under a minute on home wifi.",
      "ref": {
        "vault": "team/kestrel",
        "note": "sources/field-test.md"
      }
    },
    {
      "id": "code-build-pack",
      "label": "build_pack",
      "kind": "code",
      "cluster": "offline",
      "summary": "The function build_pack in Kestrel’s made-up code.",
      "text": "def build_pack(area, paths, size_mb):\n    \"\"\"Every path of the area, open or closed, in one file for the phone.\"\"\"\n    if size_mb > MAX_PACK_MB:\n        raise ValueError(\"split the area into smaller packs\")\n    return {\"area\": area, \"paths\": sorted(paths, key=lambda path: path[\"name\"])}",
      "ref": {
        "repo": "example.test/fernhill/kestrel",
        "path": "kestrel/packs.py",
        "symbol": "build_pack",
        "commit": "639b3c78e491082780fb464aafb48d7ca7234d0e"
      }
    },
    {
      "id": "line-pack-size",
      "label": "At most 40 MB",
      "kind": "line",
      "cluster": "offline",
      "summary": "Theo stated on 5 November 2026: A map pack is at most 40 MB.",
      "date": "2026-11-05",
      "text": "A map pack is at most 40 MB.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "offline/offline-maps.md",
        "line": 13
      }
    },
    {
      "id": "person-nadia",
      "label": "Nadia",
      "kind": "person",
      "cluster": "team",
      "summary": "Nadia designs Kestrel and tests it with a screen reader."
    },
    {
      "id": "note-path-list",
      "label": "Path list",
      "kind": "note",
      "cluster": "access",
      "summary": "The list that names every path.",
      "ref": {
        "vault": "team/kestrel",
        "note": "access/path-list.md"
      }
    },
    {
      "id": "line-name-every-path",
      "label": "Name every closed path",
      "kind": "line",
      "cluster": "access",
      "summary": "Nadia stated on 10 November 2026: Every closed path is named in a list as well as drawn on the map.",
      "date": "2026-11-10",
      "text": "Every closed path is named in a list as well as drawn on the map.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "access/path-list.md",
        "line": 12
      }
    },
    {
      "id": "source-screen-reader-test",
      "label": "Screen reader test",
      "kind": "source",
      "cluster": "access",
      "summary": "The team’s record “Screen reader test”, 10 November 2026.",
      "date": "2026-11-10",
      "text": "The map pins had no names, so a closed path could not be found.\nA plain list of paths was read out in full.",
      "ref": {
        "vault": "team/kestrel",
        "note": "sources/screen-reader-test.md"
      }
    },
    {
      "id": "code-path-list",
      "label": "path_list",
      "kind": "code",
      "cluster": "access",
      "summary": "The function path_list in Kestrel’s made-up code.",
      "text": "def path_list(pack):\n    \"\"\"One line for each path, with its name first and then its state.\"\"\"\n    return [\"%s: %s\" % (path[\"name\"], path[\"state\"]) for path in pack[\"paths\"]]",
      "ref": {
        "repo": "example.test/fernhill/kestrel",
        "path": "kestrel/listing.py",
        "symbol": "path_list",
        "commit": "d8aff7b41b98026d613ed78b58f3ad07370f8e82"
      }
    },
    {
      "id": "note-trail-reports",
      "label": "Trail reports",
      "kind": "note",
      "cluster": "reports",
      "summary": "Which report of a path counts.",
      "ref": {
        "vault": "team/kestrel",
        "note": "reports/trail-reports.md"
      }
    },
    {
      "id": "line-newest-report",
      "label": "Show the newest report",
      "kind": "line",
      "cluster": "reports",
      "summary": "Theo stated on 12 November 2026: A path shows its newest report. Older reports are kept.",
      "date": "2026-11-12",
      "text": "A path shows its newest report. Older reports are kept.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "reports/trail-reports.md",
        "line": 12
      }
    },
    {
      "id": "source-pilot-feedback",
      "label": "Pilot feedback",
      "kind": "source",
      "cluster": "reports",
      "summary": "The team’s record “Pilot feedback”, 12 November 2026.",
      "date": "2026-11-12",
      "text": "Two reports on the same ford: “flooded” on Monday, “clear” on Wednesday. Walkers saw both and did not know which to trust.\nMost walkers wanted one path, not a tour of the app.",
      "ref": {
        "vault": "team/kestrel",
        "note": "sources/pilot-feedback.md"
      }
    },
    {
      "id": "code-latest-report",
      "label": "latest_report",
      "kind": "code",
      "cluster": "reports",
      "summary": "The function latest_report in Kestrel’s made-up code.",
      "text": "def latest_report(reports):\n    \"\"\"The newest report of a path. The older ones are kept, not shown.\"\"\"\n    return max(reports, key=lambda report: report[\"day\"])",
      "ref": {
        "repo": "example.test/fernhill/kestrel",
        "path": "kestrel/reports.py",
        "symbol": "latest_report",
        "commit": "d8aff7b41b98026d613ed78b58f3ad07370f8e82"
      }
    },
    {
      "id": "agent-scout",
      "label": "Scout",
      "kind": "agent",
      "cluster": "team",
      "summary": "Scout is Alice’s first assistant. It is a simulated client."
    },
    {
      "id": "note-release-checklist",
      "label": "Release checklist",
      "kind": "note",
      "cluster": "launch",
      "summary": "What the store build needs.",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/release-checklist.md"
      }
    },
    {
      "id": "line-pilot-packs",
      "label": "Pilot paths in the build",
      "kind": "line",
      "cluster": "launch",
      "summary": "Scout inferred on 17 November 2026: The store build probably needs the map packs of the pilot walks in it.",
      "date": "2026-11-17",
      "text": "The store build probably needs the map packs of the pilot walks in it.",
      "provenance": "inferred",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/release-checklist.md",
        "line": 12
      }
    },
    {
      "id": "note-first-screen",
      "label": "First screen",
      "kind": "note",
      "cluster": "access",
      "summary": "What the app asks first.",
      "ref": {
        "vault": "team/kestrel",
        "note": "access/first-screen.md"
      }
    },
    {
      "id": "line-one-question",
      "label": "Ask for one path",
      "kind": "line",
      "cluster": "access",
      "summary": "Nadia stated on 24 November 2026: The first screen asks one thing: which path are you walking?",
      "date": "2026-11-24",
      "text": "The first screen asks one thing: which path are you walking?",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "access/first-screen.md",
        "line": 12
      }
    },
    {
      "id": "line-launch-friday",
      "label": "Launch on Friday",
      "kind": "line",
      "cluster": "launch",
      "summary": "Alice stated on 1 December 2026: Kestrel launches on Friday 4 June 2027, when both store listings are open.",
      "date": "2026-12-01",
      "text": "Kestrel launches on Friday 4 June 2027, when both store listings are open.",
      "provenance": "stated",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/launch-plan.md",
        "line": 13
      }
    },
    {
      "id": "source-rollout-call",
      "label": "Rollout call",
      "kind": "source",
      "cluster": "launch",
      "summary": "The team’s record “Rollout call”, 1 December 2026.",
      "date": "2026-12-01",
      "text": "Theo: The second store listing opens on Thursday evening, after the first.\nAlice: Then we launch on Friday 4 June 2027, when both are open.",
      "ref": {
        "vault": "team/kestrel",
        "note": "sources/rollout-call.md"
      }
    },
    {
      "id": "agent-relay",
      "label": "Relay",
      "kind": "agent",
      "cluster": "team",
      "summary": "Relay is Alice’s second assistant. It is a simulated client."
    },
    {
      "id": "note-launch-week",
      "label": "Launch week",
      "kind": "note",
      "cluster": "launch",
      "summary": "What changes now that the launch is on Friday.",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/launch-week.md"
      }
    },
    {
      "id": "line-store-text",
      "label": "Store text says Friday",
      "kind": "line",
      "cluster": "launch",
      "summary": "Relay inferred on 3 December 2026: The store text should say Friday 4 June 2027.",
      "date": "2026-12-03",
      "text": "The store text should say Friday 4 June 2027.",
      "provenance": "inferred",
      "ref": {
        "vault": "team/kestrel",
        "note": "launch/launch-week.md",
        "line": 12
      }
    }
  ],
  "edges": [
    {
      "source": "note-launch-plan",
      "target": "line-launch-thursday",
      "kind": "contains"
    },
    {
      "source": "person-alice",
      "target": "line-launch-thursday",
      "kind": "wrote"
    },
    {
      "source": "line-launch-thursday",
      "target": "source-planning-meeting",
      "kind": "cites"
    },
    {
      "source": "note-offline-maps",
      "target": "line-pack-before-walk",
      "kind": "contains"
    },
    {
      "source": "person-theo",
      "target": "line-pack-before-walk",
      "kind": "wrote"
    },
    {
      "source": "line-pack-before-walk",
      "target": "source-field-test",
      "kind": "cites"
    },
    {
      "source": "line-pack-before-walk",
      "target": "code-build-pack",
      "kind": "points_at"
    },
    {
      "source": "note-offline-maps",
      "target": "line-pack-size",
      "kind": "contains"
    },
    {
      "source": "person-theo",
      "target": "line-pack-size",
      "kind": "wrote"
    },
    {
      "source": "line-pack-size",
      "target": "source-field-test",
      "kind": "cites"
    },
    {
      "source": "note-path-list",
      "target": "line-name-every-path",
      "kind": "contains"
    },
    {
      "source": "person-nadia",
      "target": "line-name-every-path",
      "kind": "wrote"
    },
    {
      "source": "line-name-every-path",
      "target": "source-screen-reader-test",
      "kind": "cites"
    },
    {
      "source": "line-name-every-path",
      "target": "code-path-list",
      "kind": "points_at"
    },
    {
      "source": "note-path-list",
      "target": "note-offline-maps",
      "kind": "relates",
      "label": "uses"
    },
    {
      "source": "note-trail-reports",
      "target": "line-newest-report",
      "kind": "contains"
    },
    {
      "source": "person-theo",
      "target": "line-newest-report",
      "kind": "wrote"
    },
    {
      "source": "line-newest-report",
      "target": "source-pilot-feedback",
      "kind": "cites"
    },
    {
      "source": "line-newest-report",
      "target": "code-latest-report",
      "kind": "points_at"
    },
    {
      "source": "note-trail-reports",
      "target": "note-offline-maps",
      "kind": "relates",
      "label": "updates"
    },
    {
      "source": "note-trail-reports",
      "target": "note-path-list",
      "kind": "relates",
      "label": "updates"
    },
    {
      "source": "agent-scout",
      "target": "person-alice",
      "kind": "acts_for"
    },
    {
      "source": "note-release-checklist",
      "target": "line-pilot-packs",
      "kind": "contains"
    },
    {
      "source": "agent-scout",
      "target": "line-pilot-packs",
      "kind": "wrote"
    },
    {
      "source": "line-pilot-packs",
      "target": "source-planning-meeting",
      "kind": "cites"
    },
    {
      "source": "line-pilot-packs",
      "target": "code-build-pack",
      "kind": "points_at"
    },
    {
      "source": "note-release-checklist",
      "target": "note-launch-plan",
      "kind": "relates",
      "label": "depends on"
    },
    {
      "source": "note-release-checklist",
      "target": "note-offline-maps",
      "kind": "relates",
      "label": "depends on"
    },
    {
      "source": "note-first-screen",
      "target": "line-one-question",
      "kind": "contains"
    },
    {
      "source": "person-nadia",
      "target": "line-one-question",
      "kind": "wrote"
    },
    {
      "source": "line-one-question",
      "target": "source-pilot-feedback",
      "kind": "cites"
    },
    {
      "source": "note-first-screen",
      "target": "note-path-list",
      "kind": "relates",
      "label": "opens"
    },
    {
      "source": "note-first-screen",
      "target": "note-trail-reports",
      "kind": "relates",
      "label": "opens"
    },
    {
      "source": "note-launch-plan",
      "target": "line-launch-friday",
      "kind": "contains"
    },
    {
      "source": "person-alice",
      "target": "line-launch-friday",
      "kind": "wrote"
    },
    {
      "source": "line-launch-friday",
      "target": "source-rollout-call",
      "kind": "cites"
    },
    {
      "source": "line-launch-friday",
      "target": "line-launch-thursday",
      "kind": "replaces"
    },
    {
      "source": "agent-relay",
      "target": "person-alice",
      "kind": "acts_for"
    },
    {
      "source": "agent-relay",
      "target": "line-launch-friday",
      "kind": "found"
    },
    {
      "source": "note-launch-week",
      "target": "line-store-text",
      "kind": "contains"
    },
    {
      "source": "agent-relay",
      "target": "line-store-text",
      "kind": "wrote"
    },
    {
      "source": "line-store-text",
      "target": "source-rollout-call",
      "kind": "cites"
    },
    {
      "source": "note-launch-week",
      "target": "note-launch-plan",
      "kind": "relates",
      "label": "depends on"
    },
    {
      "source": "note-launch-week",
      "target": "note-trail-reports",
      "kind": "relates",
      "label": "mentions"
    },
    {
      "source": "note-launch-week",
      "target": "note-first-screen",
      "kind": "relates",
      "label": "mentions"
    }
  ],
  "events": [
    {
      "id": "plan-launch",
      "kind": "added",
      "nodeIds": [
        "note-launch-plan",
        "line-launch-thursday",
        "person-alice",
        "source-planning-meeting"
      ],
      "date": "2026-11-03",
      "summary": "Alice decides at the planning meeting that Kestrel launches on Thursday 3 June 2027."
    },
    {
      "id": "save-maps",
      "kind": "added",
      "nodeIds": [
        "note-offline-maps",
        "line-pack-before-walk",
        "line-pack-size",
        "person-theo",
        "source-field-test",
        "code-build-pack"
      ],
      "date": "2026-11-05",
      "summary": "Theo decides that the phone saves a map pack before a walk, and points at the function that builds it."
    },
    {
      "id": "name-closed-paths",
      "kind": "added",
      "nodeIds": [
        "note-path-list",
        "line-name-every-path",
        "person-nadia",
        "source-screen-reader-test",
        "code-path-list"
      ],
      "date": "2026-11-10",
      "summary": "Nadia decides that a list names every closed path. It uses the paths that Theo’s map packs hold."
    },
    {
      "id": "trust-newest",
      "kind": "added",
      "nodeIds": [
        "note-trail-reports",
        "line-newest-report",
        "person-theo",
        "source-pilot-feedback",
        "code-latest-report"
      ],
      "date": "2026-11-12",
      "summary": "Theo decides that a path shows its newest report. That updates the maps and the list."
    },
    {
      "id": "check-release",
      "kind": "added",
      "nodeIds": [
        "note-release-checklist",
        "line-pilot-packs",
        "agent-scout",
        "person-alice",
        "source-planning-meeting",
        "code-build-pack"
      ],
      "date": "2026-11-17",
      "summary": "Scout, working for Alice, reads the launch plan and the map notes. It infers what the store build needs."
    },
    {
      "id": "shorten-first-screen",
      "kind": "added",
      "nodeIds": [
        "note-first-screen",
        "line-one-question",
        "person-nadia",
        "source-pilot-feedback"
      ],
      "date": "2026-11-24",
      "summary": "Nadia decides that the first screen asks for one path, then opens the list and its reports."
    },
    {
      "id": "move-launch",
      "kind": "corrected",
      "nodeIds": [
        "line-launch-friday",
        "line-launch-thursday",
        "note-launch-plan",
        "person-alice",
        "source-rollout-call"
      ],
      "date": "2026-12-01",
      "summary": "Alice moves the launch from Thursday 3 June 2027 to Friday 4 June 2027. The old line stays as history."
    },
    {
      "id": "ask-relay",
      "kind": "retrieved",
      "nodeIds": [
        "agent-relay",
        "line-launch-friday",
        "line-launch-thursday",
        "person-alice"
      ],
      "date": "2026-12-03",
      "summary": "Relay, in a new session, asks “When does Kestrel launch?” It finds “Kestrel launches on Friday 4 June 2027, when both store listings are open.” Alice stated that on 1 December 2026. It also sees the line that this replaced: “Kestrel launches on Thursday 3 June 2027.”"
    },
    {
      "id": "plan-launch-week",
      "kind": "added",
      "nodeIds": [
        "note-launch-week",
        "line-store-text",
        "agent-relay",
        "person-alice",
        "source-rollout-call"
      ],
      "date": "2026-12-03",
      "summary": "Relay carries the new day into a note for launch week, and links the launch to the reports and the first screen."
    }
  ]
}
