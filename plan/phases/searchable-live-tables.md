---
id: searchable-live-tables
title: Live rows, attachments and mixed search
order: '13'
parent: null
depends_on:
- owned-data-excision
informs: []
review_lane: full
evidence_lane: full
---

# Live rows, attachments and mixed search

## Goal

An application can keep multiple named tables on a shelf, read and update individual rows concurrently, attach arbitrary files and opt into searching current rows alongside current documents. A correction becomes authoritative when committed. A successful deletion permanently excises the row and the last-owned data it selected.

## Decomposition

One table requires committed storage, disclosure controls, search, removal and recovery to work together. Keep those checks in one outcome after the separate transition for existing file users.

## Authority and boundaries

The operator authorized live tables and the retention decisions in the [brief](../../briefs/live-tables.md). Castle owns the namespace, schema, current row values, compact operation receipts, links and rediscoverable changes. Palace indexes only a deterministic text projection. Each table consumes one namespace entry. Folder naming and capacity constraints apply. Rows never require file entries or a permanent log of value changes. Previews belong to clients. A row owns its file links until deletion. An application needing an independent copy keeps a separate entry.

## Deliverables

- Typed creation and lookup, fixed typed columns, direct reads, stable pages, conditional writes, compact receipts and search selection for directory and bound clients. Support the existing namespace lifecycle for tables.
- Multiple attachments per row through existing file entries and ordinary conversion, with verified permanent removal of the last occurrence and preservation of independent copies.
- Incremental projection, provider fencing, row-specific progress and waiting, explicit reconciliation and an opt-in resident worker. Mixed search on a shelf and across a stack uses one ranking pass.
- Recovery, sealing, verification, a small runnable example, migration guidance, independent review and deterministic synthetic tests.

## Acceptance

| Case | Required observation |
| --- | --- |
| LT-01 | Two folders can share a leaf name, siblings cannot. Rename, move, copy, reopen and remove preserve the intended identities. Unaware readers refuse a table-bearing shelf safely. Earlier shelves and file-only defaults remain supported. |
| LT-02 | Independent rows do not require a shared revision precondition. One of two competing edits to a version wins. A stale predicate cursor, schema or row version refuses. Identical retries return the original receipt. A changed request conflicts. Excision redacts retries without recreating data. |
| LT-03 | A copy freezes its own values. Repeated edits do not retain a log of old bodies. Snapshots hold entry membership only. After deletion inspect managed sources, receipts, mirrors, indexes, caches and SQLite side files. Multiple attachments include a shared file and a downloadable unsupported type. Preserve the shared occurrence until its last link goes. |
| LT-04 | Index only selected text in schema order. Split only an oversized projection. No excluded data reaches embeddings, reranking or snippets. Withdrawal invalidates stale index entries before asynchronous cleanup and suppresses late jobs and retries while keeping the source. |
| LT-05 | Unrelated rows stay searchable through edits and deletion, with their vectors unchanged. A delayed job cannot overwrite a newer version. A restart after either source or index commit converges. Report pending age, coverage, provider failures and completion per table and by receipt. Respect cancellation, backoff and uncertain outcomes. |
| LT-06 | Single-shelf and stack searches opt into typed hits with exact versions. Verify one rerank, file-only results, mixed results, and current evidence at scoring and assembly. Sealing refuses unsettled changes, a settled copy remains readable without writes and sealed mutations refuse. |
| LT-07 | Exercise concurrent writes, recovery and bounded worker progress on a throwaway local shelf. Report observed timing with its workload and limitations. Focused checks, proof governance, changed-path selection and the final full gate pass. |

## Brief refs

- [Live tables and operator decisions](../../briefs/live-tables.md)
- [Shelf and stack design](../../briefs/BRIEF.md)
- [Metadata authority](../../briefs/metadata-authority.md)
- [Change discovery and replay](../../briefs/castle-incremental-admission-requirement.md)
- [Provider throttling](../../briefs/provider-throttling.md)

## User Demo

User Demo: Run the local example in a disposable directory, inspect row and document results after a correction, then remove a row and inspect survival of its independent copy. The operator judges the usability of the workflow after delivery. All correctness criteria use executable checks.

## Exclusions

No UI, SQL passthrough, individual attachment removal, arbitrary type conversions, real data, paid inference, shared-drive writer support, MCP, deployment or change to unrelated phases. No guaranteed latency. Release follows the published dependency tags and its own qualification checks.
