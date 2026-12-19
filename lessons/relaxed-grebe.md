---
title: Retry a path after an interrupted dispatch and a competing removal
scope: local
proposed_surface: test
source: kickoff
slug: relaxed-grebe
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: Directory tag retry before dispatch and after a committed rename
- date: '2026-12-18'
  ref: Removal selected a replacement after a pre-dispatch exit
- date: '2026-12-18'
  ref: Update changed the replacement at a reused path
- date: '2026-12-18'
  ref: Rename moved the replacement after a stopped writer
- date: '2026-12-18'
  ref: Copy read a replacement source after a stopped writer
- date: '2026-12-18'
  ref: Add created a file under a newly created parent
- date: '2026-12-18'
  ref: Directory creation entered a replacement parent
- date: '2026-12-18'
  ref: Move wrote to a new parent under the same name
- date: '2026-12-18'
  ref: Copy published into a newly created destination
- date: '2026-12-18'
  ref: Table creation followed a replacement parent
- date: '2026-12-18'
  ref: Recovery dropped a released removal fingerprint before a retry
- date: '2026-12-19'
  ref: A completed first-ingestion key authorized a different file after the original
    permission was consumed
- date: '2026-12-19'
  ref: A grant interrupted before its permission transaction committed followed a
    replacement at the same path
- date: '2026-12-19'
  ref: An earlier grant that returned false left its key available to approve another
    file
- date: '2026-12-19'
  ref: "Removing one file before replay of an interrupted parallel pass required redacting\
    \ that dispatch while preserving its sibling\u2019s uncertain result"
---

A retry after a committed tag change followed the original file correctly. When the writer stopped before Castle reserved the operation, the retry tagged a replacement at the reused path. Removing the file had scrubbed the old request along with the selected identifiers. Interrupt on both sides of dispatch, close the original lifetime, permanently remove the target and put another file at the same path. Compare the new file, the old outcome and the revision as well as the retry response. Repeat without a competing change to prove that the unchanged request still works.