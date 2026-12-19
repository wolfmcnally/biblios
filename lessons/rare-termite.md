---
title: Check older writer behavior before claiming it will refuse a new record
scope: local
proposed_surface: test
source: kickoff
slug: rare-termite
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: A released writer finished cleanup on a disposable upgraded shelf despite the
    newer mirror retention schema. The initial upgrade advice promised refusal.
---

The producer can change a format label without an older consumer ever checking it. A mistaken promise that an old writer will stop invites changes to upgraded data. Distinguish opening a shelf from the first write of the record and trace which checks actually guard a destructive operation. Where rollback is backup only, document that boundary and the later changes a restore will lose.