---
title: Exercise each physical retry when testing cancellation
scope: local
proposed_surface: test
source: kickoff
slug: rebel-bear
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: owned-data-excision implementation, private inference retry
---

A provider can obey the caller on entry and still send obsolete text after a transport failure. A mock 503 reproduced two calls for each private client after the first call invalidated its scope. Test with cancellation at the transport boundary and count every attempt. Verify the pinned dependency with the same probe before resuming.