---
title: Compare first-use storage as well as the visible result of a refusal
scope: local
proposed_surface: test
source: kickoff
slug: reasonable-dogfish
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: Initial Delete refusal and interrupted external dispatch
- date: '2026-12-19'
  ref: First table creation on an occupied path published the new format before the
    name conflict
- date: '2026-12-19'
  ref: A rejected first replacement migrated the shelf and left a cleanup job
- date: '2026-12-19'
  ref: A refused replacement on an already managed shelf kept an uncommitted edit
- date: '2026-12-19'
  ref: A first-use grant refusal and an absent discard initialized both indexing stores.
    With a populated shelf, even inspecting a stage changed the accepted database
    and excluded the next reader.
- date: '2026-12-19'
  ref: A refused cancellation and a replay of a completed one kept the revision and
    visible entries but switched the settled database to a different journal mode.
    The next reader could no longer open the shelf.
---

A known initial rejection preserved the revision and original download, so the first check passed. The same call had upgraded the manifest and created a permanent cleanup database. Use an unconverted fixture, compare the manifest bytes and database inventory before and after refusal, then reopen and retry the original identity. A second case on an already managed shelf cannot expose a first-use migration.