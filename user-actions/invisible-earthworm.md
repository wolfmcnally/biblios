---
slug: invisible-earthworm
title: Judge message paging during an edit and a late arrival
status: pending
category: acceptance
urgency: low
blocks:
  - Operator judgment of the SQL example and paging interface only
filed: 2026-12-20
needed_at: After local delivery
source: kickoff
refs:
  - plan/phases/relational-shelf-reads.md
  - project/examples/message_history.py
  - project/ADOPTION.md
---

From the repository root, run the example with its temporary conversation. It uses no search worker and removes the temporary shelf on exit.

```sh
./bin/python project/examples/message_history.py --page-size 2
```

The latest page shows positions 6 and 5. The previous page shows 4 and 3. A delayed message arrives at position 8 after an edit uses sequence 7. That arrival comes first in the UTC interval. The edited message keeps position 1, now at version 2. Positions 2 and 3 share a timestamp.

Try a larger page.

```sh
./bin/python project/examples/message_history.py --page-size 3
```

Decide whether saving the positions at the ends of a page is clear enough for an application to retrieve older messages and catch later arrivals. The application refreshes existing rows separately to see edits and deletions. This usability check can wait until after delivery.
