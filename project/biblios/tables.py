"""Typed current-value tables shared by directory and bound shelf clients."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from castle import tables as source
from castle.namespace import NamespaceError
from castle.tables import Attachment, Cell, Column, Eq, Row, RowCursor, RowPage, RowWrite

from biblios import cleanup
from biblios.control import CallControl, ConsumerError

if TYPE_CHECKING:
    from palace.index import EmbeddingRepresentation
    from palace.index.embedder import Embedder

    from biblios.row_index import RowBatch, RowWait, RowWorker
    from biblios.shelf import Shelf


@dataclass(frozen=True, slots=True, kw_only=True)
class RowReceipt(source.RowReceipt):
    """A shelf-qualified write result. Excised operations retain only retry evidence."""

    shelf_id: str


def _receipt(shelf: Shelf, result: source.RowReceipt) -> RowReceipt:
    return RowReceipt(shelf_id=shelf.shelf_id, **vars(result))


def _op(operation_id: str | None) -> str:
    return str(uuid.uuid4()) if operation_id is None else operation_id


class TableAccess:
    """The same entry points on a directory shelf and an admitted binding."""

    @contextmanager
    def _table_access(
        self,
        control: CallControl,
        *,
        write: bool = False,
        service: bool = False,
        recover: bool = False,
    ) -> Iterator[Shelf]:
        from biblios.consumer import BoundShelf

        stage = "index" if service else "curation" if write else "read"
        bound = self if isinstance(self, BoundShelf) else None
        shelf = bound._shelf if bound else self
        with ExitStack() as calls:
            control.check(stage)
            if bound:
                calls.enter_context(bound._working(recover=recover, control=control, stage=stage))
            try:
                with cleanup.locked(shelf, control, stage):
                    control.check(stage)
                    if bound:
                        bound._admit(write=write, recover=recover)
                    shelf._ensure_open()
                    if write:
                        shelf._refuse_if_sealed()
                        if reason := cleanup._custody(shelf):
                            raise ConsumerError(reason, stage=stage)
                    if not service:
                        yield shelf
                        if not write:
                            control.check(stage)
                        return
                yield shelf
            except NamespaceError as error:
                raise ConsumerError(error.code, stage=stage, effect=error.effect) from error

    def reconcile_rows(
        self,
        *,
        embedder: Embedder,
        literal_representation: EmbeddingRepresentation | None = None,
        limit: int = 64,
        retry_uncertain: bool = False,
        sweep: bool = False,
        control: CallControl = CallControl(),
    ) -> RowBatch:
        """Index a fair batch. Retry ambiguous dispatches only by explicit request.

        For a custom selector, supply its exact representation to declare that
        every row part embeds its literal body. Rows have no filename part.
        Omit this argument for the ordinary Palace text convention.
        """
        from biblios import row_index

        with self._table_access(control, write=True, service=True, recover=sweep is True) as shelf:
            return row_index.reconcile(
                shelf,
                embedder,
                literal_representation=literal_representation,
                limit=limit,
                retry_uncertain=retry_uncertain,
                sweep=sweep,
                control=control,
            )

    def wait_indexed(
        self, receipt: RowReceipt, *, timeout: float = 0, control: CallControl = CallControl()
    ) -> RowWait:
        """Wait for just this write. Never starts work or calls a provider."""
        from biblios import row_index

        return row_index.wait(self, receipt, timeout, control)

    def row_worker(
        self,
        *,
        embedder: Embedder,
        literal_representation: EmbeddingRepresentation | None = None,
        limit: int = 64,
        coalesce: float = 0.25,
    ) -> RowWorker:
        """Start a resident indexer on entry, with the input rules of reconcile_rows."""
        from biblios.row_index import RowWorker

        return RowWorker(
            self,
            embedder,
            literal_representation=literal_representation,
            limit=limit,
            coalesce=coalesce,
        )

    def create_table(
        self,
        path: str,
        *,
        columns: tuple[Column, ...],
        searchable: tuple[str, ...] = (),
        operation_id: str | None = None,
        control: CallControl = CallControl(),
    ) -> LiveTable:
        """Create a named table with fixed columns. Retain the operation ID for retry."""
        from biblios.errors import BibliosError
        from biblios.shelf import _split

        with self._table_access(control, write=True) as shelf:
            op = _op(operation_id)
            if not isinstance(path, str) or not isinstance(op, str):
                raise ConsumerError("request-invalid", stage="curation")
            # Derive a stable target from the entire public request, including the
            # original path. A retry still works after a move or a schema change.
            if not isinstance(columns, tuple) or not all(type(c) is Column for c in columns):
                raise ConsumerError("request-invalid", stage="curation")
            if not isinstance(searchable, tuple) or not all(isinstance(c, str) for c in searchable):
                raise ConsumerError("request-invalid", stage="curation")
            tid = shelf._request_id(
                op,
                "create-table",
                path=_split(path),
                columns=[asdict(c) for c in columns],
                searchable=searchable,
            )
            previous = shelf._replay_locked(op)
            if previous is not None:
                if previous.redacted:
                    raise ConsumerError("operation-retired", stage="curation")
                if previous.kind != "create-table" or previous.entry_id != tid:
                    raise ConsumerError("namespace-operation-conflict", stage="curation")
            else:
                try:
                    parent, name = shelf._parent_and_name(path)
                except BibliosError:
                    raise ConsumerError("request-invalid", stage="curation") from None
                req = source.create_request(
                    shelf._handle.info(), op, tid, parent, name, columns, searchable
                )
                cleanup._local(shelf, exclusive=False)
                shelf._mutate(req.kind, req.args, operation_id=op)
            # Creation or exact replay succeeded before this separate read.
            try:
                return LiveTable(self, source.get_table(shelf._handle, tid))
            except NamespaceError as error:
                raise ConsumerError(
                    error.code, stage="curation", effect="namespace-committed"
                ) from error

    def table(self, path: str, *, control: CallControl = CallControl()) -> LiveTable:
        """Resolve a path once. Subsequent operations follow the table's identity."""
        from biblios.shelf import _split

        with self._table_access(control) as shelf:
            if not isinstance(path, str):
                raise ConsumerError("request-invalid", stage="read")
            tid = shelf._read("resolve", {"components": _split(path)}).entry_id
            return LiveTable(self, source.get_table(shelf._handle, tid))

    def table_by_id(self, table_id: str, *, control: CallControl = CallControl()) -> LiveTable:
        """Open the current schema without resolving a path."""
        with self._table_access(control) as shelf:
            return LiveTable(self, source.get_table(shelf._handle, table_id))

    def read_sql(
        self,
        statement: str,
        parameters: tuple[source.QueryValue, ...] = (),
        *,
        tables: dict[str, LiveTable],
        max_rows: int = 1000,
        control: CallControl = CallControl(),
    ) -> source.QueryResult:
        """Read one committed snapshot of the named tables on this shelf.

        Map SQL names to live handles opened through this same client. Use
        positional placeholders for values. An answer larger than max_rows
        raises ConsumerError. Use ORDER BY and LIMIT to request a page.
        """
        with self._table_access(control) as shelf:
            if type(tables) is not dict or not tables:
                raise ConsumerError("request-invalid", stage="read")
            # Bound the copy and owner checks before handing the bindings to Castle.
            if len(tables) > source.MAX_QUERY_TABLES:
                raise ConsumerError("namespace-limit-exceeded", stage="read")
            bindings = {}
            for name, table in tables.copy().items():
                if (
                    type(name) is not str
                    or type(table) is not LiveTable
                    or table._owner is not self
                ):
                    raise ConsumerError("request-invalid", stage="read")
                bindings[name] = table.table_id
            return source.query(
                shelf._handle, statement, parameters, tables=bindings, max_rows=max_rows
            )

    def row_operation(
        self, operation_id: str, *, control: CallControl = CallControl()
    ) -> RowReceipt | None:
        """Look up a row operation, even after erasure or removal of the table."""
        with self._table_access(control) as shelf:
            result = source.row_operation(shelf._handle, operation_id)
            return None if result is None else _receipt(shelf, result)

    def write_row(self, request: RowWrite, *, control: CallControl = CallControl()) -> RowReceipt:
        """Commit or replay a saved request. Versions apply only to the row and schema."""
        from biblios import row_index

        with self._table_access(control, write=True) as shelf:
            if type(request) is not RowWrite:
                raise ConsumerError("request-invalid", stage="curation")
            if source.row_operation(shelf._handle, request.operation_id) is not None:
                result = source.write(shelf._handle, request)
                if (
                    request.kind == "erase"
                    and (intent := cleanup._erasure(shelf))
                    and intent[0] == request.operation_id
                ):
                    raise ConsumerError(
                        "cleanup-pending", stage="history", effect="namespace-committed"
                    )
                return _receipt(shelf, result)
            if request.kind == "erase":
                result = cleanup.erase_row(shelf, request)
            else:
                result = source.write(shelf._handle, request)
            try:
                row_index.notify(shelf, result)
            except Exception as error:
                # A wakeup cannot change Castle's durable row receipt.
                raise ConsumerError(
                    "completion-unavailable", stage="index", effect="namespace-committed"
                ) from error
            return _receipt(shelf, result)


@dataclass(frozen=True, slots=True)
class LiveTable:
    """A stable table ID with the schema used for conditional writes.

    Read and select always consult current data. Open a fresh handle after changing
    the searchable columns. An old handle can still replay its exact requests.
    """

    _owner: TableAccess = field(repr=False)
    schema: source.Table

    @property
    def table_id(self) -> str:
        return self.schema.table_id

    @property
    def schema_revision(self) -> int:
        return self.schema.schema_revision

    @property
    def columns(self) -> tuple[Column, ...]:
        return self.schema.columns

    @property
    def searchable(self) -> tuple[str, ...]:
        return self.schema.searchable

    def get(
        self, row_id: str, *, if_version: int | None = None, control: CallControl = CallControl()
    ) -> Row:
        """Read one current row, optionally requiring an exact version."""
        with self._owner._table_access(control) as shelf:
            return source.get_row(shelf._handle, self.table_id, row_id, if_version=if_version)

    def select(
        self,
        *,
        where: Eq | None = None,
        after: RowCursor | None = None,
        limit: int = 50,
        control: CallControl = CallControl(),
    ) -> RowPage:
        """Read in insertion order. Restart if the table changed between pages."""
        with self._owner._table_access(control) as shelf:
            return source.select(
                shelf._handle, self.table_id, where=where, after=after, limit=limit
            )

    def insert(
        self,
        values: dict[str, Cell],
        *,
        attachments: tuple[Attachment, ...] = (),
        operation_id: str | None = None,
        control: CallControl = CallControl(),
    ) -> RowReceipt:
        """Append one row. Each attachment must identify an existing file and its bytes."""
        return self._owner.write_row(
            RowWrite(
                self.table_id,
                self.schema_revision,
                _op(operation_id),
                "insert",
                values=values,
                attachments=attachments,
            ),
            control=control,
        )

    def update(
        self,
        row_id: str,
        values: dict[str, Cell],
        *,
        if_version: int,
        attachments: tuple[Attachment, ...] = (),
        operation_id: str | None = None,
        control: CallControl = CallControl(),
    ) -> RowReceipt:
        """Patch values and append links. Other columns and existing links survive."""
        return self._owner.write_row(
            RowWrite(
                self.table_id,
                self.schema_revision,
                _op(operation_id),
                "update",
                row_id,
                if_version,
                values,
                attachments,
            ),
            control=control,
        )

    def delete(
        self,
        row_id: str,
        *,
        if_version: int,
        operation_id: str | None = None,
        control: CallControl = CallControl(),
    ) -> RowReceipt:
        """Permanently erase the row, its projections and last-owned attachments."""
        return self._owner.write_row(
            RowWrite(
                self.table_id, self.schema_revision, _op(operation_id), "erase", row_id, if_version
            ),
            control=control,
        )

    def select_columns(
        self,
        searchable: tuple[str, ...],
        *,
        operation_id: str | None = None,
        control: CallControl = CallControl(),
    ) -> RowReceipt:
        """Replace the text search selection. Withdrawn cells remain in the source."""
        return self._owner.write_row(
            RowWrite(
                self.table_id,
                self.schema_revision,
                _op(operation_id),
                "select-columns",
                searchable=searchable,
            ),
            control=control,
        )
