---
title: A multi-file receipt can mention a version without preserving its ownership
scope: local
proposed_surface: test
source: kickoff
slug: tentacled-wren
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 an imported sibling exposed the first file\u2019\
    s superseded content"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a whole-import selection could strand independent\
    \ history"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 one shared import crossed the cleanup batch boundary"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a snapshot on a different selection disagreed with\
    \ the import preview"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a rejected name collision named superseded bytes"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a write to a missing entry named superseded bytes"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a write to a deleted entry named superseded bytes"
- date: '2026-12-18'
  ref: "owned-data-excision \u2014 a rejected write named content from retained history\
    \ only"
- date: '2026-12-19'
  ref: "Removal between two owner lifetimes required redacting one member of the interrupted\
    \ pass while preserving a sibling\u2019s accepted result"
---

A folder import listed several files and several objects on one receipt. After replacement a whole-receipt test could expose the first file’s obsolete content through a sibling. Blanket removal could lose an unrelated earlier version. Even a rejected write could mention a real hash. Test each association against independent ownership, during the pending interval and again after a bounded cleanup. Include one receipt spanning two batches and verify the survivor by reading its actual bytes.