# Shelves and Stacks

## The shelf

A shelf is one directory with three strictly ordered layers. Each layer is derived from the one before it and can be rebuilt from it.

```text
<shelf>/
  shelf.json     manifest: schema, shelf id, name, description, generation, mode
  castle/        exact bytes of every file, content addressed; the journal is the truth
  namespace/     the shelf's file tree; each entry has a stable id, a path, bytes and metadata
  namespace.lock Castle's domain lock for the namespace
  mirror/        one Markdown mirror per file entry, owned by the user once created
  palace/        the search index, derived
```

The source bytes and namespace are authoritative. Each file has a stable entry ID that survives replacement, rename and move. Biblios resolves its current path when answering a search or listing. The filename has its own search chunk, so a rename can update that chunk while reusing the unchanged document body.

Files a converter cannot handle are marked unconverted and stay out of search. For converted files the index uses mirror text, eligible mirror metadata and the current filename.

## Curation

The user curates the shelf. Biblios makes no admission decisions. Files are created, replaced, renamed, moved, copied and removed through the namespace, and each operation is atomic; a retry carrying the same operation id and the same request returns the original result. Adding bytes the shelf already holds is reported as a duplicate, and the user decides whether a second entry is wanted. Removing a file retires it from the tree at once; its chunks leave the index at the next reconcile, with no embedding call, and its mirror moves to a retained name rather than being deleted; until then a search refuses its hits; the bytes stay. Mirrors belong to the user: Biblios re-indexes an edited mirror and never converts over it, and replacing a file converts the new bytes while keeping the previous mirror. A separate, explicit excision retires bytes for good.

## The index lags

Curation commits the source bytes and listing first. You can read them immediately. Call `shelf.reconcile(settings)` to discover changes, convert new material and update the index. Biblios starts with smaller files and publishes each entry independently. A copy made through Biblios gets its own first mirror on reconciliation. A rename changes the indexed filename. A direct mirror edit belongs to you. Name the entry with `entry_ids=[entry_id]` or use `sweep=True` to find unobserved edits across the shelf.

Pass `progress` to see each entry's conversion, chunk counts during indexing and outcome. Use `should_yield` to stop admitting entries and let work already started finish. The next ordinary pass can pick up unfinished entries. If you ask for only A while B is pending, or add B while A is being embedded, B remains discoverable. Replacing a pending source can produce a `stale-view` outcome. The next pass reads the newer source.

Use `shelf.index_status().lagging` to decide whether the index is behind. Compare `revision` with `searchable_revision` to see how far change discovery has advanced. The two can match while a yielded entry is still queued. The status also reports whether the index is built and the maintained searchable, unconverted and isolated counts. It avoids scanning the shelf, so `files` and `pending` are unknown (`None`) and `entries` is empty. Use the progress callback or inspect the per-entry outcomes returned by `reconcile` for details.

`search` never waits for the index. It answers from what the index holds, and the result says `indexing` when the shelf is behind; a shelf whose store is not built yet answers no hits rather than an error. A hit is answered only for an entry that is live, whose conversion is current, and whose mirror the index holds at that very digest, so a replacement whose new chunks are not yet committed never answers with the old ones. The library ships no thread or scheduler: the application drives `reconcile` from its own worker, as the stack demo does.

## Identity

Palace is the only record of a shelf's embedding identity: provider, model, dimension, convention and reranker. Biblios sets Palace's selector before the first build and runs Palace's own check of its built stamp against that selector after every build and before every seal. The manifest carries no copy. A build never silently falls back to a different embedder.

## Stacks

A stack is a set of shelves searched together, declared with `open_stack` over shelves the application has opened; it is held, never stored. Construction refuses an empty declaration, a shelf named twice, a shelf with no declared embedder selector, and shelves of different embedding identities, naming every member's identity and the odd ones out; it admits a shelf whose index lags or is not yet built. The search hands Palace exactly the built member stores and one query embedder for the stack's identity; Palace retrieves each store in its own space, fuses the ranks and reranks the union once. Every hit says which shelf it came from, which entry, its current path and its page or heading, and the result names every member whose index is still catching up, so coverage is never silently overstated; a chunk naming an entry that is not live and current in its shelf is refused and reported by shelf and entry. `resolve`, `read` and `download` take a shelf id and an entry id and reach the member shelf.

## Static and dynamic

A shelf's index is either a sealed static artifact opened read-only, or a live object that accepts updates. The same shelf can move between the two. A sealed shelf is a directory and travels as one.

`seal` makes a shelf static. It refuses, before writing anything, a shelf whose index is not current: a read-only artifact can never catch up, so a seal over a lagging index would ship a search that is permanently incomplete; run `reconcile` first. It also refuses a shelf whose store has never been built, whose embedder stamp disagrees with the declared selector, or that holds an isolated mirror (`mirror-states-unsettled`): repair or update that mirror first. A seal takes a Castle snapshot of the namespace, puts the Palace store on SQLite's rollback journal so no `-wal` or `-shm` file exists or will be created by a reader, marks the manifest sealed with the next generation, and publishes `seal.json`: the snapshot record, the sealed revision and the SHA-256 digests of the manifest, `chunks.sqlite`, the embedder selector and the index watermark. The whole transition is one critical section under the shelf's handle lock and its step lock, so no curation call can slip into it, a seal attempted while a reconcile step is running is refused, and a step admitted just before the seal reads the sealed mode under that lock and refuses before it writes anything. Once the manifest is published the open shelf is sealed too, even if publishing the record then fails.

A sealed shelf opens read-only through Castle's read-only namespace handle, and Biblios refuses every curation call, every retry and `reconcile` before Castle does; `open_shelf` reads the mode again once it holds Castle's lock, so an opener racing a seal or an unseal never returns a handle of the wrong kind. A corrupted index or a malformed record is reported in the verification report, never raised through it. `search`, `read`, `download`, `index_status`, `verify` and stacks work unchanged. Copy the directory anywhere: the copy opens the same way, `verify_seal` proves its recorded digests, its snapshot and its sealed revision, and it answers searches from `chunks.sqlite` with paths resolved from the namespace and bytes served from Castle. `unseal` returns a shelf to dynamic and restores the write-ahead log; a copy unsealed at a new location is rebuilt by its first `reconcile`, because Palace keys files by the absolute mirror root they were indexed under. A seal that fails before the manifest is published leaves a dynamic shelf; one that fails after it leaves a sealed manifest without a record, which `open_shelf` refuses and `unseal` repairs.

```admonish info title="No security of its own"
A shelf has no encryption, authentication, authorization, tenancy or audit. Anything that must be protected is protected by the application around the shelf.
```
