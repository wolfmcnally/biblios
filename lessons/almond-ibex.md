---
title: Keep a read error alive through the next write
scope: local
proposed_surface: test
source: kickoff
slug: almond-ibex
status: candidate
filed: '2026-12-20'
occurrences:
- date: '2026-12-20'
  ref: relational-shelf-reads, retained row limit error blocked a subsequent public
    update on three source rows
- date: '2026-12-20'
  ref: relational-shelf-reads, retaining a byte-limit error on 100 projections of
    192 KiB independently blocked a new append until the query owner finalized the
    cursor
---

The initial read tests released the exception before the next write. A failing read that still had an unread row could hold the cursor through the exception traceback. Closing the connection alone left the next commit waiting for a reader. The work-limit test had passed because SQLite itself interrupted that statement.

When a read can stop early in application code, include input beyond the first rejected item. Retain the error as a caller might for reporting, then commit and verify a change on the same open shelf. In this case the storage library had to close the cursor on every exit. The earlier connection-lifetime observation in `metal-grasshopper` covers a different resource.