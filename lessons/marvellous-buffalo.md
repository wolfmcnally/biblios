---
title: Check the sealed bytes before accepting an apparent rollback
scope: local
proposed_surface: test
source: kickoff
slug: marvellous-buffalo
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: An interrupted unseal left the original manifest but changed the databases
- date: '2026-12-19'
  ref: Restoring the previous sealed manifest after the first database switch admitted
    a damaged seal
---

Compare the original seal after stopping the writer immediately before it changes the manifest. A successful download and an unchanged revision can hide a changed SQLite journal. Also restore the old manifest on a disposable copy after the switch has started. A new owner must preserve the pending operation and refuse the conflicting evidence.