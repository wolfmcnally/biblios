---
title: Verify installed dependencies in the child interpreter
scope: local
proposed_surface: test
source: kickoff
slug: woodoo-guan
status: candidate
filed: '2026-12-20'
occurrences:
- date: '2026-12-20'
  ref: relational-shelf-reads, installed Linux check of a row commit before index
    recovery
---

The installed library worked in the parent process. The row crash check launched a fresh interpreter with the project as its import path. This removed the only route to the dependency targets. The child exited before it could exercise the writer.

For installed-package checks that spawn another interpreter, put the exact installation and dependencies in the environment used by that interpreter. With the same import path as the child, verify where the imported package comes from. Preserve the original process exit check and the reopen assertions.