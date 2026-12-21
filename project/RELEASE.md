# Biblios 2.2.0 release and upgrade guide

Biblios 2.2.0 lets bound shelves and stacks [group files and live rows](ADOPTION.md#ask-for-one-result-per-source) in one ranked answer. Combine `include_rows=True` with `distinct=DistinctSources(...)`. Each row contributes its highest-ranked eligible part. The file key only groups or rejects files after scoring. Choose authorized shelves and searchable columns before searching.

If your file pipeline embeds [literal content](ADOPTION.md#literal-row-inputs), pass `literal_representation=pipeline.representation` to `reconcile_rows` or `row_worker` to index selected row text in the same store. Every row part uses its body, including the last. The closing filename rule applies only to files. Keep the existing selector and omit the keyword for the ordinary Palace convention.

Python 3.12 and 3.13 are supported on macOS and Linux. Windows and other Python versions are unqualified. Keep original documents and try the update on a disposable copy first.

## Install and use

See README.md for a source-checkout installation, command help and an offline example. Git and uv are prerequisites. Biblios pins Castle 1.1.0 and Conric, Drawbridge and Palace 1.0.1. The lockfile records the exact resolved commits. A generic package with the same name on an index is not a substitute. The wheel records the same Git requirements, so installers need Git and access to GitHub as well as the Python package index.

The CLI keeps its 25 commands, including `cleanup-status` and `drain-cleanup`. To retry a tag change or a reconciliation after a lost reply, save the original request and supply `--operation-id` on the first call and every retry. The library also supports live tables, mixed search and explicit historical excision. MCP is not included. See [ADOPTION.md](ADOPTION.md).

## Update and uninstall

**Moving from 2.0 or 2.1 to 2.2.0 requires no shelf migration or reindex.** Install the package with its pinned Castle 1.1.0 dependency. Retain the same Python minor version. Existing Python calls, CLI defaults, storage, retry and permanent erasure rules stay the same. If you enable row indexing for the first time, allow pending rows to catch up. Providers can receive selected text and charge for this work. Compatible file vectors stay in place.

**Moving from 1.x to 2.x requires a coordinated upgrade.** Existing shelf data, Python entry points and CLI defaults carry forward. Older clients can write to upgraded shelves without observing the new recovery records or preserving edited mirrors correctly.

1. Stop every writer and reader, including background workers. Keep a complete, independent backup of the closed shelf with all mirrors, receipts, pending work and history. For separate roots preserve the entire binding together and retain the original requests. Keep your package versions, original paths and Python minor version.
2. Install the new package separately. Try it on a disposable copy first. Keep the same storage layout for writes. Check the [storage requirements](ADOPTION.md#storage-and-release-limits). No separate migration command is needed. A writable open can finish interrupted operations.
3. Run `biblios verify --shelf PATH --json`. Check original downloads and user edits independently. If a cached conversion cannot be associated with the current source, Biblios withholds it. Follow the [check and repair procedure](ADOPTION.md#check-earlier-conversions-before-resuming-writes). Reconciliation can contact providers and incur charges.
4. Install the same version for all clients before resuming edits. Opening a settled shelf does not rewrite the old retention records. When a replacement displaces a mirror during reconciliation, the new writer records whether it can prove that conversion produced the retained bytes. It preserves ambiguous copies. A subsequent permanent removal still erases the selected entry’s managed mirrors, including edits.

**Do not downgrade in place or edit a manifest.** The only supported rollback is to restore the entire closed pre-upgrade backup with the original software and Python minor version. Restoration loses all subsequent changes, including deletions. It can bring back excised content. Review the restored copy before making it available.

### Earlier changes

Biblios 2.1.0 added [read-only SQL](ADOPTION.md#query-committed-rows-with-sql) to directory and bound shelves. Filter, join and summarize committed rows while search is offline. Page by insertion position across new arrivals. One query sees a single snapshot on one shelf and returns a complete, bounded result. The application controls which tables a reader can access. Every source column in those tables is available to that reader. The [example](examples/message_history.py) uses only a temporary shelf.

**Moving from 1.0.1 to 1.0.2 requires no shelf migration or reindex.** Update the package and its dependencies together. Search defaults, configuration, the Python API and storage formats stay the same.

**Moving from 1.0.0 changes terminal search.** When `biblios search` or `python -m biblios search` prints to a terminal without `--json`, files and eligible rows share one ranking and limit. Selected, indexed row text can reach the configured reranker. Use `--files-only` to retain the former behavior, including for a script that runs in a terminal. With `--json`, a pipe or a redirected output file, use `--include-rows` to request both. Python callers still opt in with `include_rows=True`.

Keep the same Python minor version for a shelf on every machine. Castle records the Unicode version used to compare names. CPython 3.12 uses Unicode 15.0 and 3.13 uses 15.1. Switching between them can produce `namespace-format-unsupported` even with the same Biblios version. Reopen with the original runtime. A Unicode mismatch does not require a legacy migration.

Distribute a sealed copy for reading. After a move, keep it sealed to search its existing index. Unsealing at a different path can leave rows unavailable to search and cause writes to refuse with `index-root-moved`. Direct row reads remain available. Edit at the original location or prepare a new index in the new layout.

**Moving from 0.7.3 or an earlier supported shelf changes deletion and replacement irreversibly.** Back up the entire closed shelf, including edits and history you may want. Upgrade all clients together. Opening an older shelf alone never initiates a sweep of previous logical deletions. The first managed replacement, removal or table creation can advance the manifest to `biblios.shelf/2`. Clients from 0.7.3 and earlier refuse that format.

A successful removal erases the selected file or live subtree, its history, including edited and retained mirrors, and its search data. Only independent owners keep shared bytes. An edit stops serving its previous version immediately and queues cleanup. The old data can remain on disk until cleanup finishes. When you run `update` interactively, the terminal reports pending edits. A short command can exit before a batch starts. Use `drain-cleanup` for immediate disposal. Cleanup can rewrite the retained store and index. Reserve free space and exclusive local access. The guarantee excludes prior provider requests, external copies and physical media.

**A table owns its links.** A row deletion removes every attachment that has lost its last link. Deleting a table or its parent can remove linked files outside the selected directory. Keep independent entries for any files that must survive. Row edits keep compact receipts and the current values. To recognize retries and prevent identifier reuse, the store retains operation IDs and request digests, file and table ID reservations, and a hashed key for each erased row in a surviving table. These records cannot retrieve the erased body. An independent table copy retains its own values. Withdrawing a column hides it from new model inputs and search immediately. Its source values stay readable. Inspect and drain cleanup separately.

Stop the row worker, finish pending work and verify before sealing. Table shelves use `biblios.seal/3` to include the namespace database in the file digests. Earlier seals remain readable. Verify the sealed copy at the destination. These digests detect accidental changes. Protect the seal record itself and the directory against substitution.

Try a disposable local shelf first. Add two different files, copy one, update the original, close and reopen. Inspect `cleanup-status` and run `drain-cleanup`. Verify the new download and the independent copy. Remove the copy and verify the other file still opens. A refused or interrupted purge is incomplete. Preserve the whole directory including `cleanup.sqlite`, reopen with its local owner and inspect the outcome before replaying the same request. See [Permanent removal and cleanup](ADOPTION.md#permanent-removal-and-cleanup) for binding changes, explicit recovery and refusal codes.

If `historical-members-retained` or `snapshot-member-retained` blocks removal, the directory and CLI interfaces cannot approve erasing that history. Keep it and address individual live files, or review the [bound library procedure](ADOPTION.md#when-a-removal-would-erase-other-history) first.

For a source checkout, fetch the release you intend to use, inspect its changes and run uv sync --locked --managed-python from this directory. Never merge an older private development history into the initial public history; use a fresh clone for that transition. Do not overwrite shelves or configuration as part of updating the application. A shelf written by 0.2.x keeps its namespace in Castle's v1 format, which 0.3.0 refuses to open (`NamespaceFormatError`) until its owner migrates it once, with a backup, through Castle's `castle.namespace_migrate_v1.migrate_namespace_v1`; Biblios never migrates it. The first reconcile after that records every existing entry, carries over without re-embedding each one whose mirror and index rows match exactly, and leaves the rest pending until reconciled.

Updating to 0.7.3 selects Drawbridge v0.4.0. Ordinary shelf ingestion uses the same Biblios interface and keeps existing shelf data. Brokered PDF transcription requires an explicit per-call grant in Drawbridge.

Updating to 0.7.2 requires Palace v0.8.2 and changes no Biblios interface. Existing shelves keep their recorded embedding. New Bedrock settings that omit `model` now select the US profile `us.cohere.embed-v4:0` (accepted only from us-east-1, us-east-2, us-west-1 or us-west-2) instead of being refused; pin `model: cohere.embed-v4:0` to keep new shelves on the direct model and stackable with existing direct shelves.

Updating to 0.7.1 requires Palace v0.8.1 and changes no Biblios interface; a shelf embedding through Bedrock no longer has its account's data-retention mode checked before the first request, and no zero-data-retention claim is made.

Updating to 0.7.0 requires Palace v0.8.0 and adds `DistinctSources`, `SourceCandidate`, `DistinctReport`, the `distinct` keyword of bound search and the result field `distinct` (`None` unless requested); without it search behaves as in 0.6.1. See ADOPTION.md.

Updating to 0.6.1 requires Palace v0.7.1 and changes no Biblios interface; results with tied vector distances now come back in a deterministic order, and the oracle reason `tie` no longer appears in `vector_routes`.

Updating to 0.6.0 requires Palace v0.7.0 and adds `VectorAcceleration`, `BoundShelf.vector_status`, `enable_vector_feed`, `disable_vector_feed`, the `acceleration` keyword of bound search and the result field `vector_routes` (`None` unless acceleration was passed); without an acceleration object search behaves as in 0.5.0. Biblios's `__version__` now comes from the installed package metadata; 0.5.0 reported `0.4.0`. See ADOPTION.md for opting in and monitoring.

Updating to 0.5.0 also requires Palace v0.6.0 and adds `ConsumerError.retry_after`, `BringCurrentResult.throttled` and `BringCurrentResult.local`; a definite throttle, deadline, cancellation or pacer refusal is now reported `pending` rather than `uncertain`, other provider failures remain `uncertain`, and recorded results keep their earlier shape. See ADOPTION.md for handling `provider-throttled`.

Updating from 0.3.x to 0.4.0 or later changes the consumer library interface: a supplied renderer is now `renderer(result)` and returns `MirrorDocument(markdown)` with no name; `ConversionRequest` carries no display name; `DerivationPolicy.required_header_fields` is replaced by `provenance_header_fields`. `EntryMetadata` and `SetEntryMetadata` no longer carry `display_name`. Shelves written by 0.3.x are not supported (reading their entries fails) and must be rebuilt from their originals; there is no migration. Mirror headers are no longer validated; an entry isolated as `mirror-header-invalid` or `mirror-name-section-invalid` under 0.3.x is indexed again at its next reconcile.

For an installed wheel, install the new reviewed wheel into a new virtual environment and exercise it on a disposable copy of a shelf before switching callers. Remove the old virtual environment only when its owner no longer needs it. Uninstalling the package or deleting its environment does not remove shelves, source files, configuration or separately installed conversion tools and model services.

## Build and contribute

Build from this directory with uv build. The source distribution explicitly includes the package, tests, examples, metadata, lockfile and license/user instructions. The wheel includes the package, entry point, metadata and license notices; it excludes development history and configuration.

Report reproducible issues or propose changes at https://github.com/wolfmcnally/biblios/issues. Include the version, platform and a minimal synthetic example; omit private documents, configuration values and credentials. Development checks from a standalone source directory are the ruff and pytest commands in README.md. The complete repository additionally supplies its documented governance checks.

See LICENSE and NOTICE for ownership and third-party terms. No model weights or optional external converter are part of these artifacts.
