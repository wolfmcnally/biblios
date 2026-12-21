---
title: Verify file and table progress independently in a mixed search
scope: local
proposed_surface: test
source: kickoff
slug: denim-fennec
status: candidate
filed: '2026-12-20'
occurrences:
- date: '2026-12-20'
  ref: mixed-source-search, installed upgrade after deriving a file and then creating
    a table
---

In the saved fixture the worker had indexed the row through sequence 1, but the file pass had only observed namespace revision 1 of 2. The combined lag flag correctly stayed set. A normal file discovery pass advanced the revision without converting the file or embedding it again. Then a row-only edit made the two file revisions agree while the table was still one sequence behind.

When checking a mixed answer, read its table sequence, indexed-through value and pending count alongside the file revision. Exercise one change in each direction. Check both the mixed and file-only results on a pending row edit, and check whether the file pass really called a provider before attributing the cost to catch-up.