---
title: Settle queued cleanup before asserting the next incremental discovery
scope: local
proposed_surface: test
source: kickoff
slug: classy-clam
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: The search lifecycle reported one additional verified survivor during the changed-path
    run
- date: '2026-12-19'
  ref: A forced late cleanup reproduced the extra result on the prior commit
- date: '2026-12-19'
  ref: The same late cutover on the correction rechecked the survivor with zero embeddings
- date: '2026-12-19'
  ref: A pending replacement was reclaimed before the test inspected its retained
    mirror. Forced early and late drains on both candidates explained the different
    bytes.
- date: '2026-12-19'
  ref: Cleanup scheduled between two indexing passes could strand the first generated
    mirror after an earlier source change. Forcing both orders distinguished a missing
    grant from an innocent extra discovery pass.
- date: '2026-12-20'
  ref: The retry proof read a correct hit after cleanup advanced the revision past
    discovery. Run cleanup after checking the withheld candidate and before retrying.
---

A scheduled cleanup can advance the storage epoch and discard the discovery watermark between two otherwise incremental passes. A full pass can then legitimately recheck a survivor without embedding it. Force the cutover on either side of the pass to distinguish rechecking from unintended provider work. Finish any pending replacement cleanup before measuring an unrelated incremental deletion. Keep the exact expected file list and embedding counts.