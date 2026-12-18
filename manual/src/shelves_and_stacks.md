# Shelves and Stacks

## The shelf

A shelf is one directory. Preserve the entire directory, including user-edited mirrors and any recovery files.

```text
<shelf>/
  shelf.json     manifest: schema, shelf id, name, description, generation, mode
  castle/        initial content store
  castle-…/      successor stores after cleanup
  cleanup.sqlite active store name, pending cleanup and compact receipts when enabled
  namespace/     file tree, named tables, current row values, links and compact receipts
  namespace.lock Castle's domain lock for the namespace
  mirror/        one Markdown mirror per file entry, owned by the user once created
  palace/        the search index, derived
```

The source bytes and namespace are authoritative. Each file has a stable entry ID that survives replacement, rename and move. Biblios resolves its current path when answering a search or listing. The filename has its own search chunk, so a rename can update that chunk while reusing the unchanged document body.

Files a converter cannot handle are marked unconverted and stay out of search. For converted files the index uses mirror text, eligible mirror metadata and the current filename.

## Curation

The user chooses what belongs on a shelf. Use `snapshot_id` to follow a snapshot across cleanup. Its storage address can change when the store changes. A copy receives its own entry ID and can keep shared source bytes alive. Adding duplicate content reports the existing occurrence unless the caller permits a second entry. Editing a mirror changes what the index should serve. Reconcile that entry to publish the edit.

**Removing a file or a live directory tree permanently erases its selected history, mirrors and index data, even on shelves from earlier versions.** Save separate copies of any work you want to keep. Affected snapshots lose removed entries. If removal would expand to include previously deleted children or moved snapshot members, it refuses. Existing logical deletions do not turn into automatic purge requests.

Replacing a source prevents new reads, searches and model attempts from using its old version. A writable local owner batches disposal, including obsolete generated mirrors. Independent edits and bytes still held by other entries or snapshots survive. Check `shelf.cleanup_status()` and call `shelf.drain_cleanup()` when disposal must finish now. An active reader or writer can delay cleanup. The old bytes can persist until a batch finishes. New indexing is separate.

Replay the identical request and operation ID after an interruption. A retired request returns its original revision without the erased identities. Reopen under the same local ownership for recovery. Upgrade every client before the first change. Older clients refuse the managed shelf format. Backups and prior provider disclosures remain outside the shelf.

## Live tables

For messages, observations or other frequently edited records, give each table a path in the shelf. One table uses one entry. A sibling file, folder or table cannot reuse its name. Other folders may have their own table of that name. A rename or move preserves the table identity. A copy preserves the current row values under a new table identity. A namespace snapshot records the entry without archiving its cells.

```python
from biblios import Column

messages = shelf.create_table(
    "messages",
    columns=(Column("body"), Column("priority", "integer")),
    searchable=("body",),
)
added = messages.insert({"body": "Ferry at six", "priority": 1})
edited = messages.update(added.row_id, {"body": "Ferry at seven"}, if_version=1)
current = messages.get(added.row_id, if_version=edited.version)
```

Read rows immediately. Only the selected text reaches the row index. Pass `include_rows=True` to a shelf or stack search in Python for mixed hits. Check the returned row version when reading a hit. The index can lag while earlier versions are already hidden. A wait for a specific receipt does no work on its own. See [Consumer Adoption](consumer_adoption.md#keep-row-search-current) for service and retry choices.

Attach an existing shelf file by entry ID and exact content address. Files follow their own conversion and search rules. Unsupported media stay downloadable. Removing a row, table or containing directory **also removes the files whose last links disappear**, even at other paths. A second file entry can preserve the same bytes independently. Applications handle previews.

## The index lags

Curation commits the source bytes and listing first. You can read them immediately. Call `shelf.reconcile(settings)` to discover changes, convert new material and update the index. Biblios starts with smaller files and publishes each entry independently. A copy made through Biblios gets its own first mirror on reconciliation. A rename changes the indexed filename. A direct mirror edit belongs to you. Name the entry with `entry_ids=[entry_id]` or use `sweep=True` to find unobserved edits across the shelf.

Pass `progress` to see each entry's conversion, chunk counts during indexing and outcome. Use `should_yield` to stop admitting entries and let work already started finish. The next ordinary pass can pick up unfinished entries. If you ask for only A while B is pending, or add B while A is being embedded, B remains discoverable. Replacing a pending source can produce a `stale-view` outcome. The next pass reads the newer source.

Use `shelf.index_status().lagging` to decide whether the index is behind. Compare `revision` with `searchable_revision` to see how far change discovery has advanced. The two can match while a yielded entry is still queued. The status also reports whether the index is built and the maintained searchable, unconverted and isolated counts. Ordinary status leaves the file totals `files` and `pending` unknown (`None`) and `entries` empty. When tables are present it also follows their change feeds. Each reports its own sequence and pending work. Use the progress callback or inspect the per-entry outcomes returned by `reconcile` for details.

`search` never waits for the index. It answers from what the index holds, and the result says `indexing` when the shelf is behind; a shelf whose store is not built yet answers no hits rather than an error. A hit is answered only for an entry that is live, whose conversion is current, and whose mirror the index holds at that very digest, so a replacement whose new chunks are not yet committed never answers with the old ones. The application drives file reconciliation, as the stack demo does. The cleanup worker handles disposal separately.

## Identity

Palace is the only record of a shelf's embedding identity: provider, model, dimension, convention and reranker. Biblios sets Palace's selector before the first build and runs Palace's own check of its built stamp against that selector after every build and before every seal. The manifest carries no copy. A build never silently falls back to a different embedder.

## Stacks

A stack is a set of shelves searched together, declared with `open_stack` over shelves the application has opened; it is held, never stored. Construction refuses an empty declaration, a shelf named twice, a shelf with no declared embedder selector, and shelves of different embedding identities, naming every member's identity and the odd ones out; it admits a shelf whose index lags or is not yet built. The search hands Palace exactly the built member stores and one query embedder for the stack's identity; Palace retrieves each store in its own space, fuses the ranks and reranks the union once. Every hit says which shelf it came from, which entry, its current path and its page or heading, and the result names every member whose index is still catching up, so coverage is never silently overstated; a chunk naming an entry that is not live and current in its shelf is refused and reported by shelf and entry. `resolve`, `read` and `download` take a shelf id and an entry id and reach the member shelf.

## Static and dynamic

A shelf's index is either a sealed static artifact opened read-only, or a live object that accepts updates. The same shelf can move between the two. A sealed shelf is a directory and travels as one.

`seal` makes a shelf static. It drains pending cleanup and requires a current index. Run `reconcile` first. It also refuses a shelf whose store has never been built, whose embedder stamp disagrees with the declared selector, or that holds an isolated mirror (`mirror-states-unsettled`): repair or update that mirror first. A seal takes a Castle snapshot of the namespace, puts the Palace store on SQLite's rollback journal so no `-wal` or `-shm` file exists or will be created by a reader, marks the manifest sealed with the next generation, and publishes `seal.json`: the snapshot record, the sealed revision and the SHA-256 digests of the manifest, `chunks.sqlite`, the embedder selector and the index watermark. A managed shelf also covers its cleanup ledger. Older seals keep their original digest set. The whole transition is one critical section under the shelf's handle lock and its step lock, so no curation call can slip into it, a seal attempted while a reconcile step is running is refused, and a step admitted just before the seal reads the sealed mode under that lock and refuses before it writes anything. Once the manifest is published the open shelf is sealed too, even if publishing the record then fails.

A sealed shelf opens read-only through Castle's read-only namespace handle, and Biblios refuses every curation call, every retry and `reconcile` before Castle does; `open_shelf` reads the mode again once it holds Castle's lock, so an opener racing a seal or an unseal never returns a handle of the wrong kind. A corrupted index or a malformed record is reported in the verification report, never raised through it. `search`, `read`, `download`, `index_status`, `verify` and stacks work unchanged. Copy the directory anywhere: the copy opens the same way, `verify_seal` proves its recorded digests, its snapshot and its sealed revision, and it answers searches from `chunks.sqlite` with paths resolved from the namespace and bytes served from Castle. `unseal` returns a shelf to dynamic and restores the write-ahead log; a copy moved to another location still serves reads. Extending or compacting its existing index can refuse with `index-root-moved` because Palace keys files by the original absolute mirror root. Perform updates with the original layout or build a separate index for the new location. A seal that fails before the manifest is published leaves a dynamic shelf; one that fails after it leaves a sealed manifest without a record, which `open_shelf` refuses and `unseal` repairs.

```admonish info title="No security of its own"
A shelf has no encryption, authentication, authorization, tenancy or audit. Anything that must be protected is protected by the application around the shelf.
```
