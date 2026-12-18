---
title: Exclude surviving vector bytes when choosing a marker for a retired row
scope: local
proposed_surface: test
source: kickoff
slug: invisible-rooster
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 a retained vector contained the exact prefix\
    \ used to detect deletion"
---

Two synthetic embeddings formed offset sequences. A 256-byte prefix from the removed vector occurred at offset 7008 in a surviving vector. A raw file scan therefore signaled a leak. Generate distinct coordinates, require each marker to be present before deletion and absent from the surviving values, then inspect the managed files and compare the survivor byte for byte. Verify the live rows separately.