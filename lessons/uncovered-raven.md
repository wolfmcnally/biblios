---
title: Interrupt a write inside the cleanup transaction when qualifying reopen
scope: local
proposed_surface: test
source: kickoff
slug: uncovered-raven
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 an uncommitted ledger writer left a rollback\
    \ journal on owner reopen"
- date: '2026-12-19'
  ref: After reader settlement a feed change spilled pages before COMMIT. The next
    writer could not perform its own first read until SQLite rolled the transaction
    back.
- date: '2026-12-19'
  ref: The cancellation decision also writes a settled database. Forcing modified
    pages to disk before interrupting that transaction exercised rollback on the next
    owner open.
- date: '2026-12-19'
  ref: A process stopped after ordinary import preparation left the directory unavailable.
    Calling explicit Castle recovery first hid the failure of the public owner open.
    Exercise that open with both complete and incomplete staged content.
- date: '2026-12-19'
  ref: An I/O error before the first journal unlink rolled back removal preparation
    but left Castle's storage failure flag. The unchanged predecessor needed ordinary
    recovery. The same error after unlink required completing the removal.
---

Raising an exception on either side of a commit leaves a usable database. Terminating a disposable writer with uncommitted changes on disk left a rollback journal. An initial read-only query could prevent the owner from recovering the shelf. Exercise an interrupted transaction that actually writes pages, confirm the journal exists and use the public owner reopen before checking surviving data and completed rollback.