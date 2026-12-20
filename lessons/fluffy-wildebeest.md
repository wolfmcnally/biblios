---
title: Check the change set a read-only reviewer can actually see
scope: methodology
proposed_surface: skill
source: kickoff
slug: fluffy-wildebeest
status: candidate
filed: '2026-12-20'
occurrences:
- date: '2026-12-20'
  ref: relational-shelf-reads, implementation advice reported an empty patch for a
    nonempty source change
---

The reviewer could read the candidate files, but the supplied patch contained zero bytes. The reviewer could check the new guidance but could not compare the removed instructions with the last release. The primary regenerated the comparison from the known release and inspected every removal.

When review depends on a supplied patch, compare the saved bytes with a fresh diff from the recorded baseline before dispatch. Check new files separately. An unrelated list of changed paths cannot establish which text disappeared.