---
id: mixed-source-search
title: Search live rows and grouped files on one shelf
order: '15'
parent: null
depends_on:
- distinct-source-results
- searchable-live-tables
- relational-shelf-reads
informs: []
review_lane: full
evidence_lane: full
---

# Search live rows and grouped files on one shelf

## Goal

A client that embeds document bodies literally and treats the final filename separately can search selected row text with those documents on the same shelf. A single ranked answer preserves the client's file grouping and eligibility rules.

## Decomposition

This bounded compatibility correction has one observable outcome. Neither the row representation nor mixed grouping alone lets the client obtain that answer. The operator authorized implementation and local qualification. Publication, deployment, live provider calls, dependency changes and consumer changes are outside this phase.

## Authority and boundaries

The operator requires support for existing clients with an explicit input representation. Keep Palace's selector and recorded identity authoritative. Require a deliberate match for literal row inputs and check actual input evidence. Rows have no filename. Preserve ordinary breadcrumb indexing, source permissions and commits, receipts, SQL, asynchronous coverage and mandatory disposal. Keep file keys and accepted stages file-specific. Count a live row once per shelf, table and row in grouped mixed mode. Only the caller's admitted shelves and selected live text can enter row search. No new access, copied sources, second index, implicit rebuild or relabeling.

## Deliverables

- Explicit indexing of selected row bodies alongside files with compatible declared inputs, including resident work, recovery and verification.
- Mixed shelf and stack search with distinct file sources, typed current row hits and one bounded ranking pass.
- Focused synthetic proofs, a saved 2.1.0 shelf check, adoption guidance and a version recommendation.

## Acceptance

| Case | Required observation |
| --- | --- |
| MIX-01 | Reproduce the independent row indexing and grouped search refusals in published 2.1.0. Use a closed synthetic shelf from that release. Keep the file, accepted stage, original vectors and selector through catch-up. Report any required migration. |
| MIX-02 | A missing or incompatible declaration refuses before dispatch. Under the matching declaration embed only nonempty selected label/value text in schema order, including the final part. Preserve the default convention. Check actual input evidence, refuse damaged coverage and verify recovery. |
| MIX-03 | On bound shelf and stack calls return an eligible file and the winning part of each eligible row with current version and schema in one rerank. File keys still group and reject by accepted stage. Unselected fields, stale rows and withdrawn projections cannot reach new scoring calls. File-only searches exclude rows. |
| MIX-04 | Exercise a correction during search and suppress the obsolete result at assembly. Show current bounded SQL reads through lag, eventual catch-up, readable checkpoint and reopen. Delete permanently, verify redacted retry evidence and an unaffected file. Preserve existing ownership and worker constraints. |
| MIX-05 | Exercise the installed interface on disposable local fixtures. Pass focused checks, independent plan and code advice with primary dispositions, proof governance, changed-path selection and the bare full handoff gate. Distinguish offline compatibility from deployed model quality. |

## Brief refs

- [Live table concurrency and search](../../briefs/live-tables.md#concurrency-and-search)
- [Embedding identity and stacks](../../briefs/BRIEF.md#identity)

## User Demo

User Demo: Review the mixed answer and the reported lag after a correction on a disposable shelf. The operator judges relevance and adoption separately.
