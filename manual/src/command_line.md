# Command-Line Tool

Use `biblios` to curate a shelf, catch up its index, search it and follow results back to their source. The commands call the same operations as the Python library. They do not reconcile automatically.

## Start a shelf

After [setting up the environment](getting_started.md), run the module through the repository's selected interpreter. From the standalone `project/` directory, `uv run --locked biblios` is the equivalent installed console command.

```sh
./bin/python -m biblios --help
```

Save the settings shown in [Get Started](getting_started.md#use-the-library) as `config/settings.yaml`. Initialization and reconciliation require an explicit configuration root and one or more configuration files; repeat `--config` to compose several, in order.

```sh
./bin/python -m biblios init --shelf my-shelf --config config/settings.yaml --config-root config --name notes
```

Choose a missing path or an empty directory. If creation stops, wait for the creator to exit. Check the destination with `status` before retrying. An existing shelf cannot be replaced by `init`. With no published manifest, `init` can retry an interrupted creation. If it reports a conflict or requires recovery, keep the entire directory for the storage owner. The source distribution's `ADOPTION.md` describes how to handle private staging files.

Store an existing file at a path inside the shelf:

```sh
./bin/python -m biblios add --shelf my-shelf notes.txt notes.txt --tag optics --json
```

Adding stores bytes immediately. Reconciliation performs conversion and indexing through the provider declared in the settings; the minimal example expects local Ollama. It reports progress records to stderr and its final result to stdout.

```sh
./bin/python -m biblios reconcile --shelf my-shelf --config config/settings.yaml --config-root config --json
```

```sh
./bin/python -m biblios search \
  --shelf my-shelf 'fresnel lens'
```

## Search files and rows

In a terminal, `biblios search` ranks files and searchable live table rows together. Only current, indexed text from selected columns can appear in a row hit or go to the configured reranker. A recent edit can hide the old wording before its replacement appears. Search reports index lag and never starts indexing.

Use `--files-only` to exclude rows from the search and reranking.

```sh
./bin/python -m biblios search \
  --files-only --shelf my-shelf \
  'fresnel lens'
```

With `--json` or when standard output goes to a pipe or file, search keeps the 1.0.0 file-only default. Use `--include-rows` for mixed results in scripts or pagers. Choose at most one of the two filters. Repeat `--shelf` to search a stack with one shared ranking and one overall limit.

```sh
./bin/python -m biblios search \
  --include-rows --json \
  --shelf my-shelf --shelf papers \
  --limit 10 'fresnel lens'
```

A row hit identifies its shelf, table, row and version. Use the [Python library](shelves_and_stacks.md#live-tables) to read that version. For a file hit, replace `ENTRY_ID` with its `entry_id` to read a mirror page or recover the original bytes.

```sh
./bin/python -m biblios read --shelf my-shelf ENTRY_ID --page 1
```

```sh
./bin/python -m biblios download --shelf my-shelf ENTRY_ID --output recovered.txt
```

## Recover a missing search result

On a writable shelf, run an ordinary `reconcile` after new writes. If a document stored with versions 0.7.0 through 0.7.3 is still missing even though `status` reports a current index, an earlier partial pass or concurrent write may have left a gap. Run `reconcile` with `--entry ENTRY_ID` if you know the affected entry. For an unknown set, use a sweep. Both use your configured providers and may incur charges.

```sh
./bin/python -m biblios reconcile --shelf my-shelf --config config/settings.yaml --config-root config --sweep --json
```

Inspect each outcome and repeat the search. A sweep also discovers direct edits to mirrors throughout the shelf. A file that could not be converted stays stored and remains unavailable to search.

## Curate and inspect

Every command requires `--shelf DIRECTORY`. Namespace paths refer to entries inside that shelf; source files and output destinations refer to the filesystem. Quote paths containing spaces. For move and copy, the destination is the full new path, including its name, and its parent directory must exist.

| Command arguments | Operation |
|---|---|
| `init --name NAME --config FILE --config-root ROOT` | Create a shelf; optional `--description TEXT`. |
| `add PATH FILE` | Store exact bytes; optional repeated `--tag TAG`, repeated `--date NAME=VALUE`, `--media-type TYPE`, `--allow-duplicate`. |
| `mkdir PATH` | Create a directory. |
| `update PATH FILE` | Replace bytes under the same entry ID and queue cleanup of the old version. |
| `rename PATH NAME` | Change an entry's name. |
| `move PATH DESTINATION` | Move to a full destination path. |
| `copy PATH DESTINATION` | Copy to a full destination path under new entry ids. |
| `remove PATH` | Permanently erase the file or live subtree, its mirrors and index data, and last-owned source bytes. |
| `cleanup-status` | Show pending edits, retained contents, the last failure and whether recovery is required. |
| `drain-cleanup` | Finish pending cleanup on a writable local shelf. |
| `ls [PATH]` | List a directory, defaulting to the root. |
| `stat PATH` | Read a live entry. |
| `tags PATH` | Read its tags. |
| `set-tags PATH [--tag TAG] [--date NAME=VALUE \| --clear-dates] [--operation-id ID]` | Replace tags. Omit date options to preserve dates, repeat `--date` to replace them, or use `--clear-dates` to remove all dates. |
| `reconcile --config FILE --config-root ROOT [--operation-id UUID]` | Bring mirrors and index current with progress. Repeat `--entry ENTRY_ID` for specific files or use `--sweep` to find unobserved mirror edits. |
| `grant PATH` | Give a never-converted entry its first mirror at the next reconcile. |
| `status` | Report index lag, revisions and maintained counts. |
| `search QUERY [--limit N] [--no-rerank]` | Search one shelf or a stack. Use `--files-only` or `--include-rows` to set the scope explicitly. |
| `resolve ENTRY_ID` | Find an entry's current path. |
| `read ENTRY_ID [--page N]` | Read its mirror or a page. |
| `download ENTRY_ID [--output FILE]` | Recover exact source bytes. |
| `verify` | Check the shelf, including its seal when present. |
| `seal` | Make a current, indexed shelf read-only and portable. |
| `verify-seal` | Check the recorded sealed digests. |
| `unseal` | Return to dynamic mode or repair an incomplete legacy seal. |

`add`, `mkdir`, `update`, `rename`, `move`, `copy`, `remove`, `set-tags` and `grant` accept `--operation-id ID`. Save the ID and repeat the exact command to recover a lost reply. A keyed `set-tags` retry returns the original file's current entry after a move or later edit. It refuses a retired request or a conflict. Without the key, each call edits the file currently at the path.

For `reconcile`, save a fresh UUID before starting a file pass. Supply it with `--operation-id` and repeat the same command after a lost reply. An existing receipt replays without setting up a provider or starting row work. A replay with `yielded` can include only part of the requested work. Check any `uncertain` result with the provider before starting a new pass with a new UUID. A fresh pass can repeat embedding charges. Omitting the option starts a fresh pass.

For `grant`, use one nonempty ID per approval. A reply of `true` means the command granted permission. A reply of `false` means it added no permission. This includes a retry after indexing has used the grant. A different file at the same path cannot use the saved ID. On `operation-conflict`, inspect the file before deciding whether to grant it permission with a new ID.

Before retrying an approval made by an older writer, confirm the original file and content independently. The older writer may have discarded the evidence needed to detect a reused path. Keep the entire shelf and upgrade all writers together.

If a local writer stops, keep the entire directory. Confirm that the original owner has stopped and released its locks. Opening the original writable shelf can complete pending work, even for a listing. Check the original outcome and repeat the exact command with its saved key. If `namespace-storage-recovery-required` persists, preserve all files and contact the storage owner.

After an interrupted `seal`, stop the original writer and run `verify-seal` on the original directory with local write access. See [Recover an interrupted seal](shelves_and_stacks.md#recover-an-interrupted-seal) before publishing or resuming edits.

## Tables in a shelf

`ls` and `stat` identify a table as a single entry. `status` reports progress per live table alongside the file counters. Ordinary reconciliation also indexes selected row text and can incur provider charges. Use the Python library to create and edit rows or attach files.

Removing a table or its parent permanently removes its rows and the files whose last links disappear. This can affect files in other directories. Keep separate entries for any documents you want to retain.

## Output and errors

Every command accepts `--json`. JSON preserves the complete library result with its field names: dataclasses become objects, tuples become arrays, and downloaded bytes become one base64 string. Without that flag, structured results are indented JSON, `read` writes mirror text, and `download` writes raw bytes to stdout or `--output FILE`. `--json` and `--output` cannot be combined.

Success returns exit status 0. A library or filesystem refusal, or a failed verification report, returns 1. Invalid arguments return 2. Diagnostics and reconciliation progress go to stderr; result data goes to stdout. Each operation closes every shelf handle it opens, including after an error.

## Removal and replacement

**Back up what you need before removing or replacing an entry, including on shelves created by older versions.** Removal includes edited and retained mirrors. It leaves independent copies intact. A replacement stops serving its previous contents at once. Erasure can outlive the command because cleanup batches changes while the writer is open. Interactive `update` reports queued edits on the terminal. With `--json` or redirected diagnostics, check the count separately.

```sh
./bin/python -m biblios cleanup-status --shelf my-shelf --json
```

Inspect `pending` and `last_failure`. A positive count can include row changes the worker still needs to check, even if no bytes need disposal. To finish queued disposal before closing a short-lived writer, allow enough space to copy the retained store and compact the index, then run this command with exclusive local access.

```sh
./bin/python -m biblios drain-cleanup --shelf my-shelf --json
```

A zero `pending` count with no failure or recovery flag means no queued work remains. `retained` counts old contents still held, for example by snapshots. After interruption keep the whole directory together. Reopening with the local owner verifies the transition before use. Preserve the original request and operation ID on refusal. See [storage and recovery](consumer_adoption.md#coordinate-history-and-cutover).

Sealed shelves refuse mutation and reconciliation. Bring the index current before sealing and unseal before further curation. If `historical-members-retained` or `snapshot-member-retained` blocks removal, preserve the history and remove individual live files. A wider selection requires the bound library. Follow “When a removal would erase other history” in the distribution's `ADOPTION.md` before authorizing it.
