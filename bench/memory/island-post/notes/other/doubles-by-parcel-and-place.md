---
type: "Failed approach"
title: "Leaving out each scan of a parcel at a place where it was before"
status: "stable"
generated: {"by": "example-agent/1.0", "at": "2026-03-10T09:00:00Z"}
verified: [{"by": "human:ada", "at": "2026-03-10T10:00:00Z"}]
sources: [{"resource": "https://example.com/changes/2026-03-10", "x-agent-memory-kind": "check"}]
x-agent-memory-id: "doubles-by-parcel-and-place"
x-agent-memory-key: "scans.doubles"
x-agent-memory-scope: "project"
x-agent-memory-settled-by: "human:ada"
x-agent-memory-learned-at: "2026-03-10T09:00:00Z"
x-agent-memory-status: "confirmed"
---

Taken back after a week. A parcel that is sent back passes the same harbour a second time, days later, and these scans were gone from the list.

What works: leave out a scan if the same parcel was read at the same place less than 60 seconds before. Count from its last reading, also if that one was left out, because a parcel that lies under the scanner is read again and again. Other parcels may come in between.
