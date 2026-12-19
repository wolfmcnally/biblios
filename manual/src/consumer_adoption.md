# Consumer Adoption

The Biblios library can operate a shelf inside storage and provider lifetimes owned by another application. This lane adds no CLI or MCP command and no security boundary. Applications retain authorization, encryption, audit and publication decisions.

## Choose the binding and lifetime

Declare a `ShelfBinding` with the shelf's absolute domain, separate namespace, active Castle, mirror, Palace and scratch roots, plus exact shelf/namespace/storage identities. Bind one admitted existing Castle handle with `bind_shelf`, or open one existing handle through your supplied session with `open_bound_shelf`. Choose borrowed or owned handle lifetime explicitly. Biblios neither initializes a missing shelf nor silently recovers one during opening.

Keep mounts and ancestor directories stable until close. For read-only access to a dynamic shelf, finish derivation, call the writer's `checkpoint()` and close all handles. No seal is required. Both the chunk index and the accepted derived database must match that checkpoint, with no outstanding journal files. If preparation stopped partway, resolve the storage error or close competing readers and retry the writer's checkpoint. A reader cannot finish the preparation. Only the local SQLite vector backend is admitted in this interface.

## Keep the original request

Use typed `CurationRequest` actions with a caller UUIDv4 and expected revision. The coordinator serializes mutations and refuses new stale work before content staging. An exact retry returns its original result or a redacted receipt after excision. Changing the request under the same ID causes a conflict. Imports reserve a complete creation-only tree, including empty directories. They do not create a general mixed-operation transaction system.

Source payload bounds and Castle's canonical metadata-request bound are separate. Use `bound.curate(request, settings=settings)` with [composed configuration](getting_started.md) to apply `biblios.max_file_bytes` to create, replace, import and copy. The per-source-file default is 100 MiB (104857600 bytes), including calls that omit settings; an override must be a positive integer byte count. Supply the intended settings on each call. Import/copy aggregate payload is limited to the larger of 64 MiB and the configured per-file allowance. The remaining envelope is 100 files, 100 folders and 255 UTF-8 bytes per name, subject to namespace capacity and validity. Inspect actual durable status after uncertainty; do not replace an unknown operation with a new ID.

## Supply and fence providers

Converters receive the source bytes, media type and a scratch directory. The filename stays in the shelf’s namespace. Renderers and model providers are supplied explicitly; the library does not start services or choose a replacement provider. Completed durable callbacks replay without repeated effects. A dispatched callback with no durable result is uncertain and needs consumer-controlled reconciliation before retry.

Strict search returns no degraded answer after provider/storage failure. A stack includes only its supplied members and uses one Palace union rerank. Namespace, content and mirror identities are checked through completion. Cancellation and monotonic deadlines reject late results cooperatively; they do not kill arbitrary synchronous Python. Close refuses while provider work remains active, and caller-owned providers stay caller-owned.

## Keep row search current

Use a directory shelf or an owned writable local binding. Keep one owner and let concurrent callers share it. Save each row request with its own UUID for an exact retry. Use the row version for edits and deletions and reopen the table handle after changing the selection of searchable fields. On an expired continuation start over. A write to any row in that table can invalidate an outstanding page. Continuous writes can prevent a full scan.

Use the directory shelf's ordinary reconciliation or supply an embedder to `reconcile_rows` on either client. For a busy shelf, run the optional coalescing service while accepting writes. It shares the approved local index, calls the supplied embedder and waits for active work on context exit.

```python
with bound.row_worker(
    embedder=embedder,
):
    state = bound.wait_indexed(
        receipt, timeout=30
    )
    progress = bound.status().tables
```

A wait can time out with a pending result. Inspect each table's oldest pending age, last failure and backoff. During discovery, `pending_exact=False` means the count is an upper bound and the age is unknown. A temporary rejection can leave work pending while the worker observes the provider's retry delay. Permit an uncertain retry only after reviewing the cost. Run a sweep to check existing coverage after damage. Stop the worker before sealing. The source distribution's `ADOPTION.md` includes the complete example, provider rules and recovery procedure.

## Reuse compatible bodies independently

The caller supplies `ConsumerPipeline` with conversion, rendering, an exact embedding-input view, an explicit policy and a document embedder. Declare the matching Palace representation for an empty index before starting; old breadcrumb vectors are never relabeled. `literal_inputs` is an optional explicit view of each exact chunk body, including its heading. Converted-body reuse across filenames requires the caller's explicit `reuse_converted_body=True` policy.

Capture one completed donor view and nominate it for a destination. Same-shelf identity, live source, policy, ordered actual input digests and the committed donor view must agree. Missing or incompatible donors use ordinary work; stale or corrupt admission evidence refuses. The filename vector can also be reused when its complete embedding input matches. Destination rows remain independent after donor deletion.

Keep the original request and operation ID. A retry after a lost reply returns the recorded outcome even if another edit has since taken effect. Use a fresh read or search for current content. During publication, search withholds the affected entry and reads can report `commit-in-flight` or `commit-during-read`. Other entries remain available. Reconcile uncertain provider work before retrying it.

Each file commits independently. An interrupted pass can replay accepted entries and report `uncertain` for a possible provider call without a saved reply. Check `yielded`, `pending_stages` and the provider's records. A fresh pass can repeat embedding charges. To authorize another attempt at conversion or rendering, use a new operation ID with `retry_uncertain=True`. On `stage-cleanup-required`, retry the original request to finish cleanup. If you authenticate stages, record the acceptance and resume with your authority. Upgrade writers together after resolving outstanding work.

A writer can call `mark_dirty` to queue changed files. Its status reflects newly queued work. A read-only client sees the last readable checkpoint and never opens the temporary queue. Inspecting stage and entry status still requires writer access and preserves that checkpoint.

The writer's separate `checkpoint` prepares dynamic read-only access. Source distributions include a runnable `examples/consumer_binding.py` example with deterministic local providers.

## Handle provider throttling

Palace raises a typed provider failure that records whether the provider may have performed the work. Biblios reports an entry whose only failures were definite throttles, deadlines, cancellations or pacer refusals as `pending` with nothing committed, and anything that may have been processed as `uncertain`; the code is `provider-throttled` whenever the provider throttled. Once a call observes a throttle it sends no further work, finishes what it already sent and leaves the rest marked for the next call. Requeue a `pending`/`provider-throttled` entry after `result.local.retry_after` under a new operation id, without counting it against your failure retries; replaying the same operation id returns the recorded result, whose `throttled` flag is kept but whose call-local `local` is not. Share one Palace request pacer among every embedder you create, with queries first. The pacer counts requests and request bytes in one process; it is not a token quota. The source distribution's `ADOPTION.md` states the full contract and its limits.

## Opt in to exact vector acceleration

A long-lived process may build one `VectorAcceleration(budget_bytes=..., on_unavailable="refuse" | "fallback")` and pass it as `acceleration=` to bound single-shelf or stack search. For a shelf whose index has opted in with `bound.enable_vector_feed()`, the vector leg is served from Palace's exact in-memory cache with the same answer as the exhaustive search; the result's `vector_routes` says per shelf whether legs came from memory, from the exact SQL (`oracle`), or from a visible fallback, and is `None` when no acceleration was passed. Only operational unavailability (`feed-disabled`, `budget`, `queue-full`, `snapshot`) can fall back; integrity and authorization failures always fail. Monitor stored vectors with `bound.vector_status()` (store scope, `None` when unknown), the cache's budget, owned bytes, headroom and counters with `acceleration.stats()` (the cache's own estimate), and the process's peak resident memory with `stats().process_peak_rss_bytes` (operating system). Nothing is accelerated by default. The source distribution's `ADOPTION.md` states the full contract and its limits.

To reset or disable an enabled feed, record its current `bound.vector_status().epoch`. Supply that non-null value as `if_epoch=` on `enable_vector_feed(new_lineage=True)` or `disable_vector_feed()`. A stale condition refuses without touching the replacement. An unconditional reset starts another lineage each time. After an interruption, reopen with writer access and check status. A reader cannot undo an interrupted transaction.

## Ask for one result per source

Pass `distinct=DistinctSources()` to bound single-shelf or stack search to get at most `limit` results with one result per source (by default one per entry). Supply `DistinctSources(key)` to name your own source identity and accepted-version rule: the key receives a served candidate and returns a string key, or `None` to reject it. Selection walks Palace's already ranked candidates with the same single rerank call and provider budget, so a short pool returns fewer results and says so in `distinct`; a stale or rejected top candidate never hides a valid sibling, and every selected hit is re-read at assembly and withheld, not replaced, if it changed. The source distribution's `ADOPTION.md` states the full contract.

## Declare finite resource envelopes

Conversion output can be much larger than its source. Body and mirror defaults remain 4 MiB and 8 MiB; a `DerivationPolicy` may explicitly declare larger positive bounds up to 512 MiB each. The complete checkpoint must independently fit within 512 MiB of encoded UTF-8 JSON, including escaped text and vectors. Reads check this boundary before parsing; an oversized write preserves the previous checkpoint and reports recovery required. Each file stage admits up to 16,384 chunks. This limit applies to indexing one file, independently of live table size.

`ConsumerPipeline(max_snapshot_bytes=128 * 1024 * 1024)` is an example of an explicit larger snapshot allowance; the default remains 64 MiB. This separate resource budget applies consistently to donor, destination, replay, publication and final readback. It does not change semantic policy identity. Changing body, mirror or chunk declarations under an original operation ID still changes that request.

Snapshot database bytes and checkpoint JSON bytes are different limits. Dense vectors can make JSON the binding ceiling, and encoding a checkpoint holds its serialized text alongside the document. Neither allowance bounds process memory. Publication checks staged database size before COMMIT, after embedding; no pre-embedding estimate or reversal of external effects is promised.

Keep the original operation after refusal. A successfully rolled-back publication can leave a rendered mirror and a `vectors-ready` checkpoint with no committed destination rows; an adequate snapshot allowance can finish that same operation without repeating completed provider work. Generic recovery diagnostics also cover integrity and I/O failures, so do not infer a safe retry from exception prose. Failed post-commit readback is committed but unaccepted, and unresolved external dispatch still requires reconciliation.

## Coordinate history and cutover

**A successful `DeleteEntry` or `remove` permanently erases selected history, edited mirrors, conversions, search data and unshared bytes.** This applies to older supported shelves as well. Deleting a snapshot drops that owner. Ordinary removal never grants access to purge unrelated history. Preserve wanted copies, upgrade all clients together and keep the full directory under one owner. Version 1.0.2 can still modify an upgraded shelf. Restore a complete closed pre-upgrade backup for rollback. This loses later changes and can bring back excised content.

Replacing a file immediately stops its previous version from serving. Cleanup batches the disposal of unneeded versions and index data. Close can leave work pending. Check `cleanup_status()` and use `drain_cleanup()` to finish while holding an owned writable local binding. An independent reference can keep the bytes alive. Refresh `bound.binding` and your current revision after disposal. Reader or writer contention can defer cleanup. Reopen the local shelf with `open_shelf` after an interruption and retry the exact request. A redacted replay reports the original revision without disclosing the removed contents.

Finite history references still cover pre-upgrade data and independent owners. For historical selections, review `preview_excision` including the affected operations, entries, content and snapshots. Metadata-only redaction leaves surviving files downloadable.

Creating the first table or replacing a file can enable managed cleanup. A rejected request leaves the shelf format and cleanup queue unchanged. If the writer stops, keep the entire shelf intact. Confirm that the former writer and any inherited locks are gone. Reopen with the same version under the original writable ownership and check the outcome before retrying. A read-only binding cannot finish this work.

An explicit historical cutover invalidates the old facade, disposes of selected library-derived disclosures and returns an explicit successor binding. It does not resume application service. Interrupted cleanup blocks admission until recovery with the original roots and operation completes. Library observations describe local commits; they are not authenticated external publication receipts.

See the source distribution's `ADOPTION.md` for the full API, effect, retry, checkpoint and filesystem contract. The [Command-Line Tool](command_line.md) exposes permanent removal and cleanup. The surrounding application must qualify its own security, storage and publication behavior.
