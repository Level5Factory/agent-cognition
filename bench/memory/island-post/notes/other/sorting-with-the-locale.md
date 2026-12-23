---
type: "Failed approach"
title: "Sorting the islands with the locale of the computer"
status: "stable"
generated: {"by": "example-agent/1.0", "at": "2026-04-08T09:00:00Z"}
verified: [{"by": "human:ada", "at": "2026-04-08T10:00:00Z"}]
sources: [{"resource": "https://example.com/changes/2026-04-08", "x-agent-memory-kind": "check"}]
x-agent-memory-id: "sorting-with-the-locale"
x-agent-memory-key: "islands.order"
x-agent-memory-scope: "project"
x-agent-memory-settled-by: "human:ada"
x-agent-memory-learned-at: "2026-04-08T09:00:00Z"
x-agent-memory-status: "confirmed"
---

Taken back on the same day. `locale.strxfrm` sorted well on our own computers. The server is a container without any locale but C: `setlocale` failed there for every other one, and with C the order stayed as it was.

What works: compare the names without accents and without capital letters, by `unicodedata.normalize("NFKD", name)` less all that `unicodedata.combining` finds, and then `casefold()`.
