"""Page through one conversation in a temporary shelf. No search worker is needed.

Run python examples/message_history.py --page-size 2 with Biblios installed.
"""

from __future__ import annotations

import argparse
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from biblios import Column, QueryResult, init_shelf, load_settings


def show(title: str, result: QueryResult) -> None:
    print(title)
    for position, version, sent_ms, body in result.rows:
        sent = datetime.fromtimestamp(sent_ms / 1000, UTC)
        print(f"  #{position} v{version}  {sent:%H:%M:%S} UTC  {body}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--page-size", type=int, choices=(1, 2, 3), default=2)
    size = parser.parse_args().page_size
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = root / "settings.yaml"
        config.write_text(
            "palace:\n  embedding:\n    provider: ollama\ndrawbridge: {}\nvellric: {}\n"
        )
        settings = load_settings([config], root)
        with init_shelf(root / "shelf", settings, name="Harbour") as shelf:
            messages = shelf.create_table(
                "pier", columns=(Column("sent_ms", "integer"), Column("body"))
            )
            # Milliseconds after the Unix epoch. Two senders share a timestamp,
            # and an earlier message arrives late.
            start = 1_704_067_200_000
            first = messages.insert({"sent_ms": start + 1000, "body": "Meet at pier 1."})
            for seconds, body in (
                (10, "Which side?"),
                (10, "East gate."),
                (5, "I have the tickets."),
                (20, "On my way."),
                (30, "I see the ferry."),
            ):
                messages.insert({"sent_ms": start + 1000 * seconds, "body": body})

            # Keep the table ID and positions across calls. Each call sees a fresh snapshot.
            bindings = {"m": messages}
            select = "SELECT __inserted, __version, sent_ms, body FROM m "
            page = shelf.read_sql(
                select + "ORDER BY __inserted DESC LIMIT ?", (size,), tables=bindings
            )
            show("Latest, newest first", page)
            newest, oldest = page.rows[0][0], page.rows[-1][0]

            messages.update(first.row_id, {"body": "Meet at pier 4."}, if_version=first.version)
            messages.insert({"sent_ms": start, "body": "Where should we meet?"})
            print("Edited #1, using sequence 7. A delayed message arrived next.")
            show(
                f"Before #{oldest}, newest first",
                shelf.read_sql(
                    select + "WHERE __inserted < ? ORDER BY __inserted DESC LIMIT ?",
                    (oldest, size),
                    tables=bindings,
                ),
            )
            show(
                f"After #{newest}, oldest first",
                shelf.read_sql(
                    select + "WHERE __inserted > ? ORDER BY __inserted LIMIT ?",
                    (newest, size),
                    tables=bindings,
                ),
            )
            show(
                "UTC interval [00:00:00, 00:00:20), tied times ordered by position",
                shelf.read_sql(
                    select + "WHERE sent_ms >= ? AND sent_ms < ? ORDER BY sent_ms, __inserted",
                    (start, start + 20_000),
                    tables=bindings,
                ),
            )


if __name__ == "__main__":
    main()
