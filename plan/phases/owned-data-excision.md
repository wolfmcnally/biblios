---
id: owned-data-excision
title: Permanent removal and reclamation on every shelf
order: '12'
parent: null
depends_on:
- distinct-source-results
informs: []
review_lane: full
evidence_lane: full
---

# Permanent removal and reclamation on every shelf

## Goal

A successful removal permanently excises the selected file, directory or snapshot and unneeded history from storage Biblios manages. Updating a file makes the correction visible immediately and retires unneeded earlier versions in batches. These operations apply to existing shelves as well as new ones. This is the independently verifiable change in retention that live tables require.

## Decomposition

This is a prerequisite with its own transition for all existing file and snapshot users. Accept the file lifecycle independently before introducing table writes. Keep storage, serving, recovery and their tests together because a single successful removal must meet all four obligations.

## Authority and transition

On 2026-12-18 the operator directed that “Biblios should always do full excision of removed data with cleanup of index and castle bytes when no longer referenced.” They selected “Purge on every shelf” and “Purge old versions in batches”. A removed entry can no longer be recovered by reading retained history. Existing users should keep an independent copy where needed and coordinate a reader upgrade before writing. Opening or installing the release grants no authority to purge prior removals. The change covers new operations through Biblios. Ordinary Castle deletion, independent copies and historical data outside this selection keep their existing contracts.

## Deliverables

- Apply permanent removal to directory, bound and CLI operations, with explicit custody checks, complete cleanup of selected history and derived state, recoverable progress and safe retry.
- Reclaim obsolete versions after edits in bounded batches. Report pending work and failures, resume it after reopening, and provide an explicit way to drain it.
- Reject obsolete text before retrieval results or new scoring and embedding requests, including retries. Preserve independent references, user edits outside the selection and current unrelated search results.
- Document the irreversible transition, recovery and deployment boundaries. Exercise synthetic shelves from 0.7.3, current callers and realistic failures.

## Acceptance

| Case | Required observation |
| --- | --- |
| RM-01 | On a supported older shelf the seal, contents, edited mirrors, pending indexing, prior removals and unaffected replays survive opening and use. Unsafe writers refuse before destructive changes. |
| RM-02 | An indexed entry with prior versions leaves no owned source or derived content on successful removal. Check the mirrors, retained versions, Palace full-text and vector state, SQLite files and side files, caches and Castle objects. A copied or shared occurrence remains searchable and readable until its last owner leaves. |
| RM-03 | Subtrees and snapshots respect the same boundaries. A moved survivor, unrelated data, independent user edit, pending authenticated stage or historical deletion is preserved, or a conflicting selection is refused. |
| RM-04 | A failure at the storage transition or in derived cleanup never produces a success. A fresh owner can resume the original operation and verify the successor. Same-operation retries cannot resurrect removed data. Changed bound requests conflict and unaffected calls retain their outcome. |
| RM-05 | Replacement immediately changes authoritative reads. During pending disposal no stale content reaches the answer, the next provider call or its retry on single shelves or stacks. A late result cannot republish it. Repeated edits coalesce and cleanup still works across restart. |
| RM-06 | The typed API and CLI preserve other released behavior, including distinct results, vector acceleration, read-only admission and edited mirrors. Focused probes, proof governance, changed-path selection and the final full gate pass. |

## Brief refs

- [Operations and ownership](../../briefs/BRIEF.md)
- [Retention and cleanup decisions](../../briefs/live-tables.md)
- [Metadata and mirrors](../../briefs/metadata-authority.md)
- [Incremental admission and replay](../../briefs/castle-incremental-admission-requirement.md)
- [Provider throttling](../../briefs/provider-throttling.md)

## User Demo

User Demo: N/A — deterministic library and CLI behavior on disposable local data. The operator retains deployment, backup and custody decisions.

## Exclusions

No automatic sweep of past deletions, retroactive erasure from backups, claims about physical media or external providers, credentials, paid calls, service deployments or real user data. Keep unrelated work under its existing ownership. The next phase adds table and row behavior. Final public release is separate and requires published dependency tags.
