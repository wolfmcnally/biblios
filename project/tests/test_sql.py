"""Relational reads at the two public shelf boundaries, with search offline."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from castle import tables

import biblios
from biblios import CallControl, Column, ConsumerError, open_shelf
from biblios.testing import HashEmbedder
from tests.consumer_fixtures import consumer_fixture, inventory
from tests.support import make_shelf


def test_query_projects_committed_cells_before_search(tmp_path):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        people = shelf.create_table("people", columns=(Column("name"), Column("team")))
        people.insert({"name": "Pat", "team": "O'Brien"})
        people.insert({"name": "Lou", "team": "Day"})
        notes = shelf.create_table(
            "notes",
            columns=(
                Column("author"),
                Column("body"),
                Column("score", "integer"),
                Column("seen", "boolean"),
                Column("side note", nullable=True),
                Column("__INSERTED"),
            ),
            searchable=("body",),
        )
        for name, score in (("Pat", 3), ("Lou", 99), ("Pat", 4)):
            row = notes.insert(
                {
                    "author": name,
                    "body": "public",
                    "score": score,
                    "seen": name == "Lou",
                    "side note": None,
                    "__INSERTED": "user\x00value",
                }
            )
        assert shelf.wait_indexed(row).outcome == "pending"
        result = shelf.read_sql(
            "SELECT team, count(*) AS n, avg(score) AS mean "
            "FROM p JOIN m ON p.name = m.author "
            "WHERE team = ? AND score >= (SELECT min(score) FROM m) GROUP BY team",
            ("O'Brien",),
            tables={"m": notes, "p": people},
        )
        assert isinstance(result, biblios.QueryResult)
        assert result.columns == ("team", "n", "mean")
        assert result.rows == (("O'Brien", 2, 3.5),), "lost a bound value or joined the wrong rows"
        # A user column already occupies the default name, even ignoring ASCII case.
        result = shelf.read_sql(
            'SELECT __INSERTED, ___inserted, seen, "side note" FROM m WHERE __row_id = ?',
            (row.row_id,),
            tables={"m": notes},
        )
        assert result.rows == (("user\x00value", 3, 0, None),)
        assert type(result.rows[0][2]) is int
        empty = shelf.read_sql(
            "SELECT body, body FROM m WHERE score < ?", (0,), tables={"m": notes}
        )
        assert (empty.columns, empty.rows) == (("body", "body"), ())
        assert shelf.wait_indexed(row).outcome == "pending"


def test_one_snapshot_and_stable_positions_across_an_append(tmp_path, monkeypatch):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        people = shelf.create_table("people", columns=(Column("name"), Column("label")))
        pat = people.insert({"name": "Pat", "label": "old"})
        log = shelf.create_table(
            "messages", columns=(Column("author"), Column("sent_ms", "integer"))
        )
        for sent in (30, 20, 10, 20):
            log.insert({"author": "Pat", "sent_ms": sent})
        bindings = {"m": log, "p": people}
        started, ready = Event(), Event()
        query = tables.query

        def concurrent_query(*args, **kwargs):
            started.set()
            assert ready.wait(30)
            return query(*args, **kwargs)

        def write():
            assert started.wait(30)

            def entering_update():
                # Hand off from inside the real update. If the reader released
                # admission early, let both commits finish before it can read.
                if shelf._mutex.acquire(blocking=False):
                    shelf._mutex.release()
                else:
                    ready.set()
                return False

            people.update(
                pat.row_id,
                {"label": "new"},
                if_version=1,
                control=CallControl(cancelled=entering_update),
            )
            # Delivered last, authored before every message on the first page.
            added = log.insert({"author": "Pat", "sent_ms": 5})
            ready.set()
            return added

        statement = (
            "SELECT m.__inserted, p.label, p.__version FROM m JOIN p ON m.author = p.name "
            "ORDER BY m.__inserted DESC LIMIT ?"
        )
        with ThreadPoolExecutor(1) as pool, monkeypatch.context() as race:
            race.setattr(tables, "query", concurrent_query)
            writer = pool.submit(write)
            latest = shelf.read_sql(statement, (2,), tables=bindings)
            added = writer.result(timeout=30)
        assert latest.rows == ((4, "old", 1), (3, "old", 1)), "writer crossed the admitted read"
        newest, oldest = (row[0] for row in latest.rows)
        assert shelf.read_sql(statement, (2,), tables=bindings).rows == (
            (5, "new", 2),
            (4, "new", 2),
        )
        page = shelf.read_sql(
            "SELECT __inserted FROM m WHERE __inserted < ? ORDER BY __inserted DESC LIMIT ?",
            (oldest, 2),
            tables=bindings,
        )
        assert page.rows == ((2,), (1,))
        later = shelf.read_sql(
            "SELECT __row_id, __inserted, sent_ms FROM m WHERE __inserted > ? ORDER BY __inserted",
            (newest,),
            tables=bindings,
        )
        assert later.rows == ((added.row_id, 5, 5),)
        log.update(added.row_id, {"sent_ms": 10}, if_version=1)
        interval = shelf.read_sql(
            "SELECT sent_ms, __inserted, __version FROM m WHERE sent_ms >= ? AND sent_ms < ? "
            "ORDER BY sent_ms, __inserted",
            (10, 30),
            tables=bindings,
        )
        assert interval.rows == ((10, 3, 1), (10, 5, 2), (20, 2, 1), (20, 4, 1))
        assert log.get(added.row_id).inserted == 5


def test_aliases_follow_a_single_owner_and_live_identity(tmp_path):
    original, _ = make_shelf(tmp_path)
    with original:
        table = original.create_table("notes", columns=(Column("body"),))
        first = table.insert({"body": "original"})
    # A closed copy has the very same shelf and table IDs. Only its owner differs.
    twin = shutil.copytree(original.root, tmp_path / "twin")
    with open_shelf(original.root) as shelf, open_shelf(twin) as other:
        local = shelf.table("notes")
        foreign = other.table("notes")
        assert foreign.table_id == local.table_id
        foreign.update(first.row_id, {"body": "foreign"}, if_version=1)

        def read(handle):
            return shelf.read_sql("SELECT body FROM m", tables={"m": handle}).rows

        with pytest.raises(ConsumerError, match="request-invalid"):
            read(foreign)
        shelf.rename("notes", "archive")
        replacement = shelf.create_table("notes", columns=(Column("body"),))
        replacement.insert({"body": "replacement"})
        assert read(local) == (("original",),)
        local.delete(first.row_id, if_version=1)
        assert read(local) == ()
        assert shelf.row_operation(first.operation_id).redacted
        shelf.remove("archive")
        with pytest.raises(ConsumerError, match="namespace-entry-missing"):
            read(local)
        # Every binding must still be live, including those omitted from the SELECT.
        with pytest.raises(ConsumerError, match="namespace-entry-missing"):
            shelf.read_sql("SELECT body FROM m", tables={"m": replacement, "old": local})
        assert read(replacement) == (("replacement",),)


def test_query_limits_refuse_the_whole_answer_without_effects(tmp_path):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        notes = shelf.create_table("notes", columns=(Column("body"),))
        other = shelf.create_table("private_notes", columns=(Column("body"),))
        first = notes.insert({"body": "first"})
        notes.insert({"body": "second"})
        notes.insert({"body": "third"})
        bindings = {"m": notes}
        query = "SELECT body FROM m ORDER BY __inserted"
        before = inventory(shelf.root)
        with pytest.raises(ConsumerError, match="request-invalid"):
            shelf.read_sql(query, tables={"m": notes.table_id})
        with pytest.raises(ConsumerError, match="namespace-request-invalid"):
            shelf.read_sql(query, tables={"m": notes, "M": other})
        aliases = {f"m{i}": notes for i in range(tables.MAX_QUERY_TABLES + 1)}
        with pytest.raises(ConsumerError, match="limit-exceeded"):
            shelf.read_sql("SELECT body FROM m0", tables=aliases)
        for statement, parameters in (
            ("DELETE FROM m", ()),
            ("CREATE TABLE extra (body TEXT)", ()),
            ("SELECT * FROM m; SELECT * FROM m", ()),
            ("SELECT * FROM private_notes", ()),
            ("SELECT * FROM row_receipts", ()),
            ("ATTACH DATABASE ':memory:' AS extra", ()),
            ("SELECT body FROM m WHERE body = ?", ()),
            ("SELECT body FROM m WHERE body = ?", (b"binary",)),
            ("SELECT missing_column FROM m WHERE body = ?", ("sample value",)),
        ):
            with pytest.raises(ConsumerError) as refusal:
                shelf.read_sql(statement, parameters, tables=bindings)
            error = refusal.value
            assert (error.code, error.stage, error.effect) == (
                "namespace-request-invalid",
                "read",
                "none",
            )
            assert "sample value" not in str(error) and statement not in str(error)
        # Leave an unread row at refusal. Retaining the error for diagnostics
        # must not keep a read cursor open across the following update.
        with pytest.raises(ConsumerError, match="limit-exceeded") as refused:
            shelf.read_sql(query, tables=bindings, max_rows=1)
        with pytest.raises(ConsumerError, match="namespace-limit-exceeded"):
            shelf.read_sql(query, tables=bindings, max_rows=1001)
        assert shelf.read_sql(query, tables=bindings, max_rows=3).rows == (
            ("first",),
            ("second",),
            ("third",),
        )
        assert inventory(shelf.root) == before
        assert notes.insert({"body": "first"}, operation_id=first.operation_id) == first
        notes.update(first.row_id, {"body": "updated"}, if_version=1)
        assert (refused.value.stage, refused.value.effect) == ("read", "none")
        assert shelf.read_sql(query, tables=bindings).rows[0] == ("updated",)


def test_bound_query_checks_cancellation_before_and_after_execution(tmp_path, monkeypatch):
    fixture = consumer_fixture(tmp_path)
    try:
        writer = fixture.reopen()
        notes = writer.create_table("notes", columns=(Column("body"),))
        notes.insert({"body": "current"})
        reader = fixture.reopen(read_only=True)
        bindings = {"m": reader.table_by_id(notes.table_id)}
        before = inventory(fixture.binding.root)
        finished = Event()
        query = tables.query

        def observe(*args, **kwargs):
            assert reader.active_work == 1
            result = query(*args, **kwargs)
            assert result.rows == (("current",),)
            finished.set()
            return result

        def read(control=CallControl()):
            return reader.read_sql("SELECT body FROM m", tables=bindings, control=control)

        with monkeypatch.context() as calls:
            calls.setattr(tables, "query", observe)
            with pytest.raises(ConsumerError, match="cancelled"):
                read(CallControl(cancelled=lambda: True))
            assert not finished.is_set()
            with pytest.raises(ConsumerError, match="cancelled"):
                read(CallControl(cancelled=finished.is_set))
            assert finished.is_set() and reader.active_work == 0
        assert read().rows == (("current",),)
        reader.close()
        with pytest.raises(ConsumerError, match="closed"):
            read()
        assert inventory(fixture.binding.root) == before
    finally:
        fixture.close()


def test_sealed_query_reads_unindexed_fields_without_changing_the_transfer(tmp_path):
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        notes = shelf.create_table(
            "notes", columns=(Column("body"), Column("detail")), searchable=("body",)
        )
        notes.insert({"body": "orchard", "detail": "south slope"})
        shelf.reconcile(settings, embedder=HashEmbedder())
        shelf.seal()
    before = inventory(shelf.root)
    with open_shelf(shelf.root) as sealed:
        result = sealed.read_sql("SELECT detail FROM m", tables={"m": sealed.table("notes")})
        assert result.rows == (("south slope",),)
        assert sealed.verify_seal().ok
    assert inventory(shelf.root) == before
