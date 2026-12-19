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
---

A retry after a committed tag change followed the original file correctly. When the writer stopped before Castle reserved the operation, the retry tagged a replacement at the reused path. Removing the file had scrubbed the old request along with the selected identifiers. Interrupt on both sides of dispatch, close the original lifetime, permanently remove the target and put another file at the same path. Compare the new file, the old outcome and the revision as well as the retry response. Repeat without a competing change to prove that the unchanged request still works.