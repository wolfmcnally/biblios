---
title: Inspect siblings when a shelf directory contains SQLite URI syntax
scope: local
proposed_surface: test
source: kickoff
slug: eager-dragonfly
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: A successful reconciliation inside a directory containing a number sign also
    created an empty file beside that directory. An inventory rooted inside the shelf
    could not see it.
---

Use a disposable parent with a storage directory containing a number sign, a question mark or a percent escape. Compare the parent inventory and any preexisting sibling as well as the expected database. Exercise unbuilt and built search, a reader checkpoint, cache warm and removal. A document name containing the same characters is a separate positive control.