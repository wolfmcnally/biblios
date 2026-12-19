---
title: Interrupt a committed file operation before the first mirror is authorized
scope: local
proposed_surface: test
source: kickoff
slug: cobalt-lizard
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: A fresh owner could download a newly added file after process exit but could
    not index it
- date: '2026-12-19'
  ref: The fresh owner could not index a replacement after the committing writer exited
- date: '2026-12-19'
  ref: An interrupted subtree copy had bytes but no first mirror
- date: '2026-12-19'
  ref: An interrupted import recovered at the content boundary still lacked grants
    after exact replay
- date: '2026-12-19'
  ref: The namespace boundary stranded both files in one imported folder
- date: '2026-12-19'
  ref: Removing the donor before indexing lost the independent copy's evidence
- date: '2026-12-19'
  ref: Removing one member of an interrupted import stranded its sibling
- date: '2026-12-19'
  ref: An explicit borrowed-owner excision retired the copy before its successor could
    index it
- date: '2026-12-19'
  ref: An older binding could retire its last copy proof before exact typed replay
---

A successful download after losing the writer proves that Castle committed the file. It says nothing about permission to create the first mirror. Reopen before any caller replay, index the exact file and check the revision, mirror and number of provider calls. Repeat after retiring the operation through a competing removal. Keep the negative case where the entry, operation, revision and contents match but Castle committed a different request. Earlier formats can require the original typed request before the only surviving proof is retired.