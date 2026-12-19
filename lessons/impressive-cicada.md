---
title: Lose the reservation reply and challenge the same writer
scope: local
proposed_surface: test
source: kickoff
slug: impressive-cicada
status: candidate
filed: '2026-12-19'
occurrences:
- date: '2026-12-19'
  ref: Ordinary deletion left a committed reservation on a handle that could still
    mutate
- date: '2026-12-19'
  ref: A lost replacement reservation reply admitted another edit and blocked reopening
- date: '2026-12-19'
  ref: A table reservation returning an error could leave the same writer active
- date: '2026-12-19'
  ref: Row erasure reserved the release before its error guard began
---

Killing the process tests a fresh opener. It cannot catch a still-running caller that gets a storage error after recording its intent. Raise as the real reservation transaction returns, then use the same public handle for an unrelated write. The interrupted lifetime must stay fenced until recovery resolves the original operation. Reopen under exclusive custody and check the original bytes, revision and outstanding work before retry.