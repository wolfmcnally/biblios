# Biblios

When a message changes, search should stop quoting the old wording. The other messages and their attachments should still be easy to find.

Biblios keeps files, live tables and a search index together in a directory called a **shelf**. Edit a row and read the correction immediately. Search hides the old text while it indexes the new version. Search several shelves together as a **stack**, or seal one for read-only use on another machine.

**Before upgrading, close the shelf and make an independent backup.** Moving from 2.0 or 2.1 to 2.2.0 requires no migration or reindex. When upgrading from 1.x, update all clients together. Do not downgrade in place or edit a manifest. The only supported rollback restores the whole closed pre-upgrade backup with the original software and Python minor version. This loses subsequent changes and can bring back deleted data.

Removal is permanent on every supported shelf. Deleting a row can erase an attached file in another folder when its last link disappears. Keep separate file entries for documents that must survive. Use the same Python minor version wherever you open the shelf.

## Try the workflow

After [setting up Biblios](getting_started.md), run this example from the repository root. It uses invented messages and a temporary shelf. It needs no model service.

```sh
./bin/python project/examples/live_tables.py
```

Look for the correction from six to seven. Search returns the correction and a saved copy of the original. The ticket survives deleting the corrected row. Removing the saved copy releases the last link to the ticket.

## Choose an interface

- Use the [Python library](shelves_and_stacks.md#live-tables) to create tables, attach files, change a row or search rows and documents together.
- Use [read-only SQL](shelves_and_stacks.md#read-recent-messages-while-writers-append) in Python to page through messages or summarize current rows before search catches up.
- Use the [command-line tool](command_line.md) to manage files, inspect indexing progress, finish cleanup and verify a sealed shelf. [Terminal search](command_line.md#search-files-and-rows) includes both files and indexed rows. Use `--files-only` to narrow it.
- See [Consumer Adoption](consumer_adoption.md) to supply your own storage or providers. Your application controls authorization and encryption. Biblios includes no MCP server.

Castle keeps the original files, current rows and their links. Drawbridge converts supported files to Markdown. Palace indexes that text and the row fields you select. You can download an unsupported file even when it has no searchable text.

Biblios is developed with the [Agentic Coding Starter](https://github.com/wolfmcnally/agentic-coding-starter) methodology: written briefs, binding policies, a phased plan, independent review and executable checks. That methodology is documented in its own manual; this one is about Biblios.
