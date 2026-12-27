---
type: "Failed approach"
title: "Writing the settings to a second file, and renaming that one"
status: "stable"
generated: {"by": "example-agent/1.0", "at": "2026-07-14T09:00:00Z"}
verified: [{"by": "human:ada", "at": "2026-07-14T10:00:00Z"}]
sources: [{"resource": "https://example.com/changes/2026-07-14", "x-agent-memory-kind": "check"}]
x-agent-memory-id: "renaming-the-settings-file"
x-agent-memory-key: "settings.saving"
x-agent-memory-scope: "project"
x-agent-memory-settled-by: "human:ada"
x-agent-memory-learned-at: "2026-07-14T09:00:00Z"
x-agent-memory-status: "confirmed"
---

Taken back when a backup was needed. The backup holds a hard link to `settings.json`. After the first renaming it held on to the old file, and so it had kept the same old settings for a month.

What works: write the new settings to `settings.json.new` and close it, then write `settings.json` in its place as before, then remove `settings.json.new`. When loading, take `settings.json.new` if it is there and whole, because then `settings.json` may not be. Otherwise take `settings.json`. If `settings.json.new` is still there and whole when saving, first write `settings.json` from it. Else the computer could go off again while neither file is whole.
