# Biblios

Portable knowledge bases called shelves, searched alone or federated in a stack. Version 0.7.3 runs every shelf through one indexing core that publishes each entry on its own, can return one result per source when the consumer asks, can serve a long-lived process's searches from Palace's exact in-memory vector cache when the consumer opts in (with the same answer and memory figures at every scope), reports a definite provider throttle as pending work rather than a failure, treats mirrors as the user's own files, checks every search hit against what was accepted for it, and makes excision remove the selected text from every Biblios-managed store. The Python library and thin 23-command CLI remain available. Biblios is experimental. Bug fixes preserve released interfaces, configuration and supported shelves. The generic consumer library lane adds explicit binding, retry, injected conversion, strict search and finite retained-content/excision coordination; see [ADOPTION.md](ADOPTION.md). The CLI does not expose excision; remove remains logical deletion and retains bytes in Castle. MCP is not included. A shelf has no security boundary of its own.

## Install

Use Python 3.12 or 3.13, Git and uv. macOS and Linux have been exercised; Windows is not qualified. From this directory in a source checkout or extracted source distribution:

```sh
uv sync --locked --managed-python
```

```sh
uv run --locked --managed-python python -c "import biblios; print(biblios.__version__)"
```

Expected checkout version: `0.7.3`. The package names published release tags for the substrate libraries; the lockfile records their exact resolved commits. A new installation needs GitHub and the package index. The wheel also records those exact Git requirements; installers need Git as well as access to those sources. No private account configuration or AI coding harness is required.

Download the wheel from the [0.7.3 release](https://github.com/wolfmcnally/biblios/releases/tag/v0.7.3), create a separate environment and install it:

```sh
uv venv --python 3.12 .venv
```

```sh
uv pip install --python .venv/bin/python biblios-0.7.3-py3-none-any.whl
```

These paths are for macOS/Linux. See RELEASE.md for update/uninstall and reporting guidance.

## Try it

The installed console script and module share one interface:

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

Run `reconcile` with the same explicit configuration before searching newly stored content. It uses the declared provider and reports progress to stderr; a remote provider may transmit content and incur charges. Every command accepts `--json`; download bytes become base64 in JSON, or exact bytes without it. `download --output FILE` saves a source. Move and copy take complete destination paths including the new name. A copy gets one first mirror, converted from its source, at the next reconcile; `grant PATH` gives a never-converted entry its first mirror explicitly. `reconcile --entry ENTRY_ID` brings named entries current after a mirror edit, and `reconcile --sweep` looks for edits it has not observed. Mirrors are yours to edit: reconcile re-indexes an edited mirror and never re-converts over it; replacing a file converts the new bytes and keeps the previous mirror under a retained name. `verify` reports any mirror it cannot index.

## Troubleshooting and safety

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
