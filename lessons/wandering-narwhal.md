---
title: Check a feed change after commit and before releasing the writer
scope: local
proposed_surface: test
source: kickoff
slug: wandering-narwhal
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: Enabling, resetting or disabling the vector feed could report no effect after
    an actual commit.
---

An index helper committed before reading back the result. An exception there looked like a refusal and retrying a reset could replace the lineage again. Read the authoritative state under the same writer on both sides of the call. Interrupt the return and the independent read separately, then race another caller using the original epoch. A later status alone cannot attribute a change once a competing writer has been admitted.