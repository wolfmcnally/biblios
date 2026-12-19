---
slug: vermilion-elephant
title: Block local connections when proving that a search runs offline
status: candidate
scope: local
proposed_surface: test
filed: 2026-12-18
source: kickoff
occurrences:
  - date: 2026-12-18
    ref: "Terminal search correction for 1.0.1, single-shelf query"
  - date: 2026-12-19
    ref: "An empty home exposed five observation tests that supplied only the embedder. The default ranker tried to fetch its model until the connection guard refused. Supplying both deterministic providers kept a fresh model directory empty."
---

The first CLI test substituted the embedder factory used for a stack. A single shelf constructed its provider from a separate import. The suite permits loopback, so a local Ollama service could answer the synthetic query and let the test pass. An isolated console run blocked the lookup and exposed the difference.

Supply the offline embedder through the public search argument and reject connections in that test. For an installed command, block network access independently of the test providers and check which inputs each provider received. The corrected test detects a connection attempt even on a machine with a running service.
