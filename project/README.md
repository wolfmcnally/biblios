# Biblios

When a message changes, search should stop quoting the old wording. The other messages and their attachments should still be easy to find.

Biblios keeps files, live tables and a search index together in a directory called a **shelf**. Edit a row and read the correction immediately. Search hides the old text while it indexes the new version. Search several shelves together as a **stack**, or seal one for read-only use on another machine. Terminal search includes files and indexed rows. Use the Python library to edit rows. See the [adoption guide](ADOPTION.md) for the API and recovery procedures. Applications protect their own files and control access. MCP is not included.

**Back up the entire closed shelf before upgrading.** Moving from 2.0 or 2.1 to 2.2.0 requires no migration or reindex. When upgrading from 1.x, update all clients together. Rollback requires restoring the backup and can bring back deleted content. See the [upgrade guide](RELEASE.md#update-and-uninstall).

**Removal is permanent on every supported shelf.** It erases the selected entry and its history, including edited mirrors and index records. It deletes stored bytes once no independent owner needs them. Replacing a file hides the old version immediately and queues erasure in batches.

## Install

Keep the same Python minor version for a shelf on every machine. Castle records the Unicode version used to compare names. CPython 3.12 uses Unicode 15.0 and 3.13 uses 15.1. Switching between them can produce `namespace-format-unsupported` even with the same Biblios version. Reopen with the original runtime. A Unicode mismatch does not require a legacy migration.

Use Python 3.12 or 3.13, Git and uv. macOS and Linux have been exercised; Windows is not qualified. From this directory in a source checkout or extracted source distribution:

```sh
uv sync --locked --managed-python
```

```sh
uv run --locked --managed-python python -c "import biblios; print(biblios.__version__)"
```

The 2.2.0 source package and wheel require Castle 1.1.0 and Conric, Drawbridge and Palace 1.0.1. The source lockfile records the exact commits and the third-party versions. Use the locked source installation above to reproduce that set. A wheel installation resolves compatible third-party versions at install time. Installation needs access to GitHub and the Python package index. No private account configuration or AI coding harness is required.

For a wheel installation, obtain `biblios-2.2.0-py3-none-any.whl` and `SHA256SUMS` from the same [release](https://github.com/wolfmcnally/biblios/releases). Put both files in a new directory. Compare the following result with the wheel’s line in `SHA256SUMS`. Install only if they match.

```sh
shasum -a 256 biblios-2.2.0-py3-none-any.whl
```

```sh
uv venv --python 3.12 .venv
```

```sh
uv pip install --python .venv/bin/python biblios-2.2.0-py3-none-any.whl
```

After installing the wheel, use the executable in that environment.

```sh
.venv/bin/biblios --help
```

The examples below use the source package on macOS or Linux. See RELEASE.md for update, uninstall and reporting guidance.

## Try it

The installed console script and module share one interface. From the project directory, try either of these commands.

```sh
uv run --locked --managed-python biblios --help
```

```sh
uv run --locked --managed-python python -m biblios --help
```

For a hermetic shelf walkthrough from this source directory, choose a new disposable directory and a Markdown or text file:

```sh
uv run --locked --managed-python python examples/shelf_demo.py /tmp/biblios-demo notes.md
```

Expected: the source is stored, converted and indexed, a search resolves to its live entry, renaming preserves identity, and verification reports `ok=True`. The example uses deterministic test embeddings and a test reranker with no retrieval quality; it calls no model service. Plain-text/Markdown need no OCR engine. Other formats may require separately installed converters and are reported unconverted when unavailable.

For real retrieval, explicitly configure the provider you intend to use. The settings file is a Conric composition with `palace`, `drawbridge` and `vellric` sections, forwarded unchanged. The optional `biblios.max_file_bytes` positive integer setting defaults to 104857600 bytes (100 MiB). Pass composed settings to consumer curation calls with `bound.curate(request, settings=settings)` to apply an override across create, replace, import and copy. Calls omitting settings use the default; conversion and indexing budgets remain separate. For example, this declares Ollama; it does not install or start it:

```yaml
palace:
  embedding:
    provider: ollama
drawbridge: {}
vellric: {}
```

With that file at `config/settings.yaml`, initialize a new shelf and add a source:

```sh
uv run --locked --managed-python biblios init --shelf my-shelf --config config/settings.yaml --config-root config --name notes
```

```sh
uv run --locked --managed-python biblios add --shelf my-shelf notes.txt notes.txt --json
```

Run `reconcile` with the same explicit configuration before searching newly stored content. It uses the declared provider and reports progress to stderr; a remote provider may transmit content and incur charges. Every command accepts `--json`; download bytes become base64 in JSON, or exact bytes without it. `download --output FILE` saves a source. Move and copy take complete destination paths including the new name. A copy gets one first mirror, converted from its source, at the next reconcile; `grant PATH` gives a never-converted entry its first mirror explicitly. `reconcile --entry ENTRY_ID` brings named entries current after a mirror edit, and `reconcile --sweep` looks for edits it has not observed. Mirrors are yours to edit: reconcile re-indexes an edited mirror and never re-converts over it; replacing a file converts the new bytes and allows cleanup to erase earlier generated mirrors. Save separately edited content independently before removal. `verify` reports any mirror it cannot index.

## Live tables

Search an indexed shelf from a terminal to see files and live table rows together.

```sh
uv run --locked --managed-python biblios search --shelf my-shelf ferry
```

Use `--files-only` to exclude rows. With `--json` or output sent to a pipe or file, search returns files by default. Add `--include-rows` to include indexed rows in that output. Repeat `--shelf` to combine several shelves under the same limit.

Use `shelf.create_table` to add named tables alongside files. Applications can read an updated row immediately, then run `shelf.reconcile(settings)` or use the optional row worker to index selected text. Request `include_rows=True` in Python for mixed row and document hits. Each row has its own version. Removing a row also removes its last-linked files, including those stored elsewhere on the shelf. Keep an independent copy if you need a separate lifetime. See [Live tables](ADOPTION.md#live-tables) for the API, retry rules and provider limits.

From the source distribution's project directory, run the offline example with temporary data.

```sh
uv run --locked --managed-python python examples/live_tables.py
```

Use [read-only SQL](ADOPTION.md#query-committed-rows-with-sql) for exact filters, joins, counts and ordered pages on one shelf. The message history example runs without a search worker. It shows how to retain a position when an earlier message changes and a delayed message arrives.

```sh
uv run --locked --managed-python python examples/message_history.py --page-size 2
```

## Troubleshooting and safety

**Finish pending erasure.** An interactive `update` reports queued edits on the terminal. A short command can finish before the background worker runs. Check `shelf.cleanup_status()` or run `biblios cleanup-status --shelf DIRECTORY`. On a writable local shelf use `shelf.drain_cleanup()` or `biblios drain-cleanup --shelf DIRECTORY` to finish pending work. Inspect any failure. Neither command indexes the replacement or needs a model. JSON responses keep their usual fields.

**Removal refused because other history would be affected.** On `historical-members-retained` or `snapshot-member-retained`, leave that history in place and remove individual live files, or use the [bound library procedure](ADOPTION.md#when-a-removal-would-erase-other-history) to review the complete selection. The CLI cannot authorize a wider purge.

**A stored document is missing from search.** In versions 0.7.0 through 0.7.3, a write during indexing or a request to index only selected entries could leave another entry out of search even when status reported the shelf current. The fix keeps pending changes discoverable without changing the shelf format. An omission already recorded by the old code can still need repair. On a writable shelf, run `reconcile --entry ENTRY_ID` for a known missing entry or `reconcile --sweep` to check the whole shelf, using your usual shelf and configuration options. Inspect the per-entry outcomes and search again. A sweep can discover other changes and incur provider charges.

A failed install should identify the unavailable Git revision, index package or unsupported interpreter. Use the supported Python range and checked-in lock; do not substitute similarly named index packages. An unavailable embedder is a configuration error, not permission to start a service or switch models. An unconverted file remains stored but is not searchable. Index lag is explicit; seal is refused until the index is current.

Keep original documents. Avoid synced folders that change Castle's read-only file modes, and verify sealed copies at their destination. Updating or uninstalling the application does not delete shelves, configuration or external tools. See LICENSE, NOTICE and RELEASE.md for ownership, separate dependency terms and experimental limits.

## Development checks

From this source directory:

```sh
uv run --locked --managed-python ruff check biblios tests
```

```sh
uv run --locked --managed-python ruff format --check biblios tests
```

```sh
uv run --locked --managed-python python -m pytest -q
```
