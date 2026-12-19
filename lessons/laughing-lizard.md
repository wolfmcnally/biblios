---
title: Restore an earlier source before reusing conversion work
scope: local
proposed_surface: test
source: kickoff
slug: laughing-lizard
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: An interrupted first conversion of a file changed after discovery saved the
    replacement's text under the original source. After restoring the original, verification
    passed while download and search returned different versions.
- date: '2026-12-19'
  ref: The released writer could save a replacement under the original conversion
    key and later seal that result. Reopening its writable, read-only and sealed fixtures
    showed how a matching index and valid seal could coexist with the wrong input.
- date: '2026-12-19'
  ref: A disposable custom converter restored the source during the same public call.
    Its origin, current source digest and last change then looked like an innocent
    pair of tag updates. Only unchanged creation evidence or independent review could
    justify the earlier result.
---

A test that changes the source once can pass because the last check correctly rejects a stale publication. Replacing the bytes a second time with the original makes the abandoned work eligible for reuse. Interrupt after saving the conversion, restore the first source, reopen, and compare the downloaded and returned content. Also exercise a replacement after the first mirror is written but before acceptance, with cleanup on both sides of the next pass.