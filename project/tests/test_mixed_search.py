"""Bound file eligibility and row inputs on the same local shelf."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace

from biblios import (
    Column,
    ConsumerError,
    DistinctSources,
    Hit,
    MirrorDocument,
    RowHit,
    cleanup,
    open_bound_stack,
)
from biblios.testing import HashEmbedder
from tests.consumer_fixtures import consumer_fixture, identifier, indexed_fixture, lane_pipeline
from tests.test_distinct import ScriptedReranker
from tests.test_tables import _worker_passes


@contextmanager
def _custom(tmp_path):
    fixture = consumer_fixture(tmp_path)
    try:
        owner = fixture.reopen()
        pipeline = lane_pipeline(fixture, [])
        pipeline.renderer = lambda result: MirrorDocument("\n" + result.body)
        # Only files have a closing name with its own breadcrumb.
        pipeline.input_view = lambda plan: (
            tuple(p.body for p in plan.rows[:-1]) + (plan.embed_inputs[-1],)
        )
        entry = owner.curate(fixture.request("guide.txt", b"harbour guide"))
        fid = entry.mutation.affected_entry_ids[0]
        file = owner.derive(pipeline, fid, operation_id=identifier()).outcome(fid)
        table = owner.create_table(
            "messages",
            columns=(Column("sent_ms", "integer"), Column("who"), Column("body"), Column("other")),
            searchable=("body", "who"),
        )
        yield fixture, file, table, pipeline.representation
    finally:
        fixture.close()


def _message(body):
    return dict(sent_ms=1700000000000, who="Pat", body=body, other="excluded marker")


def test_literal_rows_follow_committed_edits_beside_a_file(tmp_path, monkeypatch):
    with _custom(tmp_path) as (fixture, file, table, representation):
        owner = fixture.bound
        first = table.insert(_message("harbour ferry"))
        documents = HashEmbedder()
        refusals = []
        for options in (
            {},
            {"literal_representation": replace(representation, implementation="other")},
        ):
            try:
                owner.reconcile_rows(embedder=documents, **options)
            except ConsumerError as exc:
                refusals.append((exc.code, exc.stage, exc.effect))
        assert (
            refusals == [("representation-mismatch", "index", "none")] * 2 and not documents.calls
        ), "missing or incompatible row policy reached the provider"
        work = dict(embedder=documents, literal_representation=representation)
        owner.reconcile_rows(**work)

        def file_key(candidate):
            if candidate.stage.stage_sha256 == file.stage_sha256:
                # A file key may have exactly the spelling of a row group.
                return f"row:{first.shelf_id}/{first.table_id}/{first.row_id}"
            return None

        scores = ScriptedReranker()
        search = dict(embedder=HashEmbedder(), reranker=scores, distinct=DistinctSources(file_key))
        stack = open_bound_stack([owner])
        current = stack.search("harbour", include_rows=True, **search)
        assert (
            documents.calls == [("who: Pat\nbody: harbour ferry",)]
            and {type(h) for h in current.hits} == {Hit, RowHit}
            and len(scores.calls) == 1
            and "excluded marker" not in str(scores.calls)
        ), "mixed search lost its literal projection or disclosed an excluded field"

        # Keep the previous version physically indexed through the next search.
        with monkeypatch.context() as paused:
            paused.setattr(cleanup, "wake", lambda shelf: None)
            edit = table.update(first.row_id, {"body": "harbour skiff"}, if_version=1)
            behind = stack.search("harbour", include_rows=True, **search)
            assert (
                owner.wait_indexed(edit).outcome == "pending"
                and owner.read_sql("SELECT body FROM m", tables={"m": table}).rows
                == (("harbour skiff",),)
                and behind.indexing == (edit.shelf_id,)
                and [type(h) for h in behind.hits] == [Hit]
                and "ferry" not in str(scores.calls[-1])
            ), "stale mixed result reached scoring during lag"
        owner.reconcile_rows(**work)
        owner.checkpoint()
        reader = fixture.reopen(read_only=True)
        refreshed = reader.search("harbour", include_rows=True, **search)
        assert (
            documents.calls[-1] == ("who: Pat\nbody: harbour skiff",)
            and [(h.row_id, h.version) for h in refreshed.hits if isinstance(h, RowHit)]
            == [(first.row_id, 2)]
            and reader.wait_indexed(edit).outcome == "indexed"
        ), "checkpoint lost the edited row or its input"
        owner = fixture.reopen()
        erased = owner.table_by_id(edit.table_id).delete(first.row_id, if_version=2)
        after = owner.search("harbour", include_rows=True, **search)
        assert (
            owner.row_operation(erased.operation_id).redacted
            and owner.wait_indexed(edit).outcome == "retired"
            and [h.stage_sha256 for h in after.hits] == [file.stage_sha256]
            and "skiff" not in str(scores.calls[-1])
        ), "row disposal lost the file or left a stale hit"


def test_literal_worker_rechecks_stored_input_before_reporting_coverage(tmp_path, monkeypatch):
    with _custom(tmp_path) as (fixture, file, table, representation):
        owner = fixture.bound
        first = table.insert(_message("harbour ferry"))
        documents = HashEmbedder()
        work = dict(embedder=documents, literal_representation=representation)
        completed = _worker_passes(owner, monkeypatch)
        with owner.row_worker(**work, coalesce=0.01):
            completed()
        expected = hashlib.sha256(b"who: Pat\nbody: harbour ferry").hexdigest()
        database = fixture.binding.palace_root / "index" / "chunks.sqlite"
        with closing(sqlite3.connect(database)) as db, db:
            changed = db.execute(
                "UPDATE chunk_embedding_inputs SET input_sha256=? WHERE input_sha256=? "
                "AND chunk_id IN (SELECT chunk_id FROM chunks WHERE path GLOB 'rows/*')",
                ("0" * 64, expected),
            ).rowcount
            assert changed == 1, "worker did not publish the selected literal input"
        scores = ScriptedReranker()
        result = owner.search(
            "harbour",
            include_rows=True,
            embedder=HashEmbedder(),
            reranker=scores,
            distinct=DistinctSources(),
        )
        damaged = owner.wait_indexed(first)
        repair = owner.reconcile_rows(sweep=True, **work)
        assert (
            (damaged.outcome, damaged.reason) == ("failed", "index-incomplete")
            and result.indexing
            and [h.stage_sha256 for h in result.hits] == [file.stage_sha256]
            and "ferry" not in str(scores.calls)
            and repair.provider_calls == 1
            and owner.wait_indexed(first).outcome == "indexed"
        ), "row coverage ignored the stored embedding input"


def test_distinct_keeps_the_winning_part_of_each_row(tmp_path):
    with _custom(tmp_path) as (fixture, file, table, representation):
        large = table.insert(_message("harbour " * 550 + "score-99"))
        small = table.insert(_message("harbour score-70"))
        documents = HashEmbedder()
        fixture.bound.reconcile_rows(embedder=documents, literal_representation=representation)
        scores = ScriptedReranker()
        stack = open_bound_stack([fixture.bound])
        options = dict(embedder=HashEmbedder(), reranker=scores)
        answer = stack.search("harbour", include_rows=True, distinct=DistinctSources(), **options)
        assert (
            [
                (h.row_id, h.part, h.parts, h.schema_revision)
                for h in answer.hits
                if isinstance(h, RowHit)
            ]
            == [
                (large.row_id, 3, 3, table.schema_revision),
                (small.row_id, 1, 1, table.schema_revision),
            ]
            and [h.stage_sha256 for h in answer.hits if isinstance(h, Hit)] == [file.stage_sha256]
            and [s.stage_sha256 for s in answer.stages] == [file.stage_sha256]
            and len(scores.calls) == 1
            and all("rows/" not in part for call in documents.calls for part in call)
        ), "mixed grouping lost a winner or added a locator to a part"
        rejected = stack.search(
            "harbour",
            include_rows=True,
            distinct=DistinctSources(lambda candidate: None),
            **options,
        )
        files = stack.search("harbour", distinct=DistinctSources(), **options)
        assert (
            all(isinstance(h, RowHit) for h in rejected.hits)
            and [h.row_id for h in rejected.hits] == [large.row_id, small.row_id]
            and not rejected.stages
            and all(isinstance(h, Hit) for h in files.hits)
            and [h.stage_sha256 for h in files.hits] == [file.stage_sha256]
            and "score-" not in str(scores.calls[-1])
        ), "row and file eligibility crossed"


def test_mixed_selection_rechecks_row_version_after_the_file_key(tmp_path):
    fixture = indexed_fixture(tmp_path)
    try:
        owner = fixture.reopen()
        table = owner.create_table(
            "notes", columns=(Column("body"), Column("extra")), searchable=("body",)
        )
        row = table.insert(dict(body="harbour score-99", extra="old"))
        owner.reconcile_rows(embedder=HashEmbedder())
        edits = []

        def edit_after_winner(candidate):
            if not edits:
                edits.append(table.update(row.row_id, {"extra": "new"}, if_version=1))
            return candidate.entry.entry_id

        answer = owner.search(
            "harbour",
            include_rows=True,
            embedder=HashEmbedder(),
            reranker=ScriptedReranker(),
            distinct=DistinctSources(edit_after_winner),
        )
        assert (
            len(edits) == 1
            and (answer.distinct.selected, answer.distinct.returned) == (2, 1)
            and [type(h) for h in answer.hits] == [Hit]
            and answer.indexing
            and [w.category for w in answer.withheld] == ["row-unavailable"]
        ), "grouped assembly served an obsolete row version"
    finally:
        fixture.close()
