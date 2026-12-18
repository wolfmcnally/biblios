"""Try a live row, an attachment and an independent copy in a temporary shelf.

Run ./bin/python project/examples/live_tables.py from the checkout root.
Use invented text only. The temporary directory is removed on exit.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from biblios import Attachment, Column, RowHit, init_shelf, load_settings
from biblios.testing import HashEmbedder, OverlapReranker


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--message", default="The ferry leaves at six.")
    parser.add_argument("--correction", default="The ferry leaves at seven.")
    parser.add_argument("--query", default="ferry")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = root / "settings.yaml"
        config.write_text(
            "palace:\n  embedding:\n    provider: ollama\ndrawbridge: {}\nvellric: {}\n"
        )
        settings = load_settings([config], root)
        embedder = HashEmbedder()
        with init_shelf(root / "shelf", settings, name="Harbour") as shelf:
            shelf.add("route.txt", b"The ferry stops at Pier 4.")
            file = shelf.resolve(shelf.add("ticket.txt", b"Board at the east gate.").entry_id)
            messages = shelf.create_table(
                "messages",
                columns=(Column("speaker"), Column("body"), Column("priority", "integer")),
                searchable=("speaker", "body"),
            )
            added = messages.insert(
                {"speaker": "Pat", "body": args.message, "priority": 1},
                attachments=(Attachment(file.entry_id, file.cas_id),),
            )
            print("Original", messages.get(added.row_id).values)
            # The copy keeps its own values and shares the attached file.
            shelf.copy("messages", "saved")
            shelf.reconcile(settings, embedder=embedder)
            edited = messages.update(
                added.row_id, {"body": args.correction}, if_version=added.version
            )
            print("Current", messages.get(added.row_id, if_version=edited.version).values)
            print("Before indexing", shelf.wait_indexed(edited).outcome)
            shelf.reconcile(settings, embedder=embedder)
            print("After indexing", shelf.wait_indexed(edited).outcome)
            result = shelf.search(
                args.query,
                include_rows=True,
                limit=10,
                embedder=embedder,
                reranker=OverlapReranker(),
            )
            print("Mixed results with offline providers")
            for hit in result.hits:
                label = f"row v{hit.version}" if isinstance(hit, RowHit) else "file"
                text = " ".join(hit.chunk.splitlines())
                print(f"  {label}  {hit.path}  {text}")
            messages.delete(added.row_id, if_version=edited.version)
            # Any write to this table would invalidate a saved continuation.
            print("Rows left in messages", len(messages.select().rows))
            print("Saved copy", shelf.table("saved").get(added.row_id).values)
            print("Shared ticket", shelf.download(file.entry_id).decode())
            shelf.remove("saved")
            print("Files after the last link was removed", [f.path for f in shelf.files()])
            print("Pending cleanup", shelf.drain_cleanup().pending)


if __name__ == "__main__":
    main()
