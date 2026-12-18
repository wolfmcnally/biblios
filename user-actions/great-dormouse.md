---
slug: great-dormouse
title: Judge the live table and attachment workflow
status: pending
category: acceptance
urgency: low
blocks:
  - Operator judgment of the example and interface only
filed: 2026-12-18
needed_at: After live table delivery
source: kickoff
refs:
  - plan/phases/searchable-live-tables.md
  - project/examples/live_tables.py
  - project/ADOPTION.md
---

From the repository root, run the example with its invented messages. It creates a temporary shelf, uses offline search and removes that temporary shelf when finished.

```sh
./bin/python project/examples/live_tables.py
```

Look for the change from six to seven and from pending to indexed. The mixed search should show the corrected message, the saved original and the route file. Deleting the corrected row leaves the saved copy and its ticket. Removing that copy releases the last link. Only the route file should remain, with no pending cleanup.

Decide whether the row versions, search status and effect of deleting the last row that links to a file are clear. Record any confusing step or surprising result. This judgment can wait until after delivery.
