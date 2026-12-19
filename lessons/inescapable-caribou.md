---
title: Keep a cleanup failure active through the first reader after restart
scope: local
proposed_surface: test
source: kickoff
slug: inescapable-caribou
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: Inter-phase Delete correction, public row deletion and last attachment download
- date: '2026-12-19'
  ref: A bound opener published a pending replacement while the prior index lock was
    still held
- date: '2026-12-19'
  ref: A changed old address could enter recovery even though the new source matched
    its committed request
- date: '2026-12-19'
  ref: A competing writable binding opened during an unfinished unseal
- date: '2026-12-19'
  ref: An index retry succeeded after restart while synchronization of its directory
    still failed
- date: '2026-12-19'
  ref: First ingestion mistook a visible mirror for a durable one while the directory
    flush continued to fail
---

The existing interruption proof removed its fault before reopening. Recovery succeeded and the test passed. Keeping a release conflict active through reopen let an ordinary download read an attachment whose last row had already been erased. Exercise admission with the fault still present, try the actual read, then clear the fault and check the original receipt and surviving owners. A test that checks only successful forward recovery cannot detect premature access.