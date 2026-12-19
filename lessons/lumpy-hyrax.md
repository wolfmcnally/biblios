---
title: Synchronize correctness checks with the work they observe
scope: local
proposed_surface: test
source: kickoff
slug: lumpy-hyrax
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: The timeout-first case returned callback failures. At eighteen simultaneous
    test processes, the seven callbacks reached the two-second barrier 2.227 to 2.803
    seconds apart and all 36 trials broke it.
- date: '2026-12-19'
  ref: A late row publication check timed out on the surviving row, while erasure
    and integrity checks passed. The longest observed indexing wait on repeat increased
    from 0.338 seconds alone to 3.444 seconds at eighteen processes. That does not
    prove the cause of the original ten-second timeout.
- date: '2026-12-19'
  ref: The operator required correctness to follow observed work. Reducing the number
    of processes helped reproduce the scheduling problem but did not repair either
    check. The publisher now reports whether it owns the source mutex while a second
    thread completes actual edits.
---

A broken barrier replaced the intended provider error with a callback failure. Fewer test processes hid the problem. Let all real callbacks enter, observe completion of the chosen futures before releasing the other group and advance a controlled clock inside an outstanding call to test deadline behavior. For the worker, observe completion of its actual passes before reading the receipts. Keep real elapsed time for a separate hang watchdog or for measurements. At the original load, all 36 repeated cases passed even with every arrival spread above the old two-second threshold.