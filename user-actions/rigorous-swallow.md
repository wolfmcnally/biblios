---
slug: rigorous-swallow
title: Judge a file and an edited row in one ranked answer
status: pending
category: acceptance
urgency: low
blocks:
  - Operator judgment of mixed results and the presentation of row lag
filed: 2026-12-20
needed_at: After local delivery
source: kickoff
refs:
  - plan/phases/mixed-source-search.md
  - project/ADOPTION.md
  - project/tests/test_mixed_search.py
---

From the repository root, compare the answers below. This uses the checkout's disposable test fixture, synthetic vectors and lexical scoring. It creates a temporary local shelf with one file and one table and removes it on exit. It makes no model calls outside the process.

```sh
./bin/python -B - <<'PY'
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0, "project")
from biblios import DistinctSources, RowHit
from biblios.testing import HashEmbedder, OverlapReranker
from tests.test_mixed_search import _custom, _message

with TemporaryDirectory() as temp, _custom(Path(temp)) as (fixture, file, table, policy):
    owner = fixture.bound
    work = dict(embedder=HashEmbedder(), literal_representation=policy)
    search = dict(embedder=HashEmbedder(), reranker=OverlapReranker(), distinct=DistinctSources())
    def show(label, **options):
        hits = owner.search("harbour", **search, **options).hits
        print(label, [("row", h.version, h.chunk) if isinstance(h, RowHit) else ("file", h.path) for h in hits])

    first = table.insert(_message("harbour ferry"))
    owner.reconcile_rows(**work)
    show("Files")
    show("Mixed", include_rows=True)
    edited = table.update(first.row_id, {"body": "harbour skiff"}, if_version=1)
    print("Direct", table.get(first.row_id).values["body"], owner.wait_indexed(edited).outcome)
    show("During lag", include_rows=True)
    owner.reconcile_rows(**work)
    show("Caught up", include_rows=True)
PY
```

The first answer contains only `guide.txt`. The mixed answer adds Pat’s ferry message at version 1. The direct read changes to `harbour skiff` while indexing is pending. During that gap the mixed answer contains only the file. After another batch the file appears alongside version 2. The order of the file and row may vary.

Judge whether the application can explain this gap clearly and whether showing one winning part per row alongside grouped files fits your workflow. This example cannot establish the relevance of a deployed model.
