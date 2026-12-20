---
id: relational-shelf-reads
title: Read committed tables with SQL
order: '14'
parent: null
depends_on:
- searchable-live-tables
informs: []
review_lane: full
evidence_lane: full
---

# Read committed tables with SQL

## Goal

An authorized reader can ask relational questions of current live tables on one shelf, including paging through messages during concurrent appends. Search can lag or remain offline.

## Decomposition

This is one additive Python capability for 2.1.0. Source admission, the snapshot, statement limits and the result must work together. The existing table API and storage contract remain available. No release or deployment is part of implementation.

## Authority and boundaries

The operator approved [bounded relational reads](../../briefs/live-tables.md#relational-reads-on-one-shelf). Use the existing read authority and Castle's public row interface. Restrict each request to its explicit set of tables on the receiving shelf. Use SQLite for the relational operations. Preserve search, seals, cleanup, row versions, operation receipts, grants and on-disk formats. Exclude writes, DDL, SQL access to internal tables or other stores, migrations, provider work, new dependencies, CLI changes and cross-shelf queries.

## Deliverables

- A typed, parameterized read method on directory and bound shelves. Return ordered columns and rows for one bounded query over fixed schemas, with stable row positions available.
- Independent snapshot, scope, resource, cancellation and lifecycle proofs through the public interface, including a supported earlier shelf and deterministic concurrent calls.
- A runnable local message history example, adoption and release guidance for 2.1.0 and measurements of query cost on disposable data.

## Acceptance

| Case | Required observation |
| --- | --- |
| SQL-01 | Read committed typed values, nulls and text outside search selection with the index offline. Exercise projection, parameters, predicates, ordering, a join, grouping, aggregates and a subquery against independently known rows. |
| SQL-02 | Read the latest N, page before and after a stable position while a writer appends, and select a half-open UTC interval with timestamp ties. An edit keeps its position. Fresh calls observe committed changes. |
| SQL-03 | Coordinate real readers and writers across multiple tables and pages. Obtain one possible committed snapshot or an explicit refusal. Never return a mixed state or a partial result. A stale or foreign binding cannot silently resolve to another table. |
| SQL-04 | Reject writes, DDL, multiple statements, internal and unbound reads and outside databases. Bound input, engine work and output. Cancellation and failures release resources and leave shelf state, later calls and retry outcomes intact. |
| SQL-05 | Compare with published 2.0.0 on synthetic saved data. Check ordinary and bound reads, sealed or read-only use, reopen, edit, deletion and replay. A new query cannot return excised values. Check for persistent query copies and unexpected provider calls. |
| SQL-06 | Record the observed input and result sizes, cost and limitations. Exercise the installed public API and example, keep the existing CLI working and pass proof governance, focused tests, the changed-path selection and the final full gate. |

## Brief refs

- [Live tables and relational reads](../../briefs/live-tables.md)
- [Shelf operations](../../briefs/BRIEF.md#operations)

## User Demo

User Demo: Run the message history example locally, compare both directions of paging with the UTC range and judge whether the read interface suits a client retaining its last displayed position. Usability remains for the operator after delivery.
