# Biblios 2.2.0 release notes

Biblios 2.2.0 lets applications [rank live rows alongside grouped files](project/ADOPTION.md#ask-for-one-result-per-source) on the same shelf. Upgrading from 2.0 or 2.1 requires no migration or reindex. **Close the shelf and save a separate complete backup before upgrading.** For an earlier version, follow the [coordinated upgrade and recovery instructions](project/RELEASE.md#update-and-uninstall).

## Intended artifacts

The v2.2.0 artifacts are `biblios-2.2.0-py3-none-any.whl`, `biblios-2.2.0.tar.gz` and `SHA256SUMS`. Both packages declare the same Git dependencies. Git and uv fetch public prerequisites. Use Python 3.12 or 3.13 on macOS or Linux. The managed checkout uses Python 3.12. Windows is unqualified. See [installation](project/README.md). The release includes no PyPI upload, hosted documentation, model weights, OCR executable, private configuration or user corpus.

## Changes in 2.2.0

- Combine `include_rows=True` and `distinct=DistinctSources(...)` on a bound shelf or stack. One ranking pass keeps the best eligible part of each row alongside the chosen file sources. The file key applies only to files and runs after scoring. Choose authorized shelves and searchable columns before searching.
- If your file pipeline embeds content as [literal bodies](project/ADOPTION.md#literal-row-inputs), supply `literal_representation=pipeline.representation` to `reconcile_rows` or `row_worker`. Biblios checks the declared representation and embeds every row part without a filename or path. Existing file vectors stay in place. Omit this option for the ordinary Palace convention.
- Direct reads and SQL see committed edits immediately. Search withholds the previous row while indexing catches up. Check table progress separately from file progress. Python search still defaults to files. CLI defaults, storage, retry and permanent removal behavior are unchanged.

## Changes in 2.1.0

- Call `Shelf.read_sql` or `BoundShelf.read_sql` with a parameter tuple and a dictionary of live tables opened through that client. The result contains ordered column names and rows from one committed snapshot. It can include fields outside search. The application controls access to those fields.
- Use the insertion position for [older and newer pages](project/examples/message_history.py), even when timestamps tie or a message arrives late. Refresh existing rows separately for edits and removals. Each call sees a fresh snapshot.
- The existing insertion key supports simple position pages. Other predicates can require a scan. Excessive work or output refuses the entire answer. A query can delay writes to the same shelf.
- The SQL interface requires Castle 1.1.0. It adds no persistent copy, grants or command-line commands. Writes, retry receipts, permanent erasure and asynchronous search keep their 2.0.0 behavior.

## Changes in 2.0.0

- Keep each request and its operation ID together. A lost reply can follow a successful commit. After a local owner stops, reopen the original writable directory and resolve the saved operation. Repeat the same arguments and key to resolve a committed change even when another entry now uses that path. Different arguments create a different directory request. The CLI now accepts `--operation-id` on `set-tags` and `reconcile`. The library adds an optional `operation_id` to `Shelf.set_tags` and `if_epoch` to the vector feed controls.
- Concurrent callers share one writable owner per shelf. Castle commits each namespace or row change with its receipt. Direct reads can see the new value before search catches up. A fresh row worker discovers changes from the committed table sequence even after a lost notification. Check each table’s progress separately. A reconciliation pass commits each entry independently.
- A successful permanent removal waits for managed disposal and verification. If the process stops after the removal commits, reopening can finish the work or refuse access to the affected shelf. A replacement withdraws the previous version immediately and queues disposal. Store replacement and index compaction can block other writes to the same shelf and require space for surviving data.
- The writer distinguishes generated text from edits when it retains displaced mirrors. Biblios preserves retained copies when earlier records leave their origin unclear. It also withholds saved conversions whose input it cannot verify. Review [prior conversions](project/ADOPTION.md#check-earlier-conversions-before-resuming-writes) before resuming writes.
- The major version marks a storage and recovery contract change. Older clients can still write to upgraded shelves. Do not downgrade in place or edit the manifest. The only supported rollback restores the entire closed pre-upgrade backup with the original software and Python minor version. A restore loses later writes and deletions and can bring back excised content.

## Changes in 1.0.2

Biblios 1.0.2 used the 1.0.1 releases of [Castle](https://github.com/wolfmcnally/castle/releases/tag/v1.0.1), Conric, Drawbridge and Palace. These patches cleaned up temporary test files and aligned the configuration dependency across the packages. The offline infrastructure check began removing its generated templates and traces on exit. The application code, terminal and programmatic search defaults, data formats and configuration stayed the same. Upgrading from 1.0.1 needed no migration or reindex.

## Changes in 1.0.1

- Run `biblios search` in a terminal to rank files and current indexed rows together on a shelf or stack. The configured reranker can receive selected row text. Use `--files-only` to exclude rows.
- JSON requested with `--json` and output sent to pipes or files still default to file hits. Use `--include-rows` for mixed results. Python search still defaults to `include_rows=False`.
- Version 1.0.1 kept the shelf format, indexing rules and dependency releases from 1.0.0. That update required no reindex or migration.

## Changes in 1.0.0

- Keep multiple [live tables](project/ADOPTION.md#live-tables) on a shelf. A table has a stable identity and follows sibling naming rules. Read current rows directly and use row versions to avoid overwriting another writer's changes. Copies preserve their current values. The shelf stores compact retry receipts.
- Link multiple ordinary files to one row. File conversion and indexing work independently of the row. Unsupported types remain downloadable. Removing a row, table or directory removes linked files even outside that directory once they lose their last link. Keep an independent file entry for anything you want to preserve.
- Select the text columns a provider may see. Search files alone by default or opt in to one ranking pass across rows and files. Check progress by table, wait on one receipt or run the optional local worker. A change hides stale text immediately. Removing a field from search keeps the source value.
- Erase removed data and unreferenced bytes before acknowledging a successful removal. Replacements queue cleanup in batches. Inspect it with `cleanup-status` and finish it with `drain-cleanup`. A prior logical deletion stays untouched on opening. The first managed change can make the shelf unreadable by older clients. Keep the entire directory together through recovery.
- Use one local owner for writes and distribute a verified, sealed copy. Do not sync an open shelf. Table seals also cover the source database. A paced provider can delay indexing. An uncertain request requires a decision before retrying it. A past provider disclosure cannot be recalled.

### Moving a shelf

Keep the same Python minor version for a shelf on every machine. Castle records the Unicode version used to compare names. CPython 3.12 uses Unicode 15.0 and 3.13 uses 15.1. Switching between them can produce `namespace-format-unsupported` even with the same Biblios version. Reopen with the original runtime. A Unicode mismatch does not require a legacy migration.

Distribute a sealed copy for reading. After a move, keep it sealed to search its existing index. Unsealing at a different path can leave rows unavailable to search and cause writes to refuse with `index-root-moved`. Direct row reads remain available. Edit at the original location or prepare a new index in the new layout.

## Dependency releases

| Dependency | Resolved commit | Role |
| --- | --- | --- |
| [Castle 1.1.0](https://github.com/wolfmcnally/castle/releases/tag/v1.1.0) | [f1b1090f89c54fc5e4c03fb78905bf193e292e8a](https://github.com/wolfmcnally/castle/commit/f1b1090f89c54fc5e4c03fb78905bf193e292e8a) | Namespace, current rows, [bounded SQL](docs/castle-queries-1.1.0/excerpt.md), links and excision |
| [Palace 1.0.1](https://github.com/wolfmcnally/palace/releases/tag/v1.0.1) | [9e21ee50df8afc7133bf13a22f105113c9fa7add](https://github.com/wolfmcnally/palace/commit/9e21ee50df8afc7133bf13a22f105113c9fa7add) | Text projections, index disposal and search |
| [Drawbridge 1.0.1](https://github.com/wolfmcnally/drawbridge/releases/tag/v1.0.1) | [3c47c075839101330b9aa6bd18a857f509794960](https://github.com/wolfmcnally/drawbridge/commit/3c47c075839101330b9aa6bd18a857f509794960) | Document conversion |
| [Conric 1.0.1](https://github.com/wolfmcnally/conric/releases/tag/v1.0.1) | [6ab4c203b58d7d6c5d12095c2a7fbbb8ec41efff](https://github.com/wolfmcnally/conric/commit/6ab4c203b58d7d6c5d12095c2a7fbbb8ec41efff) | Configuration |
| [Vellric 1.0.0](https://github.com/wolfmcnally/vellric/releases/tag/v1.0.0) | [d0f4655c42bcef575170d5e0bb4717335047a574](https://github.com/wolfmcnally/vellric/commit/d0f4655c42bcef575170d5e0bb4717335047a574) | Separate PDF converter used in qualification |

The package metadata and lock select the first four releases. Use the source lockfile to reproduce the checked third-party versions. Installing the wheel directly can select newer compatible versions. The optional PDF qualification environment installs Vellric separately and pins its dependency tree. The package never bundles Vellric or grants permission to send documents to external services.

## Changes in 0.7.3

Drawbridge v0.4.0 resolves to `28999d997d46043b699d14f9ceb2f9cf1f2cbc91`. Its PDF conversion API accepts a caller’s explicit grant for selected pages. Installing Biblios alone grants no model access. The other substrate pins keep their previous identities. [Upstream release](https://github.com/wolfmcnally/drawbridge/releases/tag/v0.4.0)

## Changes in 0.7.2

Dependencies: Palace v0.8.2 (from v0.8.1), tag peeled to caf55a93e7331034acb8ff95e8f4f8fbdc8ea6e2; its hosted CI passed on that commit, and its release wheel and source distribution match their published checksums. Palace 0.8.2's Bedrock selector accepts exactly the direct model `cohere.embed-v4:0` and the US geographic inference profile `us.cohere.embed-v4:0`; `model` is now optional and an omitted model selects the US profile, which Palace accepts only with region us-east-1, us-east-2, us-west-1 or us-west-2. Every other model or profile is refused. The selected model is part of the embedding identity, so direct and US-profile stores never share an identity or vectors. Only Palace's selector validation changed.

Biblios's code is unchanged: it hands the composed `palace` section to Palace, records the selector Palace resolves when a shelf is created, and afterwards reads only that record. A shelf created with an explicit `cohere.embed-v4:0` stays on the direct model whatever later settings say. New Bedrock settings that omit `model` create shelves on the US profile, which a direct shelf cannot share a stack with. Two proofs are added: one checks that the model choice survives a layered composition and that Palace's refusals pass through; the other checks that direct and US-profile shelves keep distinct identities and are never stacked, and that an existing direct shelf's selector is left unchanged. The getting-started chapter documents the model choice and how to move routes. No live Bedrock call was made for this release; the US-profile route is not established against AWS.

The repository's AWS qualification settings pin the direct model and are unchanged; that tooling's retention-check expectation is as described for 0.7.1.

Limits: as for 0.7.1. Only macOS ARM64 ran this release's checks and clean installation; Biblios has no hosted CI, and no Linux or Linux ARM64 qualification is claimed.

## Changes in 0.7.1

Dependencies: Palace v0.8.1 (from v0.8.0), tag peeled to 98c8e70e34b005093bf5d8ad9ab13057048829b6; its release wheel and source distribution match their published checksums. Palace 0.8.1's Bedrock embedding provider no longer calls `bedrock:GetAccountDataRetention` or refuses on the account's retention mode; it needs only `bedrock:InvokeModel`, and Palace makes no zero-data-retention claim. No other Palace package code changed. Biblios's code is unchanged, and no Biblios code or test depended on that check. Biblios makes no data-retention claim for any provider.

The repository's AWS qualification tooling, which is not part of the package, still expects the old behavior: the Bedrock lane and the runner's judge require a successful retention check in Palace's exported audit, and the qualification boundary still grants `bedrock:GetAccountDataRetention`. With Palace 0.8.1 that lane cannot pass until the tooling is updated; the hermetic, ingestion and portability lanes are unaffected. The earlier qualification results remain a record of the Palace release they ran on.

Limits: as for 0.7.0. Only macOS ARM64 ran this release's checks and clean installation; Biblios has no hosted CI, and no Linux or Linux ARM64 qualification is claimed.

## Changes in 0.7.0

A consumer can pass `distinct=DistinctSources(key)` to bound single-shelf or stack search to receive at most `limit` results, one per source. The key receives a served candidate (shelf, entry, accepted stage) and returns the source key or `None` to reject it; by default each entry is one source. Palace v0.8.0 walks its already ranked candidates after its snapshot closes and asks Biblios for each key: a candidate counts only after Biblios's own checks serve it and the key accepts it, so a stale or rejected top candidate never hides a valid sibling. The candidates, the single rerank call and the provider budget are those of an ordinary search; a short pool returns fewer results and `DistinctReport` says so. Every selected hit is re-read at assembly (deleted, replaced, renamed, re-indexed, or its mirror edited since selection) and a withheld hit is not refilled. The key runs behind the standard callback fence. Without the option nothing changes, except that the CLI's JSON search output, which prints the result's fields, gains a `"distinct": null` key, as it gained `vector_routes` in 0.6.0.

Dependencies: Palace v0.8.0 (from v0.7.1), tag peeled to 2f96c7d390fd1bf24098e884f70d68e4a57d78e8; its release wheel and source distribution match their published checksums.

Interface changes: `DistinctSources`, `SourceCandidate`, `DistinctReport`; the `distinct` keyword of `BoundShelf.search` and `BoundStack.search`; `SearchResult.distinct` and `StackResult.distinct`.

One independent plan review and one independent code review (Fable High) ran on this candidate, after a preparation with its own independent plan and code advice. The plan review's eleven findings were disposed before implementation; the code review found nothing critical, high or medium, and its three low findings were adopted with new proofs. Twenty-seven proofs are each red-witnessed. The corrections made after the code review were not independently re-reviewed.

Limits: the candidate pool is fixed at the ordinary search depth, so underfill is normal; only macOS ARM64 ran this release's checks; all proofs are synthetic and offline.

## Changes in 0.6.1

Dependencies: Palace v0.7.1 (from v0.7.0), tag peeled to 7d9f47c2d60d864b7b2c186e90c950045d073f1d; its release wheel and source distribution match their published checksums. Palace 0.7.1 orders equal vector distances by chunk id, nearest first, in both the released sqlite-vec search and the opt-in vector cache; a store without ties returns the same answer as before, and with ties the members and order are now deterministic. The cache now answers ties from memory, so the oracle reason `tie` no longer appears in `vector_routes`. Biblios's code is unchanged; the adoption guide's oracle reasons and two stale version lines are corrected.

Limits: as for 0.6.0. Only macOS ARM64 ran this release's checks and clean installation; Biblios has no hosted CI, and no Linux or Linux ARM64 qualification is claimed.

## Changes in 0.6.0

A long-lived consumer can opt shelves into Palace v0.7.0's exact in-memory vector cache. It builds one `VectorAcceleration` per process with a byte budget and an explicit choice, with no default, of whether operational unavailability refuses or falls back, and passes it to bound single-shelf or stack search. A shelf is served from memory only after `BoundShelf.enable_vector_feed()` opts its index into Palace's vector change feed through the shelf's one writer. Accelerated searches return the same hits, order, scores and per-hit evidence as the exhaustive search, and `vector_routes` reports per shelf whether its vector legs came from memory, from the exact SQL because parity could not be certified, or from a visible fallback. Only `feed-disabled`, `budget`, `queue-full` and `snapshot` can fall back; a diverged or malformed feed, any other failure inside the cache and an authorization refusal fail with their own codes under either setting. An optional consumer hook receives each searched shelf's admitted view; the cache serves only the shelves the current call admitted. Monitoring keeps three scopes apart: `vector_status()` reports the store's vector and chunk counts from the feed state (`None`, never zero, when unknown); `stats()` reports the cache's budget, owned bytes by category, headroom, counters and per-shelf resident rows from Palace's own accounting; `process_peak_rss_bytes` is the operating system's peak for the process. Without an acceleration object nothing changes and neither Palace's cache nor its feed module is loaded. Stack search now calls Palace's prepare and execute steps directly, which Palace documents as the same operation as its one-shot search.

`biblios.__version__` is read from the installed package metadata, so importing Biblios needs its installed distribution; 0.5.0 reported `0.4.0`.

Dependencies: Palace v0.7.0 (from v0.6.0), tag peeled to 472e76f0f3a96430a45b60ae0d4dec57fc6872ed; its release wheel and source distribution match their published checksums.

Interface changes: `VectorAcceleration`, `StoredVectors`, `VectorRoute`, `ResidentShelf`, `AccelerationStats`; `BoundShelf.vector_status`, `enable_vector_feed`, `disable_vector_feed`; the `acceleration` keyword of `BoundShelf.search` and `BoundStack.search`; `SearchResult.vector_routes` and `StackResult.vector_routes`; the codes `vector-cache-feed-disabled`, `vector-cache-budget`, `vector-cache-queue-full`, `vector-cache-snapshot`, `vector-cache-unauthorized`, `vector-cache-integrity`, `vector-feed-diverged`, `vector-feed-malformed`, `vector-feed-failed` and `index-unbuilt`.

One independent plan review and one independent code review (Fable High) ran. The plan review's ten findings were disposed before implementation; three owner questions were answered within the relayed scope, and the tag and publication remain the operator's. The code review found nothing critical or high; its four medium findings (classification at the edges of the integrity rule, warming an unbuilt shelf, the documented memory effect of eviction, and unproven malformed-feed and stack error paths) and its lower documentation and test-oracle findings were adopted, each correction verified by fresh tests and twenty red-witnessed proofs. The corrections made after the code review were not independently re-reviewed.

Limits: exact search only, one cache per process and no sharing between processes; an accelerated single-shelf search holds its index snapshot through the rerank, as stack search already did; a cold shelf's first load is not interrupted by the call's deadline or cancellation (warm it first); an excised vector stays in process memory until compaction or eviction, although it is never served; cache byte figures are the cache's estimate, not the process's footprint. All proofs are synthetic and offline. Only macOS ARM64 ran this release's checks and clean installation; Biblios has no hosted CI, and no Linux or Linux ARM64 qualification is claimed for 0.6.0. No latency, memory sizing or corpus-scale measurement qualifies it; making acceleration a service default is the consumer's decision after its own measurement.

## Changes in 0.5.0

A provider throttle is now a typed signal that never hides an uncertain attempt, and a document whose only failure was a definite throttle goes back to the caller as not done, nothing committed, try later. Palace v0.6.0 raises a typed provider failure that records, over every attempt, whether the provider may have performed the work; honours the provider's retry hint as a floor with jittered backoff, ending at once when the hint exceeds the permitted wait or the caller's deadline; paces every physical request through an injected request pacer; and bounds pacer waits, backoff and new attempts by a deadline and cancellation scope. See [provider throttling](briefs/provider-throttling.md).

Biblios classifies an entry's provider failures once, after every slice it submitted has returned: `pending` with effect `none` only when every failure left nothing performed and was a throttle, deadline, cancellation or pacer refusal, otherwise `uncertain`, with the code `provider-throttled` whenever the provider throttled. Once a call observes a throttle it admits no further entry and sends no further slice; submitted work drains, a fully answered entry still commits and the rest stays marked. Recorded results keep exactly their earlier shape: `BringCurrentResult.throttled` is computed from the recorded codes, and the call-local `BringCurrentResult.local` (retry hint, failed invocations, discarded answers and Palace's usage summary) is never recorded, so a replay never renews a retry hint. Search reports a definite query-embedding throttle as `provider-throttled` with a numeric `ConsumerError.retry_after`. Pooled provider calls run in a copy of the caller's context, and `bring_current` and search carry their deadline and cancellation into Palace.

Dependencies: Palace v0.6.0 (from v0.5.1).

Interface changes: `ConsumerError.retry_after`; `BringCurrentResult.throttled` and `BringCurrentResult.local` with the new `CallLocal`; the codes `provider-throttled` and, from Palace's own stops, `pacer-refused`; a definite throttle, deadline, cancellation or pacer refusal is now `pending` rather than `uncertain`; other provider failures remain `uncertain`. `provider_calls` counts embed invocations that returned, when each returns; before, a returned answer that failed the following control check, or was drained after its entry had failed, was not counted.

One independent code review (Astra) ran on the code candidate, with re-reviews. It found five defects, each reproduced and then fixed with a failing-first witness: an answer float32 cannot hold could leave an entry looking complete, so it was reported twice and handed to the caller's authority; an invalid answer drained after a throttle was not checked; answers of an entry refused before its stage was persisted were not counted as discarded; the guide misstated which search codes are reported; and a malformed answer could raise out of the whole call. The final re-review found no unresolved code findings; a last pass over the whole candidate found one overstated sentence in these release records, which was corrected. The documentation and test-governance records were otherwise not independently reviewed.

Limits: no live provider throttle run qualified this release; Palace's reference pacer counts requests and UTF-8 request bytes in one process and enforces no token quota; there is no guaranteed total call duration: Palace's per-operation transport timeouts do not bound a response that keeps arriving in pieces or SDK credential resolution, and Biblios drains every submitted call before returning.

## Included from 0.4.0

Version 0.4.0 was prepared but never tagged; its changes, described against 0.3.2, ship in 0.5.0.

Castle is the only authority for an entry's name, path and attributes; a mirror is content. Mirrors Biblios writes carry no filename or path: the default converter stages the source under a neutral name and title, and a supplied renderer receives no name. The index adds the current Castle filename after the mirror's bytes as its own final row, so a rename re-embeds only that row and never touches the mirror, closing the case where a rename left the old filename readable on disk. A mirror's front-matter header is never an authority: values under Castle-controlled keys are ignored, and other scalar fields that are not declared converter provenance are searchable as an attributed `Mirror metadata` row. Headers are no longer validated, so a malformed header never isolates an entry. No change was needed in Palace, Castle or Drawbridge. See [metadata authority](briefs/metadata-authority.md).

Dependencies: Palace v0.5.1 (from v0.5.0), which treats an unloadable front-matter header as malformed; PyYAML is declared directly.

Interface changes: `renderer(result) -> MirrorDocument(markdown)`; `ConversionRequest` without a display name; `DerivationPolicy.provenance_header_fields` in place of `required_header_fields`; the isolation classes `mirror-header-invalid` and `mirror-name-section-invalid` are gone. `EntryMetadata.display_name` and `SetEntryMetadata.display_name` are removed, so Castle's namespace name is the only name.

Earlier releases were developer previews with no shelves to carry: a shelf written by 0.3.x is not supported (reading its entries fails) and is rebuilt from its originals.

One independent code review (Fable) ran. Its findings were addressed before release with failing-first witnesses: Drawbridge's per-format header fields would have been indexed as attributed metadata; Castle-controlled keys matched only in lower case; Biblios recognised front matter differently from Palace; a filename beginning with `#` could never be indexed; date values and non-ASCII keys were dropped; and PyYAML is now a declared dependency. Stale documentation it found was corrected. The post-review changes were not re-reviewed. Two proofs under the owner's named witness exception changed content to the new behaviour without governance records, because the exception forbids modifying or retiring them; one still carries a name from the earlier limitation, explained in its docstring.

## Included from 0.3.2

A lost derived store can be rebuilt while the user's mirrors survive. Before, after the palace store was removed, every surviving mirror read as user-owned and no call could index it again without deleting or rewriting the user's file. `grant_first_ingestion` now takes an optional `expected_mirror_sha256`: the existing file is adopted as the entry's mirror only if its bytes hash to exactly that caller-vouched digest, and the next `bring_current` indexes those bytes without conversion or any write. A mismatched digest refuses `mirror-user-owned`, an absent file `mirror-missing`, and a mirror edited between the grant and indexing is isolated, never adopted. The grant stays bound to the entry's current content, the operation id and write-grade creation admission.

Adoption still runs the caller's write-grade `authorize_creation`, which sees the grant kind `adopt-existing` and may refuse it with the mirror untouched. Granting again with a new digest, after the user edits the file, replaces the vouched digest. Each adoption is consumed once its entry is accepted; a second grant for the same entry refuses `converted-before`. The rebuild proof checks that no mirror is renamed, retained or rewritten.

One independent code review ran on this correction. Its findings on re-vouching, the missing proofs of creation admission and grant consumption, and the strength of the no-write proof were addressed afterward with failing-first witnesses; two smaller findings, an unintended change to the ordinary grant fingerprint and an uncontained grant-time file read, were fixed without a dedicated witness. Those changes were not reviewed again. Two findings are documented rather than changed. An adopted mirror is treated wholly as user content, so the rebuilt index adds its own filename section and the renderer's original name section stays as body text; the rebuilt index is therefore not identical to the lost one. And excising an adopted entry's source keeps its mirror in place and reports it as kept, as for any user-edited mirror.

## Included from 0.3.1

Excision now leaves no selected entry id or content id (prefixed or bare sha256) in Biblios's own records. Recorded call results drop the excised entries; replaying such an operation returns `redacted=True`, and its operation id and request digest stay, so a changed request under that id is still refused. Curation and cancellation records that name the selection are removed, an unselected entry's record of a selected earlier source forgets that source, and kept retention records forget it too; the completed disposition marker keeps only the operation id, request digest, counts and the residue it reported. A final bounded byte scan of the palace and mirror roots is reported as `biblios.identifier-files` in the residue; it is expected to be zero, and a caller relying on the removal should check it. The release's proofs also scan the successor's Castle roots and find none.

A search is no longer refused `stale-view` because another entry was curated or indexed while the query embedded. Each returned hit is proven against its entry's current accepted record, so an entry renamed, replaced, deleted or newly indexed mid-query is judged exactly as a search issued after the change would judge it; only a change of the shelf's epoch, lineage, database generation or embedder and vector selectors refuses the answer. The adoption guide also drops two stale references (`pipeline.finish`, `pipeline.status`) and states that progress rows for conversion and per-entry outcomes carry no counts.

The persistent edit observer planned for this line is not part of 0.3.1; it remains in development.

## Included from 0.3.0


One indexing core now serves the library, CLI and bound entry points; the separate conversion and reconciliation modules are gone. Each entry is authorized, staged and promoted on its own, so a slow or failed document no longer holds back the others, a crash at any stage boundary never serves unauthenticated state or re-embeds, and replayed calls return their recorded result. Castle v0.4.0's touched-record admission keeps per-entry work flat as a shelf grows (counted at 20, 60 and 200 entries).

Mirrors belong to the user once created. Reconcile re-indexes an edited mirror without converting over it; replacing a file is a new ingestion that converts the new bytes and keeps the previous mirror under a retained name; a damaged mirror isolates only its entry. A copy receives one first mirror converted from its source, and the new `grant` command gives a never-converted entry its first mirror explicitly. `reconcile --entry` and `--sweep` bring edited mirrors current.

Search checks every hit through Palace v0.5.0's per-hit evidence: a hit whose stored body, input digest or vector differs from the entry's accepted record is withheld, and only that entry is affected. Delete stays logical: the entry leaves search at once, its index rows leave at the next reconcile and its bytes stay in Castle; delete is not reversible, and restoring from backup is the way back. Excise, meant for cleaning up information spills, now merges the full-text index's segments before vacuuming, so no excised word survives in any Biblios-managed index, journal or free page; it makes no claim about storage-layer copies, backups, sync, provider-side copies or operating-system temporary files.

Status, search and diagnosis read a shelf whose first reconcile is still creating its index store as a shelf with no store yet, instead of failing with a raw SQLite error. The packaged examples use the new result types.

A shelf written by 0.2.x is refused until its owner migrates its Castle namespace once, explicitly and with a backup; see [update guidance](project/RELEASE.md). Biblios never migrates it. Drawbridge v0.3.1 and Conric v0.1.0 are unchanged.

## Included from 0.2.2

Biblios required the published Palace v0.4.1, whose Bedrock embedding provider authenticates with a Bedrock API key from AWS_BEARER_TOKEN_BEDROCK when no SigV4 credentials resolve, keeps its mandatory account data-retention check before any embedding, and declares boto3 1.43.26 as its minimum. Real-key acceptance by the Bedrock service was not proved.

## Included from 0.2.1

Public reads and strict search now finish while a document embedding callback is held. Writer admission precedes namespace locking and the reader mutex is released during embedding; stale provider results still refuse publication, competing writers keep one admission order, and active work still protects the shelf lifetime. Conversion, rendering and input preparation remain synchronous. Waiting for writer admission observes cancellation and deadlines only after its existing bounded wait returns. A hard crash after mirror replacement but before index commit may require restoring the previous admitted mirror; no multi-store crash atomicity is claimed. Those 0.2.1 dependencies were the same published releases as 0.2.0.

## Included from 0.2.0

The library adds explicit consumer-controlled shelf binding and read-only use, revision-bound retry, injected conversion and rendering, same-shelf body-vector reuse with independent destination-name embeddings, strict search and publication observations, and coordinated finite retained-content/history/excision access. Destination rows remain independent after donor removal. Excision is an explicit library operation; the CLI still has 22 commands and logical removal retains source bytes. MCP remains held.

The optional Conric `biblios.max_file_bytes` setting is a positive integer and defaults to exactly 104857600 bytes (100 MiB). Consumer create, replace, import and copy use the configured limit when passed the composed settings. Aggregate import/copy admission is at least that per-file limit. Conversion body/mirror, chunk-count, checkpoint and vector-snapshot controls remain separate finite limits; source admission does not promise that every permitted upload fits every processing budget.

Explicit larger finite conversion envelopes and snapshot budgets are supported without changing their defaults, model dimensions, rendering or input identity. Durable checkpoint admission measures encoded UTF-8 JSON bytes against the existing 512 MiB ceiling. Retry preserves uncertain dispatch and committed-but-unaccepted distinctions; increasing a read-only resource budget does not silently change the original semantic request or redispatch conversion.

## Public baseline and provenance

The initial release established one canonical public history. This ordinary release continues that same history without replacement, parallel private development lineage or cleanup of required operational records. Completed development records remain historical evidence, not a claim that a later artifact was installed or that human usability was accepted.

The package source allowlist includes the library, tests, examples, metadata, lockfile, license and user instructions. The wheel contains the package, console entry point, metadata and license notices. Repository governance, private execution evidence and local configuration are excluded from both package artifacts. The generated GitHub repository source archives are separate from these curated package artifacts.

## Qualification and limits

Release qualification inspects the actual wheel/source archive, installs each into an isolated environment outside the checkout, verifies dependency sources and installed package origin, and exercises synthetic library/CLI behavior. The repository's changed-path selection and final bare full gate bind the final release source. Their exact results and artifact digests belong to the release receipt and GitHub release notes; historical development runs are preserved separately.

The 2.0.0 release comparison measured source commit latency, background work and permanent removal separately on synthetic shelves with local providers. Acknowledged writes depend on the [storage contract](project/ADOPTION.md#storage-and-release-limits). Process exits and simulated I/O failures cannot qualify a production mount, controller or power supply. Prior disclosures, caller-owned copies, device remnants and backups remain outside managed disposal. The configured per-file limit is tested with small synthetic fixtures. The release makes no claim about 100 MiB workloads, live model latency or peak memory.

The known pinned mdBook/admonish version warning remains separate from successful generated-link, asset, anchor, search and print checks. The 0.2.1 and 0.2.2 guide edits were version, responsiveness and dependency wording only; the 0.3.0 guide edits describe user-owned mirrors, the `grant` command and the new reconcile options, and no new manual browser inspection is claimed for them. Human CLI/library usability judgments remain open.

### Earlier qualification record

The following observations describe the 0.3.x qualification and its review limits at that time. See the release notes for the current test results. The 0.3.1 corrections each have a failing-first witness. Two independent code reviews ran. The first found that the redaction missed three record types; the second found that the generic fix hid part of the residue, missed grant and creation-intent records, read whole files into memory and could act on an unrelated row. The final keyed redesign, a bounded streaming detector and a schema-coverage proof address those findings and have their own witnesses, but they have not been independently reviewed again. One case remains untested: an interruption between the identifier scrub and the final marker write. Recovery repeats the scrub. The project suite passes on macOS; on the Linux lane five read-observation tests that search without a supplied reranker fail because Palace's default reranker model is not provisioned there and network egress is blocked. That limit of the lane predates this release; the tests and the search code they exercise are unchanged. The membership-proof representation and the changes made after the single independent code review this release cycle allowed (the Castle v0.4.0 and Palace v0.5.0 adoption, per-hit verification, spill-grade excision and two concurrency fixes) have had no independent code review; they are covered by the automated suite. And 39 membership proofs in the test suite were admitted without an observed failing run, under the owner's named exception; the repository's test-governance check lists them as unwitnessed until each is witnessed. Upgrading a 0.2.x shelf is proved on synthetic fixtures only; no real 0.2.x shelf was migrated during qualification.

Keep original documents. The [compatibility policy](policies/backward-compatibility.md) describes supported contracts and the specific 1.0.0 transition. Existing shelf data and configuration are not modified by installing or uninstalling the application. Biblios supplies no encryption, authentication or authorization; surrounding applications own those boundaries. No automatic legacy-shelf conversion or external provider call is implied by installation.

## Licensing and notices

Original work is Copyright © 2026 Wolf McNally under [MIT](LICENSE), also included in the standalone package. [Package notices](project/NOTICE) distinguish separately installed dependencies and optional tools. Vellric's separate AGPL terms are not replaced by Biblios's MIT declaration.

Repository-only third-party assets retain their notices: ECharts under Apache-2.0, included Font Awesome SVG icons under CC BY 4.0, mdBook reference/theme material under its included MPL-2.0 license, and admonish material under its included MIT license. The [reference catalog](docs/README.md) records provenance and limited quotation bases for other excerpts. These repository governance/documentation assets are excluded from the package artifacts.
