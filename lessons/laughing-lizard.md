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
---

A test that changes the source once can pass because the last check correctly rejects a stale publication. Replacing the bytes a second time with the original makes the abandoned work eligible for reuse. Interrupt after saving the conversion, restore the first source, reopen, and compare the downloaded and returned content. Also exercise a replacement after the first mirror is written but before acceptance, with cleanup on both sides of the next pass.