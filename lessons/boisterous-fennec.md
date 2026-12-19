---
title: Observe durability at the actual database write
scope: local
proposed_surface: test
source: kickoff
slug: boisterous-fennec
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: The index bootstrap reset synchronous to NORMAL before creating the schema
- date: '2026-12-19'
  ref: A successful filesystem sync did not confirm a macOS device flush for the staged
    checkpoint or its directory. The injected device error showed that the old path
    could report success without asking.
- date: '2026-12-19'
  ref: SQLite storage errors while saving an indexing permission came after the source
    result. Failing WAL sync on either side of the grant exposed a raw exception from
    a directory command and an uncertain result for a known bound commit.
- date: '2026-12-19'
  ref: Interrupting the final table lookup after creation returned the read's no-effect
    diagnosis for a known commit. Both public callers and exact replay showed this
    while a fresh lookup always found one committed revision.
---

An assertion after opening the index saw the expected SQLite settings. The schema had already been created with weaker settings. Observe each mutating statement during bootstrap and disposal, including journal transitions, and check the database and operation as well as the values. Exercise the public writer when a setting cannot be honored and verify that an early refusal preserves the original revision and files.