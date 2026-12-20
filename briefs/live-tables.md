---
title: Live tables in Biblios
date: '2026-12-20'
status: draft
scope: Row storage, concurrent edits, relational reads and search for live tables in a shelf.
---

# Live tables in Biblios

Many named tables can share a shelf with files and folders. For example, an application can put chat messages in one table, read the newest messages immediately and search them alongside documents. Correcting one message should leave every other message searchable.

A table has one stable entry ID and follows its parent directory’s name and capacity rules. Rows consume no additional namespace entries. Different folders may use the same leaf name. The table stores current values and compact operation receipts. Index only the text columns the application selects.

## Operator rulings

On 2026-12-18 the operator extended the following retention decisions to future operations on every supported shelf. Earlier file and row deletion proposals have been superseded.

1. **Keep the latest values and compact receipts.** An edit replaces the previous row values. Release superseded values once copies, snapshots, active reads and crash recovery no longer need them. Keep enough information to recognize retries, return receipts and detect conflicts without archiving every edit's contents. A caller cannot rely on retrieving an arbitrary past version.
2. **Remove permanently.** A row deletion excises its values, prior searchable representations, attachment links and files with no other owner. A file or subtree removal has the same effect on its selected history and derived records. An independent copy remains independent. Require exclusive custody and refuse unsafe cleanup. Opening a shelf does not purge previous removals. See [shelf operations](BRIEF.md#operations) for limits.
3. **Withdrawing a column from search takes effect immediately.** As soon as the selection change commits, exclude the withdrawn field from search results and all new embedding and reranking requests, including retries. Acknowledge the change without waiting for cleanup. Remove obsolete index data in the background and report progress until cleanup finishes. Old index data can remain on disk in the meantime. The source column stays intact.
4. **Reclaim replaced versions in batches.** Reads and new provider requests use current data. Discard obsolete file and row versions and their stale indexes in the background. Show pending cleanup and failures, rediscover unfinished work after reopening and allow an explicit drain. A successful edit can precede completion of that cleanup.
5. **Search the whole shelf in a terminal.** In 1.0.1 the operator chose to include documents and eligible live rows in ordinary user searches. Provide an explicit file filter. Preserve the file-only default for Python callers, JSON requests and redirected standard output. Let these callers request both kinds of result.

## Attachment ownership

**Attach existing files.** Link one or more file entries to a row by stable entry ID and exact content address. Each entry supplies its own path and media type. Store bytes once per content address. Use ordinary file conversion and indexing where supported. Other file types remain downloadable. An update may append links. The client decides how to preview attachments. A copied table can share a file. Removing the last link excises the linked entry and only the bytes no longer owned elsewhere.

## What the file experiments established

As of 2026-12-17, these observations come from local runs with Biblios 0.7.0, Castle 0.4.0, Palace 0.8.0 and Drawbridge 0.3.1. I selected just the ID and body from a SQLite table with a third, private column, then used existing file operations to compare two representations. The probes used `HashEmbedder` and `OverlapReranker`. They exercised local storage and indexing. They did not measure model quality, network latency or a native table implementation.

| Experiment | Observation | Implication |
| --- | --- | --- |
| Three short messages under separate Markdown headings in one file | Each was searchable. Replacing the file to edit one message withheld all three until reconciliation. | Separate chunks alone give the wrong unit of freshness. |
| One file per message | Editing one twice and deleting another hid just those two. The third remained searchable. After close and reopen, one ordinary pass embedded only the final edit. The next pass had no work. | The current per-entry checks give a useful model for row publication. |
| Delete the first of 100 numbered sections in one document | All 99 surviving message sections were embedded again. Palace includes section position in its chunk identity. | Key a row by identity, independent of sort position, neighbors and display path. |
| Index 100 short messages as separate files | 200 embedding inputs, one body and one filename per file. The initial serial pass took 16.531 seconds. | A file per row is a useful prototype. It pays for namespace entries, mirrors and synthetic filename chunks. Castle also bounds a namespace at 100,000 live entries. |
| Append ten more messages individually, reconciling after each | Median reconciliation time was 156.8 ms and the slowest was 210.7 ms. Each new message was found. | These ten local observations exclude the write, scheduling and real providers. They support trying incremental indexing. They cannot establish an end-to-end time bound. |

### Can the shelf hold a SQLite file directly?

Yes. I put a serialized SQLite database with 1,000 short messages in a single ordinary shelf entry. I edited one row ten times, serializing and replacing the entry each time. Replaying each operation with its original ID added no revision. An insert and a deletion also survived reopening. SQLite's integrity check passed and all 1,000 final rows matched the in-memory reference under the original shelf entry ID.

The first image was 196,608 bytes. Ten edits to one row submitted 1,966,080 bytes across ten distinct replacement images, excluding retries. That measures the bytes presented to Biblios, not physical disk use. A complete SQLite snapshot is a practical interchange format and a useful small-table baseline. With this approach the cost per edit grows with the database, and the existing file interface still gives no independent row search or row conflict detection.

### What a file retains after edits

On 2026-12-18 I replaced a 1 KiB file on a disposable shelf 20 times with distinct 1 KiB values. After reopening, retrying the first edit returned its original receipt and left the latest contents in place. The [retained-content interface](../project/ADOPTION.md#retain-inspect-and-excise) still returned all 21 distinct values, totaling 21 KiB of payload for 1 KiB of current data. This measures readable file contents, excluding storage overhead. A file per row would inherit that retention cost.

### A missing-entry failure

I reproduced this on both 0.7.0 and 0.7.3. Start from an indexed shelf, add A, pause its embedder and add B from another thread. B downloaded correctly. After A finished, the index reported the latest revision and a clean status. Reopening and running two ordinary passes still missed B. Naming B explicitly recovered it. Adding B just after A finished worked. A second reproduction needed no concurrency at all. Add both, then reconcile only A.

The common error was treating a revision observed while checking one entry as proof that the entire shelf had been examined. Checking A could also let a preloaded B publish its old bytes. A named call could hide queued work in the lag report. A refused version check or an attempt to resume work that had never started could also consume a pending change. The [indexing correction](../project/biblios/core.py) separates the revision checked for each entry from progress through complete revisions and includes outstanding marks in lag. The [progress tests](../project/tests/test_progress.py) and [concurrency tests](../project/tests/test_concurrency.py) exercise both omissions, stale publication, queued work and rejected versions. The two-thread reproduction then found B on the first ordinary pass after reopen.

The indexing code is identical in the four tags from 0.7.0 through 0.7.3. A cursor saved by any of them can already be ahead of the work. The correction preserves the existing format. For a known omission use `shelf.reconcile(settings, entry_ids=[entry_id])`. If the affected set is unknown, request `shelf.reconcile(settings, sweep=True)` on a writable shelf. This examines the whole shelf and may incur provider charges. A successful integrity check alone did not detect the omission in the experiment.

### Compatibility check

I repeated the race and SQLite snapshot experiments with the 0.7.3 tag, Palace 0.8.2 and Drawbridge 0.4.0 on 2026-12-17. The race and snapshot sizes matched the original results. The corrected code opened shelves written with both sets of dependencies, preserved direct edits, and indexed just the missing document on an explicit repair. The corrected code and the 0.7.3 reader each finished the other's pending work, sealed the shelf and opened the other's seal. Both returned the expected hits without changing the sealed files.

## Ownership and storage

A table has a stable shelf entry ID, a schema revision and a sequence of committed changes. Give columns stable IDs, names, scalar types and nullability. Choose searchable text columns explicitly, in a deterministic order. A row gets an immutable, never-reused ID, a version for conditional writes and an insertion sequence for stable paging. Identical messages remain distinct. Order by insertion sequence and row ID, with the author's timestamp as ordinary data.

Keep the current row values, version numbers and deletion records under Castle's authority. One committed mutation must bind the row change, the operation ID, the request digest, the receipt and enough information to rediscover the change after a crash. A write to one database followed by a best-effort enqueue in another can lose the only notice of a committed row.

Recovery must be able to rebuild the table from the retained state without replaying a permanent stream of old row values. A version number can tell a caller that a message changed even after the earlier text is gone. Receipts still grow with the number of writes. Account for them separately from row contents and avoid retaining a full request body in a retry record. Ordinary reclamation may leave traces in free pages and write-ahead logs. Excision must cover those traces in stores Biblios manages.

A direct read must see at least the caller's acknowledged write or report unavailability. Search may lag independently. Route writes through Biblios. Editing a database in place behind an immutable content address would invalidate history, replay and seals. Importing an outside SQLite file is a separate snapshot operation.

Castle’s table interface stores current typed values, versions, links and compact receipts together. Read and page those rows directly. Palace’s logical text sources allow a stable row key with no filename chunk. Keep ordinary edit work proportional to affected data. Full removal may rebuild a store and must preserve unrelated records.

## Relational reads on one shelf

On 2026-12-20 the operator requested a bounded, parameterized SQL read API for 2.1.0. A reader needs to filter, order, join and summarize committed data before any search worker runs. A query sees one consistent snapshot of the public logical tables the caller binds on a single authorized shelf. Each call takes a fresh snapshot. Keep edits on the existing conditional write and retry interfaces. There is no migration, new grant, cross-shelf query or general connection to a storage database.

For example, a chat client can ask for the newest messages in one conversation, walk backwards from the oldest displayed insertion position and fetch later arrivals after the newest displayed position. Editing an earlier message preserves its position. Use the insertion position within the same table as a cursor across appends. An author's timestamp may repeat or arrive out of order. For a time interval use a common UTC unit, include the start, exclude the end and break ties by position. A position cursor does not freeze edits or removals across calls.

Castle 1.0.1 exposes the schema and committed row pages, including each row's immutable insertion position, ID and current version. The namespace revision alone misses edits. A bounded query can project public rows into SQLite for one call and discard the working data when it finishes. This keeps the storage layout private and avoids another persistent copy or a SQL parser. It also makes the input size matter even for a short result. State the input, work and output bounds, refuse incomplete answers and measure the cost on disposable shelves. Keep search selection and provider access separate from permission to read source columns.

## Proposed Python API

These names are illustrative. Use typed requests and results underneath the convenience methods. Each operation ID below represents a distinct UUID saved with its original request before dispatch.

```python
messages = shelf.create_table(
    "messages",
    columns=(Text("thread"), Text("speaker"), Text("body"), Integer("priority")),
    searchable=("speaker", "body"),
    operation_id=create_id,
)
messages = shelf.table("messages")  # also works after reopening
added = messages.insert(
    {"thread": "harbour", "speaker": "Pat", "body": "Ferry at six", "priority": 1},
    operation_id=insert_id,
)
row = messages.get(added.row_id)
page = messages.select(where=Eq("thread", "harbour"), after=None, limit=50)
edited = messages.update(
    row.row_id, {"body": "Ferry at seven"}, if_version=row.version, operation_id=edit_id
)
state = shelf.wait_indexed(edited, timeout=30)
if state.outcome == "indexed":
    results = stack.search("ferry", include_rows=True, **providers)
removed = messages.delete(edited.row_id, if_version=edited.version, operation_id=delete_id)
```

- **Create and find.** `create_table` returns a handle bound to the table ID and schema revision. `ls` and `stat` identify the table as one entry. Its path can change. A handle never silently follows a different object that later occupies that path.
- **Read and write.** A row write returns a receipt with shelf ID, table ID, row ID, new version, change sequence and operation ID. `get` returns current fields and version. `select` returns typed rows, a snapshot revision and a continuation token tied to that snapshot and predicate. Refuse an expired token so the caller can restart. The [relational read interface](#relational-reads-on-one-shelf) adds a separate query over selected public tables.
- **Retry and conflict.** Repeating a committed request with the same operation ID and payload returns the original receipt, even if another edit followed it. Reuse with different inputs is an operation conflict. After excision, follow the [existing redaction approach](../project/ADOPTION.md#retain-inspect-and-excise). Keep the operation ID and request digest to detect conflicts, but return a redacted result on an exact retry without recreating the row.
- **Concurrent writes.** For a fresh request, compare the schema and row versions inside the mutation. A stale edit or delete returns a typed conflict so the caller can reread and decide. Two writers appending or editing different rows need no shared expected shelf revision. Keep the existing `BoundShelf.curate` precondition for existing actions. Give bound clients the same typed row requests and receipts through a separate method.
- **Table lifecycle.** Reuse `rename`, `move`, `copy` and `remove`. A copy takes one committed snapshot under a new table ID. Make schema changes conditional on the schema revision. Start with fixed columns and a versioned search selection. Defer arbitrary type conversions until their data-preservation semantics are specified.
- **Compatibility.** Keep existing file calls, result shapes and machine-readable CLI output working. Add a typed row reference to the opt-in Python search result. A shelf that first uses this feature should declare the capability so a reader that cannot understand it refuses safely. Prove that refusal with a released reader before choosing an on-disk representation. Existing shelves need no changes to retain file-only behavior.

## Concurrency and search

Use one writable shelf owner serving concurrent clients. Serialize short commits and allow snapshot reads. Give each worker its own SQLite connection, use local storage and bound the wait for a busy writer. With two connections to a local SQLite 3.53.1 database in WAL mode on 2026-12-17, a reader held the old version across another connection's commit. A fresh read saw the new version. A conditional update using the old version matched zero rows. A second simultaneous `BEGIN IMMEDIATE` with zero timeout returned `SQLITE_BUSY`. These observations support the design on one machine. They do not qualify a shared network drive or concurrent sync of an open database. A repeat of the shelf experiment in a synced directory failed when Castle found a writable object where it required write protection. The local temporary-directory run passed. Keep the working shelf on storage that preserves those protections, and distribute a settled snapshot.

The indexer can run in the host process. Capture a bounded batch and its source versions, release the write lock and do the expensive work. Before publishing, check each row's current identity, version, schema and indexing policy. A late result for version 4 must never overwrite version 5, clear version 5's pending work or resurrect a deleted row. A write to another row can proceed without invalidating the batch. Advance a shelf-wide cursor only through changes that have been settled or durably queued. Recovery should be safe after either a source commit with no worker wake-up or a completed index commit with no progress acknowledgement.

Render the selected fields as labeled text in schema order. Keep one chunk per nonempty row, splitting only an oversized row into numbered parts. Never combine adjacent rows. Publish or retire all parts of a row together in both keyword and vector indexes. Updating an excluded field advances the row version but can reuse a verified, identical search projection. Clearing the last searchable value retires all chunks. Never put unselected values into indexed text, snippets, embedding inputs or reranking payloads. A search selection controls disclosure to the index and providers. It cannot protect the shelf from a caller with access to the source data.

Extend `shelf.search` and `stack.search` with an opt-in row mode. Mix row and file candidates in the existing fusion and single rerank. A row hit carries the shelf ID, table ID, row ID, version, optional part number, snippet and scores. Resolve the exact version with `messages.get(hit.row_id, if_version=hit.version)`. A newer row must be reported as changed. Check currentness before sending candidates to a remote reranker and again when assembling the answer. Suppress stale or deleted text immediately, even while old index rows await physical cleanup. Preserve unrelated hits and report incomplete coverage. A result already sent to a provider cannot be recalled.

## How soon search catches up

For chat-like traffic, aim for **5–30 seconds** from commit to search visibility under a healthy, running worker and available providers. This is a proposed target. Wake on a commit, briefly coalesce repeated edits by row and cap the delay from the first pending change so a busy chat cannot starve other work. Keep bounded batches fair across tables. Coalescing indexing work must preserve each write's receipt and the latest pending change.

Let `shelf.reconcile(settings)` drain pending work explicitly when there is no resident worker. Reopening should rediscover unfinished work. Extend `index_status` with per-table pending count, oldest pending age, indexed-through sequence and last failure. Report paused service, throttling and uncertain provider outcomes. Honor backoff and require an explicit decision before retrying an uncertain external call.

`wait_indexed(receipt, timeout=...)` waits for that write alone. Return `indexed` for the requested searchable version, `retired` when its deletion or empty projection is reflected, `superseded` when a newer write won, `failed` with a reason, or `pending` on timeout. A timeout leaves the source write intact. Waiting cannot make progress on its own without a worker. Being indexed means eligible for retrieval, with no promise of a particular ranking.

## Portability and proof

Sealing should freeze an exact source revision, settle the projection and search work through it, verify the result, and checkpoint or rebuild SQLite into a self-contained read-only snapshot. Reject mutations on a sealed shelf. Excision must cover row versions, operation records, indexes, SQLite side files, retained data and caches. Offer table storage only when the supported lifecycle can account for those copies.

Test the [operator rulings](#operator-rulings) with three cases.

- **Edit retention.** Edit a row repeatedly. Keep a separate table copy at its original version. Verify that current values, independent copies and compact receipts survive reopening without archiving intermediate bodies. Replaying an early edit must leave the latest values untouched. A namespace snapshot records a table entry, with no saved row bodies.
- **Excision.** Add multiple attachments, share one with an independent copy, then remove the row. Check the managed stores for stale text and unowned attachment bytes. Confirm the copy and shared file survive until their own removal. Retry an excised insert and verify redaction without resurrection. Reuse of its operation ID for different inputs must fail.
- **Column withdrawal.** Index a unique phrase in one field. Pause cleanup and withdraw the field. Verify that the change succeeds with cleanup still pending. Check that the phrase is absent from shelf and stack results and from every new provider request, including a queued retry. Release a late embedding result and verify it cannot republish the old text. Reopen and finish cleanup. Check that the obsolete index entries are gone, progress shows completion and the source value is still readable.

The most useful next experiment is a small end-to-end table with two clients, a deliberately delayed embedder and a reference set of live rows. Race same-row edits, unrelated appends, deletion during embedding and a schema change that removes a searchable field. Crash between commit and indexing, replay an insert, reopen, then compare every eligible row and version with the reference set. Capture actual provider inputs for a sentinel in an excluded column. Check that deleting the first row leaves the other vectors untouched. Compare live, sealed and reopened results in a mixed stack. Measure commit-to-visibility percentiles, oldest outstanding work and provider inputs under steady writes, bursts and recovery before promising a latency bound.

## Sources

- [Shelf and stack design](BRIEF.md), [metadata authority](metadata-authority.md), [Castle change discovery and replay](castle-incremental-admission-requirement.md) and [provider throttling](provider-throttling.md).
- [Released consumer contract](../project/ADOPTION.md), [shelf operations](../project/biblios/shelf.py), [search evidence](../project/biblios/search.py) and [progress reporting](../project/biblios/progress.py).
- Local experiments and source inspection on 2026-12-17 and 2026-12-18. The experiments used the dependency versions named above. The [current lock](../project/uv.lock) records the actual development versions.
