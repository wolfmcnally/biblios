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
- date: '2026-12-19'
  ref: Cancelling during a file dispatch reservation reached both the converter and
    embedder before the final pre-send check
- date: '2026-12-19'
  ref: A retry approved once repeated the same callback on a lost second reply
---

A provider can obey the caller on entry and still send obsolete text after a transport failure. A mock 503 reproduced two calls for each private client after the first call invalidated its scope. Test with cancellation at the transport boundary and count every attempt. Verify the pinned dependency with the same probe before resuming.