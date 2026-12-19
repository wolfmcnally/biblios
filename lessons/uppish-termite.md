---
title: Lose the reply to a staging rename as well as the final publication
scope: local
proposed_surface: test
source: kickoff
slug: uppish-termite
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: A lost staging rename reply left a private directory after a failed shelf creation
- date: '2026-12-19'
  ref: After the retention record moved ahead of the file rename, the earlier fault
    left a partial in place. Its second retention masked a missing flush. Failing
    after the final move as well caught the deliberately omitted retry.
---

Interrupt creation on a missing path and inside an existing empty directory. Inject a failure immediately after each successful rename, including a failure while undoing an earlier one. Inspect the actual names and contents before retrying under a fresh owner. An unchanged destination, a preserved directory and a published shelf require different recovery actions.