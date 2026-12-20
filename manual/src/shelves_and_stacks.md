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

After an interruption, keep the entire shelf together and reopen under the same local ownership. Repeat the identical request and operation ID. A committed removal returns its original revision without the erased identities. A request saved before dispatch can resume on the unchanged shelf. If another writer advanced the revision or replaced the file or destination folder, the retry can fail with `operation-conflict`. Inspect the current entries before deciding whether to start a new operation.

Upgrade every client before the first change. Clients from 0.7.3 and earlier refuse the managed shelf format. Version 1.0.2 can still write to it. Do not downgrade in place. Backups and prior provider disclosures remain outside the shelf.

To retry a tag edit safely, pass an operation key on the first call and repeat the same arguments, including dates. For example, `shelf.set_tags("note.txt", ["reviewed"], operation_id=key)` returns the original file's current entry on replay. If the operation was retired, the call refuses. A new key or different arguments start a new edit.

One folder import, subtree copy or subtree removal has one namespace outcome. Separate operations have independent outcomes. A failed row write cannot roll back an earlier write, and reconciliation can finish some entries while others remain pending. A stack provides search across shelves only.

## Live tables

For messages, observations or other frequently edited records, give each table a path in the shelf. One table uses one entry. A sibling file, folder or table cannot reuse its name. Other folders may have their own table of that name. A rename or move preserves the table identity. A copy preserves the current row values under a new table identity. A namespace snapshot records the entry without archiving its cells.

```python
from biblios import Column

messages = shelf.create_table(
    "messages",
    columns=(
        Column("body"),
        Column("rank", "integer"),
    ),
    searchable=("body",),
)
added = messages.insert({
    "body": "Ferry at six",
    "rank": 1,
})
edited = messages.update(
    added.row_id,
    {"body": "Ferry at seven"},
    if_version=added.version,
)
current = messages.get(
    added.row_id,
    if_version=edited.version,
)
```

Read rows immediately. Only the selected text reaches the row index. Pass `include_rows=True` to a shelf or stack search in Python for mixed hits. Check the returned row version when reading a hit. The index can lag while earlier versions are already hidden. A wait for a specific receipt does no work on its own. See [Consumer Adoption](consumer_adoption.md#keep-row-search-current) for service and retry choices.

Attach an existing shelf file by entry ID and exact content address. Files follow their own conversion and search rules. Unsupported media stay downloadable. Removing a row, table or containing directory **also removes the files whose last links disappear**, even at other paths. A second file entry can preserve the same bytes independently. Applications handle previews.

### Read recent messages while writers append

Use `read_sql` on a shelf to read current rows before search catches up. Give each table a name for the query. Bind values separately. For example, to show the last 50 arrivals in the table above, newest first, use the insertion position.

```python
latest = shelf.read_sql(
    "SELECT __inserted, __version, body FROM m "
    "ORDER BY __inserted DESC LIMIT ?",
    (50,),
    tables={"m": messages},
)
for position, version, body in latest.rows:
    print(position, version, body)
```

Save the table ID and both end positions. To fetch older messages, add `WHERE __inserted < ?` before the descending order. For new arrivals, use `WHERE __inserted > ? ORDER BY __inserted`. Bind the saved position first, then the page size. A message can arrive late even if its author sent it yesterday. Refresh existing rows separately to see edits and removals.

Each query sees one committed snapshot. You can join, filter or summarize several tables opened through that same shelf. Every bound column is readable, even if you excluded it from search. A query cannot change data or read across a stack.

One table per conversation lets ordinary pages use the insertion key. Filtering a shared table by conversation or time can take more work. An oversized query fails without returning a partial answer. Narrow its position range or ask for a smaller page. Use the Python example from the repository root to see both directions, an edit, a late arrival and a time interval.

```sh
./bin/python project/examples/message_history.py --page-size 2
```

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

### Seal a shelf

Run `reconcile` first, stop the row worker and let active searches finish. Calling `seal` drains pending cleanup and requires a current index. It refuses an unbuilt store, a different embedding identity, an active reconciliation or an isolated mirror. For `mirror-states-unsettled`, repair or update the affected mirror before sealing.

Sealing takes a Castle namespace snapshot and checkpoints the Palace index. The sealed index needs no SQLite write-ahead log or shared-memory side files. The shelf refuses changes and reconciliation while sealed. Readers can open it at the same time.

The seal records the snapshot, revision and SHA-256 digests of the manifest, index, Biblios progress database, embedding settings and watermark. Managed shelves also cover the cleanup ledger. A shelf with live tables includes the namespace database because row edits can leave the namespace revision unchanged. Earlier seals keep their original digest sets.

### Move a sealed copy

Copy the whole closed directory. Use the same Python minor version on both machines. Castle checks the Unicode version used to compare names. CPython 3.12 and 3.13 use different versions and refuse each other’s namespaces. If you see `namespace-format-unsupported` after a move, try the original runtime first.

Call `verify_seal` on the copy and inspect the result before use. Verification checks the recorded digests, snapshot and revision. Protect the record against substitution. While sealed, a copy at a new path supports direct reads, file downloads, search and stacks.

### Recover an interrupted seal

Keep the entire directory together. Close the failed handle and make sure the old writer has stopped. Reopen the original directory with `open_shelf` under local write ownership. A pending seal prevents competing changes. If Castle committed the snapshot, Biblios finishes the same generation without taking another snapshot. Check `shelf.sealed` and `shelf.verify_seal().ok` before copying it. If the snapshot was rejected or never submitted, the shelf remains dynamic and you can try again.

If recovery refuses, keep the pending record and check the storage, permissions and original layout. Escalate conflicting evidence to the storage owner. Older releases can leave a sealed manifest without a seal record or pending request. Only that legacy case needs `unseal` to repair an interrupted seal.

### Return to editing

If `unseal` stops or loses its reply, first make sure the old writer cannot continue. Reopen the entire directory with `open_shelf` and local write access. If `shelf.sealed` is true, verify the original seal before trying again. If it is false, the change committed and Biblios has finished making the databases writable. Unsealing keeps the same generation and revision. Preserve all files and contact the storage owner if the recorded seal and the files disagree.

Use `unseal` at the original location to resume writes. Unsealing a relocated copy permits direct reads but can withhold search results. Changes to the index can fail with `index-root-moved` because Palace records the original absolute mirror path. Use the original layout for edits or prepare a separate index in the new location.

```admonish info title="No security of its own"
A shelf has no encryption, authentication, authorization, tenancy or audit. Anything that must be protected is protected by the application around the shelf.
```
